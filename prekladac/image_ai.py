"""Obrázky kreslené AI pro obrázkový film (a později komiks).

Tři cesty:
  • Stable Diffusion v počítači s grafickou kartou (stable-diffusion.cpp, sestavení Vulkan – NVIDIA, AMD i Intel),
  • Stable Diffusion jen na procesoru (sestavení CPU – pro slabší počítač bez grafiky, pomalejší),
  • Google Gemini v cloudu (stačí klíč Gemini, počítač nic nepočítá).
Program stable-diffusion.cpp (sd-cli.exe) a model SD-Turbo se stáhnou při prvním použití.

Popis obrázku (prompt) k textu scény napíše AI (Claude, Gemini, OpenAI-kompatibilní, Ollama) – pro Stable
Diffusion anglicky; Gemini kreslí rovnou podle českého textu scény.
"""
from __future__ import annotations

import base64
import io
import json
import os
import random
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ENGINES = {  # klíč: (text v nabídce, nápověda)
    "sd-gpu": ("Stable Diffusion – grafická karta (zdarma)",
               "Kreslí ve vašem počítači na grafické kartě (NVIDIA, AMD i Intel přes Vulkan). Zdarma, bez internetu."),
    "sd-cpu": ("Stable Diffusion – jen procesor (zdarma, pomalé)",
               "Pro počítač bez grafické karty: kreslí procesorem, jeden obrázek trvá asi 1–5 minut. Zdarma."),
    "gemini": ("Google Gemini – v cloudu (pro slabší PC)",
               "Kreslí Google na svých serverech, počítač nic nepočítá. Potřebuje klíč Gemini (Nastavení → Služby "
               "a klíče); obrázky se u Google mohou platit podle jeho ceníku."),
}
STYLES = {  # český název: anglický popis stylu pro Stable Diffusion
    "Knižní ilustrace": "detailed storybook illustration, soft warm colors, painterly",
    "Komiks": "comic book art, bold ink outlines, flat vivid colors, dynamic composition",
    "Akvarel": "watercolor painting, soft edges, paper texture",
    "Realistické": "cinematic film still, realistic, natural lighting, detailed",
    "Anime": "anime style illustration, clean lines, vibrant colors",
    "Kresba tužkou": "pencil sketch, graphite drawing, cross-hatching",
}
SAFE_NEGATIVE = "nsfw, nude"  # kniha pro všechny; u dětí a mladistvých vždy
NEGATIVE = "text, letters, watermark, signature, blurry, deformed, extra fingers, extra limbs, ugly, low quality"

SD_REPO_API = "https://api.github.com/repos/leejet/stable-diffusion.cpp/releases?per_page=20"  # i když „latest“ nemá soubory
SD_ASSET = {"sd-gpu": "-bin-win-vulkan-x64.zip", "sd-cpu": "-bin-win-cpu-x64.zip"}
MODEL_URL = "https://huggingface.co/stabilityai/sd-turbo/resolve/main/sd_turbo.safetensors"
MODEL_NAME = "sd_turbo.safetensors"
SD_SIZE = (768, 448)  # 16:9 zaokrouhleno na násobky 64 (model se učil na 512×512)
GEMINI_IMAGE_MODEL = "gemini-2.5-flash-image"
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class ImageError(Exception):
    def __init__(self, msg: str = "", daily: bool = False):
        super().__init__(msg)
        self.daily = daily  # vyčerpaný denní limit Gemini – nabídnout náhradu (Copilot, Stable Diffusion)


DAILY_ADVICE = ("Náhrada zdarma i pro slabší počítač: „Microsoft Copilot – v prohlížeči“ (stačí účet Microsoft, "
                "obrázek pak vrátíte tlačítkem 📋 Vložit ze schránky), nebo „Stable Diffusion – jen procesor“ "
                "(kreslí v počítači bez grafické karty, obrázek asi 1–5 minut). Gemini půjde zase po obnovení limitu.")


def _gemini_daily_fallback(url: str, body: dict, key: str, model: str, err, log) -> tuple[dict, str]:
    """Denní limit vyčerpaný: každý kreslicí model Gemini má vlastní limit – zkusí ostatní; jinak rada s náhradou."""
    from free_engines import EngineError, RateLimited, http_json

    try:
        others = [m for m in _gemini_models(key) if m != model][:4]
    except EngineError:
        others = []
    for other in others:
        if log:
            log(f"   Gemini {model}: denní limit vyčerpaný – zkouším {other}…")
        try:
            data = http_json(url.replace(f"/models/{model}:", f"/models/{other}:"), data=body,
                             headers={"x-goog-api-key": key}, service="Gemini", timeout=300, retries=1, backoff=(10,))
        except RateLimited:
            continue
        except EngineError as e:
            if "HTTP 404" in str(e) or "HTTP 400" in str(e) or "HTTP 403" in str(e):
                continue
            raise ImageError(str(e)) from e
        return data, other
    raise ImageError(f"{err}\n\n{DAILY_ADVICE}", daily=True) from err


# ------------------------------------------------------------------ Stable Diffusion (stable-diffusion.cpp)
def sd_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / "Prekladac" / "stable-diffusion"


def sd_exe(engine: str) -> Path | None:
    d = sd_dir() / engine
    if not d.is_dir():
        return None
    for name in ("sd-cli.exe", "sd.exe", "sd-cli", "sd"):
        found = sorted(d.rglob(name))
        if found:
            return found[0]
    return None


def model_path(cfg: dict | None = None) -> Path:
    own = (cfg or {}).get("sd_model")
    if own in EXTRA_MODELS:
        return extra_parts(own)["model"]
    if own == FLUX_KEY:
        return flux_dir() / FLUX_FILES["model"][0]
    if own == KONTEXT_KEY:
        return flux_dir() / KONTEXT_FILE[0]
    return Path(own) if own else sd_dir() / "models" / MODEL_NAME


# FLUX.1 schnell (Black Forest Labs, licence Apache 2.0): kvalitnější obrázky, lépe drží popis i postavy, ale
# potřebuje čtyři soubory (asi 12 GB ke stažení) a kreslí pomaleji. Model se vejde do grafické karty s 8 GB,
# textový kodér T5 počítá procesor (paměť počítače asi 6 GB).
FLUX_KEY = "flux-schnell"
FLUX_FILES = {  # role → (soubor, adresa nebo n-tice záložních adres, popis)
    "model": ("flux1-schnell-q4_0.gguf",
              "https://huggingface.co/leejet/FLUX.1-schnell-gguf/resolve/main/flux1-schnell-q4_0.gguf",
              "model FLUX.1 schnell (asi 6,8 GB)"),
    # originál u Black Forest Labs je za přihlášením (HTTP 401) – stejný soubor bez přihlášení z kopií
    "vae": ("ae.safetensors",
            ("https://huggingface.co/second-state/FLUX.1-schnell-GGUF/resolve/main/ae.safetensors",
             "https://huggingface.co/Comfy-Org/Lumina_Image_2.0_Repackaged/resolve/main/split_files/vae/ae.safetensors",
             "https://huggingface.co/black-forest-labs/FLUX.1-schnell/resolve/main/ae.safetensors"),
            "dekodér obrázku FLUX (asi 0,3 GB)"),
    "clip_l": ("clip_l.safetensors",
               "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors",
               "textový kodér CLIP-L (asi 0,2 GB)"),
    "t5xxl": ("t5xxl_fp8_e4m3fn.safetensors",
              "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp8_e4m3fn.safetensors",
              "textový kodér T5-XXL (asi 4,9 GB)"),
}
FLUX_SIZE = (896, 512)
# FLUX.1 Kontext dev (Black Forest Labs, licence FLUX.1 [dev] Non-Commercial): kreslí podle referenčního obrázku –
# 🖼 karty postav a míst; kodéry a dekodér sdílí s FLUX.1 schnell, stáhne se jen model
KONTEXT_KEY = "flux-kontext"
KONTEXT_FILE = ("flux1-kontext-dev-Q4_K_M.gguf",
                "https://huggingface.co/QuantStack/FLUX.1-Kontext-dev-GGUF/resolve/main/flux1-kontext-dev-Q4_K_M.gguf",
                "model FLUX.1 Kontext dev (asi 6,9 GB)")
KONTEXT_STEPS = 20
# úsporný textový kodér (GGUF Q4_0, asi 2,8 GB místo 4,9 GB v paměti počítače) – pro počítače s méně než 16 GB
# paměti, kde se plný kodér spolu s Windows nevejde a počítač se zasekne
FLUX_T5_LITE = ("t5xxl-Q4_0.gguf",
                ("https://huggingface.co/second-state/FLUX.1-schnell-GGUF/resolve/main/t5xxl-Q4_0.gguf",),
                "úsporný textový kodér T5-XXL (asi 2,8 GB)")

# ------------------------------------------------------------------ další modely (textový kodér Qwen3)
HF = "https://huggingface.co/"
# Každý model je JEDEN záznam: nabídky, stahování, kontrola paměti i kreslení se řídí jen tímto slovníkem –
# kdyby bylo potřeba model z programu odebrat (licence, vydání), stačí smazat jeho záznam (a řádek v nápovědě).
# Do instalátoru se nebalí: soubory se stáhnou až při prvním použití, licenci přijímá každý uživatel sám.
# textové kodéry podle návodu stable-diffusion.cpp (docs/models/z_image.md, flux2.md); licence Apache 2.0
QWEN3_4B_INSTRUCT = ("Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
                     HF + "unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
                     "textový kodér Qwen3 4B Instruct (asi 2,5 GB)")
QWEN3_4B = ("Qwen3-4B-Q4_K_M.gguf", HF + "unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf",
            "textový kodér Qwen3 4B (asi 2,5 GB)")
EXTRA_MODELS = {
    "z-image-turbo": {
        "name": "Z-Image-Turbo",
        "label": "Z-Image-Turbo (obálky a ilustrace, rychlý; licence Apache 2.0)",
        "menu": "🌟 Z-Image-Turbo – obálky a ilustrace, rychlý (asi 7 GB, i komerčně)",
        "tip": "Model Z-Image-Turbo (Alibaba Tongyi, 6 mld. parametrů): kvalitní obrázky za 8 kroků, vejde se do "
               "grafiky s 8 GB. Licence Apache 2.0 – obrázky smíte použít i komerčně (prodej knih). Kreslí podle "
               "popisu, karty postav nepoužívá.",
        "license": "Apache 2.0 – i komerční použití obrázků",
        "files": {"model": ("z_image_turbo-Q4_K.gguf", HF + "leejet/Z-Image-Turbo-GGUF/resolve/main/z_image_turbo-Q4_K.gguf",
                            "model Z-Image-Turbo (asi 3,9 GB)"),
                  "llm": QWEN3_4B_INSTRUCT,
                  "vae": (FLUX_FILES["vae"][0], FLUX_FILES["vae"][1] + (
                      HF + "Comfy-Org/Z-Image-Turbo/resolve/main/split_files/vae/ae.safetensors",), FLUX_FILES["vae"][2])},  # stejný dekodér jako FLUX.1 – je-li stažený, použije se
        "args": ["--cfg-scale", "1.0", "--steps", "8"],
        "refs": False,
        "vram": 6.0,  # GB grafiky na model, kodér a výpočet (méně → části se přelijí do paměti počítače)
        "ram": 5.0,   # GB volné paměti počítače
    },
    "flux2-klein-4b": {
        "name": "FLUX.2 klein 4B",
        "label": "FLUX.2 klein 4B (kreslí podle karet postav a míst; licence Apache 2.0)",
        "menu": "🖼 FLUX.2 klein 4B – kreslí podle karet postav a míst (asi 7 GB, i komerčně)",
        "tip": "Model FLUX.2 klein 4B (Black Forest Labs): kreslí podle 🖼 karet postav a míst (každá karta zvlášť) "
               "a umí ✏ upravit hotovou kartu; 4 kroky, rychlý. Licence Apache 2.0 – obrázky smíte použít i "
               "komerčně (na rozdíl od FLUX.1 Kontext). Text v obrázku kreslí hůř.",
        "license": "Apache 2.0 – i komerční použití obrázků",
        "files": {"model": ("flux-2-klein-4b-Q8_0.gguf", HF + "leejet/FLUX.2-klein-4B-GGUF/resolve/main/flux-2-klein-4b-Q8_0.gguf",
                            "model FLUX.2 klein 4B (asi 4,3 GB)"),
                  "llm": QWEN3_4B,
                  "vae": ("flux2-vae.safetensors",
                          HF + "Comfy-Org/Flux-2-Klein-4B/resolve/main/split_files/vae/flux2-vae.safetensors",
                          "dekodér obrázku FLUX.2 (asi 0,3 GB)")},
        "args": ["--cfg-scale", "1.0", "--steps", "4"],
        "refs": True,
        "vram": 6.0,
        "ram": 5.0,
    },
}


def extra_key(cfg_or_path) -> str | None:
    """Klíč modelu z EXTRA_MODELS: z nastavení (sd_model) nebo podle názvu souboru modelu."""
    if isinstance(cfg_or_path, Path):
        return next((k for k, m in EXTRA_MODELS.items() if m["files"]["model"][0] == cfg_or_path.name), None)
    key = (cfg_or_path or {}).get("sd_model")
    return key if key in EXTRA_MODELS else None


