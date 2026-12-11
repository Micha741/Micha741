"""Hlídač grafické karty: Ollama a kreslení (Stable Diffusion / FLUX) nikdy naráz."""
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import free_engines as fe  # noqa: E402
import gpu_guard  # noqa: E402


def test_drawing_waits_for_ollama_and_unloads_it(monkeypatch):
    calls = []

    def fake_http(url, data=None, **kw):
        calls.append((url.rsplit("/", 1)[-1], data))
        if url.endswith("/api/ps"):
            loaded = not any(c[0] == "generate" for c in calls)
            return {"models": [{"name": "gemma3:12b", "size_vram": 9}] if loaded else []}
        return {}

    monkeypatch.setattr(fe, "http_json", fake_http)
    log, order = [], []
    gpu_guard.acquire("ollama")                       # Ollama právě píše
    t = threading.Thread(target=lambda: (gpu_guard.acquire("sd", log.append), order.append("sd"),
                                         gpu_guard.release()))
    t.start()
    time.sleep(0.3)
    assert order == [] and "čekám, až Ollama dopíše" in log[0]
    order.append("ollama hotová")
    gpu_guard.release()
    t.join(3)
    assert order == ["ollama hotová", "sd"]
    assert gpu_guard.free_ollama("http://pc:11434/", log.append) == ["gemma3:12b"]
    assert ("generate", {"model": "gemma3:12b", "keep_alive": 0}) in calls and "odkládá gemma3:12b" in log[-1]


def test_free_ollama_when_not_running(monkeypatch):
    def refused(*a, **k):
        raise fe.EngineError("Ollama neběží")

    monkeypatch.setattr(fe, "http_json", refused)
    assert gpu_guard.free_ollama() == []


def test_cancel_while_waiting():
    stop = threading.Event()
    gpu_guard.acquire("sd")
    res = {}

    def wait():
        try:
            gpu_guard.acquire("ollama", None, stop)
        except gpu_guard.Busy as e:
            res["err"] = str(e)

    t = threading.Thread(target=wait)
    t.start()
    time.sleep(0.2)
    stop.set()
    t.join(3)
    gpu_guard.release()
    assert res["err"] == "Zastaveno."


def test_ollama_engine_waits_for_drawing(monkeypatch):
    e = fe.OllamaEngine("čeština", model="m")
    seen = []

    def chat(body, expect):
        seen.append(time.monotonic())
        return {"message": {"content": "{\"ok\": 1}"}, "done_reason": "stop"}

    monkeypatch.setattr(e, "_chat_stream", chat)
    gpu_guard.acquire("sd")
    t = threading.Thread(target=lambda: e._complete_once("s", [{"text": "x"}], {}))
    t.start()
    time.sleep(0.4)
    assert not seen                                     # během kreslení Ollama čeká
    released = time.monotonic()
    gpu_guard.release()
    t.join(3)
    assert seen and seen[0] >= released                 # až po uvolnění grafiky
