"""Přepis audioknihy na text (whisper.cpp): příkaz, čtení výsledku, odstavce, stažení programu a kniha z přepisu."""
import io
import json
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import transcribe as tsc  # noqa: E402

RESULT = {"transcription": [
    {"offsets": {"from": 0, "to": 2000}, "text": " Bylo jednou jedno město."},
    {"offsets": {"from": 2100, "to": 4000}, "text": " Žila v něm Marie."},
    {"offsets": {"from": 6000, "to": 7000}, "text": " – Pojď sem, řekla."},
    {"offsets": {"from": 7100, "to": 7200}, "text": "  "}]}


def test_command_and_parse():
    exe = Path("w") / "whisper-cli.exe"
    cmd = tsc.whisper_command(exe, Path("m.bin"), Path("a.wav"), Path("out") / "p")
    assert cmd[:10] == [str(exe), "-m", "m.bin", "-f", "a.wav", "-l", "cs", "-oj", "-of", str(Path("out") / "p")]
    assert "-pp" in cmd
    segs = tsc.parse_json(json.dumps(RESULT))
    assert segs == [(0, 2, "Bylo jednou jedno město."), (2.1, 4, "Žila v něm Marie."), (6, 7, "– Pojď sem, řekla.")]


def test_paragraphs_by_pause_sentences_and_dialogue():
    segs = tsc.parse_json(json.dumps(RESULT))
    assert tsc.paragraphs(segs) == ["Bylo jednou jedno město. Žila v něm Marie.", "– Pojď sem, řekla."]
    many = [(i, i + 1, f"Věta {i}.") for i in range(14)]
    assert len(tsc.paragraphs(many)) == 3                           # nejvýš 6 vět v odstavci


def test_download_picks_release_with_windows_program(tmp_path, monkeypatch):
    import free_engines

    monkeypatch.setenv("APPDATA", str(tmp_path))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Release/whisper-cli.exe", b"exe")
    releases = [{"assets": [{"name": "whisper-v1.9.6-xcframework.zip"}]},     # nejnovější bez programu pro Windows
                {"assets": [{"name": "whisper-bin-x64.zip", "size": 3_000_000, "browser_download_url": "u"}]}]

    def fake(url, **kw):
        return json.dumps(releases).encode() if "api.github.com" in url else buf.getvalue()

    monkeypatch.setattr(free_engines, "http_request", fake)
    exe = tsc.download_whisper(log=lambda m: None)
    assert exe.name == "whisper-cli.exe" and tsc.whisper_exe() == exe
    releases[1]["assets"] = []
    shutil.rmtree(tsc.whisper_dir())
    with pytest.raises(tsc.TranscribeError, match="není hotový program"):
        tsc.download_whisper(log=lambda m: None)


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("ffmpeg"), reason="falešný whisper je shellový skript")
def test_audiobook_to_project_with_fake_whisper(tmp_path, monkeypatch):
    import media

    monkeypatch.setenv("APPDATA", str(tmp_path))
    exe = tsc.whisper_dir() / "bin" / "whisper-cli"
    exe.parent.mkdir(parents=True)
    res = tmp_path / "vysledek.json"
    res.write_text(json.dumps(RESULT), encoding="utf-8")
    exe.write_text('#!/bin/sh\nwhile [ "$1" != "-of" ]; do shift; done\n'
                   f'echo "whisper_print_progress_callback: progress = 50%"\ncp "{res}" "$2.json"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    tsc.model_file("small").parent.mkdir(parents=True)
    tsc.model_file("small").write_bytes(b"m")
    audio = tmp_path / "kniha"
    audio.mkdir()
    for n in ("01 Začátek.mp3", "02 Konec.mp3"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=1", "-c:a", "libmp3lame",
                        str(audio / n)], check=True)
    tracks = media.load_folder(audio, "audio", "ffmpeg")
    seen = []
    proj = tsc.audiobook_to_project(tracks, "ffmpeg", "Kniha", log=lambda m: None, progress=seen.append)
    assert [c["title"] for c in proj["outline"]["chapters"]] == ["Začátek", "Konec"]
    assert proj["chapters"][0]["text"].startswith("Bylo jednou") and "<p>– Pojď sem" in proj["chapters"][1]["html"]
    assert proj["chapters"][0]["timing"][0] == [0, 2, "Bylo jednou jedno město."]
    assert 0.25 in seen and seen[-1] == 1.0
    import book_writer as bw

    bw.save_project(tmp_path / "k.kniha.json", proj)
    assert bw.load_project(tmp_path / "k.kniha.json")["outline"]["title"] == "Kniha"
