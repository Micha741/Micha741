"""Obrázkový film (obrázková audiokniha): kapitola = jedno video MP4.

Obraz: scény s obrázky z knihy (nebo vybranými) s pomalým pohybem kamery (Ken Burns) a prolínáním,
zvuk: audiokniha (i více hlasy), titulky: měkké v MP4 + soubor .srt. Video kóduje FFmpeg (stáhne se sám).

Scény kapitoly se ukládají do knihy: project["film"]["scenes"][str(index kapitoly)] =
{"hash": otisk textu, "list": [{"start": číslo odstavce, "image": název obrázku v knize nebo None}]}.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import audiobook as ab
import book_images
import cast as cs

FPS = 25
SCENE_WORDS = 150  # bez nového obrázku se kamera „přestřihne“ asi po minutě řeči
SIZES = {"720p": (1280, 720), "1080p": (1920, 1080)}
SOURCE_SCALE = 1.25  # zdrojový obraz je větší než výstup – kamera má kam jet
XFADE = 0.8  # s prolínání scén
FADE_IN, FADE_OUT = 0.6, 1.0
FFMPEG_URLS = ("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
               "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip")
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class FilmError(Exception):
    pass


# ------------------------------------------------------------------ ⏩ tempo a 📝 zkrácený film
TEMPOS = {"": "vypnuto – jako dosud", "balanced": "svižné", "fast": "rychlé – jen hlavní děj"}
TEMPO_SCENE_WORDS = {"": SCENE_WORDS, "balanced": 250, "fast": 400}
SHORT_RATIOS = {2: "na polovinu", 3: "na třetinu", 5: "na pětinu"}
SHORT_CHARS = 9000  # dlouhá kapitola se zkracuje po částech


def tempo(project: dict | None) -> str:
    """⏩ Tempo komiksu a filmu: "" = vypnuto (jako dosud), "balanced" = svižné, "fast" = jen hlavní děj."""
    t = (project or {}).get("tempo") or ""
    return t if t in TEMPOS else ""


def scene_words(project: dict | None) -> int:
    return TEMPO_SCENE_WORDS[tempo(project)]


def prev_picture_hint(project: dict | None, items: list[dict], k: int) -> str:
    """⏩ Tempo: AI, která píše popis obrázku, uvidí popis předchozího obrázku – ať nakreslí jiný okamžik."""
    if not tempo(project) or not 0 < k <= len(items):
        return ""
    prev = (items[k - 1].get("prompt") or "").strip()
    return ("\n\nPrevious picture (already drawn – draw a NEW moment that moves the story on, with a different "
            f"composition, not the same situation again): {prev[:400]}") if prev else ""


def short_on(project: dict | None) -> bool:
    """📝 Zkrácený film: vypravěč čte zkrácené převyprávění kapitoly (od AI, jde upravit), ne celý text."""
    return bool(((project or {}).get("film") or {}).get("short"))


def short_ratio(project: dict | None) -> int:
    r = ((project or {}).get("film") or {}).get("short_ratio") or 3
    return r if r in SHORT_RATIOS else 3


def short_entry(project: dict, ci: int) -> dict | None:
    return (((project.get("film") or {}).get("short_text") or {}).get(str(ci))) or None


def short_paras(project: dict, ci: int) -> list[str]:
    e = short_entry(project, ci)
    return [p for p in (e or {}).get("paras") or [] if p.strip()]


def short_outdated(project: dict, ci: int) -> bool:
    """Text kapitoly se od zkrácení změnil (zkrácený text zůstal, jak byl)."""
    e = short_entry(project, ci)
    return bool(e) and e.get("hash") != cs.text_hash(ab.chapter_texts(project)[ci][1])


def set_short(project: dict, ci: int, paras: list[str]) -> None:
    paras = [p.strip() for p in paras if p.strip()]
    store = project.setdefault("film", {}).setdefault("short_text", {})
    if paras:
        store[str(ci)] = {"hash": cs.text_hash(ab.chapter_texts(project)[ci][1]), "paras": paras}
    else:
        store.pop(str(ci), None)


def short_partial(project: dict, ci: int, ratio: int | None = None) -> dict | None:
    """Rozepsané zkrácení kapitoly (AI zastavená uprostřed): {"done", "chunks", "ratio", "paras"}, nebo None.
    Platí jen pro stejný text kapitoly a stejnou délku zkrácení."""
    e = short_entry(project, ci)
    part = (e or {}).get("partial")
    if not part or short_outdated(project, ci) or (ratio is not None and part.get("ratio") != ratio):
        return None
    return {**part, "paras": list(e.get("paras") or [])}


def set_short_partial(project: dict, ci: int, paras: list[str], done: int, chunks: int, ratio: int) -> None:
    """Průběžně uloží rozepsané zkrácení (po každé hotové části kapitoly)."""
    set_short(project, ci, paras)
    e = short_entry(project, ci)
    if e:
        e["partial"] = {"done": done, "chunks": chunks, "ratio": ratio}


def missing_short(project: dict, chapters) -> list[int]:
    """Kapitoly, které ve zkráceném filmu ještě nemají (celý) zkrácený text."""
    return [ci for ci in chapters if not short_paras(project, ci) or (short_entry(project, ci) or {}).get("partial")]


SHORT_SYSTEM = (
    "Jsi scenárista. Převyprávěj úryvek kapitoly knihy zkráceně pro vypravěče obrázkového filmu. Zachovej hlavní "
    "děj v pořadí, jak jde, a důležité repliky jako přímou řeč v uvozovkách „…“ (ať je mohou číst hlasy postav). "
    "Vynech popisy, úvahy, vedlejší odbočky a opakování; každý odstavec musí posunout děj dál a nic, co už zaznělo, "
    "neopakuj. Nepřidávej žádné nové postavy ani děj, který v úryvku není. Piš plynule v jazyce knihy, v minulém čase jako vypravěč, bez nadpisů a bez poznámek. "
    "Vrať JSON {\"paragraphs\": [odstavce]} – krátké odstavce o 1 až 4 větách.")
SHORT_SCHEMA = {"type": "object", "properties": {"paragraphs": {"type": "array", "items": {"type": "string"}}},
                "required": ["paragraphs"]}


def ai_short(project: dict, ci: int, complete, ratio: int | None = None, log=print, cancel=None,
             resume: dict | None = None, on_part=None) -> list[str]:
    """📝 Zkrácené převyprávění kapitoly od AI (asi na 1/ratio délky) – odstavce pro vypravěče filmu.
    on_part(odstavce, hotovo_částí, částí) = po každé části; resume = {"done": n, "paras": [...]} – pokračovat."""
    ratio = ratio or short_ratio(project)
    _t, paras = ab.chapter_texts(project)[ci]
    chunks, cur = [], []
    for p in paras:
        if cur and sum(len(x) for x in cur) + len(p) > SHORT_CHARS:
            chunks.append(cur)
            cur = []
        cur.append(p)
    if cur:
        chunks.append(cur)
    chars = "\n".join(f"- {c.get('name')}: {c.get('description', '')}"
                      for c in (project.get("outline") or {}).get("characters") or [] if c.get("name"))
    out: list[str] = []
    skip = 0
    if resume and 0 < int(resume.get("done") or 0) < len(chunks) and resume.get("paras"):
        skip, out = int(resume["done"]), list(resume["paras"])
        log(f"   ↪ pokračuji od části {skip + 1}/{len(chunks)}")
    for n, part in enumerate(chunks, 1):
        if n <= skip:
            continue
        if cancel is not None and cancel.is_set():
            raise FilmError("Zastaveno.")
        if len(chunks) > 1:
            log(f"   📝 část {n}/{len(chunks)}…")
        words = max(30, sum(len(x.split()) for x in part) // ratio)
        user = (f"Kniha: {(project.get('outline') or {}).get('title', '')}\n"
                + (f"Postavy:\n{chars}\n\n" if chars else "")
                + (f"Zkrácený text předchozí části (už zazněl – neopakuj ho, navaž):\n{' '.join(out)[-1500:]}\n\n"
                   if out else "")
                + f"Zkrať na asi {words} slov.\n\nÚryvek:\n" + "\n\n".join(part))
        res = complete(SHORT_SYSTEM, user, SHORT_SCHEMA, 8000) or {}
        out += [p.strip() for p in res.get("paragraphs") or [] if isinstance(p, str) and p.strip()]
        if on_part is not None and n < len(chunks) and out:
            on_part(list(out), n, len(chunks))
    if not out:
        raise FilmError("AI nevrátila zkrácený text.")
    return out


# ------------------------------------------------------------------ text a obrázky kapitoly
def chapter_items(project: dict, ci: int) -> tuple[str, list[str], list[tuple[int, str]]]:
    """(název, odstavce jako v audioknize, [(číslo odstavce, obrázek)]) – obrázek patří k odstavci za ním.
    📝 Zkrácený film: odstavce zkráceného textu, obrázky z knihy na odpovídajících místech."""
    title, paras, images = _book_items(project, ci)
    short = short_paras(project, ci) if short_on(project) else []
    if not short:
        return title, paras, images
    n, m = max(1, len(paras)), len(short)
    return title, short, [(min(m - 1, k * m // n), name) for k, name in images]


def _book_items(project: dict, ci: int) -> tuple[str, list[str], list[tuple[int, str]]]:
    title, paras = ab.chapter_texts(project)[ci]
    ch = project["chapters"][ci]
    names = [n for n in book_images.IMG_RE.findall(ch.get("html") or "") if (project.get("images") or {}).get(n)]
    if not names:
        return title, paras, []
    text = (ch.get("text") or "").replace("[[STRANA]]", "")
    marks, k, pending = [], 0, 0
    for raw in re.split(r"\n\s*\n", text):
        parts = raw.split("[obrázek]")
        if not "".join(parts).strip():  # odstavec jen s obrázkem → patří k dalšímu odstavci
            pending += len(parts) - 1
            continue
        here = later = 0
        for j in range(1, len(parts)):  # obrázek až za textem odstavce patří k dalšímu odstavci
            if "".join(parts[:j]).strip() and not "".join(parts[j:]).strip():
                later += 1
            else:
                here += 1
        marks += [k] * (pending + here)
        pending = later
        k += 1
    marks += [max(0, k - 1)] * pending  # obrázky na konci kapitoly
    if len(marks) != len(names):  # text a HTML nesedí – obrázky rovnoměrně po kapitole
        n = max(1, len(paras))
        marks = [min(n - 1, round(i * n / len(names))) for i in range(len(names))]
    return title, paras, list(zip(marks, names))


def default_scenes(paras: list[str], images: list[tuple[int, str]], cover: str | None = None,
                   words_per: int = SCENE_WORDS) -> list[dict]:
    """Nová scéna u každého obrázku a po asi words_per slovech (⏩ tempo); scéna bez nového obrázku drží předchozí."""
    at: dict[int, str] = {}
    for p, name in images:  # víc obrázků u jednoho odstavce → další dostanou následující odstavce
        while p in at and p < len(paras) - 1:
            p += 1
        at.setdefault(p, name)
    scenes, cur, words = [], cover, 0
    for i, p in enumerate(paras):
        new = i in at
        if new:
            cur = at[i]
        if i == 0 or new or words >= words_per:
            if scenes and scenes[-1]["start"] == i:
                scenes[-1]["image"] = cur
            else:
                scenes.append({"start": i, "image": cur})
            words = 0
        words += len(p.split())
    return scenes or [{"start": 0, "image": cover}]


def even_scenes(paras: list[str], images: list[tuple[int, str]], n: int, cover: str | None = None) -> list[dict]:
    """Přesně n scén stejně dlouhých podle počtu slov (scéna začíná odstavcem, takže nejvýš tolik, kolik je
    odstavců). Obrázek scény = první obrázek z knihy v jejím úseku, jinak drží předchozí."""
    if not paras:
        return [{"start": 0, "image": cover}]
    n = max(1, min(int(n), len(paras)))
    words = [max(1, len(p.split())) for p in paras]
    total = sum(words)
    starts, acc = [0], 0
    for i, w in enumerate(words):
        if i and len(starts) < n and acc >= total * len(starts) / n:
            starts.append(i)
        acc += w
    while len(starts) < n:  # dlouhé odstavce – rozdělit nejdelší úsek s víc odstavci
        bounds = starts + [len(paras)]
        gaps = [(sum(words[bounds[j]:bounds[j + 1]]), j) for j in range(len(starts)) if bounds[j + 1] - bounds[j] >= 2]
        if not gaps:
            break
        _w, j = max(gaps)
        a, b = bounds[j], bounds[j + 1]
        half, mid = sum(words[a:b]) / 2, a + 1
        run = 0
        for i in range(a, b - 1):
            run += words[i]
            mid = i + 1
            if run >= half:
                break
        starts = sorted(set(starts + [mid]))
    at = sorted(images)
    scenes, cur = [], cover
    bounds = starts + [len(paras)]
    for j, st in enumerate(starts):
        inside = [name for p, name in at if st <= p < bounds[j + 1]]
        if inside:
            cur = inside[0]
        scenes.append({"start": st, "image": cur})
    return scenes


def _store_key(project: dict) -> str:
    """Scény celého filmu a zkráceného filmu se ukládají zvlášť – přepnutí nic nesmaže."""
    return "short_scenes" if short_on(project) else "scenes"


def _saved(project: dict, ci: int) -> tuple[dict | None, bool]:
    store = (project.get("film") or {}).get(_store_key(project)) or {}
    if not store:
        return None, False
    hashes = [cs.text_hash(chapter_items(project, i)[1]) for i in range(len(ab.chapter_texts(project)))]
    return cs.saved_entry(store, ci, hashes, "list")


def scenes_for(project: dict, ci: int) -> list[dict]:
    """Uložené scény kapitoly; když chybí, navrhnou se podle obrázků v textu. Po úpravě textu kapitoly
    scény zůstanou (s popisy a obrázky) – jen ty, které by začínaly za koncem textu, se vynechají."""
    _t, paras, images = chapter_items(project, ci)
    saved, stale = _saved(project, ci)
    if saved:
        scenes = [dict(s) for s in saved["list"]]
        if stale:
            scenes = [s for s in scenes if s.get("start", 0) < max(1, len(paras))]
        if scenes:
            return scenes
    return default_scenes(paras, images, project.get("cover"), scene_words(project))


def scenes_outdated(project: dict, ci: int) -> bool:
    """True, když se text kapitoly od uložených scén změnil (scény zůstaly, jak byly)."""
    return _saved(project, ci)[1]


def scene_text(project: dict, ci: int, scenes: list[dict], k: int) -> str:
    """Text scény k (odstavce od jejího začátku po začátek další scény)."""
    _t, paras, _i = chapter_items(project, ci)
    end = scenes[k + 1]["start"] if k + 1 < len(scenes) else len(paras)
    return "\n\n".join(paras[scenes[k]["start"]:end])


def needs_picture(scenes: list[dict], k: int) -> bool:
    """Scéna bez vlastního obrázku: titulní karta, nebo jen drží obrázek předchozí scény."""
    img = scenes[k].get("image")
    return not img or (k > 0 and img == scenes[k - 1].get("image"))


def save_scenes(project: dict, ci: int, scenes: list[dict]) -> None:
    _t, paras, _i = chapter_items(project, ci)
    scenes = sorted(scenes, key=lambda s: s["start"])
    project.setdefault("film", {}).setdefault(_store_key(project), {})[str(ci)] = {"hash": cs.text_hash(paras),
                                                                                  "list": scenes}


# ------------------------------------------------------------------ obraz
def _fit(im, size, cover: bool):
    from PIL import Image

    W, H = size
    k = (max if cover else min)(W / im.width, H / im.height)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    if cover:
        l, t = (im.width - W) // 2, (im.height - H) // 2
        im = im.crop((l, t, l + W, t + H))
    return im


def scene_picture(data: bytes | None, size: tuple[int, int], title: str = "", subtitle: str = ""):
    """Obraz scény ve velikosti size (RGB): obrázek přes celou plochu, jiný poměr stran na rozmazaném pozadí;
    bez obrázku titulní karta s názvem kapitoly."""
    from PIL import Image, ImageDraw, ImageFilter, ImageOps

    W, H = size
    if data:
        with Image.open(io.BytesIO(data)) as src:
            im = ImageOps.exif_transpose(src).convert("RGB")
        if abs(im.width / im.height - W / H) < 0.18 * W / H:
            return _fit(im, size, cover=True)
        bg = _fit(im.resize((max(1, im.width // 8), max(1, im.height // 8))), size, cover=True)
        bg = bg.filter(ImageFilter.GaussianBlur(W / 60)).point(lambda v: int(v * 0.55))
        fg = _fit(im, (round(W * 0.96), round(H * 0.96)), cover=False)
        bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
        return bg
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    top, bottom = (43, 58, 85), (14, 22, 42)
    for y in range(H):
        k = y / H
        d.line([(0, y), (W, y)], fill=tuple(round(a + (b - a) * k) for a, b in zip(top, bottom)))
    gold = (201, 169, 110)
    m = round(H * 0.1)  # rámeček zůstane vidět i při přiblížení kamery
    d.rectangle([m, m, W - m, H - m], outline=gold, width=max(2, H // 240))
    fs = H // 9
    while True:
        f = book_images._font(fs)
        lines, cur = [], ""
        for word in (title or "").split():
            test = f"{cur} {word}".strip()
            if cur and d.textlength(test, font=f) > W * 0.8:
                lines.append(cur)
                cur = word
            else:
                cur = test
        lines.append(cur)
        if len(lines) <= 3 or fs <= H // 30:
            break
        fs -= max(1, H // 120)
    lh = round(fs * 1.25)
    y = round(H * 0.45 - len(lines) * lh / 2)
    for line in lines:
        d.text((W / 2, y), line, font=f, fill=(245, 236, 217), anchor="ma")
        y += lh
    d.line([(W / 2 - W * 0.1, y + lh * 0.3), (W / 2 + W * 0.1, y + lh * 0.3)], fill=gold, width=max(2, H // 300))
    if subtitle:
        d.text((W / 2, H - m * 2.2), subtitle, font=book_images._font(H // 22, bold=False), fill=(230, 215, 184),
               anchor="ma")
    return im


# pohyby kamery: (přiblížení od, do, střed x od, do, střed y od, do) – střídají se po scénách
MOVES = ((1.0, 1.15, .5, .5, .5, .5), (1.15, 1.0, .5, .5, .5, .5), (1.12, 1.12, .38, .62, .5, .5),
         (1.0, 1.14, .5, .4, .5, .42), (1.12, 1.12, .62, .38, .5, .5), (1.14, 1.0, .58, .5, .45, .5))


def _ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def camera_box(move: tuple, t: float, src: tuple[int, int], out: tuple[int, int]) -> tuple[float, float, float]:
    """(vlevo, nahoře, měřítko) výřezu zdroje pro čas t 0–1 scény; výřez má poměr stran výstupu."""
    z0, z1, x0, x1, y0, y1 = move
    e = _ease(t)
    z = z0 + (z1 - z0) * e
    sw, sh = src
    w = sw / z  # šířka výřezu ve zdroji
    h = w * out[1] / out[0]
    cx, cy = (x0 + (x1 - x0) * e) * sw, (y0 + (y1 - y0) * e) * sh
    left = min(max(0.0, cx - w / 2), sw - w)
    top = min(max(0.0, cy - h / 2), sh - h)
    return left, top, w / out[0]


def render_frame(src, move: tuple, t: float, out: tuple[int, int]):
    from PIL import Image

    left, top, k = camera_box(move, t, src.size, out)  # resize s výřezem = plynulý pohyb i o zlomek pixelu
    return src.resize(out, Image.BILINEAR, box=(left, top, left + k * out[0], top + k * out[1]))


def scene_frames(marks: list, scenes: list[dict], total: float) -> list[int]:
    """Počet snímků každé scény podle časů řeči: scéna začíná prvním úsekem svého prvního odstavce."""
    starts = []
    for k, s in enumerate(scenes):
        if k == 0:
            starts.append(0.0)
            continue
        t = next((m[1] for m in marks if m[0] >= s["start"]), total)
        starts.append(max(starts[-1], t - 0.25))  # obrázek se objeví chvilku před větou
    bounds = [round(t * FPS) for t in starts] + [max(1, round(total * FPS))]
    return [max(0, b - a) for a, b in zip(bounds, bounds[1:])]


# ------------------------------------------------------------------ titulky
def _srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _sub_chunks(text: str, limit: int = 84) -> list[str]:
    """Text úseku → titulky po větách (nejvýš asi dva řádky)."""
    out = []
    for sent in re.split(r"(?<=[.!?…])\s+", text.strip()):
        words, cur = sent.split(), ""
        for w in words:
            if cur and len(cur) + 1 + len(w) > limit:
                out.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            out.append(cur)
    return out


def _two_lines(s: str) -> str:
    if len(s) <= 42:
        return s
    mid = len(s) // 2
    cut = min((i for i, c in enumerate(s) if c == " "), key=lambda i: abs(i - mid), default=-1)
    return s if cut < 0 else s[:cut] + "\n" + s[cut + 1:]


def srt_from_marks(marks: list) -> str:
    """Titulky SRT: každý úsek řeči se rozdělí na věty, čas úměrně počtu znaků."""
    entries = []
    for _r, t0, t1, text in marks:
        chunks = _sub_chunks(text)
        total = sum(len(c) for c in chunks) or 1
        t = t0
        for c in chunks:
            d = (t1 - t0) * len(c) / total
            entries.append((t, t + d, c))
            t += d
    return "".join(f"{i}\n{_srt_time(a)} --> {_srt_time(b)}\n{_two_lines(c)}\n\n"
                   for i, (a, b, c) in enumerate(entries, 1))


# ------------------------------------------------------------------ FFmpeg
def ffmpeg_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / "Prekladac" / "ffmpeg"


def ffmpeg_exe() -> str | None:
    for p in (ffmpeg_dir() / "ffmpeg.exe", ffmpeg_dir() / "ffmpeg"):
        if p.is_file():
            return str(p)
    return shutil.which("ffmpeg")


def download_ffmpeg(log=print) -> str:
    """Stáhne FFmpeg pro Windows (jednou, asi 100–150 MB) a vybalí jen ffmpeg.exe."""
    import zipfile

    from free_engines import http_request

    d = ffmpeg_dir()
    d.mkdir(parents=True, exist_ok=True)
    last = None
    for url in FFMPEG_URLS:
        try:
            log("Stahuji FFmpeg pro výrobu videa (jednou, asi 100–150 MB)…")
            data = http_request(url, timeout=1800, service="Stažení FFmpeg", retries=2)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                member = next((n for n in z.namelist() if n.lower().endswith("/bin/ffmpeg.exe")), None)
                if not member:
                    raise FilmError("V balíčku chybí ffmpeg.exe.")
                tmp = d / "ffmpeg.exe.part"
                tmp.write_bytes(z.read(member))
                tmp.replace(d / "ffmpeg.exe")
            log("  ✓ FFmpeg je připravený")
            return str(d / "ffmpeg.exe")
        except Exception as e:  # noqa: BLE001 – zkusit druhý zdroj
            last = e
    raise FilmError(f"FFmpeg se nepodařilo stáhnout: {last}")


# ------------------------------------------------------------------ výroba videa
def _write_wav(path: Path, params: tuple, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(params[0])
        w.setsampwidth(params[1])
        w.setframerate(params[2])
        w.writeframes(pcm)


def encode_video(ffmpeg: str, out: Path, size: tuple[int, int], frames, wav: Path, srt: Path | None,
                 title: str = "", cancel=None, log=print, progress=lambda f: None, total_frames: int = 0) -> None:
    """Snímky (bajty RGB) → MP4 H.264 + AAC (+ měkké titulky)."""
    W, H = size
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(wav)]
    if srt:
        cmd += ["-i", str(srt)]
    cmd += ["-map", "0:v", "-map", "1:a"] + (["-map", "2:s"] if srt else [])
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k"]
    if srt:
        cmd += ["-c:s", "mov_text", "-metadata:s:s:0", "language=cze"]
    cmd += ["-metadata", f"title={title}", "-movflags", "+faststart", str(out)]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err,
                                creationflags=_NO_WINDOW)
        try:
            for n, im in enumerate(frames):
                if cancel is not None and cancel.is_set():
                    raise ab.AudiobookError("Zastaveno.")
                proc.stdin.write(im)
                if total_frames and n % FPS == 0:
                    progress(n / total_frames)
            proc.stdin.close()
            code = proc.wait()
        except BaseException:
            proc.kill()
            proc.wait()
            try:
                out.unlink()
            except OSError:
                pass
            raise
        if code:
            err.seek(0)
            msg = err.read().decode("utf-8", "replace").strip().splitlines()[-3:]
            raise FilmError("FFmpeg skončil chybou: " + " ".join(msg))


def frames_for(pictures: list, counts: list[int], size: tuple[int, int], workers: int | None = None):
    """Snímky jako bajty RGB: pohyb kamery, prolínání scén, roztmívání na začátku a zatmívání na konci.
    Počítají se souběžně ve vláknech (Pillow při změně velikosti uvolní zámek Pythonu), pořadí zůstane."""
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    total = sum(counts)
    xf, fin, fout = round(XFADE * FPS), round(FADE_IN * FPS), round(FADE_OUT * FPS)
    black = Image.new("RGB", size)

    def specs():
        g = 0
        for k, n in enumerate(counts):
            span = max(1, n + (xf if k + 1 < len(counts) else 0))  # kamera jede i během prolínání do další scény
            for i in range(n):
                yield g, k, i, span
                g += 1

    def frame(spec) -> bytes:
        g, k, i, span = spec
        im = render_frame(pictures[k], MOVES[k % len(MOVES)], i / span, size)
        if k and i < xf and counts[k - 1]:
            pn = counts[k - 1]
            old = render_frame(pictures[k - 1], MOVES[(k - 1) % len(MOVES)], (pn + i) / max(1, pn + xf), size)
            im = Image.blend(old, im, (i + 1) / (xf + 1))
        if g < fin:
            im = Image.blend(black, im, (g + 1) / (fin + 1))
        elif g >= total - fout:
            im = Image.blend(black, im, max(0.0, (total - g) / (fout + 1)))
        return im.tobytes()

    workers = workers or max(1, min(8, (os.cpu_count() or 2) - 1))
    batch: list = []
    with ThreadPoolExecutor(workers) as ex:
        for spec in specs():
            batch.append(spec)
            if len(batch) >= workers * 4:
                yield from ex.map(frame, batch)
                batch = []
        yield from ex.map(frame, batch)


def render_chapter(project: dict, ci: int, out: Path, synth, *, size=(1280, 720), voices=None, rows=None,
                   subtitles: bool = True, ffmpeg: str | None = None, cancel=None, log=print,
                   progress=lambda f: None) -> Path:
    """Jedna kapitola → MP4 (a .srt vedle, jsou-li titulky)."""
    ffmpeg = ffmpeg or ffmpeg_exe()
    if not ffmpeg:
        raise FilmError("Chybí FFmpeg.")
    title, paras, _imgs = chapter_items(project, ci)
    if not paras:
        raise FilmError("Kapitola nemá žádný text.")
    scenes = scenes_for(project, ci)
    marks: list = []
    log("   🎙 namlouvám…")
    params, pcm = ab.chapter_pcm(title, paras, synth, ci + 1, cancel, rows, voices, marks=marks)
    total = len(pcm) / (params[0] * params[1] * params[2])
    progress(0.5)
    book = (project.get("outline") or {}).get("title") or ""
    src_size = (round(size[0] * SOURCE_SCALE), round(size[1] * SOURCE_SCALE))
    pics, cache = [], {}
    for s in scenes:
        key = s.get("image")
        if key not in cache:
            data = book_images.get_image(project, key) if key else None
            cache[key] = scene_picture(data, src_size, f"{ci + 1}. {title}", book)
        pics.append(cache[key])
    counts = scene_frames(marks, scenes, total)
    keep = [k for k, n in enumerate(counts) if n > 0]
    pics, counts = [pics[k] for k in keep], [counts[k] for k in keep]
    log(f"   🎬 skládám video ({len(pics)} scén, {int(total // 60)} min {int(total % 60)} s)…")
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "zvuk.wav"
        _write_wav(wav, params, pcm)
        srt = None
        if subtitles:
            srt = out.with_suffix(".srt")
            srt.write_text(srt_from_marks(marks), encoding="utf-8")
        encode_video(ffmpeg, out, size, frames_for(pics, counts, size), wav, srt, f"{ci + 1}. {title}", cancel,
                     log, lambda f: progress(0.5 + f / 2), sum(counts))
    progress(1.0)
    return out


def make_film(project: dict, out_dir: str | Path, synth, chapters: list[int] | None = None, size=(1280, 720),
              subtitles: bool = True, voices: dict | None = None, plan=None, log=print, progress=lambda f: None,
              cancel=None, ffmpeg: str | None = None) -> list[Path]:
    """Vybrané kapitoly → videa MP4 ve složce „<kniha> – film“. Vrátí soubory."""
    chs = ab.chapter_texts(project)
    idx = [i for i in (chapters if chapters is not None else range(len(chs))) if 0 <= i < len(chs) and chs[i][1]]
    if not idx:
        raise FilmError("Kniha nemá žádný text.")
    ffmpeg = ffmpeg or ffmpeg_exe() or download_ffmpeg(log)
    book = (project.get("outline") or {}).get("title") or "Kniha"
    folder = Path(out_dir) / f"{ab.safe_name(book)} – film"
    folder.mkdir(parents=True, exist_ok=True)
    ab.reset_stats()
    files = []
    for k, i in enumerate(idx):
        title, paras, _imgs = chapter_items(project, i)  # 📝 zkrácený film = zkrácený text
        log(f"🎬 Kapitola {i + 1}/{len(chs)}: {title}")
        out = folder / f"{i + 1:02d} {ab.safe_name(title)}.mp4"
        rows = plan(i, paras) if plan else None
        render_chapter(project, i, out, synth, size=size, voices=voices, rows=rows, subtitles=subtitles,
                       ffmpeg=ffmpeg, cancel=cancel, log=log,
                       progress=lambda f, k=k: progress((k + f) / len(idx)))
        files.append(out)
        log(f"   ✓ {out.name} ({out.stat().st_size / 1e6:.1f} MB)")
    if ab.stats_text():
        log(ab.stats_text())
    return files


def estimate_minutes(project: dict, chapters: list[int]) -> float:
    """Hrubý odhad délky filmu (asi 900 znaků za minutu řeči); 📝 zkrácený film podle zkráceného textu
    (kapitola, která ho ještě nemá, podle zvolené délky)."""
    if not short_on(project):
        return ab.count_chars(project, chapters) / 900
    chs, total = ab.chapter_texts(project), 0
    for i in chapters:
        if 0 <= i < len(chs):
            short = short_paras(project, i)
            total += len(chs[i][0]) + (sum(len(p) for p in short) if short
                                       else sum(len(p) for p in chs[i][1]) / short_ratio(project))
    return total / 900



# ------------------------------------------------------------------ obrázky z komiksu
def scenes_from_comic(project: dict, ci: int) -> list[dict]:
    """Scény z obrázků panelů komiksu (stejné obrázky bez bublin, s prolínáním).
    Panel začíná v tom odstavci, kam podle podílu textu patří."""
    import comic

    _t, paras, _imgs = chapter_items(project, ci)
    panels = comic.panels_for(project, ci)
    if not paras or not panels:
        return []
    weights = [max(1, len(comic.panel_source_text(p).split())) for p in panels]
    total_w, para_words = sum(weights), [len(p.split()) for p in paras]
    total_p = sum(para_words) or 1
    starts, acc = [], 0
    for p in para_words:  # podíl textu před každým odstavcem
        starts.append(acc / total_p)
        acc += p
    scenes, done = [], 0
    for p, w in zip(panels, weights):
        frac = done / total_w
        done += w
        if not p.get("image"):
            continue
        start = max(i for i, s in enumerate(starts) if s <= frac + 1e-9)
        if scenes and start <= scenes[-1]["start"]:
            if scenes[-1]["start"] + 1 >= len(paras):
                continue  # víc obrázků než odstavců – zbytek se nevejde
            start = scenes[-1]["start"] + 1
        scenes.append({"start": start, "image": p["image"]})
    if scenes:
        scenes[0]["start"] = 0
    return scenes


# ------------------------------------------------------------------ film z hotové audioknihy a fotek
MIN_PHOTO = 3.0  # s – kratší kousek fotky na začátku či konci souboru se nepoužije
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def _natural(p: Path):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)]


def list_photos(folder: str | Path) -> list[Path]:
    """Obrázky ve složce v přirozeném pořadí (foto2 před foto10)."""
    return sorted((p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_EXT and p.is_file()),
                  key=_natural)


def split_photos(durations: list[float], photos: int) -> list[list[tuple[int, float]]]:
    """Fotky rovnoměrně po celé délce audioknihy → pro každý soubor [(číslo fotky, sekund)].
    Když je fotek méně než souborů, opakují se."""
    total = sum(durations)
    if not total or not photos:
        return [[] for _ in durations]
    step = total / photos
    out, t0 = [], 0.0
    for d in durations:
        a, b = t0, t0 + d
        part = []
        j = min(photos - 1, int(a / step))
        while j < photos and j * step < b - 1e-6:
            s, e = max(a, j * step), min(b, (j + 1) * step)
            if e - s > 1e-3:
                part.append((j, e - s))
            j += 1
        while len(part) > 1 and min(x[1] for x in part) < MIN_PHOTO:  # krátký zbytek fotky přidat sousední
            i = min(range(len(part)), key=lambda i: part[i][1])
            n = i - 1 if i else 1
            part[n] = (part[n][0], part[n][1] + part[i][1])
            del part[i]
        out.append(part or [(min(photos - 1, int(a / step)), d)])
        t0 = b
    return out


def photo_film(ffmpeg: str, tracks, photos: list[Path], out_dir: str | Path, size=(1280, 720), book: str = "",
               segments=None, log=print, progress=lambda f: None, cancel=None) -> list[Path]:
    """Hotová audiokniha (media.Track) + fotky → video ke každému souboru: fotky s pohybem kamery a prolínáním.
    segments(track) → [(začátek s, konec s, text)] přidá titulky (přepis Whisper), jinak bez titulků."""
    if not photos:
        raise FilmError("Ve složce nejsou žádné obrázky.")
    if not tracks:
        raise FilmError("Audiokniha nemá žádné soubory.")
    folder = Path(out_dir) / f"{ab.safe_name(book or 'Audiokniha')} – film"
    folder.mkdir(parents=True, exist_ok=True)
    src_size = (round(size[0] * SOURCE_SCALE), round(size[1] * SOURCE_SCALE))
    plan = split_photos([t.seconds for t in tracks], len(photos))
    files = []
    for k, (t, part) in enumerate(zip(tracks, plan)):
        if cancel is not None and cancel.is_set():
            raise ab.AudiobookError("Zastaveno.")
        log(f"🎬 {k + 1}/{len(tracks)}: {t.title} ({len(part)} obrázků)")
        pics = [scene_picture(photos[j].read_bytes(), src_size) for j, _s in part]
        counts = [max(1, round(s * FPS)) for _j, s in part]
        counts[-1] = max(1, round(t.seconds * FPS) - sum(counts[:-1]))
        out = folder / f"{k + 1:02d} {ab.safe_name(t.title)}.mp4"
        srt = None
        if segments is not None:
            segs = segments(t)
            if segs:
                srt = out.with_suffix(".srt")
                srt.write_text(srt_from_marks([(i, a, b, x) for i, (a, b, x) in enumerate(segs)]), encoding="utf-8")
        encode_video(ffmpeg, out, size, frames_for(pics, counts, size), Path(t.path), srt, t.title, cancel, log,
                     lambda f, k=k: progress((k + f) / len(tracks)), sum(counts))
        files.append(out)
        log(f"   ✓ {out.name} ({out.stat().st_size / 1e6:.1f} MB)")
    progress(1.0)
    return files
