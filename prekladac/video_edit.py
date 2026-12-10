"""Střih a úpravy hotového filmu (záložka ✂ Hotový film): oříznutí kapitol, přechody mezi nimi, text v obraze,
barevné filtry, hlasitost a další jazykové stopy (zvuk a titulky ze stejného filmu v jiném jazyce).

Vše dělá jeden průchod FFmpeg (filter_complex): každá kapitola se ořízne a sjednotí (rozlišení, snímky, zvuk),
dostane filtr a text a pak se spojí s další střihem (concat) nebo přechodem (xfade + acrossfade). Kapitoly
a titulky se posunou podle nových časů.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import film
import media
import sounds

# přechod do další kapitoly: klíč FFmpeg xfade → popis
TRANSITIONS = {
    "none": "bez přechodu (střih)",
    "fade": "prolnutí",
    "fadeblack": "přes černou",
    "fadewhite": "přes bílou",
    "dissolve": "rozpuštění",
    "wipeleft": "stírání doleva",
    "wiperight": "stírání doprava",
    "slideleft": "posun doleva",
    "slideup": "posun nahoru",
    "circleopen": "otevření kruhem",
    "circleclose": "zavření kruhem",
    "radial": "hodinové ručičky",
    "hblur": "rozmazání",
    "pixelize": "rozpad na čtverečky",
    "zoomin": "přiblížení",
}
# barevný filtr: klíč → (popis, filtr FFmpeg)
FILTERS = {
    "none": ("bez filtru", ""),
    "bw": ("černobílý", "hue=s=0"),
    "sepia": ("sépie (starý film)", "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"),
    "vintage": ("vintage", "curves=preset=vintage"),
    "warm": ("teplé barvy", "colorbalance=rs=.08:gs=.02:bs=-.08:rm=.05:bm=-.05"),
    "cold": ("studené barvy", "colorbalance=rs=-.08:bs=.08:rm=-.05:bm=.05"),
    "vivid": ("jasnější a sytější", "eq=brightness=0.04:contrast=1.08:saturation=1.3"),
    "drama": ("dramatický (kontrast, vinětace)", "eq=contrast=1.25:saturation=0.85,vignette=PI/5"),
    "vignette": ("vinětace (tmavé okraje)", "vignette=PI/5"),
    "sharp": ("ostřejší", "unsharp=5:5:0.8"),
    "soft": ("jemně rozostřený (snový)", "gblur=sigma=1.5,eq=brightness=0.03"),
}
TEXT_POSITIONS = {"bottom": "dole", "center": "uprostřed", "top": "nahoře"}
LANGUAGES = {
    "cze": "Čeština", "slk": "Slovenština", "eng": "Angličtina", "deu": "Němčina", "pol": "Polština",
    "fra": "Francouzština", "spa": "Španělština", "ita": "Italština", "hun": "Maďarština", "ukr": "Ukrajinština",
    "rus": "Ruština", "por": "Portugalština", "nld": "Nizozemština",
}
EDITS_FILE = "strih.json"
FPS = 25


@dataclass
class ClipEdit:
    """Úpravy jedné kapitoly. Přechod platí mezi touto a další kapitolou."""
    cut_start: float = 0.0      # s odstřižené ze začátku
    cut_end: float = 0.0        # s odstřižené z konce
    transition: str = "none"
    trans_dur: float = 1.0
    filter: str = "none"
    volume: int = 100           # % hlasitosti
    text: str = ""
    text_pos: str = "bottom"
    text_start: float = 0.0
    text_dur: float = 4.0
    sounds: list = field(default_factory=list)  # zvuky na pozadí: [{key, start, dur, vol, loop}]

    def is_empty(self) -> bool:
        return self == ClipEdit()

    def to_dict(self) -> dict:
        d0 = asdict(ClipEdit())
        return {k: v for k, v in asdict(self).items() if v != d0[k]}

    @classmethod
    def from_dict(cls, d: dict | None) -> "ClipEdit":
        names = {f.name for f in fields(cls)}
        e = cls(**{k: v for k, v in (d or {}).items() if k in names})
        if e.transition not in TRANSITIONS:
            e.transition = "none"
        if e.filter not in FILTERS:
            e.filter = "none"
        if e.text_pos not in TEXT_POSITIONS:
            e.text_pos = "bottom"
        e.sounds = sounds.clean_items(e.sounds)
        return e

    def summary(self) -> str:
        """Krátký popis do tabulky (symboly)."""
        out = []
        if self.cut_start or self.cut_end:
            out.append("✂")
        if self.filter != "none":
            out.append("🎨")
        if self.text.strip():
            out.append("T")
        if self.volume != 100:
            out.append("🔇" if self.volume == 0 else "🔊")
        if self.sounds:
            out.append("🔉")
        if self.transition != "none":
            out.append("⇢")
        return " ".join(out)


@dataclass
class LangTrack:
    """Další jazyk: stejný film v jiném jazyce (složka se stejnými kapitolami) – bere se z něj zvuk a titulky."""
    folder: Path
    lang: str
    audio: bool = True
    subs: bool = True
    tracks: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return LANGUAGES.get(self.lang, self.lang)

    def to_dict(self) -> dict:
        return {"folder": str(self.folder), "lang": self.lang, "audio": self.audio, "subs": self.subs}


# ------------------------------------------------------------------ uložení úprav ve složce filmu
def load_edits(folder: Path) -> tuple[dict[str, dict], list[dict], dict]:
    """(úpravy podle názvu souboru, další jazyky, nastavení celého filmu) ze souboru strih.json."""
    p = Path(folder) / EDITS_FILE
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, [], {}
    return data.get("clips") or {}, data.get("languages") or [], data.get("film") or {}


def save_edits(folder: Path, clips: dict[str, dict], languages: list[dict], film_opts: dict) -> None:
    p = Path(folder) / EDITS_FILE
    clips = {k: v for k, v in clips.items() if v}
    if not clips and not languages and not any(film_opts.values()):
        p.unlink(missing_ok=True)
        return
    p.write_text(json.dumps({"clips": clips, "languages": languages, "film": film_opts}, ensure_ascii=False,
                            indent=1), encoding="utf-8")


# ------------------------------------------------------------------ pomocné
def stream_info(ffmpeg: str, path: Path) -> tuple[int, int, bool]:
    """(šířka, výška, má zvuk) videa."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, creationflags=film._NO_WINDOW)
    text = r.stderr.decode("utf-8", "replace")
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", text)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (1280, 720)
    return w, h, "Audio:" in text


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def _num(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


_GRAPH_OPT: dict[str, str] = {}


def _graph_option(ffmpeg: str) -> str:
    """Graf ze souboru: „-filter_complex_script“ (starší FFmpeg), novější jen „-/filter_complex“."""
    if ffmpeg not in _GRAPH_OPT:
        r = subprocess.run([ffmpeg, "-hide_banner", "-h", "long"], capture_output=True, creationflags=film._NO_WINDOW)
        _GRAPH_OPT[ffmpeg] = "-filter_complex_script" if b"filter_complex_script" in r.stdout else "-/filter_complex"
    return _GRAPH_OPT[ffmpeg]


def text_png(text: str, size: tuple[int, int], pos: str, path: Path) -> None:
    """Text přes celý obraz (průhledné PNG): bílé písmo s obrysem na poloprůhledném pruhu."""
    from PIL import Image, ImageDraw

    import book_images

    W, H = size
    fs = max(14, H // (9 if pos == "center" else 15))
    font = book_images._font(fs)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    lines: list[str] = []
    for para in text.strip().splitlines() or [""]:
        cur = ""
        for word in para.split():
            test = (cur + " " + word).strip()
            if cur and d.textlength(test, font=font) > W * 0.86:
                lines.append(cur)
                cur = word
            else:
                cur = test
        lines.append(cur)
    lh = int(fs * 1.25)
    bh = lh * len(lines)
    y = {"top": int(H * 0.06), "center": (H - bh) // 2}.get(pos, H - bh - int(H * 0.08))
    bw = max(int(d.textlength(ln, font=font)) for ln in lines)
    pad = fs // 2
    d.rounded_rectangle(((W - bw) // 2 - pad, y - pad // 2, (W + bw) // 2 + pad, y + bh + pad // 2),
                        radius=pad, fill=(0, 0, 0, 120))
    for i, ln in enumerate(lines):
        x = (W - int(d.textlength(ln, font=font))) // 2
        d.text((x, y + i * lh), ln, font=font, fill=(255, 255, 255, 255), stroke_width=max(1, fs // 16),
               stroke_fill=(0, 0, 0, 255))
    im.save(path)


def _srt_for(path: Path, factor: float, start: float, end: float, offset: float) -> list[tuple[float, float, str]]:
    """Titulky kapitoly: časy × factor (jiný jazyk má jinak dlouhou kapitolu), oříznuté na start–end a posunuté."""
    srt = path.with_suffix(".srt")
    if not srt.is_file():
        return []
    out = []
    for a, b, text in media._shift_srt(srt.read_text(encoding="utf-8", errors="replace"), 0.0):
        a, b = a * factor, b * factor
        if b <= start or a >= end:
            continue
        out.append((max(a, start) - start + offset, min(b, end) - start + offset, text))
    return out


def _srt_text(entries) -> str:
    return "".join(f"{i}\n{film._srt_time(a)} --> {film._srt_time(b)}\n{c}\n\n" for i, (a, b, c) in enumerate(entries, 1))


def _lang_clip(lt: LangTrack, track: media.Track, index: int):
    """Kapitola jiného jazyka k této kapitole: podle čísla na začátku názvu souboru, jinak podle pořadí."""
    if track.number is not None:
        for t in lt.tracks:
            if t.number == track.number:
                return t
    return lt.tracks[index] if index < len(lt.tracks) else None


def load_language(ffmpeg: str | None, folder: Path, lang: str, audio=True, subs=True) -> LangTrack:
    tracks = media.load_folder(folder, "video", ffmpeg)
    return LangTrack(Path(folder), lang, audio, subs, tracks)


def edited_length(track: media.Track, e: ClipEdit) -> float:
    return max(0.5, track.seconds - e.cut_start - e.cut_end)


# ------------------------------------------------------------------ export
def export_edited(ffmpeg: str, tracks: list[media.Track], titles: list[str], edits: list[ClipEdit], out: Path,
                  fmt: str = "mp4", height: int = 0, burn: bool = False, book: str = "", main_lang: str = "cze",
                  langs: list[LangTrack] = (), fade_ends: bool = False, fast: bool = False, music: str = "",
                  music_vol: int = 15, duck: bool = True, log=print, progress=lambda f: None, cancel=None) -> Path:
    """Upravený film do jednoho souboru: střih, přechody, filtry, text, další jazyky zvuku a titulků, kapitoly."""
    if not tracks:
        raise media.MediaError("Film nemá žádné kapitoly.")
    edits = list(edits) + [ClipEdit()] * (len(tracks) - len(edits))
    for t in tracks:
        if not t.seconds:
            t.seconds, t.meta = media.probe(ffmpeg, t.path)
        if not t.seconds:
            raise media.MediaError(f"Nepodařilo se zjistit délku videa {t.path.name}.")
    infos = [stream_info(ffmpeg, t.path) for t in tracks]
    w0, h0 = infos[0][0], infos[0][1]
    H = _even(height or (360 if fast else h0))
    W = _even(H * w0 / h0)
    langs = [lt for lt in langs if lt.audio or lt.subs]
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        inputs: list[str] = []
        graph: list[str] = []
        n_in = 0

        def add_input(*args) -> int:
            nonlocal n_in
            inputs.extend(args)
            n_in += 1
            return n_in - 1

        lens = [edited_length(t, e) for t, e in zip(tracks, edits)]
        # ---------------- video a hlavní zvuk každé kapitoly
        vids, auds = [], [[] for _ in range(1 + len(langs))]
        for i, (t, e, (_w, _h, has_a)) in enumerate(zip(tracks, edits, infos)):
            L = lens[i]
            s0 = min(e.cut_start, max(0.0, t.seconds - 0.5))
            k = add_input("-i", str(t.path.resolve()))
            fx = FILTERS[e.filter][1]
            graph.append(
                f"[{k}:v]trim=start={_num(s0)}:end={_num(s0 + L)},setpts=PTS-STARTPTS,"
                f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                f"fps={FPS},format=yuv420p,tpad=stop_mode=clone:stop=-1,trim=end={_num(L)},setpts=PTS-STARTPTS"
                + (f",{fx}" if fx else "") + f"[v{i}]")
            vlabel = f"v{i}"
            if e.text.strip():
                png = tmpd / f"text{i}.png"
                text_png(e.text, (W, H), e.text_pos, png)
                ts = min(max(0.0, e.text_start), max(0.0, L - 0.5))
                td = max(0.5, min(e.text_dur, L - ts))
                fd = min(0.4, td / 3)
                kt = add_input("-loop", "1", "-framerate", str(FPS), "-t", _num(td), "-i", str(png))
                graph.append(f"[{kt}:v]format=rgba,fade=t=in:st=0:d={_num(fd)}:alpha=1,"
                             f"fade=t=out:st={_num(td - fd)}:d={_num(fd)}:alpha=1,setpts=PTS-STARTPTS+{_num(ts)}/TB"
                             f"[t{i}]")
                graph.append(f"[v{i}][t{i}]overlay=0:0:eof_action=pass:enable='between(t,{_num(ts)},"
                             f"{_num(ts + td)})',format=yuv420p[vt{i}]")
                vlabel = f"vt{i}"
            vids.append(vlabel)
            vol = f",volume={_num(e.volume / 100)}" if e.volume != 100 else ""
            norm = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
            if has_a:
                graph.append(f"[{k}:a]atrim=start={_num(s0)}:end={_num(s0 + L)},asetpts=PTS-STARTPTS,{norm}{vol},"
                             f"apad,atrim=end={_num(L)}[a0_{i}]")
            else:
                ks = add_input("-f", "lavfi", "-t", _num(L), "-i", "anullsrc=r=48000:cl=stereo")
                graph.append(f"[{ks}:a]{norm},apad,atrim=end={_num(L)}[a0_{i}]")
            auds[0].append(f"a0_{i}")
            # ---------------- další jazyky: zvuk stejné kapitoly, tempo přizpůsobené délce obrazu
            for j, lt in enumerate(langs, 1):
                lab = f"a{j}_{i}"
                auds[j].append(lab)
                lc = _lang_clip(lt, t, i) if lt.audio else None
                if lc is not None and not lc.seconds:
                    lc.seconds, lc.meta = media.probe(ffmpeg, lc.path)
                if lc is not None and lc.seconds and stream_info(ffmpeg, lc.path)[2]:
                    r = lc.seconds / t.seconds
                    tempo = min(2.0, max(0.5, r))
                    kl = add_input("-i", str(lc.path.resolve()))
                    graph.append(f"[{kl}:a]atrim=start={_num(s0 * r)}:end={_num((s0 + L) * r)},asetpts=PTS-STARTPTS,"
                                 + (f"atempo={tempo:.4f}," if abs(tempo - 1) > 0.01 else "")
                                 + f"{norm}{vol},apad,atrim=end={_num(L)}[{lab}]")
                else:
                    ks = add_input("-f", "lavfi", "-t", _num(L), "-i", "anullsrc=r=48000:cl=stereo")
                    graph.append(f"[{ks}:a]{norm},apad,atrim=end={_num(L)}[{lab}]")
            # ---------------- zvuky na pozadí (déšť, kroky…) – do všech jazykových stop
            if e.sounds and sounds.bed(ffmpeg, add_input, graph, e.sounds, L, f"bed{i}"):
                n_a = 1 + len(langs)
                if n_a > 1:
                    graph.append(f"[bed{i}]asplit={n_a}" + "".join(f"[bed{i}c{j}]" for j in range(n_a)))
                for j in range(n_a):
                    src = auds[j][i]
                    sounds.mix_into(graph, src, f"bed{i}c{j}" if n_a > 1 else f"bed{i}", f"{src}s")
                    auds[j][i] = f"{src}s"

        # ---------------- spojení: střih nebo přechod
        starts = [0.0]
        cur_v, cur_a = vids[0], [a[0] for a in auds]
        cur_len = lens[0]
        for i in range(1, len(tracks)):
            e = edits[i - 1]
            d = min(max(0.2, e.trans_dur), lens[i - 1] / 2, lens[i] / 2) if e.transition != "none" else 0.0
            nv = f"cv{i}"
            if d:
                off = cur_len - d
                graph.append(f"[{cur_v}][{vids[i]}]xfade=transition={e.transition}:duration={_num(d)}:"
                             f"offset={_num(off)}[{nv}]")
            else:
                graph.append(f"[{cur_v}][{vids[i]}]concat=n=2:v=1:a=0[{nv}]")
            for j in range(len(auds)):
                na = f"ca{j}_{i}"
                if d:
                    graph.append(f"[{cur_a[j]}][{auds[j][i]}]acrossfade=d={_num(d)}[{na}]")
                else:
                    graph.append(f"[{cur_a[j]}][{auds[j][i]}]concat=n=2:v=0:a=1[{na}]")
                cur_a[j] = na
            starts.append(cur_len - d)
            cur_v = nv
            cur_len = cur_len - d + lens[i]
        total = cur_len

        # ---------------- titulky po jazycích
        subs: list[tuple[str, str]] = []  # (kód jazyka, text srt)
        main = []
        for i, (t, e) in enumerate(zip(tracks, edits)):
            s0 = e.cut_start
            main += _srt_for(t.path, 1.0, s0, s0 + lens[i], starts[i])
        if main:
            subs.append((main_lang, _srt_text(main)))
        for lt in langs:
            if not lt.subs:
                continue
            entries = []
            for i, (t, e) in enumerate(zip(tracks, edits)):
                lc = _lang_clip(lt, t, i)
                if lc is None:
                    continue
                if not lc.seconds:
                    lc.seconds, lc.meta = media.probe(ffmpeg, lc.path)
                f = (t.seconds / lc.seconds) if lc.seconds else 1.0
                entries += _srt_for(lc.path, f, e.cut_start, e.cut_start + lens[i], starts[i])
            if entries:
                subs.append((lt.lang, _srt_text(entries)))

        # ---------------- konec grafu: zatmívání, vypálené titulky
        vf = []
        if fade_ends:
            fd = min(1.0, total / 4)
            vf.append(f"fade=t=in:st=0:d={_num(fd)},fade=t=out:st={_num(total - fd)}:d={_num(fd)}")
        if burn and subs and subs[0][0] == main_lang:
            (tmpd / "vypalit.srt").write_text(subs.pop(0)[1], encoding="utf-8")
            vf.append("subtitles=vypalit.srt:force_style='FontSize=20,Outline=2,MarginV=24'")
        graph.append(f"[{cur_v}]" + (",".join(vf) if vf else "null") + "[vout]")
        if music:
            labs = sounds.music(ffmpeg, add_input, graph, music, music_vol, total, "hudba", len(auds))
            if labs:
                for j in range(len(auds)):
                    sounds.duck_mix(graph, cur_a[j], labs[j], duck, f"hm{j}")
                    cur_a[j] = f"hm{j}"
            else:
                log(f"⚠ Hudba {music} nebyla nalezena – film bude bez ní.")
        for j in range(len(auds)):
            af = (f"afade=t=in:st=0:d={_num(min(1.0, total / 4))},afade=t=out:st={_num(total - min(1.0, total / 4))}:"
                  f"d={_num(min(1.0, total / 4))}" if fade_ends else "anull")
            graph.append(f"[{cur_a[j]}]{af}[aout{j}]")

        # ---------------- kapitoly
        chap = tmpd / "kapitoly.txt"
        lines = [";FFMETADATA1", f"title={book}"]
        for i, title in enumerate(titles[:len(tracks)]):
            end = starts[i + 1] if i + 1 < len(tracks) else total
            clean = re.sub(r"([=;#\\\n])", r"\\\1", title)
            lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(starts[i] * 1000)}", f"END={int(end * 1000)}",
                      f"title={clean}"]
        chap.write_text("\n".join(lines) + "\n", encoding="utf-8")
        (tmpd / "graf.txt").write_text(";\n".join(graph), encoding="utf-8")

        # titulky a kapitoly jsou další vstupy (indexy za vstupy grafu)
        sub_first = n_in
        for k, (_code, text) in enumerate(subs):
            (tmpd / f"titulky{k}.srt").write_text(text, encoding="utf-8")
            inputs += ["-i", f"titulky{k}.srt"]
        inputs += ["-i", str(chap)]
        args = inputs + [_graph_option(ffmpeg), "graf.txt", "-map", "[vout]"]
        audio_langs = [main_lang] + [lt.lang for lt in langs]
        for j in range(len(auds)):
            args += ["-map", f"[aout{j}]"]
        for k in range(len(subs)):
            args += ["-map", f"{sub_first + k}:s:0"]
        args += ["-map_metadata", "-1", "-map_chapters", str(sub_first + len(subs))]
        if fmt == "webm":
            args += ["-c:v", "libvpx-vp9", "-crf", "36" if fast else "33", "-b:v", "0", "-row-mt", "1",
                     "-deadline", "realtime" if fast else "good", "-cpu-used", "8" if fast else "4",
                     "-c:a", "libopus", "-b:a", "96k"]
        else:
            args += ["-c:v", "libx264", "-preset", "ultrafast" if fast else "veryfast", "-crf", "28" if fast else "21",
                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
        if subs:
            args += ["-c:s", {"mp4": "mov_text", "mkv": "srt", "webm": "webvtt"}[fmt]]
        for j, code in enumerate(audio_langs):
            args += [f"-metadata:s:a:{j}", f"language={code}", f"-metadata:s:a:{j}",
                     f"title={LANGUAGES.get(code, code)}", f"-disposition:a:{j}", "default" if j == 0 else "0"]
        for k, (code, _text) in enumerate(subs):
            args += [f"-metadata:s:s:{k}", f"language={code}", f"-metadata:s:s:{k}",
                     f"title={LANGUAGES.get(code, code)}", f"-disposition:s:{k}", "0"]
        args += ["-metadata", f"title={book}"] + (["-movflags", "+faststart"] if fmt == "mp4" else [])
        n_tr = sum(1 for e in edits[:len(tracks) - 1] if e.transition != "none")
        log(f"🎬 Střih: {len(tracks)} kapitol, {n_tr} přechodů, {len(audio_langs)} zvukové stopy, "
            f"{len(subs)} titulky → {out.name}")
        media.run_ffmpeg(ffmpeg, args + [str(out)], total, progress, cancel, cwd=tmp)
    progress(1.0)
    return out


def export_edited_parts(ffmpeg: str, tracks, titles, edits, out_dir: Path, fmt: str, **kw) -> list[Path]:
    """Upravené kapitoly každá zvlášť (bez přechodů mezi nimi) – soubory „NN Název.přípona“."""
    import audiobook as ab

    ext = media.VIDEO_FORMATS[fmt][1]
    progress = kw.pop("progress", lambda f: None)
    total = sum(edited_length(t, e) for t, e in zip(tracks, edits)) or 1.0
    files, done = [], 0.0
    for k, (t, title, e) in enumerate(zip(tracks, titles, edits), 1):
        one = ClipEdit.from_dict({**e.to_dict(), "transition": "none"})
        L = edited_length(t, e)
        out = Path(out_dir) / f"{k:02d} {ab.safe_name(title)}{ext}"
        export_edited(ffmpeg, [t], [title], [one], out, fmt, book=f"{k}. {title}",
                      progress=lambda f, d=done, s=L: progress((d + f * s) / total), **kw)
        done += L
        files.append(out)
    progress(1.0)
    return files
