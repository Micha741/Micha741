"""Kreslení AI: Stable Diffusion (stable-diffusion.cpp), Gemini, popis scény a stahování modelu."""
import base64
import http.server
import io
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import image_ai as iai  # noqa: E402


def png(color=(10, 120, 200), size=(64, 36)) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def test_sd_command_turbo_and_cpu(tmp_path):
    cmd = iai.sd_command(Path("sd-cli.exe"), Path("m/sd_turbo.safetensors"), "a cat", tmp_path / "o.png", "sd-cpu", 7)
    s = " ".join(cmd)
    assert "-p a cat" in s and "--steps 4" in s and "--cfg-scale 1.0" in s and "-s 7" in s and "-t " in s
    assert "-W 768 -H 448" in s and "-n " in s
    cmd = iai.sd_command(Path("sd-cli.exe"), Path("m/dreamshaper.safetensors"), "x", tmp_path / "o.png", "sd-gpu", 1)
    assert "--steps 24" in " ".join(cmd) and "-t" not in cmd


@pytest.mark.skipif(sys.platform == "win32", reason="falešný sd-cli je shellový skript")
def test_sd_generate_runs_program(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    exe = iai.sd_dir() / "sd-cpu" / "sd-master-x-bin-win-cpu-x64" / "sd-cli"
    exe.parent.mkdir(parents=True)
    src = tmp_path / "hotovo.png"
    src.write_bytes(png())
    exe.write_text(f'#!/bin/sh\nprintf "  |=====> | 140/140 - 300it/s\\n"\nsleep 0.7\n'
                   f'printf "  |==>   | 1/4 - 1.0s/it\\r"\nsleep 1\nprintf "  |====> | 4/4 - 1.0s/it\\n"\n'
                   f'while [ "$1" != "-o" ]; do shift; done\ncp "{src}" "$2"\necho hotovo\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    model = iai.model_path()
    model.parent.mkdir(parents=True)
    model.write_bytes(b"x")
    logs = []
    assert iai.sd_generate("a cat", "sd-cpu", {}, log=logs.append) == png()
    assert any("krok" in m and "z 4" in m for m in logs) and "nakresleno" in logs[-1]  # průběh je vidět
    assert not any("z 140" in m for m in logs) and any("načítá model z disku 100 %" in m for m in logs)
    data, ext = iai.draw("a cat", "sd-cpu", {})
    assert ext in ("jpg", "png") and data
    exe.write_text("#!/bin/sh\necho 'ggml_vulkan: no device'\nexit 1\n")
    with pytest.raises(iai.ImageError, match="no device"):
        iai.sd_generate("a cat", "sd-cpu", {})


def test_gemini_draws_and_replaces_retired_model(monkeypatch):
    import free_engines

    calls = []

    def fake(url, **kw):
        calls.append(url)
        if url.endswith("/models?pageSize=1000"):
            return {"models": [{"name": "models/gemini-9-flash-image", "supportedGenerationMethods": ["generateContent"]},
                               {"name": "models/gemini-9-flash", "supportedGenerationMethods": ["generateContent"]}]}
        if "gemini-2.5-flash-image" in url:
            raise free_engines.EngineError("Gemini: adresa nebo model nenalezen (HTTP 404).")
        assert kw["data"]["generationConfig"]["responseModalities"] == ["IMAGE"]
        return {"candidates": [{"content": {"parts": [{"text": "Tady je"}, {"inlineData": {
            "mimeType": "image/png", "data": base64.b64encode(png()).decode()}}]}}]}

    monkeypatch.setattr(free_engines, "http_json", fake)
    cfg = {"engines": {"gemini": {"api_key": "k"}}}
    data, _ext = iai.draw("Nakresli kočku", "gemini", cfg)
    assert data and cfg["gemini_image_model"] == "gemini-9-flash-image" and len(calls) == 3
    with pytest.raises(iai.ImageError, match="klíč"):
        iai.gemini_generate("x", "")


def test_scene_prompt_uses_characters_and_style():
    seen = {}

    def complete(system, user, schema, max_tokens):
        seen["user"] = user
        return {"prompt": "a girl with red braids in a dark forest at night"}

    proj = {"outline": {"title": "Les", "characters": [{"name": "Rozárka", "description": "dívka s rudými copy"}]}}
    p = iai.scene_prompt(complete, "Rozárka šla lesem.", proj, "Komiks")
    # postava a děj na začátku (Stable Diffusion dbá nejvíc na začátek), styl až na konci
    assert p.startswith("a girl with red braids") and p.endswith(iai.STYLES["Komiks"])
    assert "rudými copy" in seen["user"] and "context" not in seen["user"]
    g = iai.gemini_scene_prompt("Rozárka šla lesem.", proj, "Akvarel")
    assert "Rozárka šla lesem." in g and "rudými copy" in g and "žádný text" in g


def test_scene_prompt_gets_story_context():
    """Políčko jen s replikou: AI dostane i předchozí děj, aby věděla, kde a s kým se scéna odehrává."""
    seen = {}

    def complete(system, user, schema, max_tokens):
        seen["user"], seen["system"] = user, system
        return {"prompt": "a girl at a cemetery gate at dusk."}

    proj = {"outline": {"title": "Les", "characters": []}}
    p = iai.scene_prompt(complete, "Rozárka: „Kam jdeš?“", proj, "Akvarel", "Rozárka stála u brány hřbitova.")
    assert "hřbitova" in seen["user"] and seen["user"].index("hřbitova") < seen["user"].index("Kam jdeš")
    assert "40 words" in seen["system"]
    assert p == "a girl at a cemetery gate at dusk, " + iai.STYLES["Akvarel"]
    g = iai.gemini_scene_prompt("Rozárka: „Kam jdeš?“", proj, "Akvarel", "Rozárka stála u brány hřbitova.")
    assert "Předchozí děj" in g and "hřbitova" in g


def test_sd_command_size_follows_model(tmp_path):
    def size(name):
        cmd = iai.sd_command(Path("sd"), tmp_path / name, "x", tmp_path / "o.png", "sd-gpu", 1)
        return int(cmd[cmd.index("-W") + 1]), int(cmd[cmd.index("-H") + 1]), cmd[cmd.index("--steps") + 1]

    assert size("sd_turbo.safetensors") == (768, 448, "4")
    assert size("DreamShaper_8_pruned.safetensors") == (768, 448, "24")
    assert size("juggernautXL_v9.safetensors") == (1024, 576, "24")
    assert iai.model_label({}) .startswith("sd-turbo") and iai.model_label({"sd_model": str(tmp_path / "a.gguf")}) == "a.gguf"


def test_download_resumes(tmp_path):
    blob = os.urandom(3_000_000)

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            start = int(self.headers.get("Range", "bytes=0-")[6:].split("-")[0] or 0)
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(blob) - start))
            self.end_headers()
            self.wfile.write(blob[start:])

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        dst = tmp_path / "m" / "model.safetensors"
        dst.parent.mkdir()
        (dst.parent / "model.safetensors.part").write_bytes(blob[:1_000_000])   # přerušené stahování
        iai.download_file(f"http://127.0.0.1:{srv.server_port}/m", dst, log=lambda m: None)
        assert dst.read_bytes() == blob and not (dst.parent / "model.safetensors.part").exists()
    finally:
        srv.shutdown()


