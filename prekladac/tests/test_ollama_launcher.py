"""Ollama podle potřeby: program ji spustí sám, když neběží, a po zavření ukončí jen tu, kterou spustil."""
import socket
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import free_engines as fe
import ollama_launcher as ol


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(ol, "SETTINGS", {"autostart": "on", "exe": ""})
    monkeypatch.setattr(ol, "_failed", {})
    monkeypatch.setattr(ol, "last_error", "")
    monkeypatch.setattr(ol, "log_path", lambda: tmp_path / "ollama-serve.txt")
    ol.stop()
    yield
    ol.stop()


FAKE = textwrap.dedent('''\
    #!{py}
    import json, os, sys
    from http.server import BaseHTTPRequestHandler, HTTPServer
    host, port = os.environ["OLLAMA_HOST"].split(":")
    assert sys.argv[1:] == ["serve"]
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(200); self.end_headers(); self.wfile.write(json.dumps({{"version": "x"}}).encode())
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0); self.rfile.read(n)
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({{"message": {{"content": "{{}}"}}, "done": True}}).encode() + b"\\n")
    HTTPServer((host, int(port)), H).serve_forever()
''')


@pytest.mark.skipif(sys.platform == "win32", reason="falešná Ollama je skript s #!")
def test_starts_ollama_when_needed_and_stops_it(tmp_path):
    exe = tmp_path / "ollama"
    exe.write_text(FAKE.format(py=sys.executable))
    exe.chmod(0o755)
    ol.configure({"exe": str(exe)})
    url = f"http://localhost:{free_port()}"
    assert not ol.is_up(url)
    logs = []
    assert ol.ensure_running(url, logs.append)
    assert ol.is_up(url) and ol.started_by_us()
    assert any("spouštím" in m for m in logs)
    # běžný dotaz (jako ollama list) i dotaz po řádcích (psaní) projdou
    assert fe.http_json(url + "/api/version", service="Ollama", retries=0) == {"version": "x"}
    assert list(fe.http_json_lines(url + "/api/chat", {}, service="Ollama"))[0]["done"]
    ol.stop()
    assert not ol.is_up(url)


@pytest.mark.skipif(sys.platform == "win32", reason="falešná Ollama je skript s #!")
def test_refused_request_starts_ollama_and_retries(tmp_path):
    exe = tmp_path / "ollama"
    exe.write_text(FAKE.format(py=sys.executable))
    exe.chmod(0o755)
    ol.configure({"exe": str(exe)})
    url = f"http://127.0.0.1:{free_port()}"
    assert fe.http_json(url + "/api/tags", service="Ollama", retries=0) == {"version": "x"}
    assert ol.started_by_us()
    ol.stop()
    # i dotaz po řádcích (Ollama píše) si Ollamu spustí sám
    assert list(fe.http_json_lines(url + "/api/chat", {}, service="Ollama", cancel=threading.Event()))[0]["done"]
    assert ol.started_by_us()


def test_switched_off_or_missing_or_remote_gives_clear_message(tmp_path, monkeypatch):
    url = f"http://localhost:{free_port()}"
    monkeypatch.setattr(ol, "candidates", lambda: [tmp_path / "nic.exe"])
    with pytest.raises(fe.EngineError, match="ollama.com") as e:
        fe.http_json(url + "/api/tags", service="Ollama", retries=0)
    assert "nenašel ollama.exe" in str(e.value) and "nic.exe" in str(e.value)
    ol.configure({"autostart": "off"})
    with pytest.raises(fe.EngineError, match="spouštění Ollamy je vypnuté"):
        fe.http_json(url + "/api/tags", service="Ollama", retries=0)
    called = []
    monkeypatch.setattr(ol, "find_exe", lambda: called.append(1))
    assert not ol.ensure_running(url)
    ol.configure({})
    assert not ol.ensure_running("http://192.168.1.20:11434")  # jiný počítač v síti spustit nejde
    assert not called


def test_running_ollama_of_user_is_left_alone():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        assert ol.ensure_running(url)
        assert not ol.started_by_us()  # běžela už předtím – program ji nespouští ani neukončí
        ol.stop()
        assert ol.is_up(url)
    finally:
        srv.shutdown()


def test_settings_have_autostart_and_path():
    import app as core

    keys = [f[0] for f in core.SERVICES["ollama"][1]]
    assert "autostart" in keys and "exe" in keys
    core.make_engine("ollama", "čeština", {"autostart": "off", "exe": "C:/x"}, "")
    assert not ol.enabled() and ol.SETTINGS["exe"] == "C:/x"


def test_freeing_gpu_before_drawing_does_not_start_ollama(monkeypatch):
    """Před kreslením se Ollama jen uvolní, když běží – kvůli tomu se nespouští (ani při zavření programu)."""
    import gpu_guard

    started = []
    monkeypatch.setattr(ol, "find_exe", lambda: started.append(1))
    url = f"http://127.0.0.1:{free_port()}"
    assert gpu_guard.free_ollama(url) == []
    fe.OLLAMA_USED.add((url, "m"))
    fe.ollama_unload(timeout=1)
    assert not started and not fe.OLLAMA_USED


@pytest.mark.skipif(sys.platform == "win32", reason="falešná Ollama je skript s #!")
def test_ollama_that_exits_or_starts_slowly_says_why(tmp_path, monkeypatch):
    """Ollama se hned ukončí (port drží zaseknutá Ollama) → důvod v záznamu; pomalé spuštění → průběh a
    další pokus na ni počká (nespouští druhou)."""
    exe = tmp_path / "ollama"
    exe.write_text(f"#!{sys.executable}\nimport sys\nprint('Error: listen tcp 127.0.0.1:11434: bind: Only one usage "
                   "of each socket address is normally permitted.', file=sys.stderr)\nsys.exit(1)\n")
    exe.chmod(0o755)
    ol.configure({"exe": str(exe)})
    url = f"http://localhost:{free_port()}"
    logs = []
    monkeypatch.setattr(ol, "START_WAIT", 1.5)  # port drží jiná Ollama → chvíli se čeká, jestli se rozběhne
    assert not ol.ensure_running(url, logs.append)
    assert any("drží jiná Ollama" in m for m in logs)
    assert "hned ukončila" in logs[-1] and "Správci úloh" in logs[-1]
    assert "bind" in (tmp_path / "ollama-serve.txt").read_text()
    with pytest.raises(fe.EngineError, match="zkusil spustit sám, ale: adresu drží jiná Ollama"):
        fe.http_json(url + "/api/tags", service="Ollama", retries=0)  # důvod je i v hlášce
    # pomalá Ollama: odpoví až po chvíli
    slow = tmp_path / "slow"
    slow.write_text(FAKE.format(py=sys.executable).replace("import json, os, sys", "import json, os, sys, time; time.sleep(2.5)"))
    slow.chmod(0o755)
    ol.configure({"exe": str(slow)})
    monkeypatch.setattr(ol, "START_WAIT", 1)
    monkeypatch.setattr(ol, "PROGRESS_EVERY", 0.4)
    logs.clear()
    assert not ol.ensure_running(url, logs.append)
    assert any("se ještě spouští" in m for m in logs) and "nerozběhla" in logs[-1] and ol.started_by_us()
    monkeypatch.setattr(ol, "START_WAIT", 20)
    logs.clear()
    assert ol.ensure_running(url, logs.append)                     # počká na tu samou, nespouští další
    assert not any("spouštím" in m for m in logs) and logs[-1].startswith("✓ Ollama běží")
