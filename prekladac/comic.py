"""Komiks z knihy: scénář panelů (rámeček s vyprávěním + bubliny s replikami + obrázek), stránky a uložení.

Scénář kapitoly je v knize: project["comic"]["chapters"][str(index)] =
{"hash": otisk textu, "panels": [{"caption": "…", "bubbles": [{"who": "Marie", "text": "…"}], "image": název | None,
 "prompt": "…", "prompt_for": "sd"/"gemini"}]}.
Scénář napíše AI (zkrátí text a popíše obrázky), nebo program rozdělí text sám. Stránky jsou klasické: 3 řady,
v řadě jeden široký nebo dva panely. Uloží se jako PDF, CBZ (čtečky komiksů) nebo obrázky PNG.
"""
from __future__ import annotations

import functools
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


def _words(p: dict) -> int:
    return len(plain(p.get("caption") or "").split()) + sum(len(plain(b["text"]).split()) for b in p.get("bubbles") or [])


def _split_panel(p: dict) -> list[dict] | None:
    """Jeden panel na dva (bubliny napůl, nebo vyprávění po větách); None = nejde rozdělit."""
    base = {k: v for k, v in p.items() if k not in ("caption", "bubbles", "image")}
    caption, bubbles = p.get("caption") or "", list(p.get("bubbles") or [])
    sents = _sentences(caption)
    if len(bubbles) >= 2:
        h = len(bubbles) // 2
        a, b = {"caption": caption, "bubbles": bubbles[:h]}, {"caption": "", "bubbles": bubbles[h:]}
    elif len(sents) >= 2:
        h = len(sents) // 2
        a, b = {"caption": " ".join(sents[:h]), "bubbles": []}, {"caption": " ".join(sents[h:]), "bubbles": bubbles}
    elif caption and bubbles:
        a, b = {"caption": caption, "bubbles": []}, {"caption": "", "bubbles": bubbles}
    elif len(bubbles) == 1 and len(_sentences(bubbles[0]["text"])) >= 2:
        bs = _sentences(bubbles[0]["text"])
        h = len(bs) // 2
        who = bubbles[0].get("who", "")
        a = {"caption": "", "bubbles": [{"who": who, "text": " ".join(bs[:h])}]}
        b = {"caption": "", "bubbles": [{"who": who, "text": " ".join(bs[h:])}]}
    else:
        return None
    return [{**base, **a, "image": p.get("image")}, {**base, **b, "image": None}]


def fit_count(panels: list[dict], n: int) -> list[dict]:
    """Přesně n panelů (je-li to z textu možné): sloučí nejkratší sousední, nebo rozdělí nejdelší. n=0 = beze změny."""
    panels = [dict(p) for p in panels]
    if n <= 0 or not panels:
        return panels
    while len(panels) > n:
        i = min(range(len(panels) - 1), key=lambda i: _words(panels[i]) + _words(panels[i + 1]))
        a, b = panels[i], panels[i + 1]
        merged = {**b, **a, "caption": f"{a.get('caption') or ''} {b.get('caption') or ''}".strip(),
                  "bubbles": list(a.get("bubbles") or []) + list(b.get("bubbles") or []),
                  "image": a.get("image") or b.get("image")}
        if not (a.get("prompt") or "").strip() and b.get("prompt"):
            for k in ("prompt", "prompt_for", "prompt_ai"):
                if k in b:
                    merged[k] = b[k]
        panels[i:i + 2] = [merged]
    while len(panels) < n:
        order = sorted(range(len(panels)), key=lambda i: -_words(panels[i]))
        for i in order:
            parts = _split_panel(panels[i])
            if parts:
                panels[i:i + 1] = parts
                break
        else:
            break  # textu je málo – víc panelů z něj nejde
    return panels