def test_czech_prompt_translated_for_stable_diffusion(monkeypatch):
    import free_engines

    monkeypatch.setattr(iai, "_EN_CACHE", {})
    monkeypatch.setattr(iai, "_GOOGLE_PAUSED_UNTIL", 0.0)

    assert iai.needs_english("Dívka stojí v lese u starého hradu")
    assert not iai.needs_english("a girl standing in a forest, watercolor")
    # anglický popis od AI s českými jmény postav se nepřekládá (dřív kvůli háčku šel každý do Googlu)
    assert not iai.needs_english("Šárka and Jiří standing in the dark forest at night, holding a lantern, watercolor")
    assert iai.needs_english("Šárka stojí v temném lese s lucernou a dívá se na hrad")
    assert iai.needs_english("Kočka na střeše")
    calls = []

    def fake(self, text):
        calls.append(text)
        return "A girl stands in the forest"

    monkeypatch.setattr(free_engines.GoogleFreeEngine, "_translate_one", fake)
    assert iai.sd_prompt("Dívka stojí v lese", log=lambda m: None) == "A girl stands in the forest"
    assert iai.sd_prompt("a cat on a roof", log=lambda m: None) == "a cat on a roof" and len(calls) == 1

    def offline(self, text):
        raise OSError("bez internetu")

    monkeypatch.setattr(free_engines.GoogleFreeEngine, "_translate_one", offline)
    monkeypatch.setattr(iai, "_offline_en", lambda t: (_ for _ in ()).throw(RuntimeError("není stažený")))
    msgs = []
    assert iai.sd_prompt("Kočka na střeše", log=msgs.append) == "Kočka na střeše" and "⚠" in msgs[0]
    assert iai.sd_prompt("Dívka stojí v lese", log=msgs.append) == "A girl stands in the forest"  # z paměti

    # Google omezil (429): offline překlad v počítači, Google se pak chvíli nezkouší
    def limited(self, text):
        calls.append("429")
        raise free_engines.EngineError("Google Překladač: služba dočasně omezila počet požadavků (HTTP 429)")

    monkeypatch.setattr(free_engines.GoogleFreeEngine, "_translate_one", limited)
    monkeypatch.setattr(iai, "_offline_en", lambda t: "A dragon over the castle")
    msgs = []
    assert iai.sd_prompt("Drak nad hradem, žlutá obloha", log=msgs.append) == "A dragon over the castle"
    assert any("offline" in m for m in msgs) and calls.count("429") == 1
    assert iai.sd_prompt("Drak nad řekou, večer", log=msgs.append) == "A dragon over the castle"
    assert calls.count("429") == 1                                          # Google se 10 minut nezkouší
    monkeypatch.setattr(iai, "_offline_en", lambda t: (_ for _ in ()).throw(RuntimeError("není stažený")))
    monkeypatch.setattr(free_engines.GeminiEngine, "translate_batch", lambda self, t, m, c: ["A dragon at night"])
    cfg = {"engines": {"gemini": {"api_key": "k"}}}
    assert iai.sd_prompt("Drak v noci, měsíc", log=msgs.append, cfg=cfg) == "A dragon at night"   # nakonec Gemini


