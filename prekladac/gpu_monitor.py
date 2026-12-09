"""Průběžné využití grafické karty při práci (bez příkazového řádku): Ollama (jako „ollama ps“)
a karta NVIDIA (vytížení a paměť z ovladače, „nvidia-smi“)."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _nvidia_smi() -> str | None:
    exe = shutil.which("nvidia-smi")
    if exe:
        return exe
    if sys.platform == "win32":
        p = Path(r"C:\Windows\System32\nvidia-smi.exe")
        if p.is_file():
            return str(p)
    return None


def parse_nvidia(text: str) -> str:
    """„87, 6144, 8192“ → „karta 87 % · 6,0/8,0 GB“ (první karta)."""
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3 and all(p.replace(".", "").isdigit() for p in parts[:3]):
            util, used, total = float(parts[0]), float(parts[1]) / 1024, float(parts[2]) / 1024
            gb = lambda v: f"{v:.1f}".replace(".", ",")  # noqa: E731
            return f"karta {int(util)} % · {gb(used)}/{gb(total)} GB"
    return ""


def nvidia_usage() -> str:
    exe = _nvidia_smi()
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "--query-gpu=utilization.gpu,memory.used,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                             creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return ""
    return parse_nvidia(out.stdout) if out.returncode == 0 else ""


def ollama_usage() -> str:
    """Modely, které tento program v Ollamě používá: kolik z nich je na grafické kartě."""
    from free_engines import OLLAMA_USED, http_json

    out = []
    for url in {u for u, _m in OLLAMA_USED}:
        try:
            data = http_json(f"{url.rstrip('/')}/api/ps", service="Ollama", timeout=3, retries=0)
        except Exception:  # noqa: BLE001 – jen informace
            continue
        for m in data.get("models") or []:
            if m.get("size"):
                pct = max(0, min(100, round(100 * (m.get("size_vram") or 0) / m["size"])))
                out.append(f"🦙 {m.get('name', '')} {pct} % GPU" + ("" if pct >= 100 else f" / {100 - pct} % CPU"))
    return " · ".join(out)


def status_line() -> str:
    """Řádek pro ukazatel u průběhu: „🦙 aya-expanse:8b 100 % GPU · 🖥 karta 87 % · 6,1/8,0 GB“."""
    parts = [p for p in (ollama_usage(), nvidia_usage()) if p]
    if len(parts) == 2:
        parts[1] = "🖥 " + parts[1]
    elif parts and parts[0].startswith("karta"):
        parts[0] = "🖥 " + parts[0]
    return " · ".join(parts)