def extra_dir() -> Path:
    return sd_dir() / "models" / "extra"  # sdílená složka: stejný kodér Qwen3 se stáhne jen jednou


def extra_parts(key: str) -> dict[str, Path]:
    """Soubory modelu (model, llm, vae) – dekodér FLUX.1 se vezme i ze složky FLUX, když už je stažený."""
    out = {}
    for role, (name, _url, _what) in EXTRA_MODELS[key]["files"].items():
        p = extra_dir() / name
        if not p.is_file() and (flux_dir() / name).is_file():
            p = flux_dir() / name
        out[role] = p
    return out


def extra_download_gb(key: str) -> float:
    """Kolik zbývá stáhnout (GB, podle popisů souborů)."""
    total = 0.0
    for role, (name, _u, what) in EXTRA_MODELS[key]["files"].items():
        if not extra_parts(key)[role].is_file():
            m = re.search(r"asi ([\d,]+) GB", what)
            total += float(m.group(1).replace(",", ".")) if m else 0
    return total


def ram_gb() -> float | None:
    """Velikost paměti počítače v GB (None = nejde zjistit)."""
    return _ram()[0]


def ram_free_gb() -> float | None:
    """Kolik paměti počítače je právě volné (GB)."""
    return _ram()[1]


def _ram() -> tuple[float | None, float | None]:
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                return ms.ullTotalPhys / 2**30, ms.ullAvailPhys / 2**30
            return None, None
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
        free = None
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    free = int(line.split()[1]) / 2**20
        except (OSError, ValueError, IndexError):
            pass
        return total, free
    except (OSError, ValueError, AttributeError):
        return None, None


def vram_gb() -> tuple[float | None, float | None]:
    """(celkem, volno) paměti grafické karty v GB – zatím jen NVIDIA (nvidia-smi); jinak (None, None)."""
    import gpu_monitor

    exe = gpu_monitor._nvidia_smi()
    if not exe:
        return None, None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5, creationflags=_NO_WINDOW)
        total, used = (float(x) / 1024 for x in out.stdout.strip().splitlines()[0].split(",")[:2])
        return total, total - used
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None, None


FLUX_VRAM = 7.0           # GB volné grafické paměti pro model FLUX (6,8 GB) a výpočet
FLUX_RAM_EXTRA = 1.5      # GB paměti počítače navíc k textovému kodéru (program, obrázek, CLIP)


def flux_fits(cfg: dict | None, engine: str) -> tuple[bool, str]:
    """Vejde se teď FLUX (nebo model z EXTRA_MODELS) do paměti? (ano/ne, důvod). Co nejde zjistit, je v pořádku."""
    key = extra_key(cfg)
    name = EXTRA_MODELS[key]["name"] if key else "FLUX"
    if key:  # kodér a model se střídají v grafice (--offload-to-cpu), v paměti počítače čekají oba
        need_ram, need_vram = EXTRA_MODELS[key]["ram"] + (6 if engine == "sd-cpu" else 0), EXTRA_MODELS[key]["vram"]
    else:
        need_ram = (2.8 if flux_lite(cfg) else 4.9) + FLUX_RAM_EXTRA + (6.8 if engine == "sd-cpu" else 0)
        need_vram = FLUX_VRAM
    free_ram = ram_free_gb()
    gb = lambda v: f"{v:.1f}".replace(".", ",")  # noqa: E731
    if free_ram is not None and free_ram < need_ram:
        return False, f"na {name} teď nestačí paměť počítače (volno {gb(free_ram)} GB, potřeba asi {gb(need_ram)} GB)"
    if engine == "sd-gpu":
        total, free = vram_gb()
        if total is not None and total < need_vram + 0.5:
            return False, f"grafická karta má jen {gb(total)} GB paměti ({name} potřebuje asi {gb(need_vram)} GB)"
        if free is not None and free < need_vram:
            return False, (f"v grafické kartě je teď volno jen {gb(free)} GB ({name} potřebuje asi {gb(need_vram)} GB)"
                           " – grafiku používá jiný program")
    return True, ""


def flux_lite(cfg: dict | None = None) -> bool:
    """Úsporný FLUX (menší textový kodér): podle Nastavení, jinak sám u počítače s méně než 16 GB paměti."""
    if cfg and "flux_lite" in cfg:
        return bool(cfg["flux_lite"])
    ram = ram_gb()
    return ram is not None and ram < 15


def flux_files(cfg: dict | None = None) -> dict:
    files = dict(FLUX_FILES)
    if (cfg or {}).get("sd_model") == KONTEXT_KEY:
        files["model"] = KONTEXT_FILE
    if flux_lite(cfg):
        files["t5xxl"] = FLUX_T5_LITE
    return files


def flux_dir() -> Path:
    return sd_dir() / "models" / "flux"


def is_flux(path: Path) -> bool:
    """Model FLUX.1 (vestavěný FLUX.1 schnell / Kontext nebo vlastní soubor s „flux“ v názvu) – kodéry CLIP + T5.
    FLUX.2 klein z EXTRA_MODELS sem nepatří (má kodér Qwen3)."""
    return "flux" in path.name.lower() and extra_key(path) is None


def flux_parts(model: Path, cfg: dict | None = None) -> dict[str, Path]:
    """Soubory k modelu FLUX: kodéry a dekodér vedle vlastního modelu, jinak ze složky stažených souborů FLUX."""
    out = {}
    for role, (name, _url, _what) in flux_files(cfg).items():
        if role == "model":
            continue
        own = model.parent / name
        out[role] = own if own.is_file() else flux_dir() / name
    return out


def model_ready(cfg: dict | None = None) -> bool:
    """Je model (u FLUX i všechny jeho soubory) stažený?"""
    key = extra_key(cfg)
    if key:
        return all(p.is_file() for p in extra_parts(key).values())
    m = model_path(cfg)
    if not m.is_file():
        return False
    return all(p.is_file() for p in flux_parts(m, cfg).values()) if is_flux(m) else True


def is_turbo(path: Path) -> bool:
    return "turbo" in path.name.lower()


def is_xl(path: Path) -> bool:
    """Model SDXL (učil se na 1024×1024) – kreslí větší obrázek, jinak vychází rozmazaně a mimo."""
    return "xl" in path.name.lower()


SD_SIZE_XL = (1024, 576)


def machine_note(cfg: dict | None = None) -> str:
    """Pro Nastavení: paměť počítače a grafiky a co to znamená pro FLUX."""
    ram, (vram, _free) = ram_gb(), vram_gb()
    gb = lambda v: f"{v:.0f}"  # noqa: E731
    parts = ([f"paměť {gb(ram)} GB"] if ram else []) + ([f"grafika {gb(vram)} GB"] if vram else [])
    if not parts:
        return ""
    note = "Tento počítač: " + ", ".join(parts)
    if (vram is not None and vram < FLUX_VRAM + 0.5) or (ram is not None and ram < 10):
        note += " – na FLUX je málo, kreslit bude sd-turbo (FLUX by počítač zasekl)."
    elif ram is not None and ram < 15:
        note += " – FLUX poběží úsporně; když zrovna nebude stačit paměť, obrázek nakreslí sd-turbo."
    return note


def model_label(cfg: dict | None = None) -> str:
    own = (cfg or {}).get("sd_model")
    if own == FLUX_KEY:
        return "FLUX.1 schnell (kvalitnější, pomalejší)"
    if own == KONTEXT_KEY:
        return "FLUX.1 Kontext (kreslí podle karet postav a míst, nekomerční licence)"
    if own in EXTRA_MODELS:
        return EXTRA_MODELS[own]["label"]
    return Path(own).name if own else "sd-turbo (výchozí, rychlý)"


def sd_status(cfg: dict | None = None) -> str:
    """Stav pro Nastavení → Součásti: co je stažené (program pro grafickou kartu / procesor, model)."""
    progs = []
    for eng, name in (("sd-gpu", "grafická karta"), ("sd-cpu", "jen procesor")):
        if sd_exe(eng):
            try:
                ver = (sd_dir() / eng / "verze.txt").read_text(encoding="utf-8").strip()
            except OSError:
                ver = ""
            progs.append(f"{name} ✓" + (f" ({ver})" if ver else ""))
        else:
            progs.append(f"{name} – nestaženo")
    m = model_path(cfg)
    key = extra_key(cfg)
    if key:
        files = list(extra_parts(key).values())
        have = [f for f in files if f.is_file()]
        size = f"{sum(f.stat().st_size for f in have) / 1e9:.1f}".replace(".", ",")
        left = f"{extra_download_gb(key):.0f}"
        model = (f"{model_label(cfg)} ✓ ({size} GB)" if len(have) == len(files) else
                 f"{model_label(cfg)} – staženo {len(have)} ze {len(files)} souborů (zbývá asi {left} GB, "
                 "stáhne se jednou)")
    elif is_flux(m):
        files = [m] + list(flux_parts(m, cfg).values())
        have = [f for f in files if f.is_file()]
        size = f"{sum(f.stat().st_size for f in have) / 1e9:.1f}".replace(".", ",")
        lite = flux_lite(cfg)
        model = (f"{model_label(cfg)} ✓ ({size} GB)" if len(have) == len(files) else
                 f"{model_label(cfg)} – staženo {len(have)} ze {len(files)} souborů (asi {10 if lite else 12} GB, "
                 "stáhne se jednou)") + (" · úsporný textový kodér" if lite else "")
    elif m.is_file():
        size = f"{m.stat().st_size / 1e9:.1f}".replace(".", ",")
        model = f"{model_label(cfg)} ✓ ({size} GB)"
    elif (cfg or {}).get("sd_model") and (cfg or {}).get("sd_model") not in (FLUX_KEY, KONTEXT_KEY):
        model = f"{model_label(cfg)} – soubor nenalezen"
    else:
        model = f"{model_label(cfg)} – nestažený (několik GB, stáhne se jednou)"
    return "Program: " + " · ".join(progs) + "\nModel: " + model


def _urlopen(req, timeout):
    from free_engines import _is_cert_error, ssl_contexts

    last = None
    for ctx in ssl_contexts():
        try:
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except urllib.error.URLError as e:
            if not _is_cert_error(e):
                raise
            last = e
    raise last or ssl.SSLError("certifikát")


def download_file(url: str, dst: Path, log=print, cancel=None, what: str = "soubor") -> Path:
    """Stáhne velký soubor po kouscích přímo na disk; přerušené stahování příště pokračuje (.part)."""
    from free_engines import USER_AGENT

    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": USER_AGENT}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        resp = _urlopen(urllib.request.Request(url, headers=headers), 120)
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:  # už je celý
            part.replace(dst)
            return dst
        if e.code in (401, 403):
            raise ImageError(f"{what}: server stažení odmítl (HTTP {e.code}).") from e
        raise ImageError(f"{what}: chyba při stahování (HTTP {e.code}).") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise ImageError(f"{what}: nepodařilo se stáhnout ({getattr(e, 'reason', e)}). Zkontrolujte internet.") from e
    with resp:
        if have and resp.status != 206:  # server neumí pokračovat → znovu od začátku
            have = 0
        total = int(resp.headers.get("Content-Length") or 0) + have
        done, step = have, 0
        with open(part, "ab" if have else "wb") as f:
            while True:
                if cancel is not None and cancel.is_set():
                    raise ImageError("Zastaveno – stahování příště naváže.")
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total and done * 20 // total > step:
                    step = done * 20 // total
                    log(f"   {what}: {done / 1e9:.2f} z {total / 1e9:.2f} GB ({done * 100 // total} %)")
    if total and done < total:
        raise ImageError(f"{what}: stahování se přerušilo – zkuste to znovu, naváže se.")
    part.replace(dst)
    return dst


def download_sd(engine: str, log=print) -> Path:
    """Stáhne program stable-diffusion.cpp pro Windows (sestavení Vulkan nebo CPU, asi 20–30 MB)."""
    from free_engines import http_request

    releases = json.loads(http_request(SD_REPO_API, timeout=60, service="Stable Diffusion", retries=2))
    if isinstance(releases, dict):
        releases = [releases]
    info, asset = next(((r, a) for r in releases if not r.get("draft") for a in r.get("assets") or []
                        if a.get("name", "").endswith(SD_ASSET[engine])), ({}, None))
    if not asset:
        raise ImageError("Na GitHubu není sestavení Stable Diffusion pro Windows – zkuste to později.")
    log(f"Stahuji program Stable Diffusion ({asset['name']}, asi {asset.get('size', 0) // 1_000_000} MB)…")
    data = http_request(asset["browser_download_url"], timeout=1200, service="Stable Diffusion", retries=2)
    d = sd_dir() / engine
    d.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "sd.zip"
        z.write_bytes(data)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(d)
    exe = sd_exe(engine)
    if not exe:
        raise ImageError("V balíčku Stable Diffusion chybí sd-cli.exe.")
    (d / "verze.txt").write_text(info.get("tag_name", ""), encoding="utf-8")
    log("  ✓ program Stable Diffusion je připravený")
    return exe


