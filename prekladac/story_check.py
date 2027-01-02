"""🧭 Souvislost a děj knihy: časová osa, mapa děje (postavy a místa po kapitolách) a kontrola souvislosti.

AI prochází knihu kapitolu po kapitole. U každé dostane stručný přehled všeho, co se stalo dřív (časová osa,
zjištěná fakta o postavách, předmětech a světě), a vrátí: kdy a kde se kapitola odehrává, kdo v ní je, co se stane,
nová fakta – a rozpory s dřívějšími kapitolami (jiná barva očí, mrtvá postava mluví, den se vrátí zpátky…).
Na konci se z celé mapy hledají nedotažené dějové linky. Výsledek se ukládá do projektu knihy (story_map) –
při další kontrole se znovu projdou jen změněné kapitoly a kapitoly po nich.
"""
from __future__ import annotations

import hashlib
import html
import re

import book_writer as bw

KINDS = {
    "postava": "👤 postava", "čas": "🕒 čas", "místo": "📍 místo", "předmět": "🔑 předmět", "fakta": "📋 fakta",
    "děj": "🧵 děj", "jiné": "❔ jiné",
}
CHAPTER_CHARS = 60000      # z dlouhé kapitoly se pošle začátek a konec
CONTEXT_CHARS = 14000      # přehled předchozích kapitol (nejnovější vpředu se zkrátí jako poslední)

_STR_LIST = {"type": "array", "items": {"type": "string"}}
ISSUE = {"type": "object", "properties": {
    "kind": {"type": "string", "enum": list(KINDS)}, "quote": {"type": "string"}, "problem": {"type": "string"},
    "fix": {"type": "string"}}, "required": ["kind", "quote", "problem", "fix"], "additionalProperties": False}
ENTRY_SCHEMA = {"type": "object", "properties": {
    "when": {"type": "string"}, "place": {"type": "string"}, "characters": _STR_LIST, "events": _STR_LIST,
    "details": _STR_LIST, "opened": _STR_LIST, "closed": _STR_LIST, "issues": {"type": "array", "items": ISSUE}},
    "required": ["when", "place", "characters", "events", "details", "opened", "closed", "issues"],
    "additionalProperties": False}
THREADS_SCHEMA = {"type": "object", "properties": {"issues": {"type": "array", "items": ISSUE}},
                  "required": ["issues"], "additionalProperties": False}


Cancelled = bw.Cancelled


