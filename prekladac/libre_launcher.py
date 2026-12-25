"""LibreTranslate jedním tlačítkem: najde Python v počítači, nainstaluje LibreTranslate do vlastní složky
programu (bez zásahu do ostatních věcí v Pythonu) a server pak spouští podle potřeby skrytě na pozadí –
stejně jako Ollamu (ollama_launcher). Po zavření programu ho zase ukončí.

Server, který spustil uživatel sám (okno příkazového řádku, Docker), program nechá být.
Funguje jen pro adresu v tomto počítači (localhost).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

# Nastavení → Služby a klíče → LibreTranslate (nastaví app.load_config / save_config / make_engine)
SETTINGS = {"autostart": "on", "langs": "en,cs,de", "exe": ""}
START_WAIT = 900  # první spuštění stahuje jazykové modely (stovky MB) – může trvat i několik minut
PROGRESS_EVERY = 20
LOG_NAME = "libretranslate-serve.txt"
PYTHON_URL = "https://www.python.org/downloads/windows/"
# pořadí: verze, se kterými LibreTranslate určitě běží, pak jakýkoli Python 3
PY_CANDIDATES = (["py", "-3.13"], ["py", "-3.12"], ["py", "-3"], ["python"], ["python3"])
GOOD_PY = ("3.12", "3.13")  # novější Python nemá pro balíčky LibreTranslate (numpy, torch…) hotové balíčky
OWN_PY = "3.12.10"  # vlastní Python, který si program stáhne, když vhodný v počítači není (poslední 3.12 s instalací)
OWN_PY_URL = f"https://api.nuget.org/v3-flatcontainer/python/{OWN_PY}/python.{OWN_PY}.nupkg"

# jazyky, které LibreTranslate (modely Argos) umí – kód: český název
LANGUAGES = {
    "en": "angličtina", "cs": "čeština", "sk": "slovenština", "de": "němčina", "pl": "polština",
    "fr": "francouzština", "es": "španělština", "it": "italština", "pt": "portugalština",
    "pb": "portugalština (Brazílie)", "nl": "nizozemština", "ru": "ruština", "uk": "ukrajinština",
    "hu": "maďarština", "ro": "rumunština", "bg": "bulharština", "sl": "slovinština", "hr": "chorvatština",
    "sr": "srbština", "sq": "albánština", "el": "řečtina", "tr": "turečtina", "da": "dánština",
    "sv": "švédština", "nb": "norština", "fi": "finština", "et": "estonština", "lv": "lotyština",
    "lt": "litevština", "ga": "irština", "eu": "baskičtina", "ca": "katalánština", "gl": "galicijština",
    "eo": "esperanto", "ja": "japonština", "zh": "čínština", "zt": "čínština (tradiční)", "ko": "korejština",
    "vi": "vietnamština", "th": "thajština", "id": "indonéština", "ms": "malajština", "tl": "tagalština",
    "hi": "hindština", "bn": "bengálština", "ur": "urdština", "fa": "perština", "ar": "arabština",
    "he": "hebrejština", "az": "ázerbájdžánština", "ky": "kyrgyzština",
}

_lock = threading.Lock()
_started_langs = ""  # s jakými jazyky běží server, který spustil program
_proc: subprocess.Popen | None = None
_log_file = None
_failed: dict[str, float] = {}
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


class LibreError(Exception):
    pass


def configure(sect: dict | None) -> None:
    sect = sect or {}
    SETTINGS["autostart"] = str(sect.get("autostart") or "on")
    SETTINGS["langs"] = str(sect.get("langs") or "en,cs,de")
    SETTINGS["exe"] = str(sect.get("exe") or "").strip().strip('"')
    _failed.clear()


def enabled() -> bool:
    return SETTINGS.get("autostart", "on") != "off"


def langs() -> str:
    """Jazyky serveru (kódy oddělené čárkou); angličtina vždy – překládá se přes ni."""
    codes = [c.strip().lower() for c in SETTINGS.get("langs", "").replace(";", ",").split(",") if c.strip()]
    if "en" not in codes:
        codes.insert(0, "en")
    return ",".join(dict.fromkeys(codes))


def app_dir() -> Path:
    try:
        import components

        return Path(components.app_dir())
    except Exception:  # noqa: BLE001
        return Path.home()


def venv_dir() -> Path:
    return app_dir() / "libretranslate"


def _scripts(base: Path) -> Path:
    return base / ("Scripts" if sys.platform == "win32" else "bin")


def _exe_name(name: str) -> str:
    return name + (".exe" if sys.platform == "win32" else "")


def _clean_env(extra: dict | None = None) -> dict:
    """Prostředí pro cizí Python: bez proměnných, které by ho svedly k Pythonu uvnitř Prekladac.exe."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")
           and not k.startswith("_PYI")}
    env.update(extra or {})
    return env


