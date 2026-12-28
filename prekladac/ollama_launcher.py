"""Ollama podle potřeby: když program Ollamu potřebuje a ta neběží, sám ji spustí skrytě na pozadí
(„ollama serve“, bez okna a bez ikony u hodin) a po zavření programu ji zase ukončí.

Ollamu, kterou spustil uživatel sám (ikona u hodin), program nechá být – ukončí jen tu, kterou spustil on.
Funguje jen pro adresu v tomto počítači (localhost); Ollamu na jiném počítači v síti spustit nejde.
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

# Nastavení → Služby a klíče → Ollama (nastaví app.load_config / save_config / make_engine)
SETTINGS = {"autostart": "on", "exe": ""}
START_WAIT = 90  # kolik sekund počkat, než spuštěná Ollama začne odpovídat (pomalý plotnový disk)
PROGRESS_EVERY = 15  # po kolika sekundách napsat „ještě se spouští…“
LOG_NAME = "ollama-serve.txt"  # výstup Ollamy spuštěné programem (důvod, když se nerozběhne)

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_log_file = None  # otevřený soubor s výstupem _proc
_failed: dict[str, float] = {}  # adresa → kdy se spuštění nepovedlo (ať se to nezkouší při každém dotazu)
last_error = ""  # proč se Ollamu naposledy nepodařilo spustit (ukáže se v chybové hlášce)
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")


_local = threading.local()


class no_autostart:
    """with no_autostart(): … – dotazy, kvůli kterým se Ollama spouštět nemá (uvolnění grafiky před kreslením,
    úklid při zavření programu): když Ollama neběží, není co uvolňovat."""

    def __enter__(self):
        _local.off = getattr(_local, "off", 0) + 1
        return self

    def __exit__(self, *_exc):
        _local.off -= 1
        return False


def configure(sect: dict | None) -> None:
    sect = sect or {}
    SETTINGS["autostart"] = str(sect.get("autostart") or "on")
    SETTINGS["exe"] = str(sect.get("exe") or "").strip().strip('"')
    _failed.clear()


def enabled() -> bool:
    return SETTINGS.get("autostart", "on") != "off"


def candidates() -> list[Path]:
    """Kde Ollama ve Windows bývá: vlastní cesta z nastavení, instalace pro uživatele, Program Files, PATH."""
    out: list[Path] = []
    own = SETTINGS.get("exe") or ""
    if own:
        p = Path(own)
        out.append(p / ("ollama.exe" if sys.platform == "win32" else "ollama") if p.is_dir() else p)
    for env, sub in (("LOCALAPPDATA", r"Programs\Ollama\ollama.exe"), ("ProgramFiles", r"Ollama\ollama.exe"),
                     ("ProgramW6432", r"Ollama\ollama.exe")):
        if os.environ.get(env):
            out.append(Path(os.environ[env]) / sub)
    w = shutil.which("ollama")
    if w:
        out.append(Path(w))
    return out


def find_exe() -> Path | None:
    for p in candidates():
        if p.is_file():
            return p
    return None


def is_local(url: str) -> bool:
    return (urllib.parse.urlsplit(url).hostname or "") in LOCAL_HOSTS


def _base(url: str) -> str:
    p = urllib.parse.urlsplit(url if "://" in url else "http://" + url)
    return f"{p.scheme}://{p.netloc}"


def is_up(url: str, timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(_base(url) + "/api/version", timeout=timeout):
            return True
    except Exception:  # noqa: BLE001 – neběží
        return False


def log_path() -> Path:
    try:
        import components

        d = components.app_dir()
    except Exception:  # noqa: BLE001
        d = Path.home()
    return Path(d) / LOG_NAME


def _tail(path: Path, start: int, n: int = 3) -> str:
    """Posledních n neprázdných řádků výstupu Ollamy od pozice start (jen z tohoto spuštění)."""
    try:
        with open(path, "rb") as f:
            f.seek(start)
            lines = [x.strip() for x in f.read().decode("utf-8", "replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return " | ".join(lines[-n:])[:400]


PORT_BUSY = ("bind", "address already in use", "only one usage of each socket address")


def why_failed(tail: str) -> str:
    """Srozumitelný důvod podle výstupu Ollamy."""
    low = tail.lower()
    if any(w in low for w in PORT_BUSY):
        return ("adresu (port) už drží jiný program – nejspíš zaseknutá Ollama: ve Správci úloh ukončete "
                "všechny procesy „ollama“ a zkuste to znovu")
    return tail or "bez výpisu"


def started_by_us() -> bool:
    return _proc is not None and _proc.poll() is None


def _fail(base: str, why: str) -> bool:
    global last_error
    _failed[base] = time.monotonic()
    last_error = why
    return False


def ensure_running(url: str, log=None, cancel: threading.Event | None = None) -> bool:
    """Ollama na adrese url neodpovídá: zkusí ji spustit. True = teď běží (dotaz se může zopakovat)."""
    global _proc, _log_file, last_error
    if getattr(_local, "off", 0) or not is_local(url):
        return False
    if not enabled():
        last_error = "samo spouštění Ollamy je vypnuté (Nastavení → Služby a klíče → Ollama)"
        return False
    base = _base(url)
    with _lock:
        if is_up(base):
            last_error = ""
            return True
        if time.monotonic() - _failed.get(base, -1e9) < 60 and not started_by_us():
            return False  # (spuštěná Ollama, která se ještě rozbíhá, se čeká dál; last_error zůstává)
        exe = find_exe()
        if exe is None:
            return _fail(base, "program nenašel ollama.exe (hledal v " + ", ".join(str(p) for p in candidates()) + ")")
        lp = log_path()
        start = 0
        if not started_by_us():
            if log:
                log("▶ Ollama neběží – spouštím ji na pozadí…")
            env = dict(os.environ)
            port = urllib.parse.urlsplit(base).port or 11434
            env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
            try:
                if _log_file is not None:
                    _log_file.close()
                lp.parent.mkdir(parents=True, exist_ok=True)
                if lp.is_file() and lp.stat().st_size > 1_000_000:
                    lp.unlink()  # ať soubor neroste donekonečna
                _log_file = open(lp, "ab")
                start = _log_file.tell()
                _proc = subprocess.Popen([str(exe), "serve"], env=env, stdin=subprocess.DEVNULL,
                                         stdout=_log_file, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
            except OSError as e:
                if log:
                    log(f"✗ Ollamu se nepodařilo spustit ({e}).")
                return _fail(base, f"spuštění {exe} selhalo ({e})")
        t0 = time.monotonic()
        end, said = t0 + START_WAIT, t0
        other = False  # port drží jiná Ollama (aplikace u hodin se právě restartuje / aktualizuje) – počkat na ni
        while time.monotonic() < end:
            if cancel is not None and cancel.is_set():
                return False
            if is_up(base, 1):
                if log:
                    log(f"✓ Ollama běží ({round(time.monotonic() - t0)} s).")
                last_error = ""
                return True
            if not other and _proc is not None and _proc.poll() is not None:
                tail = _tail(lp, start)
                if any(w in tail.lower() for w in PORT_BUSY):
                    other = True  # neodpovídá, ale port je obsazený → nejspíš se rozbíhá jiná Ollama
                    if log:
                        log("   … adresu drží jiná Ollama – čekám, až začne odpovídat")
                    continue
                if log:
                    log(f"✗ Ollama se hned ukončila: {why_failed(tail)}")
                return _fail(base, "Ollama se hned ukončila: " + why_failed(tail))
            if log and time.monotonic() - said >= PROGRESS_EVERY:
                said = time.monotonic()
                log(f"   … Ollama se ještě spouští ({round(said - t0)} s) – na pomalém disku to chvíli trvá")
            time.sleep(0.5)
        if other:
            if log:
                log("✗ Ollama se hned ukončila a jiná Ollama, která drží adresu, neodpovídá: " + why_failed("bind"))
            return _fail(base, "adresu drží jiná Ollama, která neodpovídá – " + why_failed("bind"))
        _fail(base, f"Ollama se do {START_WAIT} s nerozběhla (výpis: {lp})")
        if log:
            log(f"✗ Ollama se do {START_WAIT} s nerozběhla – nechávám ji spouštět dál, zkuste to za chvíli "
                f"znovu. Výpis Ollamy: {lp}" + (f" (poslední: {t})" if (t := _tail(lp, start)) else ""))
        return False


def stop() -> None:
    """Zavření programu: ukončí Ollamu, jen pokud ji spustil tento program."""
    global _proc, _log_file
    p, _proc = _proc, None
    f, _log_file = _log_file, None
    try:
        _stop(p)
    finally:
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


def _stop(p) -> None:
    if p is None or p.poll() is not None:
        return
    if sys.platform == "win32":  # „ollama serve“ si spouští pomocné procesy (runner) – ukončit celý strom
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True,
                           creationflags=_NO_WINDOW, timeout=10)
        except Exception:  # noqa: BLE001
            pass
    try:
        if p.poll() is None:
            p.terminate()
            p.wait(5)
    except Exception:  # noqa: BLE001
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass
