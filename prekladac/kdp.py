"""Vydání na Amazon KDP (Kindle Direct Publishing): tiskové PDF vnitřku knihy, obálka s hřbetem,
podklady pro výpis knihy (popis, klíčová slova, kategorie) a rozbor recenzí konkurence.

Rozměry podle nápovědy KDP (paperback, bez spadávky uvnitř):
- vnitřní okraj (u hřbetu) podle počtu stran, vnější/horní/dolní nejméně 0,25″ (tady 0,5–0,6″),
- obálka = spadávka 0,125″ + zadní strana + hřbet + přední strana + spadávka 0,125″,
  výška = formát + 2 × 0,125″; hřbet = počet stran × tloušťka listu podle papíru,
- text na hřbetu jen u knih od 80 stran (KDP: u tenčích ho nevytiskne přesně),
- místo pro čárový kód na zadní straně vpravo dole (2 × 1,2″) zůstane volné – KDP ho tam dá samo.
"""
from __future__ import annotations

import datetime
import html as htmllib
import re
from pathlib import Path

# formát (šířka, výška v palcích, popis)
TRIMS = {
    "6x9": (6.0, 9.0, "15,24 × 22,86 cm (6 × 9″) – nejčastější pro romány a odbornou knihu"),
    "5.5x8.5": (5.5, 8.5, "13,97 × 21,59 cm (5,5 × 8,5″) – menší román, povídky"),
    "5x8": (5.0, 8.0, "12,7 × 20,32 cm (5 × 8″) – kapesní román"),
    "5.25x8": (5.25, 8.0, "13,34 × 20,32 cm (5,25 × 8″) – román"),
    "A5": (5.83, 8.27, "14,8 × 21 cm (A5)"),
    "7x10": (7.0, 10.0, "17,78 × 25,4 cm (7 × 10″) – učebnice, návody"),
    "8.5x11": (8.5, 11.0, "21,59 × 27,94 cm (8,5 × 11″) – pracovní sešity, velké obrázky"),
}
# tloušťka jednoho listu (strany) v palcích podle papíru KDP
PAPERS = {
    "white": (0.002252, "bílý papír, černobílý tisk"),
    "cream": (0.0025, "krémový papír, černobílý tisk (romány)"),
    "color": (0.002347, "bílý papír, barevný tisk"),
}
BLEED = 0.125
MIN_PAGES, MAX_PAGES = 24, 828
SPINE_TEXT_MIN_PAGES = 80
BARCODE = (2.0, 1.2)  # šířka × výška místa pro čárový kód (palce)


class KdpError(Exception):
    pass


def inside_margin(pages: int) -> float:
    """Vnitřní okraj (u hřbetu) podle počtu stran – tabulka KDP."""
    for limit, margin in ((150, 0.375), (300, 0.5), (500, 0.625), (700, 0.75)):
        if pages <= limit:
            return margin
    return 0.875


def spine_width(pages: int, paper: str = "cream") -> float:
    return pages * PAPERS[paper][0]


def cover_size(trim: str, pages: int, paper: str = "cream") -> tuple[float, float, float]:
    """(šířka, výška, hřbet) celé obálky v palcích, i se spadávkou."""
    w, h, _ = TRIMS[trim]
    spine = spine_width(pages, paper)
    return 2 * BLEED + 2 * w + spine, h + 2 * BLEED, spine


def inches_cm(x: float) -> str:
    return f"{x * 2.54:.2f}".replace(".", ",") + " cm"


# ------------------------------------------------------------------ vnitřek knihy (tiskové PDF)
OUTSIDE, TOP, BOTTOM = 0.5, 0.6, 0.7


