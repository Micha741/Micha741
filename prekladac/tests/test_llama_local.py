"""llama.cpp v počítači: výběr sestavení, stažení (falešný GitHub), příkaz serveru, odpověď přes OpenAI rozhraní."""
import io
import json
import sys
import zipfile

import pytest

import free_engines as fe
import llama_local as ll


@pytest.fixture(autouse=True)
def appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    ll.configure({})
    ll.SETTINGS.update(model=ll.DEFAULT_MODEL, variant="auto", ctx="8192", gguf="", threads="auto")
    yield
    ll.stop()


def zip_bytes(names):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in names:
            z.writestr(n, b"x")
    return b.getvalue()


def test_variant_and_download_cuda_with_runtime(monkeypatch):
    monkeypatch.setattr(ll, "has_nvidia", lambda: True)
    assert ll.variant() == "cuda"
    monkeypatch.setattr(ll, "has_nvidia", lambda: False)
    assert ll.variant() == "vulkan" and ll.variant("cpu") == "cpu"
    assets = [{"name": n, "browser_download_url": "u/" + n, "size": 1}
              for n in ("llama-b9999-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip",
                        "llama-b9999-bin-win-cuda-13.5-x64.zip", "llama-b9999-bin-win-vulkan-x64.zip")]
    got = []

    def fake(url, **kw):
        if url == ll.REPO_API:
            return json.dumps([{"tag_name": "b10000", "assets": assets[:1]},   # čerstvé, ještě se nahrává
                               {"tag_name": "v1.2.0", "assets": []},          # „latest“ bez souborů
                               {"tag_name": "b9999", "assets": assets}]).encode()
        got.append(url)
        return zip_bytes(["llama-server.exe"] if "cudart" not in url else ["cudart64_12.dll", "../zle.txt"])

    monkeypatch.setattr(fe, "http_request", fake)
    exe = ll.download_server("cuda", log=lambda *_: None)
    assert got == ["u/llama-b9999-bin-win-cuda-12.4-x64.zip", "u/cudart-llama-bin-win-cuda-12.4-x64.zip"]
    assert exe == ll.server_exe("cuda") and (exe.parent / "cudart64_12.dll").is_file()
    assert not (ll.base_dir() / "zle.txt").exists()                     # nic mimo složku
    assert "staženo" in ll.status() or ll.variant() == "vulkan"


def test_command_model_and_errors():
    ll.SETTINGS["model"] = "qwen3-8b"
    assert ll.model_file().name == "Qwen3-8B-Q4_K_M.gguf" and ll.model_name() == "Qwen3-8B-Q4_K_M"
    ll.SETTINGS["gguf"] = r"D:\modely\muj.gguf"
    assert ll.model_file().name.endswith("muj.gguf")
    cmd = ll.command(ll.base_dir() / "llama-server.exe", ll.model_file(), 8192, 5)
    assert cmd[cmd.index("-c") + 1] == "8192" and cmd[cmd.index("--port") + 1] == str(ll.PORT)
    assert "-t" in cmd and "127.0.0.1" in cmd
    assert "menší model" in ll.why_failed("ggml_backend_cuda_buffer_type_alloc_buffer: out of memory")
    assert "Vulkan" in ll.why_failed("CUDA error: no CUDA-capable device is detected")


def test_server_start_and_engine_answer(monkeypatch, tmp_path):
    """Falešný llama-server (Python): /health a /v1/chat/completions; engine pošle schéma a přečte JSON."""
    d = ll.base_dir() / "cpu"
    d.mkdir(parents=True)
    (d / "llama-server.exe").write_bytes(b"")
    model = ll.models_dir() / ll.MODELS[ll.DEFAULT_MODEL][2]
    model.parent.mkdir(parents=True)
    model.write_bytes(b"gguf")
    ll.SETTINGS["variant"] = "cpu"
    seen = tmp_path / "pozadavek.json"
    script = f"""
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{{"status":"ok"}}')
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        open({str(seen)!r}, 'w').write(json.dumps(body))
        segs = ['Ahoj svete'] * 1
        out = {{"choices": [{{"finish_reason": "stop", "message": {{"content":
               "<think>hmm</think>" + json.dumps({{"translations": segs}})}}}}],
               "usage": {{"prompt_tokens": 5, "completion_tokens": 3}}}}
        data = json.dumps(out).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
HTTPServer(('127.0.0.1', {ll.PORT}), H).serve_forever()
"""
    monkeypatch.setattr(ll, "command", lambda exe, model, ctx, threads=None: [sys.executable, "-c", script])
    import gpu_guard  # noqa: F401

    eng = fe.LlamaCppEngine("čeština", "", {"variant": "cpu"})
    logs = []
    eng.on_log = logs.append
    res = eng._complete_json("sys", [{"text": "Hello world"}], {"type": "object", "properties": {
        "translations": {"type": "array", "items": {"type": "string"}}}}, max_tokens=100)
    assert res == {"translations": ["Ahoj svete"]} and ll.running()
    body = json.loads(seen.read_text())
    assert body["response_format"]["type"] == "json_object" and "translations" in json.dumps(body["response_format"])
    assert any("Spouštím llama.cpp" in x for x in logs) and eng.tokens_out == 3
    eng._complete_json("sys", [{"text": "x"}], {"type": "object"}, max_tokens=10)   # běží → nespouští znovu
    assert sum("Spouštím" in x for x in logs) == 1
    assert ll.stop() and not ll.running()