def test_gemini_image_overloaded_tries_other_model(monkeypatch):
    import free_engines

    def fake(url, **kw):
        if url.endswith("/models?pageSize=1000"):
            return {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]}
                               for n in ("gemini-9-flash-image", "gemini-9-pro-image")]}
        if "gemini-9-flash-image" in url:
            raise free_engines.EngineError("Gemini: služba je přetížená nebo mimo provoz (HTTP 503).")
        return {"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "image/png", "data": base64.b64encode(png()).decode()}}]}}]}

    monkeypatch.setattr(free_engines, "http_json", fake)
    logs = []
    cfg = {"engines": {"gemini": {"api_key": "k"}}, "gemini_image_model": "gemini-9-flash-image"}
    data, _ext = iai.draw("kočka", "gemini", cfg, log=logs.append)
    assert data and cfg["gemini_image_model"] == "gemini-9-pro-image" and "přetížené" in logs[0]


def test_gemini_image_daily_limit_tries_other_models_then_advises(monkeypatch):
    """Denní limit jednoho kreslicího modelu → jiný model Gemini (má vlastní limit); když dojdou všechny,
    chyba s radou na Copilot a Stable Diffusion (daily=True – okno obálky nabídne přepnutí)."""
    import free_engines

    exhausted = {"gemini-9-flash-preview-image", "gemini-9-flash-image"}

    def fake(url, **kw):
        if url.endswith("/models?pageSize=1000"):
            return {"models": [{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]}
                               for n in ("gemini-9-flash-image", "gemini-9-pro-image", "gemini-9-flash-preview-image")]}
        if any(f"/{m}:" in url for m in exhausted):
            raise free_engines.RateLimited("Gemini: vyčerpaný denní limit bezplatných požadavků", daily=True)
        return {"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "image/png", "data": base64.b64encode(png()).decode()}}]}}]}

    monkeypatch.setattr(free_engines, "http_json", fake)
    logs = []
    cfg = {"engines": {"gemini": {"api_key": "k"}}, "gemini_image_model": "gemini-9-flash-preview-image"}
    data, _ext = iai.draw("kočka", "gemini", cfg, log=logs.append)
    assert data and cfg["gemini_image_model"] == "gemini-9-pro-image" and "denní limit" in logs[0]
    exhausted.add("gemini-9-pro-image")
    with pytest.raises(iai.ImageError) as e:
        iai.draw("kočka", "gemini", cfg, log=logs.append)
    assert e.value.daily and "Microsoft Copilot" in str(e.value) and "Stable Diffusion" in str(e.value)


def test_sd_generate_long_output_does_not_hang(tmp_path, monkeypatch):
    """sd-cli vypisuje při načítání modelu hodně textu – program ho musí číst průběžně, jinak se kreslení zasekne
    (plná roura: sd-cli čeká na zápis, 0 % procesoru). Falešný sd-cli je Python – běží i ve Windows."""
    import threading

    monkeypatch.setenv("APPDATA", str(tmp_path))
    exe = iai.sd_dir() / "sd-cpu" / "sd-cli.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    model = iai.model_path()
    model.parent.mkdir(parents=True)
    model.write_bytes(b"x")
    src = tmp_path / "hotovo.png"
    src.write_bytes(png())
    script = ("import shutil, sys\n"
              "for i in range(60000): print('load tensor model.diffusion_model.input_blocks', i)\n"
              "sys.stdout.write('  |====> | 4/4 - 1.0s/it\\n')\n"
              f"shutil.copyfile({str(src)!r}, sys.argv[1])\n")
    monkeypatch.setattr(iai, "sd_command", lambda exe, model, prompt, out, *a, **k: [sys.executable, "-c", script,
                                                                                    str(out)])
    res, logs = {}, []
    t = threading.Thread(target=lambda: res.setdefault("png", iai.sd_generate("a cat", "sd-cpu", {}, log=logs.append)),
                         daemon=True)
    t.start()
    t.join(60)
    assert res.get("png") == png() and any("4 z 4" in m for m in logs)


def test_own_description_is_a_wish():
    """Vlastní popis čtenáře je přání – AI ho spojí s textem scény; hotové zadání od AI se kreslí rovnou."""
    seen = {}

    def complete(system, user, schema, max_tokens):
        seen["user"] = user
        return {"prompt": "a girl with a lantern in a cemetery"}

    proj = {"outline": {"title": "Les", "characters": []}}
    p = iai.scene_prompt(complete, "Rozárka šla hřbitovem.", proj, "Anime", wish="dívka s lucernou")
    assert "dívka s lucernou" in seen["user"] and "hřbitovem" in seen["user"] and p.startswith("a girl")
    assert "Přání čtenáře" in iai.gemini_scene_prompt("x", proj, "Anime", wish="dívka s lucernou")
    assert not iai.is_ai_prompt({"prompt": "dívka s lucernou"})
    assert iai.is_ai_prompt({"prompt": "x", "prompt_ai": True}) and iai.is_ai_prompt({"prompt": p})


def test_sd_device_from_output():
    """Ze výpisu sd-cli: grafická karta a kolik modelu je v ní (bez příkazového řádku)."""
    out = ("ggml_vulkan: Found 1 Vulkan devices:\nggml_vulkan: 0 = NVIDIA GeForce RTX 3050 (NVIDIA) | uma: 0 | fp16: 1\n"
           "[INFO ] stable-diffusion.cpp:600  - total params memory size = 2380.14MB (VRAM 2380.14MB, RAM 0.00MB): "
           "clip 235.06MB(VRAM), unet 1640.25MB(VRAM)\n")
    t = iai.sd_device(out)
    assert "NVIDIA GeForce RTX 3050" in t and "100 % v grafické kartě" in t and "2,3 GB" in t
    half = out.replace("(VRAM 2380.14MB, RAM 0.00MB)", "(VRAM 1190.07MB, RAM 1190.07MB)")
    assert "50 % v grafické kartě, 50 % v paměti počítače" in iai.sd_device(half)
    cpu = "total params memory size = 2380.14MB (VRAM 0.00MB, RAM 2380.14MB)"
    assert "procesorem" in iai.sd_device(cpu)
    assert iai.sd_device("loading model...") is None


def test_flux_command_files_and_download(tmp_path, monkeypatch):
    """⚡ FLUX.1 schnell: čtyři soubory (model, dekodér, dva textové kodéry), stáhnou se jen chybějící;
    příkaz má --diffusion-model, kodéry, 4 kroky, CFG 1 a bez negativního popisu."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(iai, "ram_gb", lambda: 32.0)                      # dost paměti → plný kodér
    cfg = {"sd_model": iai.FLUX_KEY}
    model = iai.model_path(cfg)
    assert iai.is_flux(model) and "FLUX" in iai.model_label(cfg) and not iai.model_ready(cfg)
    assert "staženo 0 ze 4" in iai.sd_status(cfg)
    got = []

    def fake_download(url, dst, log, cancel, what):
        got.append(dst.name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"x")
        return dst

    monkeypatch.setattr(iai, "download_file", fake_download)
    monkeypatch.setattr(iai, "sd_exe", lambda eng: tmp_path / "sd-cli.exe")
    (iai.flux_dir()).mkdir(parents=True)
    (iai.flux_dir() / "clip_l.safetensors").write_bytes(b"x")          # už stažený se nestahuje znovu
    exe, m = iai.ensure_sd("sd-gpu", cfg, log=lambda s: None)
    assert m == model and sorted(got) == sorted(["flux1-schnell-q4_0.gguf", "ae.safetensors",
                                                  "t5xxl_fp8_e4m3fn.safetensors"])
    assert iai.model_ready(cfg) and "FLUX.1 schnell (kvalitnější, pomalejší) ✓" in iai.sd_status(cfg)
    cmd = iai.sd_command(exe, m, "a knight", tmp_path / "o.png", "sd-gpu", 3)
    s = " ".join(cmd)
    assert f"--diffusion-model {m}" in s and "--clip_l" in s and "--t5xxl" in s and "--vae " in s
    assert "--steps 4" in s and "--cfg-scale 1.0" in s and "--clip-on-cpu" in s and "-n" not in cmd
    assert "-W 896 -H 512" in s and "-m" not in cmd

    own = tmp_path / "vlastni" / "flux1-dev-q4_0.gguf"                 # vlastní FLUX: kodéry ze stažených
    own.parent.mkdir()
    own.write_bytes(b"x")
    cmd = iai.sd_command(exe, own, "x", tmp_path / "o.png", "sd-gpu", 1)
    assert "--steps 20" in " ".join(cmd) and str(iai.flux_dir() / "ae.safetensors") in cmd

    def refuse(url, dst, log, cancel, what):
        raise iai.ImageError(f"{what}: server stažení odmítl (HTTP 401).")

    (iai.flux_dir() / "ae.safetensors").unlink()
    monkeypatch.setattr(iai, "download_file", refuse)
    with pytest.raises(iai.ImageError, match="ručně"):
        iai.ensure_sd("sd-gpu", cfg, log=lambda s: None)

    tried = []

    def gated_original(url, dst, log, cancel, what):                   # originál za přihlášením → kopie
        tried.append(url)
        if len(tried) == 1:
            raise iai.ImageError(f"{what}: server stažení odmítl (HTTP 401).")
        dst.write_bytes(b"x")

    monkeypatch.setattr(iai, "download_file", gated_original)
    iai.ensure_sd("sd-gpu", cfg, log=lambda s: None)
    assert len(tried) == 2 and "black-forest-labs" not in tried[0] + tried[1]
    assert (iai.flux_dir() / "ae.safetensors").is_file()


def test_story_setting_from_outline_or_reader():
    """🌍 Prostředí příběhu: shrnutí z osnovy jde ke každému popisu obrázku; čtenář ho může upravit / doplnit."""
    seen = []

    def complete(system, user, schema, max_tokens):
        seen.append(user)
        return {"prompt": "a girl in a snowy village"}

    proj = {"outline": {"title": "Zima", "synopsis": "Středověká horská vesnice v zimě, chudí lidé, lucerny."},
            "description": "Zadání"}
    assert iai.story_setting(proj).startswith("Středověká horská vesnice")
    iai.scene_prompt(complete, "Rozárka šla ven.", proj, "Komiks")
    assert "Story setting" in seen[-1] and "Středověká horská vesnice" in seen[-1]
    assert "Prostředí příběhu" in iai.gemini_scene_prompt("Rozárka šla ven.", proj, "Komiks")
    proj["picture_setting"] = "Středověká horská vesnice v zimě. Večer, sníh, teplé světlo luceren."
    iai.scene_prompt(complete, "x", proj, "Komiks")
    assert "teplé světlo luceren" in seen[-1]
    proj["picture_setting"] = ""                                     # čtenář prostředí smazal = bez prostředí
    iai.scene_prompt(complete, "x", proj, "Komiks")
    assert "Story setting" not in seen[-1] and "Prostředí" not in iai.gemini_scene_prompt("x", proj, "Komiks")
    assert iai.story_setting({"description": "Jen zadání"}) == "Jen zadání"   # bez osnovy: zadání


def test_write_setting_from_book_text():
    """🤖 Z knihy: AI dostane ukázky textu (první kapitoly víc) a napíše prostředí."""
    seen = []

    def complete(system, user, schema, max_tokens):
        seen.append(user)
        return {"setting": "Horská vesnice v zimě, 15. století."}

    proj = {"outline": {"title": "Zima", "chapters": [{"title": "Sníh"}, {"title": "Les"}, {"title": "Hrad"}]},
            "chapters": [{"text": "Sníh padal na vesnici. " * 400}, {"text": "V lese bylo ticho."},
                         {"text": "Hrad stál na skále. " * 100}]}
    assert iai.write_setting(complete, proj) == "Horská vesnice v zimě, 15. století."
    assert "[Sníh]" in seen[0] and "[Hrad]" in seen[0] and len(seen[0]) < 16000
    with pytest.raises(iai.ImageError):
        iai.write_setting(complete, {"chapters": []})


def test_flux_lite_text_encoder_for_small_ram(tmp_path, monkeypatch):
    """Počítač s 12 GB paměti: úsporný textový kodér T5 (GGUF) místo plného – jinak se počítač zasekne."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(iai, "ram_gb", lambda: 11.9)
    cfg = {"sd_model": iai.FLUX_KEY}
    assert iai.flux_lite(cfg) and not iai.flux_lite({**cfg, "flux_lite": False})
    assert iai.flux_parts(iai.model_path(cfg), cfg)["t5xxl"].name == "t5xxl-Q4_0.gguf"
    assert "úsporný" in iai.sd_status(cfg) and "asi 10 GB" in iai.sd_status(cfg)
    got = []

    def fake_download(url, dst, log, cancel, what):
        got.append(url)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"x")

    monkeypatch.setattr(iai, "download_file", fake_download)
    monkeypatch.setattr(iai, "sd_exe", lambda eng: tmp_path / "sd-cli.exe")
    exe, m = iai.ensure_sd("sd-gpu", cfg, log=lambda s: None)
    assert any(u.endswith("t5xxl-Q4_0.gguf") for u in got) and not any("fp8" in u for u in got)
    cmd = iai.sd_command(exe, m, "x", tmp_path / "o.png", "sd-gpu", 1, cfg=cfg)
    assert str(iai.flux_dir() / "t5xxl-Q4_0.gguf") in cmd
    monkeypatch.setattr(iai, "ram_gb", lambda: None)                        # nejde zjistit → plný
    assert not iai.flux_lite(cfg)


def test_flux_falls_back_to_sd_turbo_when_memory_is_short(tmp_path, monkeypatch):
    """Na FLUX zrovna nestačí paměť → obrázek nakreslí sd-turbo (raději než zaseknutý počítač)."""
    import gpu_guard

    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(gpu_guard, "free_ollama", lambda *a, **k: [])
    monkeypatch.setattr(iai, "ram_gb", lambda: 11.8)
    monkeypatch.setattr(iai, "vram_gb", lambda: (8.0, 7.4))
    cfg = {"sd_model": iai.FLUX_KEY}
    ensured, drawn, logs = [], [], []

    def fake_ensure(engine, c, log, cancel):
        ensured.append(c.get("sd_model"))
        return tmp_path / "sd-cli.exe", iai.model_path(c)

    monkeypatch.setattr(iai, "ensure_sd", fake_ensure)
    monkeypatch.setattr(iai, "_sd_generate", lambda exe, model, *a: drawn.append(model.name) or b"png")

    monkeypatch.setattr(iai, "ram_free_gb", lambda: 6.0)                   # úsporný FLUX se vejde
    assert iai.flux_fits(cfg, "sd-gpu") == (True, "")
    iai.sd_generate("x", "sd-gpu", cfg, log=logs.append)
    assert drawn[-1] == "flux1-schnell-q4_0.gguf"

    monkeypatch.setattr(iai, "ram_free_gb", lambda: 3.0)                   # běží prohlížeč a další programy
    iai.sd_generate("x", "sd-gpu", cfg, log=logs.append)
    assert drawn[-1] == iai.MODEL_NAME and ensured[-1] == "" and "nestačí paměť počítače" in logs[-1]
    assert cfg["sd_model"] == iai.FLUX_KEY                                  # nastavení se nemění

    monkeypatch.setattr(iai, "ram_free_gb", lambda: 6.0)
    monkeypatch.setattr(iai, "vram_gb", lambda: (8.0, 5.0))                # grafiku drží jiný program
    assert "volno jen 5,0 GB" in iai.flux_fits(cfg, "sd-gpu")[1]
    monkeypatch.setattr(iai, "vram_gb", lambda: (4.0, 3.8))                # notebook se 4 GB
    assert "jen 4,0 GB" in iai.flux_fits(cfg, "sd-gpu")[1]
    assert "na FLUX je málo" in iai.machine_note(cfg)
    iai.sd_generate("x", "sd-gpu", {**cfg, "flux_auto": False}, log=logs.append)
    assert drawn[-1] == "flux1-schnell-q4_0.gguf"                           # vypnuté přepínání
    monkeypatch.setattr(iai, "vram_gb", lambda: (8.0, 7.4))
    assert "FLUX poběží úsporně" in iai.machine_note(cfg)
    monkeypatch.setattr(iai, "ram_free_gb", lambda: None)
    monkeypatch.setattr(iai, "vram_gb", lambda: (None, None))              # nejde zjistit → FLUX
    assert iai.flux_fits(cfg, "sd-gpu")[0]


def test_fixed_character_looks(monkeypatch):
    """👤 Pevný vzhled postav: AI ho určí jednou na začátku (postava + obvyklé oblečení), popisy obrázků pak píšou
    jen [Jméno] nebo [Jméno: jiné oblečení] a pohyb; program při kreslení vloží vždy stejnou postavu."""
    calls = []
    proj = {"outline": {"title": "Les", "characters": [{"name": "Rozárka", "description": "dívka"}]},
            "chapters": [{"text": "Rozárka šla lesem s dědou Matějem."}]}

    def complete(system, user, schema, max_tokens):
        calls.append((system, user))
        if system == iai.LOOKS_SYSTEM:
            return {"characters": [
                {"name": "Rozárka", "look": "a slim girl of 12, long red braids.", "clothes": "green dress"},
                {"name": "Matěj Novák", "look": "an old man, grey beard", "clothes": "brown coat"}]}
        return {"prompt": "[Rozárka: hooded dark cloak] running, arms raised, [Matej] kneeling"}

    assert not iai.ensure_looks(complete, {"chapters": proj["chapters"]}, lambda *_: None)  # bez známých postav
    assert iai.ensure_looks(complete, proj, lambda *_: None)
    assert iai.looks(proj)["Rozárka"] == {"look": "a slim girl of 12, long red braids", "clothes": "green dress"}
    assert not iai.ensure_looks(complete, proj, lambda *_: None) and len(calls) == 1  # jen jednou
    p = iai.scene_prompt(complete, "Rozárka šla lesem.", proj, "Komiks")
    assert "[Rozárka]" in calls[-1][1] and "long red braids" in calls[-1][1] and "arms" in calls[-1][1]
    full = iai.apply_looks(p, proj)  # jiné oblečení scény; i bez háčků a jen křestní jméno
    assert full.startswith("(a slim girl of 12, long red braids, wearing hooded dark cloak) running, arms raised")
    assert "green dress" not in full and "(an old man, grey beard, wearing brown coat) kneeling" in full
    assert iai.apply_looks("[Nikdo] sits", proj) == "Nikdo sits"
    assert "long red braids" in iai.gemini_scene_prompt("Rozárka šla lesem.", proj, "Akvarel")
    # úprava textem: Jméno: postava | oblečení
    text = iai.looks_text(proj)
    assert "Rozárka: a slim girl of 12, long red braids | green dress" in text
    assert iai.parse_looks(text + "\nšpatně\n- Jan: boy") == {**iai.looks(proj), "Jan": {"look": "boy", "clothes": ""}}
    # kreslení: [Jméno] → vzhled, do Stable Diffusion jde celý anglický popis
    out = iai.prepare_prompt("[Rozárka] reading a book", "sd-gpu", {}, proj, lambda *_: None)
    assert out == "(a slim girl of 12, long red braids, wearing green dress) reading a book"
    assert iai.prepare_prompt("a forest", "sd-gpu", {}, proj) == "a forest"
    # pro koho je kniha: pro všechny bez nahoty; pro dospělé povoleno, ale ne u dětí a mladistvých
    assert "nude" in iai.sd_negative("a woman bathing", proj) and "decently dressed" in iai.looks_prompt_part(proj)
    proj["audience"] = "adults"
    assert "nude" not in iai.sd_negative("an old man bathing in a river", proj)
    assert "Children and teenagers are always fully clothed" in iai.looks_prompt_part(proj)
    for p in (out, "a boy swimming", "a woman aged 16", "a teenager", "a 15-year-old"):
        assert "nude" in iai.sd_negative(p, proj), p
    exe, model = Path("sd.exe"), Path("sd_turbo.safetensors")
    cmd = iai.sd_command(exe, model, "x", Path("o.png"), "sd-gpu", 1, cfg={"sd_negative": iai.NEGATIVE})
    assert cmd[cmd.index("-n") + 1] == iai.NEGATIVE
    cmd = iai.sd_command(exe, model, "x", Path("o.png"), "sd-gpu", 1)
    assert "nude" in cmd[cmd.index("-n") + 1]
    # vzhled smazaný čtenářem → už se sám neurčuje
    proj["looks"] = {}
    assert not iai.ensure_looks(complete, proj, lambda *_: None)


def test_places_and_reference_cards(monkeypatch):
    """🏠 Místa ({Místo: úhel}) a 🖼 karty postav a míst: Gemini dostane karty jako obrázky, FLUX Kontext jako
    jeden obrázek vedle sebe (-r); jiný model karty přeskočí."""
    import book_images

    proj = {"looks": {"Marie": {"look": "a tall woman, black bob hair", "clothes": "red coat"}},
            "places": {"Kuchyně": {"look": "a small rustic kitchen, wooden table, blue tiles"}}, "images": {}}
    assert iai.parse_places("Kuchyně: small kitchen\nLes: dark forest") == {"Kuchyně": {"look": "small kitchen"},
                                                                         "Les": {"look": "dark forest"}}
    part = iai.looks_prompt_part(proj)
    assert "{Kuchyně}" in part and "[Marie]" in part and "camera angle" in part
    out = iai.apply_looks("[Marie] sitting at the table, {kuchyne: seen from the window, evening}", proj)
    assert out == ("(a tall woman, black bob hair, wearing red coat) sitting at the table, "
                   "(a small rustic kitchen, wooden table, blue tiles, seen from the window, evening)")
    assert iai.prepare_prompt("{Kuchyně} empty", "gemini", {}, proj).startswith("(a small rustic kitchen")
    # karty: bez obrázku žádné; pak podle [Jméno] / {Místo}, jinak podle jmen v textu scény
    assert iai.ref_targets("[Marie] waves", "", proj) == []
    iai.set_ref(proj, "char", "Marie", book_images.add_image(proj, png((200, 0, 0)), "png"))
    iai.set_ref(proj, "place", "Kuchyně", book_images.add_image(proj, png((0, 0, 200), (96, 54)), "png"))
    assert set(proj["images"]) == book_images.used_names(proj)  # karty se při ukládání nesmažou
    assert iai.ref_targets("[Marie] waves, {Kuchyně}", "", proj) == [("char", "Marie"), ("place", "Kuchyně")]
    assert iai.ref_targets("a woman cooks", "Marii bylo v kuchyni teplo.", proj) == [("char", "Marie"),
                                                                                     ("place", "Kuchyně")]
    assert iai.ref_targets("a dog", "Pes spal.", proj) == []
    imgs = iai.ref_images(proj, iai.ref_targets("[Marie]", "", proj))
    assert [(k, n) for k, n, _d in imgs] == [("char", "Marie")]
    assert "back view" in iai.ref_prompt("char", "Marie", proj, "Komiks") and "black bob" in \
        iai.ref_prompt("char", "Marie", proj, "Komiks")
    assert "no people" in iai.ref_prompt("place", "Kuchyně", proj, "Komiks")
    # Gemini: karty jako obrázky před textem
    sent = {}

    def fake_http(url, data=None, **k):
        sent["body"] = data
        return {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(png()).decode()}}]}}]}

    import free_engines
    monkeypatch.setattr(free_engines, "http_json", fake_http)
    cfg = {"engines": {"gemini": {"api_key": "x"}}, "refs": iai.ref_images(proj, [("char", "Marie"),
                                                                                  ("place", "Kuchyně")])}
    iai.draw("a woman cooking", "gemini", cfg, lambda *_: None)
    parts = sent["body"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/png" and len(parts) == 3
    assert "Image 1: character „Marie“" in parts[2]["text"] and "Image 2: place „Kuchyně“" in parts[2]["text"]
    iai.draw("make the coat green", "gemini", {**cfg, "refs_edit": True}, lambda *_: None)
    assert sent["body"]["contents"][0]["parts"][-1]["text"] == "make the coat green"
    # FLUX Kontext: model, kroky, referenční obrázek
    kcfg = {"sd_model": iai.KONTEXT_KEY}
    assert iai.is_kontext(iai.model_path(kcfg)) and iai.can_use_refs("sd-gpu", kcfg)
    assert not iai.can_use_refs("sd-gpu", {}) and iai.can_use_refs("gemini", {})
    assert iai.flux_files(kcfg)["model"] == iai.KONTEXT_FILE and "Kontext" in iai.model_label(kcfg)
    cmd = iai.sd_command(Path("sd.exe"), iai.model_path(kcfg), "p", Path("o.png"), "sd-gpu", 1,
                         cfg={**kcfg, "ref_path": "karty.png"})
    assert cmd[cmd.index("-r") + 1] == "karty.png" and cmd[cmd.index("--steps") + 1] == str(iai.KONTEXT_STEPS)
    assert "-r" not in iai.sd_command(Path("sd.exe"), iai.model_path({"sd_model": iai.FLUX_KEY}), "p",
                                      Path("o.png"), "sd-gpu", 1, cfg={"ref_path": "karty.png"})
    from PIL import Image
    with Image.open(io.BytesIO(iai.stitch_refs([png(size=(64, 36)), png(size=(32, 32))], 100))) as im:
        assert im.size == (178 + 100, 100)
    assert "left to right: the person Marie, the place Kuchyně" in iai.kontext_prompt("x", cfg["refs"])


def test_describe_card_from_image():
    """📝 Popis z obrázku: AI s obrázkem karty vrátí vzhled | oblečení (postava) nebo popis místa."""
    seen = {}

    def vision(system, text, schema, max_tokens, image):
        seen.update(system=system, text=text, image=image, schema=schema)
        if "character designer" in system:
            return {"look": "a tall woman, black bob hair, green eyes.", "clothes": "red wool coat"}
        return {"look": "small rustic kitchen, wooden table, blue tiles"}

    data = png()
    assert iai.describe_card(vision, "char", "Marie", data) == {"look": "a tall woman, black bob hair, green eyes",
                                                                "clothes": "red wool coat"}
    assert seen["image"] == data and "Marie" in seen["text"] and "clothes" in seen["schema"]["properties"]
    assert iai.describe_card(vision, "place", "Kuchyně", data) == {"look": "small rustic kitchen, wooden table, "
                                                                           "blue tiles"}
    assert "Ignore any people" in seen["system"]
    with pytest.raises(iai.ImageError):
        iai.describe_card(lambda *a: {"look": ""}, "char", "X", data)


def test_ollama_gets_image_parts(monkeypatch):
    import free_engines as fe

    eng = fe.OllamaEngine("čeština", "http://localhost:11434", "gemma3:4b")
    sent = {}
    monkeypatch.setattr(eng, "_chat_stream", lambda body, expect: sent.setdefault("body", body) and {
        "message": {"content": "{\"look\": \"x\"}"}, "done_reason": "stop"})
    import gpu_guard
    monkeypatch.setattr(gpu_guard, "acquire", lambda *a, **k: None)
    monkeypatch.setattr(gpu_guard, "release", lambda *a, **k: None)
    eng._complete_once("sys", [{"inline_data": {"mime_type": "image/png", "data": "QUJD"}}, {"text": "Popiš"}],
                       {"type": "object"})
    msg = sent["body"]["messages"][1]
    assert msg["images"] == ["QUJD"] and msg["content"] == "Popiš"


def test_looks_from_outline_without_ai(monkeypatch):
    """📖 Z osnovy: postavy z osnovy (jméno + popis) a jména z vícehlasé audioknihy, bez AI; česky psaný vzhled
    se pro Stable Diffusion přeloží."""
    proj = {"outline": {"characters": [{"name": "Rozárka", "description": "dívka s rudými copy, zelené šaty"},
                                       {"name": "Jan", "description": ""}]},
            "audio_cast": {"chars": {"Děda Matěj": {"gender": "m"}}},
            "looks": {"Jan": {"look": "a tall boy", "clothes": ""}}}
    added, bare = iai.looks_from_outline(proj)
    assert added == {"Rozárka": {"look": "dívka s rudými copy, zelené šaty", "clothes": ""}}
    assert bare == ["Děda Matěj"]  # Jan už vzhled má
    proj["looks"].update(added)
    monkeypatch.setattr(iai, "to_english", lambda text, log=None, cfg=None: text.replace(
        "dívka s rudými copy, zelené šaty", "a girl with red braids, green dress"))
    out = iai.prepare_prompt("[Rozárka] running", "sd-gpu", {}, proj, lambda *_: None)
    assert out == "(a girl with red braids, green dress) running"


def test_rooms_of_flat_and_house():
    """🚪 Místnosti: „Byt – koupelna“ = popis bytu + koupelny; {Koupelna} najde jedinou koupelnu."""
    import image_ai as iai

    p = {"places": {"Byt": {"look": "modern flat, white walls"}}}
    assert iai.add_rooms(p, "byt", ["koupelna", "kuchyň"]) == ["Byt – koupelna", "Byt – kuchyň"]
    assert iai.add_rooms(p, "Byt", ["koupelna"]) == []
    assert iai.add_rooms(p, "Dům", iai.HOMES["Dům"])[:2] == ["Dům", "Dům – obývák"]
    pl = iai.places(p)
    assert iai.place_parent("Byt – koupelna", pl) == "Byt" and iai.place_parent("Byt", pl) is None
    assert iai.place_look(pl, "Byt – koupelna").startswith("modern flat, white walls, bathroom")
    assert "white walls" in iai.apply_looks("{Byt - koupelna: ráno}", p) and "ráno" in iai.apply_looks("{Byt/koupelna: ráno}", p)
    assert "family house" in iai.apply_looks("{Dům – garáž}", p)
    assert "bathroom" in iai.apply_looks("{Dům – koupelna}", p) and "family house" in iai.apply_looks("{Dům – koupelna}", p)
    p["places"].pop("Dům – koupelna")
    assert "modern flat" in iai.apply_looks("{koupelna}", p)                    # jediná koupelna
    assert "Byt – koupelna" in iai.looks_prompt_part(p) and "modern flat, white walls, bathroom" in iai.looks_prompt_part(p)
    assert "white walls" in iai.ref_prompt("place", "Byt – kuchyň", p, "")
    p["images"], p["place_refs"] = {"x.jpg": "eA=="}, {"Byt – kuchyň": "x.jpg"}
    assert iai.ref_targets("{kuchyň}", "", p) == [("place", "Byt – kuchyň")]


def test_rooms_of_restaurant_office_school_hospital_cinema():
    import image_ai as iai

    p = {}
    added = iai.add_rooms(p, "Restaurace", ["kuchyň", "bar"])
    assert added == ["Restaurace", "Restaurace – kuchyň", "Restaurace – bar"]
    assert "professional restaurant kitchen" in p["places"]["Restaurace – kuchyň"]["look"]  # ne kuchyň bytu
    assert "restaurant interior" in iai.apply_looks("{Restaurace – bar}", p)
    iai.add_rooms(p, "Dům", ["kuchyň"])
    assert "sink under the window" in p["places"]["Dům – kuchyň"]["look"]
    for area in ("Kancelář", "Škola", "Nemocnice", "Kino"):
        rooms = iai.area_default_rooms(area)
        assert rooms and set(rooms) == set(iai.AREA_ROOMS[area])
    assert iai.area_default_rooms("dům") == iai.HOMES["Dům"] and "Kino" in iai.PLACE_PRESETS
    assert iai.add_rooms(p, "Kino", ["sál"])[0] == "Kino" and "cinema" in iai.apply_looks("{Kino – sál}", p)


def test_up_to_four_place_cards():
    """🖼 Na jednom obrázku až 4 karty míst (a 3 postavy) – Gemini dostane i pokyn, jak je spojit."""
    import image_ai as iai

    names = ["Byt – obývák", "Byt – chodba", "Byt – kuchyň", "Ulice", "Park"]
    p = {"places": {n: {"look": n} for n in names}, "images": {f"{i}.jpg": "eA==" for i in range(5)},
         "place_refs": {n: f"{i}.jpg" for i, n in enumerate(names)}}
    prompt = "{Byt – obývák} " + " ".join("{" + n + "}" for n in names) + " {Ulice}"
    got = iai.ref_targets(prompt, "", p)
    assert got == [("place", n) for n in names[:4]] and iai.MAX_PLACE_REFS == 4
    text = iai.gemini_refs_prompt("x", [(k, n, b"") for k, n in got])
    assert "Several places" in text and "Image 4: place „Ulice“" in text
    assert "Several places" not in iai.gemini_refs_prompt("x", [("place", "Ulice", b"")])


def test_place_tree_move_rename_and_ambiguous_rooms():
    """🗂 Strom míst: místnosti pod bytem / domem, přesun místnosti, přejmenování i v popisech obrázků,
    a upozornění na {Koupelna}, když jsou koupelny dvě."""
    import image_ai as iai

    p = {"places": {}, "comic": {"chapters": {"0": {"panels": [{"prompt": "Petr in {Koupelna: at the mirror}"},
                                                                {"prompt": "{Byt – Koupelna}, morning"}]}}},
         "film": {"scenes": {"0": {"list": [{"prompt": "{Byt – Kuchyň}"}]}}}}
    iai.add_rooms(p, "Byt", ["Koupelna", "Kuchyň"])
    iai.add_rooms(p, "Dům", ["Koupelna"])
    iai.add_place_presets(p, ["Park"])
    tree = dict(iai.place_tree(p))
    assert tree["Byt"] == ["Byt – Koupelna", "Byt – Kuchyň"] and tree["Dům"] == ["Dům – Koupelna"]
    assert tree["Park"] == []
    amb = iai.ambiguous_places("a {Koupelna} and {Byt – Koupelna} and {Park}", p)
    assert amb == [("Koupelna", ["Byt – Koupelna", "Dům – Koupelna"])]
    assert not iai.ambiguous_places("{Kuchyň}", p)                               # kuchyň je jen jedna
    p["place_refs"] = {"Byt – Kuchyň": "img1"}
    assert iai.move_room(p, "Byt – Kuchyň", "Dům") == "Dům – Kuchyň"
    assert "Dům – Kuchyň" in p["places"] and p["place_refs"] == {"Dům – Kuchyň": "img1"}
    assert p["film"]["scenes"]["0"]["list"][0]["prompt"] == "{Dům – Kuchyň}"     # popis obrázku se přejmenoval
    assert iai.move_room(p, "Byt – Koupelna", "Dům") is None                      # dům už koupelnu má
    assert iai.rename_place(p, "Byt", "Podkroví")                                 # i s místnostmi
    assert "Podkroví – Koupelna" in p["places"] and "Byt" not in p["places"]
    panels = p["comic"]["chapters"]["0"]["panels"]
    assert panels[1]["prompt"] == "{Podkroví – Koupelna}, morning" and "{Koupelna: at the mirror}" in panels[0]["prompt"]
    assert not iai.rename_place(p, "Park", "dům")                                 # jméno už má jiné místo
    assert iai.remove_place(p, "Podkroví") == ["Podkroví", "Podkroví – Koupelna"]
    assert set(p["places"]) == {"Dům", "Dům – Koupelna", "Dům – Kuchyň", "Park"}


def test_item_place_fix_prompt_and_assign():
    """📍 Místo okénka: vlastní místo platí v popisu obrázku, bez něj se převezme od předchozího okénka
    a nejasná {Koupelna} se upřesní podle domu; AI místa přiřadí jen ze seznamu."""
    import image_ai as iai

    p = {"places": {}}
    iai.add_rooms(p, "Byt", ["Koupelna", "Kuchyň"])
    iai.add_rooms(p, "Dům", ["Koupelna", "Obývák"])
    style = iai.STYLES["Komiks"]
    items = [{"prompt": "Petr walks in, {Dům – Obývák}"}, {"prompt": f"Petr at the mirror in {{Koupelna}}, {style}"},
             {"prompt": "Petr cooks"}, {}]
    assert iai.item_place(p, items, 0) == ("Dům – Obývák", True)
    assert iai.item_place(p, items, 2) == ("Dům – Obývák", False)               # scéna pokračuje
    # bez vlastního místa: {Koupelna} → koupelna domu, kde byl předchozí obrázek
    assert iai.fix_prompt_places(items[1]["prompt"], p, items, 1).startswith("Petr at the mirror in {Dům – Koupelna}")
    assert iai.fix_prompt_places("Petr cooks", p, items, 2) == "Petr cooks"     # převzaté místo se nevnucuje
    assert "{Dům – Obývák}" in iai.place_hint(p, items, 2) and "never a room of another home" in iai.place_hint(p, items, 2)
    # vlastní místo: nahradí jiné místo (úhel pohledu zůstane), nebo se doplní před styl
    assert iai.set_item_place(p, items, 1, "Byt – Koupelna")
    assert items[1]["prompt"] == f"Petr at the mirror in {{Byt – Koupelna}}, {style}" and items[1]["place_manual"]
    assert "PLACE of this picture (fixed): {Byt – Koupelna}" in iai.place_hint(p, items, 1)
    assert "Místo obrázku: Byt – Koupelna (" in iai.place_hint(p, items, 1, gemini=True)
    items[2]["prompt"] = f"Petr cooks, {style}"
    iai.set_item_place(p, items, 2, "Byt – Kuchyň", manual=False)
    assert items[2]["prompt"] == f"Petr cooks, {{Byt – Kuchyň}}, {style}" and "place_manual" not in items[2]
    items[0]["prompt"] = "{Koupelna: from the door}"
    iai.set_item_place(p, items, 0, "Dům – Koupelna")
    assert items[0]["prompt"] == "{Dům – Koupelna: from the door}"
    assert [n for _l, n in iai.place_choices(p)] == ["Byt", "Byt – Koupelna", "Byt – Kuchyň", "Dům", "Dům – Koupelna",
                                                     "Dům – Obývák"]
    assert iai.place_label("Dům – Koupelna") == "Dům › Koupelna"
    # přejmenování a odebrání místa jde i do 📍 okének
    p["comic"] = {"chapters": {"0": {"panels": items}}}
    assert iai.rename_place(p, "Dům", "Chalupa") and items[0]["place"] == "Chalupa – Koupelna"
    iai.remove_place(p, "Chalupa")
    assert "place" not in items[0] and items[1]["place"] == "Byt – Koupelna"
    # 🤖 přiřazení míst: jen místa ze seznamu (i bez háčků), po dávkách s předchozím místem
    asked = []

    def complete(system, user, schema, max_tokens):
        asked.append(user)
        return {"places": [{"n": 1, "place": "byt – koupelna"}, {"n": 2, "place": "Vesmírná loď"},
                           {"n": 3, "place": "Kuchyn"}, {"n": 99, "place": "Byt"}]}

    got = iai.assign_places(complete, p, ["Petr se myje.", "Letí.", "Vaří."], log=lambda m: None)
    assert got == ["Byt – Koupelna", None, "Byt – Kuchyň"]
    assert "- Byt – Koupelna" in asked[0] and "1. Petr se myje." in asked[0]
    iai.ASSIGN_BATCH, old = 2, iai.ASSIGN_BATCH
    try:
        asked.clear()
        iai.assign_places(complete, p, ["a", "b", "c"], log=lambda m: None)
        assert len(asked) == 2 and "Předchozí obrázek se odehrával v: Byt – Koupelna" in asked[1]
    finally:
        iai.ASSIGN_BATCH = old
    assert iai.assign_places(lambda *a: {"prompt": "x"}, p, ["a"]) == [None]   # jiná odpověď nevadí


@pytest.mark.parametrize("key", list(iai.EXTRA_MODELS))
def test_extra_models_download_and_command(tmp_path, monkeypatch, key):
    """🌟 Z-Image-Turbo / FLUX.2 klein 4B: model + kodér Qwen3 + dekodér; stáhnou se jen chybějící, příkaz má --llm,
    ne kodéry FLUX.1 (CLIP, T5); starší program Stable Diffusion se aktualizuje."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    m = iai.EXTRA_MODELS[key]
    cfg = {"sd_model": key}
    assert iai.extra_key(cfg) == key and m["label"] == iai.model_label(cfg) and not iai.model_ready(cfg)
    assert "Apache 2.0" in m["license"] and "staženo 0 ze 3" in iai.sd_status(cfg)
    model = iai.model_path(cfg)
    assert iai.extra_key(model) == key and not iai.is_flux(model)       # FLUX.2 klein není FLUX.1 (CLIP + T5)
    got = []

    def fake_download(url, dst, log, cancel, what):
        assert "huggingface.co/" in url and "black-forest-labs/" not in url   # bez přihlášení
        got.append(dst.name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"x")
        return dst

    exe = tmp_path / "sd-gpu" / "sd-cli.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"x")
    os.utime(exe, (iai.EXTRA_SINCE - 10, iai.EXTRA_SINCE - 10))       # stažený před podporou nových modelů
    updated = []
    monkeypatch.setattr(iai, "download_file", fake_download)
    monkeypatch.setattr(iai, "sd_exe", lambda eng: exe)
    monkeypatch.setattr(iai, "download_sd", lambda eng, log: updated.append(eng) or exe)
    if m["files"]["vae"][0] == "ae.safetensors":                      # dekodér FLUX.1 už stažený se použije
        iai.flux_dir().mkdir(parents=True)
        (iai.flux_dir() / "ae.safetensors").write_bytes(b"x")
    e, mp = iai.ensure_sd("sd-gpu", cfg, log=lambda s: None)
    assert updated == ["sd-gpu"] and mp == model
    assert sorted(got) == sorted(f[0] for r, f in m["files"].items() if not (r == "vae" and f[0] == "ae.safetensors"))
    assert iai.model_ready(cfg) and "✓" in iai.sd_status(cfg)
    refs = [str(tmp_path / "k1.png"), str(tmp_path / "k2.png")]
    cmd = iai.sd_command(e, mp, "a knight", tmp_path / "o.png", "sd-gpu", 3, cfg={**cfg, "ref_paths": refs})
    s = " ".join(cmd)
    parts = iai.extra_parts(key)
    assert f"--diffusion-model {mp}" in s and f"--llm {parts['llm']}" in s and f"--vae {parts['vae']}" in s
    assert "--clip_l" not in s and "--t5xxl" not in s and "--offload-to-cpu" in s and "-n" not in cmd
    assert " ".join(m["args"]) in s and "-W 896 -H 512" in s
    assert cmd.count("-r") == 2                                         # karty každá zvlášť
    assert iai.can_use_refs("sd-gpu", cfg) is m["refs"] and iai.can_use_refs("gemini", cfg)
    portrait = iai.sd_command(e, mp, "x", tmp_path / "o.png", "sd-gpu", 1, cfg={**cfg, "portrait": True})
    assert "-W 512 -H 896" in " ".join(portrait)


def test_extra_model_memory_check(monkeypatch):
    monkeypatch.setattr(iai, "ram_free_gb", lambda: 3.0)
    monkeypatch.setattr(iai, "vram_gb", lambda: (8.0, 7.5))
    ok, why = iai.flux_fits({"sd_model": "z-image-turbo"}, "sd-gpu")
    assert not ok and "Z-Image-Turbo" in why and "paměť počítače" in why
    monkeypatch.setattr(iai, "ram_free_gb", lambda: 8.0)
    assert iai.flux_fits({"sd_model": "flux2-klein-4b"}, "sd-gpu") == (True, "")
    monkeypatch.setattr(iai, "vram_gb", lambda: (4.0, 3.5))
    ok, why = iai.flux_fits({"sd_model": "flux2-klein-4b"}, "sd-gpu")
    assert not ok and "FLUX.2 klein 4B" in why


def test_download_sd_writes_version(tmp_path, monkeypatch):
    """Stažení programu Stable Diffusion: soubor z první verze, která ho má, a verze.txt (dřív padalo chybou)."""
    import json
    import zipfile

    import free_engines

    monkeypatch.setenv("APPDATA", str(tmp_path))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("sd-cli.exe", b"exe")
    releases = [{"tag_name": "master-1353-new", "assets": []},
                {"tag_name": "master-1352-400a530", "assets": [
                    {"name": "sd-master-1352-400a530-bin-win-vulkan-x64.zip", "size": 1, "browser_download_url": "z"}]}]
    monkeypatch.setattr(free_engines, "http_request",
                        lambda url, **k: json.dumps(releases) if "api.github" in url else buf.getvalue())
    exe = iai.download_sd("sd-gpu", log=lambda s: None)
    assert exe.name == "sd-cli.exe" and (iai.sd_dir() / "sd-gpu" / "verze.txt").read_text() == "master-1352-400a530"
    assert not iai.sd_too_old("sd-gpu")


def test_klein_draws_with_each_card_as_reference(tmp_path, monkeypatch):
    """FLUX.2 klein 4B: karty postav a míst jdou sd-cli každá jako -r, zadání říká, co je který obrázek."""
    import subprocess

    seen = {}

    class Proc:
        returncode = 0

        def __init__(self, cmd, **k):
            seen["cmd"] = cmd
            seen["refs"] = [Path(cmd[i + 1]).read_bytes() for i, x in enumerate(cmd) if x == "-r"]
            Path(cmd[cmd.index("-o") + 1]).write_bytes(png())
            self.stdout = io.BytesIO(b"")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(subprocess, "Popen", Proc)
    a, b = png((1, 2, 3)), png((4, 5, 6))
    cfg = {"sd_model": "flux2-klein-4b", "refs": [("char", "Marie", a), ("place", "Kuchyně", b)]}
    model = iai.model_path(cfg)
    iai._sd_generate(tmp_path / "sd-cli.exe", model, "a woman cooking", "sd-gpu", lambda *_: None, None, 1, cfg)
    assert seen["refs"] == [a, b]
    prompt = seen["cmd"][seen["cmd"].index("-p") + 1]
    assert "Image 1: character „Marie“" in prompt and "a woman cooking" in prompt
    iai._sd_generate(tmp_path / "sd-cli.exe", model, "make the coat green", "sd-gpu", lambda *_: None, None, 1,
                     {**cfg, "refs_edit": True})
    assert seen["cmd"][seen["cmd"].index("-p") + 1] == "make the coat green"
