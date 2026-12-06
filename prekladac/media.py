"""Hotové audioknihy a filmy: načtení složky, úpravy (pořadí, názvy, odebrání, obálka) a uložení do jiných formátů.

Převody a spojování dělá FFmpeg (stejný jako pro obrázkový film). Uložení změn u MP3 (názvy, čísla stop, obálka)
jde i bez FFmpeg – štítek ID3 zapíše program sám.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import audiobook as ab
import film

AUDIO_EXT = (".mp3", ".m4b", ".m4a", ".ogg", ".opus", ".flac", ".wav")
VIDEO_EXT = (".mp4", ".mkv", ".webm", ".mov")

# formát: (popis, přípona, parametry kodéru, umí obálku, umí kapitoly)
AUDIO_FORMATS = {
    "mp3": ("MP3 – přehraje všechno", ".mp3", ["-c:a", "libmp3lame"], True, True),
    "m4b": ("M4B – audiokniha s kapitolami (jeden soubor, Apple Knihy, Smart AudioBook Player…)", ".m4b",
            ["-c:a", "aac"], True, True),
    "m4a": ("M4A (AAC) – menší soubory, stejná kvalita", ".m4a", ["-c:a", "aac"], True, True),
    "opus": ("Opus – nejmenší soubory (Android, VLC)", ".opus", ["-c:a", "libopus", "-vbr", "on"], False, True),
    "flac": ("FLAC – bezztrátově (velké soubory)", ".flac", ["-c:a", "flac"], True, True),
    "wav": ("WAV – nekomprimovaný zvuk (pro další úpravy)", ".wav", ["-c:a", "pcm_s16le"], False, False),
}
AUDIO_BITRATES = (64, 96, 128, 192)
VIDEO_FORMATS = {
    "mp4": ("MP4 (H.264) – přehraje všechno, YouTube", ".mp4"),
    "mkv": ("MKV (H.264) – titulky i kapitoly, VLC a televize", ".mkv"),
    "webm": ("WebM (VP9) – pro web, menší, ale pomalé kódování", ".webm"),
}
VIDEO_HEIGHTS = (0, 1080, 720, 480)  # 0 = původní


class MediaError(Exception):
    pass


@dataclass
class Track:
    path: Path
    title: str
    seconds: float = 0.0
    meta: dict = field(default_factory=dict)

    @property
    def number(self) -> int | None:
        """Číslo kapitoly z názvu souboru („03 Název.mp3“ → 3)."""
        m = re.match(r"(\d{1,3})\s", self.path.name)
        return int(m.group(1)) if m else None


def _title_from_name(path: Path) -> str:
    return re.sub(r"^\d{1,3}\s+", "", path.stem).strip() or path.stem


# ------------------------------------------------------------------ čtení
def probe(ffmpeg: str | None, path: Path) -> tuple[float, dict]:
    """(délka v s, štítky souboru) z výpisu „ffmpeg -i“; bez FFmpeg (0, {})."""
    if not ffmpeg:
        return 0.0, {}
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, creationflags=film._NO_WINDOW)
    text = r.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    seconds = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    meta, block = {}, text.split("Duration:", 1)[0]
    for line in block.splitlines():
        mm = re.match(r"\s{4}(\w+)\s*:\s?(.*)$", line)
        if mm and mm.group(1).lower() not in meta:
            meta[mm.group(1).lower()] = mm.group(2).strip()
    return seconds, meta


def load_folder(folder: str | Path, kind: str, ffmpeg: str | None = None) -> list[Track]:
    """Soubory audioknihy / filmu ve složce – v pořadí ze seznamu skladeb .m3u, jinak podle názvu."""
    folder = Path(folder)
    exts = AUDIO_EXT if kind == "audio" else VIDEO_EXT
    files = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts), key=lambda p: p.name)
    m3u = next(iter(sorted(folder.glob("*.m3u"))), None) if kind == "audio" else None
    if m3u:
        order = [ln.strip() for ln in m3u.read_text(encoding="utf-8", errors="replace").splitlines()
                 if ln.strip() and not ln.startswith("#")]
        rank = {name: i for i, name in enumerate(order)}
        files.sort(key=lambda p: (rank.get(p.name, len(rank)), p.name))
    out = []
    for p in files:
        seconds, meta = probe(ffmpeg, p)
        title = meta.get("title") or _title_from_name(p)
        title = re.sub(r"^\d{1,3}\.\s+", "", title)  # „3. Název“ ze štítku audioknihy → „Název“
        out.append(Track(p, title, seconds, meta))
    if not out:
        raise MediaError("Ve složce nejsou žádné " + ("zvukové soubory (MP3, M4B, WAV…)." if kind == "audio"
                                                      else "videa (MP4, MKV, WebM)."))
    return out


def fmt_time(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# ------------------------------------------------------------------ MP3 bez FFmpeg
def strip_id3(data: bytes) -> bytes:
    """MP3 bez štítku ID3v2 na začátku (a bez ID3v1 na konci)."""
    if data[:3] == b"ID3" and len(data) > 10:
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        data = data[10 + size + (10 if data[5] & 0x10 else 0):]
    if len(data) > 128 and data[-128:-125] == b"TAG":
        data = data[:-128]
    return data


def retag_mp3(path: Path, title: str, author: str, book: str, track: int, total: int, cover: bytes | None) -> None:
    audio = strip_id3(path.read_bytes())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(ab.id3_tag(title, author, book, track, total, cover) + audio)
    tmp.replace(path)


def mp3_cover(path: Path) -> bytes | None:
    """Obálka (APIC) ze štítku ID3v2.3/2.4."""
    data = path.read_bytes()[:4_000_000]
    if data[:3] != b"ID3":
        return None
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    pos, end, v4 = 10, 10 + size, data[3] == 4
    while pos + 10 <= end:
        fid, raw = data[pos:pos + 4], data[pos + 4:pos + 8]
        n = ((raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]) if v4 else int.from_bytes(raw, "big")
        if not fid.strip(b"\x00") or n <= 0:
            break
        body = data[pos + 10:pos + 10 + n]
        if fid == b"APIC":
            i = body.index(b"\x00", 1) + 2  # kódování, MIME\0, typ obrázku
            enc = body[0]
            term = b"\x00\x00" if enc in (1, 2) else b"\x00"
            j = body.index(term, i)
            j += len(term)
            if enc in (1, 2) and (j - i) % 2:
                j += 1
            return body[j:]
        pos += 10 + n
    return None


# ------------------------------------------------------------------ FFmpeg
def run_ffmpeg(ffmpeg: str, args: list[str], total: float = 0.0, progress=lambda f: None, cancel=None,
               cwd: str | None = None) -> None:
    """Spustí FFmpeg s průběhem (podle času výstupu) a možností zastavit."""
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostats", "-loglevel", "error", "-progress", "pipe:1"] + args
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, cwd=cwd, creationflags=film._NO_WINDOW)
        try:
            for line in proc.stdout:
                if cancel is not None and cancel.is_set():
                    raise ab.AudiobookError("Zastaveno.")
                if total and line.startswith(b"out_time_us="):
                    try:
                        progress(min(1.0, int(line.split(b"=")[1]) / 1e6 / total))
                    except ValueError:
                        pass
            code = proc.wait()
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        if code:
            err.seek(0)
            msg = err.read().decode("utf-8", "replace").strip().splitlines()[-3:]
            raise MediaError("FFmpeg skončil chybou: " + " ".join(msg))


def _chapters_file(path: Path, tracks: list[Track], titles: list[str]) -> None:
    lines, t = [";FFMETADATA1"], 0.0
    for tr, title in zip(tracks, titles):
        end = t + tr.seconds
        clean = re.sub(r"([=;#\\\n])", r"\\\1", title)
        lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(t * 1000)}", f"END={int(end * 1000)}", f"title={clean}"]
        t = end
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _meta_args(title: str, author: str, album: str, track: str = "", genre: str = "") -> list[str]:
    out = ["-metadata", f"title={title}", "-metadata", f"artist={author}", "-metadata", f"album={album}"]
    if track:
        out += ["-metadata", f"track={track}"]
    if genre:
        out += ["-metadata", f"genre={genre}"]
    return out


def export_audio(ffmpeg: str, tracks: list[Track], titles: list[str], out_dir: Path, fmt: str, bitrate: int,
                 single: bool, book: str, author: str, cover: bytes | None, log=print, progress=lambda f: None,
                 cancel=None) -> list[Path]:
    """Audiokniha do zvoleného formátu: po kapitolách, nebo jeden soubor s kapitolami (M4B vždy jeden)."""
    desc, ext, codec, can_cover, can_chapters = AUDIO_FORMATS[fmt]
    single = single or fmt == "m4b"
    rate_args = [] if fmt in ("flac", "wav") else ["-b:a", f"{bitrate}k"]
    out_dir.mkdir(parents=True, exist_ok=True)
    total = sum(t.seconds for t in tracks) or 0.0
    files: list[Path] = []
    with tempfile.TemporaryDirectory() as tmp:
        cover_args: list[str] = []
        cover_path = None
        if cover and can_cover:
            cover_path = Path(tmp) / ("obalka.png" if cover[:4] == b"\x89PNG" else "obalka.jpg")
            cover_path.write_bytes(cover)
        if single:
            out = out_dir / f"{ab.safe_name(book)}{ext}"
            args: list[str] = []
            for t in tracks:
                args += ["-i", str(t.path)]
            n = len(tracks)
            chap = Path(tmp) / "kapitoly.txt"
            _chapters_file(chap, tracks, titles)
            args += ["-i", str(chap)]
            if cover_path:
                args += ["-i", str(cover_path)]
            parts = "".join(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono[a{i}];" for i in range(n))
            args += ["-filter_complex", parts + "".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[out]",
                     "-map", "[out]"]
            if can_chapters:
                args += ["-map_metadata", "-1", "-map_chapters", str(n)]
            if cover_path:
                args += ["-map", f"{n + 1}:v", "-c:v", "copy" if fmt != "flac" else "png",
                         "-disposition:v:0", "attached_pic"]
            args += codec + rate_args + _meta_args(book, author, book, genre="Audiobook")
            if fmt in ("m4b", "m4a"):
                args += ["-movflags", "+faststart"]
            log(f"🎧 Ukládám jeden soubor {out.name}…")
            run_ffmpeg(ffmpeg, args + [str(out)], total, progress, cancel)
            files.append(out)
        else:
            done = 0.0
            for k, (t, title) in enumerate(zip(tracks, titles), 1):
                out = out_dir / f"{k:02d} {ab.safe_name(title)}{ext}"
                log(f"🎧 {out.name}")
                args = ["-i", str(t.path)]
                if cover_path:
                    args += ["-i", str(cover_path), "-map", "0:a", "-map", "1:v", "-c:v",
                             "copy" if fmt != "flac" else "png", "-disposition:v:0", "attached_pic"]
                else:
                    args += ["-map", "0:a"]
                if fmt == "mp3":
                    args += ["-id3v2_version", "3"]
                args += codec + rate_args + _meta_args(f"{k}. {title}", author, book, f"{k}/{len(tracks)}",
                                                       "Audiobook")
                run_ffmpeg(ffmpeg, args + [str(out)], t.seconds,
                           lambda f, d=done: progress((d + f * t.seconds) / total) if total else None, cancel)
                done += t.seconds
                files.append(out)
            if fmt != "wav":
                write_m3u(out_dir, book, files)
    progress(1.0)
    return files


def write_m3u(folder: Path, book: str, files: list[Path]) -> Path:
    for old in folder.glob("*.m3u"):
        old.unlink()
    p = folder / f"{ab.safe_name(book)}.m3u"
    p.write_text("#EXTM3U\n" + "".join(f"#EXTINF:-1,{f.stem}\n{f.name}\n" for f in files), encoding="utf-8")
    return p


def _shift_srt(text: str, offset: float) -> list[tuple[float, float, str]]:
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        if len(lines) < 2:
            continue
        m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", lines[1])
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        out.append((a + offset, b + offset, "\n".join(lines[2:])))
    return out


def merged_srt(tracks: list[Track]) -> str:
    """Titulky všech kapitol do jednoho souboru (časy posunuté o délky předchozích kapitol)."""
    entries, t = [], 0.0
    for tr in tracks:
        srt = tr.path.with_suffix(".srt")
        if srt.is_file():
            entries += _shift_srt(srt.read_text(encoding="utf-8", errors="replace"), t)
        t += tr.seconds
    return "".join(f"{i}\n{film._srt_time(a)} --> {film._srt_time(b)}\n{c}\n\n" for i, (a, b, c) in enumerate(entries, 1))


def export_video(ffmpeg: str, tracks: list[Track], titles: list[str], out_dir: Path, fmt: str, height: int,
                 single: bool, burn: bool, book: str, log=print, progress=lambda f: None, cancel=None) -> list[Path]:
    """Film do zvoleného formátu a rozlišení, po kapitolách nebo jeden soubor s kapitolami; titulky přibalené
    (vedlejší .srt) nebo vypálené do obrazu."""
    _desc, ext = VIDEO_FORMATS[fmt]
    out_dir.mkdir(parents=True, exist_ok=True)
    total = sum(t.seconds for t in tracks) or 0.0
    vcodec = (["-c:v", "libvpx-vp9", "-crf", "33", "-b:v", "0", "-row-mt", "1", "-deadline", "good", "-cpu-used", "4"]
              if fmt == "webm" else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p"])
    acodec = ["-c:a", "libopus", "-b:a", "96k"] if fmt == "webm" else ["-c:a", "aac", "-b:a", "160k"]
    scodec = {"mp4": "mov_text", "mkv": "srt", "webm": "webvtt"}[fmt]
    files: list[Path] = []

    def one(inputs: list[str], srt_text: str, out: Path, seconds: float, title: str, chapters: Path | None, base):
        with tempfile.TemporaryDirectory() as tmp:
            args = list(inputs)
            vf = []
            if height:
                vf.append(f"scale=-2:{height}")
            has_srt = bool(srt_text.strip())
            if has_srt:
                (Path(tmp) / "titulky.srt").write_text(srt_text, encoding="utf-8")
            if burn and has_srt:
                vf.append("subtitles=titulky.srt:force_style='FontSize=20,Outline=2,MarginV=24'")
            n_in = inputs.count("-i")
            maps = ["-map", "0:v:0", "-map", "0:a:0"]
            if has_srt and not burn:
                args += ["-i", "titulky.srt"]
                maps += ["-map", f"{n_in}:s:0"]
                n_in += 1
            if chapters:
                args += ["-i", str(chapters)]
                maps += ["-map_chapters", str(n_in)]
            args += maps + (["-vf", ",".join(vf)] if vf else []) + vcodec + acodec
            if has_srt and not burn:
                args += ["-c:s", scodec, "-metadata:s:s:0", "language=cze"]
            args += ["-metadata", f"title={title}"] + (["-movflags", "+faststart"] if fmt == "mp4" else [])
            run_ffmpeg(ffmpeg, args + [str(out.resolve())], seconds, base, cancel, cwd=tmp)

    if single:
        out = out_dir / f"{ab.safe_name(book)}{ext}"
        with tempfile.TemporaryDirectory() as tmp:
            lst = Path(tmp) / "seznam.txt"
            quoted = (t.path.resolve().as_posix().replace("'", "'\\''") for t in tracks)
            lst.write_text("".join(f"file '{q}'\n" for q in quoted), encoding="utf-8")
            chap = Path(tmp) / "kapitoly.txt"
            _chapters_file(chap, tracks, titles)
            log(f"🎬 Ukládám jeden film {out.name}…")
            one(["-f", "concat", "-safe", "0", "-i", str(lst)], merged_srt(tracks), out, total, book, chap, progress)
        files.append(out)
    else:
        done = 0.0
        for k, (t, title) in enumerate(zip(tracks, titles), 1):
            out = out_dir / f"{k:02d} {ab.safe_name(title)}{ext}"
            log(f"🎬 {out.name}")
            srt = t.path.with_suffix(".srt")
            text = srt.read_text(encoding="utf-8", errors="replace") if srt.is_file() else ""
            one(["-i", str(t.path.resolve())], text, out, t.seconds, f"{k}. {title}", None,
                lambda f, d=done, s=t.seconds: progress((d + f * s) / total) if total else None)
            if text and not burn:
                out.with_suffix(".srt").write_text(text, encoding="utf-8")
            done += t.seconds
            files.append(out)
    progress(1.0)
    return files


# ------------------------------------------------------------------ uložení změn na místě
def apply_changes(ffmpeg: str | None, folder: Path, tracks: list[Track], titles: list[str], removed: list[Track],
                  kind: str, book: str, author: str, cover: bytes | None, cover_changed: bool) -> list[Path]:
    """Pořadí, názvy a odebrané kapitoly do souborů ve složce: soubory „NN Název.přípona“, štítky, seznam .m3u.
    Odebrané soubory se smažou (i s titulky .srt)."""
    for t in removed:
        t.path.unlink(missing_ok=True)
        t.path.with_suffix(".srt").unlink(missing_ok=True)
    total = len(tracks)
    staged = []
    for k, (t, title) in enumerate(zip(tracks, titles), 1):  # nejdřív dočasné názvy – pořadí se může prohodit
        tmp = t.path.with_name(f".prejmenovani-{k}{t.path.suffix}")
        t.path.replace(tmp)
        srt = t.path.with_suffix(".srt")
        if srt.is_file():
            srt.replace(tmp.with_suffix(".srt"))
        staged.append((tmp, title, k))
    files = []
    for tmp, title, k in staged:
        dst = folder / f"{k:02d} {ab.safe_name(title)}{tmp.suffix}"
        tmp.replace(dst)
        if tmp.with_suffix(".srt").is_file():
            tmp.with_suffix(".srt").replace(dst.with_suffix(".srt"))
        shown = f"{k}. {title}"
        if dst.suffix.lower() == ".mp3":
            keep = cover if cover_changed else mp3_cover(dst)
            retag_mp3(dst, shown, author, book, k, total, keep)
        elif ffmpeg and dst.suffix.lower() != ".wav":
            out = dst.with_name(".stitky-" + dst.name)
            args = ["-i", str(dst), "-map", "0", "-c", "copy"] + _meta_args(shown, author, book, f"{k}/{total}")
            run_ffmpeg(ffmpeg, args + [str(out)])
            out.replace(dst)
        files.append(dst)
    if kind == "audio":
        write_m3u(folder, book, files)
    return files


def has_libass(ffmpeg: str) -> bool:
    r = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, creationflags=film._NO_WINDOW)
    return b" subtitles " in r.stdout

