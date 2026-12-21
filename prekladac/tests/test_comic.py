"""Komiks: scénář panelů (bez AI i s AI), text panelu, rozvržení stránek, uložení PDF/CBZ/PNG a scény filmu."""

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import book_images  # noqa: E402
import comic  # noqa: E402
import film  # noqa: E402
from test_film import _img, book  # noqa: E402


def test_auto_panels_split_narration_and_speech():
    paras = ["Bylo jednou malé město u řeky, kde žila Marie se svým psem a celé dny chodila lesem a po loukách.",
             "„Pojď sem,“ řekla Marie. „Musíme domů.“", "Pes zaštěkal.", "„Hned jdu!“ zavolal Petr."]
    panels = comic.auto_panels(paras, {"Marie": {"gender": "f"}, "Petr": {"gender": "m"}})
    assert panels[0]["caption"].startswith("Bylo jednou")
    assert panels[0]["bubbles"] == [{"who": "Marie", "text": "Pojď sem. Musíme domů."}]  # jedna bublina, bez „řekla“
    assert panels[1] == {"caption": "Pes zaštěkal.", "bubbles": [{"who": "Petr", "text": "Hned jdu!"}],
                         "image": None}
    long = comic.auto_panels([("Věta má pět slov. " * 30).strip()], {})
    assert len(long) > 1 and all(len(p["caption"].split()) <= comic.PANEL_WORDS for p in long)


def test_panel_text_roundtrip():
    p = {"caption": "Ráno.", "bubbles": [{"who": "Marie", "text": "Ahoj!"}, {"who": "", "text": "Kdo je tam?"}]}
    text = comic.panel_text(p)
    assert text == "Vypravěč: Ráno.\nMarie: Ahoj!\n?: Kdo je tam?"
    assert comic.parse_panel_text(text) == (p["caption"], p["bubbles"])
    assert comic.parse_panel_text("jen text bez jména") == ("jen text bez jména", [])


def test_saved_script_until_text_changes():
    p, a, _b = book()
    p["chapters"][0]["html"] = ""                                   # obrázek už jen v komiksu
    first = comic.panels_for(p, 0)
    assert first and all(x["image"] is None for x in first)
    comic.save_panels(p, 0, [{"caption": "Můj panel", "bubbles": [], "image": a}])
    assert comic.panels_for(p, 0)[0]["caption"] == "Můj panel"
    assert a in book_images.used_names(p)                         # obrázek komiksu se nesmaže
    assert not comic.script_outdated(p, 0)
    # úprava textu kapitoly v okně knihy: ručně psaný scénář zůstane, jen se ukáže upozornění
    p["chapters"][0]["text"] += "\n\nNový odstavec."
    assert comic.panels_for(p, 0)[0]["caption"] == "Můj panel" and comic.script_outdated(p, 0)
    # nová kapitola před ní: scénář se najde pod novým číslem, nová kapitola dostane vlastní panely
    comic.save_panels(p, 0, [{"caption": "Můj panel", "bubbles": [], "image": a, "prompt": "drak na kopci"}])
    p["chapters"].insert(0, {"text": "Úplně jiný začátek knihy.", "html": ""})
    p["outline"]["chapters"].insert(0, {"title": "Prolog"})
    assert comic.panels_for(p, 1)[0]["prompt"] == "drak na kopci" and not comic.script_outdated(p, 1)
    assert comic.panels_for(p, 0)[0]["caption"] != "Můj panel"


def test_ai_panels_with_style_prompt():
    p, _a, _b = book()
    calls = []

    def complete(system, user, schema, max_tokens):
        calls.append(user)
        return {"panels": [{"caption": "Petr vejde.", "bubbles": [{"who": "Petr", "text": "Ahoj!"}],
                            "prompt": "a boy enters a room"}, {"caption": "", "bubbles": [], "prompt": ""}]}

    panels = comic.ai_panels(["Odstavec. " * 200, "Druhý. " * 200], p, complete, "Komiks", log=lambda m: None)
    assert len(calls) == 1 and "Zkušební kniha" in calls[0]
    assert len(panels) == 1 and panels[0]["prompt_for"] == "sd" and panels[0]["prompt"].startswith("a boy enters a room, comic book art")
    many = comic.ai_panels(["x " * 4000] * 3, p, complete, "", log=lambda m: None)
    assert len(calls) == 4 and len(many) == 3                       # dlouhá kapitola po částech


