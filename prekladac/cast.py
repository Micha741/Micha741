"""Vícehlasá audiokniha: přímá řeč, postavy a jejich hlasy.

- přímá řeč: odstavec začínající pomlčkou („– Kam jdeš? – zeptala se Marie. – Domů.“) nebo text v uvozovkách
  („…“, "…", »…«); ostatní text čte vypravěč,
- kdo mluví: jméno postavy v uvozovací větě („zeptala se Marie“), jinak pohlaví podle slovesa („řekl“ / „řekla“),
  v rozhovoru bez uvozovací věty se mluvčí střídají; přesněji určí mluvčí AI (Claude, Gemini, Ollama…),
- postavy: z osnovy knihy (Napsat knihu – jména a popisy), jinak se najdou v textu,
- hlasy: vypravěč, mužské a ženské postavy, případně vlastní hlas pro konkrétní postavu.

Výsledek se ukládá do projektu knihy (klíč „audio_cast“), takže se rozpoznání nemusí opakovat.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter

DASH_START = re.compile(r"^\s*(?:[–—―]\s*|-\s+)(?=\S)")
DASH_SPLIT = re.compile(r"\s+[–—―]\s*|\s+-\s+(?=\S)")
QUOTES = re.compile(r"„([^“”\"]+)[“”\"]|“([^”]+)”|\"([^\"]+)\"|»([^«]+)«|«([^»]+)»")
WORD = re.compile(r"[^\W\d_]+", re.U)

FEMALE_WORDS = {"žena", "ženou", "dívka", "děvče", "holka", "holčička", "matka", "máma", "maminka", "babička",
                "dcera", "sestra", "teta", "tetička", "princezna", "královna", "paní", "slečna", "čarodějnice",
                "víla", "kněžna", "manželka", "dívenka", "stařena", "kmotra", "hraběnka", "učitelka", "ona"}
MALE_WORDS = {"muž", "mužem", "chlapec", "kluk", "hoch", "otec", "táta", "tatínek", "dědeček", "děda", "syn",
              "bratr", "strýc", "princ", "král", "pán", "rytíř", "čaroděj", "kouzelník", "manžel", "stařec",
              "kmotr", "hrabě", "učitel", "drak", "on", "chlapík", "mladík", "kníže"}
MALE_A_NAMES = {"honza", "jirka", "kuba", "pepa", "franta", "standa", "tonda", "vašek", "míla", "sáva", "nikita",
                "luka", "jarda", "láďa", "ruda", "mirek", "béda", "venca", "vojta", "matěj"}
SKIP = {"se", "si", "to", "mu", "jí", "jim", "mi", "tiše", "potichu", "nahlas", "a", "pak", "ještě", "znovu",
        "hned", "rychle", "pomalu", "také", "taky", "ale", "už", "jen", "trochu", "vesele", "smutně", "klidně"}
NOT_NAMES = {"Ano", "Ne", "Pak", "Potom", "Když", "Ale", "A", "To", "Ten", "Ta", "Co", "Kdo", "Jak", "Proč",
             "Bůh", "Pane", "Paní", "Ty", "Vy", "On", "Ona", "Já", "My", "Oni"}


# ------------------------------------------------------------------ přímá řeč
def split_paragraph(p: str) -> list[dict]:
    """Odstavec → úseky {"k": "n" (vypravěč) | "s" (přímá řeč), "t": text}."""
    p = p.strip()
    if not p:
        return []
    if DASH_START.match(p):
        parts = [x.strip() for x in DASH_SPLIT.split(DASH_START.sub("", p, count=1)) if x.strip()]
        return [{"k": "s" if i % 2 == 0 else "n", "t": t} for i, t in enumerate(parts)]
    out, pos = [], 0
    for m in QUOTES.finditer(p):
        before = p[pos:m.start()].strip()
        if before:
            out.append({"k": "n", "t": before})
        speech = next(g for g in m.groups() if g is not None).strip()
        if speech:
            out.append({"k": "s", "t": speech})
        pos = m.end()
    rest = p[pos:].strip()
    if rest:
        out.append({"k": "n", "t": rest})
    return out or [{"k": "n", "t": p}]


def chapter_segments(paras: list[str]) -> list[list[dict]]:
    return [split_paragraph(p) for p in paras]


def text_hash(paras: list[str]) -> str:
    return hashlib.sha1("\n\n".join(paras).encode("utf-8")).hexdigest()[:16]


def saved_entry(store: dict, ci: int, hashes: list[str], key: str) -> tuple[dict | None, bool]:
    """Uložená práce ke kapitole ci (scénář komiksu, scény filmu): (záznam, text_se_změnil).

    Záznam se pozná podle otisku textu kapitoly. Když se kapitola jen posunula (nová kapitola před ní),
    najde se pod jiným číslem. Když se text kapitoly upravil, ruční práce (popisy obrázků, repliky,
    obrázky) se nezahodí – vrátí se se značkou, že text kapitoly je mezitím jiný. Záznam, jehož text
    patří jiné kapitole knihy, se nevezme.
    """
    h = hashes[ci]
    own = store.get(str(ci))
    if own and own.get("hash") == h and own.get(key):
        return own, False
    for v in store.values():
        if isinstance(v, dict) and v.get("hash") == h and v.get(key):
            return v, False
    if own and own.get(key) and own.get("hash") not in set(hashes):
        return own, True
    return None, False


# ------------------------------------------------------------------ postavy a pohlaví
def _stem(name: str) -> str:
    """Kmen jména pro české pády (Marie → Mari, Petr → Petr, Babička → Babičk)."""
    w = name.split()[0] if name.split() else name
    return w[:-1] if len(w) > 4 and w[-1].lower() in "aeiouyáéíóúůý" else w


def gender_of(name: str, description: str = "") -> str:
    """'m', 'f' nebo '?' podle popisu postavy a jména."""
    words = {w.lower() for w in WORD.findall(description)}
    f, m = len(words & FEMALE_WORDS), len(words & MALE_WORDS)
    if f != m:
        return "f" if f > m else "m"
    parts = name.split()
    if not parts:
        return "?"
    if parts[-1].lower().endswith(("ová", "ská", "cká", "ná")) and len(parts) > 1:
        return "f"
    first = parts[0].lower().strip(".,")
    if first in FEMALE_WORDS:
        return "f"
    if first in MALE_WORDS:
        return "m"
    if first.endswith(("a", "e", "ie")) and first not in MALE_A_NAMES and len(first) > 2:
        return "f"
    if first.endswith(("ová",)):
        return "f"
    return "m" if first[-1:].isalpha() else "?"


def verb_gender(narration: str) -> str:
    """Pohlaví mluvčího podle slovesa v uvozovací větě: „řekl“ → m, „řekla“ → f."""
    for w in WORD.findall(narration)[:5]:
        lw = w.lower()
        if lw in SKIP or len(lw) < 3:
            continue
        if lw in ("ona",):
            return "f"
        if lw in ("on",):
            return "m"
        if lw.endswith(("la", "ly")):
            return "f"
        if lw.endswith(("l", "li")):
            return "m"
    return "?"


def cast_from_outline(project: dict) -> dict[str, dict]:
    """Postavy z osnovy (Napsat knihu): {jméno: {"gender": m/f/?}}."""
    out = {}
    for c in (project.get("outline") or {}).get("characters") or []:
        name = (c.get("name") or "").strip()
        if name:
            out[name] = {"gender": gender_of(name, c.get("description") or "")}
    return out


def _find_name(text: str, cast: dict[str, dict]) -> str | None:
    best = None
    for name in cast:
        st = _stem(name)
        if len(st) < 2:
            continue
        m = re.search(r"(?<!\w)" + re.escape(st) + r"\w*", text, re.I if st.islower() else 0)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), name)
    return best[1] if best else None


def find_characters(chapters: list[list[str]], known: dict[str, dict] | None = None, min_count: int = 3) -> dict:
    """Postavy v textu bez osnovy: jména s velkým písmenem v uvozovacích větách („zeptala se Marie“)."""
    names: Counter = Counter()
    genders: dict[str, Counter] = {}
    for paras in chapters:
        for segs in chapter_segments(paras):
            for i, s in enumerate(segs):
                if s["k"] != "n" or not any(x["k"] == "s" for x in segs):
                    continue
                words = WORD.findall(s["t"])
                for j, w in enumerate(words[:8]):
                    if not w[:1].isupper() or w in NOT_NAMES or len(w) < 3:
                        continue
                    if j == 0 and i == 0:  # začátek věty před uvozovkami („Marie řekla: …“) – jméno, ale i jiná slova
                        if not re.search(r"\b\w+(l|la|li|ly)\b", s["t"]):
                            continue
                    names[w] += 1
                    genders.setdefault(w, Counter())[verb_gender(s["t"])] += 1
    out = dict(known or {})
    known_stems = {_stem(n).lower() for n in out}
    for w, n in names.most_common():
        if n < min_count or _stem(w).lower() in known_stems:
            continue
        g = genders[w].most_common()
        gender = next((k for k, _ in g if k != "?"), gender_of(w))
        out[w] = {"gender": gender}
        known_stems.add(_stem(w).lower())
    return out


# ------------------------------------------------------------------ kdo mluví
def attribute(paras: list[str], cast: dict[str, dict], ai_map: dict[str, str] | None = None) -> list[list[dict]]:
    """Úseky kapitoly s mluvčím u přímé řeči: {"k","t","who"} – who = jméno postavy, '@m' / '@f' (jen pohlaví)
    nebo None (neurčeno – čte vypravěč). ai_map {"odstavec:úsek": jméno} má přednost."""
    ai_map = ai_map or {}
    out, recent, quiet = [], [], 0
    for pi, segs in enumerate(chapter_segments(paras)):
        speech = [i for i, s in enumerate(segs) if s["k"] == "s"]
        if not speech:
            out.append(segs)
            quiet += 1
            if quiet >= 2:
                recent = []
            continue
        quiet = 0
        para_who = None
        for i in speech:  # uvozovací věta za replikou, jinak před ní
            near = [segs[j]["t"] for j in (i + 1, i - 1) if 0 <= j < len(segs) and segs[j]["k"] == "n"]
            for t in near:
                name = _find_name(t, cast)
                if name:
                    para_who = name
                    break
                g = verb_gender(t)
                if g != "?" and para_who is None:
                    para_who = "@" + g
            if para_who and not para_who.startswith("@"):
                break
        if para_who is None and len(recent) >= 2:
            para_who = recent[-2]  # rozhovor dvou postav bez uvozovacích vět – střídají se
        for i in speech:
            own = None  # vlastní uvozovací věta hned za replikou („– Do města, – odpověděla Kateřina.“)
            if len(speech) > 1 and i + 1 < len(segs) and segs[i + 1]["k"] == "n":
                t = segs[i + 1]["t"]
                own = _find_name(t, cast)
                if not own and verb_gender(t) != "?" and (para_who or "").startswith("@"):
                    own = "@" + verb_gender(t)
            who = ai_map.get(f"{pi}:{i}", own or para_who)
            segs[i] = dict(segs[i], who=who)
        who = segs[speech[0]].get("who")
        if who and (not recent or recent[-1] != who):
            recent = (recent + [who])[-2:]
        out.append(segs)
    return out


# ------------------------------------------------------------------ hlasy
NARRATOR = "@vypravec"  # postava, kterou čte vypravěč
def voice_for(who: str | None, cast: dict[str, dict], roles: dict) -> str:
    """Klíč hlasu pro mluvčího. roles = {"narrator", "male", "female", "chars": {jméno: hlas}}."""
    narrator = roles["narrator"]
    if not who:
        return narrator
    if who.startswith("@"):
        g = who[1:]
    else:
        own = (roles.get("chars") or {}).get(who)
        if own == NARRATOR:
            return narrator
        if own:
            return own
        g = (cast.get(who) or {}).get("gender", "?")
    if g == "m":
        return roles.get("male") or narrator
    if g == "f":
        return roles.get("female") or narrator
    return narrator


def plan_paragraphs(paras: list[str], cast: dict, roles: dict, ai_map: dict | None = None) -> list[list[tuple]]:
    """Odstavce → [[(text, hlas)]] – sousední úseky se stejným hlasem se spojí."""
    out = []
    for segs in attribute(paras, cast, ai_map):
        row: list[tuple] = []
        for s in segs:
            v = voice_for(s.get("who"), cast, roles) if s["k"] == "s" else roles["narrator"]
            if row and row[-1][1] == v:
                row[-1] = (row[-1][0] + " " + s["t"], v)
            else:
                row.append((s["t"], v))
        out.append(row)
    return out


def stats(chapters: list[list[str]], cast: dict, ai_maps: dict | None = None) -> dict:
    """Kolik replik má která postava (pro přehled v okně): {"lines": n, "by": Counter, "unknown": n}."""
    by: Counter = Counter()
    lines = unknown = 0
    for ci, paras in enumerate(chapters):
        for segs in attribute(paras, cast, (ai_maps or {}).get(ci)):
            for s in segs:
                if s["k"] == "s":
                    lines += 1
                    who = s.get("who")
                    if who is None:
                        unknown += 1
                    else:
                        by[who] += 1
    return {"lines": lines, "by": by, "unknown": unknown}


# ------------------------------------------------------------------ AI: kdo mluví
AI_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "speaker": {"type": "string"},
                           "gender": {"type": "string", "enum": ["m", "f", "?"]}},
            "required": ["id", "speaker", "gender"]}},
    },
    "required": ["lines"],
}
AI_SYSTEM = (
    "Jsi asistent pro namlouvání audioknih. Dostaneš úryvek knihy s očíslovanými odstavci; repliky přímé řeči "
    "jsou označené [R odstavec:úsek]. U KAŽDÉ repliky urči, která postava ji říká (jméno, jak se v knize "
    "postava jmenuje – vždy stejně, v 1. pádu) a její pohlaví (m = muž, f = žena, ? = nevíš). Použij známé "
    "postavy, pokud sedí; jinak nové jméno (např. „strážný“, „stará žena“). Vypravěče ani nepřímou řeč "
    "nepřiřazuj. Odpověz jen JSON.")
AI_CHARS = 9000


def ai_requests(paras: list[str], cast: dict) -> list[tuple[str, list[str]]]:
    """Kapitola → části zadání pro AI [(text, [id replik])] po ~AI_CHARS znacích."""
    chunks, cur, ids, size = [], [], [], 0
    for pi, segs in enumerate(chapter_segments(paras)):
        parts, pids = [], []
        for si, s in enumerate(segs):
            if s["k"] == "s":
                parts.append(f"[R {pi}:{si}] „{s['t']}“")
                pids.append(f"{pi}:{si}")
            else:
                parts.append(s["t"])
        line = f"{pi}. " + " ".join(parts)
        if cur and size + len(line) > AI_CHARS:
            chunks.append(("\n".join(cur), ids))
            cur, ids, size = cur[-3:], [], sum(len(x) for x in cur[-3:])  # kontext z konce předchozí části
        cur.append(line)
        ids += pids
        size += len(line)
    if ids:
        chunks.append(("\n".join(cur), ids))
    return chunks


def ai_attribute(paras: list[str], cast: dict, complete, log=print, cancel=None) -> tuple[dict, dict]:
    """Mluvčí replik pomocí AI. complete(system, user, schema, max_tokens) → dict (backend Napsat knihu).
    Vrátí (ai_map {"o:ú": jméno}, nové postavy {jméno: {"gender"}})."""
    found: dict[str, dict] = {}
    ai_map: dict[str, str] = {}
    for text, ids in ai_requests(paras, cast):
        if cancel is not None and cancel.is_set():
            break
        if not ids:
            continue
        known = {**cast, **found}
        who = "\n".join(f"- {n} ({'muž' if v.get('gender') == 'm' else 'žena' if v.get('gender') == 'f' else '?'})"
                        for n, v in known.items()) or "(zatím žádné)"
        user = f"Známé postavy:\n{who}\n\nÚryvek:\n{text}\n\nRepliky k určení: {', '.join(ids)}"
        data = complete(AI_SYSTEM, user, AI_SCHEMA, max(800, 40 * len(ids)))
        want = set(ids)
        for row in data.get("lines") or []:
            rid, name = str(row.get("id", "")).strip().strip("[]R "), (row.get("speaker") or "").strip()
            if rid not in want or not name or name.lower() in ("vypravěč", "?", "neznámý"):
                continue
            canon = next((n for n in known if _stem(n).lower() == _stem(name).lower()), name)
            ai_map[rid] = canon
            if canon not in cast and canon not in found:
                found[canon] = {"gender": row.get("gender") if row.get("gender") in ("m", "f") else gender_of(canon)}
    return ai_map, found


# ------------------------------------------------------------------ uložení v projektu knihy
def state(project: dict) -> dict:
    """Nastavení vícehlasé audioknihy z projektu (postavy z osnovy + dříve nalezené / upravené)."""
    st = project.get("audio_cast") or {}
    chars = cast_from_outline(project)
    for name, v in (st.get("chars") or {}).items():
        chars[name] = {**chars.get(name, {}), **v}
    return {"enabled": bool(st.get("enabled")), "chars": chars, "male": st.get("male", ""),
            "female": st.get("female", ""), "ai": dict(st.get("ai") or {})}


def save_state(project: dict, st: dict) -> None:
    project["audio_cast"] = {"enabled": st["enabled"], "chars": st["chars"], "male": st["male"],
                             "female": st["female"], "ai": st["ai"]}


def ai_map_for(st: dict, ci: int, paras: list[str]) -> dict | None:
    """Výsledek AI pro kapitolu – jen když se text kapitoly od té doby nezměnil."""
    rec = st["ai"].get(str(ci))
    return rec["map"] if rec and rec.get("hash") == text_hash(paras) else None


def roles_for(st: dict, narrator: str) -> dict:
    return {"narrator": narrator, "male": st["male"] or narrator, "female": st["female"] or narrator,
            "chars": {n: v.get("voice", "") for n, v in st["chars"].items() if v.get("voice")}}


def make_plan(st: dict, narrator: str):
    """plan(index kapitoly, odstavce) → [[(text, hlas)]] pro audiobook.make_audiobook."""
    roles = roles_for(st, narrator)
    return lambda ci, paras: plan_paragraphs(paras, st["chars"], roles, ai_map_for(st, ci, paras))