def test_missing_model_downloads_from_hugging_face(monkeypatch):
    import image_ai

    urls = []

    def fake_dl(url, dst, log, cancel, what):
        urls.append(url)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"g")
        return dst

    monkeypatch.setattr(image_ai, "download_file", fake_dl)
    p = ll.download_model("gemma3-4b", log=lambda *_: None)
    assert p.is_file() and urls == [
        "https://huggingface.co/unsloth/gemma-3-4b-it-GGUF/resolve/main/gemma-3-4b-it-Q4_K_M.gguf"]
    ll.download_model("gemma3-4b", log=lambda *_: None)
    assert len(urls) == 1                                                  # stažený se nestahuje znovu


def test_app_service_and_engine():
    import app

    assert "llamacpp" in app.SERVICES and "llamacpp" in fe.ENGINE_LABELS
    ok, text = app.service_ready({"engines": {"llamacpp": {}}}, "llamacpp")
    assert ok and "stáhne se" in text
    eng = app.make_engine("llamacpp", "čeština", {"model": "aya-8b"}, "")
    assert isinstance(eng, fe.LlamaCppEngine) and eng.model == "aya-expanse-8b-Q4_K_M" and eng.workers == 1


def test_llama_frees_ollama_and_ollama_stops_llama(monkeypatch):
    """Ollama píše a llama.cpp kontroluje (nebo naopak): oba modely se do karty s 8 GB nevejdou – střídají se."""
    import gpu_guard

    freed = []
    monkeypatch.setattr(gpu_guard, "free_ollama", lambda url="", log=None, timeout=5: freed.append(url) or [])
    monkeypatch.setattr(ll, "ensure_running", lambda log=None, cancel=None: "http://127.0.0.1:1/v1")
    eng = fe.LlamaCppEngine("čeština", "", {})
    monkeypatch.setattr(eng, "_ask", lambda *a: {"ok": 1})
    assert eng._complete_json("s", [{"text": "x"}], {"type": "object"}) == {"ok": 1} and freed == [""]


def test_ollama_stops_llama_before_answer(monkeypatch):
    import gpu_guard  # noqa: F401

    stopped = []
    monkeypatch.setattr(ll, "stop", lambda: stopped.append(1) or True)
    monkeypatch.setattr(fe, "_start_ollama", lambda *a, **k: None)
    eng = fe.OllamaEngine("čeština")
    eng._ok = True
    logs = []
    eng.on_log = logs.append
    monkeypatch.setattr(eng, "_chat_stream", lambda body, expect: {"message": {"content": '{"a": 1}'}})
    assert eng._complete_once("s", [{"text": "x"}], {"type": "object"}) == {"a": 1}
    assert stopped and "llama.cpp ukončen" in logs[0]


def test_cut_off_answer_keeps_written_text_and_says_why(monkeypatch):
    """Useknutá odpověď llama.cpp: napsaný text se předá dál (kniha ho použije) a hláška řekne proč;
    v dotazu je trest za opakování (llama-server ho sám nezapne → zacyklení)."""
    sent = []

    def fake(url, data=None, **kw):
        sent.append(data)
        return {"usage": {"prompt_tokens": 1500, "completion_tokens": int(data["max_tokens"])},
                "choices": [{"finish_reason": "length",
                             "message": {"content": '{"text": "Bylo nebylo. Šli lesem a'}}]}

    monkeypatch.setattr(fe, "http_json", fake)
    eng = fe.LlamaCppEngine("čeština", "", {})
    ll.SETTINGS["ctx"] = "8192"
    with pytest.raises(fe.BadResponse) as e:
        eng._ask("sys", [{"text": "x"}], {"type": "object"}, 7200, None)
    assert e.value.partial.startswith("Bylo nebylo.") and "došel kontext (8700 z 8192" in str(e.value)
    assert sent[0]["repeat_penalty"] > 1 and sent[0]["dry_multiplier"] > 0
    with pytest.raises(fe.BadResponse, match="zacyklil"):
        eng._ask("sys", [{"text": "x"}], {"type": "object"}, 2000, None)


