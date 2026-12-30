"""llama.cpp – jazykový model přímo v počítači, bez Ollamy.

Program si sám stáhne llama-server z GitHubu (ggml-org/llama.cpp – sestavení pro grafiku NVIDIA (CUDA),
AMD/Intel (Vulkan) nebo jen procesor) a vybraný model GGUF z Hugging Face. Server spouští skrytě na pozadí,
jen když je potřeba, a po zavření programu ho ukončí. Program s ním mluví přes rozhraní kompatibilní s OpenAI
(/v1/chat/completions) – JSON odpovědi hlídá gramatika serveru podle schématu.

Model drží server v grafické kartě, dokud běží: před kreslením Stable Diffusion / FLUX se proto server ukončí
(stop) a při dalším psaní se zase sám spustí.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

# Seznam vydání, ne jen „latest“: llama.cpp občas označí za poslední vydání bez souborů ke stažení (v1.2.0) a
# sestavení pro Windows jsou v denních vydáních bNNNN (předběžná) – a čerstvé se teprve nahrává.
REPO_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30"
# sestavení pro Windows x64: přípona souboru v release (regulární výraz) + doplňkové knihovny CUDA
VARIANTS = {
    "cuda": ("Grafická karta NVIDIA (CUDA) – nejrychlejší", r"^llama-.*-bin-win-cuda-12\.[\d.]+-x64\.zip$",
             r"^cudart-llama-bin-win-cuda-12\.[\d.]+-x64\.zip$"),
    "vulkan": ("Grafická karta AMD / Intel / NVIDIA (Vulkan)", r"^llama-.*-bin-win-vulkan-x64\.zip$", None),
    "cpu": ("Jen procesor (pomalé)", r"^llama-.*-bin-win-cpu-x64\.zip$", None),
}
HF = "https://huggingface.co/{repo}/resolve/main/{file}"
# doporučené modely: klíč → (název v nabídce, repozitář HF, soubor, velikost GB, popis)
MODELS = {
    "gemma4-12b": ("Gemma 4 12B – novější, i komerčně (7,1 GB)", "unsloth/gemma-4-12b-it-GGUF",
                   "gemma-4-12b-it-Q4_K_M.gguf", 7.1,
                   "Nástupce Gemmy 3 12B (červen 2026), licence Apache 2.0. Do karty s 8 GB se vejde skoro celý, zbytek "
                   "počítá procesor. Potřebuje novější llama.cpp – program ho při stažení modelu aktualizuje sám."),
    "eurollm-9b": ("EuroLLM 9B – evropský, čeština mezi hlavními jazyky (5,6 GB)",
                   "mradermacher/EuroLLM-9B-Instruct-2512-GGUF", "EuroLLM-9B-Instruct-2512.Q4_K_M.gguf", 5.6,
                   "Evropský model učený hlavně na jazycích EU (čeština je mezi 35 oficiálními), licence Apache 2.0. "
                   "Celý se vejde do karty s 8 GB – rychlý a často přirozenější čeština; děj drží o něco slaběji."),
    "gemma3-12b": ("Gemma 3 12B – nejlepší čeština (7,3 GB)", "unsloth/gemma-3-12b-it-GGUF",
                   "gemma-3-12b-it-Q4_K_M.gguf", 7.3,
                   "Nejlepší čeština a děj z modelů, které se vejdou do grafické karty s 8 GB (RTX 3050/3060/4060). "
                   "Zbytek, který se do karty nevejde, počítá procesor."),
    "qwen3-8b": ("Qwen 3 8B – rychlý, dobrý (5,0 GB)", "Qwen/Qwen3-8B-GGUF", "Qwen3-8B-Q4_K_M.gguf", 5.0,
                 "Celý se vejde do grafické karty s 8 GB – rychlý; česky o něco slabší než Gemma 12B."),
    "aya-8b": ("Aya Expanse 8B – dělaný pro mnoho jazyků (5,1 GB)", "bartowski/aya-expanse-8b-GGUF",
               "aya-expanse-8b-Q4_K_M.gguf", 5.1,
               "Vícejazyčný model (i čeština), celý se vejde do karty s 8 GB. Licence jen pro nekomerční použití."),
    "gemma3-4b": ("Gemma 3 4B – malý a nejrychlejší (2,5 GB)", "unsloth/gemma-3-4b-it-GGUF",
                  "gemma-3-4b-it-Q4_K_M.gguf", 2.5,
                  "Vejde se i do karty se 4–6 GB nebo poběží na procesoru; u knih drží děj slaběji."),
}
DEFAULT_MODEL = "gemma3-12b"
CONTEXTS = {"8192": "8 000 tokenů (doporučeno)", "16384": "16 000 tokenů (dlouhé kapitoly, víc paměti)",
            "4096": "4 000 tokenů (nejméně paměti)"}
PORT = 8098
START_WAIT = 240  # s – načtení modelu 7 GB z plotnového disku trvá i minuty
LOG_NAME = "llama-server.txt"
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

SETTINGS = {"model": DEFAULT_MODEL, "variant": "auto", "ctx": "8192", "gguf": "", "threads": "auto"}
_lock = threading.RLock()
_proc: subprocess.Popen | None = None
_running_key: tuple | None = None
_log_file = None


class LlamaError(Exception):
    pass


def configure(sect: dict | None) -> None:
    sect = sect or {}
    for k in SETTINGS:
        if sect.get(k) not in (None, ""):
            SETTINGS[k] = str(sect[k]).strip().strip('"')
        elif k == "gguf":
            SETTINGS[k] = ""


def base_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / "Prekladac" / "llama.cpp"


def models_dir() -> Path:
    return base_dir() / "modely"


def has_nvidia() -> bool:
    try:
        import gpu_monitor

        return bool(gpu_monitor._nvidia_smi())
    except Exception:  # noqa: BLE001
        return False


def variant(setting: str = "") -> str:
    v = setting or SETTINGS.get("variant") or "auto"
    if v in VARIANTS:
        return v
    return "cuda" if has_nvidia() else "vulkan"


def server_exe(var: str = "") -> Path | None:
    d = base_dir() / variant(var)
    if not d.is_dir():
        return None
    for name in ("llama-server.exe", "llama-server"):
        found = sorted(d.rglob(name))
        if found:
            return found[0]
    return None


def model_file(key: str = "", custom: str = "") -> Path:
    custom = (custom if custom is not None else "") or SETTINGS.get("gguf") or ""
    if custom:
        return Path(custom)
    key = key or SETTINGS.get("model") or DEFAULT_MODEL
    if key not in MODELS:
        key = DEFAULT_MODEL
    return models_dir() / MODELS[key][2]


def model_name(key: str = "", custom: str = "") -> str:
    p = model_file(key, custom)
    return p.stem


def status() -> str:
    """Stav pro Nastavení: co je stažené a co chybí."""
    exe, model = server_exe(), model_file()
    parts = [f"llama.cpp ({variant()}): " + ("✓ staženo" if exe else "zatím nestaženo"),
             f"model {model.name}: " + ("✓ stažený" if model.is_file() else "zatím nestažený")]
    return " · ".join(parts)


def ready() -> bool:
    return bool(server_exe()) and model_file().is_file()


# ------------------------------------------------------------------ stažení
def _extract(data: bytes, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "balik.zip"
        z.write_bytes(data)
        with zipfile.ZipFile(z) as zf:
            for m in zf.infolist():  # jen soubory uvnitř cílové složky
                target = (dst / m.filename).resolve()
                if not str(target).startswith(str(dst.resolve())):
                    continue
                zf.extract(m, dst)


def download_server(var: str = "", log=print) -> Path:
    """Stáhne llama-server pro Windows (CUDA asi 200 MB + knihovny CUDA 400 MB, Vulkan / procesor asi 30 MB)."""
    from free_engines import http_request

    var = variant(var)
    _label, pattern, extra = VARIANTS[var]
    try:
        releases = json.loads(http_request(REPO_API, timeout=60, service="llama.cpp", retries=2))
    except Exception as e:  # noqa: BLE001
        raise LlamaError(f"llama.cpp: nepodařilo se zjistit poslední verzi na GitHubu ({e}).") from e
    if isinstance(releases, dict):
        releases = [releases]
    pats = [p for p in (pattern, extra) if p]
    info = next((r for r in releases if not r.get("draft") and
                 all(any(re.match(p, a.get("name", "")) for a in r.get("assets") or []) for p in pats)), None)
    if info is None:
        raise LlamaError("Na GitHubu není sestavení llama.cpp pro Windows (" + var + ") – zkuste to později "
                         "nebo zvolte jiné sestavení.")
    assets = info.get("assets") or []
    d = base_dir() / var
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    for pat in (pattern, extra):
        if not pat:
            continue
        asset = next((a for a in assets if re.match(pat, a.get("name", ""))), None)
        if not asset:
            raise LlamaError("Na GitHubu není sestavení llama.cpp pro Windows (" + var + ") – zkuste to později "
                             "nebo zvolte jiné sestavení.")
        log(f"Stahuji {asset['name']} (asi {asset.get('size', 0) // 1_000_000} MB)…")
        data = http_request(asset["browser_download_url"], timeout=1800, service="llama.cpp", retries=2)
        _extract(data, d)
    exe = server_exe(var)
    if not exe:
        raise LlamaError("V balíčku llama.cpp chybí llama-server.exe.")
    (d / "verze.txt").write_text(info.get("tag_name", ""), encoding="utf-8")
    log(f"  ✓ llama.cpp {info.get('tag_name', '')} je připravený")
    return exe


def download_model(key: str = "", log=print, cancel=None) -> Path:
    import image_ai

    key = key or SETTINGS.get("model") or DEFAULT_MODEL
    label, repo, file, size, _d = MODELS[key]
    dst = models_dir() / file
    if dst.is_file():
        return dst
    log(f"Stahuji model {label} – jednou, {size:.1f} GB (přerušené stahování příště naváže)…")
    try:
        image_ai.download_file(HF.format(repo=repo, file=file), dst, log, cancel, "model " + file)
    except image_ai.ImageError as e:
        raise LlamaError(str(e)) from e
    log("  ✓ model je připravený")
    return dst


# nejstarší sestavení llama.cpp, které model umí (novější model starší llama.cpp nenačte – „unknown architecture“)
MIN_BUILD = {"gemma4-12b": 9496}


def server_build(var: str = "") -> int:
    """Číslo staženého sestavení llama.cpp (z verze.txt, např. „b9496“); 0 = nevíme."""
    try:
        m = re.match(r"b(\d+)", (base_dir() / variant(var) / "verze.txt").read_text(encoding="utf-8").strip())
    except OSError:
        return 0
    return int(m.group(1)) if m else 0


def ensure_installed(log=print, cancel=None) -> tuple[Path, Path]:
    exe = server_exe()
    need = 0 if SETTINGS.get("gguf") else MIN_BUILD.get(SETTINGS.get("model") or DEFAULT_MODEL, 0)
    if exe and need and server_build() < need:
        log(f"Aktualizuji llama.cpp – model {model_name()} potřebuje novější verzi…")
        stop()  # běžící starý server drží soubory – jinak by se nepřepsaly
        exe = None
    exe = exe or download_server("", log)
    model = model_file()
    if not model.is_file():
        if SETTINGS.get("gguf"):
            raise LlamaError(f"Vlastní model GGUF nenalezen: {model}")
        model = download_model("", log, cancel)
    return exe, model


# ------------------------------------------------------------------ server
def url() -> str:
    return f"http://127.0.0.1:{PORT}"


def is_up(timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(url() + "/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 – neběží nebo ještě načítá model (503)
        return False


def thread_count() -> int | None:
    t = SETTINGS.get("threads") or "auto"
    if t == "keep1":
        from free_engines import physical_cores

        return max(1, physical_cores() - 1)
    return int(t) if t.isdigit() else None


def command(exe: Path, model: Path, ctx: int, threads: int | None = None) -> list[str]:
    cmd = [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(PORT), "-c", str(ctx), "-np", "1",
           "--jinja", "--no-webui"]
    if threads:
        cmd += ["-t", str(threads)]
    return cmd


def log_path() -> Path:
    return base_dir() / LOG_NAME


def _tail(n: int = 4) -> str:
    try:
        lines = [x.strip() for x in log_path().read_text("utf-8", "replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return " | ".join(lines[-n:])[:500]


def ensure_running(log=print, cancel=None) -> str:
    """Spustí llama-server s vybraným modelem (co chybí, stáhne). Vrátí adresu API (…/v1)."""
    global _proc, _running_key, _log_file
    with _lock:
        exe, model = ensure_installed(log, cancel)
        ctx = int(SETTINGS.get("ctx") or 8192)
        key = (str(exe), str(model), ctx, thread_count())
        if _proc is not None and _proc.poll() is None and _running_key == key and is_up():
            return url() + "/v1"
        stop()
        log_path().parent.mkdir(parents=True, exist_ok=True)
        _log_file = open(log_path(), "wb")
        log(f"   ▶ Spouštím llama.cpp s modelem {model.name} (načtení do grafické karty chvíli trvá)…")
        try:
            _proc = subprocess.Popen(command(exe, model, ctx, thread_count()), stdout=_log_file,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW,
                                     cwd=str(exe.parent))
        except OSError as e:
            raise LlamaError(f"llama.cpp se nepodařilo spustit: {e}") from e
        _running_key = key
        start, told = time.monotonic(), 0
        while time.monotonic() - start < START_WAIT:
            if cancel is not None and cancel.is_set():
                stop()
                raise LlamaError("Zastaveno.")
            if _proc.poll() is not None:
                tail = _tail()
                stop()
                raise LlamaError("llama.cpp se ukončil hned po spuštění: " + why_failed(tail))
            if is_up():
                log(f"   ✓ llama.cpp běží ({int(time.monotonic() - start)} s)")
                return url() + "/v1"
            if time.monotonic() - start > told + 30:
                told += 30
                log("   … model se ještě načítá")
            time.sleep(1)
        stop()
        raise LlamaError(f"llama.cpp do {START_WAIT} s neodpověděl. Podrobnosti: {log_path()}")


def why_failed(tail: str) -> str:
    low = tail.lower()
    if "out of memory" in low or "failed to allocate" in low or "cudamalloc" in low:
        return ("nedostatek paměti grafické karty – zvolte menší model nebo menší kontext (Nastavení → llama.cpp), "
                "případně zavřete kreslení obrázků")
    if "cuda" in low and ("driver" in low or "no cuda-capable" in low):
        return "ovladač NVIDIA je starý nebo karta nepodporuje CUDA – aktualizujte ovladač, nebo zvolte Vulkan"
    if "address already in use" in low or "bind" in low:
        return f"port {PORT} drží jiný program – ve Správci úloh ukončete „llama-server“"
    if "failed to load model" in low or "gguf" in low:
        return "soubor modelu je poškozený nebo nepodporovaný – smažte ho a stáhněte znovu"
    return tail or "bez výpisu"


def running() -> bool:
    return _proc is not None and _proc.poll() is None


def stop() -> bool:
    """Ukončí llama-server spuštěný programem (uvolní grafickou kartu). True = něco ukončil."""
    global _proc, _running_key, _log_file
    with _lock:
        was = running()
        if _proc is not None:
            try:
                _proc.terminate()
                _proc.wait(10)
            except Exception:  # noqa: BLE001
                try:
                    _proc.kill()
                except OSError:
                    pass
        _proc, _running_key = None, None
        if _log_file is not None:
            try:
                _log_file.close()
            except OSError:
                pass
            _log_file = None
        return was
