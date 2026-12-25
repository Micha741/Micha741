"""Vlastní hlas (offline, zdarma): nahrávací studio, příprava dat pro trénování a import hotového hlasu Piper.

Postup: 1) nahrajete věty (asi 300–1000, dá se po částech), 2) „Export pro trénování“ vytvoří ZIP (formát LJSpeech:
wavs/*.wav a metadata.csv), 3) v Google Colab (zdarma, v prohlížeči) se z něj dotrénuje hlas z Jirky,
4) stažený hlas (.onnx + .onnx.json) se importuje a objeví se ve čtečce i v audioknize. Vše běží bez internetu.
"""
from __future__ import annotations

import array
import json
import re
import shutil
import wave
import zipfile
from pathlib import Path

import components

SAMPLE_RATE = 22050  # stejně jako hlasy Piper „medium“

# úvodní věty: všechny české hlásky (ř, ě, ů, ch, ď, ť, ň…), otázky, zvolání, delší i kratší
STARTER = [
    "Příliš žluťoučký kůň úpěl ďábelské ódy.",
    "Dobrý den, jmenuji se a tohle je můj vlastní hlas.",
    "Večer jsme seděli u ohně a poslouchali, jak venku tiše prší.",
    "Kde jsi byl celý den? Hledali jsme tě všude!",
    "Na stole ležela stará kniha s ohmatanými rohy.",
    "Řeka se klikatila mezi poli a lesy až k obzoru.",
    "Děti běžely přes louku a smály se na celé kolo.",
    "Třináct tisíc tři sta třicet tři stříbrných stříkaček stříkalo přes třináct tisíc tři sta třicet tři stříbrných střech.",
    "Ťuky ťuky, kdo je za dveřmi?",
    "Ňadra, ďábel, šťastný, čtvrť a smrž jsou slova s obtížnou výslovností.",
    "Chtěl bych si koupit chléb, mléko a trochu sýra.",
    "Vítr hučel v komíně a okenice skřípaly.",
    "To je přece úžasné, nikdy jsem nic podobného neviděl.",
    "Babička vyprávěla pohádky, dokud jsme neusnuli.",
    "Zítra ráno vyrazíme vlakem do hor.",
    "Mlčky se na mě podívala a pak se usmála.",
    "Ve sklepě bylo chladno a vonělo to jablky.",
    "Pes zaštěkal, kočka vyskočila na plot a ptáci se rozletěli.",
    "Proč mi to neřekneš rovnou? Zeptala se tiše.",
    "Kniha má dvanáct kapitol a každá končí napínavě.",
    "Hvězdy nad městem pomalu bledly a začínalo svítat.",
    "Učitel zapsal na tabuli několik vět a požádal nás, abychom je přečetli nahlas.",
    "Ach jo, zase jsem zapomněl deštník doma.",
    "Šli jsme podél potoka, kde rostly vrby a olše.",
    "Ještě jednou ti děkuji za všechno, co jsi pro mě udělal.",
    "Ozvalo se zaklepání a do místnosti vstoupil neznámý muž.",
    "Na náměstí hrála hudba a lidé tančili až do noci.",
    "Pozor, schod! Zavolal na mě a chytil mě za ruku.",
    "Ten příběh se stal dávno, ale dodnes si ho pamatuji.",
    "Měsíc svítil tak jasně, že bylo vidět každý kámen na cestě.",
    "Kdybych to věděl dřív, udělal bych to úplně jinak.",
    "Vlak měl zpoždění, a tak jsme čekali na nádraží.",
    "Uprostřed lesa stála malá dřevěná chaloupka.",
    "Jaký je to pocit, když se splní sen?",
    "Zvony odbíjely poledne a ulice se pomalu vyprazdňovaly.",
    "Opatrně otevřel dopis a začal číst.",
    "Ráno bylo mlhavé a tráva se leskla rosou.",
    "Nikdo nevěděl, kam zmizel klíč od půdy.",
    "Přečti mi prosím ještě jednu kapitolu, než zhasneme.",
    "A tak skončil jeden dlouhý den a začal další.",
]


def training_text(text: str) -> str:
    """Věta do metadata.csv: bez rovných uvozovek a svislítek. Piper čte soubor jako CSV a uvozovka na začátku
    věty (přímá řeč) by slepila všechny řádky až po další uvozovku do jedné obří věty – trénink pak padá
    s „CUDA out of memory“. Pro výslovnost uvozovky nehrají roli."""
    return " ".join(str(text).replace('"', "").replace("|", " ").split())


class StudioError(Exception):
    pass