def _download_any(url, dst: Path, name: str, what: str, log, cancel):
    """Stáhne soubor z první fungující adresy (url = adresa nebo n-tice záložních kopií)."""
    log(f"Stahuji {what} – jednou, může to trvat i dlouho…")
    urls = (url,) if isinstance(url, str) else tuple(url)
    for k, u in enumerate(urls):
        try:
            download_file(u, dst, log, cancel, what)
            return
        except ImageError as e:
            if "Zastaveno" in str(e):
                raise
            if k + 1 < len(urls):  # další kopie souboru
                log(f"  ⚠ {e} – zkouším jiný zdroj…")
                continue
            raise ImageError(f"{e} Soubor {name} můžete stáhnout i ručně z {urls[0]} a dát ho do složky "
                             f"{dst.parent}.") from e


EXTRA_SINCE = 1769904000  # 1. 2. 2026: stable-diffusion.cpp umí Z-Image (12/2025) i FLUX.2 klein (18. 1. 2026)


def sd_too_old(engine: str) -> bool:
    """Stažený program Stable Diffusion je starší, než podpora nových modelů (podle data stažení)."""
    exe = sd_exe(engine)
    try:
        return exe is None or exe.stat().st_mtime < EXTRA_SINCE
    except OSError:
        return True


def ensure_sd(engine: str, cfg: dict | None, log=print, cancel=None) -> tuple[Path, Path]:
    """(sd-cli.exe, model) – co chybí, stáhne."""
    exe = sd_exe(engine) or download_sd(engine, log)
    model = model_path(cfg)
    key = extra_key(cfg)
    if key:
        if sd_too_old(engine):  # starší program Stable Diffusion nový model nezná
            log(f"Aktualizuji program Stable Diffusion – {EXTRA_MODELS[key]['name']} potřebuje novější verzi…")
            exe = download_sd(engine, log)
        parts = extra_parts(key)
        for role, (name, url, what) in EXTRA_MODELS[key]["files"].items():
            if not parts[role].is_file():
                _download_any(url, extra_dir() / name, name, what, log, cancel)
        log(f"  ✓ {EXTRA_MODELS[key]['name']} je připravený")
        return exe, extra_parts(key)["model"]
    if is_flux(model):
        builtin = (cfg or {}).get("sd_model") in (FLUX_KEY, KONTEXT_KEY)
        for role, (name, url, what) in flux_files(cfg).items():
            dst = model if role == "model" else flux_parts(model, cfg)[role]
            if dst.is_file():
                continue
            if role == "model" and not builtin:
                raise ImageError(f"Vlastní model nenalezen: {model}")
            _download_any(url, dst, name, what, log, cancel)
        log("  ✓ FLUX je připravený")
        return exe, model
    if not model.is_file():
        if (cfg or {}).get("sd_model"):
            raise ImageError(f"Vlastní model nenalezen: {model}")
        log("Stahuji model SD-Turbo (jednou, několik GB – může to trvat i hodinu)…")
        download_file(MODEL_URL, model, log, cancel, "model SD-Turbo")
        log("  ✓ model je připravený")
    return exe, model


def sd_command(exe: Path, model: Path, prompt: str, out: Path, engine: str, seed: int,
               size: tuple[int, int] | None = None, cfg: dict | None = None) -> list[str]:
    key = extra_key(model)
    if key:
        m = EXTRA_MODELS[key]
        parts = extra_parts(key)
        size = size or (FLUX_SIZE[::-1] if (cfg or {}).get("portrait") else FLUX_SIZE)
        cmd = [str(exe), "--diffusion-model", str(model), "--vae", str(parts["vae"]), "--llm", str(parts["llm"]),
               "-p", prompt, "-W", str(size[0]), "-H", str(size[1]), *m["args"], "--sampling-method", "euler",
               "--offload-to-cpu", "--vae-tiling", "-s", str(seed), "-o", str(out)]
        for ref in (cfg or {}).get("ref_paths") or []:  # 🖼 karty postav a míst – každá zvlášť
            cmd += ["-r", str(ref)]
        if engine == "sd-cpu":
            cmd += ["-t", str(max(1, (os.cpu_count() or 2) - 1))]
        return cmd
    if is_flux(model):
        parts = flux_parts(model, cfg)
        size = size or (FLUX_SIZE[::-1] if (cfg or {}).get("portrait") else FLUX_SIZE)
        dev = "dev" in model.name.lower()  # FLUX.1 dev / Kontext potřebuje víc kroků než schnell
        steps = KONTEXT_STEPS if is_kontext(model) else 20 if dev else 4
        cmd = [str(exe), "--diffusion-model", str(model), "--vae", str(parts["vae"]), "--clip_l",
               str(parts["clip_l"]), "--t5xxl", str(parts["t5xxl"]), "-p", prompt, "-W", str(size[0]),
               "-H", str(size[1]), "--steps", str(steps), "--cfg-scale", "1.0", "--sampling-method",
               "euler", "--clip-on-cpu", "--vae-tiling", "-s", str(seed), "-o", str(out)]
        if is_kontext(model) and (cfg or {}).get("ref_path"):
            cmd += ["-r", str(cfg["ref_path"])]  # 🖼 karty postav a míst (jeden obrázek vedle sebe)
        if engine == "sd-cpu":
            cmd += ["-t", str(max(1, (os.cpu_count() or 2) - 1))]
        return cmd
    turbo = is_turbo(model)
    size = size or (SD_SIZE_XL if is_xl(model) and not turbo else SD_SIZE)
    if (cfg or {}).get("portrait") and size[0] > size[1]:  # obálka knihy na výšku
        size = size[::-1]
    cmd = [str(exe), "-m", str(model), "-p", prompt, "-n", (cfg or {}).get("sd_negative") or f"{SAFE_NEGATIVE}, {NEGATIVE}", "-W", str(size[0]), "-H", str(size[1]),
           "--steps", "4" if turbo else "24", "--cfg-scale", "1.0" if turbo else "7.0",
           "--sampling-method", "euler_a", "-s", str(seed), "-o", str(out)]
    if engine == "sd-cpu":
        cmd += ["-t", str(max(1, (os.cpu_count() or 2) - 1))]
    return cmd


SD_STEP = re.compile(r"(\d+)/(\d+)")


def sd_progress(text: str) -> tuple[int, int] | None:
    """Poslední krok kreslení „3/4“ z výstupu sd-cli (ukazatel průběhu přepisuje řádek znakem \\r)."""
    for part in reversed(re.split(r"[\r\n]+", text)):
        m = SD_STEP.search(part)
        if m and "|" in part and 0 < int(m.group(2)) <= 1000:
            return int(m.group(1)), int(m.group(2))
    return None


SD_VULKAN = re.compile(r"ggml_vulkan:\s*\d+\s*=\s*([^|(\r\n]+)")
SD_MEMORY = re.compile(r"total params memory size\s*=\s*([\d.]+)\s*MB\s*\(\s*VRAM\s*([\d.]+)\s*MB,\s*"
                       r"RAM\s*([\d.]+)\s*MB", re.I)


def sd_device(text: str) -> str | None:
    """Z výpisu sd-cli: na čem kreslí a kolik modelu je v grafické kartě – věta do záznamu (nebo None, dokud
    to sd-cli nevypsalo)."""
    mem = SD_MEMORY.search(text)
    if not mem:
        return None
    total, vram, ram = (float(x) for x in mem.groups())
    gpu = SD_VULKAN.search(text)
    name = gpu.group(1).strip() if gpu else ""
    gb = f"{total / 1024:.1f}".replace(".", ",")
    pct = round(100 * vram / total) if total else 0
    if pct <= 0:
        return (f"   🖥 Stable Diffusion kreslí procesorem (model {gb} GB v paměti počítače) – pomalejší"
                + (f"; grafická karta {name} se nepoužila" if name else ""))
    where = f"grafická karta {name}" if name else "grafická karta"
    text = f"   🖥 Stable Diffusion: {where} – model {gb} GB, {pct} % v grafické kartě"
    if pct < 100:
        text += f", {100 - pct} % v paměti počítače (pomalejší – zavřete jiné programy s grafikou, třeba Ollamu)"
    else:
        text += " ✓"
    return text


_RUNNING: set = set()  # běžící Stable Diffusion (sd-cli) – při zavření programu se ukončí


def stop_all() -> int:
    """Zavření programu: ukončí kreslení Stable Diffusion, aby nezatěžovalo počítač na pozadí."""
    n = 0
    for proc in list(_RUNNING):
        try:
            if proc.poll() is None:
                proc.kill()
                n += 1
        except OSError:
            pass
    _RUNNING.clear()
    return n


def sd_generate(prompt: str, engine: str, cfg: dict | None = None, log=print, cancel=None,
                seed: int | None = None) -> bytes:
    """Nakreslí obrázek Stable Diffusion a vrátí PNG; průběh (načítání modelu, kroky, čas) píše do záznamu.
    Ollama mezitím nesmí mít model v grafice – kreslení počká, až dopíše, a model jí uvolní (gpu_guard)."""
    import gpu_guard

    exe, model = ensure_sd(engine, cfg, log, cancel)
    try:
        gpu_guard.acquire("sd", log, cancel)  # Ollama a kreslení naráz se do grafiky nevejdou
    except gpu_guard.Busy as e:
        raise ImageError(str(e)) from e
    try:
        gpu_guard.free_ollama(((cfg or {}).get("engines") or {}).get("ollama", {}).get("url", ""), log)
        import llama_local

        if llama_local.stop() and log:  # model llama.cpp drží grafickou kartu – při dalším psaní se zase spustí
            log("   🧹 Uvolňuji grafickou kartu pro kreslení: llama.cpp ukončen (při psaní se sám spustí znovu)")
        if (is_flux(model) or extra_key(model)) and (cfg or {}).get("flux_auto", True):
            ok, why = flux_fits(cfg, engine)
            if not ok:  # raději sd-turbo než zaseknutý počítač
                log(f"   ⚠ {why} – aby se počítač nezasekl, tento obrázek nakreslí sd-turbo "
                    "(FLUX zase, až bude paměť volná; zavřete třeba prohlížeč)")
                cfg = {**(cfg or {}), "sd_model": ""}
                exe, model = ensure_sd(engine, cfg, log, cancel)
        return _sd_generate(exe, model, prompt, engine, log, cancel, seed, cfg)
    finally:
        gpu_guard.release()


def _sd_generate(exe: Path, model: Path, prompt: str, engine: str, log, cancel, seed: int | None,
                 cfg: dict | None = None) -> bytes:
    import threading
    import time

    seed = random.randint(1, 2**31 - 1) if seed is None else seed
    log("   Stable Diffusion kreslí ({}) – načítá model, první obrázek trvá déle{}…".format(
        "grafická karta" if engine == "sd-gpu" else "jen procesor",
        "" if engine == "sd-gpu" else ", na procesoru i několik minut"))
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "obrazek.png"
        imgs = (cfg or {}).get("refs") or []
        key = extra_key(model)
        if imgs and key and EXTRA_MODELS[key]["refs"]:  # FLUX.2 klein: každá karta jako samostatný obrázek
            paths = []
            for i, (_k, _n, data) in enumerate(imgs, 1):
                ref = Path(tmp) / f"karta{i}.png"
                ref.write_bytes(data)
                paths.append(str(ref))
            cfg = {**cfg, "ref_paths": paths}
            log("   🖼 kreslím podle karet: " + ", ".join(n for _k, n, _d in imgs))
            if not cfg.get("refs_edit"):
                prompt = gemini_refs_prompt(prompt, imgs)
        elif imgs and is_kontext(model):
            ref = Path(tmp) / "karty.png"
            ref.write_bytes(stitch_refs([d for *_x, d in imgs]))
            cfg = {**cfg, "ref_path": str(ref)}
            log("   🖼 kreslím podle karet: " + ", ".join(n for _k, n, _d in imgs))
            if not cfg.get("refs_edit"):
                prompt = kontext_prompt(prompt, imgs)
        elif imgs:
            log("   ℹ karty postav a míst umí jen FLUX.2 klein, FLUX.1 Kontext (🧩 Model…) a Gemini – kreslím podle "
                "popisu")
        cmd = sd_command(exe, model, prompt, out, engine, seed, cfg=cfg)
        proc = subprocess.Popen(cmd, cwd=str(exe.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=_NO_WINDOW)
        _RUNNING.add(proc)
        chunks: list[bytes] = []

        def read():
            while True:
                b = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
                if not b:
                    break
                chunks.append(b)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        start = last_note = time.monotonic()
        last_step, shown_device, load_pct = None, False, -1
        steps = int(cmd[cmd.index("--steps") + 1]) if "--steps" in cmd else 0  # kroky kreslení
        try:
            while proc.poll() is None:
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    raise ImageError("Zastaveno.")
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
                now = time.monotonic()
                if not shown_device:
                    dev = sd_device(b"".join(chunks).decode("utf-8", "replace"))
                    if dev:
                        shown_device = True
                        log(dev)
                step = sd_progress(b"".join(chunks)[-2000:].decode("utf-8", "replace"))
                if step and step != last_step and steps and step[1] != steps:
                    # stejný ukazatel průběhu má i načítání modelu z disku (stovky „kroků“) – ne kreslení
                    pct = step[0] * 100 // step[1]
                    if pct // 25 != load_pct // 25 or pct == 100 and load_pct < 100:
                        log(f"   načítá model z disku {pct} % ({int(now - start)} s)")
                        load_pct = pct
                    last_step, last_note = step, now
                elif step and step != last_step:
                    last_step, last_note = step, now
                    log(f"   krok {step[0]} z {step[1]} ({int(now - start)} s)")
                elif now - last_note >= 15:
                    last_note = now
                    log(f"   … pořád kreslí ({int(now - start)} s)")
        finally:
            _RUNNING.discard(proc)
            if proc.poll() is None:
                proc.kill()
            reader.join(timeout=5)
        text = b"".join(chunks).decode("utf-8", "replace")
        if proc.returncode or not out.is_file():
            tail = " ".join(text.strip().splitlines()[-3:])
            hint = (" Grafická karta asi nepodporuje Vulkan nebo nemá dost paměti – zvolte „jen procesor“ nebo Gemini."
                    if engine == "sd-gpu" else "")
            raise ImageError(f"Stable Diffusion skončil chybou: {tail}{hint}")
        dev = None if shown_device else sd_device(text)
        if dev:
            log(dev)
        log(f"   ✓ nakresleno za {int(time.monotonic() - start)} s")
        return out.read_bytes()


# ------------------------------------------------------------------ Gemini
def _gemini_models(key: str) -> list[str]:
    """Modely Gemini, které umí kreslit (název obsahuje „image“ a umí generateContent)."""
    from free_engines import http_json

    data = http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
                     headers={"x-goog-api-key": key}, service="Gemini", retries=2)
    out = [m["name"].split("/", 1)[-1] for m in data.get("models") or []
           if "image" in m.get("name", "") and "generateContent" in (m.get("supportedGenerationMethods") or [])
           and "imagen" not in m.get("name", "")]
    return sorted(out, key=lambda n: ("flash" not in n, "preview" in n, n))