def test_layout_rows_and_pages():
    short = {"caption": "Krátce.", "bubbles": []}
    wide = {"caption": "slovo " * 50, "bubbles": []}
    assert comic.layout([short] * 4) == [[[0, 1], [2, 3]]]
    assert comic.layout([short, wide, short]) == [[[0], [1], [2]]]
    assert len(comic.layout([short] * 13)) == 3                    # 3 řady po 2 panelech na stránku


def test_pages_and_formats(tmp_path):
    p, a, _b = book()
    comic.save_panels(p, 0, [{"caption": "Začátek příběhu.", "bubbles": [{"who": "Petr", "text": "Ahoj!"}],
                              "image": a}, {"caption": "", "bubbles": [{"who": "", "text": "Kdo je tam?" * 30}],
                                            "image": None}])
    pages = comic.book_pages(p, [0], size=(400, 566), log=lambda m: None)
    assert len(pages) == 3 and pages[2].size == (400, 566)          # obálka, titulní stránka, panely
    assert pages[2].getpixel((60, 120))[0] > 150                     # červený obrázek panelu
    pdf = comic.save(pages, tmp_path / "k", "pdf", "Kniha")
    assert pdf.read_bytes().startswith(b"%PDF")
    cbz = comic.save(pages, tmp_path / "k", "cbz", "Kniha", "Autor")
    with zipfile.ZipFile(cbz) as z:
        assert z.namelist() == ["001.jpg", "002.jpg", "003.jpg", "ComicInfo.xml"]
        assert b"<PageCount>3</PageCount>" in z.read("ComicInfo.xml")
    folder = comic.save(pages, tmp_path / "k", "png", "Kniha")
    assert sorted(x.name for x in folder.iterdir()) == ["001.png", "002.png", "003.png"]


def test_film_scenes_from_comic_pictures():
    p, a, b = book()
    _t, paras, _i = film.chapter_items(p, 0)
    comic.save_panels(p, 0, [{"caption": paras[0], "bubbles": [], "image": a},
                             {"caption": "bez obrázku", "bubbles": [], "image": None},
                             {"caption": paras[1], "bubbles": [], "image": b}])
    scenes = film.scenes_from_comic(p, 0)
    assert scenes[0] == {"start": 0, "image": a} and scenes[1]["image"] == b and scenes[1]["start"] >= 1
    comic.save_panels(p, 0, [{"caption": "x", "bubbles": [], "image": None}])
    assert film.scenes_from_comic(p, 0) == []


def test_photos_spread_over_audiobook():
    assert film.split_photos([60, 60], 4) == [[(0, 30.0), (1, 30.0)], [(2, 30.0), (3, 30.0)]]
    assert film.split_photos([10, 10, 10], 1) == [[(0, 10.0)], [(0, 10.0)], [(0, 10.0)]]
    parts = film.split_photos([31, 29], 3)                           # krátký zbytek fotky se přidá sousední
    assert all(s >= film.MIN_PHOTO for part in parts for _j, s in part)
    assert abs(sum(s for part in parts for _j, s in part) - 60) < 1e-6


def test_list_photos_natural_order(tmp_path):
    for n in ("f10.jpg", "f2.png", "f1.JPG", "pozn.txt"):
        (tmp_path / n).write_bytes(_img((1, 2, 3), (10, 10)) if n != "pozn.txt" else b"x")
    assert [x.name for x in film.list_photos(tmp_path)] == ["f1.JPG", "f2.png", "f10.jpg"]


def test_dialog_with_dashes_each_speaker_own_bubble():
    paras = ["– Kam jdeš? – zeptal se Hasan. – Do města, – odpověděla Kateřina.", "—Počkej! —zavolal Hasan."]
    panels = comic.auto_panels(paras, {"Hasan": {"gender": "m"}, "Kateřina": {"gender": "f"}})
    assert [(b["who"], b["text"]) for b in panels[0]["bubbles"]] == [
        ("Hasan", "Kam jdeš?"), ("Kateřina", "Do města."), ("Hasan", "Počkej!")]


