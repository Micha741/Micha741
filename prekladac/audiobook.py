"""Audiokniha: celá kniha namluvená po kapitolách do MP3 (s názvem, autorem, číslem kapitoly a obálkou)
a seznam skladeb .m3u. Hlasy Jirka (Piper, bez internetu), Vlasta a Antonín (Microsoft Azure) a nejpřirozenější
Google Chirp 3 HD (Kore, Aoede, Charon, Puck).

Azure je zdarma 500 000 znaků měsíčně (úroveň F0) – průměrná kniha má 300 000–700 000 znaků, proto program
před namluvením ukáže počet znaků. Jirka běží v počítači, zdarma a bez omezení.
"""
from __future__ import annotations

import re
import struct
import tempfile
import wave
from pathlib import Path

VOICES = {
    "jirka": {"name": "Jirka", "info": "bez internetu, zdarma", "kind": "piper",
              "model": "cs/cs_CZ/jirka/medium/cs_CZ-jirka-medium"},
    "vlasta": {"name": "Vlasta", "info": "Microsoft Azure, přirozený ženský hlas", "kind": "azure",
               "voice": "cs-CZ-VlastaNeural"},
    "antonin": {"name": "Antonín", "info": "Microsoft Azure, přirozený mužský hlas", "kind": "azure",
                "voice": "cs-CZ-AntoninNeural"},
    # Google Chirp 3 HD – nejpřirozenější (intonace, pauzy), platí se podle ceníku Google Cloud
    "chirp_kore": {"name": "Kore", "info": "Google Chirp 3 HD, nejpřirozenější ženský hlas", "kind": "google",
                   "voice": "cs-CZ-Chirp3-HD-Kore"},
    "chirp_aoede": {"name": "Aoede", "info": "Google Chirp 3 HD, ženský hlas", "kind": "google",
                    "voice": "cs-CZ-Chirp3-HD-Aoede"},
    "chirp_charon": {"name": "Charon", "info": "Google Chirp 3 HD, nejpřirozenější mužský hlas", "kind": "google",
                     "voice": "cs-CZ-Chirp3-HD-Charon"},
    "chirp_puck": {"name": "Puck", "info": "Google Chirp 3 HD, mužský hlas", "kind": "google",
                   "voice": "cs-CZ-Chirp3-HD-Puck"},
}
AZURE_FREE_CHARS = 500_000


def all_voices() -> dict:
    """Hlasy pro audioknihu: pevné (Jirka, Vlasta, Antonín, Chirp 3 HD) + vlastní hlasy Piper (offline)."""
    import tts_win

    out = dict(VOICES)
    for v in tts_win.custom_piper_voices():
        key = "vlastni:" + Path(v["model"]).stem
        out[key] = {"name": v["label"].split(" (")[0], "info": "vlastní hlas, bez internetu, zdarma", "kind": "piper",
                    "model_path": v["model"]}
    return out
PARA_PAUSE, TITLE_PAUSE = 0.45, 1.0  # sekundy ticha za odstavcem a za názvem kapitoly


class AudiobookError(Exception):
    pass


def chapter_texts(project: dict) -> list[tuple[str, list[str]]]:
    """[(název kapitoly, [odstavce])] – bez značek obrázků a zalomení stránek."""
    titles = (project.get("outline") or {}).get("chapters") or []
    out = []
    for i, ch in enumerate(project.get("chapters") or []):
        title = (titles[i]["title"] if i < len(titles) else "") or f"Kapitola {i + 1}"
        text = (ch.get("text") or "").replace("[[STRANA]]", "")
        paras = [re.sub(r"\s+", " ", p.replace("[obrázek]", "")).strip() for p in re.split(r"\n\s*\n", text)]
        out.append((title, [p for p in paras if p]))
    return out


