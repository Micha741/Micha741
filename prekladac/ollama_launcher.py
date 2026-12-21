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
START_WAIT = 40  # kolik sekund počkat, než spuštěná Ollama začne odpovídat

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_failed: dict[str, float] = {}  # adresa → kdy se spuštění nepovedlo (ať se to nezkouší při každém dotazu)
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


def started_by_us() -> bool:
    return _proc is not None and _proc.poll() is None


def ensure_running(url: str, log=None, cancel: threading.Event | None = None) -> bool:
    """Ollama na adrese url neodpovídá: zkusí ji spustit. True = teď běží (dotaz se může zopakovat)."""
    global _proc
    if not enabled() or not is_local(url) or getattr(_local, "off", 0):
        return False
    base = _base(url)
    with _lock:
        if is_up(base):
            return True
        if time.monotonic() - _failed.get(base, -1e9) < 60:
            return False
        exe = find_exe()
        if exe is None:
            _failed[base] = time.monotonic()
            return False
        if not started_by_us():
            if log:
                log("▶ Ollama neběží – spouštím ji na pozadí…")
            env = dict(os.environ)
            port = urllib.parse.urlsplit(base).port or 11434
            env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
            try:
                _proc = subprocess.Popen([str(exe), "serve"], env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         creationflags=_NO_WINDOW)
            except OSError as e:
                _failed[base] = time.monotonic()
                if log:
                    log(f"✗ Ollamu se nepodařilo spustit ({e}).")
                return False
        end = time.monotonic() + START_WAIT
        while time.monotonic() < end:
            if cancel is not None and cancel.is_set():
                return False
            if is_up(base, 1):
                if log:
                    log("✓ Ollama běží.")
                return True
            if _proc is not None and _proc.poll() is not None:
                break  # hned skončila (např. port obsadil jiný program)
            time.sleep(0.5)
        _failed[base] = time.monotonic()
        if log:
            log("✗ Spuštěná Ollama neodpověděla.")
        return False


def stop() -> None:
    """Zavření programu: ukončí Ollamu, jen pokud ji spustil tento program."""
    global _proc
    p, _proc = _proc, None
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