def test_new_model_updates_old_llama_cpp(monkeypatch):
    """Gemma 4 potřebuje novější llama.cpp: staré sestavení (verze.txt) se před spuštěním stáhne znovu;
    u ostatních modelů a u vlastního GGUF se nic nestahuje."""
    d = ll.base_dir() / "cpu"
    d.mkdir(parents=True)
    (d / "llama-server.exe").write_bytes(b"")
    (d / "verze.txt").write_text("b8000", encoding="utf-8")
    ll.SETTINGS.update(variant="cpu", model="eurollm-9b")
    for key in ("eurollm-9b", "gemma4-12b"):
        f = ll.models_dir() / ll.MODELS[key][2]
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"gguf")
    fresh = []

    def download(var, log):
        fresh.append(var)
        (d / "verze.txt").write_text("b9600", encoding="utf-8")
        return d / "llama-server.exe"

    monkeypatch.setattr(ll, "download_server", download)
    assert ll.server_build() == 8000
    ll.ensure_installed(log=lambda *_: None)
    assert fresh == []                                                  # EuroLLM umí i starší llama.cpp
    ll.SETTINGS["model"] = "gemma4-12b"
    exe, model = ll.ensure_installed(log=lambda *_: None)
    assert fresh == [""] and model.name == "gemma-4-12b-it-Q4_K_M.gguf" and ll.server_build() == 9600
    ll.ensure_installed(log=lambda *_: None)
    assert fresh == [""]                                                # už aktuální
    assert all("Apache 2.0" in ll.MODELS[k][4] for k in ("gemma4-12b", "eurollm-9b"))
    names = [n for n, _s, _d in fe.OllamaEngine.RECOMMENDED]
    assert "gemma4:12b" in names and any("EuroLLM" in n for n in names)


def test_template_grammar_error_falls_back_without_grammar(monkeypatch):
    """Gemma 4 v llama.cpp: „Unexpected empty grammar stack“ (HTTP 400) → dotaz bez gramatiky, schéma v pokynech,
    bez přemýšlení; JSON se najde i s textem okolo a další dotazy už gramatiku nezkoušejí."""
    sent = []
    err = ('HTTP 400: {"error":{"code":400,"message":"Failed to initialize samplers: Unexpected empty grammar stack '
           'after accepting piece: assistant (58406)"}}')

    def fake(url, data=None, **kw):
        sent.append(data)
        if "response_format" in data:
            raise fe.EngineError(f"llama.cpp: chyba {err}")
        return {"usage": {}, "choices": [{"finish_reason": "stop",
                                          "message": {"content": 'Tady je:\n{"text": "Bylo nebylo."}\n'}}]}

    monkeypatch.setattr(fe, "http_json", fake)
    eng = fe.LlamaCppEngine("čeština", "", {})
    assert eng._ask("sys", [{"text": "x"}], {"type": "object"}, 500, 0.7) == {"text": "Bylo nebylo."}
    assert len(sent) == 2 and "response_format" not in sent[1]            # json_object by spadl stejně
    assert sent[1]["chat_template_kwargs"] == {"enable_thinking": False} and "JSON Schema" in \
        sent[1]["messages"][1]["content"]
    eng._ask("sys", [{"text": "y"}], {"type": "object"}, 500, 0.7)
    assert len(sent) == 3 and "response_format" not in sent[2]


def test_llamacpp_stricter_after_loop(monkeypatch):
    """llama.cpp: po zacyklení (useknutá odpověď, kontext nedošel) přísnější DRY a trest za opakování,
    po povedené odpovědi se zase povolí."""
    import llama_local

    sent, finish = [], ["length", "stop", "stop"]

    def fake(url, data=None, **kw):
        sent.append(data)
        return {"usage": {"prompt_tokens": 500, "completion_tokens": 2000},
                "choices": [{"finish_reason": finish.pop(0), "message": {"content": '{"text": "Bylo nebylo."}'}}]}

    monkeypatch.setattr(fe, "http_json", fake)
    monkeypatch.setitem(llama_local.SETTINGS, "ctx", "16384")
    eng = fe.LlamaCppEngine("čeština", "", {})
    with pytest.raises(fe.BadResponse, match="zacyklil"):
        eng._ask("sys", [{"text": "x"}], {"type": "object"}, 500, 0.7)
    eng._ask("sys", [{"text": "x"}], {"type": "object"}, 500, 0.7)
    eng._ask("sys", [{"text": "x"}], {"type": "object"}, 500, 0.7)
    assert sent[0]["dry_multiplier"] == 0.8 and "presence_penalty" not in sent[0]
    assert sent[1]["dry_multiplier"] == 1.0 and sent[1]["repeat_penalty"] == 1.06 and sent[1]["presence_penalty"] == 0.2
    assert sent[2]["dry_multiplier"] == 0.8 and "presence_penalty" not in sent[2]