def voices_root() -> Path:
    d = components.app_dir() / "vlastni-hlas"
    d.mkdir(parents=True, exist_ok=True)
    return d


def voice_names(root: Path | None = None) -> list[str]:
    """Hlasy v nahrávacím studiu (složky s nahrávkami)."""
    root = root or voices_root()
    return sorted(p.name for p in root.iterdir() if p.is_dir())


def delete_voice(name: str, root: Path | None = None) -> bool:
    """Smaže hlas z nahrávacího studia (jeho věty a nahrávky) – do koše, když to jde. Natrénovaný hlas
    (model pro čtení) zůstane."""
    import shutil

    d = (root or voices_root()) / safe(name)
    if not d.is_dir():
        return False
    try:
        from PySide6.QtCore import QFile

        if QFile.moveToTrash(str(d)) and not d.exists():
            return True
    except Exception:  # noqa: BLE001 – bez Qt nebo bez koše smazat rovnou
        pass
    shutil.rmtree(d, ignore_errors=True)
    return not d.exists()


def safe(name: str) -> str:
    return re.sub(r"[^\w-]+", "_", name.strip(), flags=re.UNICODE).strip("_")[:40] or "muj_hlas"


# ------------------------------------------------------------------ věty k nahrání
def sentences_from_text(text: str, limit: int = 1000, min_words: int = 5, max_words: int = 22) -> list[str]:
    """Věty z knihy vhodné k nahrání: 5–22 slov, bez čísel a zkratek (mluví se přesně to, co je napsané)."""
    out, seen = [], set()
    text = re.sub(r"\s+", " ", text)
    for s in re.split(r"(?<=[.!?…])\s+(?=[„\"(A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ])", text):
        s = s.strip().strip("–— ")
        words = s.split()
        if not (min_words <= len(words) <= max_words):
            continue
        if re.search(r"\d|\b[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ]{2,}\b|\b\w{1,3}\.\s*\w|[<>{}\[\]/\\@#$%^&*_=+|~]", s):
            continue
        if not re.search(r"[.!?…]$", s):
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
        if len(out) >= limit:
            break
    return out


class Dataset:
    """Nahrávky jednoho hlasu: vlastni-hlas/<jméno>/wavs/0001.wav, sentences.json (věty) a done (nahrané)."""

    def __init__(self, name: str, root: Path | None = None):
        self.name = safe(name)
        self.dir = (root or voices_root()) / self.name
        (self.dir / "wavs").mkdir(parents=True, exist_ok=True)
        self._file = self.dir / "projekt.json"
        try:
            d = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        self.sentences: list[str] = d.get("sentences") or list(STARTER)
        self.normalize: bool = d.get("normalize", True)  # srovnat hlasitost nahrávek (výchozí zapnuto)
        self.font_size: int = int(d.get("font_size") or 26)  # písmo věty v nahrávacím studiu
        self.save()

    def save(self):
        self._file.write_text(json.dumps({"name": self.name, "sentences": self.sentences, "normalize": self.normalize,
                                          "font_size": self.font_size},
                                         ensure_ascii=False, indent=1), encoding="utf-8")

    def add_sentences(self, new: list[str]) -> int:
        have = {s.lower() for s in self.sentences}
        added = [s for s in new if s.lower() not in have]
        self.sentences += added
        self.save()
        return len(added)

    def wav_path(self, i: int) -> Path:
        return self.dir / "wavs" / f"{i + 1:04d}.wav"

    def recorded(self) -> list[int]:
        return [i for i in range(len(self.sentences)) if self.wav_path(i).is_file()]

    def next_missing(self, start: int = 0) -> int:
        for i in list(range(start, len(self.sentences))) + list(range(0, start)):
            if not self.wav_path(i).is_file():
                return i
        return -1

    def minutes(self) -> float:
        total = 0.0
        for i in self.recorded():
            with wave.open(str(self.wav_path(i)), "rb") as w:
                total += w.getnframes() / w.getframerate()
        return total / 60

    def save_take(self, i: int, pcm: bytes, rate: int = SAMPLE_RATE) -> dict:
        """Uloží nahrávku věty (16 bit mono) po oříznutí ticha a srovnání hlasitosti. Vrátí kontrolu kvality
        (z původní nahrávky – i ztišený záznam je dobré nahrát znovu, zesílením se zesílí i šum)."""
        pcm = trim_silence(pcm, rate)
        q = check_quality(pcm, rate, self.sentences[i])
        if self.normalize:
            pcm = normalize(pcm, rate)
        with wave.open(str(self.wav_path(i)), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)
        return q

    def normalize_all(self, progress=lambda f: None) -> int:
        """Srovná hlasitost všech už nahraných vět (přepíše soubory). Vrátí počet upravených."""
        rec, changed = self.recorded(), 0
        for n, i in enumerate(rec):
            p = self.wav_path(i)
            with wave.open(str(p), "rb") as w:
                params, pcm = w.getparams(), w.readframes(w.getnframes())
            if params.sampwidth == 2 and params.nchannels == 1:
                new = normalize(pcm, params.framerate)
                if new != pcm:
                    with wave.open(str(p), "wb") as w:
                        w.setnchannels(1)
                        w.setsampwidth(2)
                        w.setframerate(params.framerate)
                        w.writeframes(new)
                    changed += 1
            progress((n + 1) / max(1, len(rec)))
        return changed

    def export_zip(self, target: str | Path) -> Path:
        """ZIP pro trénování (LJSpeech): wavs/*.wav a metadata.csv („0001.wav|text“) – jen nahrané věty."""
        rec = self.recorded()
        if len(rec) < 50:
            raise StudioError(f"Nahráno je jen {len(rec)} vět – pro trénování jich nahrajte aspoň 300 (nejméně 50).")
        target = Path(target)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            lines = []
            for i in rec:
                p = self.wav_path(i)
                if self.normalize:  # i starší nahrávky ze ZIPu mají stejnou hlasitost (soubory se nemění)
                    z.writestr(f"{self.name}/wavs/{p.name}", normalized_wav(p))
                else:
                    z.write(p, f"{self.name}/wavs/{p.name}")
                lines.append(f"{p.name}|{training_text(self.sentences[i])}")
            z.writestr(f"{self.name}/metadata.csv", "\n".join(lines) + "\n")
            z.writestr(f"{self.name}/README.txt", "Datová sada pro trénování hlasu Piper (formát LJSpeech, 22050 Hz mono).\n"
                       "Nahrajte tento ZIP do sešitu Google Colab z Překladače (Nastavení → Součásti → Vlastní hlas → Návod).\n")
        return target


