"""Přepis řeči na text (Whisper, zdarma a bez internetu – program whisper.cpp).

Pro audioknihu, ke které nemáte text: z MP3 / M4B / WAV… vznikne kniha (*.kniha.json) s kapitolami a z ní pak komiks
nebo obrázkový film s titulky. Program whisper-cli.exe a model řeči se stáhnou při prvním použití.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

import film
import image_ai as iai

RELEASES_API = "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=15"
ASSETS = ("whisper-bin-x64.zip", "whisper-blas-bin-x64.zip")  # bez grafiky, funguje všude
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{}.bin"
MODELS = {  # klíč: (popis, přibližná velikost)
    "small": ("Rychlejší (model small, asi 0,5 GB)", "0,5 GB"),
    "large-v3-turbo": ("Přesnější (model large-v3-turbo, asi 1,6 GB)", "1,6 GB"),
}
PARA_PAUSE = 1.2      # s ticha → nový odstavec
PARA_SENTENCES = 6    # nejvýš vět v odstavci


class TranscribeError(Exception):
    pass


def whisper_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / "Prekladac" / "whisper"


def whisper_exe() -> Path | None:
    d = whisper_dir()
    if not d.is_dir():
        return None
    for name in ("whisper-cli.exe", "main.exe", "whisper-cli"):
        found = sorted(d.rglob(name))
        if found:
            return found[0]
    return None


def model_file(model: str) -> Path:
    return whisper_dir() / "models" / f"ggml-{model}.bin"


def download_whisper(log=print) -> Path:
    """Stáhne whisper.cpp pro Windows – z nejnovějšího vydání, které hotový program má."""
    from free_engines import http_request

    releases = json.loads(http_request(RELEASES_API, timeout=60, service="Whisper", retries=2))
    asset = None
    for rel in releases:
        names = {a.get("name"): a for a in rel.get("assets") or []}
        asset = next((names[n] for n in ASSETS if n in names), None)
        if asset:
            break
    if not asset:
        raise TranscribeError("Na GitHubu teď není hotový program Whisper pro Windows – zkuste to později.")
    log(f"Stahuji program pro přepis řeči Whisper ({asset['name']}, asi {asset.get('size', 0) // 1_000_000} MB)…")
    data = http_request(asset["browser_download_url"], timeout=1200, service="Whisper", retries=2)
    d = whisper_dir()
    d.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "w.zip"
        z.write_bytes(data)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(d)
    exe = whisper_exe()
    if not exe:
        raise TranscribeError("V balíčku Whisper chybí whisper-cli.exe.")
    log("  ✓ program Whisper je připravený")
    return exe


def ensure(model: str, log=print, cancel=None) -> tuple[Path, Path]:
    exe = whisper_exe() or download_whisper(log)
    mf = model_file(model)
    if not mf.is_file():
        log(f"Stahuji model řeči Whisper {model} (jednou, {MODELS.get(model, ('', '?'))[1]})…")
        iai.download_file(MODEL_URL.format(model), mf, log, cancel, f"model Whisper {model}")
    return exe, mf


def whisper_command(exe: Path, model: Path, wav: Path, out_base: Path, lang: str = "cs") -> list[str]:
    return [str(exe), "-m", str(model), "-f", str(wav), "-l", lang, "-oj", "-of", str(out_base), "-pp",
            "-t", str(max(1, (os.cpu_count() or 2) - 1))]


def parse_json(text: str) -> list[tuple[float, float, str]]:
    """Úseky přepisu (začátek s, konec s, text) z výstupu -oj."""
    data = json.loads(text)
    out = []
    for seg in data.get("transcription") or []:
        off = seg.get("offsets") or {}
        t = (seg.get("text") or "").strip()
        if t:
            out.append((off.get("from", 0) / 1000, off.get("to", 0) / 1000, t))
    return out


def paragraphs(segments: list[tuple[float, float, str]]) -> list[str]:
    """Úseky → odstavce: nový odstavec po delší pauze nebo po několika větách, přímá řeč zvlášť."""
    paras, cur, last_end = [], [], None
    for a, b, t in segments:
        sentences = sum(1 for _ in re.finditer(r"[.!?…](\s|$)", " ".join(cur)))
        if cur and ((last_end is not None and a - last_end > PARA_PAUSE) or sentences >= PARA_SENTENCES
                    or t[:1] in "–—„\"" ):
            paras.append(" ".join(cur))
            cur = []
        cur.append(t)
        last_end = b
    if cur:
        paras.append(" ".join(cur))
    return [re.sub(r"\s+", " ", p).strip() for p in paras if p.strip()]


def transcribe(audio: Path, ffmpeg: str, model: str = "small", log=print, cancel=None,
               progress=lambda f: None) -> list[tuple[float, float, str]]:
    """Jeden zvukový soubor → úseky textu s časy."""
    exe, mf = ensure(model, log, cancel)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "zvuk.wav"
        import media

        media.run_ffmpeg(ffmpeg, ["-i", str(audio), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
                         cancel=cancel)
        out = Path(tmp) / "prepis"
        proc = subprocess.Popen(whisper_command(exe, mf, wav, out), cwd=str(exe.parent), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, creationflags=film._NO_WINDOW)
        lines = []
        try:
            for line in proc.stdout:
                if cancel is not None and cancel.is_set():
                    raise TranscribeError("Zastaveno.")
                text = line.decode("utf-8", "replace")
                lines.append(text)
                m = re.search(r"progress\s*=\s*(\d+)%", text)
                if m:
                    progress(int(m.group(1)) / 100)
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
        js = out.with_suffix(".json")
        if proc.returncode or not js.is_file():
            raise TranscribeError("Whisper skončil chybou: " + " ".join(x.strip() for x in lines[-3:]))
        return parse_json(js.read_text(encoding="utf-8", errors="replace"))


def audiobook_to_project(tracks, ffmpeg: str, title: str, author: str = "", model: str = "small", log=print,
                         cancel=None, progress=lambda f: None) -> dict:
    """Celá audiokniha (seznam media.Track) → projekt knihy: kapitola = soubor, text z přepisu.
    Časy úseků se uloží do kapitoly (ch["timing"]) pro titulky filmu."""
    chapters, outline = [], []
    for k, t in enumerate(tracks):
        log(f"🎙 Přepisuji {k + 1}/{len(tracks)}: {t.title}…")
        segs = transcribe(t.path, ffmpeg, model, log, cancel, lambda f, k=k: progress((k + f) / len(tracks)))
        paras = paragraphs(segs)
        text = "\n\n".join(paras)
        from html import escape

        chapters.append({"text": text, "html": "".join(f"<p>{escape(p)}</p>" for p in paras), "summary": "",
                         "timing": [list(s) for s in segs]})
        outline.append({"title": t.title, "summary": ""})
    progress(1.0)
    return {"language": "čeština", "words": sum(len(c["text"].split()) for c in chapters), "author": author,
            "outline": {"title": title, "synopsis": "", "characters": [], "chapters": outline},
            "chapters": chapters, "source_audio": [str(t.path) for t in tracks]}