def test_ai_script_without_dialog_falls_back_to_bubbles():
    p, _a, _b = book()
    msgs = []

    def lazy_ai(system, user, schema, max_tokens):              # AI dala rozhovor jen do vyprávění
        assert "VŽDY do bubbles" in system
        return {"panels": [{"caption": "Petr pozdravil.", "bubbles": [], "prompt": "a boy waving"}]}

    panels = comic.ai_panels(["„Ahoj,“ řekl Petr.", "Pak odešel domů."], p, lazy_ai, "", log=msgs.append)
    assert any(b["text"].startswith("Ahoj") for x in panels for b in x["bubbles"])
    assert any("vynechala repliky" in m for m in msgs) and panels[0]["prompt"].endswith("a boy waving")


def test_panel_context_gives_story_before_panel():
    """Popis obrázku k políčku jen s replikou dostane i předchozí políčka (místo, postavy)."""
    import comic

    panels = [{"caption": "Rozárka stála u brány hřbitova.", "bubbles": []},
              {"caption": "", "bubbles": [{"who": "Hasan", "text": "Co tu děláš?"}]},
              {"caption": "", "bubbles": [{"who": "Rozárka", "text": "Kam jdeš?"}]}]
    assert comic.panel_context(panels, 0) == ""
    ctx = comic.panel_context(panels, 2)
    assert "hřbitova" in ctx and "Co tu děláš?" in ctx and "Kam jdeš?" not in ctx


def test_rich_text_marks_and_plain():
    assert comic.plain("**Pozor**! To je *opravdu* tak.") == "Pozor! To je opravdu tak."
    assert comic.plain("3 * 4 = 12") == "3 * 4 = 12"                       # osamělá hvězdička zůstane
    words = comic.rich_words("**Pozor**! Je to *opravdu* tak?")
    assert words[0] == [("Pozor", True, False), ("!", False, False)] and words[3] == [("opravdu", False, True)]
    assert all(b for w in comic.rich_words("Vyprávění **tučně**", bold=True) for _t, b, _i in w)


def test_panel_with_formatting_and_size_renders():
    from PIL import Image
    panel = {"caption": "Byla *tichá* noc.", "bubbles": [{"who": "Marie", "text": "**Pozor**, drak!"}], "image": None}
    for f in (0.8, 1.0, 1.5):
        page = Image.new("RGB", (800, 600), "white")
        comic.draw_panel(page, (0, 0, 800, 600), {**panel, "text_size": f}, None, 0.5)
        assert page.getbbox()
    assert comic.panel_source_text(panel) == "Byla tichá noc. Marie: „Pozor, drak!“"   # AI dostane text bez značek


def test_fit_count_merges_and_splits():
    panels = [{"caption": f"Věta {i}. Další věta {i}.", "bubbles": [], "image": None} for i in range(6)]
    assert len(comic.fit_count(panels, 3)) == 3
    more = comic.fit_count(panels, 10)
    assert len(more) == 10 and " ".join(p["caption"] for p in more).count("Věta") == 6   # nic se neztratí
    assert len(comic.fit_count(panels[:1], 50)) == 2                                     # víc z textu nejde
    assert comic.fit_count(panels, 0) == panels
    assert comic._shares([100, 300], 8) == [2, 6] and sum(comic._shares([5, 1, 9], 7)) == 7


def test_ai_panels_exact_count():
    asked = []

    def complete(system, user, schema, max_tokens):
        asked.append(system)
        return {"panels": [{"caption": f"Panel {i}. Druhá věta. Třetí věta.", "bubbles": [], "prompt": "a dragon"}
                           for i in range(2)]}

    proj = {"outline": {"title": "T", "characters": []}, "chapters": []}
    panels = comic.ai_panels(["Drak letí nad horami. " * 20], proj, complete, count=5)
    assert len(panels) == 5 and "přesně 5 panelů" in asked[0] and comic.AI_PER_WORDS not in asked[0]