def _gemini_other_model(url: str, body: dict, key: str, model: str, err, log) -> tuple[dict, str]:
    """Kreslicí model Gemini je přetížený: zkusí jiné kreslicí modely; když neodpoví žádný, vrátí původní chybu."""
    from free_engines import EngineError, gemini_overloaded, http_json

    try:
        others = [m for m in _gemini_models(key) if m != model][:3]
    except EngineError:
        raise ImageError(str(err)) from err
    for other in others:
        if log:
            log(f"   Gemini {model} je přetížené – zkouším {other}…")
        try:
            data = http_json(url.replace(f"/models/{model}:", f"/models/{other}:"), data=body,
                             headers={"x-goog-api-key": key}, service="Gemini", timeout=300, retries=1, backoff=(10,))
        except EngineError as e:
            if gemini_overloaded(e) or "HTTP 404" in str(e) or "HTTP 400" in str(e):
                continue
            raise ImageError(str(e)) from e
        return data, other
    raise ImageError(str(err)) from err


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/webp" if data[8:12] == b"WEBP" else "image/jpeg"


def gemini_generate(prompt: str, key: str, model: str = "", aspect: str = "16:9", log=None,
                    images: list[bytes] | None = None) -> tuple[bytes, str]:
    """Nakreslí obrázek modelem Gemini; vrátí (data, použitý model). Vyřazený model nahradí dostupným,
    přetížený (HTTP 503…) zkusí nahradit jiným kreslicím modelem Gemini."""
    from free_engines import EngineError, RateLimited, gemini_overloaded, http_json

    if not key:
        raise ImageError("Gemini: chybí API klíč – Nastavení → Služby a klíče → Google Gemini.")
    model = model or GEMINI_IMAGE_MODEL
    parts = [{"inline_data": {"mime_type": _mime(d), "data": base64.b64encode(d).decode("ascii")}}
             for d in images or []] + [{"text": prompt}]
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}}}
    for attempt in range(2):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            data = http_json(url, data=body, headers={"x-goog-api-key": key}, service="Gemini", timeout=300,
                             retries=3, backoff=(15, 30, 60))
            break
        except EngineError as e:
            if isinstance(e, RateLimited) and (e.daily or "denní limit" in str(e)):
                data, model = _gemini_daily_fallback(url, body, key, model, e, log)
                break
            if gemini_overloaded(e):
                data, model = _gemini_other_model(url, body, key, model, e, log)
                break
            if attempt or "HTTP 404" not in str(e):
                raise ImageError(str(e)) from e
            models = [m for m in _gemini_models(key) if m != model]
            if not models:
                raise ImageError("Gemini: váš klíč nemá přístup k žádnému modelu, který kreslí obrázky.") from e
            model = models[0]
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"]), model
    reason = ((data.get("candidates") or [{}])[0].get("finishReason") or data.get("promptFeedback") or "")
    raise ImageError(f"Gemini obrázek nenakreslil ({reason}). Zkuste upravit popis scény.")


# ------------------------------------------------------------------ popis obrázku
PROMPT_SCHEMA = {"type": "object", "properties": {"prompt": {"type": "string"}}, "required": ["prompt"]}
PROMPT_SYSTEM = (
    "You write prompts for a text-to-image model (Stable Diffusion) that illustrates a book. Draw the CURRENT "
    "scene text; the story context only tells you where the scene happens and who is there. Pick ONE clear visual "
    "moment. Start with the main subject and what they do (e.g. \"a young girl with red braids running through a "
    "dark forest\"), then the place, time of day, light and mood. Describe people by their look from the character "
    "descriptions (age, hair, clothes) so they look the same in every picture. Only things a camera can see – no "
    "names (except [Name] for characters with a fixed look, when listed), no feelings or story explanations, no dialogue, no text or letters. Return JSON {\"prompt\": ...}: "
    "one English line, at most 40 words, comma separated visual phrases, most important first. If the reader "
    "gives a wish for the picture, follow it exactly (it wins over the scene text) and add the rest – people, "
    "place, light – from the scene and the story context. Draw only people who take part in the CURRENT scene "
    "(named in it, or clearly there from the story context) or in the reader's wish – never add extra characters.")


def characters_text(project: dict) -> str:
    chars = (project.get("outline") or {}).get("characters") or []
    return "\n".join(f"- {c.get('name', '')}: {c.get('description', '')}" for c in chars if c.get("name"))


SETTING_CHARS = 1200


def default_setting(project: dict) -> str:
    """Prostředí příběhu z knihy: shrnutí z osnovy (u knihy napsané v programu), jinak začátek zadání."""
    o = project.get("outline") or {}
    text = (o.get("synopsis") or "").strip() or (project.get("description") or "").strip()
    return text[:SETTING_CHARS]


def story_setting(project: dict) -> str:
    """Prostředí příběhu pro všechny obrázky knihy (doba, místo, roční období, atmosféra): co napsal čtenář
    v poli „🌍 Prostředí příběhu“, jinak shrnutí z osnovy."""
    if "picture_setting" in project:
        return (project.get("picture_setting") or "").strip()[:SETTING_CHARS * 2]
    return default_setting(project)


SETTING_SCHEMA = {"type": "object", "properties": {"setting": {"type": "string"}}, "required": ["setting"]}
SETTING_SYSTEM = (
    "Jsi výtvarník, který připravuje ilustrace ke knize. Z ukázek textu knihy popiš PROSTŘEDÍ příběhu pro "
    "kreslíře: doba (historické období / současnost / budoucnost), místo a krajina, budovy a interiéry, roční "
    "období a počasí, oblečení a vzhled lidí podle doby a společnosti, typické předměty, světlo a celková "
    "atmosféra. Jen to, co je vidět; žádný děj, žádné převyprávění. 3–6 krátkých vět v jazyce knihy. Co text "
    "neříká, odhadni podle žánru a doby tak, aby obrázky působily jednotně.")


def setting_sample(project: dict, limit: int = 14000) -> str:
    """Ukázka textu knihy pro popis prostředí: první kapitoly víc, z dalších začátky."""
    import audiobook as ab

    out, used = [], 0
    chapters = ab.chapter_texts(project)
    for i, (title, paras) in enumerate(chapters):
        if used >= limit:
            break
        text = "\n".join(paras)
        part = text[:6000] if i < 2 else text[:600]
        part = part[:limit - used]
        if part.strip():
            out.append(f"[{title}]\n{part}")
            used += len(part)
    return "\n\n".join(out)


def write_setting(complete, project: dict) -> str:
    """🤖 Prostředí příběhu napsané AI přímo z textu knihy (hodí se hlavně u knih bez osnovy)."""
    sample = setting_sample(project)
    if not sample.strip():
        raise ImageError("Kniha nemá žádný text, ze kterého by šlo prostředí popsat.")
    o = project.get("outline") or {}
    user = (f"Kniha: {o.get('title', '')}\n"
            + (f"Shrnutí: {o.get('synopsis')}\n" if o.get("synopsis") else "")
            + f"Postavy:\n{characters_text(project) or '-'}\n\nUkázky textu:\n{sample}")
    res = complete(SETTING_SYSTEM, user, SETTING_SCHEMA, 4000)
    text = ((res or {}).get("setting") or "").strip()
    if not text:
        raise ImageError("AI nevrátila popis prostředí.")
    return text[:SETTING_CHARS * 2]


# ------------------------------------------------------------------ 👤 pevný vzhled postav
LOOK_WORDS = 30
LOOKS_SCHEMA = {"type": "object", "properties": {"characters": {"type": "array", "items": {
    "type": "object", "properties": {"name": {"type": "string"}, "look": {"type": "string"},
                                     "clothes": {"type": "string"}},
    "required": ["name", "look", "clothes"]}},
    "places": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "look": {"type": "string"}}, "required": ["name", "look"]}}},
    "required": ["characters"]}
LOOKS_SYSTEM = (
    "You are a character designer preparing a book for illustration. From the book text decide ONE fixed, exact "
    "look for every character that appears in it (main characters first, at most 12). The look is pasted into "
    "every picture prompt unchanged, so the person is recognisable in every picture whatever the scene. "
    "\"look\" = only what never changes: gender and age, body build and height, face, hair (colour, length, style), "
    "eye colour, skin, one or two distinctive marks (scar, glasses, beard…). \"clothes\" = the usual outfit with "
    "colours (scenes may change it). Follow everything the text says; what it does not say, choose so it fits "
    "the era, place and genre. English, comma separated visual phrases, no name, no story, at most "
    f"{LOOK_WORDS} words each, e.g. look \"a slim girl of about 12, freckled face, long red hair in two braids, "
    "green eyes\", clothes \"blue linen dress, brown leather boots\". Keep the names exactly as in the text (Czech "
    "names with diacritics). Also list the recurring PLACES where the story happens (at most 8 – a room, a house, a "
    "street, a forest clearing…): \"name\" = short name in the language of the book, \"look\" = the fixed look of "
    "the place – architecture, furniture, colours, materials, typical light – English, no people, at most "
    f"{LOOK_WORDS} words. Return JSON {{\"characters\": [{{\"name\": ..., \"look\": ..., \"clothes\": ...}}], "
    "\"places\": [{\"name\": ..., \"look\": ...}]}.")
LOOKS_HINT = (
    "Characters with a FIXED LOOK (the program pastes their face, hair, age and body in): when one of them is in "
    "the picture, write their name in square brackets exactly as listed – [Marie] = in the usual clothes, "
    "[Marie: hooded dark cloak] = the scene changes the clothes (coat, armour, nightgown, wrapped in a blanket, "
    "veiled…). Never describe their face, hair, age or body yourself. Right after the bracket describe the pose "
    "and movement – what the arms, hands, legs and body do, head and facial expression – e.g. \"[Marie: wet "
    "raincoat] running, arms raised over her head, [Jan] kneeling behind her, reaching out his hand\".")
DRESS_ALL = "Keep people decently dressed (no nudity)."
DRESS_ADULTS = ("The book is for adults: adult characters may be shown as the scene says, also undressed, but "
                "never sexually explicit. Children and teenagers are always fully clothed.")
AUDIENCES = {"all": "Pro všechny – bez nahoty", "adults": "Pro dospělé – nahota dospělých postav povolena"}
MINOR_RE = re.compile(r"\b(child|children|kid|kids|girl|girls|boy|boys|teen\w*|toddler|baby|infant|schoolgirl|"
                      r"schoolboy|little|young|youth|minor|underage|adolescent|preteen|"
                      r"(?:[1-9]|1[0-7])[- ]?(?:years?|yrs?)\b|(?:of|aged|age)\s+(?:about\s+)?(?:[1-9]|1[0-7])\b)",
                      re.I)


def audience(project: dict | None) -> str:
    """Pro koho je kniha (obrázky): all = pro všechny (bez nahoty), adults = pro dospělé."""
    return "adults" if (project or {}).get("audience") == "adults" else "all"


def sd_negative(prompt: str, project: dict | None) -> str:
    """Negativní zadání pro Stable Diffusion: u knihy pro všechny bez nahoty; u knihy pro dospělé taky, jakmile
    je na obrázku dítě nebo mladistvý (podle popisu – i vloženého vzhledu postavy)."""
    if audience(project) == "adults" and not MINOR_RE.search(prompt):
        return NEGATIVE
    return f"{SAFE_NEGATIVE}, {NEGATIVE}"
LOOK_RE = re.compile(r"\[([^\[\]:|]{1,60})(?:[:|]([^\[\]]{0,200}))?\]")
PLACE_RE = re.compile(r"\{([^{}:|]{1,60})(?:[:|]([^{}]{0,200}))?\}")
PLACES_HINT = (
    "Recurring PLACES with a FIXED LOOK: when the picture happens in one of them, write its name in curly braces "
    "– {Kitchen} – or with the camera angle and what differs this time – {Kitchen: seen from the door, evening, "
    "lamp light} – never describe the room itself; the program pastes its look in. Rooms of one home are named "
    "„Home – room“ ({Byt – koupelna}); use the exact name of the room where the picture happens.")