def _interior_html(book, dpi: int, text_w: float, text_h: float, copyright_text: str) -> str:
    from ebook import esc

    # Qt přepočítá CSS px i šířky obrázků na tiskárnu jako 1/96″ – míry se proto zadávají v 1/96″
    css_dpi = 96
    text_w, text_h = text_w * css_dpi / dpi, text_h * css_dpi / dpi

    def px(inches):
        return int(inches * css_dpi)

    def img(m):
        name = htmllib.unescape(m.group(1))
        data = book.images.get(name) or b""
        w = text_w * 0.9
        try:
            from PySide6 import QtGui

            im = QtGui.QImage.fromData(data)
            if not im.isNull():  # obrázek jako 150 DPI, nejvýš šířka textu
                w = min(text_w, im.width() * css_dpi / 150, text_h * 0.8 * im.width() / max(1, im.height()))
        except Exception:  # noqa: BLE001
            pass
        return f'<img src="{esc(name)}" width="{int(w)}"/>'

    # Qt: zalomení a odsazení shora jen na odstavcích a nadpisech (ne na <div>)
    parts = ['<p class="c">&nbsp;</p>',  # odsazení prvního odstavce dokumentu Qt nepoužije
             f'<h1 align="center" style="margin-top:{int(text_h * 0.3)}px">{esc(book.title)}</h1>']
    if book.author:
        parts.append(f'<p class="c" style="margin-top:{px(0.3)}px">{esc(book.author)}</p>')
    lines = copyright_text.split("\n")
    parts.append(f'<p class="small" style="page-break-before:always;margin-top:{int(text_h * 0.7)}px">'
                 + "<br/>".join(esc(x) for x in lines) + "</p>")
    for ch in book.chapters:
        body = ch.html.replace("<hr/>", '<p style="page-break-after:always"></p>')
        body = re.sub(r'<img [^>]*?src="([^"]+)"[^>]*>', img, body)
        brk = f'page-break-before:always;margin-top:{px(1.0)}px'
        m = re.match(r"\s*<(h[1-6]|p)(\s[^>]*)?>", body)
        if m and "style=" not in (m.group(2) or ""):
            body = body[:m.start(1) - 1] + f'<{m.group(1)}{m.group(2) or ""} style="{brk}">' + body[m.end():]
        else:
            body = f'<p style="{brk}"></p>' + body
        parts.append(body)
    css = (f"body{{}} p{{margin-top:0;margin-bottom:0;text-indent:{px(0.25)}px;text-align:justify}}"
           f" h1{{font-size:24pt}} h2{{font-size:17pt;margin-bottom:{px(0.35)}px;text-indent:0}}"
           f" h3{{font-size:13pt;text-indent:0}} p.small{{font-size:9pt;text-indent:0;text-align:left}}"
           " p.c{text-indent:0;text-align:center} blockquote{font-style:italic}")
    return f"<html><head><style>{css}</style></head><body>{''.join(parts)}</body></html>"


def copyright_page(book, year: int | None = None) -> str:
    year = year or datetime.date.today().year
    lines = [book.title, f"© {year} {book.author}".rstrip() if book.author else f"© {year}",
             "Všechna práva vyhrazena." if (book.language or "cs") in ("cs", "sk") else "All rights reserved."]
    isbn = str((book.meta or {}).get("isbn") or "").strip()
    if isbn:
        lines.append(f"ISBN {isbn}")
    return "\n".join(lines)


def write_interior_pdf(book, dst: str | Path, trim: str = "6x9", font: str = "Georgia",
                       font_pt: float = 11.0, copyright_text: str | None = None) -> dict:
    """Vnitřek knihy pro tisk: formát KDP, zrcadlové okraje (širší u hřbetu), čísla stran, vložená písma.
    Obálka do vnitřku nepatří (nahrává se zvlášť). Vrací {"pages", "inside", "warnings"}."""
    from ebook import run_in_gui_thread

    out: dict = {}
    run_in_gui_thread(lambda: out.update(_write_interior(book, dst, trim, font, font_pt, copyright_text)))
    return out


def _layout(book, writer, dpi, w, h, inside, font, font_pt, copyright_text):
    from PySide6 import QtCore, QtGui

    text_w = (w - inside - OUTSIDE) * dpi
    text_h = (h - TOP - BOTTOM) * dpi
    doc = QtGui.QTextDocument()
    doc.documentLayout().setPaintDevice(writer)
    f = QtGui.QFont(font)
    f.setPointSizeF(font_pt)
    doc.setDefaultFont(f)
    for n, data in book.images.items():
        img = QtGui.QImage.fromData(data or b"")
        if not img.isNull():
            doc.addResource(QtGui.QTextDocument.ImageResource, QtCore.QUrl(n), img)
    doc.setHtml(_interior_html(book, dpi, text_w, text_h, copyright_text))
    doc.setPageSize(QtCore.QSizeF(text_w, text_h))
    return doc, text_w, text_h


