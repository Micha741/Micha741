"""Modely AI v počítači – jeden společný systém pro Ollamu i llama.cpp.

Obě služby mají stejný výběr (rozbalovací seznam: ✓ stažené, ⬇ ke stažení) a stejné okno stahování
(výpis jako příkazový řádek pod tlačítky, po stažení se schová). Nový model = záznam v OllamaEngine.RECOMMENDED nebo
llama_local.MODELS; tady se z nich jen skládá společný seznam.
"""
from __future__ import annotations

import threading
from typing import Callable

SERVICES = ("ollama", "llamacpp")
TITLES = {"ollama": "Ollama", "llamacpp": "llama.cpp"}


def catalog(svc: str) -> list[dict]:
    """Doporučené modely služby: id (co se uloží do Nastavení), title, size (text), note."""
    if svc == "ollama":
        from free_engines import OllamaEngine

        return [{"id": n, "title": n, "size": s, "note": d} for n, s, d in OllamaEngine.RECOMMENDED]
    import llama_local

    return [{"id": k, "title": t, "size": "", "note": tip}  # velikost je už v názvu
            for k, (t, _r, _f, gb, tip) in llama_local.MODELS.items()]


def default(svc: str) -> str:
    if svc == "ollama":
        from free_engines import OllamaEngine

        return OllamaEngine.DEFAULT_MODEL
    import llama_local

    return llama_local.DEFAULT_MODEL


def ollama_url(cfg: dict) -> str:
    return (cfg.get("engines", {}).get("ollama", {}).get("url") or "http://localhost:11434").strip()


def installed(svc: str, cfg: dict) -> list[str] | None:
    """Stažené modely (id). Ollama se ptá serveru (jako „ollama list“) – None = Ollama neběží
    (kvůli seznamu se nespouští; spustí ji až stahování nebo práce)."""
    if svc == "ollama":
        import ollama_launcher
        from free_engines import ollama_models

        try:
            with ollama_launcher.no_autostart():
                return list(ollama_models(ollama_url(cfg)))
        except Exception:  # noqa: BLE001
            return None
    import llama_local

    return [k for k, m in llama_local.MODELS.items() if (llama_local.models_dir() / m[2]).is_file()]


def is_installed(model: str, have: list[str] | set[str]) -> bool:
    return model in have or f"{model}:latest" in have


def entries(svc: str, have: list[str] | None, current: str = "") -> list[dict]:
    """Řádky seznamu: doporučené (✓ / ⬇), pak ostatní stažené (Ollama: i stažené příkazem, např. hf.co/…)
    a nakonec právě nastavený, není-li mezi nimi."""
    have = have or []
    rows = [dict(e, have=is_installed(e["id"], have)) for e in catalog(svc)]
    known = {e["id"] for e in rows}
    for m in have:
        if m not in known and m.removesuffix(":latest") not in known:
            rows.append({"id": m, "title": m, "size": "", "note": "Stažený model.", "have": True})
            known.add(m)
    if current and current not in known and f"{current}:latest" not in known:
        rows.append({"id": current, "title": current, "size": "", "note": "Vlastní model.", "have": False})
    return rows


def label(e: dict) -> str:
    return f"{'✓' if e['have'] else '⬇'} {e['title']}" + (f"  ({e['size']})" if e["size"] and not e["have"] else "")


def download(svc: str, model: str, cfg: dict, log: Callable[[str], None],
             progress: Callable[[float | None], None], cancel: threading.Event) -> None:
    """Stáhne model (llama.cpp i program llama-server, chybí-li nebo je moc starý pro model, a na zkoušku ho
    spustí)."""
    if svc == "ollama":
        from free_engines import ollama_pull

        last = ["", -1]

        def prog(status: str, frac: float | None):
            pct = int(frac * 100) // 10 * 10 if frac is not None else -1
            if status != last[0] or pct != last[1]:  # každý krok jednou, průběh po 10 %
                last[0], last[1] = status, pct
                log(f"   {status}" + (f" ({pct} %)" if pct >= 0 else ""))
            progress(frac)

        log(f"> ollama pull {model}")
        ollama_pull(ollama_url(cfg), model, prog, cancel)
        return
    import llama_local

    sect = dict(cfg.get("engines", {}).get("llamacpp", {}), model=model, gguf="")
    llama_local.configure(sect)
    log(f"> llama.cpp: {llama_local.MODELS[model][0] if model in llama_local.MODELS else model}")
    progress(None)
    llama_local.ensure_running(log, cancel)  # stáhne, co chybí, a na zkoušku spustí (jako dřív)
