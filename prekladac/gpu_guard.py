"""Hlídač grafické karty: Ollama (AI v počítači) a kreslení Stable Diffusion / FLUX nikdy nepoběží naráz.

Oba potřebují gigabajty grafické paměti (a paměti počítače) – spuštěné spolu se nevejdou a počítač se může
zaseknout. Kreslení proto počká, až Ollama dopíše rozepsanou odpověď, a pak ji požádá, ať model z paměti
uvolní (Ollama ho jinak drží ještě 5 minut). Ollama zase počká, až se dokreslí obrázek – model si pak sama
znovu načte.
"""
from __future__ import annotations

import threading
import time

_LOCK = threading.RLock()
_HOLDER = threading.local()


class Busy(Exception):
    pass


def acquire(who: str, log=None, cancel=None) -> None:
    """Počká, než grafiku uvolní druhý (Ollama ↔ kreslení). who = "ollama" / "sd"."""
    if _LOCK.acquire(blocking=False):
        _HOLDER.who = who
        return
    other = "Ollama dopíše odpověď" if who == "sd" else "se dokreslí obrázek (Stable Diffusion / FLUX)"
    if log:
        log(f"   ⏳ Grafická karta je obsazená – čekám, až {other}…")
    while not _LOCK.acquire(timeout=0.5):
        if cancel is not None and cancel.is_set():
            raise Busy("Zastaveno.")
    _HOLDER.who = who


def release() -> None:
    try:
        _LOCK.release()
    except RuntimeError:
        pass


class use:
    """with gpu_guard.use("sd", log, cancel): …"""

    def __init__(self, who: str, log=None, cancel=None):
        self.who, self.log, self.cancel = who, log, cancel

    def __enter__(self):
        acquire(self.who, self.log, self.cancel)
        return self

    def __exit__(self, *exc):
        release()
        return False


def free_ollama(url: str = "", log=None, timeout: float = 5) -> list[str]:
    """Před kreslením: Ollama uvolní všechny načtené modely z grafiky i paměti. Vrátí jejich názvy."""
    import free_engines as fe

    url = (url or "http://localhost:11434").rstrip("/")
    try:
        data = fe.http_json(f"{url}/api/ps", service="Ollama", timeout=timeout, retries=0)
    except Exception:  # noqa: BLE001 – Ollama neběží → není co uvolňovat
        return []
    names = [m.get("name") or m.get("model") for m in (data or {}).get("models") or []]
    names = [n for n in names if n]
    if names and log:
        log(f"   🧹 Uvolňuji grafickou kartu pro kreslení: Ollama odkládá {', '.join(names)}…")
    for name in names:
        try:
            fe.http_json(f"{url}/api/generate", data={"model": name, "keep_alive": 0}, service="Ollama",
                         timeout=30, retries=0)
        except Exception:  # noqa: BLE001
            pass
    if names:
        for _ in range(20):  # model se z paměti uvolňuje ještě chvilku po odpovědi
            try:
                if not (fe.http_json(f"{url}/api/ps", service="Ollama", timeout=timeout, retries=0) or {}).get(
                        "models"):
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(0.5)
    return names