def _shares(sizes: list[int], n: int) -> list[int]:
    """n rozdělit mezi části podle jejich délky (každá aspoň 1)."""
    total = sum(sizes) or 1
    out = [max(1, round(n * s / total)) for s in sizes]
    while sum(out) > n and max(out) > 1:
        out[out.index(max(out))] -= 1
    while sum(out) < n:  # přidat části s nejvíc textu na jeden panel
        i = max(range(len(sizes)), key=lambda i: sizes[i] / out[i])
        out[i] += 1
    return out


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
    "světlo a nálada; jen to, co je vidět, bez jmen (kromě [Jméno] u postav s pevným vzhledem, jsou-li uvedené) a bez textu, nejvýš 40 slov). Zachovej děj i důležité repliky, vynech popisy, které ukáže obrázek. Asi jeden panel na "
    "80–150 slov textu. Texty piš v jazyce knihy. Přímá řeč (v uvozovkách „…“ nebo po pomlčce –) patří VŽDY do "
    "bubbles, nikdy do caption; caption je jen vyprávění. Když úryvek obsahuje rozhovor, musí mít panely bubliny. "
    "Postavy: jen ty, které jsou v úryvku nebo v seznamu postav – žádné nové si nevymýšlej a nepřidávej ani do "
    "obrázku. who = jméno přesně tak, jak je v seznamu postav nebo v textu; když z textu není jasné, kdo mluví, "
    "nech who prázdné.")
AI_CHARS = 6000
# 📍 místo panelu ze stromu míst (jen když kniha místa má)
AI_PLACE_RULE = (" place = kde se panel odehrává: přesný název ze seznamu „Místa“ (i s pomlčkou, třeba "
                 "„Dům – koupelna“), nebo prázdné, když žádné z nich; místnosti různých bytů a domů nepleť – "
                 "rozhoduje, kde postavy právě jsou. V promptu pak použij stejné {Místo}.")


def _place_schema() -> dict:
    import copy

    sch = copy.deepcopy(AI_SCHEMA)
    sch["properties"]["panels"]["items"]["properties"]["place"] = {"type": "string"}
    return sch


AI_PER_WORDS = "Asi jeden panel na 80–150 slov textu."
# ⏩ Tempo (vypnuto = jako dosud): méně panelů a každý musí posunout děj
TEMPO_PER_WORDS = {"balanced": "Asi jeden panel na 200–300 slov textu.",
                   "fast": "Asi jeden panel na 400–600 slov textu – jen klíčové okamžiky děje."}
TEMPO_RULES = (" Každý panel musí ukázat NOVÝ okamžik, který posouvá děj dál – neopakuj, co už ukázal předchozí "
               "panel (ani stejný záběr na stejnou situaci). Popisy, úvahy, vzpomínky a vedlejší odbočky shrň do "
               "jednoho rámečku nebo vynech; rozhovor zkrať na repliky, které jsou pro děj důležité.")


def tempo_system(project: dict | None, count: int = 0) -> str:
    """Zadání pro AI podle ⏩ tempa; vypnuté tempo = beze změny."""
    import film

    t = film.tempo(project)
    if not t:
        return AI_SYSTEM
    system = AI_SYSTEM + TEMPO_RULES
    return system if count > 0 else system.replace(AI_PER_WORDS, TEMPO_PER_WORDS[t])


def _panels_brief(panels: list[dict], n: int = 3) -> str:
    out = []
    for p in panels[-n:]:
        bits = [p.get("caption") or ""] + [f"{b.get('who') or '?'}: {b.get('text')}" for b in p.get("bubbles") or []]
        out.append("- " + " / ".join(b for b in bits if b.strip()))
    return "\n".join(out)


