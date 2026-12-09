"""✂ Hotový film → střih a úpravy: oříznutí, přechody, filtry, text v obraze a další jazykové stopy (FFmpeg)."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media  # noqa: E402
import video_edit as ve  # noqa: E402

FF = shutil.which("ffmpeg")
need_ff = pytest.mark.skipif(not FF, reason="chybí FFmpeg")


def _clip(path: Path, seconds: float, color: str, audio=True):
    args = [FF, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:size=320x180:rate=25:d={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=f=440:d={seconds}", "-shortest", "-c:a", "aac"]
    subprocess.run(args + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


def film_folders(tmp_path):
    cz, en = tmp_path / "cz", tmp_path / "en"
    cz.mkdir()
    en.mkdir()
    _clip(cz / "01 Začátek.mp4", 4, "red")
    _clip(cz / "02 Druhá.mp4", 3, "blue", audio=False)          # video bez zvuku
    (cz / "01 Začátek.srt").write_text("1\n00:00:00,500 --> 00:00:02,000\nAhoj\n\n"
                                       "2\n00:00:03,000 --> 00:00:03,900\nKonec\n", encoding="utf-8")
    _clip(en / "01 Beginning.mp4", 5, "green")                   # jiná délka → tempo se přizpůsobí
    _clip(en / "02 Second.mp4", 2, "white")
    (en / "01 Beginning.srt").write_text("1\n00:00:01,000 --> 00:00:04,000\nHello\n", encoding="utf-8")
    return cz, en


def info(path) -> str:
    return subprocess.run([FF, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr


def test_clip_edit_dict_roundtrip_and_summary():
    e = ve.ClipEdit(cut_start=1, transition="fade", text="Ahoj", filter="sepia")
    assert ve.ClipEdit.from_dict(e.to_dict()) == e and "volume" not in e.to_dict()
    assert ve.ClipEdit().is_empty() and e.summary() == "✂ 🎨 T ⇢"
    assert ve.ClipEdit.from_dict({"transition": "nic", "filter": "?", "neznámé": 1}) == ve.ClipEdit()


def test_save_and_load_edits(tmp_path):
    ve.save_edits(tmp_path, {"01 a.mp4": {"filter": "bw"}, "02 b.mp4": {}}, [{"folder": "x", "lang": "eng"}],
                  {"fade_ends": True})
    clips, langs, opts = ve.load_edits(tmp_path)
    assert clips == {"01 a.mp4": {"filter": "bw"}} and langs[0]["lang"] == "eng" and opts["fade_ends"]
    ve.save_edits(tmp_path, {}, [], {"fade_ends": False})          # bez úprav → soubor zmizí
    assert not (tmp_path / ve.EDITS_FILE).exists()


def test_text_png(tmp_path):
    from PIL import Image

    ve.text_png("Dlouhý text, který se musí zalomit na víc řádků", (320, 180), "bottom", tmp_path / "t.png")
    im = Image.open(tmp_path / "t.png")
    assert im.mode == "RGBA" and im.size == (320, 180)
    assert im.getpixel((5, 5))[3] == 0 and im.getpixel((160, 150))[3] > 0   # nahoře průhledné, dole text


@need_ff
def test_export_with_transition_filter_text_and_languages(tmp_path):
    cz, en = film_folders(tmp_path)
    tracks = media.load_folder(cz, "video", FF)
    lang = ve.load_language(FF, en, "eng")
    edits = [ve.ClipEdit(cut_start=0.5, transition="fadeblack", trans_dur=1, filter="sepia", text="Kapitola 1",
                         text_start=0.5, text_dur=2),
             ve.ClipEdit(filter="bw", volume=50, text="Konec", text_pos="center")]
    out = ve.export_edited(FF, tracks, ["Začátek", "Druhá"], edits, tmp_path / "film.mkv", "mkv", book="Kniha",
                           langs=[lang], fade_ends=True, log=lambda m: None)
    text = info(out)
    assert text.count("Chapter #") == 2 and "start 2.500000" in text                 # 3,5 s − 1 s přechod
    assert "(cze): Audio" in text and "(eng): Audio" in text
    assert "(cze): Subtitle" in text and "(eng): Subtitle" in text
    seconds, _ = media.probe(FF, out)
    assert 5.3 < seconds < 5.8                                                      # 3,5 + 3 − 1
    # barvy: sépie na červeném klipu, černobílý modrý klip
    frame = tmp_path / "f.png"
    subprocess.run([FF, "-loglevel", "error", "-y", "-ss", "4.8", "-i", str(out), "-frames:v", "1", str(frame)],
                   check=True)
    from PIL import Image

    r, g, b = Image.open(frame).convert("RGB").getpixel((5, 5))
    assert abs(r - g) < 8 and abs(g - b) < 8                                        # černobílá


@need_ff
def test_export_parts_and_plain_cut(tmp_path):
    cz, _en = film_folders(tmp_path)
    tracks = media.load_folder(cz, "video", FF)
    edits = [ve.ClipEdit(cut_end=1, transition="fade"), ve.ClipEdit()]
    files = ve.export_edited_parts(FF, tracks, ["Začátek", "Druhá"], edits, tmp_path / "ven", "mp4",
                                   log=lambda m: None)
    assert [f.name for f in files] == ["01 Začátek.mp4", "02 Druhá.mp4"]
    assert 2.8 < media.probe(FF, files[0])[0] < 3.3
    out = ve.export_edited(FF, tracks, ["a", "b"], [ve.ClipEdit(), ve.ClipEdit()], tmp_path / "x.webm", "webm",
                           fast=True, log=lambda m: None)
    assert 6.8 < media.probe(FF, out)[0] < 7.3                                       # střih bez přechodu
