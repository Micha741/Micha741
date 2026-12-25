"""Společné nastavení testů."""
import pytest


@pytest.fixture(autouse=True)
def _no_ollama_autostart(request, monkeypatch):
    """Testy Ollamu nespouštějí (ve Windows navíc zjištění, že neběží, trvá asi 2 s) – kromě testů spouštění."""
    if request.module.__name__.endswith("test_ollama_launcher"):
        return
    import ollama_launcher

    monkeypatch.setattr(ollama_launcher, "ensure_running", lambda *a, **k: False)


@pytest.fixture(autouse=True)
def _no_libre_autostart(request, monkeypatch):
    """Testy LibreTranslate nespouštějí ani nehledají Python – kromě testů spouštění."""
    if request.module.__name__.endswith("test_libre_launcher"):
        return
    import libre_launcher

    monkeypatch.setattr(libre_launcher, "ensure_running", lambda *a, **k: False)