# ------------------------------------------------------------------ zvuk
def _samples(pcm: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    return a


def trim_silence(pcm: bytes, rate: int = SAMPLE_RATE, threshold: int = 500, pad: float = 0.15) -> bytes:
    """Ticho na začátku a na konci pryč (necháme 0,15 s), aby se hlas netrénoval na dlouhé pauzy."""
    a = _samples(pcm)
    if not a:
        return pcm
    win = max(1, rate // 50)  # 20 ms
    loud = [k for k in range(0, len(a), win) if max(abs(x) for x in a[k:k + win]) > threshold]
    if not loud:
        return pcm
    start = max(0, loud[0] - int(pad * rate))
    end = min(len(a), loud[-1] + win + int(pad * rate))
    return a[start:end].tobytes()


TARGET_SPEECH_RMS = 3500.0  # hlasitost řeči (asi −19 dBFS) – stejná pro všechny věty
PEAK_LIMIT = 29000          # špičky nad touto hranicí se jemně stlačí (bez přebuzení)
MAX_GAIN = 6.0              # víc nezesilovat – zesílil by se i šum


def normalize(pcm: bytes, rate: int = SAMPLE_RATE, target: float = TARGET_SPEECH_RMS) -> bytes:
    """Srovná hlasitost věty: měří jen řeč (ne ticho mezi slovy), zesílí / ztiší na stejnou úroveň a jemně stlačí
    občasné špičky (souhlásky p, t, k), aby nic nepřebuzelo. Odstraní i stejnosměrnou složku mikrofonu."""
    import numpy as np

    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float64)
    if len(a) < rate // 10:
        return pcm
    a -= a.mean()
    win = max(1, rate // 50)  # 20 ms
    n = len(a) // win
    frames = np.sqrt((a[: n * win].reshape(n, win) ** 2).mean(axis=1)) if n else np.array([0.0])
    loud = frames[frames > max(150.0, frames.max() * 0.1)]  # rámce s řečí
    if not len(loud):
        return pcm
    speech = float(np.sqrt((loud ** 2).mean()))
    gain = min(MAX_GAIN, max(0.25, target / max(speech, 1.0)))
    if abs(gain - 1) < 0.06 and np.abs(a).max() <= PEAK_LIMIT:
        return pcm  # už je srovnaná
    b = a * gain
    over = np.abs(b) > PEAK_LIMIT  # měkké koleno: nad hranicí jen 30 % přírůstku
    b[over] = np.sign(b[over]) * (PEAK_LIMIT + (np.abs(b[over]) - PEAK_LIMIT) * 0.3)
    return np.clip(np.round(b), -32767, 32767).astype("<i2").tobytes()


def normalized_wav(path: str | Path) -> bytes:
    """Obsah WAV se srovnanou hlasitostí (pro export)."""
    import io

    with wave.open(str(path), "rb") as w:
        params, pcm = w.getparams(), w.readframes(w.getnframes())
    if params.sampwidth == 2 and params.nchannels == 1:
        pcm = normalize(pcm, params.framerate)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(params.nchannels)
        w.setsampwidth(params.sampwidth)
        w.setframerate(params.framerate)
        w.writeframes(pcm)
    return out.getvalue()


def speech_level(pcm: bytes, rate: int = SAMPLE_RATE) -> float:
    """Hlasitost řeči v dB vůči plnému rozsahu (pro zobrazení)."""
    import math

    import numpy as np

    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float64)
    win = max(1, rate // 50)
    n = len(a) // win
    if not n:
        return -99.0
    frames = np.sqrt((a[: n * win].reshape(n, win) ** 2).mean(axis=1))
    loud = frames[frames > max(150.0, frames.max() * 0.1)]
    rms = float(np.sqrt((loud ** 2).mean())) if len(loud) else 0.0
    return 20 * math.log10(max(rms, 1.0) / 32768)


def check_quality(pcm: bytes, rate: int, text: str) -> dict:
    """Jednoduchá kontrola: přebuzení, tichý záznam, příliš krátký/dlouhý vzhledem k délce věty."""
    a = _samples(pcm)
    seconds = len(a) / rate if rate else 0
    peak = max((abs(x) for x in a), default=0)
    rms = (sum(x * x for x in a) / len(a)) ** 0.5 if a else 0
    problems = []
    if peak >= 32000:
        problems.append("přebuzené (moc nahlas nebo blízko mikrofonu)")
    if rms < 300:
        problems.append("moc potichu – mluvte blíž k mikrofonu")
    expected = max(1.0, len(text) / 14)  # asi 14 znaků za sekundu
    if seconds < expected * 0.45:
        problems.append("krátké – je přečtená celá věta?")
    if seconds > expected * 2.6 + 2:
        problems.append("dlouhé – na konci asi zůstalo ticho nebo hluk")
    return {"seconds": round(seconds, 2), "peak": peak, "rms": int(rms), "ok": not problems, "problems": problems}


# ------------------------------------------------------------------ výška hlasu a rychlost čtení
PITCH_MIN, PITCH_MAX = 60.0, 420.0  # rozsah lidského hlasu při čtení (Hz)


def pitch_hz(pcm: bytes, rate: int = SAMPLE_RATE) -> float | None:
    """Výška hlasu (základní frekvence) krátkého úseku – autokorelace; None = ticho nebo neznělý zvuk."""
    import numpy as np

    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float64)
    if len(a) < int(rate / PITCH_MIN) * 2:
        return None
    a = a - a.mean()
    if np.sqrt(np.mean(a * a)) < 300:
        return None
    lo, hi = int(rate / PITCH_MAX), int(rate / PITCH_MIN)
    n = len(a)
    spec = np.fft.rfft(a, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[: hi + 2]
    if ac[0] <= 0:
        return None
    seg = ac[lo:hi + 1]
    k = int(np.argmax(seg))
    if seg[k] / ac[0] < 0.45:  # bez jasné periody (sykavky, šum)
        return None
    lag = lo + k
    if 0 < k < len(seg) - 1:  # zpřesnění mezi vzorky
        y0, y1, y2 = seg[k - 1], seg[k], seg[k + 1]
        d = y0 - 2 * y1 + y2
        if d:
            lag += 0.5 * (y0 - y2) / d
    return round(rate / lag, 1)


def pitch_track(pcm: bytes, rate: int = SAMPLE_RATE, step: float = 0.04) -> list[float]:
    """Výšky hlasu celé nahrávky po krocích `step` sekund (jen znělé úseky)."""
    win, hop = int(rate * 0.05) * 2, int(rate * step) * 2
    out = []
    for i in range(0, max(0, len(pcm) - win), hop):
        f = pitch_hz(pcm[i:i + win], rate)
        if f:
            out.append(f)
    return out


def pitch_summary(track: list[float]) -> dict | None:
    """Střední výška a rozsah (bez krajních 10 %) – {median, low, high}."""
    if len(track) < 5:
        return None
    t = sorted(track)
    n = len(t)
    return {"median": t[n // 2], "low": t[n // 10], "high": t[min(n - 1, n - 1 - n // 10)]}


SYLLABLE_RE = re.compile(r"[aeiouyáéíóúůýě]+|(?<![aeiouyáéíóúůýě])[rl](?![aeiouyáéíóúůýě])", re.I)


def syllables(text: str) -> int:
    """Přibližný počet slabik (české samohlásky a slabičné r, l – „vlk“, „krk“)."""
    return sum(len(SYLLABLE_RE.findall(w)) or 1 for w in re.findall(r"[^\W\d_]+", text))


def reading_speed(text: str, seconds: float) -> dict | None:
    """Rychlost čtení věty: slova za minutu, slabiky za sekundu a slovní hodnocení (pro audioknihu)."""
    if seconds <= 0.3:
        return None
    words = len(re.findall(r"[^\W\d_]+", text))
    sps = syllables(text) / seconds
    verdict = ("pomalu" if sps < 3.6 else "trochu pomalu" if sps < 4.2 else "přirozeně" if sps <= 5.8
               else "trochu rychle" if sps <= 6.5 else "rychle")
    return {"wpm": round(words * 60 / seconds), "sps": round(sps, 1), "verdict": verdict}


class Recorder:
    """Nahrávání z mikrofonu (knihovna sounddevice, 22050 Hz mono 16 bit)."""

    def __init__(self, rate: int = SAMPLE_RATE):
        self.rate = rate
        self._chunks: list[bytes] = []
        self._stream = None
        self.level = 0

    def recent(self, seconds: float = 0.05) -> bytes:
        """Posledních pár desítek milisekund nahrávky (pro živou výšku hlasu)."""
        need, out = int(self.rate * seconds) * 2, b""
        for c in reversed(self._chunks[-8:]):
            out = c + out
            if len(out) >= need:
                break
        return out[-need:]

    @property
    def seconds(self) -> float:
        return sum(len(c) for c in self._chunks) / 2 / self.rate

    def start(self):
        try:
            import sounddevice as sd
        except (ImportError, OSError) as e:
            raise StudioError(f"Nahrávání z mikrofonu není k dispozici ({e}).") from e

        self._chunks = []

        def cb(indata, frames, time_info, status):
            b = bytes(indata)
            self._chunks.append(b)
            s = _samples(b)
            self.level = max((abs(x) for x in s), default=0)

        try:
            self._stream = sd.RawInputStream(samplerate=self.rate, channels=1, dtype="int16", callback=cb)
            self._stream.start()
        except Exception as e:  # noqa: BLE001 – žádný mikrofon, obsazený
            raise StudioError(f"Mikrofon nejde spustit: {e}. Je připojený a povolený (Nastavení Windows → "
                              "Ochrana osobních údajů → Mikrofon)?") from e

    def stop(self) -> bytes:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        return b"".join(self._chunks)


# ------------------------------------------------------------------ import hotového hlasu
def custom_voices_dir() -> Path:
    import tts_win

    d = tts_win.piper_dir() / "voices" / "vlastni"
    d.mkdir(parents=True, exist_ok=True)
    return d


def import_voice(onnx: str | Path, name: str = "") -> Path:
    """Hlas Piper (.onnx a vedle něj .onnx.json) → mezi vlastní hlasy (čtečka a audiokniha)."""
    onnx = Path(onnx)
    cfg = onnx.with_name(onnx.name + ".json")
    if not cfg.is_file():
        alt = onnx.with_suffix(".json")
        cfg = alt if alt.is_file() else cfg
    if onnx.suffix.lower() != ".onnx" or not onnx.is_file():
        raise StudioError("Vyberte soubor hlasu Piper s příponou .onnx.")
    if not cfg.is_file():
        raise StudioError(f"Vedle hlasu chybí nastavení „{onnx.name}.json“ (stáhněte oba soubory).")
    try:
        c = json.loads(cfg.read_text(encoding="utf-8"))
        assert "phoneme_id_map" in c and c.get("audio", {}).get("sample_rate")
    except (ValueError, AssertionError) as e:
        raise StudioError("Soubor .onnx.json není nastavení hlasu Piper.") from e
    if name.strip():
        c["dataset"] = name.strip()
    stem = safe(name or c.get("dataset") or onnx.stem)
    dst = custom_voices_dir() / f"{stem}.onnx"
    shutil.copyfile(onnx, dst)
    Path(str(dst) + ".json").write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    return dst


def remove_voice(onnx: str | Path) -> None:
    p = Path(onnx)
    for f in (p, Path(str(p) + ".json")):
        f.unlink(missing_ok=True)
