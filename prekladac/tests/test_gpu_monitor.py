import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gpu_monitor  # noqa: E402


def test_parse_nvidia():
    assert gpu_monitor.parse_nvidia("87, 6144, 8192\n") == "karta 87 % · 6,0/8,0 GB"
    assert gpu_monitor.parse_nvidia("[N/A]") == ""


def test_status_line(monkeypatch):
    import free_engines

    monkeypatch.setattr(gpu_monitor, "nvidia_usage", lambda: "karta 87 % · 6,0/8,0 GB")
    free_engines.OLLAMA_USED.clear()
    assert gpu_monitor.status_line() == "🖥 karta 87 % · 6,0/8,0 GB"
    free_engines.OLLAMA_USED.add(("http://localhost:11434", "aya-expanse:8b"))
    monkeypatch.setattr(free_engines, "http_json", lambda url, **kw: {"models": [
        {"name": "aya-expanse:8b", "size": 6200, "size_vram": 6200},
        {"name": "gemma3:12b", "size": 100, "size_vram": 51}]})
    line = gpu_monitor.status_line()
    free_engines.OLLAMA_USED.clear()
    assert line == "🦙 aya-expanse:8b 100 % GPU · 🦙 gemma3:12b 51 % GPU / 49 % CPU · 🖥 karta 87 % · 6,0/8,0 GB"