def test_script_saves_each_part_and_resumes_after_stop():
    """🤖 Scénář dlouhé kapitoly: panely se ukážou a uloží po každé části; po zastavení se pokračuje."""
    import pytest

    import audiobook as ab

    p = {"outline": {"title": "T", "characters": []},
         "chapters": [{"title": "K", "text": "\n\n".join(f"slovo{i} " * 900 for i in range(4))}]}
    paras = comic.chapter_paras(p, 0)[1]
    asked, parts = [], []

    def complete(system, user, schema, max_tokens):
        asked.append(user)
        return {"panels": [{"caption": f"Panel {len(asked)}.", "bubbles": [], "prompt": "a hill"}]}

    def on_part(panels, done, total):
        parts.append(done)
        comic.save_partial(p, 0, panels, done, total, 0)
        if done == 2:
            raise ab.AudiobookError("Zastaveno.")

    with pytest.raises(ab.AudiobookError):
        comic.ai_panels(paras, p, complete, "", log=lambda m: None, on_part=on_part)
    assert parts == [1, 2] and [x["caption"] for x in comic.panels_for(p, 0)] == ["Panel 1.", "Panel 2."]
    assert not comic.has_script(p, 0)                                              # rozepsaný ≠ hotový
    assert comic.script_partial(p, 0, 5) is None                                   # jiný počet panelů
    saved = comic.panels_for(p, 0)
    saved[0]["caption"] = "Upraveno ručně."
    comic.save_panels(p, 0, saved)                                                 # ruční úprava – zůstane rozepsaný
    part = comic.script_partial(p, 0, 0)
    assert part["done"] == 2 and part["panels"][0]["caption"] == "Upraveno ručně."
    asked.clear()
    panels = comic.ai_panels(paras, p, complete, "", log=lambda m: None, resume=part)
    assert len(asked) == len(paras) - 2 and panels[0]["caption"] == "Upraveno ručně." and len(panels) == len(paras)
    comic.save_panels(p, 0, panels, final=True)
    assert comic.has_script(p, 0) and comic.script_partial(p, 0) is None


def test_ai_must_not_invent_characters():
    """AI nesmí vymýšlet nové postavy; když to malý model přesto udělá, scénář na to upozorní."""
    import book_writer as bw
    import image_ai as iai

    assert "žádné nové si nevymýšlej" in comic.AI_SYSTEM and "never add extra characters" in iai.PROMPT_SYSTEM
    assert "Nepřidávej žádné nové postavy" in film.SHORT_SYSTEM
    import inspect

    assert "Nové pojmenované postavy nepřidávej" in inspect.getsource(bw)
    p = {"outline": {"title": "T", "characters": [{"name": "Petr", "description": "kluk"}]}, "chapters": []}
    paras = ["„Ahoj,“ řekl Petr Janě. Babička se usmála."]
    panels = [{"bubbles": [{"who": "Petr", "text": "Ahoj"}, {"who": "Jana", "text": "Čau"},
                           {"who": "Vypravěč", "text": "x"}, {"who": "", "text": "?"}]},
              {"bubbles": [{"who": "Babička", "text": "Hm"}, {"who": "Kapitán Novák", "text": "Stát!"},
                           {"who": "Kapitán Novák", "text": "Znovu"}]}]
    assert comic.unknown_speakers(p, paras, panels) == ["Kapitán Novák"]
    p["looks"] = {"Novák": "tall man"}
    assert comic.unknown_speakers(p, paras, panels) == []


def test_ai_panels_place_from_tree():
    """📍 Scénář od AI: model dostane strom míst a ke každému panelu zapíše místo; {Koupelna} v popisu se upřesní."""
    import image_ai as iai

    p, _a, _b = book()
    iai.add_rooms(p, "Byt", ["Koupelna"])
    iai.add_rooms(p, "Dům", ["Koupelna"])
    seen = []

    def complete(system, user, schema, max_tokens):
        seen.append((system, user, schema))
        return {"panels": [{"caption": "Petr vejde.", "bubbles": [], "prompt": "a boy in {Koupelna}",
                            "place": "Dům – Koupelna"},
                           {"caption": "Myje se.", "bubbles": [], "prompt": "a boy at the sink, {Koupelna}",
                            "place": "Hrad"}]}

    panels = comic.ai_panels(["Petr přišel domů. " * 30], p, complete, "", log=lambda m: None)
    system, user, schema = seen[0]
    assert "place" in schema["properties"]["panels"]["items"]["properties"] and "Dům – koupelna" in system
    assert "- Dům – Koupelna" in user and "- Byt – Koupelna" in user
    assert panels[0]["place"] == "Dům – Koupelna" and panels[0]["prompt"] == "a boy in {Dům – Koupelna}"
    assert "place" not in panels[1]                                     # neznámé místo se nezapíše
    assert panels[1]["prompt"] == "a boy at the sink, {Dům – Koupelna}"  # scéna pokračuje v domě
    plain = comic.ai_panels(["x"], {"outline": {"title": "T", "characters": []}, "chapters": []},
                            lambda *a: seen.append(a) or {"panels": []}, log=lambda m: None)
    assert plain == [] and "place" not in seen[-1][2]["properties"]["panels"]["items"]["properties"]