def ai_panels(paras: list[str], project: dict, complete, style: str = "", log=print, cancel=None,
              count: int = 0, resume: dict | None = None, on_part=None) -> list[dict]:
    """Scénář pomocí AI: text kapitoly po částech → panely s rámečky, bublinami a popisem obrázku.
    count > 0 = přesně tolik panelů v kapitole (rozdělí se mezi části podle délky textu).
    on_part(panely, hotovo_částí, částí) = po každé části (průběžné zobrazení a uložení);
    resume = {"done": n, "panels": [...]} – pokračovat po n hotových částech (po zastavení)."""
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
    import film

    panels = []
    pl = iai.places(project)
    base = tempo_system(project, count) + (AI_PLACE_RULE if pl else "")
    schema = _place_schema() if pl else AI_SCHEMA
    tree = "\n".join(f"- {name}" for _l, name in iai.place_choices(project))
    shares = _shares([sum(len(x) for x in c) for c in chunks], count) if count > 0 else []
    skip = 0
    if resume and 0 < int(resume.get("done") or 0) < len(chunks) and resume.get("panels"):
        skip, panels = int(resume["done"]), [dict(p) for p in resume["panels"]]
        log(f"   ↪ pokračuji od části {skip + 1}/{len(chunks)} ({len(panels)} panelů už je hotových)")
    for n, part in enumerate(chunks, 1):
        if n <= skip:
            continue
        if cancel is not None and cancel.is_set():
            raise ab.AudiobookError("Zastaveno.")
        log(f"   🤖 část {n}/{len(chunks)}…")
        user = (f"Kniha: {(project.get('outline') or {}).get('title', '')}\nPostavy:\n{chars or '-'}\n\n"
                + (f"Pro prompt (anglicky): {lp}\n\n" if (lp := iai.looks_prompt_part(project)) else "")
                + (f"Prostředí příběhu (pro popisy obrázků – doba, místo, roční období, atmosféra):\n{setting}\n\n"
                   if setting else "")
                + (f"Poslední panely předchozí části (už hotové – neopakuj je, navaž na ně):\n{_panels_brief(panels)}\n\n"
                   if panels and film.tempo(project) else "")
                + (f"Místa (place – přesné názvy):\n{tree}\n"
                   + (f"Poslední panel byl v: {last}\n" if (last := next(
                       (q["place"] for q in reversed(panels) if q.get("place")), "")) else "") + "\n"
                   if pl else "")
                + "Úryvek:\n" + "\n\n".join(part))
        system = base.replace(AI_PER_WORDS, f"Udělej přesně {shares[n - 1]} panelů.") if shares else base
        res = complete(system, user, schema, 8000) or {}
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
            where = iai._strict_place(str(p.get("place") or ""), pl) if pl else None
            if where:
                panel["place"] = where  # 📍 od AI – 🤖 Doplnit místa ho smí opravit, ruční výběr ano
            if panel["caption"] or bubbles or prompt:
                panels.append(panel)
                if pl and panel.get("prompt"):
                    panel["prompt"] = iai.fix_prompt_places(panel["prompt"], project, panels, len(panels) - 1)
        if on_part is not None and n < len(chunks):
            on_part([dict(p) for p in panels], n, len(chunks))
    return fit_count(panels, count) if count > 0 else panels


def unknown_speakers(project: dict, paras: list[str], panels: list[dict]) -> list[str]:
    """Mluvčí v bublinách, kteří nejsou v seznamu postav, ve vzhledu postav ani v textu kapitoly –
    nejspíš je AI vymyslela (malé modely to dělají). Pořadí podle prvního výskytu."""
    import image_ai as iai

    names = [c.get("name") or "" for c in (project.get("outline") or {}).get("characters") or []]
    names += list(iai.looks(project)) + list(cs.state(project).get("chars") or {})
    def stem(w: str) -> str:  # kmen pro české pády (Jana → jan: najde i „Janě“, „Janou“)
        w = w.lower()
        return w[:-1] if len(w) >= 4 and w[-1] in "aeiouyáéíóúůý" else w

    known = {stem(w) for n in names for w in n.split() if w.strip()}
    text = " ".join(paras).lower()
    out: list[str] = []
    for p in panels:
        for b in p.get("bubbles") or []:
            who = (b.get("who") or "").strip()
            if not who or who.lower() in ("vypravěč", "narrator", "?") or who in out:
                continue
            words = [w for w in re.split(r"[\s,/&]+|\s+a\s+", who) if len(w) > 1 and w[0].isupper()]
            if not words or any(stem(w) in known or stem(w) in text for w in words):
                continue
            out.append(who)
    return out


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
    """Kapitola má uložený celý scénář (od AI, nebo upravený ručně) – ne jen automatické rozdělení textu
    ani rozepsaný scénář (AI zastavená uprostřed kapitoly)."""
    saved = _saved(project, ci)[0]
    return saved is not None and not saved.get("partial")