def _look_of(v) -> tuple[str, str]:
    if isinstance(v, dict):
        return (v.get("look") or "").strip(), (v.get("clothes") or "").strip()
    return (v or "").strip(), ""


def looks(project: dict | None) -> dict[str, dict]:
    """👤 Pevný vzhled postav pro všechny obrázky knihy: {jméno: {"look": postava, "clothes": obvyklé oblečení}}."""
    out = {}
    for k, v in ((project or {}).get("looks") or {}).items():
        look, clothes = _look_of(v)
        if k.strip() and (look or clothes):
            out[k] = {"look": look, "clothes": clothes}
    return out


def looks_text(project: dict | None) -> str:
    """Vzhled postav jako text k úpravě: „Jméno: postava | oblečení“ po řádcích."""
    return "\n".join(f"{k}: {v['look']}" + (f" | {v['clothes']}" if v["clothes"] else "")
                     for k, v in looks(project).items())


def parse_looks(text: str) -> dict[str, dict]:
    out = {}
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        name = name.strip(" -•*\t[]")
        look, _bar, clothes = rest.partition("|")
        if sep and name and (look.strip() or clothes.strip()):
            out[name] = {"look": look.strip(), "clothes": clothes.strip()}
    return out


def places(project: dict | None) -> dict[str, dict]:
    """🏠 Pevný vzhled míst děje: {název: {"look": popis místa anglicky}}."""
    out = {}
    for k, v in ((project or {}).get("places") or {}).items():
        look = _look_of(v)[0]
        if k.strip() and look:
            out[k] = {"look": look}
    return out


# ➕ Hotová místa děje – v popisu obrázku pak stačí {Byt}, {Kancelář: u okna, večer}… Popis jde dál upravit.
PLACE_PRESETS = {
    "Byt": "small modern city apartment, light walls, wooden floor, large windows with curtains, plants, "
           "warm lamp light",
    "Dům": "cozy family house, white plastered walls, wooden beams and floors, old wooden furniture, "
           "warm colors",
    "Kancelář": "open-plan office, desks with computer monitors, office chairs, glass meeting room, large windows, "
                "fluorescent ceiling lights, potted plants",
    "Restaurace": "cozy restaurant interior, tables with white tablecloths, wooden chairs, candles, bar counter "
                  "with bottles in the back, warm dim lighting",
    "Park": "city park, green lawn, tall leafy trees, gravel path, wooden benches, small pond, street lamps",
    "Kavárna": "small café, round tables, espresso machine on the counter, pastry display, chalkboard menu, "
               "big shop window",
    "Kuchyň": "home kitchen, wooden cabinets, stove and oven, kitchen table with chairs, window above the sink",
    "Ložnice": "bedroom, double bed with blankets and pillows, nightstands with lamps, wardrobe, window with curtains",
    "Ulice": "city street, old houses with shops on the ground floor, sidewalk, street lamps, parked cars",
    "Škola": "school classroom, rows of desks, blackboard, teacher's desk, big windows, maps on the walls",
    "Nemocnice": "hospital room, hospital bed, medical monitors, white walls, curtain divider, window",
    "Obchod": "small shop, shelves with goods, cash register counter, glass door, bright lights",
    "Les": "forest, tall trees, moss, ferns, narrow path, sunlight through the leaves",
    "Pláž": "sandy beach, sea waves, blue sky, beach umbrellas, dunes with grass",
    "Nádraží": "train station platform, train on the rails, departure board, benches, roof over the platform",
    "Kino": "cinema, red velvet seats, big screen, dim light, posters of films",
}
BASIC_PLACES = ("Byt", "Kancelář", "Restaurace", "Park")
# 🚪 Místnosti: „Byt – koupelna“ = popis bytu + popis koupelny – všechny místnosti jednoho bytu / domu ladí
ROOM_SEP = " – "
ROOM_SEP_RE = re.compile(r"\s+[–—-]\s+|\s*/\s*")
ROOM_PRESETS = {
    "obývák": "living room, sofa, armchair, coffee table, bookshelf, TV",
    "kuchyň": "kitchen, cabinets, stove and oven, sink under the window, kitchen table with chairs",
    "koupelna": "bathroom, tiles, bathtub with shower, washbasin with mirror, towels",
    "ložnice": "bedroom, double bed with blankets and pillows, nightstands with lamps, wardrobe",
    "dětský pokoj": "child's room, small bed, toys, colorful rug, desk",
    "pokoj": "small room, bed, desk with chair, shelf, window",
    "chodba": "hallway, front door, coat rack, shoe cabinet, mirror, doors to other rooms",
    "pracovna": "study, desk with computer, office chair, bookshelves",
    "jídelna": "dining room, big table with chairs, cupboard with dishes",
    "garáž": "garage, car, workbench with tools, shelves, garage door",
    "sklep": "cellar, stone walls, shelves with jars, dim bulb light",
    "půda": "attic, sloped roof beams, old boxes and furniture, small roof window",
    "zahrada": "garden behind the house, lawn, flower beds, fruit trees, fence",
    "balkon": "balcony, railing, potted flowers, small table with two chairs, view of the street",
}
HOMES = {"Byt": ("obývák", "kuchyň", "koupelna", "ložnice", "chodba"),
         "Dům": ("obývák", "kuchyň", "koupelna", "ložnice", "chodba", "garáž")}
# Místnosti, které patří k jiným místům (restaurace, kancelář…) – mají přednost před místnostmi bytu
AREA_ROOMS = {
    "Restaurace": {
        "sál": "dining hall, tables with tablecloths, chairs, candles, waiters",
        "kuchyň": "professional restaurant kitchen, steel counters, big stoves, pots and pans, cooks in white",
        "bar": "bar counter with bottles on shelves, high stools, beer taps, warm lights",
        "toalety": "restaurant restroom, tiles, washbasins with mirrors, cubicle doors",
        "terasa": "outdoor terrace, tables with umbrellas, flower boxes, view of the street",
        "salonek": "small private dining room, one long table, paintings on the walls",
    },
    "Kancelář": {
        "recepce": "office reception, front desk, waiting chairs, company logo on the wall, plants",
        "open space": "open-plan office, rows of desks with monitors, office chairs",
        "zasedačka": "meeting room, long table with chairs, projector screen, whiteboard, glass wall",
        "kancelář šéfa": "boss's office, big desk, leather chair, bookshelf, view over the city",
        "kuchyňka": "small office kitchenette, coffee machine, fridge, small table",
        "chodba": "office corridor, glass doors, carpet, ceiling lights",
        "toalety": "office restroom, tiles, washbasins with mirrors",
    },
    "Škola": {
        "třída": "classroom, rows of desks, blackboard, teacher's desk, big windows",
        "chodba": "school corridor, lockers, notice board, children's drawings on the walls",
        "tělocvična": "school gym, wooden floor, wall bars, basketball hoops, gym mats",
        "jídelna": "school canteen, long tables, trays, serving counter",
        "sborovna": "staff room, table with chairs, coffee cups, shelves with folders",
        "ředitelna": "headmaster's office, desk, chair, bookshelf with folders, flag",
        "hřiště": "schoolyard playground, football goals, benches, trees",
        "šatna": "school cloakroom, rows of hooks with coats, shoe benches",
    },
    "Nemocnice": {
        "pokoj": "hospital room, hospital bed, medical monitors, curtain divider, window",
        "chodba": "hospital corridor, white walls, wheelchairs, signs, bright lights",
        "čekárna": "waiting room, rows of chairs, reception window, posters",
        "ordinace": "doctor's office, desk with computer, examination couch, medical cabinet",
        "operační sál": "operating room, operating table, big surgical lights, monitors, staff in green scrubs",
        "jednotka intenzivní péče": "intensive care unit, beds with monitors and tubes, glass walls",
        "recepce": "hospital reception, front desk, nurse, signs to departments",
    },
    "Kino": {
        "sál": "cinema hall, rows of red velvet seats, big screen, dim light",
        "foyer": "cinema foyer, film posters, ticket counter, carpet, lights",
        "pokladna": "cinema ticket counter, screens with showtimes, queue",
        "bufet": "cinema snack bar, popcorn machine, drinks, sweets",
        "promítací kabina": "projection booth, film projector, small window to the hall",
        "toalety": "cinema restroom, tiles, washbasins with mirrors",
    },
}


def area_rooms(place: str) -> dict[str, str]:
    """Hotové místnosti pro místo (restaurace → sál, kuchyň, bar…); byt, dům a jiná místa → místnosti bytu."""
    key = _norm(place)
    for area, rooms in AREA_ROOMS.items():
        if _norm(area) == key:
            return rooms
    return ROOM_PRESETS


def area_default_rooms(place: str) -> tuple[str, ...]:
    """Místnosti pro „… s místnostmi“."""
    for h, rooms in HOMES.items():
        if _norm(h) == _norm(place):
            return rooms
    return tuple(area_rooms(place))


def room_name(parent: str, room: str) -> str:
    return f"{parent.strip()}{ROOM_SEP}{room.strip()}"


def place_parent(name: str, pl: dict) -> str | None:
    """Místnost „Byt – koupelna“ → „Byt“ (když kniha místo Byt má)."""
    parts = ROOM_SEP_RE.split(name.strip(), 1)
    if len(parts) != 2 or not parts[0].strip():
        return None
    key = _norm(parts[0])
    return next((k for k in pl if _norm(k) == key and k != name), None)


def place_look(pl: dict, k: str) -> str:
    """Popis místa; u místnosti i popis bytu / domu, ke kterému patří."""
    look = pl[k]["look"]
    parent = place_parent(k, pl)
    return ", ".join(p for p in (pl[parent]["look"], look) if p) if parent else look


def _resolve_place(name: str, pl: dict) -> str | None:
    """Místo podle jména; „{Koupelna}“ najde i „Byt – koupelna“, když je jen jedna koupelna."""
    key = _norm(name)
    exact = next((k for k in pl if _norm(k) == key), None)
    if exact:
        return exact
    rooms = [k for k in pl if len(ROOM_SEP_RE.split(k, 1)) == 2 and _norm(ROOM_SEP_RE.split(k, 1)[1]) == key]
    if len(rooms) == 1:
        return rooms[0]
    return _resolve(name, pl)


def add_rooms(project: dict, parent: str, rooms) -> list[str]:
    """🚪 Doplní místnosti k bytu / domu / jinému místu („Byt – koupelna“); chybějící byt či dům doplní z hotových
    míst. Místnosti, které už jsou, se nezmění."""
    parent = parent.strip()
    if not parent:
        return []
    have = places(project)
    pk = next((k for k in have if _norm(k) == _norm(parent)), None)
    pl = dict(project.get("places") or {})
    added = []
    if pk is None:
        pk = parent
        pl[pk] = {"look": PLACE_PRESETS.get(parent) or parent}
        added.append(pk)
    names = {_norm(k) for k in pl}
    for r in rooms:
        r = r.strip()
        name = room_name(pk, r)
        if r and _norm(name) not in names:
            pl[name] = {"look": area_rooms(pk).get(r.lower()) or ROOM_PRESETS.get(r.lower()) or r}
            names.add(_norm(name))
            added.append(name)
    if added:
        project["places"] = pl
    return added


def add_place_presets(project: dict, names) -> list[str]:
    """Doplní hotová místa (PLACE_PRESETS) – ta, která už v knize jsou (i jinak napsaná), nechá být."""
    have = {_norm(k) for k in places(project)}
    added = []
    pl = dict(project.get("places") or {})
    for n in names:
        if n in PLACE_PRESETS and _norm(n) not in have:
            pl[n] = {"look": PLACE_PRESETS[n]}
            have.add(_norm(n))
            added.append(n)
    if added:
        project["places"] = pl
    return added


def place_tree(project: dict | None) -> list[tuple[str, list[str]]]:
    """🗂 Místa jako strom: [(místo, [jeho místnosti])] – „Byt – koupelna“ patří pod „Byt“, když kniha místo Byt má."""
    pl = places(project)
    kids: dict[str, list[str]] = {}
    top = []
    for k in pl:
        parent = place_parent(k, pl)
        if parent:
            kids.setdefault(parent, []).append(k)
        else:
            top.append(k)
    return [(k, kids.get(k, [])) for k in top]


def ambiguous_places(prompt: str, project: dict | None) -> list[tuple[str, list[str]]]:
    """{Koupelna}, když je koupelna v bytě i v domě: [(„Koupelna“, [„Byt – Koupelna“, „Dům – Koupelna“])]."""
    pl = places(project)
    out = []
    for m in PLACE_RE.finditer(prompt or ""):
        name = m.group(1).strip()
        key = _norm(name)
        if any(_norm(k) == key for k in pl):
            continue
        rooms = [k for k in pl if len(ROOM_SEP_RE.split(k, 1)) == 2 and _norm(ROOM_SEP_RE.split(k, 1)[1]) == key]
        if len(rooms) > 1 and name not in [o[0] for o in out]:
            out.append((name, rooms))
    return out


def _all_items(project: dict):
    import book_images

    yield from book_images._panels_and_scenes(project)