def _run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW,
                              stdin=subprocess.DEVNULL, env=_clean_env())
    except (OSError, subprocess.SubprocessError):
        return None


def find_python() -> tuple[list[str], str] | None:
    """(příkaz, verze) prvního fungujícího Pythonu 3.8+. Zástupce z Microsoft Store (otevře obchod) se přeskočí."""
    code = "import sys;print('%d.%d' % sys.version_info[:2]);print(sys.executable)"
    for cmd in PY_CANDIDATES:
        if not shutil.which(cmd[0]):
            continue
        r = _run(cmd + ["-c", code])
        if r is None or r.returncode != 0:
            continue
        lines = r.stdout.split()
        if len(lines) < 2 or "WindowsApps" in lines[1] and not Path(lines[1]).is_file():
            continue
        try:
            major, minor = (int(x) for x in lines[0].split("."))
        except ValueError:
            continue
        if (major, minor) >= (3, 8):
            return cmd, lines[0]
    return None


def _python_scripts_dirs(py: list[str]) -> list[Path]:
    """Složky Scripts Pythonu (běžná i „pro uživatele“) – kam se dostal „pip install libretranslate“."""
    r = _run(py + ["-c", "import sysconfig,os;print(sysconfig.get_path('scripts'));"
                         "print(sysconfig.get_path('scripts', os.name + '_user'))"])
    if r is None or r.returncode != 0:
        return []
    return [Path(x) for x in r.stdout.splitlines() if x.strip()]


def find_exe(search_python: bool = True) -> Path | None:
    """libretranslate.exe: vlastní cesta, složka programu, PATH, nebo Python, kam ho uživatel nainstaloval sám."""
    name = _exe_name("libretranslate")
    own = SETTINGS.get("exe") or ""
    cands: list[Path] = []
    if own:
        p = Path(own)
        cands.append(p / name if p.is_dir() else p)
    cands.append(_scripts(venv_dir()) / name)
    w = shutil.which("libretranslate")
    if w:
        cands.append(Path(w))
    for p in cands:
        if p.is_file():
            return p
    if search_python:
        py = find_python()
        if py:
            for d in _python_scripts_dirs(py[0]):
                if (d / name).is_file():
                    return d / name
    return None


def _py_version(py: Path) -> str:
    r = _run([str(py), "-c", "import sys;print('%d.%d' % sys.version_info[:2])"])
    return r.stdout.strip() if r is not None and r.returncode == 0 else ""


def own_python_dir() -> Path:
    return app_dir() / "python312"


def own_python() -> Path:
    return own_python_dir() / _exe_name("python")


def ensure_own_python(log=print) -> Path:
    """Vlastní Python 3.12 jen pro LibreTranslate: oficiální balíček python.org z NuGet (zip, asi 15 MB) – rozbalí
    se do složky programu. Bez instalátoru, bez zásahu do Windows a bez přípojných bodů (junction), kvůli kterým
    uv ve Windows hlásil chybu 448 „nedůvěryhodný přípojný bod“."""
    exe = own_python()
    if exe.is_file():
        return exe
    if sys.platform != "win32":
        raise LibreError("Vlastní Python programu je jen pro Windows – nainstalujte Python 3.12 nebo 3.13.")
    import io
    import zipfile

    from free_engines import http_request

    log(f"Stahuji vlastní Python {OWN_PY} jen pro LibreTranslate (asi 15 MB, z python.org přes NuGet)…")
    data = http_request(OWN_PY_URL, timeout=900, service="Stažení Pythonu", retries=2)
    d = own_python_dir()
    tmp = d.with_name(d.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if n.startswith("tools/") and not n.endswith("/")]
        if "tools/python.exe" not in names:
            raise LibreError("Stažený balíček Pythonu je neúplný (chybí python.exe) – zkuste to znovu.")
        for n in names:
            out = tmp / n[len("tools/"):]
            if ".." in Path(n).parts:
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(n))
    shutil.rmtree(d, ignore_errors=True)
    tmp.replace(d)
    for old in ("python", "uv"):  # zbytky dřívějšího pokusu přes nástroj uv (verze 1.0.308)
        shutil.rmtree(app_dir() / old, ignore_errors=True)
    return exe


def _install_own(log, cancel) -> None:
    py = ensure_own_python(log)
    shutil.rmtree(venv_dir(), ignore_errors=True)
    _install_pip([str(py)], log, cancel)