def _write_interior(book, dst, trim, font, font_pt, copyright_text) -> dict:
    from PySide6 import QtCore, QtGui

    if trim not in TRIMS:
        raise KdpError(f"Neznámý formát: {trim}")
    w, h, _ = TRIMS[trim]
    dpi = 300
    copyright_text = copyright_page(book) if copyright_text is None else copyright_text
    writer = QtGui.QPdfWriter(str(dst))
    writer.setResolution(dpi)
    writer.setPageLayout(QtGui.QPageLayout(
        QtGui.QPageSize(QtCore.QSizeF(w, h), QtGui.QPageSize.Inch, "KDP"),
        QtGui.QPageLayout.Portrait, QtCore.QMarginsF(0, 0, 0, 0)))
    writer.setTitle(book.title)
    writer.setCreator("Překladač")
    inside = inside_margin(200)
    for _ in range(3):  # vnitřní okraj závisí na počtu stran a počet stran na okraji
        doc, text_w, text_h = _layout(book, writer, dpi, w, h, inside, font, font_pt, copyright_text)
        pages = doc.pageCount()
        if inside_margin(pages) == inside:
            break
        inside = inside_margin(pages)
    painter = QtGui.QPainter(writer)
    try:
        num_font = QtGui.QFont(font)
        num_font.setPointSizeF(max(8.0, font_pt - 2))
        for i in range(pages):
            if i:
                writer.newPage()
            left = inside if i % 2 == 0 else OUTSIDE  # strana 1 je pravá (lichá) – hřbet vlevo
            painter.save()
            painter.translate(left * dpi, TOP * dpi)
            clip = QtCore.QRectF(0, 0, text_w, text_h)
            painter.setClipRect(clip)
            painter.translate(0, -i * text_h)
            doc.drawContents(painter, QtCore.QRectF(0, i * text_h, text_w, text_h))
            painter.restore()
            if i >= 2:  # titulní a tiráž bez čísla
                painter.setFont(num_font)
                r = QtCore.QRectF(left * dpi, (h - BOTTOM + 0.2) * dpi, text_w, 0.3 * dpi)
                painter.drawText(r, QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop, str(i + 1))
    finally:
        painter.end()
    if not Path(dst).exists() or Path(dst).stat().st_size < 100:
        raise OSError(f"PDF se nepodařilo zapsat: {dst}")
    warnings = []
    if pages < MIN_PAGES:
        warnings.append(f"Kniha má jen {pages} stran – KDP tiskne nejméně {MIN_PAGES}.")
    if pages > MAX_PAGES:
        warnings.append(f"Kniha má {pages} stran – KDP tiskne nejvýš {MAX_PAGES}; zvolte větší formát nebo menší písmo.")
    if pages % 2:
        warnings.append("Lichý počet stran je v pořádku – KDP poslední stranu doplní prázdnou.")
    return {"pages": pages, "inside": inside, "warnings": warnings}


# ------------------------------------------------------------------ obálka s hřbetem
def write_cover_pdf(dst: str | Path, trim: str, pages: int, paper: str = "cream", front: bytes | None = None,
                    title: str = "", author: str = "", back_text: str = "", bg: str = "#1f2a44",
                    fg: str = "#ffffff", font: str = "Georgia") -> dict:
    """Obálka pro tisk v jednom PDF: zadní strana + hřbet + přední strana, se spadávkou."""
    from ebook import run_in_gui_thread

    out: dict = {}
    run_in_gui_thread(lambda: out.update(
        _write_cover(dst, trim, pages, paper, front, title, author, back_text, bg, fg, font)))
    return out


def _fit_font(painter, font, text, rect, flags, max_pt, min_pt=6.0):
    from PySide6 import QtGui

    pt = max_pt
    while pt > min_pt:
        font.setPointSizeF(pt)
        br = QtGui.QFontMetricsF(font, painter.device()).boundingRect(rect, flags, text)
        if br.height() <= rect.height() and br.width() <= rect.width():
            break
        pt -= 0.5
    font.setPointSizeF(pt)
    return font


