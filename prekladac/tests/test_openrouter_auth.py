"""🔑 Přihlášení k OpenRouteru (PKCE) a modely zdarma – bez sítě."""
import base64
import hashlib
import threading
import urllib.parse
import urllib.request

import pytest

import openrouter_auth as ora
from free_engines import EngineError


def test_pkce_and_auth_url():
    v, c = ora.pkce_pair()
    assert 43 <= len(v) <= 128
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(ora.auth_url("http://localhost:3000/", c)).query)
    assert q == {"callback_url": ["http://localhost:3000/"], "code_challenge": [c], "code_challenge_method": ["S256"]}


def _hit(url):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as r:
        return r.read().decode("utf-8")


def test_login_flow_with_local_callback(monkeypatch):
    sent = {}

    def fake_http_json(url, **kw):
        sent.update(url=url, **kw)
        return {"key": "sk-or-v1-novy"}

    monkeypatch.setattr(ora, "http_json", fake_http_json)
    pages = []

    def browser(url):  # „prohlížeč“: OpenRouter po povolení přesměruje na callback s kódem
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        cb = q["callback_url"][0]
        threading.Thread(target=lambda: pages.append(_hit(cb + "?code=ABC")), daemon=True).start()

    assert ora.login(browser) == "sk-or-v1-novy"
    assert sent["url"] == ora.KEYS_URL and sent["method"] == "POST"
    assert sent["data"]["code"] == "ABC" and sent["data"]["code_challenge_method"] == "S256"
    assert sent["data"]["code_verifier"]
    for _ in range(50):
        if pages:
            break
        threading.Event().wait(0.05)
    assert "Přihlášeno" in pages[0]


def test_login_denied_and_cancel(monkeypatch):
    def browser(url):
        cb = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["callback_url"][0]
        threading.Thread(target=lambda: _hit(cb + "?error=access_denied"), daemon=True).start()

    with pytest.raises(EngineError, match="nebyl povolen"):
        ora.login(browser)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(EngineError, match="zrušeno"):
        ora.login(lambda url: None, cancel)


def test_exchange_without_key_raises(monkeypatch):
    monkeypatch.setattr(ora, "http_json", lambda url, **kw: {"error": "x"})
    with pytest.raises(EngineError, match="neočekávaná"):
        ora.exchange_code("c", "v")


def test_free_models_filters_and_sorts():
    data = [
        {"id": "openai/gpt-4o", "name": "GPT-4o", "pricing": {"prompt": "0.0000025", "completion": "0.00001"},
         "context_length": 128000},
        {"id": "google/gemma-4-31b-it:free", "name": "Gemma 4 31B (free)", "context_length": 262144,
         "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "x/small:free", "name": "Small", "context_length": 8192},
        {"id": "y/zero", "name": "Zero", "pricing": {"prompt": "0", "completion": "0"}, "context_length": 32000},
        {"id": "z/img:free", "name": "Obrázky", "architecture": {"output_modalities": ["image"]}},
        {"id": "google/lyria-3-clip-preview", "name": "Lyria", "pricing": {"prompt": "0", "completion": "0"},
         "context_length": 1000000, "architecture": {"output_modalities": ["audio", "text"]}},
        {"id": "google/lyria-x:free", "name": "Lyria X", "context_length": 900000},
        {"id": "openrouter/free", "name": "Free Models Router", "context_length": 200000,
         "pricing": {"prompt": "0", "completion": "0"}},
    ]
    got = ora.free_models(data)
    assert [m for m, _ in got] == ["openrouter/free", "google/gemma-4-31b-it:free", "y/zero", "x/small:free"]
    assert "262 tis. kontextu" in got[1][1] and "dostupný" in got[0][1]


def test_callback_over_ipv6_localhost():
    """Prohlížeč ve Windows zkouší localhost jako ::1 – i tak musí návrat dojít."""
    cb = ora.start_callback_server()
    if len(cb.servers) < 2:
        cb.close()
        pytest.skip("bez IPv6 v tomto prostředí")
    threading.Thread(target=lambda: _hit(f"http://[::1]:{cb.port}/?code=XYZ"), daemon=True).start()
    assert ora.wait_for_code(cb, timeout=5) == "XYZ"


def test_code_from_pasted_address_and_manual_finish(monkeypatch):
    assert ora.code_from_text(" http://localhost:3000/?code=060ef8c0-c541 ") == "060ef8c0-c541"
    assert ora.code_from_text("060ef8c0-c541-4d55") == "060ef8c0-c541-4d55"
    assert ora.code_from_text("http://localhost:3000/") == ""
    monkeypatch.setattr(ora, "_pending_verifier", None)
    with pytest.raises(EngineError, match="nejdřív"):
        ora.finish_manually("http://localhost:3000/?code=abcdefgh")
    with pytest.raises(EngineError, match="není kód"):
        ora.finish_manually("nic")
    monkeypatch.setattr(ora, "_pending_verifier", "V")
    monkeypatch.setattr(ora, "exchange_code", lambda c, v: f"{c}/{v}")
    assert ora.finish_manually("http://localhost:3000/?code=abcdefgh") == "abcdefgh/V"


def test_zdr_404_explained(monkeypatch):
    import io
    import urllib.error
    import free_engines as fe

    body = b'{"error":{"message":"0 endpoints ... guardrail restrictions and data policy ... ZDR violation"}}'

    def boom(req, timeout=0, context=None):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(body))

    monkeypatch.setattr(fe.urllib.request, "urlopen", boom)
    with pytest.raises(EngineError, match="settings/privacy"):
        fe.http_request("https://openrouter.ai/api/v1/chat/completions", data={}, service="OpenRouter", retries=0)


def test_allowed_providers_404_explained(monkeypatch):
    import io
    import urllib.error
    import free_engines as fe

    body = (b'{"error":{"message":"No allowed providers are available for the selected model. Providers serving '
            b'z-ai/glm-5.3-20260816:free: decart, but your account\'s allowed-providers setting permits only: '
            b'google-vertex, nvidia, openai. To change your allowed providers, visit https://openrouter.ai/x"}}')

    def boom(req, timeout=0, context=None):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(body))

    monkeypatch.setattr(fe.urllib.request, "urlopen", boom)
    with pytest.raises(EngineError, match="nabízí jen: decart; váš účet povoluje jen: google-vertex, nvidia, openai"):
        fe.http_request("https://openrouter.ai/api/v1/chat/completions", data={}, service="OpenRouter", retries=0)


def test_provider_404_explained(monkeypatch):
    import io
    import urllib.error
    import free_engines as fe

    body = (b'{"error":{"message":"Provider returned error","code":404,"metadata":{"raw":"{\\"status\\":404}",'
            b'"provider_name":"Nvidia","is_byok":false}}}')

    def boom(req, timeout=0, context=None):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(body))

    monkeypatch.setattr(fe.urllib.request, "urlopen", boom)
    with pytest.raises(EngineError, match="Nvidia teď tento model nemá"):
        fe.http_request("https://openrouter.ai/api/v1/chat/completions", data={}, service="OpenRouter", retries=0)
