"""Napsání knihy podle popisu přes Claude API: osnova → kapitoly → DOCX/EPUB/PDF/AZW3.

Postup:
1. make_outline(): z popisu vznikne osnova (název, shrnutí, postavy, kapitoly).
2. Osnovu si uživatel může upravit jako text (outline_to_text / text_to_outline).
3. write(): kapitoly se píší postupně; každá dostane osnovu, shrnutí předchozích kapitol
   a konec předchozí kapitoly. Po každé kapitole se projekt uloží (*.kniha.json),
   takže po přerušení jde pokračovat.
4. export(): DOCX (nadpisy kapitol) a přes Calibre další formáty.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Callable

from claude_client import PRICES, Cancelled, ClaudeTranslator, ModelError
from converters import docx_prop

OUTLINE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "synopsis": {"type": "string"},
        "characters": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "description": {"type": "string"}},
            "required": ["name", "description"], "additionalProperties": False}},
        "chapters": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "summary": {"type": "string"}},
            "required": ["title", "summary"], "additionalProperties": False}},
    },
    "required": ["title", "synopsis", "characters", "chapters"],
    "additionalProperties": False,
}

CHAPTER_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "summary": {"type": "string"}},
    "required": ["text", "summary"],
    "additionalProperties": False,
}

PROJECT_SUFFIX = ".kniha.json"
TOKENS_PER_WORD = 2.6  # orientačně pro češtinu
CHAPTER_TRIES = 3  # pokusy na kapitolu, když model vrátí useknutou / neplatnou odpověď
SLOVAK_MAX = 0.03  # víc než 3 % jen slovenských slov = model sklouzl do slovenštiny
PART_WORDS = 1000  # Ollama (menší modely v počítači): delší kapitola se píše po částech asi tak dlouhých
PART_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
               "additionalProperties": False}
SUMMARY_SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"],
                  "additionalProperties": False}
TAIL_MARK, WRITTEN_MARK = "\x00KONEC\x00", "\x00NAPSANO\x00"  # místa, kam se doplní text podle místa v kontextu
CHARS_PER_TOKEN = 2.4  # čeština v tokenizérech menších modelů (opatrný odhad)
TAIL_WORDS = 1200  # kolik slov konce předchozí kapitoly dostane model pro plynulé navázání
FACTS_SCHEMA = {"type": "object", "properties": {"facts": {"type": "string"}}, "required": ["facts"],
                "additionalProperties": False}
FACTS_CHARS = 3000  # seznam postav a faktů (Ollama) – nejvýš tolik znaků, ať nezabírá kontext


# Čeština a slovenština si jsou blízké – menší model (Gemma, Qwen) občas sklouzne do slovenštiny. Slova a písmena,
# která jsou jen slovenská (v české knize je model nenapíše):
SLOVAK_WORDS = frozenset("ako alebo ktorý ktorá ktoré ktorí ktorého ktorú som sme ste nie veľmi keď pretože môže môj "
                         "moja ešte teraz tiež hovoril hovorila povedal povedala sa".split())  # „sa“ = české „se“
SLOVAK_LETTERS = set("äôľĺŕ")


def slovak_share(text: str) -> float:
    """Podíl slov, která jsou jen slovenská (0–1)."""
    words = re.findall(r"\w+", text.lower())
    if not words:
        return 0.0
    # + slovenská koncovka -ej („po rozbitej ceste“ – česky „po rozbité cestě“)
    return sum(1 for w in words if w in SLOVAK_WORDS or SLOVAK_LETTERS & set(w)
               or (len(w) >= 5 and w.endswith("ej"))) / len(words)


def is_czech(language: str) -> bool:
    return language.strip().lower().startswith(("češ", "ces", "čes", "czech", "cs"))


def language_rule(language: str) -> str:
    """Věta do zadání: psát jen v cílovém jazyce (u češtiny výslovně ne slovensky)."""
    if is_czech(language):
        return (" Piš výhradně česky (spisovná čeština) – nikdy ne slovensky ani jiným jazykem; "
                "Write only in Czech, never in Slovak.")
    if language.strip().lower().startswith(("slov", "sk")) and "slovin" not in language.lower():
        return " Píš výhradne po slovensky – nie po česky."
    return f" Piš výhradně v jazyce {language}, nepřecházej do jiného jazyka."


def clean_model_text(text: str) -> str:
    """Text od modelu bez zacyklené části (opakované věty) a bez nedokončené věty na konci."""
    from free_engines import repetition_start

    text = (text or "").strip()
    while True:
        cut = repetition_start(text)
        if cut is None:
            break
        text = text[:cut].rstrip()
    return text


def to_sentence_end(text: str) -> str:
    """Useknutý text zkrátit na poslední celou větu (ať kapitola nekončí uprostřed slova)."""
    ends = [m.end() for m in re.finditer(r'[.!?…]["“”»\'’)]*(?=\s|$)', text)]
    return text[:ends[-1]].rstrip() if ends else ""


class BookError(Exception):
    def __init__(self, *args, parts: list[str] | None = None):
        super().__init__(*args)
        self.parts = parts or []  # hotové části kapitoly, než se psaní zastavilo – nesmí se zahodit


# ------------------------------------------------------------ osnova jako text
def outline_to_text(o: dict, summaries: bool = True) -> str:
    lines = [f"NÁZEV: {o.get('title', '')}", "", "SHRNUTÍ:", str(o.get("synopsis") or "").strip(), "", "POSTAVY:"]
    lines += [f"- {c.get('name', '')}: {c.get('description', '')}" for c in o.get("characters", [])]
    lines += ["", "KAPITOLY:"]
    lines += [f"{i}. {ch.get('title', '')}{words_tag(ch.get('words'))}"
              + (f" — {ch.get('summary', '')}" if summaries else "")
              for i, ch in enumerate(o["chapters"], 1)]
    return "\n".join(lines) + "\n"


WORDS_RE = re.compile(r"\s*[\[(]\s*(\d[\d\s]*)\s*slov\w*\s*[\])]\s*$", re.I)


def words_tag(words) -> str:
    return f" [{int(words)} slov]" if words else ""


def split_words(title: str) -> tuple[str, int | None]:
    """„Bitva u řeky [4000 slov]“ → („Bitva u řeky“, 4000). Délka jedné kapitoly v osnově je nepovinná."""
    m = WORDS_RE.search(title)
    if not m:
        return title.strip(), None
    n = int(re.sub(r"\s", "", m.group(1)))
    return title[:m.start()].strip(), max(100, min(n, 20000))


CHAPTER_LINE_RE = re.compile(r"^(\s*\d+[.)]\s*)(.+?)(\s+[—–-]\s+.*)?$")


def set_line_words(line: str, words: int | None) -> str | None:
    """Řádek kapitoly z osnovy s novou délkou (None = výchozí délka). Pro jiné řádky None."""
    m = CHAPTER_LINE_RE.match(line)
    if not m:
        return None
    title, _old = split_words(m.group(2))
    return f"{m.group(1)}{title}{words_tag(words)}{m.group(3) or ''}"


def chapter_words(project: dict, idx: int) -> int:
    """Délka kapitoly: vlastní z osnovy, jinak výchozí „Slov na kapitolu“ knihy."""
    chs = project["outline"]["chapters"]
    return int((chs[idx].get("words") if idx < len(chs) else None) or project["words"])


def total_words(project: dict) -> int:
    return sum(chapter_words(project, i) for i in range(len(project["outline"]["chapters"])))


def text_to_outline(text: str) -> dict:
    """Načte (uživatelem upravenou) osnovu zpět. Kapitoly: „1. Název — obsah“."""
    title_m = re.search(r"^\s*NÁZEV:\s*(.+)$", text, re.M)
    if not title_m:
        raise BookError("V osnově chybí řádek „NÁZEV: …“.")
    sections = re.split(r"^\s*(SHRNUTÍ|POSTAVY|KAPITOLY):\s*$", text, flags=re.M)
    parts = {sections[i]: sections[i + 1] for i in range(1, len(sections) - 1, 2)}
    synopsis = parts.get("SHRNUTÍ", "").strip()
    characters = []
    for line in parts.get("POSTAVY", "").splitlines():
        m = re.match(r"^\s*[-•*]\s*([^:]+):\s*(.+)$", line)
        if m:
            characters.append({"name": m.group(1).strip(), "description": m.group(2).strip()})
        elif line.strip() and characters:  # popis postavy na dalším řádku – nesmí se ztratit
            characters[-1]["description"] = (characters[-1]["description"] + " " + line.strip()).strip()
    chapters = []
    for line in parts.get("KAPITOLY", "").splitlines():
        m = re.match(r"^\s*\d+[.)]\s*(.+?)\s+[—–-]\s+(.+)$", line)
        if m:
            title, summary = m.group(1), m.group(2).strip()
        elif re.match(r"^\s*\d+[.)]\s*\S", line):
            title, summary = re.sub(r"^\s*\d+[.)]\s*", "", line), ""
        else:
            if line.strip() and chapters:  # obsah kapitoly rozepsaný na víc řádků – patří k ní
                chapters[-1]["summary"] = (chapters[-1]["summary"] + " " + line.strip().lstrip("—–- ")).strip()
            continue
        title, words = split_words(title)
        ch = {"title": title, "summary": summary}
        if words:
            ch["words"] = words
        chapters.append(ch)
    if not chapters:
        raise BookError("V osnově nejsou žádné kapitoly (řádky „1. Název — obsah“ pod „KAPITOLY:“).")
    return {"title": title_m.group(1).strip(), "synopsis": synopsis, "characters": characters,
            "chapters": chapters}


def safe_name(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title).strip().rstrip(".")
    return name[:80] or "Kniha"


# ---------------------------------------------------------------- projekt
def save_project(path: Path, project: dict, backup: bool = True) -> None:
    """Uloží projekt bezpečně (přes dočasný soubor); předchozí verze zůstane jako *.bak."""
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
    if backup and path.exists():
        bak = path.with_name(path.name + ".bak")
        try:
            path.replace(bak)
        except OSError:
            pass
    tmp.replace(path)


def load_project(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "outline" not in data or "chapters" not in data:
        raise BookError("Soubor není rozepsaná kniha z Překladače.")
    return data


class ClaudeBackend:
    """Claude API: začátek zadání (osnova) se ukládá do mezipaměti, takže se neplatí u každé kapitoly znovu."""

    name = "Claude"

    def __init__(self, api_key: str, model: str, language: str, log, cancel_event, effort: str = "high"):
        self.model = model
        self.claude = ClaudeTranslator(api_key=api_key, model=model, target_lang=language, log=log,
                                       cancel_event=cancel_event, effort=effort)

    def complete(self, system: str, user: str, schema: dict, max_tokens: int, cache: bool = False,
                 temperature: float | None = None) -> dict:  # Claude přemýšlí – teplotu neposílá
        sys_blocks = [{"type": "text", "text": system, **({"cache_control": {"type": "ephemeral"}} if cache else {})}]
        return self.claude._call(sys_blocks, [{"type": "text", "text": user}], schema, max_tokens=max_tokens)

    def price_note(self, in_tokens: float, out_tokens: float) -> str:
        p_in, p_out = PRICES.get(self.model, (4.0, 20.0))
        low = in_tokens * p_in / 1e6 + out_tokens * p_out / 1e6
        return f"Orientační cena: ${low:.0f}–{low * 1.6:.0f} (platí se z kreditu Claude API)."

    def cost_summary(self) -> str:
        return self.claude.cost_summary()


class EngineBackend:
    """Gemini, Ollama nebo služba kompatibilní s OpenAI (DeepSeek, Mistral, OpenRouter…)."""

    def __init__(self, engine, cancel_event: threading.Event | None = None):
        self.engine = engine
        self.name = engine.name
        self.cancel_event = cancel_event or threading.Event()
        if hasattr(engine, "cancel_event"):
            engine.cancel_event = self.cancel_event  # Ollama: Zastavit přeruší i rozepsanou část kapitoly

    def complete(self, system: str, user: str, schema: dict, max_tokens: int, cache: bool = False,
                 temperature: float | None = None) -> dict:
        from free_engines import BadResponse

        if self.cancel_event.is_set():
            raise Cancelled()
        try:
            return self.engine._complete_json(system, [{"text": user}], schema, max_tokens=max_tokens,
                                              temperature=self._temperature() if temperature is None else temperature)
        except (BadResponse, json.JSONDecodeError, KeyError, TypeError) as e:
            err = ModelError(str(e))
            err.partial = getattr(e, "partial", "")  # co model stihl napsat, než se usekl / zacyklil
            raise err from e

    def _temperature(self) -> float:
        """Menší model v počítači (Ollama, llama.cpp) píše s nižší teplotou – méně nesmyslných slovních spojení."""
        from free_engines import LOCAL_TEMPERATURE, LlamaCppEngine, OllamaEngine

        return LOCAL_TEMPERATURE if isinstance(self.engine, (OllamaEngine, LlamaCppEngine)) else 0.8

    def price_note(self, in_tokens: float, out_tokens: float) -> str:
        from free_engines import GeminiEngine, LlamaCppEngine, OllamaEngine

        if isinstance(self.engine, (OllamaEngine, LlamaCppEngine)):
            return "Zdarma (běží ve vašem počítači; psaní může trvat hodiny)."
        if isinstance(self.engine, GeminiEngine):
            return "V bezplatné úrovni Gemini zdarma, ale s limity požadavků (psaní může trvat déle)."
        return (f"Cena podle ceníku služby {self.name}: zhruba {in_tokens / 1e6:.2f} mil. vstupních "
                f"a {out_tokens / 1e6:.2f} mil. výstupních tokenů.")

    def cost_summary(self) -> str:
        return self.engine.usage_info() or f"{self.name}: hotovo"


class BookWriter:
    def __init__(self, backend, language: str = "čeština", log: Callable[[str], None] = print,
                 reviewer=None, review_mode: str = "fix"):
        self.backend = backend
        self.language = language
        self.log = log
        self.reviewer = reviewer  # druhý model (redaktor): po každé kapitole ji zkontroluje / opraví
        self.review_mode = review_mode

    def _review(self, project: dict, idx: int) -> None:
        """Redaktor (jiný model) zkontroluje právě napsanou kapitolu; chyba kontroly psaní nezastaví."""
        if self.reviewer is None or project["chapters"][idx].get("pending"):
            return
        self.log(f"  🧑‍🏫 redaktor {self.reviewer.name} kontroluje kapitolu {idx + 1}…")
        try:
            res = apply_review(project, idx, review_chapter(self.reviewer, project, idx, self.review_mode,
                                                            self.language), self.reviewer.name)
        except Cancelled:
            raise
        except (BookError, ModelError) as e:
            self.log(f"  ⚠ kontrola kapitoly {idx + 1} se nepovedla ({e}) – kapitola zůstává, jak ji napsal "
                     f"{self.backend.name}.")
            return
        if "suggestions" in res:
            self.log(f"  💡 redaktor navrhl {len(res['suggestions'])} oprav – přijmete je v okně knihy "
                     "(🧑‍🏫 Návrhy redaktora)")
            return
        notes = res.get("notes") or []
        what = "opravil" if res.get("text") else "našel"
        self.log(f"  ✓ redaktor {what}: " + ("; ".join(notes[:3]) + (" …" if len(notes) > 3 else "")
                                             if notes else "bez připomínek"))

    # ------------------------------------------------------------ odhad
    def estimate(self, chapters: int, words: int) -> str:
        out_tokens = chapters * words * TOKENS_PER_WORD * 1.6  # + přemýšlení modelu
        in_tokens = chapters * (4000 + TAIL_WORDS * TOKENS_PER_WORD + chapters * 120)
        return (f"{chapters} kapitol × ~{words} slov ≈ {chapters * words:,} slov (asi {chapters * words // 300} stran). "
                .replace(",", " ") + self.backend.price_note(in_tokens, out_tokens))

    # ------------------------------------------------------------ osnova
    def make_outline(self, description: str, chapters: int, words: int, style: str = "") -> dict:
        system = (
            "Jsi zkušený spisovatel a editor. Na základě zadání navrhni osnovu knihy v jazyce: "
            f"{self.language}. Vymysli výstižný název, krátké shrnutí celého příběhu (5–8 vět), "
            "hlavní postavy (jméno a krátký popis: věk, povaha, role v příběhu) a přesně "
            f"{chapters} kapitol. U každé kapitoly uveď název a 2–4 věty, co se v ní stane. "
            "Děj musí mít jasný vývoj, napětí a uspokojivé zakončení; kapitoly na sebe logicky navazují. "
            "Vše piš v zadaném jazyce." + language_rule(self.language)
        )
        user = f"ZADÁNÍ KNIHY:\n{description.strip()}\n\nPočet kapitol: {chapters}\nDélka kapitoly: asi {words} slov"
        if style.strip():
            user += f"\nŽánr a styl: {style.strip()}"
        self.log("Navrhuji osnovu…")
        outline = self.backend.complete(system, user, OUTLINE_SCHEMA, max_tokens=16000)
        if not outline.get("chapters"):
            raise BookError("Model nevrátil žádné kapitoly.")
        return outline

    # ----------------------------------------------------------- kapitoly
    def _chapter_system(self, project: dict) -> str:
        o = project["outline"]
        text = (
            f"Jsi zkušený spisovatel. Píšeš knihu v jazyce: {self.language}. Piš čtivě, přirozeně a s citem "
            "pro jazyk: živé popisy, uvěřitelné dialogy (v češtině s uvozovkami „ “), střídání tempa, "
            "vnitřní prožitky postav. Drž se osnovy, jmen a povah postav. Nové pojmenované postavy nepřidávej, pokud je "
            "osnova kapitoly nevyžaduje; vedlejší osoby (prodavač, řidič, soused) jen bez jména a jen když to děj "
            "nutně potřebuje. Neprozrazuj předčasně, co se stane "
            "v pozdějších kapitolách. Neopakuj stále stejné obraty. "
            "Text kapitoly piš jako souvislou prózu v odstavcích oddělených prázdným řádkem, bez nadpisu "
            "kapitoly, bez Markdownu a bez komentářů pro autora. Kromě textu vrať i " + self._summary_rule()
            + " – slouží k navázání dalších kapitol." + language_rule(self.language)
        )
        if project.get("style"):
            text += f"\n\nŽánr a styl: {project['style']}"
        desc, outline = project.get("description", "").strip(), outline_to_text(o)
        ctx = self._ctx()
        if ctx is not None:  # llama.cpp: pokyny zaberou nejvýš asi čtvrtinu kontextu, ať zbude na text kapitoly
            limit = int(ctx * 0.22 * CHARS_PER_TOKEN)
            if len(text) + len(desc) + len(outline) > limit:
                # obsah aktuální a další kapitoly dostane model v zadání – v osnově stačí názvy kapitol
                outline = outline_to_text(o, summaries=False)
                desc = desc[:max(400, limit - len(text) - len(outline))]
                if len(text) + len(desc) + len(outline) > limit:
                    outline = outline[:max(800, limit - len(text) - len(desc))].rsplit("\n", 1)[0] + "\n"
        text += "\n\nPŮVODNÍ ZADÁNÍ:\n" + desc
        text += "\n\nOSNOVA KNIHY:\n" + outline
        return text

    def _summary_rule(self) -> str:
        """Jak podrobné shrnutí kapitoly: menší model v počítači (Ollama) potřebuje víc, aby neztrácel děj."""
        if self._part_words():
            return ("podrobné shrnutí kapitoly (8–10 vět: co se stalo, kdo co ví a co komu řekl nebo slíbil, kde "
                    "a v jakém stavu postavy končí, které dějové linky zůstaly otevřené)")
        return "stručné shrnutí kapitoly (4–6 vět: co se stalo, kdo co ví, v jakém stavu postavy končí)"

    def _chapter_prompt(self, project: dict, idx: int, part: tuple[int, int, int] | None = None,
                        written: str = "") -> str:
        chapters = project["outline"]["chapters"]
        self._sys_chars = len(self._chapter_system(project))
        done = project["chapters"][:idx]  # přeskočená kapitola se dopisuje až na konci – jen to, co bylo před ní
        parts = []
        if project.get("facts"):
            parts.append("POSTAVY A FAKTA DOSAVADNÍHO DĚJE (drž se jich – jména, vztahy, kdo co ví):\n"
                         + self._fit_facts(project["facts"].strip(), idx, project) + "\n")
        if done:
            parts.append("CO SE STALO V PŘEDCHOZÍCH KAPITOLÁCH:")
            room = self._prompt_room(min(chapter_words(project, idx), self._part_words() or 10 ** 9))
            parts += past_summaries(done, chapters, None if room is None else room // 4)
            if done[-1].get("text"):
                tail = " ".join(done[-1]["text"].split()[-TAIL_WORDS:])
                parts.append(f"\nKONEC PŘEDCHOZÍ KAPITOLY (pro plynulé navázání):\n…{TAIL_MARK}")
        ch = chapters[idx]
        parts.append(f"\nNapiš kapitolu {idx + 1} z {len(chapters)}: „{ch['title']}“.")
        if ch.get("summary"):
            parts.append(f"Obsah podle osnovy: {ch['summary']}")
        w = chapter_words(project, idx)
        last_part = part is None or part[0] == part[1] - 1
        if part is None:
            parts.append(f"Délka: přibližně {w} slov – na délce záleží: napiš aspoň {int(w * 0.85)} a nejvýš "
                         f"{int(w * 1.2)} slov. Když děj z osnovy nevystačí, rozveď scény, dialogy, popisy a "
                         "prožitky postav; nepřidávej ale děj z dalších kapitol.")
        else:
            p, n, per = part
            parts.append(f"Kapitola má asi {w} slov a píšeš ji po částech. Teď napiš ČÁST {p + 1} z {n}: přibližně "
                         f"{per} slov (aspoň {int(per * 0.8)}). Rozveď scény, dialogy, popisy a prožitky postav; "
                         "děj kapitoly podle osnovy si rozlož rovnoměrně do všech částí.")
            if p == 0:
                parts.append("Začni začátkem kapitoly. Kapitolu ještě neukončuj – pokračovat se bude další částí.")
            elif not last_part:
                parts.append("Navaž přesně tam, kde už napsaný text kapitoly končí (nic z něj neopakuj), a posuň "
                             "děj dál. Kapitolu ještě neukončuj.")
            else:
                parts.append("Navaž přesně tam, kde už napsaný text kapitoly končí (nic z něj neopakuj), "
                             "dovyprávěj zbytek děje kapitoly podle osnovy a kapitolu uzavři. Shrnutí (summary) "
                             "napiš za celou kapitolu.")
            if written:
                parts.append("\nUŽ NAPSANÝ ZAČÁTEK TÉTO KAPITOLY:\n" + WRITTEN_MARK)
        if idx == len(chapters) - 1 and last_part:
            parts.append("Je to poslední kapitola – příběh uzavři.")
        if self._part_words():
            # menší model se nejvíc řídí koncem zadání – to nejdůležitější ještě jednou na konec
            rem = ["\nPŘIPOMENUTÍ (nejdůležitější pro tuto kapitolu):"]
            if done and done[-1].get("summary"):
                rem.append(f"- Předchozí kapitola skončila takto: {done[-1].get('summary') or ''}")
            rem.append(f"- Tato kapitola {idx + 1} („{ch['title']}“) má podle osnovy: "
                       f"{ch.get('summary') or ch['title']}")
            if idx + 1 < len(chapters):
                nxt = chapters[idx + 1]
                rem.append(f"- Další kapitola („{nxt['title']}“) bude o: {nxt.get('summary') or nxt['title']} – "
                           "to ještě NEPIŠ, jen k tomu děj směřuj.")
            rem.append("- Zachovej jména, povahy a vztahy postav i to, co už se stalo; nic si neprotiřeč.")
            names = [c.get("name", "").strip() for c in project["outline"].get("characters") or [] if c.get("name")]
            if names:
                rem.append("- Postavy se jménem jsou jen: " + ", ".join(names) + " – jiné nevymýšlej.")
            parts += rem
        worn = overused_phrases([c.get("text") or "" for c in done] + [written])
        if worn:  # obraty, které model v knize omílá – výslovně zakázat (menší model je jinak opakuje dál)
            parts.append("- NEPOUŽÍVEJ tyto obraty, v knize už jsou mnohokrát: " + "; ".join(f"„{p}…“" for p in worn)
                         + ". Piš jinými slovy a posouvej děj podle osnovy.")
        text = "\n".join(parts)
        tail = locals().get("tail", "")
        written = written[-12000:]
        room = self._prompt_room(w if part is None else part[2])
        if room is not None:  # llama.cpp: zadání + odpověď se musí vejít do kontextu (jinak se odpověď usekne)
            free = max(0, room - len(text) + len(TAIL_MARK) + len(WRITTEN_MARK))
            written = written[-max(min(1500, room // 5), free * 2 // 3):] if written else ""  # navázání je důležitější
            free -= len(written)
            tail = tail[-max(min(600, room // 10), free):] if tail else ""
            over = len(text) - len(TAIL_MARK) - len(WRITTEN_MARK) + len(tail) + len(written) - room
            if over > 0:  # malý kontext: pevné pokyny zabraly víc – ubrat z navazujícího textu (aspoň kus zůstane)
                cut = min(over, max(0, len(tail) - 300))
                tail, over = tail[cut:], over - cut
                written = written[min(over, max(0, len(written) - 500)):]
        return text.replace(TAIL_MARK, tail).replace(WRITTEN_MARK, written)

    def _fit_facts(self, facts: str, idx: int, project: dict) -> str:
        """Seznam postav a faktů – u malého kontextu llama.cpp jen tolik řádků, kolik se vejde (nejdůležitější
        bývají nahoře)."""
        room = self._prompt_room(min(chapter_words(project, idx), self._part_words() or 10 ** 9))
        if room is None or len(facts) <= room // 5:
            return facts
        return facts[:room // 5].rsplit("\n", 1)[0]

    def _text_room(self, out_words: int, used: int = 0) -> int:
        """Kolik znaků kapitoly poslat ke shrnutí / seznamu faktů: 20 000, u llama.cpp jen kolik se vejde."""
        room = self._prompt_room(out_words)
        return 20000 if room is None else max(2000, min(20000, room - used - 1000))

    def _ctx(self) -> int | None:
        """Kontext llama.cpp v tokenech (Nastavení → llama.cpp → Kontext); None = jiná služba (bez pevného omezení)."""
        from free_engines import LlamaCppEngine

        if not isinstance(getattr(self.backend, "engine", None), LlamaCppEngine):
            return None
        import llama_local

        return int(llama_local.SETTINGS.get("ctx") or 8192)

    def _prompt_room(self, out_words: int) -> int | None:
        """llama.cpp má pevný kontext: kolik znaků smí mít zadání, aby se vešly i pokyny systému (osnova) a odpověď
        o out_words slovech. Napsaný začátek kapitoly a konec předchozí se pak zkrátí. None = bez omezení."""
        ctx = self._ctx()
        if ctx is None:
            return None
        system = getattr(self, "_sys_chars", 1500) / CHARS_PER_TOKEN
        tokens = ctx - int(out_words * TOKENS_PER_WORD * 1.25) - system - 300  # odpověď (+ shrnutí, JSON), rezerva
        return max(1500, int(tokens * CHARS_PER_TOKEN))

    def write(self, project: dict, project_path: Path, progress: Callable[[float], None] = lambda f: None) -> dict:
        """Dopíše chybějící kapitoly; po každé kapitole uloží projekt."""
        chapters = project["outline"]["chapters"]
        system = self._chapter_system(project)
        engine = getattr(self.backend, "engine", None)
        if engine is not None and getattr(engine, "log", None) is None and hasattr(engine, "OTHER_MODELS"):
            engine.log = self.log  # Gemini: přechod na jiný model (přetížení) je vidět v záznamu
        live = engine is not None and hasattr(engine, "on_partial")  # Ollama: průběh i uvnitř kapitoly
        if engine is not None and hasattr(engine, "on_log") and engine.on_log is None:
            engine.on_log = self.log  # Ollama: kolik modelu běží na grafické kartě
        try:
            return self._write_chapters(project, project_path, progress, chapters, system, engine if live else None)
        finally:
            if live:
                engine.on_partial, engine.expect_chars = None, None

    def _write_chapters(self, project, project_path, progress, chapters, system, engine) -> dict:
        n = len(chapters)
        ctx, rec = self._ctx(), recommended_ctx(project)
        if ctx is not None and ctx < rec:
            self.log(f"ℹ Kontext llama.cpp je {ctx} tokenů – pro knihu s {n} kapitolami doporučuji {rec} "
                     "(Nastavení → llama.cpp → Kontext; zabere víc paměti grafické karty). Psát půjde i tak, "
                     "jen model uvidí méně z předchozího textu a osnovy.")
        for idx in range(len(project["chapters"]), n):
            self.log(f"Píšu kapitolu {idx + 1}/{n}: {chapters[idx]['title']}…")
            try:
                ch = self._write_one(project, idx, system, engine, progress,
                                     lambda: save_project(project_path, project))
            except BookError as e:
                # i po několika pokusech nic – kapitolu přeskočit (místo ní zatím obsah z osnovy) a psát dál,
                # ať psaní přes noc nestojí; dopíše se na konci
                self.log(f"  ⚠ kapitolu {idx + 1} přeskakuji ({e}) – zkusím ji znovu, až bude zbytek knihy hotový.")
                ch = {"text": "\n\n".join(e.parts), "summary": chapters[idx].get("summary") or chapters[idx]["title"],
                      "pending": True, "parts": e.parts}
                if e.parts:
                    self.log(f"    napsané části ({len(e.parts)}) zůstávají uložené – při dopisování se na ně naváže")
            project.pop("draft", None)
            project["chapters"].append(ch)
            if not ch.get("pending"):
                self._review(project, idx)
                self._update_facts(project, idx, engine)
            save_project(project_path, project)
            if not ch.get("pending"):
                self.log(f"  ✓ kapitola {idx + 1} hotová ({len(ch['text'].split()):,} slov) – {self.backend.cost_summary()}"
                         .replace(",", " "))
            progress(chapters_written(project) / n)  # přeskočené se nepočítají – lišta neukáže 100 %, dokud se dopisuje
        failed = []
        todo = pending_chapters(project)
        if todo:  # „hotová“ poslední kapitola ≠ hotová kniha – říct, co ještě zbývá
            self.log(f"Kniha ještě není celá: dopisuji {len(todo)} přeskočen{'ou kapitolu' if len(todo) == 1 else 'é kapitoly'}"
                     f" ({', '.join(str(i + 1) for i in todo)}), které se napoprvé nepovedly…")
        for idx in todo:
            self.log(f"Dopisuji přeskočenou kapitolu {idx + 1}/{n}: {chapters[idx]['title']}…")
            try:
                project["chapters"][idx] = self._write_one(project, idx, system, engine, progress,
                                                           lambda: save_project(project_path, project))
            except BookError as e:
                self.log(f"  ✗ kapitola {idx + 1} se nepovedla ani teď ({e}).")
                ch = project["chapters"][idx]
                if len(e.parts) >= len(ch.get("parts") or []):  # napsané části si nechat (a ukázat v knize)
                    ch.update(parts=e.parts, text="\n\n".join(e.parts))
                    save_project(project_path, project)
                if ch.get("parts"):
                    self.log(f"    {len(ch['parts'])} napsaných částí zůstává v knize – dopíše se jen zbytek")
                failed.append(idx + 1)
                continue
            project.pop("draft", None)
            self._review(project, idx)
            self._update_facts(project, idx, engine)
            save_project(project_path, project)
            self.log(f"  ✓ kapitola {idx + 1} hotová ({len(project['chapters'][idx]['text'].split()):,} slov)"
                     .replace(",", " "))
            progress(chapters_written(project) / n)
        found = add_repeat_suggestions(project)
        if found:  # model po částech občas napíše odstavec dvakrát – nabídnout ke smazání
            save_project(project_path, project)
            self.log(f"🔁 V knize je {found}× zopakovaný text (odstavec napsaný dvakrát) – ✏ Upravit knihu → "
                     "🧑‍🏫 Návrhy redaktora: je barevně v textu, „Přijmout“ ho smaže.")
        if failed:
            raise BookError(f"Kapitoly {', '.join(map(str, failed))} se nepodařilo napsat ani po opakovaných "
                            "pokusech. Ostatní kapitoly jsou hotové a uložené – kliknutím na „2. Napsat knihu“ "
                            "se program o chybějící kapitoly pokusí znovu. U Ollamy pomůže jiný model "
                            "(Nastavení → Ollama → Model) nebo kratší kapitoly.")
        return project

    def _part_words(self) -> int:
        """Ollama: kapitolu psát po částech – menší model dlouhý text najednou nenapíše (zkrátí ho nebo se zacyklí)."""
        from free_engines import LlamaCppEngine, OllamaEngine

        eng = getattr(self.backend, "engine", None)
        if isinstance(eng, LlamaCppEngine):  # pevný kontext: odpověď smí zabrat asi třetinu (4 000 → 400 slov)
            ctx = self._ctx() or 8192
            return max(300, min(PART_WORDS, int(ctx * 0.32 / (TOKENS_PER_WORD * 1.25)) // 50 * 50))
        return PART_WORDS if isinstance(eng, OllamaEngine) else 0

    def _write_one(self, project, idx, system, engine, progress, save=None) -> dict:
        """Jedna kapitola: najednou, nebo (Ollama) po částech; useknutou / neplatnou odpověď zkusí znovu."""
        n = len(project["outline"]["chapters"])
        target = chapter_words(project, idx)
        pw = self._part_words()
        nparts = max(2, round(target / pw)) if pw and target > pw * 1.4 else 1
        shown = [0]

        def live(p, words):
            if engine is None:
                return

            def part(f):
                done = (p + f) / nparts
                # hotové kapitoly + rozepsaná (ne pořadí kapitoly – po přeskočené by lišta ukazovala víc, než je)
                progress(min(0.999, (chapters_written(project) + done) / n))
                pct = int(done * 100) // 10 * 10
                if shown[0] < pct < 100:
                    shown[0] = pct
                    self.log(f"  … kapitola {idx + 1}: asi {pct} %")

            shown[0] = int(p / nparts * 100) // 10 * 10
            engine.on_partial = part
            engine.expect_chars = int(words * 6.5) + 600  # text (+ shrnutí) v JSON

        if nparts > 1:
            per = target // nparts
            # hotové části se průběžně ukládají (project["draft"]) – po Zastavit / pádu se na ně naváže
            draft = project.get("draft") or {}
            texts, summary = [], ""
            old = project["chapters"][idx] if idx < len(project["chapters"]) else {}
            if draft.get("chapter") == idx and draft.get("nparts") == nparts:
                texts = [t for t in draft.get("parts") or [] if isinstance(t, str)][:nparts - 1]
            elif old.get("pending") and old.get("parts"):  # přeskočená kapitola: navázat na její hotové části
                texts = [t for t in old["parts"] if isinstance(t, str)][:nparts - 1]
            if texts:
                self.log(f"  navazuji na uložené části kapitoly {idx + 1} ({len(texts)} z {nparts} hotové)")
            for p in range(len(texts), nparts):
                last = p == nparts - 1
                live(p, per)
                prompt = self._chapter_prompt(project, idx, (p, nparts, per), "\n\n".join(texts))
                try:
                    res = self._ask(system, prompt, CHAPTER_SCHEMA if last else PART_SCHEMA,
                                    int(per * TOKENS_PER_WORD * 2) + 2000, idx, max(80, per // 3),
                                    lambda: live(p, per))
                except BookError as e:  # hotové části se nezahodí – kapitola je přeskočená, ale s nimi
                    raise BookError(str(e), parts=list(texts)) from e
                texts.append(res["text"])
                summary = res.get("summary", "")
                if not last and save is not None:
                    project["draft"] = {"chapter": idx, "nparts": nparts, "parts": list(texts)}
                    save()
                if not last:
                    self.log(f"  … kapitola {idx + 1}: část {p + 1} z {nparts} hotová "
                             f"({len(res['text'].split())} slov)")
            text = "\n\n".join(texts)
            if not summary:
                summary = self._summary(text, project, idx, engine)
            return {"text": text, "summary": summary}

        live(0, target)
        prompt = self._chapter_prompt(project, idx)
        # text + přemýšlení modelu; rezerva, aby se kapitola neusekla
        max_tokens = min(64000, int(target * TOKENS_PER_WORD * 4) + 16000)
        res = self._ask(system, prompt, CHAPTER_SCHEMA, max_tokens, idx, int(target * 0.4), lambda: live(0, target))
        text = res["text"]
        if len(text.split()) < target * 0.6:  # model psal výrazně kratší – jeden pokus o delší verzi
            words = len(text.split())
            self.log(f"  kapitola má jen {words} slov z ~{target}, píšu ji znovu podrobněji…")
            retry = (prompt + f"\n\nPOZOR: předchozí verze měla jen {words} slov, to je málo. Napiš kapitolu "
                     f"znovu, mnohem podrobněji – alespoň {int(target * 0.85)} slov.")
            live(0, target)  # delší verze: průběh znovu od začátku
            try:
                res2 = self.backend.complete(system, retry, CHAPTER_SCHEMA, max_tokens=max_tokens, cache=True)
                text2 = clean_model_text(res2["text"])
                if len(text2.split()) > words:
                    res, text = {"text": text2, "summary": res2.get("summary") or ""}, text2
            except ModelError as e:
                self.log(f"  delší verze se nepovedla ({e}), ponechávám kratší.")
        if not res.get("summary"):
            res["summary"] = self._summary(text, project, idx, engine)
        return {"text": text, "summary": (res.get("summary") or "").strip()}

    def _ask(self, system, prompt, schema, max_tokens, idx, min_words, restart) -> dict:
        """Dotaz na text kapitoly (nebo její části): až CHAPTER_TRIES pokusů. Když se model usekne nebo zacyklí,
        použije se text, který stihl napsat (bez opakování, do poslední celé věty), pokud je dost dlouhý."""
        for attempt in range(1, CHAPTER_TRIES + 1):
            try:
                res = self.backend.complete(system, prompt, schema, max_tokens=max_tokens, cache=True)
                text = clean_model_text(res["text"])
                if not text:
                    raise ModelError("model vrátil prázdný text")
                loops = overused_phrases([text])
                if loops and attempt < CHAPTER_TRIES:
                    self.log(f"  ⚠ model v kapitole {idx + 1} omílá stále stejný obrat („{loops[0]}…“) – píšu ji "
                             f"znovu (pokus {attempt + 1} z {CHAPTER_TRIES})…")
                    prompt += ("\n\nPOZOR: předchozí verze pořád opakovala tyto obraty: "
                               + "; ".join(f"„{p}…“" for p in loops) + ". Nepoužívej je, piš jinými slovy.")
                    restart()
                    continue
                if is_czech(self.language) and slovak_share(text) > SLOVAK_MAX and attempt < CHAPTER_TRIES:
                    self.log(f"  ⚠ model psal kapitolu {idx + 1} slovensky – píšu ji znovu česky "
                             f"(pokus {attempt + 1} z {CHAPTER_TRIES})…")
                    if "NE SLOVENSKY" not in prompt:
                        prompt += ("\n\nPOZOR: předchozí verze byla napsaná slovensky. Piš ČESKY, NE SLOVENSKY – "
                                   "česká slova a pravopis (který, jako, nebo, jsem, není, velmi, když, protože).")
                    restart()
                    continue
                return {"text": text, "summary": (res.get("summary") or "").strip()}
            except ModelError as e:
                rescued = to_sentence_end(clean_model_text(getattr(e, "partial", "")))
                if len(rescued.split()) >= min_words:
                    self.log(f"  ⚠ {e} – beru napsaný text bez opakování ({len(rescued.split())} slov)")
                    return {"text": rescued, "summary": ""}
                if attempt == CHAPTER_TRIES:
                    raise BookError(f"{CHAPTER_TRIES}× neúplná odpověď modelu: {e}") from e
                # neúplná / useknutá odpověď (hlavně menší modely v Ollamě) – další pokus většinou vyjde
                self.log(f"  ⚠ odpověď modelu nebyla celá ({e}), píšu kapitolu {idx + 1} znovu "
                         f"(pokus {attempt + 1} z {CHAPTER_TRIES})…")
                restart()

    def _update_facts(self, project: dict, idx: int, engine) -> None:
        """Ollama: po kapitole doplní seznam postav a faktů (kdo je kdo, vztahy, co kdo ví, předměty, místa) –
        dostane ho každá další kapitola, aby menší model nezapomínal jména a souvislosti."""
        if not self._part_words():
            return
        saved = getattr(engine, "on_partial", None) if engine is not None else None
        if engine is not None:
            engine.on_partial = None
        old = (project.get("facts") or "").strip()
        try:
            res = self.backend.complete(
                f"Jsi pečlivý redaktor knihy. Piš v jazyce: {self.language}." + language_rule(self.language),
                "Veď stručný seznam postav a faktů knihy, aby se v dalších kapitolách nic nepopletlo. Uprav "
                "dosavadní seznam podle nové kapitoly: postavy (jméno, kdo to je, vztahy, kde je a v jakém stavu, "
                "co ví), důležité předměty, místa, sliby a nevyřešené dějové linky. Jen fakta, krátké řádky "
                "s pomlčkou, nejvýš asi 250 slov; vyřazené nebo vyřešené věci zkrať.\n\n"
                f"DOSAVADNÍ SEZNAM:\n{old or '(zatím prázdný)'}\n\n"
                f"KAPITOLA {idx + 1}:\n" + project["chapters"][idx]["text"][-self._text_room(400, len(old)):],
                FACTS_SCHEMA, max_tokens=1500)
            facts = (res.get("facts") or "").strip()
            if facts:
                project["facts"] = facts[:FACTS_CHARS]
                self.log("  📋 seznam postav a faktů doplněn")
        except ModelError:
            pass  # jen pomůcka – psaní pokračuje i bez ní
        finally:
            if engine is not None:
                engine.on_partial = saved

    def _summary(self, text: str, project: dict, idx: int, engine) -> str:
        """Shrnutí kapitoly zvlášť (když ho model nevrátil) – pro navázání dalších kapitol."""
        fallback = project["outline"]["chapters"][idx].get("summary") or project["outline"]["chapters"][idx]["title"]
        saved = getattr(engine, "on_partial", None) if engine is not None else None
        if engine is not None:
            engine.on_partial = None
        try:
            res = self.backend.complete(
                f"Jsi redaktor. Piš v jazyce: {self.language}." + language_rule(self.language),
                f"Napiš {self._summary_rule()} této kapitoly knihy.\n\n"
                + text[-self._text_room(300):], SUMMARY_SCHEMA, max_tokens=1500)
            return (res.get("summary") or "").strip() or fallback
        except ModelError:
            return fallback
        finally:
            if engine is not None:
                engine.on_partial = saved


def pending_chapters(project: dict) -> list[int]:
    """Kapitoly přeskočené při psaní (zatím bez textu) – dopíšou se při dalším „Napsat knihu“."""
    return [i for i, c in enumerate(project.get("chapters") or []) if c.get("pending")]


def past_summaries(done: list[dict], outline_chapters: list[dict], limit: int | None) -> list[str]:
    """Shrnutí předchozích kapitol do zadání. S omezeným kontextem (llama.cpp) a dlouhou knihou: poslední 3 celé,
    starší jen první věta, a když to pořád nestačí, nejstarší jen názvem – jinak by u 15. kapitoly ze 20 samotná
    shrnutí zaplnila kontext a odpověď by se usekla."""
    def title(i):
        return (outline_chapters[i].get("title") if i < len(outline_chapters) else "") or f"kapitola {i + 1}"

    full = [f"{i}. {c.get('summary') or title(i - 1)}" for i, c in enumerate(done, 1)]
    if limit is None or sum(len(x) + 1 for x in full) <= limit:
        return full
    out = list(full)
    for k in range(len(out) - 3):  # starší než poslední 3: jen první věta
        first = re.split(r"(?<=[.!?…])\s", done[k].get("summary") or "", maxsplit=1)[0][:220]
        out[k] = f"{k + 1}. {first or title(k)}"
    k = 0
    while sum(len(x) + 1 for x in out) > limit and k < len(out) - 3:  # nejstarší jen názvem
        out[k] = f"{k + 1}. {title(k)}"
        k += 1
    while sum(len(x) + 1 for x in out) > limit and len(out) > 1:  # pořád moc: nejstarší vynechat (jsou v osnově)
        out.pop(0)
    if len(out) < len(full):
        out.insert(0, f"(kapitoly 1–{len(full) - len(out)}: viz osnova)")
    return out


def recommended_ctx(project: dict) -> int:
    """llama.cpp: jaký Kontext (tokeny) se pro knihu hodí, aby model viděl celou osnovu, shrnutí předchozích
    kapitol i napsaný začátek kapitoly – čím víc kapitol, tím víc."""
    o = project["outline"]
    chars = (len(outline_to_text(o)) + len(project.get("description") or "") + 1500   # pokyny + osnova
             + len(o["chapters"]) * 450 + min(FACTS_CHARS, len(o["chapters"]) * 500)  # shrnutí, fakta
             + 4000)                                                                    # navázání na text
    need = chars / CHARS_PER_TOKEN + 800 * TOKENS_PER_WORD * 1.25                       # odpověď (část ~800 slov)
    return 8192 if need <= 8192 else 16384  # víc program nenabízí – zbytek se zkrátí, aby se vešel


def chapters_written(project: dict) -> int:
    """Kolik kapitol má opravdu text (přeskočené čekají na dopsání)."""
    return len(project.get("chapters") or []) - len(pending_chapters(project))


def chapters_left(project: dict) -> int:
    """Kolik kapitol zbývá napsat: chybějící na konci + přeskočené."""
    return (len(project["outline"]["chapters"]) - len(project["chapters"])) + len(pending_chapters(project))


# ------------------------------------------------------------------ přepsat jednu kapitolu
REWRITE_MODES = {
    "longer": ("📏 Delší", "Rozšiř kapitolu asi o polovinu: víc scén, dialogů, popisů a prožitků postav. "
               "Nepřidávej děj z dalších kapitol."),
    "shorter": ("✂ Kratší", "Zkrať kapitolu asi na polovinu: zachovej klíčový děj, důležité dialogy a konec kapitoly, "
                "vynech vedlejší popisy a opakování."),
    "tension": ("⚡ Napínavější", "Zvyš napětí a tempo: kratší věty v akčních chvílích, víc nejistoty a nebezpečí, "
                "silnější konec kapitoly. Děj a výsledek kapitoly zůstanou stejné."),
    "simple": ("🧒 Jednodušší jazyk", "Přepiš jednodušším jazykem: kratší věty, běžná slova, srozumitelné i pro mladší "
               "čtenáře. Děj, jména a délku zachovej."),
    "style": ("🖋 Opravit styl", "Oprav styl a jazyk: gramatiku, opakování slov, nepřirozené obraty a plynulost. "
              "Obsah, děj a délku zachovej, piš jako zkušený redaktor."),
    "custom": ("✍ Vlastní pokyn", ""),
}


def rewrite_words(project: dict, idx: int, mode: str) -> int:
    n = len(project["chapters"][idx].get("text", "").split())
    return {"longer": int(n * 1.5), "shorter": max(150, n // 2)}.get(mode, n)


def rewrite_chapter(backend, project: dict, idx: int, mode: str, extra: str = "", language: str = "") -> dict:
    """Přepíše jednu kapitolu podle zvoleného způsobu (REWRITE_MODES) a vlastního pokynu. Vrátí {text, summary};
    projekt nemění – nová verze se použije až po potvrzení (v okně knihy jde vrátit Ctrl+Z)."""
    if mode not in REWRITE_MODES:
        raise BookError(f"Neznámý způsob přepisu: {mode}")
    ch = project["chapters"][idx]
    text = re.sub(r"\n*\[obrázek\]\n*", "\n\n", ch.get("text") or "").strip()  # obrázky zůstanou v okně knihy
    if not text:
        raise BookError("Kapitola je prázdná – není co přepsat.")
    instr = REWRITE_MODES[mode][1]
    if extra.strip():
        instr = (instr + "\n" if instr else "") + "Pokyn autora: " + extra.strip()
    if not instr:
        raise BookError("Napište vlastní pokyn, jak kapitolu přepsat.")
    language = language or project.get("language") or "čeština"
    writer = BookWriter(backend, language, lambda *_: None)
    system = writer._chapter_system(project) if project.get("outline") else f"Jsi zkušený spisovatel a redaktor, píšeš v jazyce: {language}."
    titles = (project.get("outline") or {}).get("chapters") or []
    title = titles[idx]["title"] if idx < len(titles) else f"Kapitola {idx + 1}"
    words = rewrite_words(project, idx, mode)
    parts = []
    if idx > 0 and project["chapters"][idx - 1].get("summary"):
        parts.append(f"CO SE STALO V PŘEDCHOZÍ KAPITOLE: {project['chapters'][idx - 1].get('summary') or ''}")
    parts += [f"Přepiš kapitolu {idx + 1}: „{title}“.", f"JAK PŘEPSAT: {instr}",
              f"Délka nové verze: asi {words} slov.",
              "Zachovej jména a povahy postav, svět knihy a návaznost na ostatní kapitoly. Text piš jako souvislou "
              "prózu v odstavcích oddělených prázdným řádkem, bez nadpisu a bez komentářů. Vrať i nové shrnutí kapitoly "
              "(4–6 vět).", f"\nPŮVODNÍ TEXT KAPITOLY:\n{text}"]
    max_tokens = min(64000, int(words * TOKENS_PER_WORD * 4) + 16000)
    try:
        res = backend.complete(system, "\n".join(parts), CHAPTER_SCHEMA, max_tokens=max_tokens)
    except ModelError as e:
        raise BookError(f"Kapitolu se nepodařilo přepsat ({e}).") from e
    new = (res.get("text") or "").strip()
    if not new:
        raise BookError("Model vrátil prázdný text.")
    return {"text": new, "summary": (res.get("summary") or "").strip()}


# ------------------------------------------------------------------ redaktor: kontrola jiným modelem
REVIEW_MODES = {
    "suggest": ("💡 Navrhnout opravy ke schválení", "text nemění – navrhne jednotlivé opravy, v okně knihy je uvidíte "
                "barevně v textu a každou přijmete nebo odmítnete"),
    "fix": ("✏ Opravit text sám", "opraví gramatiku, překlepy, opakování a rozpory; děj a délku zachová"),
    "notes": ("📝 Jen připomínky", "text nemění, jen vypíše, co by šlo zlepšit"),
}
REVIEW_FIX_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "notes": {"type": "array", "items": {"type": "string"}}},
    "required": ["text", "notes"], "additionalProperties": False}
SUGGESTION_KINDS = {
    "překlep": "🔤 překlep", "gramatika": "📐 gramatika", "opakování": "🔁 opakování", "souvislost": "🧵 souvislost",
    "čas a data": "🕒 čas a data", "paradox": "⚠ paradox", "styl": "🖋 vhodnější výraz",
}
REVIEW_SUGGEST_SCHEMA = {
    "type": "object",
    "properties": {"suggestions": {"type": "array", "items": {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": list(SUGGESTION_KINDS)}, "quote": {"type": "string"},
                       "replacement": {"type": "string"}, "reason": {"type": "string"}},
        "required": ["kind", "quote", "replacement", "reason"], "additionalProperties": False}}},
    "required": ["suggestions"], "additionalProperties": False}
SUGGESTIONS_MAX = 40


def _norm_ws(text: str) -> str:
    return " ".join(str(text).split())


def find_quote(text: str, quote: str) -> int:
    """Pozice citace v textu (mezery se porovnávají volně), −1 = nenalezeno."""
    q = _norm_ws(quote)
    if not q:
        return -1
    i = text.find(quote)
    if i >= 0:
        return i
    flat = _norm_ws(text)
    return 0 if q in flat else -1


REVIEW_NOTES_SCHEMA = {
    "type": "object", "properties": {"notes": {"type": "array", "items": {"type": "string"}}},
    "required": ["notes"], "additionalProperties": False}


REVIEW_TEMPERATURE = 0.2  # redaktor opravuje, nevymýšlí – nízká teplota = méně zbytečných a smyšlených oprav


def is_author_text(project: dict) -> bool:
    """Kniha, kterou napsal člověk (načtená ze souboru), ne AI – redaktor je pak korektor: opravuje jen chyby."""
    return bool(project.get("imported_from") or project.get("author_text"))


def review_chapter(backend, project: dict, idx: int, mode: str = "fix", language: str = "") -> dict:
    """Druhý model jako redaktor: zkontroluje kapitolu podle osnovy, postav a předchozího děje.
    fix → {text, notes} (opravený text), notes → {notes}. Projekt nemění (viz apply_review)."""
    if mode not in REVIEW_MODES:
        raise BookError(f"Neznámý způsob kontroly: {mode}")
    ch = project["chapters"][idx]
    text = (ch.get("text") or "").strip()
    if not text:
        raise BookError("Kapitola je prázdná.")
    if mode == "fix" and ch.get("html"):
        mode = "suggest"  # kapitola upravená v okně knihy (formátování, obrázky) se nepřepisuje – jen návrhy
    language = language or project.get("language") or "čeština"
    o = project.get("outline") or {}
    plan = (o.get("chapters") or [])[idx] if idx < len(o.get("chapters") or []) else {}
    ctx = [f"KNIHA: {o.get('title', '')}"]
    if project.get("style"):
        ctx.append(f"ŽÁNR A STYL: {project['style']}")
    chars = "; ".join(f"{c.get('name', '')} – {c.get('description', '')}" for c in o.get("characters") or [])
    if chars:
        ctx.append(f"POSTAVY: {chars}")
    if project.get("facts"):
        ctx.append(f"POSTAVY A FAKTA Z DŘÍVĚJŠÍCH KAPITOL: {project['facts']}")
    if idx > 0 and project["chapters"][idx - 1].get("summary"):
        ctx.append(f"PŘEDCHOZÍ KAPITOLA: {project['chapters'][idx - 1].get('summary') or ''}")
    ctx.append(f"KAPITOLA {idx + 1} PODLE OSNOVY: {plan.get('title', '')} — {plan.get('summary') or ''}")
    author = is_author_text(project)
    if author:  # text člověka: korektor – jen skutečné chyby, styl autora je nedotknutelný, ale nic nepřehlédnout
        system = (f"Jsi pečlivý korektor knih v jazyce: {language}. Text napsal autor – člověk, je to jeho dílo. "
                  "Opravuj jen skutečné chyby: pravopis, gramatiku, interpunkci, shodu, překlepy, chybějící nebo "
                  "zdvojená slova a zjevné rozpory (jména, časy, kdo kde je). Autorův styl, slovník, délku vět, "
                  "hovorovou řeč a nářečí v dialozích ani záměrné obraty NEMĚŇ a nic nepřepisuj jen proto, že by "
                  "to šlo říct jinak. Navrhuj jen to, čím si jsi jistý, že je chyba. Text ale projdi pečlivě větu "
                  "po větě, aby ti žádná skutečná chyba neunikla.")
    else:
        system = (f"Jsi pečlivý a zkušený redaktor knih v jazyce: {language}. Kapitolu napsal jiný autor (model AI); "
                  "tvým úkolem je ji zkontrolovat.")
    if mode == "fix" and author:
        task = ("Oprav v kapitole jen skutečné chyby (pravopis, gramatika, interpunkce, překlepy, shoda, zjevné "
                "rozpory). Všechno ostatní nech přesně, jak to autor napsal – slova, pořadí, styl, odstavce. "
                "Nic nezkracuj a nepřidávej. Text piš jako souvislou prózu v odstavcích oddělených prázdným "
                "řádkem, bez nadpisu. Do notes napiš nejvýš 8 nejdůležitějších oprav (každou jednou krátkou větou).")
        schema, words = REVIEW_FIX_SCHEMA, len(text.split())
        max_tokens = min(64000, int(words * TOKENS_PER_WORD * 3) + 8000)
    elif mode == "fix":
        task = ("Oprav kapitolu: gramatiku, pravopis, překlepy, opakování slov, nepřirozené a strojové obraty, "
                "nelogičnosti a rozpory s osnovou, postavami a předchozím dějem. Děj, jména, styl autora a délku "
                "zachovej – nic nezkracuj a nepřidávej nové scény. Text piš jako souvislou prózu v odstavcích "
                "oddělených prázdným řádkem, bez nadpisu. Do notes napiš nejvýš 8 nejdůležitějších oprav "
                "(každou jednou krátkou větou).")
        schema, words = REVIEW_FIX_SCHEMA, len(text.split())
        max_tokens = min(64000, int(words * TOKENS_PER_WORD * 3) + 8000)
    elif mode == "suggest":
        task = ("Text nepřepisuj ani nenavrhuj celý znovu. Najdi jednotlivá místa k opravě: překlepy, gramatiku, "
                "opakování slov a vět, rozpory a nesouvislosti s osnovou, postavami a předchozím dějem (jména, "
                "vzhled, kdo co ví), nesedící čas a data, paradoxy (postava je na dvou místech, mrtvý mluví…) a "
                "nevhodné nebo strojové obraty, které jde nahradit vhodnějším výrazem. U každého návrhu: kind, "
                "quote = PŘESNÁ kopie dotčeného úseku z textu (znak po znaku, co nejkratší – slovo, část věty nebo "
                "věta, nejvýš 2 věty), replacement = čím ho nahradit (u rozporu bez jasné opravy může zůstat "
                f"původní text), reason = krátké vysvětlení. Nejvýš {SUGGESTIONS_MAX} návrhů, nejdůležitější první; "
                "když je kapitola v pořádku, vrať prázdný seznam. Styl autora neměň, jen to, co je opravdu lepší.")
        if author:
            task = ("Text nepřepisuj. Najdi jednotlivé skutečné chyby: překlepy, pravopis, gramatiku, interpunkci, "
                    "shodu, chybějící nebo zdvojená slova, rozpory s postavami a předchozím dějem (jména, vzhled, "
                    "kdo co ví), nesedící čas a data a paradoxy. Kind „styl“ použij jen pro slovo v chybném "
                    "významu – ne pro obrat, který se ti jen nelíbí. U každého návrhu: kind, quote = PŘESNÁ kopie "
                    "chybného úseku z textu (znak po znaku, co nejkratší – slovo nebo část věty, nejvýš 1 věta), "
                    "replacement = opravený úsek, reason = krátce, v čem je chyba. Nejvýš "
                    f"{SUGGESTIONS_MAX} návrhů; když v kapitole chyba není, vrať prázdný seznam.")
        schema, max_tokens = REVIEW_SUGGEST_SCHEMA, 12000
    else:
        task = ("Text nepřepisuj. Do notes vypiš nejvýš 10 konkrétních připomínek (chyby, rozpory s osnovou nebo "
                "postavami, opakování, slabá místa, co zlepšit) – u každé krátce, kde v textu je. "
                "Když je kapitola v pořádku, vrať prázdný seznam.")
        schema, max_tokens = REVIEW_NOTES_SCHEMA, 4000
    user = "\n".join(ctx) + f"\n\nÚKOL: {task}\n\nTEXT KAPITOLY:\n{text}"
    import inspect

    kw = {"temperature": REVIEW_TEMPERATURE} if "temperature" in inspect.signature(backend.complete).parameters else {}
    res = backend.complete(system, user, schema, max_tokens=max_tokens, **kw)
    if mode == "suggest":
        out, seen = [], set()
        for sg in res.get("suggestions") or []:
            quote = str(sg.get("quote") or "").strip()
            repl = str(sg.get("replacement") or "").strip()
            key = (_norm_ws(quote), _norm_ws(repl))
            if not quote or len(quote) > 400 or key in seen or find_quote(text, quote) < 0:
                continue  # citace, která v textu není, by nešla ukázat ani použít
            seen.add(key)
            kind = sg.get("kind") if sg.get("kind") in SUGGESTION_KINDS else "styl"
            if author and _norm_ws(quote) == _norm_ws(repl):
                continue  # korektor: „oprava“ beze změny autorovi jen překáží
            out.append({"kind": kind, "quote": quote, "replacement": repl,
                        "reason": _norm_ws(sg.get("reason") or ""), "status": "open"})
        return {"suggestions": out[:SUGGESTIONS_MAX], "notes": []}
    notes = [" ".join(str(n).split()) for n in (res.get("notes") or []) if str(n).strip()][:10]
    if mode == "notes":
        return {"notes": notes}
    new = clean_model_text(res.get("text") or "")
    if len(new.split()) < len(text.split()) * 0.8:
        raise BookError(f"redaktor vrátil výrazně kratší text ({len(new.split())} z {len(text.split())} slov)")
    return {"text": new, "notes": notes}


def apply_review(project: dict, idx: int, res: dict, by: str) -> dict:
    """Výsledek kontroly do kapitoly: opravený text (původní zůstane v „original“ – jde vrátit), připomínky."""
    ch = project["chapters"][idx]
    old_repeats = [] if res.get("text") else [  # opravený text: staré citace už nemusí sedět
        sg for sg in (ch.get("review") or {}).get("suggestions") or []
        if sg.get("kind") == "opakování" and sg.get("status") == "open" and "occurrence" in sg]
    if res.get("text"):
        ch.setdefault("original", ch.get("text") or "")
        ch["text"] = res["text"]
    mode = "fix" if res.get("text") else "suggest" if "suggestions" in res else "notes"
    ch["review"] = {"by": by, "mode": mode, "notes": list(res.get("notes") or [])}
    if mode == "suggest":
        ch["review"]["suggestions"] = [dict(s, status=s.get("status", "open")) for s in res["suggestions"]]
    if old_repeats:  # nalezená opakování (kontrola bez AI) zůstanou i po nové kontrole redaktorem
        ch["review"].setdefault("suggestions", [])[:0] = old_repeats
    return res


REPEAT_MIN_WORDS = 8  # kratší odstavce (krátké repliky v dialogu) se za opakování nepovažují
REPEAT_SAME = 0.8  # tolik společných čtveřic slov = stejný odstavec (i s drobnými rozdíly)
REPEAT_BY = "🔁 kontrola opakování"
_SENT_RE = re.compile(r"[^.!?…]+[.!?…]+[“”\"»«)]*\s*|[^.!?…]+$")


def overused_phrases(texts: list[str], n: int = 6, min_count: int = 3, limit: int = 6) -> list[str]:
    """Obraty (n slov za sebou), které se v textech opakují aspoň min_count×, nejčastější první; překrývající se
    se berou jednou. Menší model omílá stejnou větu v jiných souvislostech („X, to byl nejhodnější popis, jaký jsem
    našla…“) – takové obraty dostane v zadání se zákazem."""
    counts: dict[tuple, int] = {}
    shown: dict[tuple, str] = {}
    for t in texts:
        orig = re.findall(r"\w+", t or "")
        low = [w.lower() for w in orig]
        for i in range(len(low) - n + 1):
            k = tuple(low[i:i + n])
            counts[k] = counts.get(k, 0) + 1
            shown.setdefault(k, " ".join(orig[i:i + n]))
    chosen: list[tuple] = []
    for k in sorted((k for k, c in counts.items() if c >= min_count), key=lambda k: -counts[k]):
        tri = set(zip(k, k[1:], k[2:]))
        if any(tri & set(zip(c, c[1:], c[2:])) for c in chosen):
            continue
        chosen.append(k)
        if len(chosen) >= limit:
            break
    return [shown[k] for k in chosen]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _shingles(words: list[str], n: int = 4) -> set:
    return {tuple(words[i:i + n]) for i in range(max(1, len(words) - n + 1))}


def find_repeats(project: dict) -> list[dict]:
    """Odstavce napsané v knize dvakrát (model po částech často zopakuje celý odstavec), bez AI.
    Vrátí návrhy {chapter, quote, occurrence, reason}: smazat pozdější výskyt – celý odstavec, nebo jen zopakované
    věty, když k nim model připsal i něco nového. Porovnává i mezi kapitolami."""
    paras = []  # (kapitola, pořadí odstavce, text, čtveřice slov)
    for ci, ch in enumerate(project.get("chapters") or []):
        if ch.get("pending"):
            continue
        for pi, para in enumerate(p.strip() for p in re.split(r"\n\s*\n", ch.get("text") or "")):
            w = _words(para)
            if len(w) >= REPEAT_MIN_WORDS:
                paras.append((ci, pi, para, _shingles(w)))
    index: dict[tuple, list[int]] = {}
    out, seen_in = [], {}
    for k, (ci, pi, para, sh) in enumerate(paras):
        counts: dict[int, int] = {}
        for x in sh:
            for j in index.get(x, ()):
                counts[j] = counts.get(j, 0) + 1
        best = max(counts, key=lambda j: counts[j] / min(len(sh), len(paras[j][3])), default=None)
        dup = None
        if best is not None:
            shared, other = counts[best], paras[best]
            if shared / len(sh) >= REPEAT_SAME:  # celý odstavec už v knize je (případně uvnitř delšího)
                dup = para
            elif shared / len(other[3]) >= REPEAT_SAME:  # zopakovaný odstavec + něco nového: jen zopakované věty
                old = {" ".join(_words(t)) for t in _SENT_RE.findall(other[2])}
                run, runs = [], []
                for t in _SENT_RE.findall(para):
                    if " ".join(_words(t)) in old and _words(t):
                        run.append(t)
                    elif run:
                        runs.append(run)
                        run = []
                if run:
                    runs.append(run)
                runs = [r for r in runs if sum(len(_words(t)) for t in r) >= REPEAT_MIN_WORDS]
                dup = "".join(max(runs, key=len)).strip() if runs else None
        if dup:
            oc, op = paras[best][0], paras[best][1]
            d = pi - op
            where = (f"o {d} {'odstavce' if d < 5 else 'odstavců'} výš" if d > 1 else "hned nad ním") if oc == ci \
                else f"v kapitole {oc + 1}"
            what = "Stejný odstavec už je" if dup == para else "Stejné věty už jsou"
            text = project["chapters"][ci].get("text") or ""
            pos = sum(len(x) for x in re.split(r"(\n\s*\n)", text)[:pi * 2])  # začátek odstavce v textu kapitoly
            occurrence = text[:pos].count(dup)
            key = (ci, dup, occurrence)
            if key not in seen_in:
                seen_in[key] = True
                out.append({"chapter": ci, "quote": dup, "occurrence": occurrence,
                            "reason": f"{what} {where} – model text napsal dvakrát. Přijmout = smazat tento výskyt."})
            continue  # zopakovaný odstavec se do rejstříku nepřidává – další opakování se porovná s původním
        for x in sh:
            index.setdefault(x, []).append(k)
    return out


def add_repeat_suggestions(project: dict) -> int:
    """Nalezená opakování jako návrhy redaktora (okno knihy → 🧑‍🏫 Návrhy redaktora: barevně v textu, přijmout =
    smazat). Už jednou nabídnutá opakování se nepřidávají znovu. Vrátí počet nových."""
    n = 0
    for r in find_repeats(project):
        ch = project["chapters"][r["chapter"]]
        rv = ch.setdefault("review", {"by": REPEAT_BY, "mode": "suggest", "notes": []})
        sgs = rv.setdefault("suggestions", [])
        if any(s.get("kind") == "opakování" and s.get("quote") == r["quote"]
               and s.get("occurrence", 0) == r["occurrence"] for s in sgs):
            continue
        sgs.append({"kind": "opakování", "quote": r["quote"], "replacement": "", "reason": r["reason"],
                    "occurrence": r["occurrence"], "status": "open"})
        n += 1
    return n


def open_suggestions(project: dict) -> int:
    """Počet návrhů redaktora, o kterých autor ještě nerozhodl."""
    return sum(1 for ch in project.get("chapters") or [] for s in (ch.get("review") or {}).get("suggestions") or []
               if s.get("status") == "open")


def accept_suggestion(text: str, sg: dict) -> str:
    """Prostý text kapitoly s přijatým návrhem (první výskyt citace)."""
    i = text.find(sg["quote"])
    if i < 0:
        raise BookError("Citovaný text už v kapitole není (mezitím se změnil).")
    return text[:i] + sg["replacement"] + text[i + len(sg["quote"]):]


def undo_review(project: dict, idx: int) -> bool:
    """Vrátí text kapitoly před opravou redaktorem."""
    ch = project["chapters"][idx]
    if "original" not in ch:
        return False
    ch["text"] = ch.pop("original")
    ch.pop("review", None)
    return True


def review_book(reviewer, project: dict, project_path: Path | None, mode: str = "fix",
                log: Callable[[str], None] = print, progress: Callable[[float], None] = lambda f: None,
                cancel: threading.Event | None = None, again: bool = False) -> dict:
    """Redaktor projde už napsané kapitoly (bez dřívější kontroly, s again=True všechny); po každé uloží."""
    todo = [i for i, ch in enumerate(project["chapters"])
            if (ch.get("text") or "").strip() and not ch.get("pending") and (again or not ch.get("review"))]
    stats = {"fixed": 0, "notes": 0, "suggested": 0, "failed": 0, "chapters": len(todo)}
    if todo and is_author_text(project):
        log("📖 Text autora (načtený ze souboru) – korektor opravuje jen skutečné chyby, styl nechává.")
    for n, idx in enumerate(todo):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        log(f"🧑‍🏫 {reviewer.name} kontroluje kapitolu {idx + 1} ({n + 1}/{len(todo)})…")
        try:
            res = apply_review(project, idx, review_chapter(reviewer, project, idx, mode), reviewer.name)
        except (BookError, ModelError) as e:
            log(f"  ⚠ kapitola {idx + 1}: {e}")
            stats["failed"] += 1
            continue
        if "suggestions" in res:
            stats["suggested"] += len(res["suggestions"])
            log(f"  💡 {len(res['suggestions'])} návrhů oprav")
        else:
            stats["fixed" if res.get("text") else "notes"] += 1
        for note in res.get("notes") or []:
            log(f"  • {note}")
        if project_path is not None:
            save_project(project_path, project)
        progress((n + 1) / max(1, len(todo)))
    return stats


def make_backend(service: str, engines: dict, language: str, log, cancel, model: str = ""):
    """AI pro psaní (Claude, Gemini, OpenAI-kompatibilní, Ollama, llama.cpp) podle nastavení programu."""
    import os

    import app as core
    from claude_client import DEFAULT_MODEL

    if service == "claude":
        key = (engines.get("claude") or {}).get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise BookError("Chybí Claude API klíč – zadejte ho v Nastavení (je tam i Návod).")
        return ClaudeBackend(key, model or (engines.get("claude") or {}).get("model") or DEFAULT_MODEL, language, log, cancel)
    return EngineBackend(core.make_engine(service, language, engines.get(service, {}), ""), cancel)


# ------------------------------------------------------------------ export
LANG_CODES = {"čeština": "cs", "slovenština": "sk", "angličtina": "en", "němčina": "de", "polština": "pl"}
PAGE_BREAK = "[[STRANA]]"  # samostatný řádek v textu kapitoly = zalomení stránky
DEFAULT_FORMAT = {"font": "Georgia", "size": 12, "toc": True}
TOC_TITLES = {"cs": "Obsah", "sk": "Obsah", "en": "Contents", "de": "Inhalt", "pl": "Spis treści"}


def split_paragraphs(text: str) -> list[str]:
    """Odstavce oddělené prázdným řádkem; samostatný řádek [[STRANA]] je zalomení stránky."""
    text = re.sub(r"[ \t]*" + re.escape(PAGE_BREAK) + r"[ \t]*", "\n\n" + PAGE_BREAK + "\n\n", text)
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def text_stats(text: str) -> tuple[int, int]:
    """(počet slov, počet odstavců) – bez značek zalomení stránky."""
    paras = [p for p in split_paragraphs(text) if p != PAGE_BREAK]
    return sum(len(p.split()) for p in paras), len(paras)


def book_stats(project: dict) -> tuple[int, int, int]:
    """(slova, odstavce, napsané kapitoly) celé knihy."""
    words = paras = 0
    for ch in project["chapters"]:
        w, p = text_stats(ch["text"])
        words += w
        paras += p
    return words, paras, len(project["chapters"])


def _bookmark(paragraph, name: str, bid: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bid))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bid))
    paragraph._p.insert(1 if paragraph._p.pPr is not None else 0, start)
    paragraph._p.append(end)


def _internal_link(paragraph, text: str, anchor: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    link = OxmlElement("w:hyperlink")
    link.set(qn("w:anchor"), anchor)
    link.set(qn("w:history"), "1")
    run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "1F4E99")
    rpr.append(color)
    run.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def _set_fonts(document, font: str, size: int) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt

    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        try:
            st = document.styles[name]
        except KeyError:
            continue
        st.font.name = font
        rpr = st.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = rpr.makeelement(qn("w:rFonts"), {})
            rpr.append(rfonts)
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rfonts.set(qn(attr), font)
        for theme_attr in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
            rfonts.attrib.pop(qn(theme_attr), None)
        if name == "Normal":
            st.font.size = Pt(size)


EBOOK_FORMATS = ("epub", "mobi", "azw3")  # obálka jako obálka e-knihy (Calibre --cover), ne jako první strana


def build_docx(project: dict, dst: str | Path, cover_page: bool = True) -> None:
    """DOCX knihy: (obálka), titulní strana, obsah s odkazy, kapitoly s formátováním a obrázky."""
    import io

    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Inches

    import book_images

    o = project["outline"]
    fmt_cfg = {**DEFAULT_FORMAT, **project.get("format", {})}
    written = list(zip(o["chapters"], project["chapters"]))
    images = {n: book_images.get_image(project, n) for n in (project.get("images") or {})}

    d = docx.Document()
    _set_fonts(d, fmt_cfg["font"], int(fmt_cfg["size"]))
    d.core_properties.title = docx_prop(o["title"])
    d.core_properties.author = docx_prop(project.get("author", ""))
    from ebook import docx_meta

    docx_meta(d, project.get("metadata") or {})
    code = LANG_CODES.get(project.get("language", "").lower())
    if code:
        d.core_properties.language = code
    cover = images.get(project.get("cover") or "")
    if cover_page and cover:  # obálka přes celou stránku
        w, h = book_images.size_px(cover)
        width = min(book_images.PAGE_WIDTH_IN, book_images.PAGE_HEIGHT_IN * w / max(1, h))
        cp = d.add_paragraph()
        cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cp.add_run().add_picture(io.BytesIO(cover), width=Inches(width))
    else:  # bez obálky titulní strana s názvem (s obálkou je název jen v metadatech)
        t = d.add_paragraph(o["title"], style="Title")
        t.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if project.get("author"):
            a = d.add_paragraph(project["author"])
            a.alignment = WD_ALIGN_PARAGRAPH.CENTER

    if fmt_cfg.get("toc") and written:
        d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        d.add_heading(TOC_TITLES.get(code or "cs", "Obsah"), level=1)
        for i, (ch_plan, _ch) in enumerate(written, 1):
            _internal_link(d.add_paragraph(), f"{i}. {ch_plan['title']}", f"kapitola_{i}")

    for i, (ch_plan, ch) in enumerate(written, 1):
        d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        h = d.add_heading(f"{i}. {ch_plan['title']}", level=1)
        _bookmark(h, f"kapitola_{i}", i)
        if ch.get("html"):  # kapitola upravená v editoru – s formátováním a obrázky
            from html_docx import add_html

            add_html(d, ch["html"], images)
            continue
        for para in split_paragraphs(ch["text"]):
            if para == PAGE_BREAK:
                d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
                continue
            p = d.add_paragraph()
            lines = [" ".join(line.split()) for line in para.split("\n")]
            for li, line in enumerate(lines):
                run = p.add_run(line)
                if li < len(lines) - 1:
                    run.add_break()  # zalomení řádku uvnitř odstavce
    from converters import stamp_docx

    stamp_docx(d)
    d.save(str(dst))


def export(project: dict, out_dir: str | Path, formats: list[str], log: Callable[[str], None] = print,
           ebook_convert: str | None = None) -> list[str]:
    """Uloží knihu: vždy DOCX (písmo, obsah s odkazy, zalomení stránek), z něj přes Calibre EPUB/PDF/AZW3…"""
    from converters import output_path

    o = project["outline"]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / safe_name(o["title"])
    docx_path = output_path(str(base) + ".docx", None, "docx", "")
    build_docx(project, docx_path)
    results = []
    if "docx" in formats:
        results.append(docx_path)
    for fmt in formats:
        if fmt == "docx":
            continue
        dst = output_path(str(base) + "." + fmt, None, fmt, "")
        write_format(project, docx_path, dst, fmt, log, ebook_convert)
        results.append(dst)
    if "docx" not in formats:
        Path(docx_path).unlink(missing_ok=True)
    return results


# formáty, do kterých jde knihu uložit (Uložit jako / Export); popisky pro dialog
SAVE_FORMATS = {
    "docx": "Word (*.docx)",
    "pdf": "PDF (*.pdf)",
    "epub": "EPUB – e-kniha (*.epub)",
    "mobi": "MOBI – Kindle (*.mobi)",
    "azw3": "AZW3 – Kindle, jen s Calibre (*.azw3)",
    "pdb": "PDB – PalmDoc (*.pdb)",
    "odt": "OpenDocument – LibreOffice (*.odt)",
    "rtf": "RTF – Rich Text (*.rtf)",
    "fb2": "FB2 – FictionBook (*.fb2)",
    "htmlz": "HTMLZ – web stránka v ZIP (*.htmlz)",
    "txt": "Prostý text (*.txt)",
}


def book_plain_text(project: dict) -> str:
    """Kniha jako prostý text: název, autor, kapitoly s nadpisy (zalomení stránek se vynechají)."""
    o = project["outline"]
    lines = [o.get("title", "")]
    if project.get("author"):
        lines.append(project["author"])
    for i, (plan, ch) in enumerate(zip(o["chapters"], project["chapters"]), 1):
        lines += ["", "", f"{i}. {ch.get('title') or plan['title']}", ""]
        paras = [p.replace("\ufffc", "[obrázek]") for p in split_paragraphs(ch.get("text", ""))
                 if p.strip() != PAGE_BREAK]
        lines.append("\n\n".join(paras))
    return "\n".join(lines).strip() + "\n"


def write_format(project: dict, docx_path: str, dst: str, fmt: str, log: Callable[[str], None] = print,
                 ebook_convert: str | None = None) -> None:
    """Jeden výstupní formát: vše vlastním kódem, jen AZW3 přes Calibre."""
    if fmt in ("epub", "mobi", "pdb", "pdf", "rtf", "fb2", "odt", "htmlz"):
        import ebook

        ebook.write_book(ebook.from_project(project), dst)
        log(f"✓ {Path(dst).name}")
    elif fmt == "txt":
        Path(dst).write_text(book_plain_text(project), encoding="utf-8")
    elif fmt in EBOOK_FORMATS and project.get("cover"):
        # e-kniha: obálka jako skutečná obálka (ve čtečce v knihovně), v textu se neopakuje
        import shutil
        import tempfile

        import book_images
        from converters import calibre_convert

        tmp = Path(tempfile.mkdtemp(prefix="prekladac_"))
        try:
            name = project["cover"]
            cover = tmp / ("obalka" + Path(name).suffix)
            cover.write_bytes(book_images.get_image(project, name) or b"")
            src = tmp / "kniha.docx"
            build_docx(project, src, cover_page=False)
            calibre_convert(str(src), dst, log, ebook_convert, ["--cover", str(cover)])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        from converters import calibre_convert

        calibre_convert(docx_path, dst, log, ebook_convert)


def save_as(project: dict, dst: str | Path, log: Callable[[str], None] = print,
            ebook_convert: str | None = None) -> str:
    """Uloží knihu do jednoho souboru přesně pod zadaným jménem; formát podle přípony."""
    import shutil
    import tempfile

    dst = Path(dst)
    fmt = dst.suffix.lower().lstrip(".")
    if fmt not in SAVE_FORMATS:
        raise BookError(f"Formát .{fmt} neumím uložit (podporované: {', '.join(SAVE_FORMATS)}).")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if fmt not in ("azw3", "docx"):
        write_format(project, "", str(dst), fmt, log, ebook_convert)
        return str(dst)
    tmp = Path(tempfile.mkdtemp(prefix="prekladac_"))
    try:
        docx_path = export(project, tmp, ["docx"], log, ebook_convert)[0]
        if fmt == "docx":
            shutil.copyfile(docx_path, dst)
        else:
            write_format(project, docx_path, str(dst), fmt, log, ebook_convert)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return str(dst)


# ------------------------------------------------------------ další díl (pokračování knihy)
def sequel_brief(project: dict) -> tuple[str, dict]:
    """Zadání pro další díl podle hotové (rozepsané) knihy: původní zadání, děj, postavy a kapitoly.
    Vrátí (popis pro AI, metadata série pro nový díl). Popis jde před návrhem osnovy upravit."""
    o = project.get("outline") or {}
    title = o.get("title") or "Kniha"
    meta = project.get("metadata") or {}
    series = meta.get("series") or title
    try:
        part = int(str(meta.get("series_index") or "1").strip()) + 1
    except ValueError:
        part = 2
    lines = [f"Pokračování knihy „{title}“ – {part}. díl. Navazuje na konec předchozího dílu, hlavní postavy, "
             "svět a styl zůstávají; děj se posouvá dál a nesmí odporovat předchozímu dílu.", ""]
    desc = (project.get("description") or "").strip()
    if desc:
        lines += ["Zadání předchozího dílu:", desc, ""]
    if (o.get("synopsis") or "").strip():
        lines += ["Děj předchozího dílu:", o["synopsis"].strip(), ""]
    written = project.get("chapters") or []
    chapters = o.get("chapters") or []
    summ = []
    for i, ch in enumerate(chapters):
        s_ = (written[i].get("summary") if i < len(written) else "") or ch.get("summary") or ""
        if s_.strip():
            summ.append(f"{i + 1}. {ch.get('title', '')} – {s_.strip()}")
    if summ:
        lines += ["Co se stalo v jednotlivých kapitolách:", *summ, ""]
    chars = [f"- {c.get('name', '')}: {c.get('description', '')}" for c in o.get("characters") or [] if c.get("name")]
    if chars:
        lines += ["Postavy:", *chars, ""]
    lines += ["O čem má být nový díl (doplňte vlastními slovy):", ""]
    return "\n".join(lines), {"series": series, "series_index": str(part)}