def _write_cover(dst, trim, pages, paper, front, title, author, back_text, bg, fg, font) -> dict:
    from PySide6 import QtCore, QtGui

    if trim not in TRIMS or paper not in PAPERS:
        raise KdpError("Neznámý formát nebo papír.")
    if pages < MIN_PAGES:
        raise KdpError(f"Obálka potřebuje počet stran (nejméně {MIN_PAGES}) – nejdřív uložte tiskové PDF vnitřku.")
    w, h, _ = TRIMS[trim]
    total_w, total_h, spine = cover_size(trim, pages, paper)
    dpi = 300
    writer = QtGui.QPdfWriter(str(dst))
    writer.setResolution(dpi)
    writer.setPageLayout(QtGui.QPageLayout(
        QtGui.QPageSize(QtCore.QSizeF(total_w, total_h), QtGui.QPageSize.Inch, "KDP obálka"),
        QtGui.QPageLayout.Portrait, QtCore.QMarginsF(0, 0, 0, 0)))
    writer.setTitle(f"{title} – obálka")
    writer.setCreator("Překladač")

    def r(x, y, rw, rh):
        return QtCore.QRectF(x * dpi, y * dpi, rw * dpi, rh * dpi)

    p = QtGui.QPainter(writer)
    try:
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.fillRect(r(0, 0, total_w, total_h), QtGui.QColor(bg))
        p.setPen(QtGui.QColor(fg))
        front_x = BLEED + w + spine
        # přední strana: obrázek přes celou plochu i se spadávkou (oříznutý na poměr stran)
        img = QtGui.QImage.fromData(front or b"") if front else QtGui.QImage()
        front_rect = r(front_x, 0, w + BLEED, total_h)
        low_res = False
        if not img.isNull():
            target = front_rect.width() / front_rect.height()
            iw, ih = img.width(), img.height()
            if iw / ih > target:
                cw, ch = ih * target, ih
            else:
                cw, ch = iw, iw / target
            src = QtCore.QRectF((iw - cw) / 2, (ih - ch) / 2, cw, ch)
            p.drawImage(front_rect, img, src)
            low_res = cw < (w + BLEED) * 200  # pod 200 DPI bude tisk neostrý
        else:
            tf = QtGui.QFont(font)
            box = r(front_x + 0.5, 1.2, w - 1.0, h * 0.45)
            flags = QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop | QtCore.Qt.TextWordWrap
            p.setFont(_fit_font(p, tf, title, box, flags, 40))
            p.drawText(box, flags, title)
            if author:
                af = QtGui.QFont(font)
                af.setPointSizeF(18)
                p.setFont(af)
                p.drawText(r(front_x + 0.5, h - 1.5, w - 1.0, 0.8), QtCore.Qt.AlignCenter, author)
        # hřbet: název a autor otočené (čte se shora dolů), s rezervou 0,0625″ od přehybů
        spine_text = pages >= SPINE_TEXT_MIN_PAGES and (title or author)
        if spine_text:
            text = f"{title}   ·   {author}" if author else title
            p.save()
            p.translate((BLEED + w + spine / 2) * dpi, (BLEED + h / 2) * dpi)
            p.rotate(90)
            box = QtCore.QRectF(-(h - 1.0) / 2 * dpi, -(spine - 0.125) / 2 * dpi, (h - 1.0) * dpi,
                                (spine - 0.125) * dpi)
            sf = QtGui.QFont(font)
            p.setFont(_fit_font(p, sf, text, box, QtCore.Qt.AlignCenter, 16, 5))
            p.drawText(box, QtCore.Qt.AlignCenter, text)
            p.restore()
        # zadní strana: anotace, místo pro čárový kód vpravo dole volné
        if back_text.strip():
            bw_, bh_ = BARCODE
            box = r(BLEED + 0.5, BLEED + 0.6, w - 1.0, h - 0.6 - 0.35 - bh_ - 0.3)
            flags = QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop | QtCore.Qt.TextWordWrap
            p.setFont(_fit_font(p, QtGui.QFont(font), back_text.strip(), box, flags, 12, 7))
            p.drawText(box, flags, back_text.strip())
    finally:
        p.end()
    warnings = []
    if pages < SPINE_TEXT_MIN_PAGES:
        warnings.append(f"Hřbet je bez textu – KDP ho dovolí až od {SPINE_TEXT_MIN_PAGES} stran.")
    if low_res:
        warnings.append("Obrázek přední strany má malé rozlišení – v tisku může být neostrý "
                        f"(ideálně aspoň {int((w + BLEED) * 300)} × {int(total_h * 300)} bodů).")
    return {"width": total_w, "height": total_h, "spine": spine, "warnings": warnings}


