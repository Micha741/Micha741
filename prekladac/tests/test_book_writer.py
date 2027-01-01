"""Testy psaní knihy – Claude je nahrazen falešnou odpovědí (žádné placené volání)."""

import json
import sys
from pathlib import Path

import re

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import book_writer as bw  # noqa: E402
from claude_client import Cancelled  # noqa: E402

OUTLINE = {
    "title": "Strážce majáku",
    "synopsis": "Chlapec Tomáš najde v majáku tajemnou mapu.",
    "characters": [{"name": "Tomáš", "description": "dvanáctiletý zvědavý kluk"},
                   {"name": "Děda Karel", "description": "starý strážce majáku"}],
    "chapters": [{"title": "Bouře", "summary": "Tomáš přijíždí k dědovi."},
                 {"title": "Mapa", "summary": "Na půdě najde mapu."},
                 {"title": "Návrat", "summary": "Tajemství je odhaleno."}],
}


def test_outline_text_roundtrip():
    text = bw.outline_to_text(OUTLINE)
    assert "NÁZEV: Strážce majáku" in text and "2. Mapa — Na půdě najde mapu." in text
    assert bw.text_to_outline(text) == OUTLINE
    edited = text.replace("2. Mapa — Na půdě najde mapu.", "2. Stará mapa - Na půdě najde mapu a klíč.")
    edited += "4. Epilog\n"
    o = bw.text_to_outline(edited)
    assert o["chapters"][1] == {"title": "Stará mapa", "summary": "Na půdě najde mapu a klíč."}
    assert o["chapters"][3] == {"title": "Epilog", "summary": ""}
    with pytest.raises(bw.BookError):
        bw.text_to_outline("bez osnovy")


class FakeClaude:
    def __init__(self, stop_after=None):
        self.calls = []
        self.stop_after = stop_after

    def __call__(self, system, content, schema, max_tokens=32000):
        self.calls.append((system, content[0]["text"], schema, max_tokens))
        if schema is bw.OUTLINE_SCHEMA:
            return OUTLINE
        n = sum(1 for c in self.calls if c[2] is bw.CHAPTER_SCHEMA)
        if self.stop_after is not None and n > self.stop_after:
            raise Cancelled()
        filler = " ".join(f"slovo{i}" for i in range(1200))  # dost dlouhá kapitola, ať se nepřepisuje
        return {"text": f"Odstavec jedna kapitoly {n}. {filler}\n\nOdstavec dva kapitoly {n}.",
                "summary": f"Shrnutí {n}."}


def make_writer(monkeypatch, fake):
    backend = bw.ClaudeBackend("sk-test", "claude-opus-5-5", "čeština", lambda *_: None, None)
    monkeypatch.setattr(backend.claude, "_call", fake)
    return bw.BookWriter(backend, "čeština", log=lambda *_: None)


def test_outline_and_write_with_resume(monkeypatch, tmp_path):
    fake = FakeClaude(stop_after=2)
    w = make_writer(monkeypatch, fake)
    outline = w.make_outline("Kniha o majáku a tajemné mapě pro děti.", 3, 1500, "dobrodružná")
    assert outline["title"] == "Strážce majáku"
    assert "dobrodružná" in fake.calls[0][1] and "3" in fake.calls[0][1]

    project = {"description": "Kniha o majáku.", "style": "dobrodružná", "language": "čeština",
               "model": "claude-opus-5-5", "words": 1500, "outline": outline, "chapters": []}
    path = tmp_path / ("Strážce majáku" + bw.PROJECT_SUFFIX)
    with pytest.raises(Cancelled):
        w.write(project, path)
    saved = bw.load_project(path)
    assert len(saved["chapters"]) == 2  # dvě kapitoly uložené před přerušením

    # pokračování: dopíše jen třetí kapitolu
    fake2 = FakeClaude()
    w2 = make_writer(monkeypatch, fake2)
    done = w2.write(saved, path)
    assert len(done["chapters"]) == 3
    chapter_calls = [c for c in fake2.calls if c[2] is bw.CHAPTER_SCHEMA]
    assert len(chapter_calls) == 1
    system, prompt, _schema, max_tokens = chapter_calls[0]
    assert "Napiš kapitolu 3 z 3: „Návrat“" in prompt
    assert "Shrnutí 1." in prompt and "Shrnutí 2." in prompt  # navazuje na předchozí děj
    assert "Odstavec dva kapitoly 2." in prompt  # konec předchozí kapitoly
    assert "poslední kapitola" in prompt
    assert system[0]["cache_control"] == {"type": "ephemeral"} and "Strážce majáku" in system[0]["text"]
    assert max_tokens >= 1500 * 2
    assert json.loads(path.read_text(encoding="utf-8"))["chapters"][2]["summary"] == "Shrnutí 1."


def test_export_docx(tmp_path):
    import docx
    from docx.oxml.ns import qn

    text = "První odstavec.\n\nDruhý\nřádek.\n\n[[STRANA]]\n\nTřetí odstavec."
    project = {"language": "čeština", "outline": OUTLINE, "format": {"font": "Arial", "size": 14, "toc": True},
               "chapters": [{"text": text, "summary": ""}] * 3}
    files = bw.export(project, tmp_path / "out", ["docx"], log=lambda *_: None)
    assert len(files) == 1 and files[0].endswith("Strážce majáku.docx")
    d = docx.Document(files[0])
    heads = [p.text for p in d.paragraphs if p.style.name.startswith("Heading")]
    assert heads == ["Obsah", "1. Bouře", "2. Mapa", "3. Návrat"]
    texts = [p.text for p in d.paragraphs]
    assert "Druhý\nřádek." in texts  # zalomení řádku uvnitř odstavce
    assert "Třetí odstavec." in texts
    links = d.element.body.findall(".//" + qn("w:hyperlink"))
    assert [ln.get(qn("w:anchor")) for ln in links] == ["kapitola_1", "kapitola_2", "kapitola_3"]
    marks = [b.get(qn("w:name")) for b in d.element.body.findall(".//" + qn("w:bookmarkStart"))]
    assert marks == ["kapitola_1", "kapitola_2", "kapitola_3"]
    assert d.styles["Normal"].font.name == "Arial" and d.styles["Normal"].font.size.pt == 14
    breaks = d.element.body.findall(".//" + qn("w:br"))
    assert sum(1 for b in breaks if b.get(qn("w:type")) == "page") == 1 + 3 + 3  # obsah + kapitoly + [[STRANA]]
    assert d.core_properties.title == "Strážce majáku" and d.core_properties.language == "cs"

    project["format"]["toc"] = False
    d2 = docx.Document(bw.export(project, tmp_path / "out2", ["docx"], log=lambda *_: None)[0])
    assert [p.text for p in d2.paragraphs if p.style.name.startswith("Heading")][0] == "1. Bouře"


