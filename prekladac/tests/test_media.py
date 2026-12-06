"""Hotové audioknihy a filmy: načtení složky, úpravy na místě a uložení do jiných formátů (FFmpeg)."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audiobook as ab  # noqa: E402
import film  # noqa: E402
import media  # noqa: E402
import test_film as tf  # noqa: E402

FF = shutil.which("ffmpeg")
need_ff = pytest.mark.skipif(not FF, reason="chybí FFmpeg")


def two_chapter_book():
    p, _a, _b = tf.book()
    p["chapters"].append(dict(p["chapters"][0]))
    p["outline"]["chapters"].append({"title": "Druhá"})
    return p


def audiobook_folder(tmp_path):
    pytest.importorskip("lameenc")
    files = ab.make_audiobook(two_chapter_book(), tmp_path, tf.silent_synth, cover=tf._img((200, 0, 0), (300, 300)),
                              log=lambda m: None)
    return files[0].parent


def chapters_in(path) -> int:
    return subprocess.run([FF, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr.count("Chapter #")


def test_mp3_retag_without_ffmpeg(tmp_path):
    folder = audiobook_folder(tmp_path)
    tracks = media.load_folder(folder, "audio", None)                      # i bez FFmpeg: názvy ze souborů
    assert [t.title for t in tracks] == ["Začátek", "Druhá"] and tracks[1].number == 2
    cover = media.mp3_cover(tracks[0].path)
    assert cover and cover[:2] == b"\xff\xd8"
    files = media.apply_changes(None, folder, list(reversed(tracks)), ["Úvod", "Konec"], [], "audio", "Kniha 2",
                                "Já", None, False)
    assert [f.name for f in files] == ["01 Úvod.mp3", "02 Konec.mp3"] and media.mp3_cover(files[0]) == cover
    assert (folder / "Kniha 2.m3u").read_text(encoding="utf-8").splitlines()[2] == "01 Úvod.mp3"
    data = files[0].read_bytes()
    assert "1. Úvod".encode("utf-16-le") in data[:3000] and media.strip_id3(data)[:2] in (b"\xff\xfb", b"\xff\xf3",
                                                                                            b"\xff\xf2", b"\xff\xe3")
    media.apply_changes(None, folder, media.load_folder(folder, "audio")[:1], ["Úvod"],
                        media.load_folder(folder, "audio")[1:], "audio", "K", "", b"\x89PNGobr", True)
    assert [p.name for p in sorted(folder.glob("*.mp3"))] == ["01 Úvod.mp3"]
    assert media.mp3_cover(folder / "01 Úvod.mp3") == b"\x89PNGobr"


@need_ff
def test_audio_export_m4b_with_chapters_and_opus(tmp_path):
    tracks = media.load_folder(audiobook_folder(tmp_path), "audio", FF)
    assert all(t.seconds > 5 for t in tracks) and tracks[0].meta["album"] == "Zkušební kniha"
    out = media.export_audio(FF, tracks, ["A", "B"], tmp_path / "m4b", "m4b", 64, False, "Kniha", "Autor",
                             media.mp3_cover(tracks[0].path), log=lambda m: None)
    assert len(out) == 1 and out[0].suffix == ".m4b" and chapters_in(out[0]) == 2       # M4B vždy jeden soubor
    sec, meta = media.probe(FF, out[0])
    assert abs(sec - sum(t.seconds for t in tracks)) < 0.5 and meta["artist"] == "Autor"
    out = media.export_audio(FF, tracks, ["A", "B"], tmp_path / "opus", "opus", 64, False, "Kniha", "", None,
                             log=lambda m: None)
    assert [p.name for p in out] == ["01 A.opus", "02 B.opus"] and (tmp_path / "opus" / "Kniha.m3u").is_file()


@need_ff
def test_video_export_single_mkv_and_burned_subtitles(tmp_path):
    files = film.make_film(two_chapter_book(), tmp_path, tf.silent_synth, size=(320, 180), log=lambda m: None, ffmpeg=FF)
    tracks = media.load_folder(files[0].parent, "video", FF)
    assert [t.title for t in tracks] == ["Začátek", "Druhá"]
    srt = media.merged_srt(tracks)
    assert srt.count(" --> ") == 2 * files[0].with_suffix(".srt").read_text(encoding="utf-8").count(" --> ")
    out = media.export_video(FF, tracks, ["A", "B"], tmp_path / "mkv", "mkv", 0, True, False, "Kniha",
                             log=lambda m: None)
    assert chapters_in(out[0]) == 2 and abs(media.probe(FF, out[0])[0] - sum(t.seconds for t in tracks)) < 0.6
    streams = subprocess.run([FF.replace("ffmpeg", "ffprobe"), "-v", "error", "-show_entries", "stream=codec_name",
                              "-of", "csv=p=0", str(out[0])], capture_output=True, text=True).stdout.split()
    assert streams == ["h264", "aac", "subrip"]
    if media.has_libass(FF):
        out = media.export_video(FF, tracks[:1], ["A"], tmp_path / "burn", "mp4", 120, False, True, "Kniha",
                                 log=lambda m: None)
        assert out[0].name == "01 A.mp4" and not out[0].with_suffix(".srt").exists()