def count_chars(project: dict, chapters: list[int] | None = None) -> int:
    chs = chapter_texts(project)
    idx = chapters if chapters is not None else range(len(chs))
    return sum(len(chs[i][0]) + sum(len(p) for p in chs[i][1]) for i in idx if i < len(chs))


def _read_wav(path: str) -> tuple[tuple, bytes]:
    with wave.open(path, "rb") as w:
        return (w.getnchannels(), w.getsampwidth(), w.getframerate()), w.readframes(w.getnframes())


def _silence(params: tuple, seconds: float) -> bytes:
    ch, width, rate = params
    return b"\x00" * int(rate * seconds) * ch * width


SEG_PAUSE = 0.12  # mezi replikou a uvozovací větou (jiný hlas)
TARGET_RMS = 3000.0  # hlasitost řeči při více hlasech (asi −21 dBFS) – hlasy různých služeb zní stejně nahlas


def conform(src: tuple, pcm: bytes, dst: tuple) -> bytes:
    """PCM jiného hlasu (jiná vzorkovací frekvence / kanály) → formát vypravěče (16 bitů)."""
    import numpy as np

    if src == dst:
        return pcm
    if src[1] != 2 or dst[1] != 2:
        raise AudiobookError("Nepodporovaný formát zvuku.")
    a = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    if src[0] > 1:
        a = a.reshape(-1, src[0]).mean(axis=1)
    if src[2] != dst[2] and len(a):
        n = max(1, int(round(len(a) * dst[2] / src[2])))
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
    if dst[0] > 1:
        a = np.repeat(a[:, None], dst[0], axis=1).ravel()
    return np.clip(a, -32768, 32767).astype("<i2").tobytes()


def level(pcm: bytes, target: float = TARGET_RMS) -> bytes:
    """Srovná hlasitost úseku (hlasy Azure, Google a Piper mají každý jinou)."""
    import numpy as np

    a = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    if not len(a):
        return pcm
    loud = a[np.abs(a) > 300]  # jen řeč, ne ticho mezi slovy
    if len(loud) < 200:
        return pcm
    rms = float(np.sqrt(np.mean(loud ** 2)))
    gain = min(3.0, max(0.4, target / max(rms, 1.0)))
    return np.clip(a * gain, -32768, 32767).astype("<i2").tobytes()


def chapter_pcm(title: str, paras: list[str], synth, number: int, cancel=None, rows=None,
                voices: dict | None = None, marks: list | None = None) -> tuple[tuple, bytes]:
    """Namluví kapitolu (název + odstavce) a vrátí (parametry zvuku, PCM).
    Více hlasů: rows = [[(text, klíč hlasu)]] po odstavcích, voices = {klíč hlasu: synth}.
    marks = seznam, do kterého se přidá (číslo odstavce, začátek s, konec s, text) ke každému úseku řeči
    (název kapitoly má číslo odstavce −1) – pro titulky a střih obrázkového filmu."""
    import tts_win

    params, chunks = None, []
    pieces: list[tuple[str, float, object, int]] = ([(f"Kapitola {number}. {title}.", TITLE_PAUSE, synth, -1)]
                                                     if number > 0 else [])
    if rows is None:
        rows = [[(p, None)] for p in paras]
    for r, row in enumerate(rows):
        for j, (text, key) in enumerate(row):
            fn = (voices or {}).get(key, synth) if key else synth
            parts = tts_win.split_for_voice(text, 1500)  # Google má limit 5000 bajtů na požadavek
            last = PARA_PAUSE if j == len(row) - 1 else SEG_PAUSE
            pieces += [(t, 0.15, fn, r) for t in parts[:-1]] + [(parts[-1], last, fn, r)]
    multi = bool(voices) and len({id(p[2]) for p in pieces}) > 1
    pos = 0
    with tempfile.TemporaryDirectory() as tmp:
        for k, (text, pause, fn, r) in enumerate(pieces):
            if cancel is not None and cancel.is_set():
                raise AudiobookError("Zastaveno.")
            out = str(Path(tmp) / f"{k}.wav")
            fn(text, out)
            pr, pcm = _read_wav(out)
            if params is None:
                params = pr
            elif pr != params:
                if not multi:
                    raise AudiobookError("Hlas vrátil zvuk v jiném formátu – zkuste to znovu.")
                pcm = conform(pr, pcm, params)
            if multi:
                pcm = level(pcm)
            gap = _silence(params, pause)
            if marks is not None:
                bps = params[0] * params[1] * params[2]
                marks.append((r, pos / bps, (pos + len(pcm)) / bps, text))
            pos += len(pcm) + len(gap)
            chunks += [pcm, gap]
    return params, b"".join(chunks)