def _hash(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


def _title(project: dict, i: int) -> str:
    ch = ((project.get("outline") or {}).get("chapters") or [])
    return (ch[i].get("title") if i < len(ch) else "") or f"Kapitola {i + 1}"


def _cut(text: str, limit: int, head: float = 0.5) -> str:
    """Dlouhý text: začátek a konec (prostředek „[…]“)."""
    if len(text) <= limit:
        return text
    a = int(limit * head)
    return text[:a] + "\n\n[…]\n\n" + text[-(limit - a):]


def _chapter_text(project: dict, i: int, limit: int = CHAPTER_CHARS) -> str:
    text = re.sub(r"\n*\[obrázek\]\n*", "\n\n", project["chapters"][i].get("text") or "").strip()
    return _cut(text, limit)


ANSWER_TOKENS = 8000  # mapa kapitoly (JSON) – u pevného kontextu llama.cpp méně, ať zbude místo na text
ANSWER_TOKENS_SMALL = 3000


def _ctx(backend) -> int | None:
    """llama.cpp má pevný kontext (Nastavení → llama.cpp → Kontext) – zadání i odpověď se do něj musí vejít."""
    from free_engines import LlamaCppEngine

    if not isinstance(getattr(backend, "engine", None), LlamaCppEngine):
        return None
    import llama_local

    return int(llama_local.SETTINGS.get("ctx") or 8192)


def _room(backend, answer_tokens: int, system: str) -> int | None:
    """Kolik znaků smí mít zadání (None = bez omezení)."""
    ctx = _ctx(backend)
    if ctx is None:
        return None
    return max(3000, int((ctx - answer_tokens - 400) * bw.CHARS_PER_TOKEN) - len(system))


def story_map(project: dict) -> list[dict]:
    """Uložená mapa: jeden záznam na kapitolu (nebo {} u nezkontrolované)."""
    m = (project.get("story_map") or {}).get("chapters") or []
    n = len(project.get("chapters") or [])
    return [(m[i] if i < len(m) and isinstance(m[i], dict) else {}) for i in range(n)]


def threads(project: dict) -> list[dict]:
    return (project.get("story_map") or {}).get("threads") or []


def stale_from(project: dict) -> int:
    """Od které kapitoly je potřeba znovu kontrolovat (změněný text dřív mění i souvislosti dál)."""
    for i, (ch, e) in enumerate(zip(project.get("chapters") or [], story_map(project))):
        if not e or e.get("hash") != _hash(ch.get("text") or ""):
            return i
    return len(project.get("chapters") or [])


def _context(project: dict, entries: list[dict], limit: int = CONTEXT_CHARS) -> str:
    """Co se stalo dřív: časová osa (kdy, kde, kdo, co) a všechna zjištěná fakta."""
    lines, facts = [], []
    for i, e in enumerate(entries):
        if not e:
            continue
        lines.append(f"Kap. {i + 1} „{_title(project, i)}“ – kdy: {e.get('when') or '?'}; kde: {e.get('place') or '?'}; "
                     f"postavy: {', '.join(e.get('characters') or []) or '?'}; děj: {'; '.join(e.get('events') or [])}")
        facts += [f"(kap. {i + 1}) {d}" for d in e.get("details") or []]
    opened = [t for e in entries if e for t in e.get("opened") or []]
    closed = [t for e in entries if e for t in e.get("closed") or []]
    out = "ČASOVÁ OSA PŘEDCHOZÍCH KAPITOL:\n" + ("\n".join(lines) or "(toto je první kapitola)")
    if facts:
        out += "\n\nZJIŠTĚNÁ FAKTA (postavy, vzhled, věk, vztahy, předměty, místa, pravidla světa):\n" + "\n".join(facts)
    if opened:
        out += "\n\nOTEVŘENÉ DĚJOVÉ LINKY:\n" + "\n".join(opened)
        if closed:
            out += "\nUZAVŘENÉ:\n" + "\n".join(closed)
    if len(out) > limit:  # dlouhá kniha: fakta zůstanou, z časové osy se zkrátí nejstarší část
        out = _cut(out, limit, head=1 / 3).replace("\n\n[…]\n\n", "\n[…]\n", 1)
    return out


def _system(project: dict) -> str:
    lang = project.get("language") or "čeština"
    return (f"Jsi pečlivý redaktor a korektor souvislostí knihy (continuity editor). Odpovídáš v jazyce: {lang}. "
            "Hledáš jen skutečné rozpory a chyby v návaznosti, ne stylistické připomínky.")


def check_chapter(backend, project: dict, i: int, earlier: list[dict]) -> dict:
    facts = (project.get("facts") or "").strip()
    syn = ((project.get("outline") or {}).get("synopsis") or "").strip()
    answer = ANSWER_TOKENS if _ctx(backend) is None else ANSWER_TOKENS_SMALL
    room = _room(backend, answer, _system(project))
    chapter_limit, context_limit = CHAPTER_CHARS, CONTEXT_CHARS
    if room is not None:  # llama.cpp: text kapitoly dostane nejvíc místa, přehled a fakta zbytek
        fixed = 2200 + len(syn[:1500])  # pokyny úkolu, nadpis, o čem kniha je
        free = max(2000, room - fixed)
        context_limit = min(CONTEXT_CHARS, int(free * 0.3))
        facts = _cut(facts, int(free * 0.1))
        chapter_limit = min(CHAPTER_CHARS, max(1500, free - context_limit - len(facts)))
        syn = syn[:1500]
    prompt = "\n".join(filter(None, [
        f"O ČEM KNIHA JE: {syn}" if syn else "",
        f"SEZNAM POSTAV A FAKTŮ OD AUTORA:\n{facts}" if facts else "",
        _context(project, earlier, context_limit),
        "",
        f"KAPITOLA {i + 1}: „{_title(project, i)}“\n{_chapter_text(project, i, chapter_limit)}",
        "",
        "ÚKOL – zapiš tuto kapitolu do mapy děje a zkontroluj ji proti všemu výše:",
        "- when: kdy se kapitola odehrává (den, část dne, roční období, kolik času uběhlo od minulé kapitoly);",
        "- place: hlavní místo nebo místa děje;",
        "- characters: postavy, které v kapitole vystupují (jména, jak jsou v textu);",
        "- events: 2–6 nejdůležitějších událostí, krátké věty;",
        "- details: NOVÁ fakta, která musí dál platit (vzhled, věk, povolání, vztahy, zranění, kdo zemřel, kdo co "
        "ví nebo má, popis míst, pravidla světa) – krátce, s jménem;",
        "- opened / closed: dějové linky, sliby a tajemství, které se tu otevřou / vyřeší;",
        "- issues: ROZPORY s předchozími kapitolami nebo uvnitř kapitoly – jiné jméno nebo vzhled postavy, "
        "postava je na dvou místech naráz nebo se objeví po smrti, čas jde pozpátku nebo nesedí, předmět se "
        "objeví bez vysvětlení, postava ví, co vědět nemůže, zapomenutý slib… Ke každému: kind, quote (krátká "
        "doslovná citace z této kapitoly, ať jde místo najít), problem (v čem je rozpor, s odkazem na kapitolu), "
        "fix (jak to opravit). Když žádný rozpor není, vrať prázdný seznam – nevymýšlej.",
    ]))
    res = backend.complete(_system(project), prompt, ENTRY_SCHEMA, max_tokens=answer)
    e = {k: res.get(k) or ([] if k not in ("when", "place") else "") for k in ENTRY_SCHEMA["properties"]}
    e["issues"] = [dict(x, chapter=i) for x in e["issues"] if isinstance(x, dict) and x.get("problem")]
    for x in e["issues"]:
        if x.get("kind") not in KINDS:
            x["kind"] = "jiné"
    e["hash"] = _hash(project["chapters"][i].get("text") or "")
    return e


def check_threads(backend, project: dict, entries: list[dict]) -> list[dict]:
    """Celá kniha: nedotažené dějové linky a nevysvětlené věci (podle mapy, bez textu kapitol)."""
    room = _room(backend, 4000, _system(project))
    prompt = (_context(project, entries, CONTEXT_CHARS if room is None else min(CONTEXT_CHARS * 2, room - 800))
              + "\n\nKniha tímto končí. Najdi dějové linky, sliby, tajemství a postavy, "
              "které se ztratily nebo zůstaly nevyřešené (a nevypadá to jako záměr, např. pokračování), a velké skoky "
              "v čase bez vysvětlení. kind = děj nebo čas, quote = prázdné, problem = co zůstalo viset a od které "
              "kapitoly, fix = kde a jak to dotáhnout. Když nic, prázdný seznam.")
    res = backend.complete(_system(project), prompt, THREADS_SCHEMA, max_tokens=4000)
    out = []
    for x in res.get("issues") or []:
        if isinstance(x, dict) and x.get("problem"):
            out.append(dict(x, kind=x.get("kind") if x.get("kind") in KINDS else "děj", chapter=-1))
    return out


def run(backend, project: dict, full: bool = False, log=print, progress=lambda f: None, cancel=None) -> dict:
    """Projde kapitoly (jen změněné a ty po nich, s full=True všechny) a doplní project["story_map"]."""
    chapters = project.get("chapters") or []
    if not any((c.get("text") or "").strip() for c in chapters):
        raise bw.BookError("Kniha zatím nemá žádný text.")
    entries = story_map(project)
    start = 0 if full else stale_from(project)
    todo = list(range(start, len(chapters)))
    steps = len(todo) + 1
    for k, i in enumerate(todo):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        progress(k / steps)
        if not (chapters[i].get("text") or "").strip():
            entries[i] = {"hash": _hash(""), "when": "", "place": "", "characters": [], "events": [], "details": [],
                          "opened": [], "closed": [], "issues": []}
            continue
        log(f"🧭 Kapitola {i + 1}/{len(chapters)}: {_title(project, i)}")
        try:
            entries[i] = check_chapter(backend, project, i, entries[:i])
        except bw.ModelError as e:
            raise bw.BookError(f"Kapitolu {i + 1} se nepodařilo zkontrolovat ({e}).") from e
        project["story_map"] = {**(project.get("story_map") or {}), "chapters": entries}  # průběžně (Zastavit)
        n = len(entries[i]["issues"])
        if n:
            log(f"   ⚠ možné rozpory: {n}")
    th = threads(project)
    if todo or not th:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        progress(len(todo) / steps)
        log("🧵 Nedotažené dějové linky celé knihy…")
        try:
            th = check_threads(backend, project, entries)
        except bw.ModelError as e:
            log(f"   ⚠ nepodařilo se ({e})")
            th = []
    project["story_map"] = {"chapters": entries, "threads": th}
    progress(1.0)
    return project["story_map"]


def all_issues(project: dict) -> list[dict]:
    out = [x for e in story_map(project) for x in e.get("issues") or []]
    return out + threads(project)


def characters_map(project: dict) -> tuple[list[str], dict[str, set[int]]]:
    """Mapa děje: postava → kapitoly, kde vystupuje (seřazené podle prvního výskytu a počtu kapitol)."""
    seen: dict[str, set[int]] = {}
    canon: dict[str, str] = {}
    for i, e in enumerate(story_map(project)):
        for name in e.get("characters") or []:
            name = re.sub(r"\s*\(.*?\)", "", str(name)).strip()
            if not name:
                continue
            key = name.lower()
            canon.setdefault(key, name)
            seen.setdefault(canon[key], set()).add(i)
    names = sorted(seen, key=lambda n: (min(seen[n]), -len(seen[n])))
    return names, seen


def report_html(project: dict) -> str:
    """Přehled k uložení nebo vytištění: časová osa, postavy po kapitolách a rozpory."""
    esc = html.escape
    title = (project.get("outline") or {}).get("title") or "Kniha"
    entries = story_map(project)
    out = [f"<!doctype html><meta charset='utf-8'><title>{esc(title)} – souvislost a děj</title>",
           "<style>body{font-family:sans-serif;max-width:1100px;margin:auto;padding:16px}table{border-collapse:"
           "collapse;width:100%}td,th{border:1px solid #ccc;padding:4px 6px;vertical-align:top;font-size:14px}"
           "th{background:#f2f2f2}.dot{text-align:center;color:#2a6}</style>", f"<h1>{esc(title)}</h1>",
           "<h2>🕒 Časová osa</h2><table><tr><th>#</th><th>Kapitola</th><th>Kdy</th><th>Kde</th><th>Postavy</th>"
           "<th>Co se stane</th></tr>"]
    for i, e in enumerate(entries):
        out.append(f"<tr><td>{i + 1}</td><td>{esc(_title(project, i))}</td><td>{esc(e.get('when') or '')}</td>"
                   f"<td>{esc(e.get('place') or '')}</td><td>{esc(', '.join(e.get('characters') or []))}</td>"
                   f"<td>{'<br>'.join(esc(x) for x in e.get('events') or [])}</td></tr>")
    out.append("</table>")
    names, seen = characters_map(project)
    if names:
        out.append("<h2>🗺 Postavy v kapitolách</h2><table><tr><th>Postava</th>"
                   + "".join(f"<th>{i + 1}</th>" for i in range(len(entries))) + "</tr>")
        for n in names:
            out.append(f"<tr><td>{esc(n)}</td>" + "".join(
                f"<td class='dot'>{'●' if i in seen[n] else ''}</td>" for i in range(len(entries))) + "</tr>")
        out.append("</table>")
    issues = all_issues(project)
    out.append(f"<h2>🔎 Možné rozpory ({len(issues)})</h2>")
    if issues:
        out.append("<table><tr><th>Kapitola</th><th>Druh</th><th>Citace</th><th>Rozpor</th><th>Návrh opravy</th></tr>")
        for x in issues:
            ch = "celá kniha" if x.get("chapter", -1) < 0 else str(x["chapter"] + 1)
            out.append(f"<tr><td>{ch}</td><td>{esc(KINDS.get(x.get('kind'), ''))}</td><td>{esc(x.get('quote') or '')}"
                       f"</td><td>{esc(x.get('problem') or '')}</td><td>{esc(x.get('fix') or '')}</td></tr>")
        out.append("</table>")
    else:
        out.append("<p>Žádné rozpory nebyly nalezeny.</p>")
    return "\n".join(out)
