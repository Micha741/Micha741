"""Hledání bez diakritiky, mezipaměť překladů."""
import sys

import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import text_search  # noqa: E402
import translation_cache as tc  # noqa: E402




@pytest.fixture(autouse=True)
def _ollama_stream_via_http_json(monkeypatch):
    """Ollama čte odpověď po kouscích (http_json_lines); testy s podvrženým http_json dostanou jeho odpověď."""
    import free_engines

    def lines(url, data, **kw):
        yield dict(free_engines.http_json(url, data=data, service=kw.get("service", ""),
                                          timeout=kw.get("timeout", 60)), done=True)

    monkeypatch.setattr(free_engines, "http_json_lines", lines)


def test_search_regex_loose_spaces_quotes():
    def hit(needle, text, **kw):
        return bool(text_search.compile_py(needle, **kw).search(text))

    assert hit("zluty kun", "Ten Žlutý  kůň běžel")
    assert not hit("zluty", "Žlutý", case=True)
    assert hit("Žlutý", "žlutý") and not hit("Žlutý", "žlutý", case=True)
    assert hit("v domě", "byl v domě", loose=False)        # pevná mezera po typografii
    assert hit('řekl "ahoj"', "řekl „ahoj“", loose=False)
    assert hit("a-b", "a–b") and hit("rock'n'roll", "rock’n’roll")
    assert not hit("kočka", "kočkovitá", words=True) and hit("kočka", "Kočka!", words=True)
    assert text_search.search_regex("   ") == ""
    assert hit("a+b (c)", "a+b (c)")  # zvláštní znaky se berou doslova


class FakeTr:
    target_lang = "čeština"

    def __init__(self):
        self.calls = []

    def translate_segments(self, segments, markup, progress=None, context=""):
        self.calls.append(list(segments))
        if progress:
            progress(1.0)
        return [s if s == "NEJDE" else s.upper() for s in segments]


def test_cached_translator_reuses_dedupes_and_resumes(tmp_path):
    cache = tc.TranslationCache(tmp_path / "c.sqlite")
    inner, logs = FakeTr(), []
    tr = tc.wrap(inner, "google|cs", log=logs.append, cache=cache)
    segs = ["ahoj", "", "svět", "ahoj", "NEJDE"]
    assert tr.translate_segments(segs, False) == ["AHOJ", "", "SVĚT", "AHOJ", "NEJDE"]
    assert inner.calls == [["ahoj", "svět", "NEJDE"]]             # stejná věta jen jednou
    assert tr.target_lang == "čeština"                             # ostatní vlastnosti z překladače
    inner.calls.clear()
    assert tr.translate_segments(segs, False) == ["AHOJ", "", "SVĚT", "AHOJ", "NEJDE"]
    assert inner.calls == [["NEJDE"]]                               # nepřeložené se neukládá
    assert any("Z mezipaměti: 3 z 4" in m for m in logs)
    # jiný druh textu, jiný překladač nebo glosář = nový překlad
    inner.calls.clear()
    tr.translate_segments(["ahoj"], True)
    tc.wrap(inner, "deepl|cs", cache=cache, log=logs.append).translate_segments(["ahoj"], False)
    tc.wrap(inner, "google|cs", extra="glosar", cache=cache, log=logs.append).translate_segments(["ahoj"], False)
    assert len(inner.calls) == 3
    n, size = cache.stats()
    assert n == 5 and size > 0 and "Uloženo 5" in tc.describe(cache)
    cache.clear()
    assert cache.stats()[0] == 0 and tc.describe(cache) == "Mezipaměť je prázdná."


def test_cached_translator_saves_chunks_before_interruption(tmp_path):
    class Stops(FakeTr):
        def translate_segments(self, segments, markup, progress=None, context=""):
            if len(self.calls) == 2:
                raise RuntimeError("přerušeno")
            return super().translate_segments(segments, markup, progress, context)

    cache = tc.TranslationCache(tmp_path / "c.sqlite")
    segs = [f"věta {i} " + "x" * 40 for i in range(10)]
    inner = Stops()
    try:
        tc.CachedTranslator(inner, cache, "id", log=lambda *_: None, chunk_chars=100).translate_segments(segs, False)
    except RuntimeError:
        pass
    assert cache.stats()[0] == 4                                    # dvě hotové části zůstaly uložené
    inner2, prog = FakeTr(), []
    out = tc.CachedTranslator(inner2, cache, "id", log=lambda *_: None, chunk_chars=100).translate_segments(
        segs, False, progress=prog.append)
    assert out == [s.upper() for s in segs] and sum(len(c) for c in inner2.calls) == 6
    assert prog[-1] == 1.0 and all(0 <= p <= 1.0 for p in prog)