def script_partial(project: dict, ci: int, count: int | None = None) -> dict | None:
    """Rozepsaný scénář kapitoly (AI zastavená uprostřed): {"done", "chunks", "count", "panels"}, nebo None.
    count = jen když byl psaný na stejný počet panelů (jinak se píše znovu od začátku)."""
    saved, stale = _saved(project, ci)
    part = (saved or {}).get("partial")
    if not part or stale or (count is not None and int(part.get("count") or 0) != int(count or 0)):
        return None
    return {**part, "panels": [dict(p) for p in saved["panels"]]}


def save_partial(project: dict, ci: int, panels: list[dict], done: int, chunks: int, count: int = 0) -> None:
    """Průběžně uloží rozepsaný scénář (po každé hotové části kapitoly)."""
    _t, paras = chapter_paras(project, ci)
    project.setdefault("comic", {}).setdefault("chapters", {})[str(ci)] = {
        "hash": cs.text_hash(paras), "panels": panels,
        "partial": {"done": done, "chunks": chunks, "count": int(count or 0)}}


def script_outdated(project: dict, ci: int) -> bool:
    """True, když se text kapitoly od uloženého scénáře změnil (scénář zůstal, jak byl)."""
    return _saved(project, ci)[1]


def save_panels(project: dict, ci: int, panels: list[dict], final: bool = False) -> None:
    """Uloží scénář kapitoly. Ruční úprava rozepsaného scénáře ho nechá rozepsaný (AI pak dopíše zbytek);
    final=True = scénář je celý (AI dopsala poslední část)."""
    _t, paras = chapter_paras(project, ci)
    store = project.setdefault("comic", {}).setdefault("chapters", {})
    h = cs.text_hash(paras)
    old = store.get(str(ci)) or {}
    entry = {"hash": h, "panels": panels}
    if not final and old.get("partial") and old.get("hash") == h:
        entry["partial"] = old["partial"]
    store[str(ci)] = entry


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
    return " ".join([plain(panel.get("caption") or "")]
                    + [f"{b.get('who')}: „{plain(b['text'])}“" for b in panel.get("bubbles") or []])


# ------------------------------------------------------------------ kreslení stránek
@functools.lru_cache(maxsize=256)
def _font(size: int, bold: bool = False, italic: bool = False):
    from PIL import ImageFont

    names = {(False, False): ["comic.ttf", "DejaVuSans.ttf"], (True, False): ["comicbd.ttf", "DejaVuSans-Bold.ttf"],
             (False, True): ["comici.ttf", "DejaVuSans-Oblique.ttf"],
             (True, True): ["comicz.ttf", "DejaVuSans-BoldOblique.ttf"]}[(bool(bold), bool(italic))]
    if italic:  # bez písma kurzívy aspoň stejně tučné obyčejné (ne náhradní bez háčků a čárek)
        names = names + (["comicbd.ttf", "DejaVuSans-Bold.ttf"] if bold else ["comic.ttf", "DejaVuSans.ttf"])
    for n in names:
        for p in (n, f"C:/Windows/Fonts/{n}", f"/usr/share/fonts/truetype/dejavu/{n}"):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


# ------------------------------------------------------------------ formátování textu: **tučně**, *kurzíva*
_MARKS = re.compile(r"(\*\*|\*)")


def _marked(text: str) -> bool:
    """Má text spárované značky? (osamělá hvězdička zůstane obyčejným znakem)"""
    pairs = text.count("**")
    return "*" in text and pairs % 2 == 0 and text.replace("**", "").count("*") % 2 == 0


def plain(text: str) -> str:
    """Text bez značek formátování (pro AI, náhledy a počítání délky)."""
    return _MARKS.sub("", text) if _marked(text) else text