def plain_back_text(project: dict) -> str:
    """Text na zadní stranu: uložený popis pro Amazon bez HTML, jinak anotace, jinak shrnutí osnovy."""
    kd = project.get("kdp") or {}
    src = kd.get("description") or (project.get("metadata") or {}).get("description") \
        or (project.get("outline") or {}).get("synopsis") or ""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", str(src))
    text = re.sub(r"(?i)<li[^>]*>", "• ", text)
    text = htmllib.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ------------------------------------------------------------------ podklady pro výpis knihy (AI)
LISTING_SCHEMA = {
    "type": "object",
    "properties": {
        "subtitle": {"type": "string"},
        "description": {"type": "string"},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "categories": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["subtitle", "description", "keywords", "categories"],
    "additionalProperties": False,
}
ALLOWED_TAGS = ("b", "i", "u", "em", "strong", "br", "p", "ul", "ol", "li", "h4", "h5", "h6")
DESC_MAX, KEYWORD_MAX, KEYWORDS = 4000, 50, 7
BANNED_WORDS = ("bestseller", "best seller", "zdarma", "free", "kindle", "amazon", "kdp", "#1", "nejprodávanější",
                "akce", "sleva")


def book_brief(project: dict, max_chars: int = 6000) -> str:
    """Stručné podklady o knize pro AI: název, shrnutí, postavy, obsah kapitol (ne celý text)."""
    o = project.get("outline") or {}
    lines = [f"NÁZEV: {o.get('title', '')}"]
    if project.get("author"):
        lines.append(f"AUTOR: {project['author']}")
    if project.get("style"):
        lines.append(f"ŽÁNR A STYL: {project['style']}")
    if o.get("synopsis"):
        lines.append(f"SHRNUTÍ: {o['synopsis']}")
    chars = [f"- {c.get('name', '')}: {c.get('description', '')}" for c in o.get("characters") or []]
    if chars:
        lines += ["POSTAVY:", *chars]
    lines.append("KAPITOLY:")
    lines += [f"{i}. {c.get('title', '')} — {c.get('summary') or ''}" for i, c in enumerate(o.get("chapters") or [], 1)]
    return "\n".join(lines)[:max_chars]


def clean_description(text: str) -> str:
    """Jen značky, které KDP v popisu dovolí; nejvýš 4000 znaků."""
    def tag(m):
        name = m.group(2).lower()
        return f"<{m.group(1)}{name}>" if name in ALLOWED_TAGS else ""

    text = re.sub(r"<\s*(/?)\s*([a-zA-Z0-9]+)[^>]*>", tag, str(text or "")).strip()
    return text[:DESC_MAX]


def clean_keywords(words) -> list[str]:
    out = []
    for k in words or []:
        k = " ".join(str(k).replace(",", " ").split()).strip(" .;")
        low = k.lower()
        if not k or any(b in low for b in BANNED_WORDS) or low in (x.lower() for x in out):
            continue
        out.append(k[:KEYWORD_MAX].strip())
    return out[:KEYWORDS]


def make_listing(backend, project: dict, market_language: str = "") -> dict:
    """AI navrhne podtitul, popis pro Amazon (HTML), 7 klíčových slov a 3 kategorie."""
    lang = market_language or project.get("language") or "čeština"
    system = (
        "Jsi zkušený redaktor a odborník na vydávání knih na Amazon KDP. Z podkladů o knize připrav "
        f"podklady pro stránku knihy na Amazonu v jazyce: {lang}.\n"
        "- subtitle: krátký podtitul (do 120 znaků), který řekne, o čem kniha je; nesmí opakovat název.\n"
        "- description: popis knihy pro čtenáře, 150–300 slov. Začni silnou větou (háček), pak o čem kniha je "
        "a pro koho, bez vyzrazení konce. Smíš použít jen HTML značky <b>, <i>, <br>, <p>, <ul>, <li>. "
        "Žádné recenze, ceny, sliby („bestseller“, „zdarma“), odkazy ani kontakty.\n"
        "- keywords: přesně 7 klíčových frází, jak by čtenář hledal knihu v obchodě (2–5 slov, každá do 50 znaků); "
        "neopakuj slova z názvu, neuváděj jména autorů jiných knih, ochranné známky ani slova jako "
        "bestseller, zdarma, Kindle, Amazon.\n"
        "- categories: 3 návrhy kategorií Amazonu ve tvaru „Kniha › Beletrie › Thriller › Psychologický“ "
        "(co nejpřesnější, ne obecné).")
    res = backend.complete(system, book_brief(project), LISTING_SCHEMA, max_tokens=4000)
    return {"subtitle": " ".join(str(res.get("subtitle") or "").split())[:200],
            "description": clean_description(res.get("description") or ""),
            "keywords": clean_keywords(res.get("keywords")),
            "categories": [" ".join(str(c).split()) for c in (res.get("categories") or []) if str(c).strip()][:3]}


def listing_warnings(listing: dict, title: str = "") -> list[str]:
    out = []
    desc = listing.get("description") or ""
    if len(desc) > DESC_MAX:
        out.append(f"Popis má {len(desc)} znaků – KDP dovolí nejvýš {DESC_MAX}.")
    kws = listing.get("keywords") or []
    if len(kws) < KEYWORDS:
        out.append(f"Klíčových slov je {len(kws)} – KDP dovolí {KEYWORDS}, využijte všechna.")
    for k in kws:
        if len(k) > KEYWORD_MAX:
            out.append(f"„{k}“ je delší než {KEYWORD_MAX} znaků.")
        if any(b in k.lower() for b in BANNED_WORDS):
            out.append(f"„{k}“ obsahuje slovo, které KDP nedovolí.")
    tw = {w for w in re.findall(r"\w{4,}", title.lower())}
    rep = [k for k in kws if tw & set(re.findall(r"\w{4,}", k.lower()))]
    if rep:
        out.append("Slova z názvu v klíčových slovech nic nepřidají (název se prohledává sám): " + ", ".join(rep))
    return out


# ------------------------------------------------------------------ rozbor recenzí konkurence (AI)
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "praised": {"type": "array", "items": {"type": "string"}},
        "missing": {"type": "array", "items": {"type": "string"}},
        "complaints": {"type": "array", "items": {"type": "string"}},
        "suggestions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["praised", "missing", "complaints", "suggestions"],
    "additionalProperties": False,
}
REVIEWS_MAX = 40000