def test_build_translator_sets_cache_id(monkeypatch):
    import threading

    import app

    s = {"engine": "google", "lang": "čeština", "notes": "", "engines": {}}
    tr = app.build_translator(s, True, False, lambda *_: None, threading.Event())
    assert tr.cache_id.startswith("google|") and "čeština" in tr.cache_id
    tr = app.build_translator({**s, "translation_cache": False}, True, False, lambda *_: None, threading.Event())
    assert not getattr(tr, "cache_id", "")


def test_run_jobs_uses_cache(tmp_path, monkeypatch):
    import threading

    import app
    import components

    monkeypatch.setattr(components, "app_dir", lambda: tmp_path)
    src = tmp_path / "a.txt"
    src.write_text("Jedna věta.\n\nDruhá věta.\n\nJedna věta.\n", encoding="utf-8")
    inner = FakeTr()
    inner.cache_id = "fake|cs"
    for _ in range(2):
        app.run_jobs([str(src)], True, "txt", inner, str(tmp_path / "out"), False, lambda *_: None,
                     lambda *_: None, None, threading.Event())
    assert len(inner.calls) == 1  # podruhé vše z mezipaměti


def test_http_request_retries_incomplete_read(monkeypatch):
    import http.client
    import urllib.request

    import free_engines as fe

    calls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            calls.append(1)
            if len(calls) == 1:
                raise http.client.IncompleteRead(b"x" * 139264, 5000)
            return b"RIFF-ok"

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Resp())
    monkeypatch.setattr(fe.time, "sleep", lambda s: None)
    assert fe.http_request("https://example.invalid/tts", retries=2, service="Hlas Azure") == b"RIFF-ok"
    calls.clear()
    Resp.read = lambda self: (_ for _ in ()).throw(http.client.IncompleteRead(b"x" * 10, 5))
    try:
        fe.http_request("https://example.invalid/tts", retries=1, service="Hlas Azure")
        raise AssertionError("mělo selhat")
    except fe.EngineError as e:
        assert "přerušilo" in str(e) and "Hlas Azure" in str(e)


def test_inputs_same_as_android():
    import json

    import inputs

    raw = (Path(__file__).parent / "fixtures" / "input_cases.json").read_text(encoding="utf-8")
    c = json.loads(raw.replace("{G}", inputs.GOOGLE_SUFFIX))
    for i, o in c["urls"]:
        assert inputs.normalize_url(i) == o, i
    for i, o in c["client_ids"]:
        assert inputs.normalize_google_client_id(i) == o, i
    for i, o in c["client_id_checks"]:
        w = inputs.check_google_client_id(i)
        assert (o in w) if o else w == "", (i, w)
    for i, o in c["secret_checks"]:
        w = inputs.check_google_secret(i)
        assert (o in w) if o else w == "", (i, w)


def test_settings_transfer_roundtrip_and_errors():
    import json

    import pytest

    import settings_transfer as t

    with pytest.raises(t.TransferError):
        t.payload({}, "gdrive")
    eng = {"gdrive": {"client_id": "ID", "client_secret": "S", "refresh_token": "T"}, "webdav": {}}
    link = t.encode(t.payload(eng, "gdrive", "PC"))
    assert link.startswith("prekladac://nastaveni?d=") and t.decode(link)["g"] == {"i": "ID", "s": "S", "t": "T"}
    assert len(t.qr_matrix(link)) > 21
    for bad in ("https://x", t.PREFIX + "%%%"):
        with pytest.raises(t.TransferError):
            t.decode(bad)
    case = json.loads((Path(__file__).parent / "fixtures" / "transfer_case.json").read_text(encoding="utf-8"))
    d = t.decode(case["link"])
    assert d["w"]["h"] == "heslo ěščř" and d["p"] == "webdav"


def test_pages_per_chapter():
    import ebook

    blocks = ["<p>a</p>", "<hr/>", "<p>b</p>", "<hr/>", "<p>c</p>", "<hr/>", "<p>d</p>", "<hr/>", "<p>e</p>"]
    assert len(ebook.split_chapters(list(blocks), "X", 1)) == 5
    two = ebook.split_chapters(list(blocks), "X", 2)
    assert len(two) == 3 and "<p>a</p><hr/><p>b</p>" == two[0].html
    one = ebook.split_chapters(list(blocks), "X", 0)
    assert len(one) == 1 and one[0].title == "X"
    old = ebook.PAGES_PER_CHAPTER
    try:
        ebook.PAGES_PER_CHAPTER = 5
        assert len(ebook.split_chapters(list(blocks), "X")) == 1
    finally:
        ebook.PAGES_PER_CHAPTER = old
    # s nadpisy se dělí podle nadpisů bez ohledu na nastavení
    h = ["<h1>Jedna</h1>", "<p>a</p>", "<hr/>", "<p>b</p>", "<h1>Dvě</h1>", "<p>c</p>"]
    assert [c.title for c in ebook.split_chapters(h, "X", 0)] == ["Jedna", "Dvě"]


