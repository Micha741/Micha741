"""Zvuky na pozadí pro audioknihu a film (✂ střih): déšť, bouřka, hrom, vítr, kroky, klapot kopyt…

Vestavěné zvuky si program vyrobí sám přes FFmpeg (šum, filtry, obálky) – nic se nestahuje a nejsou s nimi
licenční potíže. Vlastní zvuky (MP3, WAV, OGG…) stačí dát do složky „vlastní“ – knihovna je otevřená.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import film

AUDIO_EXT = (".mp3", ".wav", ".ogg", ".opus", ".flac", ".m4a", ".aac")
LOOP_SECONDS = 30
_N = "random(0)*2-1"  # bílý šum v aevalsrc

# klíč → (název, délka v s, smyčka?, filtergraph FFmpeg – výstup [out])
BUILTIN: dict[str, tuple[str, float, bool, str]] = {
    "dest": ("🌧 Déšť", LOOP_SECONDS, True,
             "anoisesrc=c=pink:a=0.6:d={d},highpass=f=500,lowpass=f=7000[r];"
             f"aevalsrc='if(lt(random(1),0.004),{_N},0)*0.5':d={{d}},highpass=f=1500[k];"
             "[r][k]amix=inputs=2:normalize=0,volume=0.8[out]"),
    "bourka": ("⛈ Bouřka (déšť a hromy)", LOOP_SECONDS, True,
               "anoisesrc=c=pink:a=0.55:d={d},highpass=f=400,lowpass=f=6000[r];"
               f"aevalsrc='({_N})*(exp(-mod(t,11)*0.9)*gte(mod(t,11),0)+0.6*exp(-mod(t+5,11)*1.2))':d={{d}},"
               "lowpass=f=180,lowpass=f=180,volume=4[h];[r][h]amix=inputs=2:normalize=0[out]"),
    "hrom": ("⚡ Hrom (jeden úder)", 7, False,
             f"aevalsrc='({_N})*(exp(-t*0.7)+1.5*exp(-t*12))':d={{d}},lowpass=f=220,lowpass=f=220,volume=5[out]"),
    "vitr": ("💨 Vítr", LOOP_SECONDS, True,
             "anoisesrc=c=brown:a=0.9:d={d},lowpass=f=600,"
             "volume='0.35+0.3*sin(2*PI*t/7)+0.15*sin(2*PI*t/2.3)':eval=frame,volume=1.6[out]"),
    "snih": ("❄ Sněžení (tichý vítr)", LOOP_SECONDS, True,
             "anoisesrc=c=brown:a=0.6:d={d},lowpass=f=350,"
             "volume='0.4+0.2*sin(2*PI*t/9)':eval=frame,volume=1.2[out]"),
    "more": ("🌊 Moře", LOOP_SECONDS, True,
             "anoisesrc=c=brown:a=0.9:d={d},lowpass=f=900,"
             "volume='0.15+0.85*pow(0.5+0.5*sin(2*PI*t/7.5),3)':eval=frame,volume=1.5[out]"),
    "les": ("🌲 Les (šumění listí)", LOOP_SECONDS, True,
            "anoisesrc=c=pink:a=0.35:d={d},bandpass=f=1800:w=2500,"
            "volume='0.5+0.3*sin(2*PI*t/6)':eval=frame[out]"),
    "ohen": ("🔥 Oheň v krbu", LOOP_SECONDS, True,
             "anoisesrc=c=brown:a=0.5:d={d},lowpass=f=700[b];"
             f"aevalsrc='if(lt(random(1),0.0015),{_N},0)':d={{d}},highpass=f=1200,volume=1.5[c];"
             "[b][c]amix=inputs=2:normalize=0[out]"),
    "kroky": ("👣 Kroky", LOOP_SECONDS, True,
              f"aevalsrc='({_N})*exp(-mod(t,0.55)*45)':d={{d}},lowpass=f=900,volume=2.5[out]"),
    "kopyta": ("🐎 Klapot kopyt", LOOP_SECONDS, True,
               f"aevalsrc='({_N})*(exp(-mod(t,0.5)*90)+exp(-mod(t-0.13,0.5)*90)*gte(mod(t,0.5),0.13))':"
               "d={d},bandpass=f=1400:w=2200,volume=3[out]"),
    "srdce": ("💓 Tlukot srdce", LOOP_SECONDS, True,
              "aevalsrc='sin(2*PI*55*t)*(exp(-mod(t,0.9)*25)+0.7*exp(-mod(t-0.22,0.9)*25)*gte(mod(t,0.9),0.22))':"
              "d={d},volume=1.5[out]"),
    "hodiny": ("🕰 Tikání hodin", LOOP_SECONDS, True,
               f"aevalsrc='({_N})*exp(-mod(t,1)*300)':d={{d}},bandpass=f=3500:w=2000,volume=2[out]"),
}


def sounds_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / "Prekladac" / "zvuky"


def own_dir() -> Path:
    """Otevřená knihovna: sem si uživatel dá vlastní zvuky a hudbu."""
    d = sounds_dir() / "vlastní"
    d.mkdir(parents=True, exist_ok=True)
    return d


def library() -> dict[str, str]:
    """Všechny zvuky: klíč → název do nabídky (vestavěné, pak vlastní ze složky)."""
    out = {k: v[0] for k, v in BUILTIN.items()}
    try:
        for p in sorted(own_dir().iterdir(), key=lambda p: p.name.lower()):
            if p.is_file() and p.suffix.lower() in AUDIO_EXT:
                out["own:" + p.name] = "🎵 " + p.stem
    except OSError:
        pass
    return out


def is_loop(key: str) -> bool:
    """Vestavěné zvuky (kromě hromu) jsou smyčky; vlastní soubory se opakují, když je potřeba víc."""
    return BUILTIN[key][2] if key in BUILTIN else True


def add_own(path: str | Path) -> str:
    """Zkopíruje vlastní zvuk do knihovny; vrátí jeho klíč."""
    src = Path(path)
    dst = own_dir() / src.name
    if src.resolve() != dst.resolve():
        shutil.copy2(src, dst)
    return "own:" + dst.name


def sound_path(ffmpeg: str, key: str) -> Path:
    """Soubor zvuku – vestavěný se při prvním použití vyrobí (WAV, pár set kB)."""
    if key.startswith("own:"):
        p = own_dir() / key[4:]
        if not p.is_file():
            raise FileNotFoundError(f"Zvuk {key[4:]} není ve složce {own_dir()}.")
        return p
    if key not in BUILTIN:
        raise KeyError(f"Neznámý zvuk: {key}")
    _name, dur, _loop, graph = BUILTIN[key]
    out = sounds_dir() / "vestavěné" / f"{key}.wav"
    if out.is_file() and out.stat().st_size > 1000:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".tmp.wav")
    graph = graph.replace("{d}", str(dur))
    r = subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-filter_complex", graph, "-map", "[out]",
                        "-t", str(dur), "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", str(tmp)],
                       capture_output=True, creationflags=film._NO_WINDOW)
    if r.returncode or not tmp.is_file():
        raise RuntimeError("Zvuk se nepodařilo vyrobit: " + r.stderr.decode("utf-8", "replace")[-300:])
    peak = _peak_db(ffmpeg, tmp)
    if peak is not None and abs(peak + 1.0) > 0.5:  # srovnat hlasitost: špička na −1 dB
        tmp2 = out.with_name(out.stem + ".tmp2.wav")
        subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp), "-af",
                        f"volume={-1.0 - peak:.1f}dB", "-c:a", "pcm_s16le", str(tmp2)],
                       capture_output=True, creationflags=film._NO_WINDOW)
        if tmp2.is_file():
            tmp2.replace(tmp)
    tmp.replace(out)
    return out


def _peak_db(ffmpeg: str, path: Path) -> float | None:
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, creationflags=film._NO_WINDOW)
    m = re.search(r"max_volume:\s*(-?[0-9.]+|-inf) dB", r.stderr.decode("utf-8", "replace"))
    if not m or m.group(1) == "-inf":
        return None
    return float(m.group(1))


# ------------------------------------------------------------------ míchání (části grafu FFmpeg)
NORM = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"


def _n(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


def clean_items(items) -> list[dict]:
    """Zvuky kapitoly: [{key, start, dur (0 = do konce), vol (%), loop}] – jen platné."""
    out = []
    for it in items or []:
        if not isinstance(it, dict) or not it.get("key"):
            continue
        out.append({"key": str(it["key"]), "start": max(0.0, float(it.get("start") or 0)),
                    "dur": max(0.0, float(it.get("dur") or 0)), "vol": max(0, min(200, int(it.get("vol", 30)))),
                    "loop": bool(it.get("loop", is_loop(str(it["key"])))), **({"ai": True} if it.get("ai") else {})})
    return out


def bed(ffmpeg: str, add_input, graph: list[str], items, L: float, label: str) -> bool:
    """Do grafu přidá podkres délky L (s) se jménem [label]. False = kapitola nemá žádné zvuky."""
    items = clean_items(items)
    labs = []
    for n, it in enumerate(items):
        st = min(it["start"], max(0.0, L - 0.1))
        dur = min(it["dur"] or L, L - st)
        if dur <= 0.05:
            continue
        path = sound_path(ffmpeg, it["key"])
        k = add_input(*(["-stream_loop", "-1"] if it["loop"] else []), "-i", str(path))
        fi, fo = min(0.4, dur / 4), min(0.8, dur / 4)
        lab = f"{label}_{n}"
        graph.append(f"[{k}:a]{NORM},atrim=end={_n(dur)},asetpts=PTS-STARTPTS,volume={_n(it['vol'] / 100)},"
                     f"afade=t=in:st=0:d={_n(fi)},afade=t=out:st={_n(max(0.0, dur - fo))}:d={_n(fo)},"
                     f"adelay={int(st * 1000)}:all=1,apad,atrim=end={_n(L)}[{lab}]")
        labs.append(lab)
    if not labs:
        return False
    if len(labs) == 1:
        graph.append(f"[{labs[0]}]anull[{label}]")
    else:
        graph.append("".join(f"[{x}]" for x in labs)
                     + f"amix=inputs={len(labs)}:normalize=0:duration=longest[{label}]")
    return True


def mix_into(graph: list[str], voice: str, bed_label: str, out: str) -> None:
    """Hlas + podkres (délka podle hlasu)."""
    graph.append(f"[{voice}][{bed_label}]amix=inputs=2:normalize=0:duration=first[{out}]")


def music(ffmpeg: str, add_input, graph: list[str], key: str, vol: int, total: float, out: str,
          copies: int = 1) -> list[str] | None:
    """Hudba (nebo zvuk) na pozadí celého díla – opakuje se, na začátku se zesílí a na konci ztlumí.
    Vrací štítky výstupů (copies = počet zvukových stop, se kterými se míchá); None = soubor chybí."""
    try:
        path = sound_path(ffmpeg, key)
    except (OSError, KeyError, RuntimeError):
        return None
    k = add_input("-stream_loop", "-1", "-i", str(path))
    fo = min(3.0, total / 4)
    graph.append(f"[{k}:a]{NORM},atrim=end={_n(total)},asetpts=PTS-STARTPTS,volume={_n(vol / 100)},"
                 f"afade=t=in:st=0:d={_n(min(2.0, total / 4))},afade=t=out:st={_n(total - fo)}:d={_n(fo)}"
                 + (f",asplit={copies}" if copies > 1 else "") + "".join(f"[{out}m{c}]" for c in range(copies)))
    return [f"{out}m{c}" for c in range(copies)]


def duck_mix(graph: list[str], voice: str, music_label: str, duck: bool, out: str) -> None:
    if duck:
        graph.append(f"[{voice}]asplit=2[{out}v][{out}s]")
        graph.append(f"[{music_label}][{out}s]sidechaincompress=threshold=0.03:ratio=6:attack=50:release=600[{out}d]")
        graph.append(f"[{out}v][{out}d]amix=inputs=2:normalize=0:duration=first[{out}]")
    else:
        graph.append(f"[{voice}][{music_label}]amix=inputs=2:normalize=0:duration=first[{out}]")


def mix_file(ffmpeg: str, src: Path, items, out: Path, seconds: float, music_key: str = "", music_vol: int = 15,
             duck: bool = True, cancel=None) -> Path:
    """Audiokniha: kapitola + zvuky (a hudba) → nový soubor (FLAC, bezztrátově – kóduje se až při exportu)."""
    import media

    inputs: list[str] = []
    graph: list[str] = []
    n_in = 0

    def add_input(*args) -> int:
        nonlocal n_in
        inputs.extend(args)
        n_in += 1
        return n_in - 1

    add_input("-i", str(src))
    graph.append(f"[0:a]{NORM}[v]")
    cur = "v"
    if bed(ffmpeg, add_input, graph, items, seconds, "bed"):
        mix_into(graph, cur, "bed", "vb")
        cur = "vb"
    if music_key:
        labs = music(ffmpeg, add_input, graph, music_key, music_vol, seconds, "mu")
        if labs:
            duck_mix(graph, cur, labs[0], duck, "vm")
            cur = "vm"
    graph.append(f"[{cur}]alimiter=limit=0.95[out]")
    media.run_ffmpeg(ffmpeg, inputs + ["-filter_complex", ";".join(graph), "-map", "[out]", "-c:a", "flac",
                                       str(out)], seconds, cancel=cancel)
    return out


# ------------------------------------------------------------------ AI: kam se zvuk hodí
SUGGEST_MAX = 4          # nejvýš tolik zvuků na kapitolu – audiokniha nemá být přeplácaná
SUGGEST_SCHEMA = {"type": "object", "properties": {"sounds": {"type": "array", "items": {
    "type": "object", "properties": {"key": {"type": "string", "enum": list(BUILTIN)}, "from": {"type": "integer"},
                                     "to": {"type": "integer"}, "reason": {"type": "string"}},
    "required": ["key", "from", "to", "reason"], "additionalProperties": False}}},
    "required": ["sounds"], "additionalProperties": False}
SUGGEST_VOL = {"hrom": 35, "srdce": 25, "hodiny": 20}


def suggest(backend, title: str, paragraphs: list[str], seconds: float, language: str = "čeština") -> list[dict]:
    """AI najde v kapitole jen pár míst, kde zvuk opravdu pomůže (děj se odehrává v dešti, za bouřky, na koni…),
    a vrátí zvuky s časy. Čas se odhadne podle polohy odstavce v textu (hlas čte stejným tempem)."""
    paras = [p for p in paragraphs if p.strip()]
    if not paras or seconds <= 1:
        return []
    names = "\n".join(f"- {k}: {v[0].split(' ', 1)[1]}" for k, v in BUILTIN.items())
    text = "\n".join(f"[{i}] {p}" for i, p in enumerate(paras))
    if len(text) > 60000:
        text = text[:60000]
    prompt = (f"Kapitola audioknihy „{title}“, odstavce jsou očíslované.\n\n{text}\n\n"
              f"ZVUKY, KTERÉ MÁM:\n{names}\n\n"
              "Najdi místa, kde zvuk na pozadí posluchači opravdu pomůže vžít se do děje – jen když text prostředí "
              "výslovně popisuje (prší, zuří bouřka, udeří hrom, fouká vítr, sněží, jsou u moře / v lese / u ohně, "
              "jde se, cválá se na koni, buší srdce strachy, tikají hodiny v tichu). Kde zvuk není jasně na místě, "
              "nic nedávej – ticho je lepší než rušivý zvuk, a prázdný seznam je v pořádku. Nejvýš "
              f"{SUGGEST_MAX} zvuky, nepřekrývej víc než dva najednou, hrom jen ke konkrétnímu úderu. "
              "from / to = čísla odstavců, kde zvuk začne a skončí (včetně), reason = krátce proč.")
    res = backend.complete(f"Jsi zvukový režisér audioknih. Odpovídáš v jazyce: {language}.", prompt,
                           SUGGEST_SCHEMA, max_tokens=3000)
    title_len = len(title)
    total = title_len + sum(len(p) for p in paras)
    starts, pos = [], title_len
    for p in paras:
        starts.append(pos)
        pos += len(p)
    out = []
    for x in (res.get("sounds") or [])[:SUGGEST_MAX]:
        key = x.get("key")
        if key not in BUILTIN:
            continue
        a = min(max(0, int(x.get("from") or 0)), len(paras) - 1)
        b = min(max(a, int(x.get("to") or a)), len(paras) - 1)
        st = round(starts[a] / total * seconds, 1)
        end = (starts[b] + len(paras[b])) / total * seconds
        dur = 0.0 if not is_loop(key) else round(max(3.0, end - st), 1)
        out.append({"key": key, "start": st, "dur": dur, "vol": SUGGEST_VOL.get(key, 20), "loop": is_loop(key),
                    "ai": True})
    return clean_items(out)
