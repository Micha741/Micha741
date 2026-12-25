"""LibreTranslate jedním tlačítkem: nalezení, instalace a spuštění podle potřeby (bez skutečného Pythonu a sítě)."""
import subprocess
import sys

import pytest

import libre_launcher as ll


@pytest.fixture
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(ll, "app_dir", lambda: tmp_path)
    monkeypatch.setattr(ll, "_proc", None)
    monkeypatch.setattr(ll, "_log_file", None)
    monkeypatch.setattr(ll, "START_WAIT", 3)
    monkeypatch.setattr(ll.shutil, "which", lambda name: None)
    ll.configure({})
    yield tmp_path
    ll.stop()


def test_langs_always_include_english():
    ll.configure({"langs": "cs; de, cs"})
    assert ll.langs() == "en,cs,de"
    ll.configure({})
    assert ll.langs() == "en,cs,de"


def test_find_exe_in_program_folder_and_user_python(clean, monkeypatch):
    assert ll.find_exe(search_python=False) is None
    scripts = clean / "py" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / ll._exe_name("libretranslate")).write_text("")
    monkeypatch.setattr(ll, "find_python", lambda: (["py"], "3.15"))
    monkeypatch.setattr(ll, "_python_scripts_dirs", lambda py: [clean / "nic", scripts])
    assert ll.find_exe() == scripts / ll._exe_name("libretranslate")  # „pip install libretranslate“ uživatele
    own = ll._scripts(ll.venv_dir())
    own.mkdir(parents=True)
    (own / ll._exe_name("libretranslate")).write_text("")
    assert ll.find_exe() == own / ll._exe_name("libretranslate")  # složka programu má přednost


def test_install_without_python_says_where_to_get_it(clean, monkeypatch):
    monkeypatch.setattr(ll, "find_python", lambda: None)
    with pytest.raises(ll.LibreError, match="python.org"):
        ll.install(lambda m: None)


def test_install_creates_venv_and_runs_pip(clean, monkeypatch):
    calls = []
    monkeypatch.setattr(ll, "find_python", lambda: (["py", "-3.13"], "3.13"))

    def run(cmd, timeout=30):
        calls.append(cmd)
        py = ll._scripts(ll.venv_dir()) / ll._exe_name("python")
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def stream(cmd, log, cancel, required):
        calls.append(cmd)
        if "libretranslate" in cmd:
            (ll._scripts(ll.venv_dir()) / ll._exe_name("libretranslate")).write_text("")

    monkeypatch.setattr(ll, "_run", run)
    monkeypatch.setattr(ll, "_stream", stream)
    msgs = []
    exe = ll.install(msgs.append)
    assert exe.is_file() and calls[0][:3] == ["py", "-3.13", "-m"] and "venv" in calls[0]
    assert calls[-1][-1] == "libretranslate" and "✓ LibreTranslate je nainstalovaný" in msgs[-1]


def test_stream_reports_pip_error(clean):
    cmd = [sys.executable, "-c", "import sys;print('Collecting x');print('ERROR: no wheel for Python 3.99');sys.exit(1)"]
    msgs = []
    with pytest.raises(ll.LibreError, match="no wheel"):
        ll._stream(cmd, msgs.append, None, required=True)
    assert any("ERROR" in m for m in msgs)


def test_ensure_running_starts_hidden_server_and_stop(clean, monkeypatch):
    exe = clean / "libretranslate"
    exe.write_text("")
    monkeypatch.setattr(ll, "find_exe", lambda search_python=True: exe)
    started = []

    class P:
        pid = 1

        def __init__(self, cmd, **kw):
            started.append(cmd)
            self.alive = True

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.alive = False

        def wait(self, t=None):
            return 0

        def kill(self):
            self.alive = False

    up = iter([False, False, True])
    monkeypatch.setattr(ll, "is_up", lambda url, timeout=2: next(up, True))
    monkeypatch.setattr(ll.subprocess, "Popen", P)
    killed = []
    monkeypatch.setattr(ll, "_run", lambda cmd, timeout=30: killed.append(cmd))  # taskkill ve Windows
    msgs = []
    assert ll.ensure_running("http://localhost:5001", msgs.append)
    assert started[0][1:] == ["--host", "127.0.0.1", "--port", "5001", "--load-only", "en,cs,de"]
    assert ll.started_by_us() and "✓ LibreTranslate běží" in msgs[-1]
    proc = ll._proc
    ll.stop()
    assert not proc.alive and not ll.started_by_us()
    assert sys.platform != "win32" or killed[0][:3] == ["taskkill", "/F", "/T"]


def test_ensure_running_off_remote_or_missing(clean, monkeypatch):
    monkeypatch.setattr(ll, "is_up", lambda url, timeout=2: False)
    assert not ll.ensure_running("http://192.168.1.20:5000")  # jiný počítač – spustit nejde
    ll.configure({"autostart": "off"})
    assert not ll.ensure_running("http://localhost:5000")
    monkeypatch.setattr(ll, "find_exe", lambda search_python=True: None)
    msgs = []
    assert not ll.ensure_running("http://localhost:5000", msgs.append, force=True)
    assert "Nainstalovat a spustit" in msgs[-1]


def test_server_that_exits_says_why(clean, monkeypatch):
    exe = clean / "libretranslate"
    exe.write_text("")
    monkeypatch.setattr(ll, "find_exe", lambda search_python=True: exe)
    monkeypatch.setattr(ll, "is_up", lambda url, timeout=2: False)

    class P:
        pid = 1

        def __init__(self, cmd, stdout=None, **kw):
            stdout.write(b"OSError: [Errno 98] address already in use\n")
            stdout.flush()

        def poll(self):
            return 1

    monkeypatch.setattr(ll.subprocess, "Popen", P)
    msgs = []
    assert not ll.ensure_running("http://localhost:5000", msgs.append)
    assert "port 5000 už používá jiný program" in msgs[-1]
