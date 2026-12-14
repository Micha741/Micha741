"""Jak dlouho trvalo spuštění programu – zapíše se do %APPDATA%\\Prekladac\\spusteni.txt a ukáže v Nastavení → Info.

Rozdělí čas na „než se program načetl“ (spuštění .exe, antivirus, načtení knihoven) a „okno“ (sestavení oken
programu), ať je vidět, kde se čeká."""
from __future__ import annotations

import sys
import time
from datetime import datetime

KEEP = 10  # tolik posledních spuštění se pamatuje


def process_age() -> float | None:
    """Sekundy od spuštění procesu (Windows); jinde None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        ft = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(k32.GetCurrentProcess(), *[ctypes.byref(f) for f in ft]):
            return None
        created = (ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime  # 100 ns od 1. 1. 1601
        now = wintypes.FILETIME()
        k32.GetSystemTimeAsFileTime(ctypes.byref(now))
        return max(0.0, (((now.dwHighDateTime << 32) | now.dwLowDateTime) - created) / 1e7)
    except Exception:  # noqa: BLE001
        return None


def summary(load: float | None, window: float) -> str:
    total = (load or 0.0) + window
    if load is None:
        return f"okno {window:.1f} s"
    return f"celkem {total:.1f} s (načtení programu {load:.1f} s, okno {window:.1f} s)"


def _path():
    import components

    return components.app_dir() / "spusteni.txt"


def record(load: float | None, window: float) -> str:
    line = f"{datetime.now():%d. %m. %Y %H:%M} – {summary(load, window)}"
    try:
        p = _path()
        old = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
        p.write_text("\n".join((old + [line])[-KEEP:]) + "\n", encoding="utf-8")
    except OSError:
        pass
    return line


def last() -> str:
    try:
        lines = _path().read_text(encoding="utf-8").splitlines()
        return lines[-1] if lines else ""
    except OSError:
        return ""


class Clock:
    """Stopky spuštění: start() na začátku main(), done() po zobrazení okna."""

    def __init__(self):
        self.load = process_age()
        self.t0 = time.monotonic()

    def done(self) -> str:
        return record(self.load, time.monotonic() - self.t0)
