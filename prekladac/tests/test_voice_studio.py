"""Vlastní hlas: věty k nahrání, kontrola nahrávek, export LJSpeech a import hlasu Piper do čtečky a audioknihy."""
import json
import math
import struct
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voice_studio as vs  # noqa: E402


@pytest.fixture(autouse=True)
def appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))


def speech(seconds=1.5, rate=22050, lead=0.6, amp=8000):
    """Ticho – „řeč“ (tón) – ticho."""
    n_lead = int(lead * rate)
    body = [int(amp * math.sin(t / 5)) for t in range(int(seconds * rate))]
    return struct.pack(f"<{n_lead}h", *([0] * n_lead)) + struct.pack(f"<{len(body)}h", *body) + struct.pack(f"<{n_lead}h", *([0] * n_lead))


def test_sentences_from_text_filters():
    text = ("Byl pozdní večer, první máj, večerní máj, byl lásky čas. Krátká věta. V roce 1836 vyšel Máj. "
            "Viz str. 5 a také kap. 3 v knize o lese. Hrdliččin zval ke lásce hlas, kde borový zaváněl háj! "
            "Byl pozdní večer, první máj, večerní máj, byl lásky čas.")
    got = vs.sentences_from_text(text)
    assert got == ["Byl pozdní večer, první máj, večerní máj, byl lásky čas.",
                   "Hrdliččin zval ke lásce hlas, kde borový zaváněl háj!"]


def test_record_trim_quality_and_export(tmp_path):
    ds = vs.Dataset("Můj hlas", root=tmp_path)
    assert ds.name == "Můj_hlas" and len(ds.sentences) == len(vs.STARTER)
    q = ds.save_take(0, speech(2.5))
    assert q["ok"], q
    import wave
    with wave.open(str(ds.wav_path(0)), "rb") as w:
        assert (w.getframerate(), w.getnchannels()) == (22050, 1)
        assert w.getnframes() / 22050 < 2.5 + 0.4, "ticho na začátku a konci oříznuté"
    bad = ds.save_take(1, speech(0.3, amp=100))
    assert not bad["ok"] and any("potichu" in p for p in bad["problems"])
    assert ds.recorded() == [0, 1] and ds.next_missing() == 2
    with pytest.raises(vs.StudioError, match="aspoň 300"):
        ds.export_zip(tmp_path / "x.zip")
    ds.add_sentences([f"Tohle je doplňková věta číslo {'jedna dva tři čtyři pět'.split()[k % 5]} {k}." for k in range(20)])
    for i in range(2, 50):
        ds.save_take(i, speech(2.0))
    out = ds.export_zip(tmp_path / "hlas.zip")
    z = zipfile.ZipFile(out)
    meta = z.read("Můj_hlas/metadata.csv").decode("utf-8").splitlines()
    assert meta[0] == f"0001.wav|{vs.STARTER[0]}" and len(meta) == 50
    assert "Můj_hlas/wavs/0050.wav" in z.namelist()
    before = len(ds.sentences)
    assert ds.add_sentences(["Nová věta pro hlas k nahrání.", vs.STARTER[0]]) == 1 and len(ds.sentences) == before + 1
    assert vs.Dataset("Můj hlas", root=tmp_path).sentences[-1] == "Nová věta pro hlas k nahrání."


def fake_voice(folder: Path, name="test") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    onnx = folder / f"{name}.onnx"
    onnx.write_bytes(b"ONNX")
    (folder / f"{name}.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 22050}, "phoneme_id_map": {"a": [1]},
                                                          "language": {"code": "cs_CZ"}, "espeak": {"voice": "cs"}}))
    return onnx


