"""Obrázkový film: scény z obrázků v knize, časy, titulky a skutečné video přes FFmpeg."""
import io
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audiobook as ab  # noqa: E402
import book_images  # noqa: E402
import film  # noqa: E402


def _img(color, size) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


def silent_synth(text, out):
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x10\x00" * int(16000 * max(0.3, len(text) / 60)))


def book():
    p = {"outline": {"title": "Zkušební kniha", "chapters": [{"title": "Začátek"}]}, "chapters": []}
    a = book_images.add_image(p, _img((200, 30, 30), (800, 600)), "jpg")
    b = book_images.add_image(p, _img((30, 30, 200), (600, 900)), "jpg")
    text = ("První odstavec. „Ahoj,“ řekl Petr.\n\n[obrázek]\n\nDruhý odstavec. " + "slovo " * 40
            + "\n\n[obrázek]\n\nTřetí. Konec.")
    html = "".join(f"<p>{t}</p>" for t in text.replace("[obrázek]", "@").split("\n\n"))
    p["chapters"].append({"text": text, "html": html.replace("<p>@</p>", f'<p><img src="{a}"></p>', 1)
                          .replace("<p>@</p>", f'<p><img src="{b}"></p>', 1)})
    return p, a, b


def test_scenes_follow_images_in_text():
    p, a, b = book()
    title, paras, imgs = film.chapter_items(p, 0)
    assert title == "Začátek" and len(paras) == 3 and imgs == [(1, a), (2, b)]
    assert film.scenes_for(p, 0) == [{"start": 0, "image": None}, {"start": 1, "image": a}, {"start": 2, "image": b}]
    p["cover"] = b                                                  # obálka = obrázek první scény
    assert film.scenes_for(p, 0)[0] == {"start": 0, "image": b}
    film.save_scenes(p, 0, [{"start": 2, "image": None}, {"start": 0, "image": a}])
    assert film.scenes_for(p, 0) == [{"start": 0, "image": a}, {"start": 2, "image": None}]
    assert not film.scenes_outdated(p, 0)
    p["chapters"][0]["text"] += "\n\nNový odstavec."                  # upravený text → scény zůstanou
    assert film.scenes_for(p, 0) == [{"start": 0, "image": a}, {"start": 2, "image": None}]
    assert film.scenes_outdated(p, 0)
    p["chapters"][0]["text"] = "Jen jeden odstavec."                  # scéna za koncem textu se vynechá
    assert film.scenes_for(p, 0) == [{"start": 0, "image": a}]


def test_image_at_end_of_paragraph_belongs_to_next():
    p = {"outline": {"chapters": [{"title": "A"}]}, "images": {"a.jpg": "eA==", "b.jpg": "eA=="},
         "chapters": [{"text": "x[obrázek]\n\ny\n\n[obrázek]z", "html": '<img src="a.jpg"><img src="b.jpg">'}]}
    assert film.chapter_items(p, 0)[2] == [(1, "a.jpg"), (2, "b.jpg")]


def test_long_text_gets_more_scenes_and_film_images_survive_prune():
    paras = ["slovo " * 100] * 5
    sc = film.default_scenes(paras, [(0, "x.jpg")])
    assert [s["start"] for s in sc] == [0, 2, 4] and all(s["image"] == "x.jpg" for s in sc)
    p, a, _b = book()
    extra = book_images.add_image(p, _img((0, 200, 0), (300, 300)), "jpg")
    film.save_scenes(p, 0, [{"start": 0, "image": extra}])
    book_images.prune(p)
    assert extra in p["images"]                                     # obrázek jen pro film se nesmaže


def test_scene_frames_and_subtitles():
    marks = [(-1, 0.0, 1.0, "Kapitola 1. Začátek."), (0, 2.0, 4.0, "Ahoj. Jak se máš?"), (1, 5.0, 8.0, "Dobře.")]
    counts = film.scene_frames(marks, [{"start": 0}, {"start": 1}], 9.0)
    assert sum(counts) == 9 * film.FPS and counts[0] == round(4.75 * film.FPS)
    srt = film.srt_from_marks(marks)
    assert "00:00:02,000 --> " in srt and "Jak se máš?" in srt and srt.count(" --> ") == 5


def test_camera_stays_inside_picture():
    for move in film.MOVES:
        for t in (0, 0.3, 1):
            left, top, k = film.camera_box(move, t, (1600, 900), (1280, 720))
            assert left >= 0 and top >= 0 and left + k * 1280 <= 1600.01 and top + k * 720 <= 900.01


def test_picture_letterbox_and_title_card():
    im = film.scene_picture(_img((30, 30, 200), (600, 900)), (320, 180))
    assert im.size == (320, 180) and im.getpixel((160, 90))[2] > 150 and im.getpixel((5, 90))[2] < 150
    assert film.scene_picture(None, (320, 180), "1. Začátek", "Kniha").size == (320, 180)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="chybí FFmpeg")
def test_make_film_real_video(tmp_path):
    p, _a, _b = book()
    files = film.make_film(p, tmp_path, silent_synth, size=(320, 180), log=lambda m: None,
                           ffmpeg=shutil.which("ffmpeg"))
    assert len(files) == 1 and files[0].name == "01 Začátek.mp4" and files[0].with_suffix(".srt").is_file()
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                          str(files[0])], capture_output=True, text=True).stdout.split()
    assert out == ["h264", "aac", "mov_text"]


def test_voice_set_multi(monkeypatch):
    monkeypatch.setattr(ab, "make_synth", lambda v, rate=1.0, engines=None: v)
    p, _a, _b = book()
    synth, voices, plan = ab.voice_set(p, "jirka", 1.0, {}, False)
    assert synth == "jirka" and voices is None and plan is None
    synth, voices, plan = ab.voice_set(p, "jirka", 1.0, {}, True)
    assert set(voices) == {"jirka", "antonin", "vlasta"} and plan(0, ["„Ahoj,“ řekl Petr."])


def test_even_scenes_count():
    paras = ["slovo " * 50] * 10
    sc = film.even_scenes(paras, [(3, "x")], 4, "obalka")
    assert [s["start"] for s in sc] == [0, 3, 5, 8] and sc[0]["image"] == "obalka" and sc[1]["image"] == "x"
    assert len(film.even_scenes(["a"], [], 20)) == 1                      # nejvýš tolik scén, kolik je odstavců
    assert len(film.even_scenes(["a " * 500, "b", "c"], [], 3)) == 3