def rename_place(project: dict, old: str, new: str) -> bool:
    """Přejmenuje místo (i jeho místnosti „Staré – x“ → „Nové – x“), jeho kartu a {Místo} ve všech popisech
    obrázků komiksu i filmu. False = nové jméno už má jiné místo."""
    new = new.strip()
    pl = dict(project.get("places") or {})
    if not new or old not in pl or new == old:
        return False
    if any(_norm(k) == _norm(new) for k in pl if k != old):
        return False
    names = {old: new}
    for k in pl:
        parts = ROOM_SEP_RE.split(k, 1)
        if k != old and len(parts) == 2 and _norm(parts[0]) == _norm(old):
            names[k] = room_name(new, parts[1])
    project["places"] = {names.get(k, k): v for k, v in pl.items()}
    refs = project.get("place_refs") or {}
    for o, n in names.items():
        if o in refs:
            refs[n] = refs.pop(o)
    by_norm = {_norm(o): n for o, n in names.items()}

    def sub(m):
        n = by_norm.get(_norm(m.group(1)))
        if not n:
            return m.group(0)
        return "{" + n + (":" + m.group(2) if m.group(2) is not None else "") + "}"

    for it in _all_items(project):
        if isinstance(it, dict) and it.get("prompt") and "{" in it["prompt"]:
            it["prompt"] = PLACE_RE.sub(sub, it["prompt"])
        if isinstance(it, dict) and it.get("place") and _norm(it["place"]) in by_norm:
            it["place"] = by_norm[_norm(it["place"])]  # 📍 místo okénka jde s místem
    return True


def move_room(project: dict, room: str, parent: str) -> str | None:
    """🚪 Místnost k jinému místu (přetažení ve stromu): „Byt – Koupelna“ → „Dům – Koupelna“. Vrátí nové jméno,
    nebo None (tam už stejná místnost je)."""
    parts = ROOM_SEP_RE.split(room.strip(), 1)
    new = room_name(parent, parts[1] if len(parts) == 2 else room)
    return new if rename_place(project, room, new) else None


def remove_place(project: dict, name: str) -> list[str]:
    """Odebere místo i s jeho místnostmi a kartami. Vrátí odebraná jména."""
    pl = dict(project.get("places") or {})
    gone = [k for k in pl if k == name or place_parent(k, pl) == name]
    for k in gone:
        pl.pop(k, None)
        (project.get("place_refs") or {}).pop(k, None)
    project["places"] = pl
    gone_n = {_norm(k) for k in gone}
    for it in _all_items(project):
        if isinstance(it, dict) and _norm(it.get("place") or "") in gone_n:
            it.pop("place", None)
            it.pop("place_manual", None)
    return gone


# ------------------------------------------------------------------ 📍 místo okénka (panelu / scény)
def _strict_place(name: str, pl: dict) -> str | None:
    """Místo jen podle přesného jména (bez háčků a velikosti písmen), nebo jediná místnost toho jména –
    žádné hádání podle prvního slova (Byt ≠ Byt – koupelna)."""
    key = _norm(name or "")
    if not key:
        return None
    exact = next((k for k in pl if _norm(k) == key), None)
    if exact:
        return exact
    rooms = [k for k in pl if len(ROOM_SEP_RE.split(k, 1)) == 2 and _norm(ROOM_SEP_RE.split(k, 1)[1]) == key]
    return rooms[0] if len(rooms) == 1 else None


def place_label(name: str, project: dict | None = None) -> str:
    """„Dům – koupelna“ → „Dům › koupelna“ (pro seznam a výběr místa)."""
    parts = ROOM_SEP_RE.split(name.strip(), 1)
    return f"{parts[0]} › {parts[1]}" if len(parts) == 2 else name


def place_choices(project: dict | None) -> list[tuple[str, str]]:
    """📍 Výběr místa okénka podle stromu: [(popisek, jméno)] – místo a pod ním jeho místnosti."""
    out = []
    for top, rooms in place_tree(project):
        out.append((top, top))
        out += [("    " + place_label(r), r) for r in rooms]
    return out


def own_place(project: dict | None, item: dict | None) -> str | None:
    """Místo, které má okénko samo (vybrané ručně nebo od AI ve scénáři) – jen když ho kniha pořád má."""
    return _strict_place((item or {}).get("place") or "", places(project)) if item else None


def item_place(project: dict | None, items: list[dict], k: int) -> tuple[str | None, bool]:
    """📍 Kde se okénko k odehrává: (místo, vlastní). Bez vlastního místa platí místo předchozího okénka
    v kapitole (scéna pokračuje) – podle jeho 📍 nebo jednoznačného {Místa} v jeho popisu."""
    pl = places(project)
    if not pl or not 0 <= k < len(items):
        return None, False
    for j in range(k, -1, -1):
        name = own_place(project, items[j])
        if name:
            return name, j == k
        found = [n for m in PLACE_RE.finditer(items[j].get("prompt") or "") if (n := _strict_place(m.group(1), pl))]
        if found:
            return found[0], j == k
    return None, False


def place_hint(project: dict | None, items: list[dict], k: int, gemini: bool = False) -> str:
    """Pro AI, která píše popis obrázku: kde se obrázek odehrává (aby nespletla koupelnu v bytě a v domě).
    gemini = česky i s popisem místa (Gemini kreslí rovnou podle textu, {Místo} se mu nerozbalí)."""
    name, own = item_place(project, items, k)
    if not name:
        return ""
    if gemini:
        look = place_look(places(project), name)
        return (f"Místo obrázku: {name} ({look})." if own else
                f"Předchozí obrázek se odehrával v místě {name} ({look}) – pokud scéna pokračuje tam, nakresli "
                f"stejné místo.")
    if own:
        return (f"PLACE of this picture (fixed): {{{name}}} – write exactly {{{name}}} (camera angle or what "
                f"differs may follow after a colon) and use no other place.")
    home = place_parent(name, places(project)) or ROOM_SEP_RE.split(name, 1)[0]
    return (f"The previous picture happened in {{{name}}}. If this picture still happens there, write exactly "
            f"{{{name}}}; a room of the same home is {{{home} – room}} – never a room of another home.")


def _add_token(prompt: str, token: str) -> str:
    """{Místo} do popisu – před styl na konci (Stable Diffusion dbá víc na začátek, styl je poslední)."""
    cur = (prompt or "").strip()
    if not cur:
        return token
    for v in STYLES.values():
        if v and cur.endswith(v):
            head = cur[: -len(v)].rstrip(" ,")
            return f"{head}, {token}, {v}" if head else f"{token}, {v}"
    return f"{cur}, {token}"


def fix_prompt_places(prompt: str, project: dict | None, items: list[dict], k: int) -> str:
    """📍 Místo okénka do popisu obrázku: vlastní místo nahradí jiné {místo} (úhel pohledu zůstane), nebo se
    doplní; bez vlastního místa se nejasné {Koupelna} upřesní podle bytu / domu předchozího okénka."""
    pl = places(project)
    if not pl or not prompt:
        return prompt
    name, own = item_place(project, items, k)
    if not name:
        return prompt
    if own:
        hit = [False]

        def sub(m):
            if hit[0]:
                return m.group(0)
            hit[0] = True
            return "{" + name + (":" + m.group(2) if m.group(2) is not None else "") + "}"

        out = PLACE_RE.sub(sub, prompt)
        return out if hit[0] else _add_token(prompt, "{" + name + "}")
    home = place_parent(name, pl) or (name if any(place_parent(r, pl) == name for r in pl) else None)
    if not home:
        return prompt

    def sub2(m):
        n = m.group(1).strip()
        if any(_norm(x) == _norm(n) for x in pl):
            return m.group(0)
        room = next((r for r in pl if place_parent(r, pl) == home
                     and _norm(ROOM_SEP_RE.split(r, 1)[1]) == _norm(n)), None)
        return "{" + room + (":" + m.group(2) if m.group(2) is not None else "") + "}" if room else m.group(0)

    return PLACE_RE.sub(sub2, prompt)


def set_item_place(project: dict | None, items: list[dict], k: int, name: str | None, manual: bool = True) -> bool:
    """📍 Okénku k nastaví místo (None = bez místa, převezme se od předchozího) a upraví {místo} v jeho
    popisu. manual = vybrali jste ho sami (🤖 Doplnit místa ho pak nepřepíše)."""
    if not 0 <= k < len(items):
        return False
    it = items[k]
    if name:
        it["place"] = name
        if manual:
            it["place_manual"] = True
        else:
            it.pop("place_manual", None)
    else:
        it.pop("place", None)
        it.pop("place_manual", None)
    if name and it.get("prompt"):
        it["prompt"] = fix_prompt_places(it["prompt"], project, items, k)
    return True


ASSIGN_SCHEMA = {"type": "object", "properties": {"places": {"type": "array", "items": {
    "type": "object", "properties": {"n": {"type": "integer"}, "place": {"type": "string"}},
    "required": ["n", "place"]}}}, "required": ["places"]}
ASSIGN_SYSTEM = (
    "Jsi pomocník scenáristy. Ke každému očíslovanému obrázku příběhu urči, KDE se odehrává: place = přesný "
    "název ze seznamu míst (zkopíruj ho i s pomlčkou, třeba „Dům – koupelna“), nebo prázdný řetězec, když se "
    "neodehrává v žádném z nich. Navazující obrázky bývají na stejném místě, dokud text nenaznačí přesun. "
    "Místnosti různých bytů a domů nepleť: koupelna v domě není koupelna v bytě – rozhodni podle toho, kde "
    "postavy právě jsou. Nic nevymýšlej, jiná místa než ze seznamu nepoužívej.")
ASSIGN_BATCH = 30


def assign_places(complete, project: dict, texts: list[str], log=print, cancel=None) -> list[str | None]:
    """🤖 Doplnit místa: AI ke každému okénku kapitoly přiřadí místo ze stromu míst (text scénáře nemění).
    Vrátí seznam jmen míst (None = žádné ze seznamu)."""
    pl = places(project)
    out: list[str | None] = [None] * len(texts)
    if not pl or not texts:
        return out
    tree = "\n".join(f"- {name}" for _l, name in place_choices(project))
    prev = None
    for start in range(0, len(texts), ASSIGN_BATCH):
        if cancel is not None and cancel.is_set():
            raise ImageError("Zastaveno.")
        part = texts[start:start + ASSIGN_BATCH]
        user = (f"Místa (přesné názvy):\n{tree}\n\n"
                + (f"Předchozí obrázek se odehrával v: {prev}\n\n" if prev else "")
                + "Obrázky:\n" + "\n".join(f"{start + i + 1}. {(t or '').strip()[:400] or '-'}"
                                            for i, t in enumerate(part)))
        res = complete(ASSIGN_SYSTEM, user, ASSIGN_SCHEMA, 3000) or {}
        rows = res.get("places") if isinstance(res, dict) else None
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            try:
                n = int(r.get("n")) - 1
            except (TypeError, ValueError):
                continue
            name = _strict_place(str(r.get("place") or ""), pl)
            if start <= n < start + len(part) and name:
                out[n] = name
        prev = next((x for x in reversed(out[:start + len(part)]) if x), prev)
    return out


def places_text(project: dict | None) -> str:
    return "\n".join(f"{k}: {v['look']}" for k, v in places(project).items())


def parse_places(text: str) -> dict[str, dict]:
    return {k: {"look": " | ".join(p for p in (v["look"], v["clothes"]) if p)} for k, v in parse_looks(text).items()}


def looks_prompt_part(project: dict | None) -> str:
    """Část zadání pro AI, která píše popisy obrázků: postavy a místa s pevným vzhledem + pravidla [Jméno], {Místo}."""
    lk, pl = looks(project), places(project)
    out = []
    if lk:
        dress = DRESS_ADULTS if audience(project) == "adults" else DRESS_ALL
        out.append(LOOKS_HINT + " " + dress + "\nFixed looks:\n" + "\n".join(
            f"- [{k}]: {v['look']}" + (f"; usual clothes: {v['clothes']}" if v["clothes"] else "")
            for k, v in lk.items()))
    if pl:
        out.append(PLACES_HINT + "\nFixed places:\n" + "\n".join(f"- {{{k}}}: {place_look(pl, k)}" for k in pl))
    return "\n\n".join(out)


