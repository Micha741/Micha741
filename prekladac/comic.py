"""Komiks z knihy: scénář panelů (rámeček s vyprávěním + bubliny s replikami + obrázek), stránky a uložení.

Scénář kapitoly je v knize: project["comic"]["chapters"][str(index)] =
{"hash": otisk textu, "panels": [{"caption": "…", "bubbles": [{"who": "Marie", "text": "…"}], "image": název | None,
 "prompt": "…", "prompt_for": "sd"/"gemini"}]}.
Scénář napíše AI (zkrátí text a popíše obrázky), nebo program rozdělí text sám. Stránky jsou klasické: 3 řady,
v řadě jeden široký nebo dva panely. Uloží se jako PDF, CBZ (čtečky komiksů) nebo obrázky PNG.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import audiobook as ab
import book_images
import cast as cs

PAGE = (1654, 2339)        # A4 při 200 dpi
MARGIN, GUTTER = 70, 26
ROWS = 3
PANEL_WORDS = 45           # bez AI: nejvýš slov v jednom panelu
WIDE_CHARS = 170           # panel s delším textem dostane celou šířku řady
CAPTION_BG = (255, 241, 196)
INK = (20, 20, 20)


# ------------------------------------------------------------------ scénář
def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s]


def _chunks(text: str, limit: int = PANEL_WORDS) -> list[str]:
    """Delší text po větách do kousků o nejvýš limit slov."""
    out, cur = [], ""
    for s in _sentences(text):
        if cur and len((cur + " " + s).split()) > limit:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def auto_panels(paras: list[str], characters: dict) -> list[dict]:
    """Scénář bez AI: vyprávění do rámečků, přímá řeč do bublin (mluvčí jako u vícehlasé audioknihy)."""
    panels: list[dict] = []
    cur = {"caption": "", "bubbles": []}

    def words(p):
        return len(p["caption"].split()) + sum(len(b["text"].split()) for b in p["bubbles"])

    def flush():
        nonlocal cur
        if cur["caption"] or cur["bubbles"]:
            panels.append({**cur, "image": None})
        cur = {"caption": "", "bubbles": []}

    for row in cs.attribute(paras, characters):
        speech = [s for s in row if s["k"] == "s"]
        # krátké uvozovací věty u přímé řeči („řekl Petr“) do komiksu nepatří, delší vyprávění ano
        narr = " ".join(s["t"] for s in row if s["k"] == "n" and (not speech or len(s["t"].split()) > 8))
        if narr:
            for piece in _chunks(narr):
                if cur["bubbles"] or (cur["caption"] and words(cur) + len(piece.split()) > PANEL_WORDS):
                    flush()
                cur["caption"] = f"{cur['caption']} {piece}".strip()
        said: list[tuple[str, str]] = []  # repliky jednoho mluvčího v odstavci do jedné bubliny
        for s in speech:
            who = s.get("who") or ""
            who = "" if who.startswith("@") else who
            text = s["t"].strip()
            text = text[:-1] + "." if text.endswith(",") else text  # „Pojď sem,“ řekla. → Pojď sem.
            if said and said[-1][0] == who:
                said[-1] = (who, f"{said[-1][1]} {text}")
            else:
                said.append((who, text))
        for who, text in said:
            for piece in _chunks(text, 30):
                if len(cur["bubbles"]) >= 3 or words(cur) + len(piece.split()) > PANEL_WORDS:
                    flush()
                cur["bubbles"].append({"who": who, "text": piece})
    flush()
    return panels


AI_SCHEMA = {"type": "object", "properties": {"panels": {"type": "array", "items": {
    "type": "object", "properties": {
        "caption": {"type": "string"},
        "bubbles": {"type": "array", "items": {"type": "object", "properties": {
            "who": {"type": "string"}, "text": {"type": "string"}}, "required": ["who", "text"]}},
        "prompt": {"type": "string"}},
    "required": ["caption", "bubbles", "prompt"]}}}, "required": ["panels"]}
AI_SYSTEM = (
    "Jsi scenárista komiksů. Převeď úryvek knihy na panely komiksu. Každý panel = jeden obraz: caption = krátké "
    "vyprávění do rámečku (nejvýš 25 slov, smí být prázdné), bubbles = repliky postav v bublinách (who = jméno "
    "postavy, text = zkrácená replika, nejvýš 3 bubliny po 20 slovech), prompt = anglický popis obrazu pro generátor "
    "obrázků (začni hlavní postavou a tím, co dělá – jak vypadá podle popisu postav –, pak prostředí, denní doba, "
    "světlo a nálada; jen to, co je vidět, bez jmen a bez textu, nejvýš 40 slov). Zachovej děj i důležité repliky, vynech popisy, které ukáže obrázek. Asi jeden panel na "
    "80–150 slov textu. Texty piš v jazyce knihy. Přímá řeč (v uvozovkách „…“ nebo po pomlčce –) patří VŽDY do "
    "bubbles, nikdy do caption; caption je jen vyprávění. Když úryvek obsahuje rozhovor, musí mít panely bubliny.")
AI_CHARS = 6000


def ai_panels(paras: list[str], project: dict, complete, style: str = "", log=print, cancel=None) -> list[dict]:
    """Scénář pomocí AI: text kapitoly po částech → panely s rámečky, bublinami a popisem obrázku."""
    import image_ai as iai

    chunks, cur = [], []
    for p in paras:
        if cur and sum(len(x) for x in cur) + len(p) > AI_CHARS:
            chunks.append(cur)
            cur = []
        cur.append(p)
    if cur:
        chunks.append(cur)
    chars = iai.characters_text(project)
    setting = iai.story_setting(project)
    panels = []
    for n, part in enumerate(chunks, 1):
        if cancel is not None and cancel.is_set():
            raise ab.AudiobookError("Zastaveno.")
        log(f"   🤖 část {n}/{len(chunks)}…")
        user = (f"Kniha: {(project.get('outline') or {}).get('title', '')}\nPostavy:\n{chars or '-'}\n\n"
                + (f"Prostředí příběhu (pro popisy obrázků – doba, místo, roční období, atmosféra):\n{setting}\n\n"
                   if setting else "")
                + "Úryvek:\n" + "\n\n".join(part))
        res = complete(AI_SYSTEM, user, AI_SCHEMA, 8000) or {}
        got = res.get("panels") or []
        speech = any(seg["k"] == "s" for para in cs.chapter_segments(part) for seg in para)
        if speech and not any(p.get("bubbles") for p in got):
            # AI dala rozhovor jen do vyprávění – část se rozdělí bez AI (repliky do bublin), popisy obrázků zůstanou
            log("   ⚠ AI vynechala repliky – tuto část rozděluji bez AI, aby rozhovory byly v bublinách")
            fallback = auto_panels(part, cs.state(project)["chars"])
            prompts = [p.get("prompt") for p in got if p.get("prompt")]
            got = [{**fp, "prompt": prompts[min(len(prompts) - 1, i * len(prompts) // max(1, len(fallback)))]
                    if prompts else ""} for i, fp in enumerate(fallback)]
        for p in got:
            bubbles = [{"who": (b.get("who") or "").strip(), "text": (b.get("text") or "").strip()}
                       for b in p.get("bubbles") or [] if (b.get("text") or "").strip()]
            prompt = (p.get("prompt") or "").strip()
            panel = {"caption": (p.get("caption") or "").strip(), "bubbles": bubbles, "image": None}
            if prompt:
                panel.update(prompt=iai.with_style(prompt, style), prompt_for="sd", prompt_ai=True)
            if panel["caption"] or bubbles or prompt:
                panels.append(panel)
    return panels


def chapter_paras(project: dict, ci: int) -> tuple[str, list[str]]:
    return ab.chapter_texts(project)[ci]


def _saved(project: dict, ci: int) -> tuple[dict | None, bool]:
    store = (project.get("comic") or {}).get("chapters") or {}
    if not store:
        return None, False
    hashes = [cs.text_hash(paras) for _t, paras in ab.chapter_texts(project)]
    return cs.saved_entry(store, ci, hashes, "panels")


def panels_for(project: dict, ci: int) -> list[dict]:
    """Uložený scénář kapitoly; když chybí, rozdělí text bez AI. Po úpravě textu kapitoly zůstane
    uložený scénář (ručně psané repliky a popisy obrázků se nesmažou) – znovu ho rozdělí až uživatel."""
    saved, _stale = _saved(project, ci)
    if saved:
        return [dict(p) for p in saved["panels"]]
    _t, paras = chapter_paras(project, ci)
    return auto_panels(paras, cs.state(project)["chars"])


def has_script(project: dict, ci: int) -> bool:
    """Kapitola má uložený scénář (od AI, nebo upravený ručně) – ne jen automatické rozdělení textu."""
    return _saved(project, ci)[0] is not None


def script_outdated(project: dict, ci: int) -> bool:
    """True, když se text kapitoly od uloženého scénáře změnil (scénář zůstal, jak byl)."""
    return _saved(project, ci)[1]


def save_panels(project: dict, ci: int, panels: list[dict]) -> None:
    _t, paras = chapter_paras(project, ci)
    project.setdefault("comic", {}).setdefault("chapters", {})[str(ci)] = {"hash": cs.text_hash(paras),
                                                                            "panels": panels}


def panel_text(panel: dict) -> str:
    """Panel jako text k úpravě: „Vypravěč: …“ a „Jméno: replika“ po řádcích."""
    lines = [f"Vypravěč: {panel['caption']}"] if panel.get("caption") else []
    lines += [f"{b.get('who') or '?'}: {b['text']}" for b in panel.get("bubbles") or []]
    return "\n".join(lines)


def parse_panel_text(text: str) -> tuple[str, list[dict]]:
    caption, bubbles = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"([^:]{1,40}):\s*(.*)$", line)
        who, body = (m.group(1).strip(), m.group(2).strip()) if m else ("Vypravěč", line)
        if who.lower() in ("vypravěč", "vypravec", "*"):
            caption.append(body)
        else:
            bubbles.append({"who": "" if who == "?" else who, "text": body})
    return " ".join(caption), bubbles


def panel_context(panels: list[dict], k: int, before: int = 4) -> str:
    """Děj kolem políčka k (předchozí políčka) – AI z něj pozná místo a postavy, i když je v políčku jen replika."""
    return "\n".join(t for t in (panel_source_text(p).strip() for p in panels[max(0, k - before):k]) if t)


def panel_source_text(panel: dict) -> str:
    """Text panelu pro popis obrázku."""
    return " ".join([panel.get("caption") or ""] + [f"{b.get('who')}: „{b['text']}“" for b in panel.get("bubbles") or []])


# ------------------------------------------------------------------ kreslení stránek
def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    names = (["comicbd.ttf", "DejaVuSans-Bold.ttf"] if bold else ["comic.ttf", "DejaVuSans.ttf"])
    for n in names:
        for p in (n, f"C:/Windows/Fonts/{n}", f"/usr/share/fonts/truetype/dejavu/{n}"):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        test = f"{cur} {word}".strip()
        if cur and draw.textlength(test, font=font) > width:
            lines.append(cur)
            cur = word
        else:
            cur = test
    if cur:
        lines.append(cur)
    return lines


def layout(panels: list[dict]) -> list[list[list[int]]]:
    """Stránky → řady → panely (indexy). Panel s dlouhým textem má celou řadu, jinak dva vedle sebe."""
    def wide(p):
        return len(p.get("caption") or "") + sum(len(b["text"]) for b in p.get("bubbles") or []) > WIDE_CHARS

    rows, i = [], 0
    while i < len(panels):
        if wide(panels[i]) or i + 1 >= len(panels) or wide(panels[i + 1]):
            rows.append([i])
            i += 1
        else:
            rows.append([i, i + 1])
            i += 2
    return [rows[k:k + ROWS] for k in range(0, len(rows), ROWS)]


def _cover_fit(im, size):
    from PIL import Image

    W, H = size
    k = max(W / im.width, H / im.height)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    left, top = (im.width - W) // 2, max(0, (im.height - H) // 3)  # spíš horní část (obličeje)
    return im.crop((left, top, left + W, top + H))


def draw_panel(page, box: tuple[int, int, int, int], panel: dict, image: bytes | None, scale: float = 1.0) -> None:
    """Jeden panel do stránky: obrázek, rámeček s vyprávěním nahoře, bubliny pod ním (střídavě vlevo a vpravo)."""
    from PIL import Image, ImageDraw, ImageOps

    x0, y0, x1, y1 = box
    W, H = x1 - x0, y1 - y0
    if image:
        with Image.open(io.BytesIO(image)) as src:
            pic = _cover_fit(ImageOps.exif_transpose(src).convert("RGB"), (W, H))
    else:
        pic = Image.new("RGB", (W, H), (236, 232, 222))
    page.paste(pic, (x0, y0))
    d = ImageDraw.Draw(page)
    pad = round(14 * scale)
    caption, bubbles = panel.get("caption") or "", panel.get("bubbles") or []
    for size in range(round(34 * scale), round(17 * scale) - 1, -2):  # menší písmo, dokud se text nevejde
        fc, fb = _font(size, bold=True), _font(size)
        lh = round(size * 1.22)
        items, y = [], y0 + pad
        if caption:
            lines = _wrap(d, caption, fc, int(W * 0.86) - 2 * pad)
            h = len(lines) * lh + 2 * pad
            items.append(("c", x0 + pad, y, int(W * 0.86), h, lines))
            y += h + pad
        for k, b in enumerate(bubbles):
            lines = _wrap(d, b["text"], fb, int(W * 0.62) - 3 * pad)
            bw = min(int(W * 0.62), max(round(d.textlength(ln, font=fb)) for ln in lines) + 3 * pad) if lines else 0
            h = len(lines) * lh + 2 * pad
            bx = x0 + pad * 2 if k % 2 == 0 else x1 - pad * 2 - bw
            items.append(("b", bx, y, bw, h, lines))
            y += h + pad * 3  # místo na ocásek bubliny
        if y <= y1 - pad or size <= round(17 * scale):
            break
    for kind, bx, by, bw, h, lines in items:
        if kind == "c":
            d.rectangle([bx, by, bx + bw, by + h], fill=CAPTION_BG, outline=INK, width=max(2, round(3 * scale)))
            font = fc
        else:
            r = min(h // 2, round(40 * scale))
            w = max(2, round(3 * scale))
            left = bx < x0 + W / 2
            tail_x = bx + bw // 3 if left else bx + bw * 2 // 3
            d.rounded_rectangle([bx, by, bx + bw, by + h], radius=r, fill="white", outline=INK, width=w)
            base = by + h - w // 2
            d.polygon([(tail_x - 14 * scale, base), (tail_x + 14 * scale, base),
                       (tail_x + (-8 if left else 8) * scale, by + h + 30 * scale)],
                      fill="white", outline=INK, width=w)
            d.line([(tail_x - 14 * scale + w, base - w), (tail_x + 14 * scale - w, base - w)], fill="white",
                   width=w * 2)  # spoj ocásku s bublinou bez čáry
            font = fb
        ty = by + pad
        for ln in lines:
            if kind == "c":
                d.text((bx + pad, ty), ln, font=font, fill=INK)
            else:
                d.text((bx + bw / 2, ty), ln, font=font, fill=INK, anchor="ma")
            ty += round(font.size * 1.22)
    d.rectangle([x0, y0, x1, y1], outline=INK, width=max(3, round(6 * scale)))


def render_pages(project: dict, panels: list[dict], size: tuple[int, int] = PAGE, page_numbers: bool = True,
                 start_number: int = 1) -> list:
    """Panely → stránky (obrázky PIL)."""
    from PIL import Image, ImageDraw

    W, H = size
    scale = W / PAGE[0]
    m, g = round(MARGIN * scale), round(GUTTER * scale)
    pages = []
    for n, rows in enumerate(layout(panels)):
        page = Image.new("RGB", size, "white")
        rh = (H - 2 * m - g * (ROWS - 1)) // ROWS
        for r, row in enumerate(rows):
            y = m + r * (rh + g)
            cw = (W - 2 * m - g * (len(row) - 1)) // len(row)
            for c, idx in enumerate(row):
                x = m + c * (cw + g)
                p = panels[idx]
                img = book_images.get_image(project, p["image"]) if p.get("image") else None
                draw_panel(page, (x, y, x + cw, y + rh), p, img, scale)
        if page_numbers:
            ImageDraw.Draw(page).text((W / 2, H - m / 2), str(start_number + n), font=_font(round(26 * scale)),
                                      fill=(90, 90, 90), anchor="mm")
        pages.append(page)
    return pages


def chapter_title_page(title: str, number: int, size=PAGE):
    import film

    return film.scene_picture(None, size, f"{number}. {title}" if number else title, "")


def book_pages(project: dict, chapters: list[int], size=PAGE, log=print, cancel=None, progress=lambda f: None):
    """Celý komiks: obálka, u každé kapitoly titulní stránka a stránky s panely."""
    from PIL import Image

    pages = []
    cover = book_images.get_image(project, project["cover"]) if project.get("cover") else None
    title = (project.get("outline") or {}).get("title") or "Komiks"
    if not cover:
        cover = book_images.text_cover(title, project.get("author", ""))
    with Image.open(io.BytesIO(cover)) as im:
        pages.append(_cover_fit(im.convert("RGB"), size))
    names = ab.chapter_texts(project)
    number = 1
    for k, ci in enumerate(chapters):
        if cancel is not None and cancel.is_set():
            raise ab.AudiobookError("Zastaveno.")
        log(f"💬 Kapitola {ci + 1}: {names[ci][0]}")
        pages.append(chapter_title_page(names[ci][0], ci + 1, size))
        body = render_pages(project, panels_for(project, ci), size, start_number=number)
        number += len(body)
        pages += body
        progress((k + 1) / len(chapters))
    return pages


def comic_info(title: str, author: str, pages: int) -> str:
    from xml.sax.saxutils import escape

    return ('<?xml version="1.0" encoding="utf-8"?>\n<ComicInfo xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<Title>{escape(title)}</Title><Writer>{escape(author)}</Writer><PageCount>{pages}</PageCount>"
            "<LanguageISO>cs</LanguageISO><Manga>No</Manga></ComicInfo>\n")


def save(pages: list, out: Path, fmt: str, title: str, author: str = "") -> Path:
    """Stránky → PDF, CBZ nebo složka PNG. Vrátí cestu k výsledku."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "pdf":
        path = out.with_suffix(".pdf")
        pages[0].save(path, "PDF", resolution=200.0, save_all=True, append_images=pages[1:], title=title,
                      author=author)
        return path
    if fmt == "cbz":
        path = out.with_suffix(".cbz")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:  # obrázky už jsou komprimované
            for i, p in enumerate(pages, 1):
                buf = io.BytesIO()
                p.save(buf, "JPEG", quality=90)
                z.writestr(f"{i:03d}.jpg", buf.getvalue())
            z.writestr("ComicInfo.xml", comic_info(title, author, len(pages)))
        return path
    folder = out.with_name(out.name + " – stránky")
    folder.mkdir(parents=True, exist_ok=True)
    for i, p in enumerate(pages, 1):
        p.save(folder / f"{i:03d}.png", "PNG", optimize=True)
    return folder


FORMATS = {"pdf": "PDF – přečte každý počítač i telefon", "cbz": "CBZ – čtečky komiksů (CDisplayEx, YACReader…)",
           "png": "Obrázky PNG – každá stránka zvlášť"}
