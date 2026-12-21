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


def test_tempo_and_short_film():
    """⏩ Tempo (vypnuto = jako dosud) a 📝 zkrácený film: vypravěč čte zkrácený text, scény zvlášť."""
    p, a, b = book()
    assert film.tempo(p) == "" and film.scene_words(p) == film.SCENE_WORDS
    paras = ["slovo " * 100] * 6
    assert len(film.default_scenes(paras, [], None)) == 3                         # vypnuto: po 150 slovech
    assert len(film.default_scenes(paras, [], None, 400)) == 2
    p["tempo"] = "fast"
    assert film.scene_words(p) == 400
    items = [{"prompt": "a girl at the door"}, {}]
    assert "a girl at the door" in film.prev_picture_hint(p, items, 1) and not film.prev_picture_hint(p, items, 0)
    assert not film.prev_picture_hint({}, items, 1)                               # bez tempa nic
    full = film.scenes_for(p, 0)
    film.save_scenes(p, 0, [{"start": 0, "image": a, "prompt": "full"}])
    asked = []

    def complete(system, user, schema, max_tokens):
        asked.append((system, user))
        return {"paragraphs": ["Petr přišel. „Ahoj,“ řekl.", "Pak odešel.", "  "]}

    short = film.ai_short(p, 0, complete, 3)
    assert short == ["Petr přišel. „Ahoj,“ řekl.", "Pak odešel."] and "neopakuj" in asked[0][0]
    assert "Zkrať na asi" in asked[0][1] and "Druhý odstavec" in asked[0][1]
    assert film.missing_short(p, [0]) == [0]
    film.set_short(p, 0, short)
    assert film.chapter_items(p, 0)[1] != short                                  # vypnutý zkrácený film
    p["film"]["short"] = True
    title, sp, imgs = film.chapter_items(p, 0)
    assert sp == short and imgs == [(0, a), (1, b)] and not film.missing_short(p, [0])
    assert film.scenes_for(p, 0)[0]["start"] == 0 and "prompt" not in film.scenes_for(p, 0)[0]
    film.save_scenes(p, 0, [{"start": 1, "image": b, "prompt": "short"}])
    assert film.scenes_for(p, 0) == [{"start": 1, "image": b, "prompt": "short"}]
    assert film.scene_text(p, 0, film.scenes_for(p, 0), 0) == "Pak odešel."
    assert film.estimate_minutes(p, [0]) < 0.2
    p["film"].pop("short")                                                        # zpět: celý film beze ztráty
    assert film.scenes_for(p, 0) == [{"start": 0, "image": a, "prompt": "full"}] and full
    assert b in book_images.used_names(p)                                          # obrázek ze zkrácených scén
    assert not film.short_outdated(p, 0)
    p["chapters"][0]["text"] += "\n\nNový."
    assert film.short_outdated(p, 0)
    long_p = {"outline": {"title": "T"}, "chapters": [{"text": "\n\n".join(["věta " * 400] * 8)}]}
    asked.clear()
    film.ai_short(long_p, 0, complete, 2)
    assert len(asked) >= 2 and "neopakuj ho, navaž" in asked[1][1]               # dlouhá kapitola po částech


def test_comic_tempo_prompt():
    import comic

    proj = {"outline": {"title": "T", "characters": []}, "chapters": []}
    assert comic.tempo_system(proj) == comic.AI_SYSTEM                            # vypnuto = beze změny
    proj["tempo"] = "balanced"
    sysm = comic.tempo_system(proj)
    assert "200–300" in sysm and comic.AI_PER_WORDS not in sysm and "NOVÝ okamžik" in sysm
    assert comic.AI_PER_WORDS in comic.tempo_system(proj, count=5)                # přesný počet zůstane
    asked = []

    def complete(system, user, schema, max_tokens):
        asked.append((system, user))
        return {"panels": [{"caption": f"Panel {len(asked)}.", "bubbles": [], "prompt": "a dragon"}]}

    comic.ai_panels(["x " * 4000] * 3, proj, complete, "", log=lambda m: None)
    assert len(asked) == 3 and "200–300" in asked[0][0]
    assert "Poslední panely" not in asked[0][1] and "Panel 1." in asked[1][1] and "neopakuj je" in asked[1][1]


def test_short_film_saves_each_part_and_resumes_after_stop():
    """📝 Zkrácení dlouhé kapitoly: každá hotová část se hned uloží; po zastavení AI pokračuje, kde skončila."""
    p = {"outline": {"title": "T"}, "chapters": [{"text": "\n\n".join(f"věta{i} " * 400 for i in range(8))}]}
    asked, parts = [], []

    def complete(system, user, schema, max_tokens):
        asked.append(user)
        return {"paragraphs": [f"Část {len(asked)}."]}

    def on_part(paras, done, total):
        parts.append((done, total))
        film.set_short_partial(p, 0, paras, done, total, 2)
        if done == 1:
            raise film.FilmError("Zastaveno.")  # jako Zastavit po první části

    with pytest.raises(film.FilmError):
        film.ai_short(p, 0, complete, 2, log=lambda m: None, on_part=on_part)
    total = parts[0][1]
    assert total >= 3 and film.short_paras(p, 0) == ["Část 1."]
    assert film.missing_short(p, [0]) == [0]                                      # rozepsané = ještě chybí
    assert film.short_partial(p, 0, 3) is None                                    # jiná délka → znovu od začátku
    part = film.short_partial(p, 0, 2)
    assert part["done"] == 1
    asked.clear()
    out = film.ai_short(p, 0, complete, 2, log=lambda m: None, resume=part)
    assert len(asked) == total - 1 and out[0] == "Část 1." and len(out) == total  # první část se nepíše znovu
    assert "věta0" not in asked[0] and "Část 1." in asked[0]                    # navazuje na hotový text
    film.set_short(p, 0, out)
    assert not film.missing_short(p, [0]) and film.short_partial(p, 0) is None