def _norm(name: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", name.casefold()) if not unicodedata.combining(c)).strip()


def _resolve(name: str, table: dict) -> str | None:
    """Klíč tabulky (postavy / místa) podle jména – i bez háčků, velikosti písmen nebo jen křestní jméno."""
    key = _norm(name)
    if not key:
        return None
    for k in table:
        if _norm(k) == key:
            return k
    for k in table:
        if _norm(k).split(" ")[0] == key.split(" ")[0]:
            return k
    return None


def apply_looks(prompt: str, project: dict | None) -> str:
    """[Jméno] v popisu obrázku → pevný vzhled postavy a obvyklé oblečení; [Jméno: oblečení] → vzhled a jiné
    oblečení té scény; {Místo} / {Místo: úhel pohledu} → pevný vzhled místa. Neznámé jméno → jen bez závorek.
    Stačí i bez háčků nebo jen křestní jméno."""
    lk, pl = looks(project), places(project)

    def place(m):
        k = _resolve_place(m.group(1), pl)
        other = (m.group(2) or "").strip()
        if not k:
            return m.group(1).strip() + (f", {other}" if other else "")
        return "(" + ", ".join(p for p in (place_look(pl, k), other) if p) + ")"

    prompt = PLACE_RE.sub(place, prompt)

    def sub(m):
        k = _resolve(m.group(1), lk)
        v = lk[k] if k else None
        other = (m.group(2) or "").strip()
        if not v:
            return m.group(1).strip() + (f", {other}" if other else "")
        parts = [v["look"], (f"wearing {other}" if other and not other.lower().startswith(("wearing", "in ", "with"))
                             else other) or (f"wearing {v['clothes']}" if v["clothes"] else "")]
        return "(" + ", ".join(p for p in parts if p) + ")"

    return LOOK_RE.sub(sub, prompt)


def known_characters(project: dict) -> list[str]:
    """Jména postav knihy – z osnovy i z vícehlasé audioknihy."""
    import cast as cs

    return list(cs.state(project)["chars"])


def looks_from_outline(project: dict) -> tuple[dict[str, dict], list[str]]:
    """📖 Postavy z knihy bez AI: jména a popisy z osnovy (Napsat knihu) a jména z vícehlasé audioknihy.
    Vrátí (nové postavy s popisem, jména bez popisu) – postavy, které už vzhled mají, se nemění."""
    have = looks(project)
    added, bare = {}, []
    desc = {(c.get("name") or "").strip(): (c.get("description") or "").strip()
            for c in (project.get("outline") or {}).get("characters") or []}
    for name in dict.fromkeys([n for n in desc if n] + known_characters(project)):
        if _resolve(name, have):
            continue
        text = " ".join(desc.get(name, "").split())
        if text:
            added[name] = {"look": text, "clothes": ""}
        else:
            bare.append(name)
    return added, bare


def write_looks(complete, project: dict) -> dict[str, dict]:
    """🤖 Pevný vzhled postav napsaný AI z textu knihy (jen postavy)."""
    return write_cast(complete, project)[0]


def write_cast(complete, project: dict) -> tuple[dict[str, dict], dict[str, dict]]:
    """🤖 Pevný vzhled postav a míst děje napsaný AI z textu knihy: (postavy, místa)."""
    sample = setting_sample(project)
    if not sample.strip():
        raise ImageError("Kniha nemá žádný text, ze kterého by šlo postavy popsat.")
    o = project.get("outline") or {}
    user = (f"Book: {o.get('title', '')}\n"
            + (f"Summary (may be Czech): {o.get('synopsis')}\n" if o.get("synopsis") else "")
            + "Known characters (may be Czech):\n"
            + f"{characters_text(project) or ', '.join(known_characters(project)) or '-'}\n\n"
            + (f"Story setting (may be Czech):\n{story_setting(project)}\n\n" if story_setting(project) else "")
            + f"Book text samples (may be Czech):\n{sample}")
    res = complete(LOOKS_SYSTEM, user, LOOKS_SCHEMA, 6000) or {}
    out = {}
    for c in res.get("characters") or []:
        name = (c.get("name") or "").strip()
        look, clothes = ((c.get(f) or "").strip().rstrip(".") for f in ("look", "clothes"))
        if name and (look or clothes):
            out[name] = {"look": " ".join(look.split()[:LOOK_WORDS + 10]),
                         "clothes": " ".join(clothes.split()[:LOOK_WORDS + 10])}
    if not out:
        raise ImageError("AI nevrátila vzhled postav.")
    pl = {}
    for c in res.get("places") or []:
        name, look = (c.get("name") or "").strip(), (c.get("look") or "").strip().rstrip(".")
        if name and look:
            pl[name] = {"look": " ".join(look.split()[:LOOK_WORDS + 10])}
    return out, pl


def ensure_looks(complete, project: dict, log=print) -> bool:
    """Na začátku (první scénář / popisy obrázků knihy se známými postavami): AI jednou určí pevný vzhled postav.
    True = napsáno teď. Když už vzhled je (i prázdný – čtenář ho smazal), nic se nedělá."""
    if complete is None or "looks" in project or not known_characters(project):
        return False
    log("👤 Nejdřív určuji pevný vzhled postav (aby vypadaly na všech obrázcích stejně)…")
    try:
        project["looks"], pl = write_cast(complete, project)
        if pl and "places" not in project:
            project["places"] = pl
    except Exception as e:  # noqa: BLE001 – bez vzhledu se kreslí jako dřív
        log(f"   ⚠ vzhled postav se nepodařilo určit ({e}) – kreslím bez něj")
        return False
    for k, v in looks(project).items():
        log(f"   👤 {k}: {v['look']}" + (f" | {v['clothes']}" if v["clothes"] else ""))
    for k, v in places(project).items():
        log(f"   🏠 {k}: {v['look']}")
    return True


def prepare_prompt(prompt: str, engine: str, cfg: dict | None, project: dict | None, log=print) -> str:
    """Před kreslením: [Jméno] → pevný vzhled postav. Pro Stable Diffusion se popis nejdřív přeloží (vzhled je
    anglicky a do překladače nejde)."""
    if not ((LOOK_RE.search(prompt) and looks(project)) or (PLACE_RE.search(prompt) and places(project))):
        return prompt
    if engine in SD_ASSET:
        prompt = sd_prompt(prompt, log, cfg)
    out = apply_looks(prompt, project)
    if engine in SD_ASSET and needs_english(out):  # vzhled / místo napsané česky
        out = sd_prompt(out, log, cfg)
    log(f"   👤 {out}")
    return out


# ------------------------------------------------------------------ 🖼 karty postav a míst (referenční obrázky)
MAX_CHAR_REFS = 3
MAX_PLACE_REFS = 4  # víc míst na jednom obrázku (pokoj a za oknem ulice, chodba a kuchyň…)


def refs(project: dict | None, kind: str) -> dict[str, str]:
    """Karty (referenční obrázky v knize): kind = "char" / "place" → {jméno: název obrázku v knize}."""
    imgs = (project or {}).get("images") or {}
    return {k: v for k, v in ((project or {}).get(f"{kind}_refs") or {}).items() if v in imgs}


def set_ref(project: dict, kind: str, name: str, image: str | None) -> None:
    store = project.setdefault(f"{kind}_refs", {})
    if image:
        store[name] = image
    else:
        store.pop(name, None)


def _mentions(name: str, text: str) -> bool:
    """Je postava / místo zmíněné v textu scény? Stačí začátek jména (česky „Marii“, „v kuchyni“)."""
    words = re.findall(r"\w+", _norm(text))
    first = _norm(name).split(" ")[0]
    if len(first) < 3:
        return False
    stem = first[:-1] if len(first) >= 5 else first
    return any(w.startswith(stem) for w in words)


def ref_targets(prompt: str, scene_text: str, project: dict | None) -> list[tuple[str, str]]:
    """Které karty patří k obrázku: [Jméno] a {Místo} v popisu, jinak jména zmíněná v textu scény.
    Jen ty, které kartu (obrázek) mají – nejvýš 3 postavy a 4 místa."""
    cr, pr = refs(project, "char"), refs(project, "place")
    out: list[tuple[str, str]] = []
    chars = [k for m in LOOK_RE.finditer(prompt) if (k := _resolve(m.group(1), cr))]
    if not LOOK_RE.search(prompt):
        chars = [k for k in cr if _mentions(k, scene_text)]
    for k in dict.fromkeys(chars):
        if len(out) < MAX_CHAR_REFS:
            out.append(("char", k))
    pls = [k for m in PLACE_RE.finditer(prompt) if (k := _resolve_place(m.group(1), pr))]
    if not PLACE_RE.search(prompt):
        pls = [k for k in pr if _mentions(k, scene_text)]
    for k in list(dict.fromkeys(pls))[:MAX_PLACE_REFS]:
        out.append(("place", k))
    return out


def ref_images(project: dict | None, targets: list[tuple[str, str]]) -> list[tuple[str, str, bytes]]:
    """[(druh, jméno, data obrázku)] pro kreslení podle karet."""
    import book_images

    out = []
    for kind, name in targets:
        data = book_images.get_image(project or {}, refs(project, kind).get(name, ""))
        if data:
            out.append((kind, name, data))
    return out


def ref_prompt(kind: str, name: str, project: dict | None, style: str) -> str:
    """Zadání pro nakreslení karty: postava zepředu, z boku a zezadu na čistém pozadí / prázdné místo."""
    if kind == "char":
        v = looks(project).get(name) or {"look": name, "clothes": ""}
        who = ", ".join(p for p in (v["look"], f"wearing {v['clothes']}" if v["clothes"] else "") if p)
        return with_style(f"character reference sheet, the same person shown three times side by side: front view, "
                          f"side view, back view, full body, standing, neutral pose, {who}, plain light grey "
                          f"background, even soft light", style)
    pl = places(project)
    look = place_look(pl, name) if name in pl else name
    return with_style(f"{look}, wide establishing shot of the empty place, no people, clear daylight", style)


CARD_LOOK_SCHEMA = {"type": "object", "properties": {"look": {"type": "string"}, "clothes": {"type": "string"}},
                    "required": ["look", "clothes"]}
CARD_LOOK_SYSTEM = (
    "You are a character designer. Look at the picture and describe the main person in it so an image generator "
    "can draw the same person again in other scenes. \"look\" = only what never changes: gender and apparent age, "
    "body build and height, face, hair (colour, length, style), eye colour, skin, one or two distinctive marks "
    "(scar, glasses, beard…). \"clothes\" = what they wear, with colours. Only what you can see; English, comma "
    f"separated visual phrases, no name, no story, at most {LOOK_WORDS} words each. If the picture shows the person "
    "several times (front, side, back), describe them once. Return JSON {\"look\": ..., \"clothes\": ...}.")
CARD_PLACE_SCHEMA = {"type": "object", "properties": {"look": {"type": "string"}}, "required": ["look"]}
CARD_PLACE_SYSTEM = (
    "You are a set designer. Look at the picture and describe the place in it so an image generator can draw the "
    "same place again from other camera angles: kind of place, architecture, furniture and objects, colours, "
    "materials, typical light. Ignore any people. English, comma separated visual phrases, at most "
    f"{LOOK_WORDS} words. Return JSON {{\"look\": ...}}.")


def describe_card(vision, kind: str, name: str, data: bytes, who: str = "") -> dict:
    """📝 Popis z obrázku: AI, která rozumí obrázkům, popíše postavu (vzhled | oblečení) nebo místo z karty.
    vision(system, text, schema, max_tokens, image) → dict."""
    char = kind == "char"
    res = vision(CARD_LOOK_SYSTEM if char else CARD_PLACE_SYSTEM,
                 f"{'Character' if char else 'Place'}: {name}"
                 + (f"\nThe picture shows more people – describe ONLY this one (may be Czech): {who.strip()}"
                    if char and who.strip() else ""),
                 CARD_LOOK_SCHEMA if char else CARD_PLACE_SCHEMA,
                 3000, data) or {}
    clean = lambda v: " ".join(str(v or "").strip().rstrip(".").split()[:LOOK_WORDS + 10])  # noqa: E731
    look = clean(res.get("look"))
    if not look:
        raise ImageError("AI obrázek nepopsala.")
    return {"look": look, "clothes": clean(res.get("clothes"))} if char else {"look": look}


def ref_edit_prompt(instruction: str, kind: str) -> str:
    """✏ Úprava hotové karty: změnit jen to, co čtenář napsal."""
    keep = ("the same person, face, hair, body, the three views side by side and the plain background"
            if kind == "char" else "the same place, layout, furniture and colours")
    return f"Edit this image: {instruction.strip().rstrip('.')}. Keep everything else exactly as it is – {keep}."


def can_use_refs(engine: str, cfg: dict | None) -> bool:
    """Umí zvolený způsob kreslení kreslit podle karet (referenčních obrázků)?"""
    if engine != "gemini" and extra_key(cfg):
        return engine in SD_ASSET and EXTRA_MODELS[extra_key(cfg)]["refs"]
    return engine == "gemini" or (engine in SD_ASSET and is_kontext(model_path(cfg)))


def is_kontext(path: Path) -> bool:
    return "kontext" in path.name.lower()


def gemini_refs_prompt(prompt: str, imgs: list[tuple[str, str, bytes]]) -> str:
    """Zadání pro Gemini s kartami: co je který obrázek a co z něj převzít."""
    lines = []
    for i, (kind, name, _d) in enumerate(imgs, 1):
        if kind == "char":
            lines.append(f"Image {i}: character „{name}“ – keep exactly the same face, hair, body and usual clothes "
                         "(unless the scene says other clothes); draw them in the pose and from the side the scene "
                         "describes.")
        else:
            lines.append(f"Image {i}: place „{name}“ – keep the same room or place, furniture, colours and light, "
                         "but seen from the camera angle the scene describes.")
    if sum(k != "char" for k, _n, _d in imgs) > 1:
        lines.append("Several places: show them in one picture the way the scene describes (e.g. one seen through a "
                     "window or an open door, or side by side in one wide view), each looking like its card.")
    return ("The attached images are reference cards for a book illustration.\n" + "\n".join(lines)
            + "\nDraw ONE NEW picture of the scene below – do not copy the reference layout (no side-by-side views, "
              "no grey background), no text or letters, landscape 16:9.\n\nScene:\n" + prompt)


def kontext_prompt(prompt: str, imgs: list[tuple[str, str, bytes]]) -> str:
    """Zadání pro FLUX Kontext: karty jsou vedle sebe v jednom obrázku zleva doprava."""
    parts = [f"the {'person' if k == 'char' else 'place'} {n}" for k, n, _d in imgs]
    return (f"Using the reference image (left to right: {', '.join(parts)}), draw a new full scene: {prompt}. Keep "
            "every person exactly as in the reference – same face, hair, body and clothes unless said otherwise – "
            "in a new pose; keep the place but from a new camera angle; one single picture, no side-by-side views.")


def stitch_refs(imgs: list[bytes], height: int = 512) -> bytes:
    """Karty vedle sebe do jednoho obrázku (FLUX Kontext bere jeden referenční obrázek)."""
    from PIL import Image

    ims = []
    for data in imgs:
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            ims.append(im.resize((max(1, round(im.width * height / im.height)), height)))
    out = Image.new("RGB", (sum(i.width for i in ims), height), "white")
    x = 0
    for im in ims:
        out.paste(im, (x, 0))
        x += im.width
    b = io.BytesIO()
    out.save(b, "PNG")
    return b.getvalue()


def with_style(prompt: str, style: str) -> str:
    """Styl až za popis: Stable Diffusion dbá nejvíc na začátek zadání, tam patří postava a děj."""
    return f"{prompt.strip().rstrip('.,')}, {STYLES.get(style, '')}".strip(", ")


def is_ai_prompt(item: dict) -> bool:
    """Popis napsala AI (hotové anglické zadání). Jinak je to přání čtenáře, které AI spojí s dějem."""
    p = item.get("prompt") or ""
    return bool(item.get("prompt_ai")) or any(v and v in p for v in STYLES.values())


def scene_prompt(complete, scene_text: str, project: dict, style: str, context: str = "", wish: str = "",
                 place: str = "") -> str:
    """Anglický popis obrázku pro Stable Diffusion (napíše AI); styl se přidá na konec.

    context = okolní děj (předchozí políčka/scéna) – aby AI věděla, kde se scéna odehrává a kdo v ní je;
    place = 📍 místo okénka (place_hint)."""
    setting = story_setting(project)
    user = (f"Book: {(project.get('outline') or {}).get('title', '')}\n"
            f"Characters:\n{characters_text(project) or '-'}\n\n"
            + (f"{lp}\n\n" if (lp := looks_prompt_part(project)) else "")
            + (f"Story setting and summary (may be Czech) – keep the time period, place, season, clothing and mood "
               f"consistent with it; draw only what happens in the CURRENT scene:\n{setting}\n\n" if setting else "")
            + (f"Story context before this scene (do not draw, only for place and people):\n{context[-2500:]}\n\n"
               if context.strip() else "")
            + (f"{place}\n\n" if place.strip() else "")
            + f"CURRENT scene text to draw (may be Czech):\n{scene_text[:4000]}"
            + (f"\n\nReader's wish for this picture (may be Czech, follow it):\n{wish[:1500]}" if wish.strip() else ""))
    # s rezervou: novější modely (Gemini) nejdřív přemýšlejí a přemýšlení se počítá do limitu odpovědi
    res = complete(PROMPT_SYSTEM, user, PROMPT_SCHEMA, 4000)
    prompt = (res or {}).get("prompt", "").strip()
    if not prompt:
        raise ImageError("AI nevrátila popis obrázku.")
    return with_style(prompt, style)


def gemini_scene_prompt(scene_text: str, project: dict, style: str, context: str = "", wish: str = "",
                        place: str = "") -> str:
    """Zadání pro Gemini – rozumí česky, popis scény napíše sám."""
    chars = characters_text(project)
    return ("Nakresli jeden obrázek (ilustraci) k této scéně z knihy "
            f"„{(project.get('outline') or {}).get('title', '')}“. Vyber jeden výrazný okamžik. Styl: {style} "
            f"({STYLES.get(style, '')}). Na obrázku nesmí být žádný text ani písmena. Obrázek na šířku 16:9."
            + (f"\nPostavy (ať vypadají na všech obrázcích stejně):\n{chars}" if chars else "")
            + (f"\nPřesný vzhled postav (dodrž ho na každém obrázku, ať je scéna jakákoli):\n{lt}"
               if (lt := looks_text(project)) else "")
            + (f"\n\nProstředí příběhu (dodrž dobu, místo, roční období, oblečení a atmosféru; kresli jen to, co se "
               f"děje v této scéně):\n{setting}" if (setting := story_setting(project)) else "")
            + (f"\n\nPředchozí děj (jen pro představu, kde a s kým se scéna odehrává – nekresli ho):\n"
               f"{context[-2500:]}" if context.strip() else "")
            + (f"\n\n{place}" if place.strip() else "")
            + f"\n\nText scény:\n{scene_text[:4000]}"
            + (f"\n\nPřání čtenáře k obrázku (dodrž ho, zbytek doplň podle scény):\n{wish[:1500]}"
               if wish.strip() else ""))


# ------------------------------------------------------------------ překlad popisu pro Stable Diffusion
CZECH_LETTERS = set("áčďéěíňóřšťúůýžÁČĎÉĚÍŇÓŘŠŤÚŮÝŽäôľĺŕÄÔĽĹŔ")
CZECH_WORDS = {"je", "se", "na", "ve", "od", "pod", "nad", "ktery", "ktera", "ktere", "muz", "zena", "divka",
               "chlapec", "les", "lese", "dum", "hrad", "noc", "stoji", "sedi", "drzi", "jde", "velky", "mala", "stary"}


# anglická slova, která v češtině nejsou (ne „a“, „on“, „to“) – podle nich se pozná anglický popis
ENGLISH_WORDS = {"the", "with", "in", "of", "and", "is", "are", "her", "his", "their", "standing", "sitting",
                 "wearing", "holding", "under", "near", "from", "by", "an", "at", "looking", "behind", "front",
                 "dark", "light", "old", "young", "woman", "man", "girl", "boy", "forest", "castle", "night"}


def needs_english(text: str) -> bool:
    """Popis není anglicky (čeština, slovenština…) – Stable Diffusion rozumí jen angličtině.
    Anglický popis od AI s českými jmény postav („Šárka“, „Jiří“) se nepřekládá – dřív se kvůli jedinému
    háčku posílal každý popis Googlu a ten po chvíli omezil požadavky (HTTP 429)."""
    words = re.findall(r"[^\W\d_]+", text.lower())
    if not words:
        return False
    english = sum(w in ENGLISH_WORDS for w in words)
    czech = sum(any(c in CZECH_LETTERS for c in w) or w in CZECH_WORDS for w in words)
    if english >= 3 and english >= czech:
        return False
    return czech >= 1 if any(c in CZECH_LETTERS for c in text) else czech >= max(2, len(words) // 8)


_EN_CACHE: dict[str, str] = {}   # už přeložené popisy (opakované kreslení, přepnutí grafika ↔ procesor)
_GOOGLE_PAUSED_UNTIL = 0.0        # Google omezil požadavky (HTTP 429) – chvíli ho nezkoušet
GOOGLE_PAUSE = 600                 # s


def _google_en(text: str) -> str:
    import free_engines

    class Quick(free_engines.GoogleFreeEngine):  # u popisu obrázku nečekat minuty – raději jiná cesta
        BACKOFF = (5,)
        PAUSE = 0.2

    return Quick("angličtina")._translate_one(text).strip()


def _offline_en(text: str) -> str:
    import offline_mt

    src = offline_mt.detect_language(text, ["cs", "sk"]) or "cs"
    for s in dict.fromkeys((src, "cs")):
        if offline_mt.route(s, "en"):
            return offline_mt.OfflineTranslator().translate([text], s, "en")[0].strip()
    raise RuntimeError("offline balíček čeština → angličtina není stažený")


def _gemini_en(text: str, cfg: dict | None) -> str:
    import free_engines

    key = (((cfg or {}).get("engines") or {}).get("gemini") or {}).get("api_key", "")
    if not key:
        raise RuntimeError("bez klíče Gemini")
    return free_engines.GeminiEngine("angličtina", key).translate_batch([text], False, "")[0].strip()


def to_english(text: str, log=print, cfg: dict | None = None) -> str:
    """Přeloží popis obrázku do angličtiny: Google Překladač zdarma; když omezí požadavky (HTTP 429) nebo
    není internet, offline překlad v počítači (je-li stažený) a pak Gemini (s klíčem). Když nic nejde,
    vrátí text beze změny. Po omezení se Google 10 minut nezkouší, ať se na každý obrázek nečeká."""
    import time

    global _GOOGLE_PAUSED_UNTIL
    if text in _EN_CACHE:
        return _EN_CACHE[text]
    errors = []
    ways = [("Google", _google_en)] if time.monotonic() >= _GOOGLE_PAUSED_UNTIL else []
    ways += [("offline v počítači", _offline_en), ("Gemini", lambda t: _gemini_en(t, cfg))]
    for name, fn in ways:
        try:
            out = fn(text)
        except Exception as e:  # noqa: BLE001
            if name == "Google" and ("429" in str(e) or "omezila" in str(e)):
                _GOOGLE_PAUSED_UNTIL = time.monotonic() + GOOGLE_PAUSE
                e = "omezil počet požadavků – 10 minut zkouším jiný překlad"
            errors.append(f"{name}: {e}")
            continue
        if out:
            if errors:
                log(f"   ℹ popis přeložil {name} ({'; '.join(errors)})")
            _EN_CACHE[text] = out
            return out
    log(f"   ⚠ popis se nepodařilo přeložit do angličtiny ({'; '.join(errors)}) – kreslím s původním textem. "
        "Pomůže stáhnout offline překlad čeština → angličtina (Nastavení → Součásti), nebo psát popis anglicky.")
    return text


def sd_prompt(prompt: str, log=print, cfg: dict | None = None) -> str:
    """Popis pro Stable Diffusion: když není anglicky, přeloží se (uživatel může psát česky)."""
    if not needs_english(prompt):
        return prompt
    en = to_english(prompt, log, cfg)
    if en != prompt:
        log(f"   🌐 {en}")
    return en


def draw(prompt: str, engine: str, cfg: dict, log=print, cancel=None) -> tuple[bytes, str]:
    """Nakreslí obrázek zvolenou cestou a vrátí ho zmenšený pro knihu: (data, přípona)."""
    import book_images

    imgs = cfg.get("refs") or []  # 🖼 karty postav a míst k tomuto obrázku
    if engine == "gemini":
        g = (cfg.get("engines") or {}).get("gemini") or {}
        if imgs:
            log("   🖼 kreslím podle karet: " + ", ".join(n for _k, n, _d in imgs))
        text = gemini_refs_prompt(prompt, imgs) if imgs and not cfg.get("refs_edit") else prompt
        data, used = gemini_generate(text, g.get("api_key", ""),
                                     cfg.get("gemini_image_model", ""), aspect=cfg.get("aspect") or "16:9", log=log,
                                     images=[d for *_x, d in imgs])
        cfg["gemini_image_model"] = used
    elif engine in SD_ASSET:
        data = sd_generate(sd_prompt(prompt, log, cfg), engine, cfg, log, cancel)
    else:
        raise ImageError(f"Neznámý způsob kreslení: {engine}")
    return book_images.shrink(data)


# ------------------------------------------------------------------ 🎨 obálka knihy od AI
COVER_STYLES = ("malovaná ilustrace", "realistická fotografie", "akvarel", "kresba pro děti", "komiks",
                "temná a tajemná", "minimalistická grafika")


def cover_prompt(project: dict | None, style: str = "") -> str:
    """Popis obálky knihy pro kreslení: o čem kniha je a kde se odehrává. Bez písma – název a autora
    napíše na obálku program sám (AI písmena, hlavně s diakritikou, kreslí špatně)."""
    p = project or {}
    o = p.get("outline") or {}
    title = (o.get("title") or p.get("title") or "").strip()
    about = ((o.get("synopsis") or "").strip() or (p.get("description") or "").strip())[:600]
    setting = story_setting(p) if p else ""
    parts = [f"Obálka knihy{f' „{title}“' if title else ''}, ilustrace na výšku."]
    if about:
        parts.append(f"O čem kniha je: {about}")
    if setting and setting not in about:
        parts.append(f"Prostředí: {setting[:400]}")
    parts.append(f"Styl: {style or COVER_STYLES[0]}. Jeden silný hlavní motiv, působivá kompozice, horní třetina "
                 "klidnější (přijde tam název). Bez textu, bez písmen a nápisů.")
    return "\n".join(parts)


def draw_cover(prompt: str, engine: str, cfg: dict, project: dict | None = None, log=print, cancel=None) -> bytes:
    """Nakreslí obrázek obálky na výšku (2:3) zvolenou cestou a vrátí ho (bez názvu)."""
    dcfg = {**cfg, "portrait": True, "aspect": "2:3", "refs": []}
    if engine in SD_ASSET:
        dcfg["sd_negative"] = sd_negative(prompt, project) + ", text, letters, words, title, watermark, signature"
    data, _ext = draw(prompt, engine, dcfg, log, cancel)
    if dcfg.get("gemini_image_model"):
        cfg["gemini_image_model"] = dcfg["gemini_image_model"]
    return data