def rich_words(text: str, bold: bool = False) -> list[list[tuple[str, bool, bool]]]:
    """Slova jako kousky (text, tučně, kurzíva) – **tučně** a *kurzíva* jde i uvnitř slova („**Pozor**!“)."""
    if not _marked(text):
        return [[(w, bold, False)] for w in text.split()]
    words, cur, strong, it = [], [], False, False
    for tok in _MARKS.split(text):
        if tok == "**":
            strong = not strong
            continue
        if tok == "*":
            it = not it
            continue
        for part in re.split(r"(\s+)", tok):
            if not part:
                continue
            if part.isspace():
                if cur:
                    words.append(cur)
                cur = []
            else:
                cur.append((part, bold or strong, it))
    if cur:
        words.append(cur)
    return words


def _word_width(draw, word, size: int) -> float:
    return sum(draw.textlength(t, font=_font(size, b, i)) for t, b, i in word)


def _wrap_rich(draw, words, size: int, width: int) -> list[list]:
    space = draw.textlength(" ", font=_font(size))
    lines, cur, w = [], [], 0.0
    for word in words:
        ww = _word_width(draw, word, size)
        if cur and w + space + ww > width:
            lines.append(cur)
            cur, w = [word], ww
        else:
            w = w + space + ww if cur else ww
            cur.append(word)
    if cur:
        lines.append(cur)
    return lines


def _line_width(draw, line, size: int) -> float:
    return sum(_word_width(draw, w, size) for w in line) + draw.textlength(" ", font=_font(size)) * (len(line) - 1)


def _draw_line(draw, x: float, y: float, line, size: int, fill) -> None:
    space = draw.textlength(" ", font=_font(size))
    for word in line:
        for t, b, i in word:
            f = _font(size, b, i)
            draw.text((x, y), t, font=f, fill=fill)
            x += draw.textlength(t, font=f)
        x += space


TEXT_SIZES = {"Malé písmo": 0.8, "Normální písmo": 1.0, "Velké písmo": 1.25, "Obří písmo": 1.5}


def layout(panels: list[dict]) -> list[list[list[int]]]:
    """Stránky → řady → panely (indexy). Panel s dlouhým textem má celou řadu, jinak dva vedle sebe."""
    def wide(p):
        chars = len(plain(p.get("caption") or "")) + sum(len(plain(b["text"])) for b in p.get("bubbles") or [])
        return chars * float(p.get("text_size") or 1.0) > WIDE_CHARS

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


def _placed(pos, x0: int, y0: int, W: int, H: int, bw: int, h: int) -> tuple[int, int] | None:
    """Ručně posunutá bublina / rámeček (pos = levý horní roh 0–1 v panelu) – celá zůstane v panelu."""
    try:
        fx, fy = float(pos[0]), float(pos[1])
    except (TypeError, ValueError, IndexError):
        return None
    return (round(min(max(x0 + fx * W, x0), x0 + W - bw)), round(min(max(y0 + fy * H, y0), y0 + H - h)))