def test_text_and_book_stats():
    text = "Jedna dvě tři.\n\n[[STRANA]]\n\nČtyři pět.\nŠest."
    assert bw.text_stats(text) == (6, 2)
    assert bw.book_stats({"chapters": [{"text": text}, {"text": "Sedm."}]}) == (7, 3, 2)


def test_estimate_and_safe_name():
    w = bw.BookWriter(bw.ClaudeBackend("sk-test", "claude-sonnet-5-5", "čeština", print, None))
    assert "12 kapitol" in w.estimate(12, 2500) and "$" in w.estimate(12, 2500)
    assert bw.safe_name('Kniha: "Ano/Ne"?') == "Kniha AnoNe"


def test_engine_backends_write_a_book(monkeypatch, tmp_path):
    import free_engines as fe

    sent = []

    def fake_http(url, **kw):
        sent.append((url, kw))
        body = kw["data"]
        if "chat/completions" in url:  # OpenAI-kompatibilní
            schema_props = body["messages"][1]["content"]
            out = OUTLINE if '"synopsis"' in schema_props else {"text": "Kapitola.", "summary": "S."}
            return {"choices": [{"message": {"content": "```json\n" + json.dumps(out) + "\n```"},
                                 "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 50}}
        if "generateContent" in url:  # Gemini
            props = body["generationConfig"]["responseSchema"]["properties"]
            assert body["generationConfig"]["responseSchema"]["type"] == "OBJECT"
            out = OUTLINE if "synopsis" in props else {"text": "Kapitola.", "summary": "S."}
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}
        # Ollama
        assert body["options"]["num_ctx"] >= 16384
        out = OUTLINE if "synopsis" in body["format"]["properties"] else {"text": "Kapitola.", "summary": "S."}
        return {"message": {"content": json.dumps(out)}, "prompt_eval_count": 7, "eval_count": 3}

    monkeypatch.setattr(fe, "http_json", fake_http)
    partial = []

    def fake_lines(url, data, **kw):                                # Ollama píše kapitolu po kouscích
        assert data["stream"] is True
        content = fake_http(url, data=data)["message"]["content"]
        for i in range(0, len(content), 5):
            yield {"message": {"content": content[i:i + 5]}, "done": False}
        yield {"message": {"content": ""}, "done": True, "prompt_eval_count": 7, "eval_count": 3}

    monkeypatch.setattr(fe, "http_json_lines", fake_lines)
    monkeypatch.setattr(fe.time, "monotonic", lambda c=iter(range(0, 10 ** 6, 10)): next(c))  # každý kousek hlásí
    engines = [fe.OpenAICompatEngine("čeština", "https://api.deepseek.com/v1/", "k", "deepseek-chat"),
               fe.GeminiEngine("čeština", "k"), fe.OllamaEngine("čeština")]
    for eng in engines:
        w = bw.BookWriter(bw.EngineBackend(eng), "čeština", log=lambda *_: None)
        o = w.make_outline("Popis knihy o majáku.", 3, 1000)
        proj = {"description": "x", "words": 1000, "outline": o, "chapters": []}
        w.write(proj, tmp_path / f"{eng.name}.kniha.json", progress=partial.append)
        assert getattr(eng, "on_partial", None) is None             # po psaní se průběh odpojí
        assert len(proj["chapters"]) == 3
        assert "tokenů" in w.backend.cost_summary()
    assert any(0 < f < 1 / 3 for f in partial)                      # Ollama: průběh i uvnitř 1. kapitoly
    assert engines[0].name == "DeepSeek"
    assert sent[0][0] == "https://api.deepseek.com/v1/chat/completions"
    assert sent[0][1]["data"]["response_format"] == {"type": "json_object"}
    assert sent[0][1]["headers"]["Authorization"] == "Bearer k"


def test_style_options():
    import book_options as bo

    assert len(bo.GENRES) >= 30 and "Erotika" in bo.GENRES
    parts = {"genre": "Fantasy", "audience": "Mládež (young adult)", "narrator": "", "tone": "Napínavý"}
    assert bo.compose_style(parts, "hodně dialogů") == \
        "Žánr: Fantasy; Pro koho: Mládež (young adult); Tón / atmosféra: Napínavý; Další přání: hodně dialogů"
    assert bo.is_mature({"genre": "Erotika"}) and bo.is_mature({"audience": "Dospělí 18+"})
    assert not bo.is_mature(parts)


class LengthBackend:
    """Napoprvé vrátí krátkou kapitolu, při opakování delší; zapisuje si zadání."""

    def __init__(self):
        self.prompts = []

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.prompts.append(user)
        n = 900 if "POZOR" in user else 100
        return {"text": " ".join(f"slovo{i}" for i in range(n)), "summary": "S."}

    def cost_summary(self):
        return ""


def test_chapter_length_is_enforced(tmp_path):
    be = LengthBackend()
    w = bw.BookWriter(be, "čeština", log=lambda *_: None)
    proj = {"description": "x", "words": 1000, "outline": OUTLINE, "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json")
    assert "aspoň 850 a nejvýš 1200 slov" in be.prompts[0]
    assert len(be.prompts) == 6                     # každá krátká kapitola se jednou přepsala delší
    assert all(len(c["text"].split()) == 900 for c in proj["chapters"])
    # změněná délka v projektu se projeví v zadání další kapitoly
    proj2 = {"description": "x", "words": 3000, "outline": OUTLINE, "chapters": []}
    be2 = LengthBackend()
    bw.BookWriter(be2, "čeština", log=lambda *_: None).write(proj2, tmp_path / "k2.kniha.json")
    assert "přibližně 3000 slov" in be2.prompts[0]


def test_per_chapter_words_roundtrip_and_prompt(tmp_path):
    o = dict(OUTLINE, chapters=[dict(OUTLINE["chapters"][0]), dict(OUTLINE["chapters"][1], words=4000),
                                dict(OUTLINE["chapters"][2])])
    text = bw.outline_to_text(o)
    assert "2. Mapa [4000 slov] — Na půdě" in text
    back = bw.text_to_outline(text)
    assert back["chapters"][1] == {"title": "Mapa", "summary": "Na půdě najde mapu.", "words": 4000}
    assert "words" not in back["chapters"][0]
    # i ručně psané varianty
    t2 = text.replace("[4000 slov]", "(1 500 slov)")
    assert bw.text_to_outline(t2)["chapters"][1]["words"] == 1500
    assert bw.set_line_words("2. Mapa — Na půdě.", 3000) == "2. Mapa [3000 slov] — Na půdě."
    assert bw.set_line_words("2. Mapa [3000 slov] — Na půdě.", None) == "2. Mapa — Na půdě."
    assert bw.set_line_words("SHRNUTÍ:", 100) is None
    proj = {"description": "x", "words": 1000, "outline": back, "chapters": []}
    assert [bw.chapter_words(proj, i) for i in range(3)] == [1000, 4000, 1000]
    assert bw.total_words(proj) == 6000
    be = LengthBackend()
    bw.BookWriter(be, "čeština", log=lambda *_: None).write(proj, tmp_path / "k.kniha.json")
    first = [p for p in be.prompts if "POZOR" not in p]
    assert "přibližně 1000 slov" in first[0] and "přibližně 4000 slov" in first[1]


def test_save_as_formats(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import docx
    proj = {"description": "x", "words": 100, "author": "Miky",
            "outline": {"title": "Kniha", "chapters": [{"title": "Prvni", "summary": ""},
                                                       {"title": "Druha", "summary": ""}]},
            "chapters": [{"text": "Odstavec jedna.\n\n[[STRANA]]\n\nOdstavec dva.", "summary": ""},
                         {"text": "Konec.", "summary": ""}]}
    t = bw.save_as(proj, tmp_path / "k.txt", lambda *_: None)
    txt = Path(t).read_text(encoding="utf-8")
    assert txt.startswith("Kniha\nMiky") and "1. Prvni" in txt and "2. Druha" in txt and "[[STRANA]]" not in txt
    o = bw.save_as(proj, tmp_path / "k.odt", lambda *_: None)
    import zipfile
    content = zipfile.ZipFile(o).read("content.xml").decode("utf-8")
    assert "Odstavec dva" in content and "2. Druha" in content
    d = bw.save_as(proj, tmp_path / "sub" / "k.docx", lambda *_: None)
    assert any("Konec" in p.text for p in docx.Document(d).paragraphs)
    with pytest.raises(bw.BookError):
        bw.save_as(proj, tmp_path / "k.xyz", lambda *_: None)
    assert set(bw.SAVE_FORMATS) >= {"docx", "mobi", "txt", "pdf", "odt", "rtf", "epub", "azw3"}


def test_ollama_cut_off_chapter_is_written_again(monkeypatch, tmp_path):
    """Useknutá odpověď Ollamy (limit délky / zacyklený model) → kapitola se napíše znovu, kniha nespadne."""
    import free_engines as fe

    calls = []

    def fake_http(url, data, **kw):
        calls.append(data)
        ctx, pred = data["options"]["num_ctx"], data["options"].get("num_predict", 0)
        assert pred <= ctx                                          # odpověď se vejde do kontextu
        if "synopsis" in data["format"]["properties"]:
            return {"message": {"content": json.dumps(OUTLINE)}}
        if len(calls) == 2:                                         # 1. kapitola napoprvé useknutá
            return {"message": {"content": '{\n  "text": "Bylo nebylo, bylo nebylo, bylo'}, "done_reason": "length"}
        return {"message": {"content": json.dumps({"text": "Kapitola.", "summary": "S."})}, "done_reason": "stop"}

    monkeypatch.setattr(fe, "http_json", fake_http)
    msgs = []
    eng = fe.OllamaEngine("čeština")
    monkeypatch.setattr(fe, "http_json_lines", lambda url, data, **kw: iter([dict(fake_http(url, data), done=True)]))
    w = bw.BookWriter(bw.EngineBackend(eng), "čeština", log=msgs.append)
    o = w.make_outline("Popis knihy o majáku.", 3, 1000)
    proj = {"description": "x", "words": 1000, "outline": o, "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json", progress=lambda f: None)
    assert len(proj["chapters"]) == 3
    assert any("nebyla celá" in m and "usekla" in m for m in msgs)


class FlakyBackend:
    """Kapitola 2 se prvních `bad` pokusů usekne (neplatný JSON), pak projde."""

    def __init__(self, bad):
        self.bad, self.prompts = bad, []

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.prompts.append(user)
        if "Napiš kapitolu 2 " in user and self.bad > 0:
            self.bad -= 1
            raise bw.ModelError("Unterminated string starting at: line 2 column 9 (char 10)")
        n = user.count("Napiš kapitolu")
        return {"text": " ".join(f"slovo{i}" for i in range(900)) + f" k{n}", "summary": "Shrnutí."}

    def cost_summary(self):
        return ""


def test_failing_chapter_is_skipped_and_written_at_the_end(tmp_path):
    """Kapitola, která se ani na 3 pokusy nepovede, se přeskočí; zbytek knihy se napíše a ona se dopíše na konci."""
    n = len(OUTLINE["chapters"])
    assert n >= 3
    msgs = []
    be = FlakyBackend(bad=bw.CHAPTER_TRIES)                         # 3 pokusy selžou, 4. (na konci) projde
    w = bw.BookWriter(be, "čeština", log=msgs.append)
    proj = {"description": "x", "words": 1000, "outline": OUTLINE, "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json")
    assert len(proj["chapters"]) == n and not bw.pending_chapters(proj) and proj["chapters"][1]["text"]
    assert any("přeskakuji" in m for m in msgs) and any("Dopisuji přeskočenou kapitolu 2" in m for m in msgs)
    assert any(m.startswith("Kniha ještě není celá: dopisuji 1 přeskočenou kapitolu (2)") for m in msgs)
    assert any("✓ kapitola 1 hotová" in m for m in msgs)
    assert any("pokus 2 z 3" in m for m in msgs)
    # kapitola 3 se psala bez konce kapitoly 2 (ta ještě nebyla) a dopisovaná kapitola 2 vidí jen kapitolu 1
    k3 = next(p for p in be.prompts if "Napiš kapitolu 3 " in p)
    assert "KONEC PŘEDCHOZÍ KAPITOLY" not in k3
    last2 = [p for p in be.prompts if "Napiš kapitolu 2 " in p][-1]
    assert "2. " not in last2.split("Napiš kapitolu")[0].split("CO SE STALO")[1]


def test_chapter_failing_everywhere_stays_pending(tmp_path):
    msgs = []
    be = FlakyBackend(bad=100)
    w = bw.BookWriter(be, "čeština", log=msgs.append)
    proj = {"description": "x", "words": 1000, "outline": OUTLINE, "chapters": []}
    path = tmp_path / "k.kniha.json"
    prog = []
    with pytest.raises(bw.BookError, match="Kapitoly 2 se nepodařilo"):
        w.write(proj, path, prog.append)
    assert max(prog) < 1                                            # přeskočená kapitola není „hotovo 100 %“
    saved = bw.load_project(path)
    assert bw.pending_chapters(saved) == [1] and bw.chapters_left(saved) == 1
    assert bw.chapters_written(saved) == len(OUTLINE["chapters"]) - 1
    assert len(saved["chapters"]) == len(OUTLINE["chapters"])
    be.bad = 0                                                      # další „Napsat knihu“ chybějící dopíše
    w.write(saved, path)
    assert not bw.pending_chapters(saved) and saved["chapters"][1]["text"]


class PartsBackend:
    """Ollama-like: píše po částech; volitelně se jedna část zacyklí (useknutá odpověď s textem)."""

    def __init__(self, loop_part=None):
        self.prompts, self.schemas, self.loop_part = [], [], loop_part

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.prompts.append(user)
        self.schemas.append(sorted(schema["properties"]))
        if "facts" in schema["properties"]:
            return {"facts": "- Petr: rybář, bratr Anny"}
        if "summary" in schema["properties"] and "text" not in schema["properties"]:
            return {"summary": "Shrnutí zvlášť."}
        m = re.search(r"ČÁST (\d) z (\d)", user)
        p = int(m.group(1)) if m else 0
        words = " ".join(f"p{p}w{i}." for i in range(330))
        if p == self.loop_part:
            err = bw.ModelError("model „gemma3:4b“ se zacyklil (opakoval stejný text) – zastaveno")
            err.partial = words + " " + "Vlny šuměly a racek křičel nad přístavem. " * 12 + "Vlny šum"
            raise err
        out = {"text": words}
        if "summary" in schema["properties"]:
            out["summary"] = "Shrnutí."
        return out

    def cost_summary(self):
        return ""


def test_ollama_writes_long_chapter_in_parts(tmp_path, monkeypatch):
    """Ollama: kapitola 3000 slov se píše ve 3 navazujících částech; zacyklená část se použije bez opakování."""
    be = PartsBackend(loop_part=3)                                  # poslední část se zacyklí
    msgs = []
    w = bw.BookWriter(be, "čeština", log=msgs.append)
    monkeypatch.setattr(w, "_part_words", lambda: 1000)
    outline = {**OUTLINE, "chapters": OUTLINE["chapters"][:1]}
    proj = {"description": "x", "words": 3000, "outline": outline, "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json")
    ch = proj["chapters"][0]
    assert [bool(re.search(r"ČÁST %d z 3" % i, p)) for i, p in zip((1, 2, 3), be.prompts)] == [True] * 3
    assert "UŽ NAPSANÝ ZAČÁTEK" not in be.prompts[0] and "p1w329." in be.prompts[1] and "p2w0." in be.prompts[2]
    assert be.schemas[0] == ["text"] and be.schemas[2] == ["summary", "text"]
    assert ch["text"].count("Vlny šuměly") == 1 and ch["text"].endswith("přístavem.")    # bez opakování, celá věta
    assert ch["summary"] == "Shrnutí zvlášť."                       # zacyklená poslední část → shrnutí zvlášť
    assert any("část 1 z 3 hotová" in m for m in msgs) and any("bez opakování" in m for m in msgs)
    assert len(ch["text"].split()) > 900


def test_cleaning_model_text():
    t = "Bylo nebylo. Žil jeden král. " + "Král spal a spal dlouho do rána. " * 25 + "Kr"
    out = bw.to_sentence_end(bw.clean_model_text(t))
    assert out.startswith("Bylo nebylo.") and out.count("Král spal") <= 7 and out.endswith(".")
    assert bw.to_sentence_end("bez konce věty") == ""


def test_stop_keeps_finished_parts_and_resumes(tmp_path, monkeypatch):
    """Zastavit uprostřed kapitoly: hotové části se uloží (draft) a další psaní na ně naváže."""
    be = PartsBackend()
    real = be.complete

    def stop_at_part3(system, user, schema, max_tokens, cache=False):
        if "ČÁST 3 z 3" in user:
            raise bw.Cancelled()
        return real(system, user, schema, max_tokens, cache)

    be.complete = stop_at_part3
    w = bw.BookWriter(be, "čeština", log=lambda m: None)
    monkeypatch.setattr(w, "_part_words", lambda: 1000)
    path = tmp_path / "k.kniha.json"
    proj = {"description": "x", "words": 3000, "outline": {**OUTLINE, "chapters": OUTLINE["chapters"][:1]},
            "chapters": []}
    with pytest.raises(bw.Cancelled):
        w.write(proj, path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chapters"] == [] and len(saved["draft"]["parts"]) == 2 and saved["draft"]["chapter"] == 0

    be2 = PartsBackend()
    msgs = []
    w2 = bw.BookWriter(be2, "čeština", log=msgs.append)
    monkeypatch.setattr(w2, "_part_words", lambda: 1000)
    w2.write(saved, path)
    assert "ČÁST 3 z 3" in be2.prompts[0] and not any("ČÁST 1 z 3" in p for p in be2.prompts)  # jen 3. část
    assert "draft" not in saved and saved["chapters"][0]["text"].startswith("p1w0.")
    assert any("navazuji" in m for m in msgs)


def test_ollama_keeps_story_facts_and_reminder(tmp_path, monkeypatch):
    """Ollama: po kapitole se doplní seznam postav a faktů; další kapitola ho dostane a na konci zadání má
    připomenutí (předchozí kapitola, tato a další podle osnovy); shrnutí podrobnější."""
    be = PartsBackend()
    w = bw.BookWriter(be, "čeština", log=lambda m: None)
    monkeypatch.setattr(w, "_part_words", lambda: 1000)
    proj = {"description": "x", "words": 900, "outline": {**OUTLINE, "chapters": OUTLINE["chapters"][:2]},
            "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json")
    assert proj["facts"] == "- Petr: rybář, bratr Anny"
    ch2 = [p for p in be.prompts if "Napiš kapitolu 2" in p][0]
    assert "POSTAVY A FAKTA" in ch2 and "bratr Anny" in ch2
    tail = ch2.split("PŘIPOMENUTÍ")[1]
    assert "Předchozí kapitola skončila takto" in tail and OUTLINE["chapters"][1]["title"] in tail
    ch1 = [p for p in be.prompts if "Napiš kapitolu 1" in p][0]
    assert "NEPIŠ" in ch1.split("PŘIPOMENUTÍ")[1]                   # další kapitolu jen naznačit
    assert "8–10 vět" in w._chapter_system(proj)


def test_claude_prompt_without_ollama_extras():
    w = bw.BookWriter(PartsBackend(), "čeština", log=lambda m: None)
    proj = {"description": "x", "words": 900, "outline": OUTLINE, "chapters": []}
    assert "PŘIPOMENUTÍ" not in w._chapter_prompt(proj, 0) and "4–6 vět" in w._chapter_system(proj)


class NoSummaryBackend(LengthBackend):
    """Model zdarma (OpenRouter) vrátí jen text bez „summary“ – i při delší verzi kapitoly."""

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.prompts.append(user)
        if "Jsi redaktor" in system:
            return {}  # ani shrnutí zvlášť nevrátí
        n = 900 if "POZOR" in user else 100
        return {"text": " ".join(f"slovo{i}" for i in range(n))}


def test_chapter_without_summary_does_not_crash(tmp_path):
    """Dřív „✗ 'summary'“: delší verze kapitoly bez shrnutí shodila psaní."""
    proj = {"description": "x", "words": 1000, "outline": OUTLINE, "chapters": []}
    bw.BookWriter(NoSummaryBackend(), "čeština", log=lambda *_: None).write(proj, tmp_path / "k.kniha.json")
    assert len(proj["chapters"]) == 3 and all(c["summary"] for c in proj["chapters"])  # shrnutí z osnovy


class FakeReviewer:
    """Redaktor (druhý model): opraví „chyba“ na „oprava“, nebo vrátí jen připomínky."""
    name = "Gemini"

    def __init__(self, short=False):
        self.calls, self.short = [], short

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.calls.append((system, user, schema))
        text = user.split("TEXT KAPITOLY:\n", 1)[1]
        if schema is bw.REVIEW_NOTES_SCHEMA:
            return {"notes": ["opakuje se slovo slovo1"]}
        if schema is bw.REVIEW_SUGGEST_SCHEMA:
            return {"suggestions": [
                {"kind": "překlep", "quote": text.split()[0], "replacement": "Oprava", "reason": "překlep"},
                {"kind": "neznámý", "quote": "text, který v kapitole není", "replacement": "x", "reason": "r"},
                {"kind": "překlep", "quote": text.split()[0], "replacement": "Oprava", "reason": "dvakrát"}]}
        new = "Krátce." if self.short else text.replace("Odstavec", "Opravený odstavec")
        return {"text": new, "notes": ["opraven pravopis", "  "]}

    def cost_summary(self):
        return "Gemini: hotovo"


def test_reviewer_fixes_each_written_chapter(monkeypatch, tmp_path):
    monkeypatch.setattr(bw, "add_repeat_suggestions", lambda p: 0)  # zkušební model píše všude stejný text
    fake = FakeClaude()
    w = make_writer(monkeypatch, fake)
    rev = FakeReviewer()
    w.reviewer, w.review_mode = rev, "fix"
    project = {"language": "čeština", "style": "dobrodružná", "words": 1500, "outline": OUTLINE, "chapters": []}
    path = tmp_path / ("kniha" + bw.PROJECT_SUFFIX)
    w.write(project, path)
    saved = bw.load_project(path)
    assert len(rev.calls) == 3
    ch = saved["chapters"][1]
    assert ch["text"].startswith("Opravený odstavec jedna kapitoly 2.") and ch["original"].startswith("Odstavec jedna")
    assert ch["review"] == {"by": "Gemini", "mode": "fix", "notes": ["opraven pravopis"]}
    system, user, _ = rev.calls[1]
    assert "jiný autor" in system and "Tomáš" in user and "Na půdě najde mapu." in user and "Shrnutí 1." in user
    assert bw.undo_review(saved, 1) and saved["chapters"][1]["text"].startswith("Odstavec jedna")
    assert "review" not in saved["chapters"][1] and not bw.undo_review(saved, 1)


def test_reviewer_failure_or_shortening_keeps_chapter(monkeypatch, tmp_path):
    w = make_writer(monkeypatch, FakeClaude())
    w.reviewer = FakeReviewer(short=True)
    logs = []
    w.log = logs.append
    project = {"language": "čeština", "words": 1500, "outline": OUTLINE, "chapters": []}
    w.write(project, tmp_path / ("k" + bw.PROJECT_SUFFIX))
    assert all(ch["text"].startswith("Odstavec") and "original" not in ch for ch in project["chapters"])
    assert any("kratší text" in x for x in logs)


def test_review_book_notes_and_only_unreviewed(tmp_path):
    project = {"language": "čeština", "outline": OUTLINE,
               "chapters": [{"text": "Odstavec A slovo1 slovo1.", "summary": "a"},
                            {"text": "Odstavec B.", "summary": "b", "review": {"by": "x", "mode": "notes", "notes": []}},
                            {"text": "<p>C</p>", "html": "<p>C</p>", "summary": "c"}]}
    rev = FakeReviewer()
    path = tmp_path / ("k" + bw.PROJECT_SUFFIX)
    stats = bw.review_book(rev, project, path, "fix", log=lambda *_: None)
    # kapitola 2 už zkontrolovaná se přeskočí; kapitola s formátováním z editoru jen návrhy
    assert stats == {"fixed": 1, "notes": 0, "suggested": 1, "failed": 0, "chapters": 2}
    assert project["chapters"][2]["review"]["mode"] == "suggest" and project["chapters"][2]["text"] == "<p>C</p>"
    assert bw.load_project(path)["chapters"][0]["text"].startswith("Opravený odstavec")
    stats = bw.review_book(rev, project, None, "notes", log=lambda *_: None, again=True)
    assert stats["notes"] == 3 and project["chapters"][0]["review"]["notes"] == ["opakuje se slovo slovo1"]


def test_reviewer_suggestions_do_not_change_text(monkeypatch, tmp_path):
    """Režim návrhů: text zůstane, návrhy s citací z textu se uloží ke schválení (vymyšlené citace se zahodí)."""
    monkeypatch.setattr(bw, "add_repeat_suggestions", lambda p: 0)  # zkušební model píše všude stejný text
    w = make_writer(monkeypatch, FakeClaude())
    w.reviewer, w.review_mode = FakeReviewer(), "suggest"
    project = {"language": "čeština", "words": 1500, "outline": OUTLINE, "chapters": []}
    w.write(project, tmp_path / ("k" + bw.PROJECT_SUFFIX))
    ch = project["chapters"][0]
    assert ch["text"].startswith("Odstavec jedna") and "original" not in ch
    assert ch["review"]["mode"] == "suggest"
    assert ch["review"]["suggestions"] == [{"kind": "překlep", "quote": "Odstavec", "replacement": "Oprava",
                                            "reason": "překlep", "status": "open"}]
    assert bw.open_suggestions(project) == 3
    assert bw.accept_suggestion("Odstavec a Odstavec", ch["review"]["suggestions"][0]) == "Oprava a Odstavec"
    with pytest.raises(bw.BookError):
        bw.accept_suggestion("jiný text", ch["review"]["suggestions"][0])
    # kapitola upravená v okně knihy: místo přepsání jen návrhy
    p2 = {"language": "čeština", "outline": OUTLINE, "chapters": [{"text": "Odstavec X.", "html": "<p>Odstavec X.</p>"}]}
    stats = bw.review_book(FakeReviewer(), p2, None, "fix", log=lambda *_: None)
    assert stats["suggested"] == 1 and p2["chapters"][0]["text"] == "Odstavec X."


def test_llamacpp_prompt_fits_context():
    """llama.cpp má pevný kontext: u dalších částí kapitoly se napsaný text zkrátí, aby se vešla i odpověď
    (dřív 4. část zabrala celý kontext 8 000 tokenů a odpověď se pokaždé usekla)."""
    import free_engines as fe
    import llama_local

    class B:
        engine = fe.LlamaCppEngine("čeština", "", {})

    llama_local.SETTINGS["ctx"] = "8192"
    w = bw.BookWriter(B(), "čeština", log=lambda m: None)
    done = {"text": "Slovo " * 3000, "summary": "Shrnutí."}
    proj = {"description": "x", "words": 20000, "outline": OUTLINE, "chapters": [done],
            "facts": "- Anna: hrdinka\n" * 100}
    written = ("Věta napsaného začátku kapitoly. " * 600).strip()   # ~20 000 znaků (3 části)
    p = w._chapter_prompt(proj, 1, (3, 5, 1000), written)
    room = w._prompt_room(1000)
    assert len(p) <= room + 200                                     # zadání + odpověď se vejdou do kontextu
    assert written[-1500:] in p                                     # konec napsaného textu je vždy celý
    assert "\x00" not in p
    llama_local.SETTINGS["ctx"] = "16384"
    assert len(w._chapter_prompt(proj, 1, (3, 5, 1000), written)) > len(p)   # větší kontext → víc textu
    llama_local.SETTINGS["ctx"] = "8192"
    # jiné služby (Claude, Ollama s vlastním kontextem) dostanou text jako dřív
    w2 = bw.BookWriter(PartsBackend(), "čeština", log=lambda m: None)
    assert written[-12000:] in w2._chapter_prompt(proj, 1, (3, 5, 1000), written)


def test_failed_part_keeps_written_parts(tmp_path, monkeypatch):
    """Část kapitoly se nepovede ani na 3 pokusy: hotové části nezmizí (dřív se zahodily a kniha zůstala prázdná),
    jsou vidět v knize a další psaní na ně naváže – dopíše jen zbytek."""
    class Failing(PartsBackend):
        broken = True

        def complete(self, system, user, schema, max_tokens, cache=False):
            if self.broken and "ČÁST 3 z 3" in user:
                raise bw.ModelError("llama.cpp: odpověď byla useknuta")
            return super().complete(system, user, schema, max_tokens, cache)

    be = Failing()
    msgs = []
    w = bw.BookWriter(be, "čeština", log=msgs.append)
    monkeypatch.setattr(w, "_part_words", lambda: 1000)
    outline = {**OUTLINE, "chapters": OUTLINE["chapters"][:1]}
    proj = {"description": "x", "words": 3000, "outline": outline, "chapters": []}
    path = tmp_path / "k.kniha.json"
    with pytest.raises(bw.BookError):
        w.write(proj, path)
    saved = bw.load_project(path)
    ch = saved["chapters"][0]
    assert ch["pending"] and len(ch["parts"]) == 2 and "p1w0." in ch["text"] and "p2w329." in ch["text"]
    assert any("zůstává v knize" in m for m in msgs)
    be.broken, be.prompts = False, []
    w.write(saved, path)
    ch = saved["chapters"][0]
    assert not ch.get("pending") and "p1w0." in ch["text"] and "p3w0." in ch["text"]
    assert not any("ČÁST 1 z 3" in p or "ČÁST 2 z 3" in p for p in be.prompts)   # hotové části se nepíšou znovu


def test_long_book_summaries_fit_llamacpp_context():
    """20 kapitol: shrnutí předchozích kapitol se u llama.cpp zkrátí (poslední 3 celé), ať se zadání vejde."""
    import free_engines as fe
    import llama_local

    class B:
        engine = fe.LlamaCppEngine("čeština", "", {})

    llama_local.SETTINGS["ctx"] = "8192"
    chs = [{"title": f"Kapitola {i}", "summary": f"Děj {i}."} for i in range(20)]
    outline = {**OUTLINE, "chapters": chs}
    long = " ".join(f"Věta číslo {k} o tom, co se stalo." for k in range(10))
    done = [{"text": "Slovo " * 2000, "summary": f"Začátek {i}. " + long} for i in range(15)]
    proj = {"description": "x", "words": 60000, "outline": outline, "chapters": done, "facts": "- Anna\n" * 300}
    w = bw.BookWriter(B(), "čeština", log=lambda m: None)
    p = w._chapter_prompt(proj, 15, (3, 3, 1000), "Napsáno. " * 3000)
    assert len(p) <= w._prompt_room(1000) + 300
    assert "13. Začátek 12. " + long in p and "15. Začátek 14. " + long in p   # poslední 3 celé
    assert "1. Začátek 0. Věta" not in p and "1. " in p                          # starší zkrácené
    w2 = bw.BookWriter(PartsBackend(), "čeština", log=lambda m: None)           # bez pevného kontextu beze změny
    assert "1. Začátek 0. " + long in w2._chapter_prompt(proj, 15, (3, 3, 1000), "x")


@pytest.mark.parametrize("ctx", [4096, 8192, 16384])
def test_long_book_fits_every_llamacpp_context(ctx):
    """20 kapitol, dlouhá osnova a fakta: zadání + pokyny + odpověď se vejdou do kontextu 4 000 / 8 000 / 16 000."""
    import free_engines as fe
    import llama_local

    class B:
        engine = fe.LlamaCppEngine("čeština", "", {})

    s8 = " ".join(f"Věta {k} o tom, co se v kapitole stalo a kdo s kým mluvil." for k in range(9))
    chs = [{"title": f"Kapitola {i}", "summary": "Plán: " + s8[:350]} for i in range(20)]
    outline = {"title": "T", "synopsis": s8, "chapters": chs,
               "characters": [{"name": f"Postava {i}", "description": s8[:150]} for i in range(8)]}
    proj = {"description": "Zadání knihy. " * 60, "words": 5000, "outline": outline,
            "chapters": [{"text": "Slovo " * 5000, "summary": s8} for _ in range(19)],
            "facts": "- Anna Nováková: hrdinka, sestra Petra, ví o pokladu\n" * 60}
    llama_local.SETTINGS["ctx"] = str(ctx)
    try:
        w = bw.BookWriter(B(), "čeština", log=lambda m: None)
        per = w._part_words()
        assert per <= 1000 and (ctx > 4096 or per <= 450)
        for p in (0, 3):
            prompt = w._chapter_prompt(proj, 19, (p, 6, per), "Napsaný text kapitoly. " * 2000 if p else "")
            tokens = (len(prompt) + len(w._chapter_system(proj))) / 2.4 + per * bw.TOKENS_PER_WORD * 1.15 + 150
            assert tokens <= ctx, (ctx, p, tokens)
            assert "Napiš kapitolu 20" in prompt and "PŘIPOMENUTÍ" in prompt
        assert bw.recommended_ctx(proj) == 16384
        assert bw.recommended_ctx({**proj, "outline": {**outline, "chapters": chs[:4]}}) <= 16384
    finally:
        llama_local.SETTINGS["ctx"] = "8192"


def test_small_context_recommends_bigger_one(tmp_path):
    import free_engines as fe
    import llama_local

    msgs = []

    class B(PartsBackend):
        engine = fe.LlamaCppEngine("čeština", "", {})

    llama_local.SETTINGS["ctx"] = "4096"
    try:
        w = bw.BookWriter(B(), "čeština", log=msgs.append)
        proj = {"description": "x", "words": 400, "outline": {**OUTLINE, "chapters": OUTLINE["chapters"][:1]},
                "chapters": []}
        w.write(proj, tmp_path / "k.kniha.json")
        assert any("doporučuji 8192" in m for m in msgs)
    finally:
        llama_local.SETTINGS["ctx"] = "8192"


def test_find_repeats_whole_and_partial_paragraphs():
    a = "Anna vyšla z domu a zamířila k přístavu, kde na ni čekal Petr s lodí. Moře bylo klidné."
    b = "Vítr se zvedl a racci křičeli nad hlavou, když loď vyplouvala z přístavu ven na moře."
    c = "Petr mlčel. Díval se k obzoru a přemýšlel o tom, co mu otec řekl před odjezdem domů."
    new = "Pak přišla bouře a všechno se změnilo, nikdo nevěděl, co bude dál."
    proj = {"chapters": [
        {"text": f"{a}\n\n{b}\n\n{a.replace('klidné', 'klidné, skoro hladké')}\n\n„Ano.“\n\n„Ano.“"},
        {"text": f"{c}\n\n{b} {new}\n\n{c}"},
        {"text": a, "pending": True}]}
    found = bw.find_repeats(proj)
    assert [(r["chapter"], r["occurrence"]) for r in found] == [(0, 0), (1, 0), (1, 1)]
    assert "klidné, skoro hladké" in found[0]["quote"]                    # drobně pozměněný odstavec se pozná
    assert found[1]["quote"] == b and new not in found[1]["quote"]         # nové věty zůstanou
    assert "v kapitole 1" in found[1]["reason"] and "o 2 odstavce výš" in found[2]["reason"]
    assert bw.add_repeat_suggestions(proj) == 3 and bw.add_repeat_suggestions(proj) == 0
    sg = proj["chapters"][1]["review"]["suggestions"][0]
    assert sg["kind"] == "opakování" and sg["replacement"] == "" and sg["status"] == "open"
    # nová kontrola redaktorem nálezy opakování nesmaže
    bw.apply_review(proj, 1, {"suggestions": [{"kind": "překlep", "quote": "x", "replacement": "y"}], "notes": []}, "G")
    kinds = [s["kind"] for s in proj["chapters"][1]["review"]["suggestions"]]
    assert kinds.count("opakování") == 2 and "překlep" in kinds


def test_local_models_write_with_gentle_sampling(tmp_path, monkeypatch):
    """Ollama / llama.cpp při psaní knihy: teplota 0,7, mírný trest za opakování a min_p (silný trest v češtině
    vede k nesmyslným slovním spojením); překlad zůstává s teplotou 0,2 bez těchto voleb."""
    import free_engines as fe

    bodies = []

    def lines(url, data, **kw):
        bodies.append(data)
        return iter([{"message": {"content": json.dumps({"text": "Kapitola.", "summary": "S."})},
                      "done_reason": "stop", "done": True}])

    monkeypatch.setattr(fe, "http_json_lines", lines)
    monkeypatch.setattr(fe, "http_json", lambda *a, **k: {"models": []})
    eng = fe.OllamaEngine("čeština")
    eng._ok = True
    be = bw.EngineBackend(eng)
    be.complete("sys", "Napiš kapitolu.", {"type": "object"}, 2000)
    opts = bodies[-1]["options"]
    assert opts["temperature"] == fe.LOCAL_TEMPERATURE == 0.7
    assert opts["repeat_penalty"] == 1.06 and opts["min_p"] > 0 and opts["presence_penalty"] > 0
    eng._complete_once("sys", [{"text": "Přelož."}], {"type": "object"}, 500)
    assert bodies[-1]["options"]["temperature"] == 0.2 and "min_p" not in bodies[-1]["options"]
    assert bw.EngineBackend(fe.GeminiEngine("čeština", "k"))._temperature() == 0.8


def test_slovak_chapter_rewritten_in_czech(monkeypatch, tmp_path):
    """Menší model občas sklouzne do slovenštiny: zadání výslovně říká česky, ne slovensky; slovenskou kapitolu
    program napíše znovu česky."""
    sk = "Mária išla do lesa. Bola veľmi unavená, pretože celú noc nespala. Keď prišla domov, nikto tam nebol. "
    cz = "Marie šla do lesa. Byla velmi unavená, protože celou noc nespala. Když přišla domů, nikdo tam nebyl. "
    calls = []

    def fake(system, content, schema, max_tokens=32000):
        calls.append((system, content[0]["text"], schema))
        if schema is bw.OUTLINE_SCHEMA:
            return OUTLINE
        n = sum(1 for c in calls if c[2] is bw.CHAPTER_SCHEMA)
        return {"text": (sk if n == 1 else cz) * 60, "summary": "S."}

    msgs = []
    w = make_writer(monkeypatch, fake)
    w.log = msgs.append
    monkeypatch.setattr(bw, "add_repeat_suggestions", lambda p: 0)
    proj = {"description": "x", "words": 1000, "outline": w.make_outline("Popis.", 2, 1000), "chapters": []}
    assert "ne slovensky" in str(calls[0][0]) and "never in Slovak" in str(calls[0][0])
    w.write(proj, tmp_path / "k.kniha.json", progress=lambda f: None)
    chapter_calls = [c for c in calls if c[2] is bw.CHAPTER_SCHEMA]
    assert "ne slovensky" in str(chapter_calls[0][0])
    assert "NE SLOVENSKY" in chapter_calls[1][1] and any("slovensky" in m and "znovu česky" in m for m in msgs)
    assert all(bw.slovak_share(c["text"]) == 0 for c in proj["chapters"])
    assert bw.slovak_share(cz) == 0 and bw.slovak_share(sk) > bw.SLOVAK_MAX
    assert bw.slovak_share("Koleso sa traslo po šotvoštenej ceste.") > bw.SLOVAK_MAX     # z knihy od Gemmy 4
    assert "po slovensky" in bw.language_rule("slovenčina") and "ne slovensky" not in bw.language_rule("angličtina")


def test_outline_multiline_chapter_kept():
    """Ručně upravená osnova: obsah kapitoly nebo popis postavy na víc řádcích se neztratí."""
    o = bw.text_to_outline("NÁZEV: Maják\n\nPOSTAVY:\n- Marie: strážkyně majáku,\n  bojí se tmy\n\nKAPITOLY:\n"
                           "1. Bouře — Marie zapálí světlo.\n   Loď se blíží ke skalám.\n\n"
                           "2. Ráno\n   Na břehu leží trosky.\n")
    assert o["chapters"][0]["summary"] == "Marie zapálí světlo. Loď se blíží ke skalám."
    assert o["chapters"][1] == {"title": "Ráno", "summary": "Na břehu leží trosky."}
    assert o["characters"][0]["description"] == "strážkyně majáku, bojí se tmy"


def test_worn_phrase_banned_and_looping_chapter_rewritten(monkeypatch, tmp_path):
    """Gemma 4 omílala stejnou větu v jiných souvislostech: obrat opakovaný 3× se najde; kapitola, která ho omílá,
    se napíše znovu a další kapitoly ho mají v zadání zakázaný; zadání jmenuje postavy z osnovy."""
    worn = "Škarebna, to byl nejhodnější popis, jaký jsem našla pro tuto oblast."
    found = bw.overused_phrases([f"{worn} Les. {worn.replace('Škarebna', 'Mlha')} Voda. {worn}"])
    assert found[0] == "to byl nejhodnější popis jaký jsem" and len(found) <= 2
    assert bw.overused_phrases(["Marie šla domů. Petr spal. Venku pršelo a foukal vítr."]) == []
    calls, msgs = [], []

    def fake(system, content, schema, max_tokens=32000):
        calls.append((system, content[0]["text"], schema))
        if schema is bw.OUTLINE_SCHEMA:
            return OUTLINE
        n = sum(1 for c in calls if c[2] is bw.CHAPTER_SCHEMA)
        body = " ".join(f"slovo{n}x{i}" for i in range(900))
        if n == 1:  # první pokus omílá obrat
            body += (" " + worn) * 4
        return {"text": body, "summary": "S."}

    w = make_writer(monkeypatch, fake)
    w.log = msgs.append
    monkeypatch.setattr(bw, "add_repeat_suggestions", lambda p: 0)
    proj = {"description": "x", "words": 1000, "outline": w.make_outline("Popis.", 2, 1000), "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json", progress=lambda f: None)
    ch = [c for c in calls if c[2] is bw.CHAPTER_SCHEMA]
    assert any("omílá" in m for m in msgs) and "nejhodnější popis" in ch[1][1] and "Nepoužívej" in ch[1][1]
    assert "nejhodnější" not in proj["chapters"][0]["text"]
    # do zadání další kapitoly: obraty z dosavadní knihy a jména postav (menší modely v počítači)
    proj["chapters"][0]["text"] = (worn + " ") * 3
    monkeypatch.setattr(w, "_part_words", lambda: 400)
    prompt = w._chapter_prompt(proj, 1, (0, 2, 400))
    assert "NEPOUŽÍVEJ" in prompt and "nejhodnější popis" in prompt
    names = [c["name"] for c in OUTLINE["characters"]]
    assert all(n in prompt for n in names) and "jiné nevymýšlej" in prompt


def test_ollama_stricter_after_loop(monkeypatch):
    """EuroLLM v Ollamě se opakovaně zacyklil: po zacyklení další pokus s přísnějším trestem za opakování,
    po úspěšných odpovědích se trest zase povolí."""
    import free_engines as fe

    bodies, answers = [], []
    loop = "Šli lesem a šli lesem a šli lesem. " * 40

    def lines(url, data, **kw):
        bodies.append(data["options"])
        full = json.dumps({"text": answers.pop(0), "summary": "S."}, ensure_ascii=False)
        chunks = [{"message": {"content": full[i:i + 100]}} for i in range(0, len(full), 100)]
        chunks[-1].update(done_reason="stop", done=True)
        return iter(chunks)

    monkeypatch.setattr(fe, "http_json_lines", lines)
    monkeypatch.setattr(fe, "http_json", lambda *a, **k: {"models": []})
    eng = fe.OllamaEngine("čeština")
    eng._ok = True
    answers += [loop, "Kapitola.", "Kapitola."]
    with pytest.raises(fe.BadResponse, match="zacyklil"):
        eng._complete_json("sys", [{"text": "x"}], {"type": "object"}, 2000, 0.7)
    eng._complete_json("sys", [{"text": "x"}], {"type": "object"}, 2000, 0.7)
    assert bodies[0]["repeat_penalty"] == 1.06 and bodies[1]["repeat_penalty"] == 1.1
    assert bodies[1]["presence_penalty"] > bodies[0]["presence_penalty"]
    eng._complete_json("sys", [{"text": "x"}], {"type": "object"}, 2000, 0.7)
    assert bodies[2]["repeat_penalty"] == 1.06


def test_reviewer_is_strict_corrector_for_author_text(monkeypatch):
    """Kniha načtená ze souboru (text člověka): redaktor je korektor – jen skutečné chyby, styl autora nechá;
    u knihy od AI zůstává redaktor. Redaktor vždy s nízkou teplotou."""
    import free_engines as fe

    seen = []

    def fake_json(system, parts, schema, max_tokens=None, temperature=None):
        seen.append((system, parts[0]["text"], temperature))
        return {"suggestions": [
            {"kind": "překlep", "quote": "Marie šla", "replacement": "Marie šla", "reason": "nic"},
            {"kind": "gramatika", "quote": "byli jsme", "replacement": "byly jsme", "reason": "shoda"}]}

    eng = fe.OllamaEngine("čeština")
    monkeypatch.setattr(eng, "_complete_json", fake_json)
    be = bw.EngineBackend(eng)
    proj = {"language": "čeština", "imported_from": "moje_kniha.docx", "outline": {"title": "T", "chapters": [
        {"title": "A", "summary": ""}]}, "chapters": [{"text": "Marie šla domů. Holky, byli jsme tam."}]}
    res = bw.review_chapter(be, proj, 0, "suggest")
    system, user, temp = seen[-1]
    assert "korektor" in system and "NEMĚŇ" in system and "model AI" not in system and temp == bw.REVIEW_TEMPERATURE
    assert "jen pro slovo v chybném" in user
    assert [s["quote"] for s in res["suggestions"]] == ["byli jsme"]          # „oprava“ beze změny se zahodí
    del proj["imported_from"]
    bw.review_chapter(be, proj, 0, "suggest")
    assert "model AI" in seen[-1][0] and seen[-1][2] == bw.REVIEW_TEMPERATURE
    assert len(bw.review_chapter(be, proj, 0, "suggest")["suggestions"]) == 2


def test_progress_bar_counts_only_written_chapters(tmp_path):
    """Po přeskočené kapitole lišta neukazuje víc, než je opravdu napsané (dřív kapitola 4 ze 4 = 97 %,
    i když kapitola 3 ještě chyběla)."""
    class Eng:
        on_partial = None
        expect_chars = 0

    class Live(FlakyBackend):
        def __init__(self, bad):
            super().__init__(bad)
            self.engine = Eng()

        def complete(self, system, user, schema, max_tokens, cache=False):
            if self.engine.on_partial:
                self.engine.on_partial(0.9)
            return super().complete(system, user, schema, max_tokens, cache)

    n = len(OUTLINE["chapters"])
    seen = []
    be = Live(bad=bw.CHAPTER_TRIES)
    w = bw.BookWriter(be, "čeština", log=lambda *_: None)
    proj = {"description": "x", "words": 1000, "outline": OUTLINE, "chapters": []}
    w.write(proj, tmp_path / "k.kniha.json", progress=lambda f: seen.append((f, bw.chapters_written(proj))))
    assert all(f <= (written + 1) / n + 1e-9 for f, written in seen)   # nanejvýš rozepsaná kapitola navíc
    assert any(written == n - 1 and f > 0.5 for f, written in seen)     # ale rozepsaná se do lišty počítá
    assert seen[-1][0] == 1.0