def analyze_reviews(backend, reviews: str, project: dict | None = None, language: str = "čeština") -> dict:
    """Recenze podobných knih (vložené uživatelem) → co čtenáři chválí, co jim chybělo, co je zlobilo
    a co přidat do vlastní knihy."""
    reviews = (reviews or "").strip()
    if len(reviews) < 80:
        raise KdpError("Vložte text aspoň několika recenzí (zkopírujte je ze stránky podobné knihy).")
    system = (
        "Jsi redaktor, který připravuje novou knihu. Dostaneš recenze čtenářů na podobné (konkurenční) knihy "
        f"a případně osnovu nové knihy. Odpověz v jazyce: {language}. Shrň stručnými body (každý 1 věta):\n"
        "- praised: co čtenáři na těch knihách chválí (to je potřeba zachovat),\n"
        "- missing: co jim chybělo nebo co by chtěli navíc,\n"
        "- complaints: co je zlobilo (chyby, kterým se vyhnout),\n"
        "- suggestions: konkrétní návrhy, co přidat nebo změnit v nové knize (podle osnovy, je-li uvedena).\n"
        "Nevymýšlej si nic, co v recenzích není. Každý seznam nejvýš 8 bodů.")
    user = "RECENZE ČTENÁŘŮ:\n" + reviews[:REVIEWS_MAX]
    if project and (project.get("outline") or {}).get("chapters"):
        user += "\n\nOSNOVA NOVÉ KNIHY:\n" + book_brief(project, 4000)
    res = backend.complete(system, user, REVIEW_SCHEMA, max_tokens=3000)
    return {k: [str(x).strip() for x in (res.get(k) or []) if str(x).strip()][:8] for k in REVIEW_SCHEMA["required"]}


def reviews_text(res: dict) -> str:
    names = {"praised": "👍 Čtenáři chválí", "missing": "➕ Čtenářům chybělo", "complaints": "👎 Čtenáře zlobilo",
             "suggestions": "💡 Návrhy pro vaši knihu"}
    blocks = []
    for k, title in names.items():
        if res.get(k):
            blocks.append(title + ":\n" + "\n".join(f"• {x}" for x in res[k]))
    return "\n\n".join(blocks)