def test_my_dictionary_used_in_translation(tmp_path, monkeypatch):
    import json

    import components
    import glossary

    monkeypatch.setattr(components, "app_dir", lambda: tmp_path)
    (tmp_path / "slovnicek.json").write_text(json.dumps([
        {"word": "Grimbold", "translation": "Grimbold", "use": True, "to": "čeština", "at": 1},
        {"word": "smial", "translation": "nora", "use": True, "to": "čeština", "at": 2},
        {"word": "cat", "translation": "kočka", "use": False, "to": "čeština", "at": 3},   # jen vyhledané
        {"word": "dog", "translation": "Hund", "use": True, "to": "němčina", "at": 4},     # jiný jazyk
    ]), encoding="utf-8")
    assert [t["src"] for t in glossary.user_terms("čeština")] == ["Grimbold", "smial"]
    glossary.save(tmp_path / "kniha.epub", "čeština", [{"src": "smial", "dst": "pelech"}])
    tr = glossary.wrap(FakeTr(), tmp_path / "kniha.epub", "čeština")
    assert {t["src"]: t["dst"] for t in tr.terms} == {"smial": "pelech", "Grimbold": "Grimbold"}  # kniha má přednost
    assert glossary.wrap(FakeTr(), tmp_path / "jina.epub", "angličtina").__class__.__name__ == "FakeTr"


def test_running_page_headers_are_not_chapters():
    import ebook

    blocks = []
    for page in range(1, 6):
        blocks += ["<h2>Název knihy</h2>", f"<p>Text stránky {page}.</p>", f"<h3>{page}</h3>", "<hr/>"]
    chs = ebook.split_chapters(list(blocks), "Kniha", 0)
    assert len(chs) == 1 and "Název knihy" not in chs[0].html and "Text stránky 5." in chs[0].html
    real = ["<h1>Jedna</h1>", "<p>a</p>", "<h1>Dvě</h1>", "<p>b</p>", "<h1>Tři</h1>", "<p>c</p>"]
    assert [c.title for c in ebook.split_chapters(real, "Kniha", 0)] == ["Jedna", "Dvě", "Tři"]


def test_start_install_retries_when_file_locked(monkeypatch, tmp_path):
    """Hned po stažení instalátor často zamkne antivir („Přístup byl odepřen“) – zkusí se znovu."""
    import subprocess
    import time

    import updater

    calls = []

    def popen(args, **kw):
        calls.append(args)
        if len(calls) < 3:
            raise PermissionError(13, "Přístup byl odepřen")
        return None

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(updater.os, "name", "posix")
    updater.start_install(tmp_path / "Prekladac-Setup.exe")
    assert len(calls) == 3 and "/SILENT" in calls[-1]
    calls.clear()
    monkeypatch.setattr(subprocess, "Popen", lambda a, **k: (_ for _ in ()).throw(PermissionError(13, "x")))
    try:
        updater.start_install(tmp_path / "x.exe", attempts=2)
        raise AssertionError("mělo selhat")
    except OSError:
        pass


def test_ollama_reset_explains_memory_and_small_context(monkeypatch):
    import free_engines as fe

    seen = {}

    def boom(url, data=None, **kw):
        seen["ctx"] = data["options"]["num_ctx"]
        raise fe.EngineError("Ollama: služba neodpovídá ([WinError 10054] Stávající připojení bylo vynuceně "
                             "ukončeno vzdáleným hostitelem). Zkontrolujte připojení k internetu.")

    monkeypatch.setattr(fe, "http_json", boom)
    eng = fe.OllamaEngine("čeština", model="gemma3:12b")
    try:
        eng._complete_json("Přelož.", [{"text": "Hello world."}], {"type": "object"})
        raise AssertionError("mělo selhat")
    except fe.EngineError as e:
        assert "nevešel do paměti" in str(e) and "gemma3:4b" in str(e) and "internetu" not in str(e)
    assert seen["ctx"] == 4096                                   # krátké zadání = malý kontext, méně paměti