def test_import_voice_appears_in_reader_and_audiobook(tmp_path, monkeypatch):
    import audiobook as ab
    import tts_win

    src = fake_voice(tmp_path / "stazene", "cs_CZ-muj-medium")
    dst = vs.import_voice(src, "Michal")
    assert dst.name == "Michal.onnx" and json.loads(Path(str(dst) + ".json").read_text())["dataset"] == "Michal"
    voices = tts_win.custom_piper_voices("cs")
    assert voices[0]["name"] == "piper:vlastni/Michal" and "vlastní hlas" in voices[0]["label"]
    assert tts_win.custom_piper_voices("en") == []
    monkeypatch.setattr(tts_win, "piper_exe", lambda: tmp_path / "piper.exe")
    assert any(v["name"] == "piper:vlastni/Michal" for v in tts_win.piper_installed("cs"))
    assert "vlastni:Michal" in ab.all_voices()
    calls = []
    monkeypatch.setattr(tts_win, "piper_synthesize", lambda text, model, rate, out, timeout=300: calls.append(model))
    ab.make_synth("vlastni:Michal")("Ahoj.", str(tmp_path / "o.wav"))
    assert calls == [str(dst)]
    with pytest.raises(vs.StudioError, match=".onnx.json"):
        bad = tmp_path / "bez.onnx"
        bad.write_bytes(b"x")
        vs.import_voice(bad)
    vs.remove_voice(dst)
    assert tts_win.custom_piper_voices() == []


def test_colab_notebook_is_valid():
    nb = json.loads((Path(vs.__file__).parent / "tools" / "vlastni_hlas_colab.ipynb").read_text(encoding="utf-8"))
    src = "".join("".join(c["source"]) for c in nb["cells"])
    assert "piper.train" in src and "export_onnx" in src and "--data.espeak_voice" in src and "warmstart_ckpt" in src
    assert nb["metadata"]["accelerator"] == "GPU"


def test_normalize_volume_same_for_quiet_and_loud(tmp_path):
    """Srovnání hlasitosti: tichá i hlasitá věta skončí stejně nahlas, nic nepřebudí, ticho se nezesílí přes míru."""
    quiet, loud = speech(1.5, amp=1200), speech(1.5, amp=20000)
    lq, ll = vs.speech_level(vs.normalize(quiet)), vs.speech_level(vs.normalize(loud))
    assert abs(lq - ll) < 0.5 and abs(lq - vs.speech_level(speech(1.0, amp=round(3500 * 2 ** 0.5)))) < 0.6
    peak = speech(1.0, amp=4000)[: -2] + struct.pack("<h", 32000)          # jedna ostrá špička
    out = struct.unpack(f"<{len(peak) // 2}h", vs.normalize(peak))
    assert max(abs(x) for x in out) < 32767
    hum = speech(1.0, amp=40)                                              # jen šum → zesílí nejvýš MAX_GAIN
    assert max(abs(x) for x in struct.unpack(f"<{len(hum) // 2}h", vs.normalize(hum))) <= 40 * vs.MAX_GAIN + 2
    done = vs.normalize(quiet)
    assert vs.normalize(done) == done                                      # podruhé už nic nemění


def test_dataset_normalizes_takes_export_and_existing(tmp_path):
    import io
    import wave

    ds = vs.Dataset("Hlas", root=tmp_path)
    ds.add_sentences([f"Testovací věta číslo {i} pro nahrávání." for i in range(60)])
    assert ds.normalize
    ds.save_take(0, speech(2.0, amp=1500))
    with wave.open(str(ds.wav_path(0)), "rb") as w:
        lvl = vs.speech_level(w.readframes(w.getnframes()))
    assert abs(lvl - vs.speech_level(vs.normalize(speech(2.0, amp=9000)))) < 0.5
    ds.normalize = False
    ds.save()
    ds = vs.Dataset("Hlas", root=tmp_path)
    assert not ds.normalize
    for i in range(1, 50):
        ds.save_take(i, speech(2.0, amp=1500 + 300 * (i % 5)))              # bez srovnání různě nahlas
    ds.normalize = True
    out = ds.export_zip(tmp_path / "h.zip")
    with zipfile.ZipFile(out) as z, wave.open(io.BytesIO(z.read("Hlas/wavs/0003.wav")), "rb") as w:
        assert abs(vs.speech_level(w.readframes(w.getnframes())) - lvl) < 0.5   # v ZIPu srovnané
    assert ds.normalize_all() == 49 and ds.normalize_all() == 0


