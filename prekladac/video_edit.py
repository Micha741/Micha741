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
    cuts: list = field(default_factory=list)    # vystřižené úseky uvnitř kapitoly: [[od, do]] (s v originálu)
    boxes: list = field(default_factory=list)   # políčka v obraze: [{kind, start, dur, text, image, x, y, w, h, bg}]
    subs: list = field(default_factory=list)    # vlastní titulky: [{start, dur, text}] (s v originálu)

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
        e.cuts = clean_cuts(e.cuts)
        e.boxes = clean_boxes(e.boxes)
        e.subs = clean_subs(e.subs)
        return e

    def summary(self) -> str:
        """Krátký popis do tabulky (symboly)."""
        out = []
        if self.cut_start or self.cut_end or self.cuts:
            out.append("✂")
        if self.filter != "none":
            out.append("🎨")
        if self.text.strip():
            out.append("T")
        if self.boxes:
            out.append("▭")
        if self.subs:
            out.append("💬")
        if self.volume != 100:
            out.append("🔇" if self.volume == 0 else "🔊")
        if self.sounds:
            out.append("🔉")
        if self.transition != "none":
            out.append("⇢")
        return " ".join(out)


def _f(x, default=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def clean_cuts(cuts) -> list[list[float]]:
    """Vystřižené úseky seřazené a sloučené (překrývající se spojí)."""
    out: list[list[float]] = []
    for c in sorted(([max(0.0, _f(c[0])), _f(c[1])] for c in cuts or []
                     if isinstance(c, (list, tuple)) and len(c) == 2), key=lambda c: c[0]):
        if c[1] - c[0] < 0.04:
            continue
        if out and c[0] <= out[-1][1] + 0.001:
            out[-1][1] = max(out[-1][1], c[1])
        else:
            out.append([round(c[0], 3), round(c[1], 3)])
    return out


def clean_boxes(boxes) -> list[dict]:
    """Políčka v obraze: kind text/image, čas v originálu kapitoly, poloha a velikost jako zlomek obrazu (0–1)."""
    out = []
    for b in boxes or []:
        if not isinstance(b, dict):
            continue
        kind = "image" if b.get("kind") == "image" else "text"
        w = min(1.0, max(0.03, _f(b.get("w"), 0.5)))
        h = min(1.0, max(0.03, _f(b.get("h"), 0.2)))
        out.append({"kind": kind, "start": max(0.0, _f(b.get("start"))), "dur": max(0.2, _f(b.get("dur"), 4.0)),
                    "text": str(b.get("text") or ""), "image": str(b.get("image") or ""),
                    "x": min(1.0 - w, max(0.0, _f(b.get("x"), 0.25))), "y": min(1.0 - h, max(0.0, _f(b.get("y"), 0.7))),
                    "w": w, "h": h, "bg": bool(b.get("bg", kind == "text"))})
    return out


def clean_subs(subs) -> list[dict]:
    out = [{"start": max(0.0, _f(s.get("start"))), "dur": max(0.2, _f(s.get("dur"), 3.0)),
            "text": str(s.get("text") or "").strip()} for s in subs or [] if isinstance(s, dict)]
    return sorted((s for s in out if s["text"]), key=lambda s: s["start"])


def text_box(e: ClipEdit) -> ClipEdit:
    """Starý „Text v obraze“ (text, pozice, od, na) převede na políčko – nové úpravy pracují jen s políčky."""
    if not e.text.strip():
        return e
    y = {"top": 0.05, "center": 0.4}.get(e.text_pos, 0.75)
    box = {"kind": "text", "start": e.cut_start + e.text_start, "dur": e.text_dur, "text": e.text.strip(),
           "x": 0.07, "y": y, "w": 0.86, "h": 0.2, "bg": True}
    d = e.to_dict()
    for k in ("text", "text_pos", "text_start", "text_dur"):
        d.pop(k, None)
    d["boxes"] = [box] + list(e.boxes)
    return ClipEdit.from_dict(d)


# ------------------------------------------------------------------ časy po střihu
def keep_ranges(seconds: float, e: ClipEdit) -> list[tuple[float, float]]:
    """Úseky originálu kapitoly, které zůstanou (bez oříznutého začátku, konce a vystřižených míst)."""
    seconds = max(0.5, seconds)
    a = min(max(0.0, e.cut_start), seconds - 0.5)
    b = max(a + 0.5, seconds - max(0.0, e.cut_end))
    out, cur = [], a
    for c0, c1 in clean_cuts(e.cuts):
        if c1 <= cur or c0 >= b:
            continue
        if c0 - cur >= 0.04:
            out.append((cur, c0))
        cur = max(cur, c1)
    if b - cur >= 0.04:
        out.append((cur, b))
    return out or [(a, min(b, a + 0.5))]


def out_time(ranges, t: float) -> float:
    """Čas v originálu → čas v upravené kapitole (ve vystřiženém místě = jeho konec)."""
    acc = 0.0
    for a, b in ranges:
        if t <= a:
            return acc
        if t <= b:
            return acc + t - a
        acc += b - a
    return acc


def src_time(ranges, t: float) -> float:
    """Čas v upravené kapitole → čas v originálu."""
    acc = 0.0
    for a, b in ranges:
        if t <= acc + (b - a):
            return a + max(0.0, t - acc)
        acc += b - a
    return ranges[-1][1] if ranges else t


def out_span(ranges, a: float, b: float) -> tuple[float, float] | None:
    """Úsek originálu (od, do) → úsek v upravené kapitole; None, když z něj nic nezůstalo."""
    oa, ob = out_time(ranges, a), out_time(ranges, b)
    return (oa, ob) if ob - oa >= 0.05 else None


def cut(e: ClipEdit, seconds: float, a: float, b: float) -> ClipEdit:
    """Vystřihne úsek a–b (s v originálu): u začátku nebo konce kapitoly ořízne, jinak přidá vystřižené místo."""
    a, b = max(0.0, min(a, b)), min(seconds, max(a, b))
    d = e.to_dict()
    ranges = keep_ranges(seconds, e)
    if a <= ranges[0][0] + 0.05:
        d["cut_start"] = max(e.cut_start, b)
    elif b >= ranges[-1][1] - 0.05:
        d["cut_end"] = max(e.cut_end, seconds - a)
    else:
        d["cuts"] = list(e.cuts) + [[a, b]]
    n = ClipEdit.from_dict(d)
    a0, b0 = n.cut_start, seconds - n.cut_end
    inner = sum(max(0.0, min(y, b0) - max(x, a0)) for x, y in n.cuts)
    if b0 - a0 - inner < 0.5:
        raise ValueError("Z kapitoly by nic nezbylo.")
    return n


def uncut(e: ClipEdit, seconds: float, t: float) -> ClipEdit:
    """Vrátí vystřižené místo (nebo oříznutý začátek či konec), ve kterém leží čas t."""
    d = e.to_dict()
    if t < e.cut_start:
        d.pop("cut_start", None)
    elif t > seconds - e.cut_end:
        d.pop("cut_end", None)
    else:
        d["cuts"] = [c for c in e.cuts if not (c[0] <= t <= c[1])]
    return ClipEdit.from_dict(d)


def removed(seconds: float, e: ClipEdit) -> list[tuple[float, float]]:
    """Vystřižené úseky originálu (i oříznutý začátek a konec) – pro kreslení na časové ose."""
    out, cur = [], 0.0
    for a, b in keep_ranges(seconds, e):
        if a - cur > 0.001:
            out.append((cur, a))
        cur = b
    if seconds - cur > 0.001:
        out.append((cur, seconds))
    return out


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


def _wrap(d, text: str, font, width: float) -> list[str]:
    lines: list[str] = []
    for para in text.strip().splitlines() or [""]:
        cur = ""
        for word in para.split():
            test = (cur + " " + word).strip()
            if cur and d.textlength(test, font=font) > width:
                lines.append(cur)
                cur = word
            else:
                cur = test
        lines.append(cur)
    return lines


def resolve_image(image: str, base: Path | None) -> Path:
    p = Path(image)
    return p if p.is_absolute() or base is None else Path(base) / p


def box_png(box: dict, size: tuple[int, int], path: Path, base: Path | None = None) -> None:
    """Políčko přes celý obraz (průhledné PNG): text na poloprůhledném podkladu, nebo obrázek vepsaný do políčka."""
    from PIL import Image, ImageDraw

    import book_images

    W, H = size
    x, y = int(box["x"] * W), int(box["y"] * H)
    bw, bh = max(4, int(box["w"] * W)), max(4, int(box["h"] * H))
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if box.get("bg"):
        d.rounded_rectangle((x, y, x + bw, y + bh), radius=max(2, min(bw, bh) // 8), fill=(0, 0, 0, 140))
    if box.get("kind") == "image":
        try:
            with Image.open(resolve_image(box.get("image", ""), base)) as src:
                pic = src.convert("RGBA")
            k = min(bw / pic.width, bh / pic.height)
            pic = pic.resize((max(1, int(pic.width * k)), max(1, int(pic.height * k))), Image.LANCZOS)
            im.alpha_composite(pic, (x + (bw - pic.width) // 2, y + (bh - pic.height) // 2))
        except OSError:
            pass
    elif box.get("text", "").strip():
        fs = max(8, int(bh * 0.7))
        while True:
            font = book_images._font(fs)
            lines = _wrap(d, box["text"], font, bw * 0.92)
            lh = int(fs * 1.2)
            if fs <= 8 or (lh * len(lines) <= bh * 0.92
                           and max(d.textlength(ln, font=font) for ln in lines) <= bw * 0.96):
                break
            fs = max(8, int(fs * 0.88))
        ty = y + (bh - lh * len(lines)) // 2
        for i, ln in enumerate(lines):
            tx = x + (bw - int(d.textlength(ln, font=font))) // 2
            d.text((tx, ty + i * lh), ln, font=font, fill=(255, 255, 255, 255), stroke_width=max(1, fs // 16),
                   stroke_fill=(0, 0, 0, 255))
    im.save(path)


def _srt_for(path: Path, factor: float, ranges, offset: float) -> list[tuple[float, float, str]]:
    """Titulky kapitoly: časy × factor (jiný jazyk má jinak dlouhou kapitolu), převedené na časy po střihu."""
    srt = path.with_suffix(".srt")
    if not srt.is_file():
        return []
    out = []
    for a, b, text in media._shift_srt(srt.read_text(encoding="utf-8", errors="replace"), 0.0):
        span = out_span(ranges, a * factor, b * factor)
        if span:
            out.append((span[0] + offset, span[1] + offset, text))
    return out


def _gaps_expr(ranges) -> str:
    """Výraz pro select/aselect: vynechá vystřižená místa mezi úseky (časy od začátku prvního úseku)."""
    s0 = ranges[0][0]
    parts = [f"between(t,{_num(b - s0)},{_num(a2 - s0)})" for (_a, b), (a2, _b) in zip(ranges, ranges[1:])]
    return "+".join(parts)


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
    return max(0.5, sum(b - a for a, b in keep_ranges(track.seconds, e)))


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

        rngs = [keep_ranges(t.seconds, e) for t, e in zip(tracks, edits)]
        lens = [max(0.5, sum(b - a for a, b in r)) for r in rngs]
        # ---------------- video a hlavní zvuk každé kapitoly
        vids, auds = [], [[] for _ in range(1 + len(langs))]
        for i, (t, e, (_w, _h, has_a)) in enumerate(zip(tracks, edits, infos)):
            L, rg = lens[i], rngs[i]
            s0, s1 = rg[0][0], rg[-1][1]
            gaps = _gaps_expr(rg)
            vsel = f",select='not({gaps})',setpts=N/{FPS}/TB" if gaps else ""
            asel = f",aselect='not({gaps})',asetpts=N/SR/TB" if gaps else ""
            k = add_input("-i", str(t.path.resolve()))
            fx = FILTERS[e.filter][1]
            graph.append(
                f"[{k}:v]trim=start={_num(s0)}:end={_num(s1)},setpts=PTS-STARTPTS,"
                f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                f"fps={FPS},format=yuv420p{vsel},tpad=stop_mode=clone:stop=-1,trim=end={_num(L)},setpts=PTS-STARTPTS"
                + (f",{fx}" if fx else "") + f"[v{i}]")
            vlabel = f"v{i}"
            overlays = []                                   # (png, od, na) v čase upravené kapitoly
            if e.text.strip():
                png = tmpd / f"text{i}.png"
                text_png(e.text, (W, H), e.text_pos, png)
                ts = min(max(0.0, e.text_start), max(0.0, L - 0.5))
                overlays.append((png, ts, max(0.5, min(e.text_dur, L - ts))))
            for n, box in enumerate(e.boxes):
                span = out_span(rg, box["start"], box["start"] + box["dur"])
                if not span or span[1] - span[0] < 0.2:
                    continue
                png = tmpd / f"box{i}_{n}.png"
                box_png(box, (W, H), png, t.path.parent)
                overlays.append((png, span[0], span[1] - span[0]))
            for n, (png, ts, td) in enumerate(overlays):
                fd = min(0.4, td / 3)
                kt = add_input("-loop", "1", "-framerate", str(FPS), "-t", _num(td), "-i", str(png))
                graph.append(f"[{kt}:v]format=rgba,fade=t=in:st=0:d={_num(fd)}:alpha=1,"
                             f"fade=t=out:st={_num(td - fd)}:d={_num(fd)}:alpha=1,setpts=PTS-STARTPTS+{_num(ts)}/TB"
                             f"[t{i}_{n}]")
                graph.append(f"[{vlabel}][t{i}_{n}]overlay=0:0:eof_action=pass:enable='between(t,{_num(ts)},"
                             f"{_num(ts + td)})',format=yuv420p[vt{i}_{n}]")
                vlabel = f"vt{i}_{n}"
            vids.append(vlabel)
            vol = f",volume={_num(e.volume / 100)}" if e.volume != 100 else ""
            norm = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
            if has_a:
                graph.append(f"[{k}:a]atrim=start={_num(s0)}:end={_num(s1)},asetpts=PTS-STARTPTS,{norm}{asel}{vol},"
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
                    graph.append(f"[{kl}:a]atrim=start={_num(s0 * r)}:end={_num(s1 * r)},asetpts=PTS-STARTPTS,"
                                 + (f"atempo={tempo:.4f}," if abs(tempo - 1) > 0.01 else "")
                                 + f"{norm}{asel}{vol},apad,atrim=end={_num(L)}[{lab}]")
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
            own = []
            for sub in e.subs:
                span = out_span(rngs[i], sub["start"], sub["start"] + sub["dur"])
                if span:
                    own.append((span[0] + starts[i], span[1] + starts[i], sub["text"]))
            main += sorted(_srt_for(t.path, 1.0, rngs[i], starts[i]) + own)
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
                entries += _srt_for(lc.path, f, rngs[i], starts[i])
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