def encode_mp3(params: tuple, pcm: bytes, bitrate: int = 96) -> bytes | None:
    """PCM → MP3 (knihovna lameenc). None = knihovna chybí (uloží se WAV)."""
    try:
        import lameenc
    except ImportError:
        return None
    ch, width, rate = params
    if width != 2:
        raise AudiobookError("Nepodporovaný formát zvuku.")
    enc = lameenc.Encoder()
    enc.set_bit_rate(bitrate)
    enc.set_in_sample_rate(rate)
    enc.set_channels(ch)
    enc.set_quality(2)
    return bytes(enc.encode(pcm)) + bytes(enc.flush())


def _id3_frame(fid: str, data: bytes) -> bytes:
    return fid.encode("ascii") + struct.pack(">I", len(data)) + b"\x00\x00" + data


def _txt(fid: str, text: str) -> bytes:
    """Textový rámec ID3v2.3 v UTF-16 (s BOM) – diakritika se ve všech přehrávačích ukáže správně."""
    return _id3_frame(fid, b"\x01\xff\xfe" + text.encode("utf-16-le"))


def id3_tag(title: str, artist: str, album: str, track: int, total: int, cover: bytes | None = None) -> bytes:
    """Štítek ID3v2.3 (přehrávače ukážou název kapitoly, autora, knihu, číslo a obálku)."""
    frames = (_txt("TIT2", title) + _txt("TPE1", artist or "") + _txt("TALB", album) + _txt("TRCK", f"{track}/{total}")
              + _txt("TCON", "Audiobook"))
    if cover:
        mime = b"image/png" if cover[:4] == b"\x89PNG" else b"image/jpeg"
        frames += _id3_frame("APIC", b"\x00" + mime + b"\x00\x03" + b"Obalka\x00" + cover)
    size = len(frames)
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    return b"ID3\x03\x00\x00" + syncsafe + frames


def safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", s or "kniha").strip().rstrip(".")[:70] or "kniha"


def make_synth(voice: str, rate: float = 1.0, engines: dict | None = None):
    """Funkce text → WAV pro zvolený hlas (jen Jirka, Vlasta, Antonín)."""
    import tts_win

    v = all_voices().get(voice)
    if not v:
        raise AudiobookError("Audioknihu namluví jen Jirka, Vlasta, Antonín nebo hlasy Google Chirp 3 HD.")
    if v["kind"] == "piper":
        model = v.get("model_path") or str(tts_win.piper_model_path(v["model"]))
        if not tts_win.piper_exe() or not Path(model).is_file():
            raise AudiobookError("Hlas Jirka není stažený – ve čtečce klikněte na Nahlas → stáhnout český hlas Jirka."
                                 if not v.get("model_path") else "Program Piper není stažený – ve čtečce klikněte na "
                                 "Nahlas → stáhnout český hlas Jirka (stáhne se i Piper).")
        return lambda text, out: tts_win.piper_synthesize(text, model, rate, out, timeout=900)
    tts_win.configure_cloud(engines or {})
    if v["kind"] == "google":
        if "google" not in tts_win._cloud:
            raise AudiobookError("Hlasy Google Chirp 3 HD potřebují klíč Google Cloud se zapnutým Cloud Text-to-Speech "
                                 "API – Nastavení → Služby a klíče → Hlasy Google Cloud (je tam Návod).")
        return lambda text, out: tts_win.cloud_synthesize(text, "google", v["voice"], rate, out)
    if "azure" not in tts_win._cloud:
        raise AudiobookError("Hlasy Vlasta a Antonín potřebují klíč Microsoft Azure – Nastavení → Služby a klíče → "
                             "Hlasy Microsoft Azure (je tam Návod).")
    return lambda text, out: tts_win.cloud_synthesize(text, "azure", v["voice"], rate, out)


