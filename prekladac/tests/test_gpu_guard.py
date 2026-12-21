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


def test_drawing_many_pictures_lets_waiting_ollama_in():
    """Kreslení mnoha obrázků za sebou: čekající Ollama se dostane na řadu hned po obrázku."""
    order = []
    gpu_guard.acquire("sd")                                   # kreslí se první obrázek
    t = threading.Thread(target=lambda: (gpu_guard.acquire("ollama"), order.append("ollama"), time.sleep(0.2),
                                         gpu_guard.release()))
    t.start()
    time.sleep(0.3)
    gpu_guard.release()                                       # obrázek hotový …
    gpu_guard.acquire("sd")                                   # … a hned další – ale nejdřív Ollama
    order.append("sd")
    gpu_guard.release()
    t.join(3)
    assert order == ["ollama", "sd"]
    gpu_guard.acquire("sd")
    gpu_guard.acquire("sd")                                   # stejné vlákno smí znovu
    gpu_guard.release()
    gpu_guard.release()


def test_waiting_ollama_gives_up_and_drawing_goes_on():
    stop = threading.Event()
    gpu_guard.acquire("sd")
    res = {}

    def wait():
        try:
            gpu_guard.acquire("ollama", None, stop)
            gpu_guard.release()
        except gpu_guard.Busy:
            res["gave_up"] = True

    t = threading.Thread(target=wait)
    t.start()
    time.sleep(0.2)
    stop.set()                                                # Zastavit, zatímco se ještě kreslí
    t.join(3)
    gpu_guard.release()
    assert res.get("gave_up") and gpu_guard._STATE["next"] is None
    done = threading.Event()
    th = threading.Thread(target=lambda: (gpu_guard.acquire("sd"), done.set(), gpu_guard.release()))
    th.start()
    th.join(3)
    assert done.is_set()


def test_ollama_logs_waiting_for_gpu_and_stops():
    import claude_client

    e = fe.OllamaEngine("čeština", model="m")
    e.cancel_event, log = threading.Event(), []
    e.gpu_log = log.append
    gpu_guard.acquire("sd")
    res = {}

    def run():
        try:
            e._complete_once("s", [{"text": "x"}], {})
        except Exception as ex:  # noqa: BLE001
            res["err"] = ex

    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.3)
    e.cancel_event.set()
    t.join(3)
    gpu_guard.release()
    assert log and "dokreslí obrázek" in log[0] and "Zastaveno" in str(res.get("err"))
    assert str(claude_client.Cancelled()) == "Zastaveno."