def _install_pip(cmd: list[str], log, cancel) -> None:
    vd = venv_dir()
    vpy = _scripts(vd) / _exe_name("python")
    if vpy.is_file() and _py_version(vpy) not in GOOD_PY:
        shutil.rmtree(vd, ignore_errors=True)  # složka z nevhodného Pythonu (dřívější pokus)
    if not vpy.is_file():
        log(f"Vytvářím složku pro LibreTranslate: {vd}")
        r = _run(cmd + ["-m", "venv", str(vd)], timeout=600)
        if r is None or r.returncode != 0:
            raise LibreError("Složku pro LibreTranslate se nepodařilo vytvořit: " +
                             ((r.stderr or r.stdout).strip()[-400:] if r else "Python nejde spustit"))
    log("Aktualizuji pip…")
    _stream([str(vpy), "-m", "pip", "install", "--upgrade", "pip"], log, cancel, required=False)
    log("Instaluji LibreTranslate (stahuje se hodně balíčků – i desítky minut, okno nechte otevřené)…")
    _stream([str(vpy), "-m", "pip", "install", "--upgrade", "libretranslate"], log, cancel, required=True)


def install(log=print, cancel: threading.Event | None = None) -> Path:
    """Nainstaluje LibreTranslate do složky programu (vlastní prostředí Pythonu). Vrátí cestu k libretranslate.exe.
    Python 3.12/3.13 v počítači se použije; jiný (novější, žádný) nebo nepovedená instalace → program si
    stáhne vlastní Python 3.12 (oficiální balíček python.org)."""
    py = find_python()
    if py and py[1] in GOOD_PY:
        log(f"Python {py[1]} nalezen ({' '.join(py[0])}).")
        try:
            _install_pip(py[0], log, cancel)
        except LibreError as e:
            if cancel is not None and cancel.is_set():
                raise
            log(f"⚠ {e}")
            log("Zkouším to znovu s vlastním Pythonem programu…")
            _install_own(log, cancel)
    else:
        log((f"Python {py[1]} se na LibreTranslate nehodí (potřebuje {' nebo '.join(GOOD_PY)}) – "
             if py else "Python v počítači není – ") + "program použije vlastní (váš Python zůstane beze změny).")
        _install_own(log, cancel)
    exe = _scripts(venv_dir()) / _exe_name("libretranslate")
    if not exe.is_file():
        raise LibreError(f"Instalace doběhla, ale {exe.name} ve složce {exe.parent} chybí.")
    log(f"✓ LibreTranslate je nainstalovaný ({exe}).")
    return exe


SHOW = ("Collecting", "Downloading", "Resolved", "Prepared", "Installed", "Using CPython", "Creating")
SHOW_ALWAYS = ("Successfully", "ERROR", "error:", "Installed")


def _stream(cmd: list[str], log, cancel, required: bool, env: dict | None = None) -> None:
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
                             env=_clean_env(env))
    except OSError as e:
        raise LibreError(f"Nepodařilo se spustit instalaci ({e}).") from e
    tail: list[str] = []
    last = 0.0
    assert p.stdout is not None
    for line in p.stdout:
        line = line.rstrip()
        if not line:
            continue
        tail = (tail + [line])[-6:]
        if cancel is not None and cancel.is_set():
            p.kill()
            raise LibreError("Instalace zastavena.")
        # stručně: jen důležité řádky pipu a nejvýš jeden za 2 s
        if (line.lstrip().startswith(SHOW) and time.monotonic() - last > 2) or line.lstrip().startswith(SHOW_ALWAYS):
            last = time.monotonic()
            log("   " + line[:160])
    p.wait()
    if p.returncode != 0 and required:
        raise LibreError("Instalace LibreTranslate skončila chybou: " + " | ".join(tail)[-500:] +
                         ". Zkontrolujte připojení k internetu a místo na disku (asi 5 GB) a zkuste to znovu.")


def is_local(url: str) -> bool:
    return (urllib.parse.urlsplit(url if "://" in url else "http://" + url).hostname or "") in LOCAL_HOSTS


def _base(url: str) -> str:
    p = urllib.parse.urlsplit(url if "://" in url else "http://" + url)
    return f"{p.scheme}://{p.netloc}"


