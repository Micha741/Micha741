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


def _mean_db(path, start=None, dur=None, stream="0:a:0") -> float:
    import re

    args = [FF, "-hide_banner"] + (["-ss", str(start)] if start is not None else []) + ["-i", str(path)]
    args += (["-t", str(dur)] if dur else []) + ["-map", stream, "-af", "volumedetect", "-f", "null", "-"]
    text = subprocess.run(args, capture_output=True, text=True).stderr
    m = re.search(r"mean_volume: (-?[0-9.]+|-inf) dB", text)
    return -200.0 if not m or m.group(1) == "-inf" else float(m.group(1))


@need_ff
def test_sounds_in_film_and_music(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import sounds

    cz, en = film_folders(tmp_path)
    tracks = media.load_folder(cz, "video", FF)
    lang = ve.load_language(FF, en, "eng", subs=False)
    # druhá kapitola nemá zvuk – s deštěm od 1 s už slyšet je
    e2 = ve.ClipEdit.from_dict({"sounds": [{"key": "dest", "start": 1, "vol": 60}, {"key": "hrom", "start": 1.5,
                                                                                    "dur": 1}, {"vol": 5}]})
    assert e2.summary() == "🔉" and ve.ClipEdit.from_dict(e2.to_dict()) == e2
    assert [s["loop"] for s in e2.sounds] == [True, False]                          # hrom je jeden úder
    out = ve.export_edited(FF, tracks, ["a", "b"], [ve.ClipEdit(), e2], tmp_path / "s.mkv", "mkv", langs=[lang],
                           log=lambda m: None)
    assert 6.8 < media.probe(FF, out)[0] < 7.3
    assert _mean_db(out, 4.2, 0.6) < -80                                            # 2. kapitola, ještě ticho
    assert _mean_db(out, 5.2, 1.5) > -45                                            # déšť (a hrom)
    assert _mean_db(out, 5.2, 1.5, "0:a:1") < -10                                   # podkres i v anglické stopě
    # vlastní zvuk z otevřené knihovny jako hudba celého filmu
    own = tmp_path / "melodie.wav"
    subprocess.run([FF, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=f=660:d=1", str(own)], check=True)
    key = sounds.add_own(own)
    assert key == "own:melodie.wav" and sounds.library()[key] == "🎵 melodie"
    out2 = ve.export_edited(FF, tracks, ["a", "b"], [ve.ClipEdit(), ve.ClipEdit()], tmp_path / "m.mp4", "mp4",
                            music=key, music_vol=40, fast=True, log=lambda m: None)
    assert _mean_db(out2, 4.5, 1.5) > -40                                           # hudba hraje i v tiché kapitole


@need_ff
def test_builtin_sounds_and_audiobook_mix(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    import sounds

    for key in ("dest", "hodiny", "kopyta"):
        p = sounds.sound_path(FF, key)
        assert p.is_file() and -2 < sounds._peak_db(FF, p) < 0                      # hlasitost srovnaná
    assert sounds.sound_path(FF, "dest") == p.parent / "dest.wav"                     # podruhé z mezipaměti
    voice = tmp_path / "kapitola.mp3"
    subprocess.run([FF, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "3",
                    str(voice)], check=True)
    out = sounds.mix_file(FF, voice, [{"key": "kroky", "start": 1}], tmp_path / "mix.flac", 3.0,
                          music_key="vitr", music_vol=20)
    assert 2.8 < media.probe(FF, out)[0] < 3.2 and _mean_db(out, 1.2, 1.5) > -50
    with pytest.raises(FileNotFoundError):
        sounds.sound_path(FF, "own:nic.wav")


def test_ai_suggests_few_sounds_with_times():
    import sounds

    class Fake:
        def complete(self, system, user, schema, max_tokens, cache=False):
            assert "[2] Venku začalo pršet." in user and "kopyta" in user
            return {"sounds": [{"key": "dest", "from": 2, "to": 3, "reason": "prší"},
                               {"key": "hrom", "from": 3, "to": 3, "reason": "úder"},
                               {"key": "neexistuje", "from": 0, "to": 0, "reason": ""}]}

    paras = ["a" * 90, "b" * 100, "Venku začalo pršet.".ljust(100), "Udeřil hrom.".ljust(100)]
    items = sounds.suggest(Fake(), "Titul 1234", paras, 40.0)           # 10 znaků titulu + 390 znaků = 40 s
    assert [it["key"] for it in items] == ["dest", "hrom"] and all(it["ai"] for it in items)
    assert items[0]["start"] == 20.0 and items[0]["dur"] == 20.0 and items[0]["loop"]
    assert items[1]["start"] == 30.0 and items[1]["dur"] == 0 and not items[1]["loop"] and items[1]["vol"] == 35
    assert sounds.suggest(Fake(), "T", [], 10) == []


def test_cut_ranges_and_time_mapping():
    e = ve.ClipEdit()
    e = ve.cut(e, 10, 0, 1)                                    # u začátku → oříznutí
    e = ve.cut(e, 10, 9.5, 10)                                 # u konce → oříznutí
    e = ve.cut(e, 10, 4, 5)                                    # uprostřed → vystřižené místo
    e = ve.cut(e, 10, 4.5, 6)                                  # překrývá se → sloučí
    assert (e.cut_start, e.cut_end, e.cuts) == (1, 0.5, [[4, 6]])
    r = ve.keep_ranges(10, e)
    assert r == [(1, 4), (6, 9.5)] and e.summary() == "✂"
    assert ve.out_time(r, 3) == 2 and ve.out_time(r, 5) == 3 and ve.out_time(r, 7) == 4
    assert ve.src_time(r, 4) == 7 and ve.out_span(r, 4.2, 5.8) is None
    assert ve.removed(10, e) == [(0, 1), (4, 6), (9.5, 10)]
    assert ve.uncut(e, 10, 5).cuts == [] and ve.uncut(e, 10, 0.5).cut_start == 0
    with pytest.raises(ValueError):
        ve.cut(e, 10, 1, 9.4)


def test_boxes_subs_and_old_text_migrate():
    e = ve.ClipEdit.from_dict({"boxes": [{"kind": "image", "x": 0.9, "w": 0.3, "image": "a.png"}, "x"],
                               "subs": [{"start": 2, "text": " "}, {"start": 1, "text": "Ahoj"}]})
    assert e.boxes[0]["x"] == pytest.approx(0.7) and not e.boxes[0]["bg"] and len(e.subs) == 1
    assert e.summary() == "▭ 💬" and ve.ClipEdit.from_dict(e.to_dict()) == e
    old = ve.ClipEdit(cut_start=1, text="Nápis", text_pos="top", text_start=0.5, text_dur=2)
    new = ve.text_box(old)
    assert new.text == "" and new.boxes[0]["start"] == 1.5 and new.boxes[0]["y"] == 0.05


def test_box_png(tmp_path):
    from PIL import Image

    pic = tmp_path / "p.png"
    Image.new("RGB", (40, 40), (0, 255, 0)).save(pic)
    ve.box_png({"kind": "text", "text": "Dlouhý text do malého políčka", "x": 0.1, "y": 0.1, "w": 0.4, "h": 0.2,
                "bg": True}, (320, 180), tmp_path / "t.png")
    im = Image.open(tmp_path / "t.png")
    assert im.getpixel((5, 5))[3] == 0 and im.getpixel((40, 25))[3] > 0
    ve.box_png({"kind": "image", "image": "p.png", "x": 0.5, "y": 0.5, "w": 0.25, "h": 0.25, "bg": False},
               (320, 180), tmp_path / "i.png", tmp_path)
    assert Image.open(tmp_path / "i.png").convert("RGBA").getpixel((200, 112))[:3] == (0, 255, 0)


@need_ff
def test_export_inner_cut_box_and_own_subtitle(tmp_path):
    cz, _en = film_folders(tmp_path)
    tracks = media.load_folder(cz, "video", FF)
    from PIL import Image

    Image.new("RGB", (40, 40), (0, 255, 0)).save(cz / "zelena.png")
    e = ve.cut(ve.ClipEdit(), 4, 1, 2.5)                       # 4 s → 2,5 s
    e = ve.ClipEdit.from_dict({**e.to_dict(),
                               "boxes": [{"kind": "image", "image": "zelena.png", "start": 2.6, "dur": 1.2,
                                          "x": 0, "y": 0, "w": 0.5, "h": 0.5, "bg": False}],
                               "subs": [{"start": 3, "dur": 0.8, "text": "Můj titulek"}]})
    out = ve.export_edited(FF, tracks, ["a", "b"], [e, ve.ClipEdit()], tmp_path / "c.mkv", "mkv",
                           log=lambda m: None)
    assert 5.3 < media.probe(FF, out)[0] < 5.8                                     # 2,5 + 3
    srt = tmp_path / "c.srt"
    subprocess.run([FF, "-loglevel", "error", "-y", "-i", str(out), "-map", "0:s:0", str(srt)], check=True)
    text = srt.read_text(encoding="utf-8")
    import re

    times = {m[2]: (float(m[0].replace(",", ".")[-6:]), float(m[1].replace(",", ".")[-6:]))
             for m in re.findall(r"(\S+) --> (\S+)\n(.+)", text)}
    assert times["Ahoj"] == pytest.approx((0.5, 1.0), abs=0.05)                    # 0,5–2 bez vystřiženého 1–2,5
    assert times["Můj titulek"] == pytest.approx((1.5, 2.3), abs=0.05)
    frame = tmp_path / "f.png"
    subprocess.run([FF, "-loglevel", "error", "-y", "-ss", "1.8", "-i", str(out), "-frames:v", "1", str(frame)],
                   check=True)
    im = Image.open(frame).convert("RGB")
    assert im.getpixel((80, 45))[1] > 200 and im.getpixel((300, 160))[0] > 200     # zelené políčko, červený film
