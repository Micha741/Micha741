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


def _fake_tools(monkeypatch, calls, pip_fails=False):
    fails = [pip_fails]

    def run(cmd, timeout=30):
        calls.append(cmd)
        if "venv" in cmd:
            py = ll._scripts(ll.venv_dir()) / ll._exe_name("python")
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_text("")
        return subprocess.CompletedProcess(cmd, 0, "3.12\n", "")

    def stream(cmd, log, cancel, required, env=None):
        calls.append(cmd)
        if cmd[-1] == "libretranslate":
            if fails[0]:
                fails[0] = False
                raise ll.LibreError("Instalace LibreTranslate skončila chybou: metadata-generation-failed numpy")
            (ll._scripts(ll.venv_dir()) / ll._exe_name("libretranslate")).write_text("")

    monkeypatch.setattr(ll, "_run", run)
    monkeypatch.setattr(ll, "_stream", stream)
    monkeypatch.setattr(ll, "ensure_own_python", lambda log=print: ll.own_python())


def test_install_creates_venv_and_runs_pip(clean, monkeypatch):
    calls = []
    monkeypatch.setattr(ll, "find_python", lambda: (["py", "-3.13"], "3.13"))
    _fake_tools(monkeypatch, calls)
    msgs = []
    exe = ll.install(msgs.append)
    assert exe.is_file() and calls[0][:3] == ["py", "-3.13", "-m"] and "venv" in calls[0]
    assert calls[-1][-1] == "libretranslate" and "✓ LibreTranslate je nainstalovaný" in msgs[-1]
    assert not any(str(ll.own_python()) in c for c in calls)


@pytest.mark.parametrize("found", [None, (["py", "-3"], "3.15")])
def test_too_new_or_no_python_uses_own_python_312(clean, monkeypatch, found):
    """Python 3.15 (numpy pro LibreTranslate k němu nemá balíček) nebo žádný → vlastní Python 3.12."""
    calls = []
    monkeypatch.setattr(ll, "find_python", lambda: found)
    old = ll.venv_dir() / "zbytek-z-3.15"
    old.mkdir(parents=True)
    _fake_tools(monkeypatch, calls)
    msgs = []
    exe = ll.install(msgs.append)
    assert exe.is_file() and not old.exists()  # nepovedená složka z dřívějška pryč
    assert calls[0][:3] == [str(ll.own_python()), "-m", "venv"] and calls[-1][-1] == "libretranslate"
    assert ("se na LibreTranslate nehodí" if found else "Python v počítači není") in msgs[0]


def test_failed_pip_falls_back_to_own_python(clean, monkeypatch):
    calls = []
    monkeypatch.setattr(ll, "find_python", lambda: (["py", "-3.13"], "3.13"))
    _fake_tools(monkeypatch, calls, pip_fails=True)
    msgs = []
    assert ll.install(msgs.append).is_file()
    assert any("metadata-generation-failed" in m for m in msgs) and any("vlastním Pythonem" in m for m in msgs)
    assert [c for c in calls if "venv" in c][-1][0] == str(ll.own_python())


def test_own_python_unpacks_nuget_package(clean, monkeypatch):
    """Vlastní Python: oficiální balíček python.org (NuGet) se rozbalí do složky programu – bez uv a junction."""
    import io
    import zipfile

    import free_engines

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("tools/python.exe", b"MZ")
        z.writestr("tools/Lib/venv/__init__.py", b"")
        z.writestr("python.nuspec", b"")
    urls = []
    monkeypatch.setattr(ll.sys, "platform", "win32")
    monkeypatch.setattr(free_engines, "http_request", lambda url, **kw: (urls.append(url), buf.getvalue())[1])
    (ll.app_dir() / "uv").mkdir()  # zbytek z verze s uv
    exe = ll.ensure_own_python(lambda m: None)
    assert exe.read_bytes() == b"MZ" and (ll.own_python_dir() / "Lib" / "venv" / "__init__.py").is_file()
    assert "nuget.org" in urls[0] and ll.OWN_PY in urls[0] and not (ll.app_dir() / "uv").exists()
    assert not (ll.app_dir() / "python312.part").exists()


def test_clean_env_drops_frozen_python_vars(monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "C:/Prekladac/_internal")
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "x")
    env = ll._clean_env({"A": "1"})
    assert "PYTHONHOME" not in env and "_PYI_APPLICATION_HOME_DIR" not in env and env["A"] == "1"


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
    started, envs = [], []

    class P:
        pid = 1

        def __init__(self, cmd, **kw):
            started.append(cmd)
            envs.append(kw.get("env") or {})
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
    tmp = ll.app_dir() / "libretranslate-tmp"  # vlastní dočasná složka (ne sdílená C:\Windows\TEMP)
    assert envs[0]["TEMP"] == envs[0]["TMP"] == str(tmp)
    assert (tmp / "libretranslate-files-translate").is_dir()  # založená předem – server ji nezakládá (WinError 183)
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


def test_new_languages_restart_our_server(clean, monkeypatch):
    monkeypatch.setattr(ll, "_proc", type("P", (), {"poll": lambda self: None, "pid": 1})())
    monkeypatch.setattr(ll, "_started_langs", "en,cs,de")
    assert not ll.needs_restart()
    ll.configure({"langs": "en,cs,de,sk"})
    assert ll.needs_restart()
    calls = []
    monkeypatch.setattr(ll, "stop", lambda: calls.append("stop"))
    monkeypatch.setattr(ll.time, "sleep", lambda s: None)
    monkeypatch.setattr(ll, "ensure_running", lambda url, log=None, cancel=None, force=False: calls.append(force) or True)
    assert ll.restart("http://localhost:5000")
    assert calls == ["stop", True]
    assert all(c in ll.LANGUAGES for c in ("en", "cs", "sk", "de", "uk"))


def test_prestart_starts_installed_server_only(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(ll, "ensure_running", lambda url, *a, **k: started.append(url) or True)
    monkeypatch.setattr(ll, "find_exe", lambda *a, **k: None)
    assert not ll.prestart({"url": "http://localhost:5000"}) and not started   # nenainstalovaný: nic
    monkeypatch.setattr(ll, "find_exe", lambda *a, **k: tmp_path / "libretranslate.exe")
    assert not ll.prestart({"url": "http://localhost:5000", "autostart": "off"}) and not started
    assert not ll.prestart({"url": "https://libretranslate.com"}) and not started  # cizí server
    assert ll.prestart({"url": "http://localhost:5000"}) and started == ["http://localhost:5000"]


def test_engine_starts_server_with_log_once(monkeypatch):
    import threading

    import free_engines as fe

    calls = []
    monkeypatch.setattr(ll, "ensure_running", lambda url, log=None, cancel=None, force=False: calls.append(log) or True)
    monkeypatch.setattr(fe, "http_json", lambda *a, **k: {"translatedText": ["Ahoj"]})
    eng = fe.LibreTranslateEngine("čeština", "http://localhost:5000")
    tr = fe.EngineTranslator(eng, log=print, cancel_event=threading.Event())
    assert eng.on_log is print and eng.cancel_event is tr.cancel_event
    eng.translate_batch(["Hello"], False, "")
    eng.translate_batch(["Hello"], False, "")
    assert calls == [print]                      # spustí se jednou a s výpisem do záznamu