def test_other_piper_voices_in_audiobook(tmp_path, monkeypatch):
    """Ručně stažený hlas Piper ve složce voices a slovenská Lili se ukážou i v audioknize."""
    import audiobook as ab
    import tts_win

    voices = tts_win.piper_dir() / "voices"
    fake_voice(voices, "cs_CZ-jirka-medium")                        # Jirka je v nabídce vždy, jen jednou
    fake_voice(voices, "sk_SK-lili-medium")
    other = fake_voice(voices / "dalsi", "cs_CZ-hana-medium")
    (voices / "bez-nastaveni.onnx").write_bytes(b"x")               # bez .onnx.json nejde použít
    monkeypatch.setattr(tts_win, "piper_exe", lambda: tmp_path / "piper.exe")
    assert [v["model"] for v in tts_win.other_piper_voices()] == [str(other)]
    all_v = ab.all_voices()
    assert "piper:cs_CZ-hana-medium" in all_v and "piper:sk_SK-lili-medium" in all_v
    assert not any(k.startswith("piper:cs_CZ-jirka") for k in all_v) and "jirka" in all_v
    calls = []
    monkeypatch.setattr(tts_win, "piper_synthesize", lambda text, model, rate, out, timeout=300: calls.append(model))
    ab.make_synth("piper:cs_CZ-hana-medium")("Ahoj.", str(tmp_path / "o.wav"))
    assert calls == [str(other)]


def test_pitch_and_reading_speed():
    import numpy as np

    r = vs.SAMPLE_RATE
    t = np.arange(int(r * 0.05)) / r
    for hz in (95, 160, 240):
        tone = (7000 * np.sin(2 * np.pi * hz * t) + 2500 * np.sin(4 * np.pi * hz * t)).astype(np.int16).tobytes()
        assert abs(vs.pitch_hz(tone, r) - hz) < 2
    assert vs.pitch_hz(b"\0" * 4000, r) is None                     # ticho
    noise = (np.random.default_rng(1).normal(0, 4000, len(t))).astype(np.int16).tobytes()
    assert vs.pitch_hz(noise, r) is None                            # sykavky / šum bez výšky
    t2 = np.arange(r) / r
    track = vs.pitch_track((6000 * np.sin(2 * np.pi * 130 * t2)).astype(np.int16).tobytes(), r)
    s = vs.pitch_summary(track)
    assert s and abs(s["median"] - 130) < 2 and s["low"] <= s["median"] <= s["high"]
    assert vs.syllables("Vlk běžel přes krk hory.") == 7
    sp = vs.reading_speed("Bylo jednou jedno malé město u řeky.", 2.6)
    assert sp == {"wpm": 162, "sps": 5.0, "verdict": "přirozeně"}
    assert vs.reading_speed("Bylo jednou jedno malé město u řeky.", 6.0)["verdict"] == "pomalu"
    assert vs.reading_speed("Bylo jednou jedno malé město u řeky.", 1.6)["verdict"] == "rychle"


def test_delete_voice(tmp_path):
    """Hlas jde odstranit ze seznamu (složka s větami a nahrávkami)."""
    vs.Dataset("prvni")
    vs.Dataset("druhy")
    assert vs.voice_names() == ["druhy", "prvni"]
    assert vs.delete_voice("druhy") and vs.voice_names() == ["prvni"]
    assert not vs.delete_voice("neni")


def test_training_text_has_no_csv_quotes():
    """Rovná uvozovka (rozdělená přímá řeč) by Piperu v metadata.csv slepila řádky do jedné obří věty."""
    import csv
    import io

    from voice_studio import training_text

    assert training_text('"Kde jsi byla?') == "Kde jsi byla?"
    assert training_text("a | b\nc") == "a b c"
    rows = "\n".join(f"{i}.wav|{training_text(t)}" for i, t in
                     enumerate(['"Kde jsi byla?', "Druhá věta.", 'Čekala jsem."', "Čtvrtá."]))
    assert len(list(csv.reader(io.StringIO(rows), delimiter="|"))) == 4