def is_up(url: str, timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(_base(url) + "/languages", timeout=timeout):
            return True
    except Exception:  # noqa: BLE001
        return False


def server_temp_dir() -> Path:
    """Vlastní dočasná složka serveru, i s jeho pracovní složkou „libretranslate-files-translate“ předem: LibreTranslate
    ji jinak zakládá sám (isdir → mkdir) a při souběhu dvou spuštění nebo v C:\\Windows\\TEMP, do které běžný
    účet nevidí, padal na „FileExistsError: [WinError 183]“."""
    p = app_dir() / "libretranslate-tmp"
    try:
        (p / "libretranslate-files-translate").mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


def log_path() -> Path:
    return app_dir() / LOG_NAME


def _tail(path: Path, start: int, n: int = 3) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(start)
            lines = [x.strip() for x in f.read().decode("utf-8", "replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return " | ".join(lines[-n:])[:400]


def started_by_us() -> bool:
    return _proc is not None and _proc.poll() is None


def ensure_running(url: str, log=None, cancel: threading.Event | None = None, force: bool = False) -> bool:
    """Server na adrese url neodpovídá: zkusí ho spustit. True = teď běží. force = tlačítko (i při vypnutém
    spouštění podle potřeby)."""
    global _proc, _log_file, _started_langs
    if not (enabled() or force) or not is_local(url):
        return False
    base = _base(url)
    with _lock:
        if is_up(base):
            return True
        if not force and time.monotonic() - _failed.get(base, -1e9) < 60 and not started_by_us():
            return False
        exe = find_exe()
        if exe is None:
            _failed[base] = time.monotonic()
            if log:
                log("✗ LibreTranslate není nainstalovaný – Nastavení → Služby a klíče → LibreTranslate → "
                    "⬇ Nainstalovat a spustit.")
            return False
        lp = log_path()
        start = 0
        if not started_by_us():
            if log:
                log(f"▶ LibreTranslate neběží – spouštím ho na pozadí (jazyky {langs()})…")
            port = urllib.parse.urlsplit(base).port or 5000
            try:
                if _log_file is not None:
                    _log_file.close()
                lp.parent.mkdir(parents=True, exist_ok=True)
                if lp.is_file() and lp.stat().st_size > 1_000_000:
                    lp.unlink()
                _log_file = open(lp, "ab")
                start = _log_file.tell()
                _started_langs = langs()
                # vlastní dočasná složka s předem založenou pracovní složkou (viz server_temp_dir – WinError 183)
                tmp = server_temp_dir()
                env = _clean_env({"PYTHONIOENCODING": "utf-8", "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp)})
                _proc = subprocess.Popen([str(exe), "--host", "127.0.0.1", "--port", str(port),
                                          "--load-only", langs()], env=env, stdin=subprocess.DEVNULL,
                                         stdout=_log_file, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
            except OSError as e:
                _failed[base] = time.monotonic()
                if log:
                    log(f"✗ LibreTranslate se nepodařilo spustit ({e}).")
                return False
        t0 = time.monotonic()
        end, said = t0 + START_WAIT, t0
        while time.monotonic() < end:
            if cancel is not None and cancel.is_set():
                return False
            if is_up(base, 1):
                if log:
                    log(f"✓ LibreTranslate běží ({round(time.monotonic() - t0)} s) – {base}")
                return True
            if _proc is not None and _proc.poll() is not None:
                _failed[base] = time.monotonic()
                if log:
                    t = _tail(lp, start)
                    busy = any(w in t.lower() for w in ("address already in use", "only one usage", "10048"))
                    log("✗ LibreTranslate se hned ukončil: " + (
                        f"port {urllib.parse.urlsplit(base).port or 5000} už používá jiný program" if busy
                        else t or "bez výpisu") + f". Výpis: {lp}")
                return False
            if log and time.monotonic() - said >= PROGRESS_EVERY:
                said = time.monotonic()
                log(f"   … LibreTranslate se ještě spouští ({round(said - t0)} s) – napoprvé stahuje jazykové modely")
            time.sleep(0.5)
        _failed[base] = time.monotonic()
        if log:
            log(f"✗ LibreTranslate se do {START_WAIT // 60} min nerozběhl – nechávám ho spouštět dál. Výpis: {lp}")
        return False


def prestart(sect: dict | None) -> bool:
    """Po zapnutí programu (LibreTranslate je zvolený překladač): nainstalovaný server spustí hned na pozadí,
    ať je připravený, než začnete překládat. True = běží."""
    sect = sect or {}
    configure(sect)
    url = sect.get("url") or "http://localhost:5000"
    if not enabled() or not is_local(url) or find_exe() is None:
        return False
    return ensure_running(url)


def needs_restart() -> bool:
    """Server spuštěný programem běží s jinými jazyky, než jsou teď v nastavení."""
    return started_by_us() and _started_langs != langs()


def restart(url: str, log=None, cancel: threading.Event | None = None) -> bool:
    """Nové jazyky: server spuštěný programem ukončí a spustí znovu (chybějící jazyky se stáhnou)."""
    if log:
        log(f"↻ Spouštím LibreTranslate znovu s jazyky {langs()} – nové jazyky se stáhnou…")
    stop()
    time.sleep(1)  # Windows uvolní port
    return ensure_running(url, log, cancel, force=True)


def stop() -> None:
    """Zavření programu: ukončí LibreTranslate, jen pokud ho spustil tento program."""
    global _proc, _log_file
    p, _proc = _proc, None
    f, _log_file = _log_file, None
    try:
        if p is not None and p.poll() is None:
            if sys.platform == "win32":
                _run(["taskkill", "/F", "/T", "/PID", str(p.pid)], timeout=10)
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except Exception:  # noqa: BLE001
                    p.kill()
    finally:
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