def draw_panel(page, box: tuple[int, int, int, int], panel: dict, image: bytes | None, scale: float = 1.0) -> list:
    """Jeden panel do stránky: obrázek, rámeček s vyprávěním nahoře, bubliny pod ním (střídavě vlevo a vpravo).
    Bublinu i rámeček jde v náhledu posunout (pos) a ocásek bubliny natočit k postavě (tail = bod 0–1 v panelu).
    Vrátí, kde co je: [{"kind": "c"/"b", "k": číslo bubliny, "rect": (x, y, w, h), "tip": (x, y) | None}]."""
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
    f = float(panel.get("text_size") or 1.0)  # velikost písma panelu (Malé … Obří)
    big, small = round(34 * scale * f), max(8, round(17 * scale * min(f, 1.2)))
    for size in range(big, small - 1, -2):  # menší písmo, dokud se text nevejde
        lh = round(size * 1.22)
        items, y = [], y0 + pad
        if caption:
            lines = _wrap_rich(d, rich_words(caption, bold=True), size, int(W * 0.86) - 2 * pad)
            h = len(lines) * lh + 2 * pad
            items.append(("c", x0 + pad, y, int(W * 0.86), h, lines, -1))
            y += h + pad
        for k, b in enumerate(bubbles):
            lines = _wrap_rich(d, rich_words(b["text"]), size, int(W * 0.62) - 3 * pad)
            bw = min(int(W * 0.62), round(max(_line_width(d, ln, size) for ln in lines)) + 3 * pad) if lines else 0
            h = len(lines) * lh + 2 * pad
            bx = x0 + pad * 2 if k % 2 == 0 else x1 - pad * 2 - bw
            items.append(("b", bx, y, bw, h, lines, k))
            y += h + pad * 3  # místo na ocásek bubliny
        if y <= y1 - pad or size <= small:
            break
    hits = []
    for kind, bx, by, bw, h, lines, k in items:
        own = panel.get("caption_pos") if kind == "c" else bubbles[k].get("pos")
        if own is not None:
            bx, by = _placed(own, x0, y0, W, H, bw, h) or (bx, by)
        tip = None
        if kind == "c":
            d.rectangle([bx, by, bx + bw, by + h], fill=CAPTION_BG, outline=INK, width=max(2, round(3 * scale)))
        else:
            r = min(h // 2, round(40 * scale))
            w = max(2, round(3 * scale))
            left = bx < x0 + W / 2
            tail_x = bx + bw // 3 if left else bx + bw * 2 // 3
            tip = (tail_x + (-8 if left else 8) * scale, by + h + 30 * scale)
            t = bubbles[k].get("tail")
            if t is not None:  # ocásek natočený k postavě (bod v panelu)
                try:
                    tip = (x0 + min(max(float(t[0]), 0), 1) * W, y0 + min(max(float(t[1]), 0), 1) * H)
                except (TypeError, ValueError, IndexError):
                    pass
                half = 14 * scale
                tail_x = min(max(tip[0], bx + r + half), bx + bw - r - half) if bw > 2 * (r + half) else bx + bw / 2
            d.rounded_rectangle([bx, by, bx + bw, by + h], radius=r, fill="white", outline=INK, width=w)
            below = tip[1] >= by + h / 2
            base = by + h - w // 2 if below else by + w // 2
            if not (by <= tip[1] <= by + h and bx <= tip[0] <= bx + bw):  # bod uvnitř bubliny = bez ocásku
                d.polygon([(tail_x - 14 * scale, base), (tail_x + 14 * scale, base), tip],
                          fill="white", outline=INK, width=w)
                d.line([(tail_x - 14 * scale + w, base + (-w if below else w)),
                        (tail_x + 14 * scale - w, base + (-w if below else w))], fill="white",
                       width=w * 2)  # spoj ocásku s bublinou bez čáry
        hits.append({"kind": kind, "k": k, "rect": (bx, by, bw, h), "tip": tip})
        ty = by + pad
        for ln in lines:
            if kind == "c":
                _draw_line(d, bx + pad, ty, ln, size, INK)
            else:
                _draw_line(d, bx + bw / 2 - _line_width(d, ln, size) / 2, ty, ln, size, INK)
            ty += lh
    d.rectangle([x0, y0, x1, y1], outline=INK, width=max(3, round(6 * scale)))
    return hits


def render_pages(project: dict, panels: list[dict], size: tuple[int, int] = PAGE, page_numbers: bool = True,
                 start_number: int = 1, hits: list | None = None) -> list:
    """Panely → stránky (obrázky PIL). hits (náhled): kam se doplní, kde je na stránce který panel a bublina –
    {"page", "panel", "box", "kind", "k", "rect", "tip"}."""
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
                where = draw_panel(page, (x, y, x + cw, y + rh), p, img, scale)
                if hits is not None:
                    hits += [dict(h, page=n, panel=idx, box=(x, y, x + cw, y + rh)) for h in where]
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