def voice_set(project: dict, narrator: str, rate: float, engines: dict | None, multi: bool,
              male: str = "antonin", female: str = "vlasta"):
    """(synth vypravěče, {klíč: synth} pro všechny použité hlasy, plán) – plán None = jeden hlas.
    Postavy a jejich hlasy jsou v knize (project["audio_cast"], nastavují se v okně Audiokniha)."""
    import cast as cs

    synth = make_synth(narrator, rate, engines)
    if not multi:
        return synth, None, None
    st = cs.state(project)
    st["male"], st["female"] = st["male"] or male, st["female"] or female  # hlasy z posledního nastavení
    roles = cs.roles_for(st, narrator)
    keys = {roles["male"], roles["female"], *roles["chars"].values()} - {narrator, cs.NARRATOR, ""}
    voices = {narrator: synth}
    for k in keys:
        voices[k] = make_synth(k, rate, engines)
    return synth, voices, cs.make_plan(st, narrator)


def make_audiobook(project: dict, out_dir: str | Path, synth, chapters: list[int] | None = None, bitrate: int = 96,
                   cover: bytes | None = None, log=print, progress=lambda f: None, cancel=None,
                   voices: dict | None = None, plan=None) -> list[Path]:
    """Namluví vybrané kapitoly do MP3 (jedna kapitola = jeden soubor) a uloží seznam skladeb. Vrátí soubory.
    Více hlasů: voices = {klíč: synth}, plan(index kapitoly, odstavce) → [[(text, klíč hlasu)]]."""
    chs = chapter_texts(project)
    idx = [i for i in (chapters if chapters is not None else range(len(chs))) if 0 <= i < len(chs) and chs[i][1]]
    if not idx:
        raise AudiobookError("Kniha nemá žádný text k namluvení.")
    book = (project.get("outline") or {}).get("title") or "Kniha"
    author = project.get("author", "")
    folder = Path(out_dir) / f"{safe_name(book)} – audiokniha"
    folder.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    total = len(chs)
    for k, i in enumerate(idx):
        title, paras = chs[i]
        log(f"🎧 Kapitola {i + 1}/{total}: {title}…")
        rows = plan(i, paras) if plan else None
        params, pcm = chapter_pcm(title, paras, synth, i + 1, cancel, rows, voices)
        mp3 = encode_mp3(params, pcm, bitrate)
        name = f"{i + 1:02d} {safe_name(title)}"
        if mp3 is None:
            path = folder / f"{name}.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(params[0])
                w.setsampwidth(params[1])
                w.setframerate(params[2])
                w.writeframes(pcm)
        else:
            path = folder / f"{name}.mp3"
            path.write_bytes(id3_tag(f"{i + 1}. {title}", author, book, i + 1, total, cover)
                             + mp3)
        files.append(path)
        seconds = len(pcm) / (params[0] * params[1] * params[2])
        log(f"   ✓ {path.name} ({int(seconds // 60)} min {int(seconds % 60)} s)")
        progress((k + 1) / len(idx))
    playlist = folder / f"{safe_name(book)}.m3u"
    playlist.write_text("#EXTM3U\n" + "".join(f"#EXTINF:-1,{f.stem}\n{f.name}\n" for f in files), encoding="utf-8")
    return files
