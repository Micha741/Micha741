"""Testy bezplatných překladačů – síťová volání jsou podvržená (kromě volitelného živého testu Googlu)."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import free_engines as fe  # noqa: E402
from free_engines import (  # noqa: E402


    BadResponse, DeepLEngine, EngineError, EngineTranslator, GeminiEngine, GoogleFreeEngine, LibreTranslateEngine,
    MicrosoftEngine, OllamaEngine, Pipeline, protect_tags, restore_tags, text_to_paragraphs,
)


@pytest.fixture(autouse=True)
def _ollama_stream_via_http_json(monkeypatch):
    """Ollama čte odpověď po kouscích (http_json_lines); testy s podvrženým http_json dostanou jeho odpověď."""
    import free_engines

    def lines(url, data, **kw):
        yield dict(free_engines.http_json(url, data=data, service=kw.get("service", ""),
                                          timeout=kw.get("timeout", 60)), done=True)

    monkeypatch.setattr(free_engines, "http_json_lines", lines)


class FakeHTTP:
    """Nahrazuje fe.http_json; zaznamená požadavek a vrátí odpověď z funkce."""

    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        return self.responder(url, kw)


def test_protect_restore_roundtrip():
    plain, tags = protect_tags('Hello <em class="x">dear</em> reader &amp; friend<br/>bye')
    assert plain == "Hello {{0}}dear{{1}} reader & friend{{2}}bye"
    translated = "Ahoj {{0}}milý{{1}} čtenáři & příteli{{2}}sbohem"
    assert restore_tags(translated, tags) == 'Ahoj <em class="x">milý</em> čtenáři &amp; příteli<br/>sbohem'
    # Google občas přidá mezery do zástupného symbolu
    assert restore_tags("Ahoj { {0} }milý{{1}}{{2}}", tags) == 'Ahoj <em class="x">milý</em><br/>'


def test_restore_bad_nesting_falls_back_to_text():
    _, tags = protect_tags("<b>a</b> <i>b</i>")
    assert restore_tags("{{1}}a{{0}} {{2}}b{{3}}", tags) == "a b"
    assert restore_tags("chybí značky", tags) == "chybí značky"


def test_text_to_paragraphs():
    text = ("This is a long line of text that goes on and\ncontinues on the next line of the page.\nEnds here.\n"
            "A new paragraph starts on this line.\n\nNext para-\ngraph here.")
    assert text_to_paragraphs(text) == [
        "This is a long line of text that goes on and continues on the next line of the page. Ends here.",
        "A new paragraph starts on this line.",
        "Next paragraph here.",
    ]


def test_deepl(monkeypatch):
    def resp(url, kw):
        body = json.loads(kw["data"]) if isinstance(kw["data"], (bytes, str)) else kw["data"]
        return {"translations": [{"text": t.upper()} for t in body["text"]]}

    fake = FakeHTTP(resp)
    monkeypatch.setattr(fe, "http_json", fake)
    eng = DeepLEngine("čeština", "abc:fx")
    assert eng.translate_batch(["<b>a</b>", "b"], True, "ctx") == ["<B>A</B>", "B"]
    url, kw = fake.calls[0]
    assert url == "https://api-free.deepl.com/v2/translate"
    assert kw["headers"]["Authorization"] == "DeepL-Auth-Key abc:fx"
    assert kw["data"]["target_lang"] == "CS" and kw["data"]["tag_handling"] == "html"
    assert kw["data"]["context"] == "ctx"
    assert DeepLEngine("angličtina", "pro-key").base == "https://api.deepl.com/v2"
    with pytest.raises(EngineError):
        DeepLEngine("čeština", "")


def test_google_batching(monkeypatch):
    sent = []

    def resp(url, kw):
        q = __import__("urllib.parse").parse.parse_qs(kw["data"].decode())["q"][0]
        sent.append(q)
        return [[[q.upper(), q]]]

    monkeypatch.setattr(fe, "http_json", FakeHTTP(resp))
    monkeypatch.setattr(fe.time, "sleep", lambda s: None)
    eng = GoogleFreeEngine("čeština")
    out = eng.translate_batch(["Hello <i>you</i>", "World &amp; co"], True, "")
    assert out == ["HELLO <i>YOU</i>", "WORLD &amp; CO"]
    assert sent == ["Hello {{0}}you{{1}}\nWorld & co"]  # jeden požadavek pro obě věty
    sent.clear()
    assert eng.translate_batch(["a\nb", "c"], False, "") == ["A\nB", "C"]
    assert len(sent) == 2  # víceřádkové úseky jdou zvlášť


def test_microsoft_libre(monkeypatch):
    fake = FakeHTTP(lambda url, kw: [{"translations": [{"text": t["Text"] + "!"}]} for t in kw["data"]])
    monkeypatch.setattr(fe, "http_json", fake)
    assert MicrosoftEngine("čeština", "k", "westeurope").translate_batch(["a", "b"], True, "") == ["a!", "b!"]
    url, kw = fake.calls[0]
    assert "to=cs" in url and "textType=html" in url
    assert kw["headers"]["Ocp-Apim-Subscription-Region"] == "westeurope"

    assert MicrosoftEngine.normalize_region("West Europe") == "westeurope"
    assert MicrosoftEngine.normalize_region("Global") == ""
    assert MicrosoftEngine("čeština", " ab c ").key == "abc"

    def unauthorized(url, **kw):
        raise EngineError("Microsoft Translator: neplatný nebo chybějící klíč (HTTP 401).")

    monkeypatch.setattr(fe, "http_json", unauthorized)
    with pytest.raises(EngineError, match="Location/Region"):
        MicrosoftEngine("čeština", "k", "West Europe").translate_batch(["a"], False, "")

    fake2 = FakeHTTP(lambda url, kw: {"translatedText": [t + "?" for t in kw["data"]["q"]]})
    monkeypatch.setattr(fe, "http_json", fake2)
    assert LibreTranslateEngine("čeština", "http://x:5000/").translate_batch(["a"], False, "") == ["a?"]
    monkeypatch.setattr(fe, "http_json", FakeHTTP(lambda url, kw: {"translatedText": ["• <i>x</i>", "• y"]}))
    assert LibreTranslateEngine("čeština", "").translate_batch(["<i>a</i>", "• b"], True, "") == ["<i>x</i>", "• y"]
    assert fake2.calls[0][0] == "http://x:5000/translate"


def test_gemini_and_ollama(monkeypatch):
    def gem(url, kw):
        segs = json.loads(kw["data"]["contents"][0]["parts"][0]["text"])["segments"]
        text = json.dumps({"translations": [s + " CZ" for s in segs]})
        return {"candidates": [{"content": {"parts": [{"text": text}]}}]}

    fake = FakeHTTP(gem)
    monkeypatch.setattr(fe, "http_json", fake)
    g = GeminiEngine("čeština", "key", notes="jména nepřekládej")
    assert g.translate_batch(["a", "b"], False, "") == ["a CZ", "b CZ"]
    url, kw = fake.calls[0]
    assert url.endswith("/models/gemini-3.8-flash:generateContent")
    assert kw["headers"]["x-goog-api-key"] == "key"
    assert "jména nepřekládej" in kw["data"]["systemInstruction"]["parts"][0]["text"]

    def oll(url, kw):
        segs = json.loads(kw["data"]["messages"][1]["content"])["segments"]
        return {"message": {"content": json.dumps({"translations": segs[:1]})}}  # špatný počet

    monkeypatch.setattr(fe, "http_json", FakeHTTP(oll))
    with pytest.raises(BadResponse):
        OllamaEngine("čeština").translate_batch(["a", "b"], False, "")


def test_engine_translator_splits_and_keeps_order(monkeypatch):
    class Flaky(fe.Engine):
        name = "flaky"
        max_items = 3
        workers = 2

        def translate_batch(self, texts, markup, context):
            if len(texts) > 1 and "x" in texts:
                raise BadResponse("bad")
            if texts == ["x"]:
                raise BadResponse("bad")
            return [t.upper() for t in texts]

    tr = EngineTranslator(Flaky("čeština"), log=lambda *_: None)
    out = tr.translate_segments(["a", "", "b", "x", "c", "d", "e"], markup=False)
    assert out == ["A", "", "B", "x", "C", "D", "E"]
    assert "přeloženo" in tr.cost_summary()


def test_engine_error_stops(monkeypatch):
    class Broken(fe.Engine):
        def translate_batch(self, texts, markup, context):
            raise EngineError("limit")

    with pytest.raises(EngineError):
        EngineTranslator(Broken("čeština"), log=lambda *_: None).translate_segments(["a"], markup=False)


def test_pipeline_translates_ocr_blocks():
    class OCR:
        workers = 1

        def image_blocks(self, path, translate):
            assert translate is False
            return [{"style": "heading1", "text": "Title"}, {"style": "table_row", "text": "a | b"}]

    class Segs:
        def translate_segments(self, segments, markup, progress=None, context=""):
            return [s.upper() for s in segments]

    p = Pipeline(Segs(), OCR(), "čeština")
    assert p.image_blocks("x.png", True) == [{"style": "heading1", "text": "TITLE"},
                                             {"style": "table_row", "text": "A | B"}]
    assert p.image_blocks("x.png", False)[0]["text"] == "Title"


tesseract_ok = fe.find_tesseract() is not None


@pytest.mark.skipif(not tesseract_ok, reason="Tesseract není nainstalovaný")
def test_tesseract_image_and_pdf(tmp_path):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1400, 300), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 48)
    except OSError:
        font = ImageFont.load_default(size=48)
    d.text((40, 60), "The quick brown fox jumps.", fill="black", font=font)
    d.text((40, 160), "Hello world again.", fill="black", font=font)
    p = tmp_path / "scan.png"
    img.save(p)
    ocr = fe.TesseractOCR("eng", log=lambda *_: None)
    text = " ".join(b["text"] for b in ocr.image_blocks(str(p)))
    assert "quick brown fox" in text and "Hello world" in text

    # PDF bez textové vrstvy (obrázek) → OCR
    pdf = tmp_path / "scan.pdf"
    img.save(pdf, "PDF", resolution=150)
    text = " ".join(b["text"] for b in ocr.pdf_blocks(pdf.read_bytes()))
    assert "quick brown fox" in text


@pytest.mark.skipif(not os.environ.get("PREKLADAC_LIVE"), reason="živý test – nastavte PREKLADAC_LIVE=1")
def test_google_live():
    out = EngineTranslator(GoogleFreeEngine("čeština"), log=print).translate_segments(
        ["Hello <i>dear</i> reader.", "The book is on the table."], markup=True)
    print(out)
    assert "<i>" in out[0] and out[1] != "The book is on the table."


def test_http_request_falls_back_on_certificate_error(monkeypatch):
    import ssl
    import urllib.error

    used = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"ok"

    def fake_urlopen(req, timeout, context):
        used.append(context)
        if len(used) == 1:
            raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get issuer certificate"))
        return Resp()

    monkeypatch.setattr(fe, "_SSL_CONTEXTS", ["windows", "certifi"])
    monkeypatch.setattr(fe.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(fe.time, "sleep", lambda s: None)
    assert fe.http_request("https://x", service="Test", retries=0) == b"ok"
    assert used == ["windows", "certifi"]

    def always_bad(req, timeout, context):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("bad"))

    monkeypatch.setattr(fe.urllib.request, "urlopen", always_bad)
    with pytest.raises(EngineError, match="antivirus"):
        fe.http_request("https://x", service="Test")


@pytest.mark.skipif(not os.environ.get("PREKLADAC_LIBRE_URL"), reason="nastavte PREKLADAC_LIBRE_URL=http://localhost:5000")
def test_libretranslate_live():
    """Živý test proti běžícímu serveru LibreTranslate (spouští ho workflow libretranslate.yml)."""
    url = os.environ["PREKLADAC_LIBRE_URL"]
    tr = EngineTranslator(LibreTranslateEngine("čeština", url), log=print)
    plain = tr.translate_segments(["Hello, how are you?", "The book is on the table."], markup=False)
    print(plain)
    assert plain[0] != "Hello, how are you?" and plain[1] != "The book is on the table."
    html_out = tr.translate_segments(["The <i>old</i> man walked to the river."], markup=True)
    print(html_out)
    assert "<i>" in html_out[0] and "</i>" in html_out[0] and not html_out[0].startswith("•")


def test_openai_compat_detects_provider_from_key(monkeypatch):
    from free_engines import EngineError, OpenAICompatEngine
    e = OpenAICompatEngine("cs", "https://api.openai.com/v1", "sk-or-v1-abc", "deepseek/deepseek-chat")
    assert e.url == "https://openrouter.ai/api/v1" and e.name == "OpenRouter"
    assert OpenAICompatEngine("cs", "", "gsk_abc", "m").url == "https://api.groq.com/openai/v1"
    # vlastní adresa se nepřepisuje, ale chyba 401 poradí
    e = OpenAICompatEngine("cs", "https://api.deepseek.com/v1", "sk-or-v1-abc", "m")
    assert e.url == "https://api.deepseek.com/v1"
    import free_engines

    def deny(*a, **k):
        raise EngineError("DeepSeek: neplatný nebo chybějící klíč (HTTP 401).")
    monkeypatch.setattr(free_engines, "http_json", deny)
    try:
        e._complete_json("s", [{"text": "t"}], {"type": "object"})
    except EngineError as err:
        assert "OpenRouter" in str(err) and "openrouter.ai/api/v1" in str(err)
    else:
        raise AssertionError("expected EngineError")


def test_gemini_switches_to_recommended_model(monkeypatch):
    import free_engines
    from free_engines import EngineError, GeminiEngine
    calls = []

    def fake(url, **k):
        calls.append(url)
        if "gemini-2.5-flash" in url:
            raise EngineError('Gemini: adresa nebo model nenalezen (HTTP 404). {"message": "This model '
                              'models/gemini-2.5-flash is no longer available to new users. Please update '
                              'your code to use models/gemini-3.8-flash for the latest features."}')
        return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}], "usageMetadata": {}}
    monkeypatch.setattr(free_engines, "http_json", fake)
    e = GeminiEngine("cs", "key", "gemini-2.5-flash")
    assert e._complete_json("s", [{"text": "t"}], {"type": "object"}) == {"ok": True}
    assert e.model == "gemini-3.8-flash" and len(calls) == 2
    assert GeminiEngine.DEFAULT_MODEL == "gemini-3.8-flash"


def test_gemini_retries_with_more_room_when_thinking_used_the_limit(monkeypatch):
    """Přemýšlení Gemini se počítá do limitu odpovědi – useknutá odpověď se zkusí znovu s vyšším limitem."""
    import pytest

    import free_engines
    from free_engines import BadResponse, GeminiEngine
    limits = []

    def fake(url, data=None, **k):
        limits.append(data["generationConfig"]["maxOutputTokens"])
        if len(limits) == 1 or data["generationConfig"]["maxOutputTokens"] == 1:
            return {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}],
                    "usageMetadata": {"thoughtsTokenCount": 16000}}
        return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}], "usageMetadata": {}}
    monkeypatch.setattr(free_engines, "http_json", fake)
    e = GeminiEngine("cs", "key")
    assert e._complete_json("s", [{"text": "t"}], {"type": "object"}, max_tokens=16000) == {"ok": True}
    assert limits == [16000, 64000]
    limits.clear()

    def always_cut(url, data=None, **k):
        limits.append(data["generationConfig"]["maxOutputTokens"])
        return {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}], "usageMetadata": {}}
    monkeypatch.setattr(free_engines, "http_json", always_cut)
    with pytest.raises(BadResponse, match="useknuta"):
        e._complete_json("s", [{"text": "t"}], {"type": "object"}, max_tokens=16000)
    assert limits == [16000, 64000, 65536]


def test_openai_compat_caps_max_tokens_and_explains_402(monkeypatch):
    import free_engines
    from free_engines import EngineError, OpenAICompatEngine
    sent = []

    def fake(url, data=None, **k):
        sent.append(data)
        raise EngineError('OpenRouter: chyba HTTP 402: {"error":{"message":"This request requires more credits"}}')
    monkeypatch.setattr(free_engines, "http_json", fake)
    e = OpenAICompatEngine("cs", "", "sk-or-v1-abc", "deepseek/deepseek-chat")
    try:
        e._complete_json("s", [{"text": "Ahoj světe."}], {"type": "object"})
    except EngineError as err:
        assert ":free" in str(err) and "kredit" in str(err)
    else:
        raise AssertionError("expected EngineError")
    assert 1024 <= sent[0]["max_tokens"] < 4000  # krátký text = malá rezervace, ne 16 384


def test_http_429_friendly_message_without_html(monkeypatch):
    import io
    import urllib.error

    import free_engines as fe

    page = b"<!DOCTYPE html><html><head><title>Error 429 (Too Many Requests)!!1</title></head><body><a href=//www.google.com/><span id=logo aria-label=Google></span></a><p>Too many</p></body></html>"

    def boom(req, timeout=None, context=None):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(page))

    monkeypatch.setattr(fe.urllib.request, "urlopen", boom)
    monkeypatch.setattr(fe.time, "sleep", lambda *_: None)
    try:
        fe.http_request("https://translate.googleapis.com/x", service="Google Překladač", retries=2)
    except fe.EngineError as e:
        msg = str(e)
    else:
        raise AssertionError("má přijít chyba")
    assert "HTTP 429" in msg and "Počkejte několik minut" in msg
    assert "<" not in msg and "html" not in msg.lower()
    assert fe._clean_body(page.decode()) == "Error 429 (Too Many Requests)!!1"


def test_google_cloud_engine(monkeypatch):
    import free_engines as fe

    sent = {}

    def fake(url, data=None, service="", **k):
        sent.update(url=url, data=data)
        return {"data": {"translations": [{"translatedText": t.upper().replace("'", "&#39;")} for t in data["q"]]}}

    monkeypatch.setattr(fe, "http_json", fake)
    eng = fe.GoogleCloudEngine("němčina", " AIza klíč ")
    assert eng.translate_batch(["it's", "b"], markup=False, context="") == ["IT'S", "B"]
    assert "key=AIza" in sent["url"] and sent["data"]["target"] == "de" and sent["data"]["format"] == "text"
    assert eng.translate_batch(["<b>a</b>"], markup=True, context="") == ["<B>A</B>"]
    assert sent["data"]["format"] == "html"
    import pytest
    with pytest.raises(fe.EngineError):
        fe.GoogleCloudEngine("čeština", "")


def test_google_free_is_gentle():
    import free_engines as fe

    assert fe.GoogleFreeEngine.workers == 1 and fe.GoogleFreeEngine.PAUSE >= 1
    assert sum(fe.GoogleFreeEngine.BACKOFF) >= 600  # při HTTP 429 čeká celkem aspoň 10 minut


@pytest.mark.parametrize("url, service, expect", [
    ("http://localhost:5000/translate", "LibreTranslate", ["ve vašem počítači", "http://localhost:5000",
                                                           "Offline v počítači"]),
    ("http://192.168.1.20:5000/translate", "LibreTranslate", ["192.168.1.20:5000", "--host 0.0.0.0", "firewall"]),
    ("http://localhost:11434/api/chat", "Ollama", ["ve vašem počítači", "ollama list"]),
])
def test_refused_connection_is_explained_without_retries(monkeypatch, url, service, expect):
    import urllib.error

    import free_engines as fe

    calls = []

    def refused(req, timeout=None, context=None):
        calls.append(1)
        raise urllib.error.URLError(ConnectionRefusedError(10061, "[WinError 10061] Nemohlo být vytvořeno žádné "
                                                                  "připojení, protože cílový počítač je aktivně odmítl"))

    import ollama_launcher

    monkeypatch.setattr(ollama_launcher, "ensure_running", lambda *a, **k: False)  # Ollamu se spustit nepodařilo
    monkeypatch.setattr(fe.urllib.request, "urlopen", refused)
    monkeypatch.setattr(fe.time, "sleep", lambda *_: (_ for _ in ()).throw(AssertionError("nemá čekat")))
    with pytest.raises(fe.EngineError) as e:
        fe.http_request(url, service=service)
    msg = str(e.value)
    assert len(calls) == 1 and "WinError" not in msg
    for part in expect:
        assert part in msg


def test_ollama_not_running_message_is_not_duplicated(monkeypatch):
    import urllib.error

    import free_engines as fe

    def refused(req, timeout=None, context=None):
        raise urllib.error.URLError(ConnectionRefusedError(10061, "[WinError 10061] odmítl"))

    monkeypatch.setattr(fe.urllib.request, "urlopen", refused)
    eng = fe.OllamaEngine("Czech")
    with pytest.raises(fe.EngineError) as e:
        eng._complete_json("s", [{"text": "x"}], {"type": "object"})
    msg = str(e.value)
    assert "ve vašem počítači" in msg and "ollama list" in msg and "ollama pull" not in msg


def test_ollama_waits_after_outage_mid_book(monkeypatch):
    """Po hodinách překladu Ollama spadne / restartuje se – program počká a dávku přeloží znovu."""
    import free_engines as fe

    calls = {"n": 0}

    def chat(url, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise fe.EngineError("Ollama: služba neodpovídá (spojení odmítnuto)")
        return {"message": {"content": '{"ok": 1}'}}

    monkeypatch.setattr(fe, "http_json", chat)
    monkeypatch.setattr(fe.time, "sleep", lambda s: None)
    monkeypatch.setattr(fe.OllamaEngine, "_wait_until_up", lambda self: True)
    eng = fe.OllamaEngine("Czech")
    assert eng._complete_json("s", [{"text": "x"}], {"type": "object"}) == {"ok": 1}
    assert eng._complete_json("s", [{"text": "y"}], {"type": "object"}) == {"ok": 1}
    assert calls["n"] == 3

    # úplně první dávka: chyba hned (Ollama neběží), žádné čekání
    eng2 = fe.OllamaEngine("Czech")
    monkeypatch.setattr(fe, "http_json", lambda url, **kw: (_ for _ in ()).throw(fe.EngineError("spojení odmítnuto")))
    with pytest.raises(fe.EngineError):
        eng2._complete_json("s", [{"text": "x"}], {"type": "object"})


def test_gemini_overloaded_tries_other_model(monkeypatch):
    """Gemini přetížené (HTTP 503 i po opakování): zkusí jiný textový model a pak u něj zůstane."""
    import free_engines
    from free_engines import EngineError, GeminiEngine
    calls = []
    busy = EngineError("Gemini: služba je přetížená nebo mimo provoz (HTTP 503). Zkuste to za chvíli znovu.")

    def fake(url, **k):
        calls.append(url)
        if url.endswith("pageSize=1000"):
            return {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]}
                               for n in ("gemini-3.8-flash", "gemini-3.8-flash-image", "gemini-3.8-pro",
                                         "gemini-3.8-flash-lite")]}
        if "gemini-3.8-flash:" in url or "flash-lite" in url:
            raise busy
        return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}], "usageMetadata": {}}
    monkeypatch.setattr(free_engines, "http_json", fake)
    e = GeminiEngine("cs", "key")
    assert e._complete_json("s", [{"text": "t"}], {"type": "object"}) == {"ok": True}
    assert e.model == "gemini-3.8-pro" and not any("image" in c for c in calls[1:])
    monkeypatch.setattr(free_engines, "http_json", lambda url, **k: (_ for _ in ()).throw(busy))
    with pytest.raises(EngineError, match="přetížená"):
        GeminiEngine("cs", "key")._complete_json("s", [{"text": "t"}], {"type": "object"})


def test_gemini_overloaded_tries_all_available_models_gemma_last(monkeypatch):
    """Všechny modely Gemini přetížené kromě Gemmy → kniha se píše dál Gemmou; přechod je v záznamu."""
    import free_engines
    from free_engines import EngineError, GeminiEngine
    busy = EngineError("Gemini: služba je přetížená nebo mimo provoz (HTTP 503).")
    names = ("gemini-3.8-flash", "gemini-3.8-pro", "gemini-3.1-pro", "gemini-3.8-flash-lite", "gemini-2.5-flash",
             "gemma-4-31b-it")
    tried = []

    def fake(url, **k):
        if url.endswith("pageSize=1000"):
            return {"models": [{"name": f"models/{n}", "displayName": n, "supportedGenerationMethods": ["generateContent"]}
                               for n in names]}
        m = url.split("/models/")[1].split(":")[0]
        tried.append(m)
        if not m.startswith("gemma"):
            raise busy
        return {"candidates": [{"content": {"parts": [{"text": '{"ok": 1}'}]}}], "usageMetadata": {}}

    monkeypatch.setattr(free_engines, "http_json", fake)
    e = GeminiEngine("cs", "key")
    logs = []
    e.log = logs.append
    assert e._complete_json("s", [{"text": "t"}], {"type": "object"}) == {"ok": 1}
    assert e.model == "gemma-4-31b-it" and tried[-1] == "gemma-4-31b-it" and len(set(tried)) == 6
    assert "zkouším jiné dostupné modely (5)" in logs[0] and "gemma-4-31b-it" in logs[-1]


def test_ollama_translation_progress_inside_batch(monkeypatch):
    """Ollama posílá překlad po kouscích – ukazatel průběhu se hýbe i uvnitř jedné dávky (procenta)."""
    import free_engines as fe

    def lines(url, data, **kw):
        assert data["stream"] is True
        texts = json.loads(data["messages"][1]["content"])["segments"]
        content = json.dumps({"translations": [t.upper() for t in texts]})
        for i in range(0, len(content), 4):
            yield {"message": {"content": content[i:i + 4]}, "done": False}
        yield {"message": {"content": ""}, "done": True, "eval_count": 9}

    monkeypatch.setattr(fe, "http_json_lines", lines)
    monkeypatch.setattr(fe.time, "monotonic", lambda c=iter(range(0, 10 ** 6, 10)): next(c))
    eng = fe.OllamaEngine("Czech")
    seen = []
    out = fe.EngineTranslator(eng, log=lambda m: None).translate_segments(["ahoj", "", "svete"], False,
                                                                          progress=seen.append)
    assert out == ["AHOJ", "", "SVETE"] and seen[-1] == 1.0
    assert any(0 < f < 1 for f in seen) and eng.on_partial is None


def test_repetition_and_partial_json():
    """Zacyklený model: pozná se opakování; z useknutého JSON se vytáhne text, který model stihl napsat."""
    good = " ".join(f"Věta číslo {i} o majáku." for i in range(60))
    loop = "Tomáš se díval na moře a nevěděl, co dál. " * 20
    text = good + " " + loop
    cut = fe.repetition_start(text)
    assert cut is not None and text[:cut].startswith(good) and text[:cut].count("Tomáš se díval") <= 6
    assert fe.repetition_start(good) is None
    assert fe.partial_json_string('{\n  "text": "Bylo \\"nebylo\\"\\nžil\\u00e1 kd') == 'Bylo "nebylo"\nžilá kd'
    assert fe.partial_json_string('{"text": "Konec\\') == "Konec"
    assert fe.partial_json_string('{"summary": "x"}') == ""


def test_ollama_stream_stops_looping_model(monkeypatch):
    """Ollama se zacyklí → stream se hned zavře (nečeká se na limit) a chyba nese text, který model stihl napsat."""
    closed, sent = [], [0]
    start = '{"text": "' + " ".join(f"Věta {i} o moři." for i in range(80)) + " "

    def fake_lines(url, data, **kw):
        try:
            yield {"message": {"content": start}, "done": False}
            while True:
                sent[0] += 1
                assert sent[0] < 500, "stream se nezastavil"
                yield {"message": {"content": "Vlny šuměly a racek křičel nad přístavem. "}, "done": False}
        finally:
            closed.append(True)

    monkeypatch.setattr(fe, "http_json_lines", fake_lines)
    eng = fe.OllamaEngine("čeština")
    eng.on_partial = lambda f: None
    with pytest.raises(fe.BadResponse, match="zacyklil") as e:
        eng._complete_once("sys", [{"text": "x"}], {"type": "object"}, max_tokens=2000)
    assert closed and sent[0] < 100
    assert e.value.partial.startswith("Věta 0 o moři.") and "Vlny šuměly" in e.value.partial


def test_ollama_slow_model_timeout_is_explained(monkeypatch):
    """Pomalý velký model: hláška radí menší model, ne „internet“; dotaz jde vždy po kouscích (stream)."""
    seen = []

    def lines(url, data, **kw):
        seen.append(data["stream"])
        raise fe.EngineError("Ollama: služba neodpovídá (timed out).")
        yield  # pragma: no cover

    monkeypatch.setattr(fe, "http_json_lines", lines)
    eng = fe.OllamaEngine("čeština", model="gemma3:12b")
    with pytest.raises(fe.EngineError) as e:
        eng._complete_json("s", [{"text": "x"}], {"type": "object"})
    assert seen == [True] and "gemma3:4b" in str(e.value) and "internet" not in str(e.value)


def test_ollama_batch_size_and_context(monkeypatch):
    """Menší dávka = menší kontext (víc modelu v grafice); kontext se nezmenšuje (jinak Ollama model znovu načte)."""
    assert fe.OllamaEngine("čeština", model="gemma3:12b").max_chars == 2000      # automaticky: velký model
    assert fe.OllamaEngine("čeština", model="gemma3:4b").max_chars == 4000
    e = fe.OllamaEngine("čeština", model="gemma3:4b", batch="1000")
    assert e.max_chars == 1000 and e.max_items >= 8
    ctxs = []

    def lines(url, data, **kw):
        ctxs.append(data["options"]["num_ctx"])
        yield {"message": {"content": '{"ok": 1}'}, "done": True}

    monkeypatch.setattr(fe, "http_json_lines", lines)
    e._complete_json("s", [{"text": "x" * 2500}], {"type": "object"})
    e._complete_json("s", [{"text": "x" * 9000}], {"type": "object"})
    e._complete_json("s", [{"text": "x" * 500}], {"type": "object"})
    assert ctxs == [4096, 8192, 8192]
    import app
    fields = dict((f[0], f) for f in app.SERVICES["ollama"][1])
    assert fields["batch"][3] == "auto" and ("2000", "Střední (asi 2000 znaků)") in fields["batch"][4]


def test_ollama_shows_gpu_share_in_log(monkeypatch):
    """Po první odpovědi napíše Ollama do záznamu, kolik modelu běží na grafice (jako „ollama ps“)."""
    def http(url, **kw):
        assert url.endswith("/api/ps")
        return {"models": [{"name": "gemma3:12b", "model": "gemma3:12b", "size": 9_200_000_000,
                            "size_vram": 4_700_000_000}]}

    monkeypatch.setattr(fe, "http_json", http)
    monkeypatch.setattr(fe, "http_json_lines",
                        lambda url, data, **kw: iter([{"message": {"content": '{"translations": ["Ahoj"]}'},
                                                       "done": True}]))
    msgs = []
    eng = fe.OllamaEngine("čeština", model="gemma3:12b")
    tr = fe.EngineTranslator(eng, log=msgs.append)
    assert tr.translate_segments(["Hello"], markup=False) == ["Ahoj"]
    tr.translate_segments(["Hello"], markup=False)
    gpu = [m for m in msgs if "grafické kartě" in m]
    assert len(gpu) == 1 and "51 % na grafické kartě, 49 % na procesoru" in gpu[0] and "9,2 GB" in gpu[0]
    assert "menší dávka" in gpu[0]
    monkeypatch.setattr(fe, "http_json", lambda url, **kw: {"models": [
        {"name": "gemma3:4b", "size": 4_000_000_000, "size_vram": 4_000_000_000}]})
    assert "100 % na grafické kartě" in fe.ollama_load("http://x", "gemma3:4b")
    assert fe.ollama_load("http://x", "jiny:model") == ""


def test_stream_stops_at_once_on_cancel(monkeypatch):
    """Zastavit: čtení odpovědi Ollamy skončí hned, i když model zrovna nic neposílá."""
    import threading
    import time

    import free_engines
    from claude_client import Cancelled

    monkeypatch.undo()  # skutečné http_json_lines, ne náhrada z fixture

    def silent(url, data, timeout, service, stop=None):
        yield {"message": {"content": "a"}}
        while not (stop and stop.is_set()):
            time.sleep(0.05)

    monkeypatch.setattr(free_engines, "_json_lines", silent)
    cancel = threading.Event()
    got = []
    threading.Timer(0.3, cancel.set).start()
    t0 = time.monotonic()
    with pytest.raises(Cancelled):
        for obj in free_engines.http_json_lines("http://x", {}, cancel=cancel):
            got.append(obj)
    assert got and time.monotonic() - t0 < 2


def test_ollama_unload_frees_used_models(monkeypatch):
    import free_engines

    calls = []
    monkeypatch.setattr(free_engines, "http_json", lambda url, **kw: calls.append((url, kw["data"])) or {})
    free_engines.OLLAMA_USED.clear()
    free_engines.OLLAMA_USED.add(("http://localhost:11434", "gemma3:4b"))
    free_engines.ollama_unload()
    assert calls == [("http://localhost:11434/api/generate", {"model": "gemma3:4b", "keep_alive": 0})]
    assert not free_engines.OLLAMA_USED


def test_ollama_pull_reports_progress(monkeypatch):
    import free_engines

    sent = []

    def lines(url, data, **kw):
        sent.append((url, data))
        yield {"status": "pulling manifest"}
        yield {"status": "pulling abc", "total": 200, "completed": 50}
        yield {"status": "success"}

    monkeypatch.setattr(free_engines, "http_json_lines", lines)
    got = []
    free_engines.ollama_pull("http://localhost:11434/", "aya-expanse:8b", lambda st, f: got.append((st, f)))
    assert sent == [("http://localhost:11434/api/pull", {"model": "aya-expanse:8b", "stream": True})]
    assert got == [("pulling manifest", None), ("pulling abc", 0.25), ("success", None)]


def test_ollama_pull_error_and_recommended(monkeypatch):
    import free_engines

    monkeypatch.setattr(free_engines, "http_json_lines", lambda url, data, **kw: iter([{"error": "file does not exist"}]))
    with pytest.raises(free_engines.EngineError, match="does not exist"):
        free_engines.ollama_pull("http://x", "nic:1b", lambda *a: None)
    assert "aya-expanse:8b" in [m for m, _, _ in free_engines.OllamaEngine.RECOMMENDED]
    monkeypatch.setattr(free_engines, "http_json", lambda url, **kw: {"models": [{"name": "gemma3:4b"}]})
    assert free_engines.ollama_models("http://x") == ["gemma3:4b"]


def test_ollama_repeat_limit_is_repetition_not_missing_model(monkeypatch):
    """„prediction aborted, token repeat limit reached“ = zacyklený model: BadResponse s rozepsaným textem
    (kniha ho použije / zkusí znovu, překlad dávku rozdělí), ne rada „je stažený model?“."""
    import free_engines

    def lines(url, data, **kw):
        yield {"message": {"content": '{"text": "Bylo jednou jedno město. Žil v něm '}}
        yield {"error": "prediction aborted, token repeat limit reached"}

    monkeypatch.setattr(free_engines, "http_json_lines", lines)
    eng = free_engines.OllamaEngine("čeština", model="gemma3:12b")
    with pytest.raises(free_engines.BadResponse) as e:
        eng._complete_once("s", [{"text": "u"}], {"type": "object"}, max_tokens=500)
    assert "zacyklil" in str(e.value) and "ollama list" not in str(e.value)
    assert e.value.partial.startswith("Bylo jednou jedno město.")


def test_ollama_other_stream_error_without_model_hint(monkeypatch):
    import free_engines

    monkeypatch.setattr(free_engines, "http_json_lines",
                        lambda url, data, **kw: iter([{"error": "model requires more system memory"}]))
    eng = free_engines.OllamaEngine("čeština", model="gemma3:12b")
    with pytest.raises(free_engines.EngineError) as e:
        eng._complete_once("s", [{"text": "u"}], {"type": "object"})
    assert "system memory" in str(e.value) and "ollama list" not in str(e.value)


def test_ollama_threads_option(monkeypatch):
    """Nastavení → Ollama → Procesor: num_thread (volné jádro pro Windows) se pošle Ollamě."""
    import free_engines

    E = free_engines.OllamaEngine
    assert E.thread_count("auto") is None and E.thread_count("") is None
    assert E.thread_count("keep1", cores=2) == 1 and E.thread_count("keep1", cores=6) == 5
    assert E.thread_count("keep1", cores=1) == 1 and E.thread_count("1") == 1
    sent = []

    def lines(url, data, **kw):
        sent.append(data)
        yield {"message": {"content": '{"t": ["x"]}'}, "done": True}

    monkeypatch.setattr(free_engines, "http_json_lines", lines)
    monkeypatch.setattr(free_engines, "physical_cores", lambda: 2)
    eng = E("čeština", model="gemma3:12b", threads="keep1")
    eng._complete_once("s", [{"text": "u"}], {"type": "object"})
    assert sent[-1]["options"]["num_thread"] == 1
    E("čeština", model="gemma3:12b")._complete_once("s", [{"text": "u"}], {"type": "object"})
    assert "num_thread" not in sent[-1]["options"]
    assert free_engines.physical_cores() >= 1


def test_gemini_ocr_keeps_pictures_from_photo(tmp_path, monkeypatch):
    """Fotka stránky s obrázkem: Gemini vrátí polohu obrázku, program ho vyřízne a vloží do DOCX (i s popiskem)."""
    import docx
    from PIL import Image

    import converters
    from free_engines import GeminiEngine

    page = Image.new("RGB", (1000, 1400), "white")
    page.paste(Image.new("RGB", (400, 300), (200, 30, 30)), (300, 400))     # červený „obrázek“ uprostřed
    src = tmp_path / "strana.jpg"
    page.save(src)
    seen = {}

    def fake(self, system, parts, schema, max_tokens=None, temperature=None):
        seen["system"] = system
        seen["enum"] = schema["properties"]["blocks"]["items"]["properties"]["style"]["enum"]
        return {"blocks": [{"style": "heading1", "text": "Nadpis"},
                           {"style": "image", "text": "Obr. 1: Jablko", "box_2d": [286, 300, 500, 700]},
                           {"style": "image", "text": "", "box_2d": [0, 0, 1000, 1000]},        # celá stránka
                           {"style": "image", "text": "", "box_2d": [1, 1, 5, 5]},              # ozdoba
                           {"style": "image", "text": "", "box_2d": [1, 2]},                    # vadný
                           {"style": "paragraph", "text": "Text pod obrázkem."}]}

    monkeypatch.setattr(GeminiEngine, "_complete_json", fake)
    blocks = GeminiEngine("cs", "key").image_blocks(str(src))
    assert "image" in seen["enum"] and "box_2d" in seen["system"]
    assert [b["style"] for b in blocks] == ["heading1", "image", "paragraph"]
    crop = Image.open(__import__("io").BytesIO(blocks[1]["image"]))
    assert abs(crop.size[0] - 400) < 5 and abs(crop.size[1] - 300) < 5
    assert crop.getpixel((200, 150))[0] > 150                               # vyříznutý červený obrázek

    class Segs:
        def translate_segments(self, segments, markup, progress=None, context=""):
            assert "" not in segments
            return [s.upper() for s in segments]

    class OCR:
        workers = 1

        def image_blocks(self, path, translate):
            return blocks

    tr = Pipeline(Segs(), OCR(), "angličtina")
    out = tmp_path / "vysledek.docx"
    converters.images_to_docx([str(src)], str(out), tr, True)
    d = docx.Document(str(out))
    texts = [p.text for p in d.paragraphs if p.text]
    assert texts == ["NADPIS", "OBR. 1: JABLKO", "TEXT POD OBRÁZKEM."]
    assert len(d.inline_shapes) == 1

    # stránka jen s obrázkem (bez textu) se nepřeskočí
    only = [{"style": "image", "text": "", "image": blocks[1]["image"]}]
    tr2 = Pipeline(Segs(), type("O", (), {"workers": 1, "image_blocks": lambda s, p, t: only})(), "angličtina")
    assert converters.images_to_docx([str(src)], str(tmp_path / "jen.docx"), tr2, False) == []


def _quota_body(daily: bool, model="gemini-3.8-flash", delay="7s") -> bytes:
    import json as _j

    qid = "GenerateRequestsPerDayPerProjectPerModel-FreeTier" if daily else "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
    return _j.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your quota",
                               "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                            "violations": [{"quotaId": qid, "quotaDimensions": {"model": model}}]},
                                           {"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                            "retryDelay": delay}]}}).encode()


def test_gemini_429_daily_limit_stops_at_once_minute_limit_waits(monkeypatch):
    import io
    import urllib.error

    import free_engines as fe

    calls, sleeps = [], []
    body = {"v": _quota_body(True)}

    def boom(req, timeout=None, context=None):
        calls.append(1)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {}, io.BytesIO(body["v"]))

    monkeypatch.setattr(fe.urllib.request, "urlopen", boom)
    monkeypatch.setattr(fe.time, "sleep", sleeps.append)
    with pytest.raises(fe.RateLimited) as e:
        fe.http_request("https://generativelanguage.googleapis.com/x", service="Gemini", retries=3)
    assert e.value.daily and e.value.model == "gemini-3.8-flash" and len(calls) == 1 and not sleeps
    assert "denní limit" in str(e.value) and "9:00" in str(e.value)
    body["v"] = _quota_body(False)
    with pytest.raises(fe.RateLimited) as e:
        fe.http_request("https://generativelanguage.googleapis.com/x", service="Gemini", retries=2, backoff=(30,))
    assert not e.value.daily and sleeps == [8.0, 8.0]                    # čeká, kolik Google řekl (7 s + 1)
    assert fe.quota_info("není json") == (False, None, "")


def test_gemini_daily_limit_tries_other_model_not_pro(monkeypatch):
    import free_engines as fe

    calls = []
    daily = fe.RateLimited("Gemini: vyčerpaný denní limit", daily=True)

    def fake(url, **k):
        calls.append(url)
        if url.endswith("pageSize=1000"):
            return {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]}
                               for n in ("gemini-3.8-flash", "gemini-3.8-pro", "gemini-3.8-flash-lite")]}
        if "gemini-3.8-flash:" in url:
            raise daily
        return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}], "usageMetadata": {}}

    monkeypatch.setattr(fe, "http_json", fake)
    e = fe.GeminiEngine("cs", "key")
    assert e._complete_json("s", [{"text": "t"}], {"type": "object"}) == {"ok": True}
    assert e.model == "gemini-3.8-flash-lite" and not any("pro:" in c for c in calls)


def test_engine_translator_falls_back_when_rate_limited(tmp_path):
    import free_engines as fe
    import translation_cache as tc

    class Limited(fe.Engine):
        name = "Google Gemini"
        workers = 1

        def translate_batch(self, texts, markup, context):
            raise fe.RateLimited("Gemini: vyčerpaný denní limit", daily=True)

    class Upper(fe.Engine):
        name = "Google Překladač"

        def translate_batch(self, texts, markup, context):
            return [t.upper() for t in texts]

    logs = []
    tr = fe.EngineTranslator(Limited("cs"), logs.append)
    tr.fallbacks = [("Google Překladač", lambda: Upper("cs"))]
    cache = tc.TranslationCache(tmp_path / "c.db")
    ct = tc.wrap(tr, "gemini|cs", log=logs.append, cache=cache)
    assert ct.translate_segments(["ahoj", "svět"], False) == ["AHOJ", "SVĚT"]
    assert tr.switched and any("Zbytek překládám přes Google Překladač" in m for m in logs)
    assert cache.get_many([cache.key("gemini|cs", False, "ahoj")]) == {}       # náhradní překlad se neukládá
    tr2 = fe.EngineTranslator(Limited("cs"), logs.append)                       # bez náhrady → chyba jako dřív
    with pytest.raises(fe.RateLimited):
        tr2.translate_segments(["ahoj"], False)


def test_openai_compat_cleans_pasted_key_and_rejects_placeholder():
    """Klíč vložený i s „export OPENROUTER_API_KEY=“ z ukázky na webu → samotný klíč a adresa OpenRouteru."""
    import pytest as _pt
    from free_engines import OpenAICompatEngine

    for raw in ('export OPENROUTER_API_KEY=sk-or-v1-abc', 'OPENROUTER_API_KEY="sk-or-v1-abc"',
                '$env:OPENROUTER_API_KEY = "sk-or-v1-abc";', 'Bearer sk-or-v1-abc', ' sk-or-v1-abc '):
        e = OpenAICompatEngine("cs", "", raw, "google/gemma-4-26b-a4b-it:free")
        assert e.key == "sk-or-v1-abc" and e.url == "https://openrouter.ai/api/v1", raw
    for raw in ("export OPENROUTER_API_KEY=sk-or-v1-...", "<OPENROUTER_API_KEY>"):
        with _pt.raises(EngineError, match="ukázka"):
            OpenAICompatEngine("cs", "", raw, "m")


def test_gemini_model_choices_order_and_filter():
    """Od nejlepšího: generace + typ (Pro ≈ +½ generace, Lite −½), aliasy latest pod nejlepším svého typu,
    kódová jména a Gemma na konec; přepis řeči, obrázky a varianty pro nástroje vynechané."""
    from free_engines import gemini_model_choices

    ids = ["gemini-4-argon", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash", "gemini-3.5-transcribe",
           "gemini-3.5-flash-lite", "gemini-2.5-pro", "gemini-2.5-flash", "gemini-omni-1.2-flash",
           "gemini-pro-latest", "gemini-flash-latest", "gemini-3.1-pro-preview", "gemini-3.1-pro-preview-customtools",
           "gemini-3-flash-preview", "gemini-3.8-flash-image", "gemini-3.8-flash-tts", "gemma-4-26b-a4b-it",
           "gemma-4-31b-it"]
    data = [{"name": "models/" + i, "supportedGenerationMethods": ["generateContent"]} for i in ids]
    data.append({"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]})
    got = [m for m, _ in gemini_model_choices("k", data)]
    assert got == ["gemini-3.8-flash", "gemini-flash-latest", "gemini-3.7-flash", "gemini-3.1-pro-preview",
                   "gemini-pro-latest", "gemini-3.5-flash", "gemini-2.5-pro", "gemini-3.5-flash-lite",
                   "gemini-3-flash-preview", "gemini-2.5-flash", "gemini-4-argon", "gemini-omni-1.2-flash",
                   "gemma-4-31b-it", "gemma-4-26b-a4b-it"]
    labels = dict(gemini_model_choices("k", data))
    assert "náhled" in labels["gemini-3.1-pro-preview"] and "kódovým jménem" in labels["gemini-4-argon"]
    assert "vždy nejnovější" in labels["gemini-flash-latest"] and "Flash-Lite" in labels["gemini-3.5-flash-lite"]
