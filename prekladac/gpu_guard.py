"""Hlídač grafické karty: Ollama (AI v počítači) a kreslení Stable Diffusion / FLUX nikdy nepoběží naráz.

Oba potřebují gigabajty grafické paměti (a paměti počítače) – spuštěné spolu se nevejdou a počítač se může
zaseknout. Kreslení proto počká, až Ollama dopíše rozepsanou odpověď, a pak ji požádá, ať model z paměti
uvolní (Ollama ho jinak drží ještě 5 minut). Ollama zase počká, až se dokreslí obrázek – model si pak sama
znovu načte.
"""
from __future__ import annotations

import threading
import time

_COND = threading.Condition()
_STATE = {"owner": None, "depth": 0, "who": None, "next": None}
_WAITING = {"ollama": 0, "sd": 0}


class Busy(Exception):
    pass


def _other(who: str) -> str:
    return "sd" if who == "ollama" else "ollama"


def acquire(who: str, log=None, cancel=None) -> None:
    """Počká, než grafiku uvolní druhý (Ollama ↔ kreslení). who = "ollama" / "sd".

    Stejné vlákno smí vstoupit znovu. Střídají se: když na grafiku čeká druhý, ten, kdo ji právě pustil, ji hned
    znovu nedostane (kreslení mnoha obrázků za sebou Ollamu nepřeskočí)."""
    me = threading.get_ident()
    with _COND:
        if _STATE["owner"] == me:
            _STATE["depth"] += 1
            return
        _WAITING[who] += 1
        try:
            told = False
            while not (_STATE["owner"] is None and _STATE["next"] in (None, who)):
                if not told and log:
                    other = "Ollama dopíše odpověď" if who == "sd" else "se dokreslí obrázek (Stable Diffusion / FLUX)"
                    if _STATE["owner"] is None:
                        other = "na grafické kartě vystřídá druhá úloha"
                    log(f"   ⏳ Grafická karta je obsazená – čekám, až {other}…")
                    told = True
                if cancel is not None and cancel.is_set():
                    raise Busy("Zastaveno.")
                _COND.wait(0.5)
            _STATE.update(owner=me, depth=1, who=who, next=None)
        finally:
            _WAITING[who] -= 1
            if _STATE["next"] == who and not _WAITING[who] and _STATE["owner"] != me:
                _STATE["next"] = None  # čekající to vzdal (Zastavit)
                _COND.notify_all()


def release() -> None:
    with _COND:
        if _STATE["owner"] != threading.get_ident():
            return
        _STATE["depth"] -= 1
        if _STATE["depth"] > 0:
            return
        who = _STATE["who"]
        _STATE.update(owner=None, who=None)
        if who and _WAITING[_other(who)]:
            _STATE["next"] = _other(who)  # na řadě je ten, kdo čeká
        _COND.notify_all()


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

    import ollama_launcher

    url = (url or "http://localhost:11434").rstrip("/")
    with ollama_launcher.no_autostart():  # neběží → není co uvolňovat (a kvůli tomu ji nespouštět)
        return _free_ollama(fe, url, log, timeout)


def _free_ollama(fe, url: str, log, timeout: float) -> list[str]:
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
