"""Další překladače (DeepL, Google, Microsoft, Gemini, Ollama, LibreTranslate) a OCR přes Tesseract.

Všechny překladače mají stejné rozhraní jako ClaudeTranslator (translate_segments, image_blocks,
pdf_blocks), takže je converters.py používá stejně.
"""

from __future__ import annotations

import html
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Prekladac/1.0"

# název jazyka -> (ISO kód, kód pro DeepL)
LANGS = {
    "čeština": ("cs", "CS"), "slovenština": ("sk", "SK"), "angličtina": ("en", "EN-US"),
    "němčina": ("de", "DE"), "polština": ("pl", "PL"), "francouzština": ("fr", "FR"),
    "španělština": ("es", "ES"), "italština": ("it", "IT"), "ruština": ("ru", "RU"),
    "ukrajinština": ("uk", "UK"), "maďarština": ("hu", "HU"),
}

BLOCK_STYLES = ["heading1", "heading2", "heading3", "paragraph", "bullet", "numbered", "table_row"]


class EngineError(Exception):
    """Chyba, kvůli které nemá smysl pokračovat (špatný klíč, vyčerpaný limit, nedostupná služba)."""


class RateLimited(EngineError):
    """HTTP 429 – služba omezila počet požadavků. daily=True: vyčerpaný denní limit (čekání v minutách nepomůže)."""

    def __init__(self, msg: str, daily: bool = False, model: str = ""):
        super().__init__(msg)
        self.daily = daily
        self.model = model


def quota_info(body: str) -> tuple[bool, float | None, str]:
    """Z chyby 429 (Google RESOURCE_EXHAUSTED): (denní limit?, za kolik s zkusit znovu, model)."""
    try:
        err = json.loads(body).get("error") or {}
    except (ValueError, AttributeError):
        return False, None, ""
    daily, delay, model = False, None, ""
    for d in err.get("details") or []:
        for v in d.get("violations") or []:
            q = str(v.get("quotaId", "")) + str(v.get("quotaMetric", ""))
            daily = daily or "PerDay" in q or "per_day" in q.lower()
            model = model or str((v.get("quotaDimensions") or {}).get("model", ""))
        m = re.fullmatch(r"([\d.]+)s", str(d.get("retryDelay", "")))
        if m:
            delay = float(m.group(1))
    return daily, delay, model


class BadResponse(Exception):
    """Odpověď nejde použít (např. jiný počet úseků) – dávka se rozdělí a zkusí znovu.

    partial = text, který model stihl napsat, než se odpověď usekla / zacyklila (pole „text“ z JSON)."""

    def __init__(self, *args, partial: str = ""):
        super().__init__(*args)
        self.partial = partial


def repetition_start(text: str, window: int = 200) -> int | None:
    """Model se zacyklil: posledních `window` znaků je v textu už aspoň dvakrát předtím.

    Vrátí místo, kde začíná druhé opakování (text před ním obsahuje opakovaný kus jen jednou), jinak None."""
    if len(text) < window * 3:
        return None
    tail = text[-window:]
    end = len(text) - window
    first = text.find(tail)
    if not 0 <= first < end:
        return None
    second = text.find(tail, first + 1)
    if not 0 <= second < end:
        return None
    return second


def partial_json_string(content: str, key: str = "text") -> str:
    """Hodnota pole `key` z useknutého JSON („{"text": "Bylo nebylo…“ bez konce) – co model stihl napsat."""
    m = re.search(r'"%s"\s*:\s*"' % re.escape(key), content)
    if not m:
        return ""
    raw, i = [], m.end()
    while i < len(content):
        c = content[i]
        if c == '"':
            break
        if c == "\\":
            esc = content[i:i + 6] if content[i + 1:i + 2] == "u" else content[i:i + 2]
            if len(esc) < (6 if esc[1:2] == "u" else 2):
                break  # useknuté escapování na konci
            raw.append(esc)
            i += len(esc)
            continue
        raw.append(c)
        i += 1
    try:
        return json.loads('"' + "".join(raw) + '"')
    except ValueError:
        return ""


def lang_codes(name: str) -> tuple[str, str]:
    key = name.strip().lower()
    if key in LANGS:
        return LANGS[key]
    # uživatel mohl zadat přímo kód, např. "cs" nebo "en"
    code = key[:2] if len(key) <= 5 else "cs"
    return code, code.upper()


# ------------------------------------------------------------------ HTTP
_SSL_CONTEXTS: list | None = None


def ssl_contexts() -> list:
    """Způsoby ověření certifikátů, od nejlepšího: úložiště Windows (truststore), sada certifi, výchozí Python.

    Python v .exe jinak nevidí kořenové certifikáty, které si Windows stahují až při potřebě,
    ani certifikát antiviru, který kontroluje HTTPS – stahování pak končí CERTIFICATE_VERIFY_FAILED.
    """
    global _SSL_CONTEXTS
    if _SSL_CONTEXTS is None:
        ctxs = []
        if os.environ.get("SSL_CERT_FILE"):
            ctxs.append(ssl.create_default_context())
        try:
            import truststore

            ctxs.append(truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        except Exception:
            pass
        try:
            import certifi

            ctxs.append(ssl.create_default_context(cafile=certifi.where()))
        except Exception:
            pass
        ctxs.append(ssl.create_default_context())
        _SSL_CONTEXTS = ctxs
    return _SSL_CONTEXTS


def _is_cert_error(e: BaseException) -> bool:
    reason = getattr(e, "reason", e)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason)


def http_request(url: str, *, data=None, headers: dict | None = None, method: str | None = None,
                 timeout: float = 120, retries: int = 4, backoff: tuple = (3, 8, 20, 45), service: str = "",
                 cafile: str | None = None) -> bytes:
    """HTTP požadavek s opakováním při přetížení (429/5xx) a výpadku spojení."""
    hdrs = {"User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    if isinstance(data, (dict, list)):
        data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    last = None
    ctxs = ssl_contexts()
    if cafile:  # server s vlastním kořenovým certifikátem (např. rejstřík pluginů Calibre)
        ctxs = [ssl.create_default_context(cafile=cafile)] + ctxs
    ctx_i = 0
    attempt = 0
    autostarted = False
    while attempt <= retries:
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctxs[ctx_i]) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            body = _clean_body(raw)
            if e.code in (401, 403):
                raise EngineError(f"{service}: neplatný nebo chybějící klíč (HTTP {e.code}). {body}") from e
            if e.code == 456:
                raise EngineError(f"{service}: vyčerpán měsíční limit znaků.") from e
            if e.code == 404 and "Provider returned error" in raw:
                m = re.search(r'"provider_name"\s*:\s*"([^"]+)"', raw)
                who = m.group(1) if m else "Poskytovatel"
                raise EngineError(
                    f"{service}: {who} teď tento model nemá k dispozici (chyba na straně poskytovatele, ne ve vašem "
                    "nastavení). Zkuste později, jiný model, nebo „Free Models Router“ (openrouter/free) – ten "
                    "vybere model, který právě funguje.") from e
            if e.code == 404 and "No allowed providers" in raw:
                m = re.search(r"Providers serving \S+: (.+?), but your account's allowed-providers setting "
                              r"permits only: (.+?)\. ", raw)
                who = f" Model nabízí jen: {m.group(1)}; váš účet povoluje jen: {m.group(2)}." if m else ""
                raise EngineError(
                    f"{service}: vybraný model nenabízí žádný poskytovatel, kterého váš účet OpenRouter povoluje."
                    f"{who} Zvolte model od povoleného poskytovatele (např. NVIDIA Nemotron … (free)), nebo na "
                    "openrouter.ai/settings/preferences zrušte omezení „Allowed providers“ (Povolení "
                    "poskytovatelé).") from e
            if e.code == 404 and ("ZDR" in raw or "data policy" in raw or "guardrail" in raw):
                raise EngineError(
                    f"{service}: model zablokovalo nastavení soukromí vašeho účtu OpenRouter (ZDR – jen služby, "
                    "které data neukládají; modely zdarma to nesplňují). Na openrouter.ai/settings/privacy u ZDR "
                    "zvolte první možnost „Žádné modely“ (No models) a povolte modely zdarma, které mohou "
                    "vstupy uchovat (Free endpoints / training). Pak znovu Otestovat.") from e
            if e.code == 404:
                raise EngineError(f"{service}: adresa nebo model nenalezen (HTTP 404). {body}") from e
            if e.code in (429, 500, 502, 503, 504, 529):
                last = e.code
                wait = e.headers.get("Retry-After") if e.headers else None
                delay = float(wait) if wait and wait.isdigit() else backoff[min(attempt, len(backoff) - 1)]
                if e.code == 429:
                    daily, hint, model = quota_info(raw)
                    if daily:  # denní limit – čekání v minutách nepomůže
                        raise RateLimited(
                            f"{service}: vyčerpaný denní limit bezplatných požadavků"
                            + (f" pro model {model}" if model else "") + ". Limit se obnoví kolem 9:00 ráno "
                            "našeho času (o půlnoci v Kalifornii). Zatím zvolte jiný překladač, nebo v Google AI "
                            "Studio zapněte placení (pak limity skoro nejsou).", daily=True, model=model) from e
                    if hint:  # služba sama řekla, kdy to zkusit znovu
                        delay = min(120.0, hint + 1)
            else:
                raise EngineError(f"{service}: chyba HTTP {e.code}: {body}") from e
        except http.client.HTTPException as e:  # IncompleteRead: spojení se přerušilo uprostřed odpovědi
            last = "spojení se přerušilo uprostřed přenosu – " + (
                f"přišlo jen {len(e.partial):,} bajtů".replace(",", " ") if isinstance(e, http.client.IncompleteRead)
                else type(e).__name__)
            delay = backoff[min(attempt, len(backoff) - 1)]
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if _is_cert_error(e):
                if ctx_i + 1 < len(ctxs):
                    ctx_i += 1  # zkusit jiný způsob ověření certifikátu, bez čekání a bez započtení pokusu
                    continue
                raise EngineError(
                    f"{service}: nepodařilo se ověřit certifikát serveru ({getattr(e, 'reason', e)}). "
                    "Častou příčinou je antivirus, který kontroluje HTTPS spojení, nebo firemní proxy. "
                    "Zkuste v antiviru vypnout kontrolu HTTPS pro Prekladac.exe."
                ) from e
            if _is_refused(e):  # server neběží – opakování nepomůže, hned srozumitelná hláška
                if service == "Ollama" and not autostarted and _start_ollama(url):
                    autostarted = True  # Ollama podle potřeby: program ji právě spustil – zkusit znovu
                    continue
                if service == "LibreTranslate" and not autostarted and _start_libre(url):
                    autostarted = True  # LibreTranslate podle potřeby (libre_launcher)
                    continue
                raise _refused_error(url, service) from e
            last = str(getattr(e, "reason", e))
            delay = backoff[min(attempt, len(backoff) - 1)]
        attempt += 1
        if attempt <= retries:
            time.sleep(delay)
    if last == 429:
        raise RateLimited(f"{service}: služba dočasně omezila počet požadavků z vašeho připojení (HTTP 429 – příliš "
                          "mnoho požadavků). Program to zkoušel znovu, ale omezení trvá. Počkejte několik minut a "
                          "zkuste to znovu, nebo zvolte jiný překladač (Offline v počítači, DeepL, Gemini…).")
    if isinstance(last, int):
        raise EngineError(f"{service}: služba je přetížená nebo mimo provoz (HTTP {last}). Zkuste to za chvíli znovu.")
    raise EngineError(f"{service}: služba neodpovídá ({last}). Zkontrolujte připojení k internetu.")


# co poradit, když vlastní server (v počítači nebo v domácí síti) odmítne spojení: (v tomto počítači, jinde v síti)
SERVER_HINTS = {
    "LibreTranslate": (
        "LibreTranslate je vlastní překladový server pro pokročilé – nejdřív ho spusťte podle návodu v Nastavení → "
        "Služby a klíče → LibreTranslate (Python nebo Docker). Pokud server mít nechcete, zvolte překladač „Offline "
        "v počítači“ – používá stejné jazykové modely, ale žádný server nepotřebuje.",
        "Na tom počítači musí LibreTranslate běžet s volbou --host 0.0.0.0 (v Dockeru je to samo) a brána firewall "
        "musí povolit port serveru. Návod je v Nastavení → Služby a klíče → LibreTranslate."),
    "Ollama": (
        "Ollama neběží a program ji nedokázal spustit sám. Je nainstalovaná (ollama.com)? Pokud ano, zadejte "
        "cestu k ollama.exe v Nastavení → Služby a klíče → Ollama, nebo spusťte aplikaci Ollama sami (ikona u "
        "hodin) a v příkazovém řádku zkuste „ollama list“.",
        "Na tom počítači musí Ollama běžet s nastavením OLLAMA_HOST=0.0.0.0 a brána firewall musí povolit port "
        "11434."),
}


def _is_refused(e: BaseException) -> bool:
    r = getattr(e, "reason", e)
    if isinstance(r, ConnectionRefusedError):
        return True
    return getattr(r, "errno", None) in (111, 10061) or "10061" in str(r) or "refused" in str(r).lower()


def _refused_error(url: str, service: str) -> EngineError:
    p = urllib.parse.urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    local = (p.hostname or "") in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
    here, there = SERVER_HINTS.get(service, ("Zkontrolujte adresu serveru v Nastavení a že server běží.",) * 2)
    if local:
        why = ""
        if service == "Ollama":
            try:
                import ollama_launcher

                why = ollama_launcher.last_error
            except Exception:  # noqa: BLE001
                pass
        return EngineError(f"{service}: ve vašem počítači na adrese {base} neběží žádný server (spojení odmítnuto). "
                           + (f"Program ji zkusil spustit sám, ale: {why}. " if why else "") + here)
    return EngineError(f"{service}: počítač na adrese {base} odmítl spojení – server tam neběží, nebo nepřijímá "
                       f"spojení ze sítě. {there}")


def _clean_body(body: str) -> str:
    """Text chyby ze serveru – bez HTML stránky (Google posílá celou stránku s logem), zkrácený."""
    if re.search(r"<(html|!doctype|body|head)\b", body, re.I):
        title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
        body = title.group(1) if title else ""
    body = re.sub(r"<[^>]+>", " ", body)
    return " ".join(body.split())[:300]


def http_json(url: str, **kw):
    return json.loads(http_request(url, **kw).decode("utf-8"))


# ------------------------------------------------- pomocné funkce textu
_TAG = re.compile(r"<[^>]+>")
_PH = re.compile(r"\{\s*\{\s*(\d+)\s*\}\s*\}")


def protect_tags(fragment: str) -> tuple[str, list[str]]:
    """Nahradí HTML značky zástupnými symboly {{n}} a entity převede na znaky."""
    tags: list[str] = []
    out = []
    pos = 0
    for m in _TAG.finditer(fragment):
        out.append(html.unescape(fragment[pos:m.start()]))
        out.append("{{%d}}" % len(tags))
        tags.append(m.group(0))
        pos = m.end()
    out.append(html.unescape(fragment[pos:]))
    return "".join(out), tags


def _tags_nest(tags_in_order: list[str]) -> bool:
    stack = []
    for t in tags_in_order:
        m = re.match(r"<\s*(/?)\s*([\w:.-]+)", t)
        if not m or t.endswith("/>"):
            continue
        name = m.group(2).lower()
        if m.group(1):
            if not stack or stack.pop() != name:
                return False
        elif name not in ("br", "img", "hr", "wbr"):
            stack.append(name)
    return not stack


def restore_tags(text: str, tags: list[str]) -> str:
    """Vrátí značky na místo zástupných symbolů; když to nejde, vrátí text bez značek."""
    found = [int(m.group(1)) for m in _PH.finditer(text)]
    pieces = _PH.split(text)  # text, id, text, id, ...
    escaped = [html.escape(p, quote=False) if i % 2 == 0 else p for i, p in enumerate(pieces)]
    if sorted(found) == list(range(len(tags))) and _tags_nest([tags[i] for i in found]):
        return "".join(tags[int(p)] if i % 2 else p for i, p in enumerate(escaped))
    # značky se nepodařilo zachovat – použijeme čistý text (zalomení <br> jako mezera)
    return re.sub(r"\s{2,}", " ", "".join(p for i, p in enumerate(escaped) if i % 2 == 0)).strip()


def split_long(text: str, limit: int) -> list[str]:
    """Rozdělí příliš dlouhý text po větách."""
    if len(text) <= limit:
        return [text]
    parts = re.split(r"(?<=[.!?…])\s+", text)
    chunks, buf = [], ""
    for p in parts:
        while len(p) > limit:
            chunks.append(p[:limit])
            p = p[limit:]
        if buf and len(buf) + len(p) + 1 > limit:
            chunks.append(buf)
            buf = ""
        buf = f"{buf} {p}" if buf else p
    if buf:
        chunks.append(buf)
    return chunks


def llm_instructions(target_lang: str, markup: bool, context: str, notes: str) -> str:
    s = (
        f"Jsi profesionální literární překladatel. Překládáš do jazyka: {target_lang}. "
        "Překládej věrně, přirozeně a stylisticky dobře. Nic nevynechávej a nepřidávej komentáře. "
        "Pokud je úsek už v cílovém jazyce nebo jde jen o čísla, vrať ho beze změny. "
    )
    if markup:
        s += ("Každý úsek je fragment HTML. Překládej jen text, všechny značky včetně atributů zachovej přesně "
              "a správně vnořené. ")
    else:
        s += "Úseky jsou prostý text; zachovej zalomení řádků uvnitř úseku. "
    if context:
        s += context + " "
    s += ("Dostaneš JSON se seznamem 'segments'. Vrať JSON {\"translations\": [...]} se stejným počtem položek "
          "ve stejném pořadí.")
    if notes:
        s += f"\n\nPokyny od uživatele (glosář, styl):\n{notes}"
    return s


OCR_INSTRUCTIONS = (
    "Přepiš veškerý text z dodaného materiálu přesně v původním jazyce (bez překladu), v přirozeném pořadí "
    "čtení. Vynech čísla stránek a opakující se záhlaví/zápatí, spoj slova rozdělená na konci řádku a řádky "
    "jednoho odstavce spoj do jednoho bloku. Vrať JSON se seznamem bloků; style je jeden z: heading1, heading2, "
    "heading3, paragraph, bullet, numbered, table_row (buňky oddělené ' | '). Nepřidávej komentáře."
)


OCR_IMAGE_RULE = (
    " Obrázky na stránce (ilustrace, fotografie, kresby, grafy, schémata – ne celá stránka, ne písmo, ne ozdobné "
    "linky) vrať jako blok style=image na místě, kde jsou v pořadí čtení: box_2d = [ymin, xmin, ymax, xmax] "
    "v rozsahu 0–1000 vůči celé fotce, text = popisek pod obrázkem (jinak prázdný). Text popisku už nevracej "
    "znovu jako odstavec."
)
IMAGE_MIN_AREA = 0.004   # menší „obrázky“ (ikonky, ozdoby) se vynechají
IMAGE_MAX_AREA = 0.85    # „obrázek“ přes skoro celou fotku = celá stránka, ne ilustrace


def crop_images(path: str, blocks: list[dict]) -> list[dict]:
    """Bloky style=image s box_2d → výřez z původní fotky (bajty v "image"); nepoužitelné obrázky vynechá."""
    import io

    from PIL import Image, ImageOps

    out, img = [], None
    for b in blocks or []:
        if b.get("style") != "image":
            out.append({"style": b.get("style") or "paragraph", "text": b.get("text") or ""})
            continue
        box = b.get("box_2d") or []
        if len(box) != 4:
            continue
        y0, x0, y1, x1 = (min(1000, max(0, int(v))) for v in box)
        y0, y1 = sorted((y0, y1))
        x0, x1 = sorted((x0, x1))
        area = (y1 - y0) * (x1 - x0) / 1e6
        if not IMAGE_MIN_AREA <= area <= IMAGE_MAX_AREA:
            continue
        if img is None:
            img = ImageOps.exif_transpose(Image.open(path))
            img.load()
        W, H = img.size
        part = img.crop((x0 * W // 1000, y0 * H // 1000, max(x0 * W // 1000 + 1, x1 * W // 1000),
                         max(y0 * H // 1000 + 1, y1 * H // 1000)))
        buf = io.BytesIO()
        if part.mode not in ("RGB", "L"):
            part = part.convert("RGB")
        part.save(buf, format="JPEG", quality=90)
        out.append({"style": "image", "text": (b.get("text") or "").strip(), "image": buf.getvalue()})
    return out


# ======================================================== překladače
class Engine:
    """Základ: přeloží jednu dávku úseků. Dávkování a opakování řeší EngineTranslator."""

    name = "?"
    max_chars = 5000
    max_items = 50
    workers = 2
    uses_notes = False

    def __init__(self, target_lang: str):
        self.target_lang = target_lang
        self.iso, self.deepl_code = lang_codes(target_lang)

    def translate_batch(self, texts: list[str], markup: bool, context: str) -> list[str]:
        raise NotImplementedError

    def usage_info(self) -> str:
        return ""


class DeepLEngine(Engine):
    name = "DeepL"
    max_chars = 25000
    max_items = 50
    workers = 2

    def __init__(self, target_lang: str, api_key: str):
        super().__init__(target_lang)
        if not api_key:
            raise EngineError("DeepL: chybí API klíč (zdarma na deepl.com → API Free).")
        self.key = api_key.strip()
        host = "api-free.deepl.com" if self.key.endswith(":fx") else "api.deepl.com"
        self.base = f"https://{host}/v2"

    def _headers(self):
        return {"Authorization": f"DeepL-Auth-Key {self.key}"}

    def translate_batch(self, texts, markup, context):
        body = {"text": texts, "target_lang": self.deepl_code, "preserve_formatting": True}
        if markup:
            body["tag_handling"] = "html"
        if context:
            body["context"] = context
        data = http_json(f"{self.base}/translate", data=body, headers=self._headers(), service="DeepL")
        out = [t["text"] for t in data.get("translations", [])]
        if len(out) != len(texts):
            raise BadResponse("DeepL vrátil jiný počet úseků")
        return out

    def usage_info(self):
        try:
            u = http_json(f"{self.base}/usage", headers=self._headers(), service="DeepL", retries=1)
            return f"DeepL: tento měsíc využito {u['character_count']:,} z {u['character_limit']:,} znaků".replace(
                ",", " ")
        except Exception:
            return ""


class GoogleFreeEngine(Engine):
    name = "Google Překladač"
    max_chars = 4000
    max_items = 80
    workers = 1  # jeden požadavek najednou – Google pak méně často omezí přístup (HTTP 429)
    PAUSE = 1.0  # pauza mezi požadavky (s)
    # při omezení (429) se čeká postupně déle, celkem až ~17 minut, než to program vzdá
    BACKOFF = (20, 45, 90, 180, 300, 400)
    URL = "https://translate.googleapis.com/translate_a/single"

    def _call(self, text: str) -> str:
        params = urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": self.iso, "dt": "t"})
        body = urllib.parse.urlencode({"q": text}).encode("utf-8")
        data = http_json(
            f"{self.URL}?{params}", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
            service="Google Překladač", backoff=self.BACKOFF, retries=len(self.BACKOFF),
        )
        time.sleep(self.PAUSE)  # šetrně, ať Google neblokuje
        return "".join(part[0] for part in (data[0] or []) if part and part[0])

    def _translate_one(self, text: str) -> str:
        return " ".join(self._call(c) for c in split_long(text, self.max_chars))

    def translate_batch(self, texts, markup, context):
        prepared, tag_lists = [], []
        for t in texts:
            if markup:
                plain, tags = protect_tags(re.sub(r"\s*\n\s*", " ", t))
            else:
                plain, tags = t, []
            prepared.append(plain)
            tag_lists.append(tags)

        joinable = all("\n" not in p for p in prepared) and len(prepared) > 1
        result = None
        if joinable and sum(len(p) + 1 for p in prepared) <= self.max_chars:
            lines = self._call("\n".join(prepared)).split("\n")
            if len(lines) == len(prepared):
                result = [line.strip() for line in lines]
        if result is None:
            result = [self._translate_one(p) for p in prepared]
        return [restore_tags(r, tags) if markup else r for r, tags in zip(result, tag_lists)]


class GoogleCloudEngine(Engine):
    """Oficiální Google Cloud Translation (Basic, v2) s API klíčem – zdarma 500 000 znaků měsíčně."""

    name = "Google Cloud Translation"
    max_chars = 25000
    max_items = 100
    workers = 2
    URL = "https://translation.googleapis.com/language/translate/v2"

    def __init__(self, target_lang: str, api_key: str):
        super().__init__(target_lang)
        if not api_key:
            raise EngineError("Google Cloud Translation: chybí API klíč (Google Cloud Console → Credentials).")
        self.key = re.sub(r"\s+", "", api_key)

    def translate_batch(self, texts, markup, context):
        body = {"q": texts, "target": self.iso, "format": "html" if markup else "text"}
        try:
            data = http_json(f"{self.URL}?key={urllib.parse.quote(self.key)}", data=body,
                             service="Google Cloud Translation")
        except EngineError as e:
            msg = str(e)
            if "API has not been used" in msg or "SERVICE_DISABLED" in msg or "is disabled" in msg:
                raise EngineError("Google Cloud Translation: v projektu není zapnuté „Cloud Translation API“ – "
                                  "Google Cloud Console → APIs & Services → Library → Cloud Translation API → "
                                  "Enable.") from e
            if "billing" in msg.lower():
                raise EngineError("Google Cloud Translation: projekt nemá propojený fakturační účet (Billing). "
                                  "Google ho vyžaduje i pro bezplatných 500 000 znaků měsíčně.") from e
            raise
        out = [t.get("translatedText", "") for t in (data.get("data") or {}).get("translations", [])]
        if len(out) != len(texts):
            raise BadResponse("Google Cloud vrátil jiný počet úseků")
        # ve formátu „text“ vrací Google i tak HTML entity (&#39; &quot;)
        return out if markup else [html.unescape(t) for t in out]


class MicrosoftEngine(Engine):
    name = "Microsoft Translator"
    max_chars = 20000
    max_items = 100
    workers = 2

    def __init__(self, target_lang: str, api_key: str, region: str = ""):
        super().__init__(target_lang)
        if not api_key:
            raise EngineError("Microsoft Translator: chybí klíč (Azure → Translator, cenová úroveň F0 je zdarma).")
        self.key = re.sub(r"\s+", "", api_key)
        self.region = self.normalize_region(region)

    @staticmethod
    def normalize_region(region: str) -> str:
        """„West Europe“ → „westeurope“; „Global“ znamená bez oblasti."""
        r = re.sub(r"[\s_-]+", "", (region or "").lower())
        return "" if r in ("", "global") else r

    def translate_batch(self, texts, markup, context):
        params = urllib.parse.urlencode({"api-version": "3.0", "to": self.iso,
                                         "textType": "html" if markup else "plain"})
        headers = {"Ocp-Apim-Subscription-Key": self.key}
        if self.region:
            headers["Ocp-Apim-Subscription-Region"] = self.region
        try:
            data = http_json(f"https://api.cognitive.microsofttranslator.com/translate?{params}",
                             data=[{"Text": t} for t in texts], headers=headers, service="Microsoft Translator")
        except EngineError as e:
            if "HTTP 401" in str(e):
                region = f"„{self.region}“" if self.region else "prázdná"
                raise EngineError(
                    f"{e}\nZkontrolujte v portálu Azure → váš Translator → Keys and Endpoint: "
                    f"1) klíč je KEY 1 přímo ze služby Translator (ne z jiné služby), "
                    f"2) pole Oblast odpovídá údaji „Location/Region“ (teď: {region}; u oblasti Global nechte prázdné), "
                    f"3) nová služba se může aktivovat až několik minut.\n"
                    f"Chcete hlasy Vlasta a Antonín pro čtení nahlas? Ty potřebují jinou službu (Speech) a jejich klíč "
                    f"patří do Nastavení → Služby a klíče → „Hlasy Microsoft Azure pro čtení nahlas“, ne sem."
                ) from e
            raise
        out = [item["translations"][0]["text"] for item in data]
        if len(out) != len(texts):
            raise BadResponse("Microsoft vrátil jiný počet úseků")
        return out


DOC_ENDPOINT_HINT = (
    "Microsoft – překlad dokumentů: {why}Do pole „Překlad dokumentu – adresa“ patří vlastní adresa vaší služby "
    "Translator ve tvaru https://NÁZEV.cognitiveservices.azure.com/ (Azure → váš Translator → Klíče a koncový bod → "
    "Document translation). Když tam taková adresa není, služba nemá vlastní doménu (Custom domain) – překlad "
    "dokumentů s ní nejde a v bezplatné úrovni F0 nemusí být dostupný vůbec. Pole je nepovinné: nechte ho prázdné "
    "a knihy se přeloží po odstavcích stejným klíčem.")


class MicrosoftDocumentTranslator:
    """Druhé API Azure Translatoru: přeloží celý soubor najednou a zachová jeho vzhled (synchronní režim)."""

    API_VERSION = "2024-05-01"
    MAX_BYTES = 10 * 1024 * 1024
    CONTENT_TYPES = {
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".html": "text/html",
        ".htm": "text/html",
        ".odt": "application/vnd.oasis.opendocument.text",
        ".rtf": "application/rtf",
        ".md": "text/markdown",
    }
    SUPPORTED = set(CONTENT_TYPES)

    def __init__(self, target_lang: str, api_key: str, endpoint: str):
        if not api_key:
            raise EngineError("Microsoft: chybí klíč (Azure → Translator → Klíče a koncový bod).")
        if not endpoint:
            raise EngineError("Microsoft – překlad dokumentů: chybí adresa „Překlad dokumentu“ "
                              "(Azure → Translator → Klíče a koncový bod, např. https://nazev.cognitiveservices.azure.com/).")
        # jen https://název.cognitiveservices.azure.com – cesta zkopírovaná s adresou (…/translator/text/v3.0)
        # by se zdvojila a služba by vrátila 404
        host = endpoint.strip().split("://")[-1].split("/")[0].split("?")[0].lower()
        if host.endswith("microsofttranslator.com"):
            raise EngineError(DOC_ENDPOINT_HINT.format(
                why=f"adresa {host} je pro překlad textu, ne dokumentů. "))
        self.endpoint = "https://" + host
        self.key = re.sub(r"\s+", "", api_key)
        self.iso, _ = lang_codes(target_lang)
        self.target_lang = target_lang
        self.chars_files = 0

    def translate_document(self, src: str, dst: str, log: Callable[[str], None] = print) -> None:
        ext = os.path.splitext(src)[1].lower()
        data = open(src, "rb").read()
        if len(data) > self.MAX_BYTES:
            raise EngineError("Microsoft – překlad dokumentů: soubor je větší než 10 MB.")
        boundary = "----Prekladac" + os.urandom(8).hex()
        name = os.path.basename(src).replace('"', "")
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{name}\"\r\n"
            f"Content-Type: {self.CONTENT_TYPES[ext]}\r\n\r\n"
        ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("ascii")
        params = urllib.parse.urlencode({"targetLanguage": self.iso, "api-version": self.API_VERSION})
        log("  Microsoft: překládám celý dokument…")
        try:
            result = http_request(
                f"{self.endpoint}/translator/document:translate?{params}", data=body, timeout=900,
                headers={"Ocp-Apim-Subscription-Key": self.key,
                         "Content-Type": f"multipart/form-data; boundary={boundary}"},
                service="Microsoft – překlad dokumentů",
            )
        except EngineError as e:
            if "HTTP 404" in str(e):
                raise EngineError(DOC_ENDPOINT_HINT.format(
                    why=f"služba na adrese {self.endpoint} překlad dokumentů nenašla (HTTP 404). ")) from e
            if isinstance(e, RateLimited):  # u F0 bývá překlad dokumentů omezený i na pár souborů
                raise RateLimited(
                    "Microsoft – překlad dokumentů: služba odmítla další dokument (HTTP 429 – omezení počtu). "
                    "V bezplatné úrovni F0 je překlad celých dokumentů silně omezený (nebo nedostupný) – nechte "
                    "pole „Překlad dokumentu – adresa“ prázdné a knihy se přeloží po odstavcích stejným klíčem "
                    "(2 mil. znaků měsíčně zdarma). Celé dokumenty jdou přes úroveň S1 (placená).") from e
            raise
        if not result:
            raise EngineError("Microsoft – překlad dokumentů: služba vrátila prázdný soubor.")
        with open(dst, "wb") as f:
            f.write(result)
        self.chars_files += 1

    def cost_summary(self) -> str:
        return f"Microsoft – překlad dokumentů: přeloženo souborů: {self.chars_files}" if self.chars_files else ""


class LibreTranslateEngine(Engine):
    name = "LibreTranslate"
    max_chars = 5000
    max_items = 40
    workers = 2

    def __init__(self, target_lang: str, url: str, api_key: str = ""):
        super().__init__(target_lang)
        self.url = (url or "http://localhost:5000").rstrip("/")
        self.key = api_key.strip()
        self.on_log: Callable[[str], None] | None = None  # záznam – spouštění serveru je v něm vidět
        self.cancel_event: threading.Event | None = None
        self._ready = False
        self._start_lock = threading.Lock()

    def _ensure_server(self):
        """LibreTranslate podle potřeby: na začátku překladu ho spustí a průběh napíše do záznamu
        (start serveru trvá desítky sekund – bez výpisu by to vypadalo, že se nic neděje)."""
        if self._ready:
            return
        with self._start_lock:  # dvě vlákna překladu naráz – spustit jen jednou
            if self._ready:
                return
            try:
                import libre_launcher

                if libre_launcher.is_local(self.url) and libre_launcher.enabled():
                    libre_launcher.ensure_running(self.url, self.on_log, self.cancel_event)
            except Exception:  # noqa: BLE001 – když se nespustí, ozve se srozumitelně http_request
                pass
            self._ready = True

    def translate_batch(self, texts, markup, context):
        self._ensure_server()
        body = {"q": texts, "source": "auto", "target": self.iso, "format": "html" if markup else "text"}
        if self.key:
            body["api_key"] = self.key
        data = http_json(f"{self.url}/translate", data=body, service="LibreTranslate", timeout=600)
        out = data.get("translatedText")
        if isinstance(out, str):
            out = [out]
        if not isinstance(out, list) or len(out) != len(texts):
            raise BadResponse("LibreTranslate vrátil jiný počet úseků")
        # LibreTranslate u HTML někdy přidá na začátek odrážku „• “, která v originále není
        return [re.sub(r"^\s*•\s*", "", t) if not src.lstrip().startswith("•") else t for src, t in zip(texts, out)]


class _LLMEngine(Engine):
    max_chars = 8000
    max_items = 60
    uses_notes = True
    # průběh jedné odpovědi (0–1) – umí ho Ollama (posílá text průběžně); expect_chars = čekaná délka odpovědi
    on_partial: Callable[[float], None] | None = None
    expect_chars: int | None = None

    def __init__(self, target_lang: str, notes: str = ""):
        super().__init__(target_lang)
        self.notes = notes.strip()
        self.tokens_in = 0
        self.tokens_out = 0
        self._usage_lock = threading.Lock()

    def _add_usage(self, tokens_in, tokens_out) -> None:
        with self._usage_lock:
            self.tokens_in += int(tokens_in or 0)
            self.tokens_out += int(tokens_out or 0)

    def usage_info(self) -> str:
        if not (self.tokens_in or self.tokens_out):
            return ""
        return f"{self.name}: {self.tokens_in:,} vstupních + {self.tokens_out:,} výstupních tokenů".replace(",", " ")

    def _complete_json(self, system: str, user_parts: list, schema: dict) -> dict:
        raise NotImplementedError

    def translate_batch(self, texts, markup, context):
        system = llm_instructions(self.target_lang, markup, context, self.notes)
        payload = json.dumps({"segments": texts}, ensure_ascii=False)
        try:
            data = self._complete_json(system, [{"text": payload}], _translation_schema(self))
            out = data["translations"]
        except (KeyError, TypeError, json.JSONDecodeError) as e:
            raise BadResponse(f"neplatná odpověď modelu ({e})") from e
        if len(out) != len(texts):
            raise BadResponse(f"model vrátil {len(out)} úseků místo {len(texts)}")
        return [str(x) for x in out]


def _translation_schema(engine) -> dict:
    return {"type": "object", "properties": {"translations": {"type": "array", "items": {"type": "string"}}},
            "required": ["translations"]}


def to_gemini_schema(schema: dict) -> dict:
    """JSON Schema → formát responseSchema pro Gemini (typy velkými písmeny, bez additionalProperties)."""
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k == "additionalProperties":
            continue
        if k == "type" and isinstance(v, str):
            out[k] = v.upper()
        elif k == "properties":
            out[k] = {name: to_gemini_schema(sub) for name, sub in v.items()}
        elif k == "items":
            out[k] = to_gemini_schema(v)
        else:
            out[k] = v
    return out


def http_json_lines(url: str, data: dict, timeout: float = 600, service: str = "",
                    cancel: threading.Event | None = None):
    """POST s JSON a odpověď po řádcích (NDJSON – Ollama se stream=True): vrací jednotlivé JSON objekty.
    cancel = tlačítko Zastavit: čtení skončí hned (Cancelled), i když model zrovna nic nepíše, a spojení se
    zavře – Ollama tím přestane počítat a uvolní grafickou kartu i procesor."""
    if cancel is None:
        yield from _json_lines(url, data, timeout, service)
        return
    import queue

    from claude_client import Cancelled

    q: queue.Queue = queue.Queue()
    stop = threading.Event()
    end = object()

    def work():
        try:
            for obj in _json_lines(url, data, timeout, service, stop):
                q.put(obj)
        except Exception as e:  # noqa: BLE001 – předá se čtenáři
            q.put(e)
        q.put(end)

    threading.Thread(target=work, daemon=True).start()
    try:
        while True:
            try:
                item = q.get(timeout=0.2)
            except queue.Empty:
                if cancel.is_set():
                    raise Cancelled() from None
                continue
            if cancel.is_set():
                raise Cancelled()
            if item is end:
                return
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        stop.set()  # vlákno spojení zavře, jakmile od Ollamy přijde další kousek


def _start_libre(url: str) -> bool:
    """LibreTranslate podle potřeby (libre_launcher): nainstalovaný, ale neběží → spustí ho. True = už běží."""
    try:
        import libre_launcher

        return libre_launcher.ensure_running(url)
    except Exception:  # noqa: BLE001
        return False


def _start_ollama(url: str, log=None, cancel=None) -> bool:
    """Ollama podle potřeby (ollama_launcher): neběží-li v tomto počítači, spustí ji. True = už běží."""
    try:
        import ollama_launcher

        return ollama_launcher.ensure_running(url, log, cancel)
    except Exception:  # noqa: BLE001 – spuštění je jen pomoc navíc, chyba ukáže původní hlášku
        return False


def _json_lines(url: str, data: dict, timeout: float, service: str, stop: threading.Event | None = None,
                _again: bool = True):
    if _again and service == "Ollama":
        try:
            yield from _json_lines(url, data, timeout, service, stop, _again=False)
            return
        except EngineError as e:
            if not isinstance(e.__cause__, OSError) or not _is_refused(e.__cause__) or not _start_ollama(url):
                raise
        yield from _json_lines(url, data, timeout, service, stop, _again=False)
        return
    req = urllib.request.Request(url, data=json.dumps(data).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for line in resp:
                if stop is not None and stop.is_set():
                    return
                if line.strip():
                    yield json.loads(line)
    except urllib.error.HTTPError as e:
        body = _clean_body(e.read().decode("utf-8", errors="replace"))
        if e.code == 404:
            raise EngineError(f"{service}: adresa nebo model nenalezen (HTTP 404). {body}") from e
        if e.code in (500, 502, 503, 504, 529):
            raise EngineError(f"{service}: služba je přetížená nebo mimo provoz (HTTP {e.code}). {body}") from e
        raise EngineError(f"{service}: chyba HTTP {e.code}: {body}") from e
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        if _is_refused(e):  # Ollama neběží – stejná srozumitelná hláška jako u http_json
            raise _refused_error(url, service) from e
        raise EngineError(f"{service}: služba neodpovídá ({getattr(e, 'reason', e)}).") from e


OLLAMA_USED: set = set()  # (adresa, model) použité v tomto běhu programu


def ollama_unload(timeout: float = 3) -> None:
    """Zavření programu: Ollama hned uvolní model z grafické karty a paměti (jinak ho drží ještě 5 minut)."""
    import ollama_launcher

    for url, model in list(OLLAMA_USED):
        try:
            with ollama_launcher.no_autostart():  # neběží → nic nedrží (a kvůli tomu ji nespouštět)
                http_json(f"{url.rstrip('/')}/api/generate", data={"model": model, "keep_alive": 0},
                          service="Ollama", timeout=timeout, retries=0)
        except Exception:  # noqa: BLE001 – jen úklid
            pass
    OLLAMA_USED.clear()


def physical_cores() -> int:
    """Počet fyzických jader procesoru (Ollama počítá na fyzických jádrech, ne na vláknech)."""
    n = os.cpu_count() or 1
    if sys.platform != "win32":
        return n
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        size = wintypes.DWORD(0)
        k32.GetLogicalProcessorInformation(None, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not size.value or not k32.GetLogicalProcessorInformation(buf, ctypes.byref(size)):
            return n
        ptr = ctypes.sizeof(ctypes.c_void_p)
        entry = 32 if ptr == 8 else 24  # SYSTEM_LOGICAL_PROCESSOR_INFORMATION
        raw = buf.raw
        cores = sum(1 for off in range(0, size.value - entry + 1, entry)
                    if int.from_bytes(raw[off + ptr:off + ptr + 4], "little") == 0)  # RelationProcessorCore
        return cores if 0 < cores <= n else n
    except Exception:  # noqa: BLE001 – jen odhad
        return n


def ollama_models(url: str) -> list[str]:
    """Modely stažené v Ollamě (jako „ollama list“)."""
    data = http_json(f"{url.rstrip('/')}/api/tags", service="Ollama", timeout=10, retries=0)
    return [m.get("name", "") for m in data.get("models") or [] if m.get("name")]


def ollama_pull(url: str, model: str, progress: Callable[[str, float | None], None],
                cancel: threading.Event | None = None) -> None:
    """Stáhne model do Ollamy (jako „ollama pull“); progress(stav, 0–1 nebo None)."""
    stream = http_json_lines(f"{url.rstrip('/')}/api/pull", {"model": model, "stream": True}, timeout=600,
                             service="Ollama", cancel=cancel)
    try:
        for chunk in stream:
            if chunk.get("error"):
                raise EngineError(f"Ollama: {chunk['error']}")
            total, done = chunk.get("total") or 0, chunk.get("completed") or 0
            progress(str(chunk.get("status") or ""), done / total if total else None)
            if chunk.get("status") == "success":
                return
    finally:
        close = getattr(stream, "close", None)
        if close is not None:
            close()


def ollama_load(url: str, model: str) -> str:
    """Kolik modelu má Ollama na grafické kartě a kolik na procesoru (jako „ollama ps“) – věta do záznamu."""
    try:
        data = http_json(f"{url.rstrip('/')}/api/ps", service="Ollama", timeout=10, retries=0)
    except Exception:  # noqa: BLE001 – jen informace navíc
        return ""
    models = data.get("models") or []
    want = model.strip().lower()
    m = next((x for x in models if want in (str(x.get("name", "")).lower(), str(x.get("model", "")).lower(),
                                           str(x.get("name", "")).lower().removesuffix(":latest"))), None)
    if m is None or not m.get("size"):
        return ""
    pct = max(0, min(100, round(100 * (m.get("size_vram") or 0) / m["size"])))
    gb = f"{m['size'] / 1e9:.1f}".replace(".", ",")
    text = f"🦙 {m.get('name') or model}: {pct} % na grafické kartě, {100 - pct} % na procesoru (zabírá {gb} GB)"
    if pct >= 100:
        return text + " – nejrychlejší možný běh ✓"
    if pct == 0:
        return text + " – počítá jen procesor, je to pomalé. Je v počítači grafická karta NVIDIA/AMD s ovladači?"
    return (text + " – část počítá procesor, proto je pomalejší. Pomůže menší dávka překladu (Nastavení → Ollama), "
            "zavřít jiné programy s grafikou (i kreslení), nebo menší model.")


def gemini_overloaded(e: Exception) -> bool:
    """Chyba „Gemini je přetížená“ (HTTP 500/502/503/504/529 i po opakování) – pomůže jiný model."""
    return "přetížená" in str(e)


def gemini_text_models(key: str) -> list[str]:
    """Textové modely Gemini (generateContent), nejdřív rychlé „flash“, bez obrázkových, hlasových a náhledových."""
    data = http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
                     headers={"x-goog-api-key": key}, service="Gemini", retries=1)
    skip = ("image", "tts", "audio", "live", "embedding", "imagen", "veo", "aqa", "learnlm", "gemma", "robotics")
    out = [m["name"].split("/", 1)[-1] for m in data.get("models") or []
           if "generateContent" in (m.get("supportedGenerationMethods") or [])
           and m.get("name", "").startswith("models/gemini") and not any(x in m.get("name", "") for x in skip)]
    return sorted(out, key=lambda n: ("flash" not in n, "preview" in n or "exp" in n, "lite" in n, n))


def gemini_model_choices(key: str, models: list[dict] | None = None) -> list[tuple[str, str]]:
    """📋 Vybrat model… u Gemini: (id, popis) textových modelů pro klíč, seřazené od nejlepšího pro překlad.

    Odhad kvality = generace + typ: Pro je zhruba o půl generace lepší než Flash, Flash-Lite o půl horší
    (3.8 Flash > 3.1 Pro > 2.5 Pro). Stejné skóre → stabilní před náhledem. Aliasy „…-latest“ hned pod nejlepším
    modelem svého typu. Modely s kódovým jménem (Argon, Omni…) a Gemma na konec. models = testy."""
    if models is None:
        models = (http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
                            headers={"x-goog-api-key": key}, service="Gemini", retries=1) or {}).get("models") or []
    skip = ("image", "tts", "audio", "live", "embedding", "imagen", "veo", "aqa", "learnlm", "robotics",
            "computer-use", "lyria", "nano-banana", "transcribe", "custom-tools", "customtools")
    known = {"pro", "flash", "lite", "latest", "preview", "exp", "experimental", "it", "001", "002"}
    rows = []
    for m in models:
        mid = str(m.get("name", "")).split("/", 1)[-1]
        if (not mid.startswith(("gemini", "gemma")) or any(x in mid for x in skip)
                or "generateContent" not in (m.get("supportedGenerationMethods") or [])):
            continue
        toks = mid.split("-")[1:]
        v = re.search(r"-(\d+(?:\.\d+)?)(?:-|$)", mid)
        ver = float(v.group(1)) if v else 0.0
        words = [t for t in toks if not re.fullmatch(r"[\d.]+", t) and not re.fullmatch(r"\d{2}-?\d{2}", t)]
        tier = "pro" if "pro" in words else "lite" if "lite" in words else "flash" if "flash" in words else ""
        rows.append({"id": mid, "name": m.get("displayName") or mid, "ver": ver, "tier": tier,
                     "preview": "preview" in words or "exp" in words or "experimental" in words,
                     "latest": "latest" in words, "gemma": mid.startswith("gemma"),
                     "codename": not mid.startswith("gemma") and (not tier or any(w not in known for w in words
                                                                                   if w != tier))})
    bonus = {"pro": 0.5, "flash": 0.0, "lite": -0.5}
    best = {}
    for r in rows:
        if not (r["latest"] or r["codename"] or r["gemma"]):
            sc = r["ver"] + bonus[r["tier"]] - (0.05 if r["preview"] else 0)
            best[r["tier"]] = max(best.get(r["tier"], -9), sc)
    kinds = {"pro": "Pro – nejlepší kvalita, pomalejší; bez fakturace často jen malý limit",
             "flash": "Flash – rychlý, dobrý překlad, bezplatná úroveň",
             "lite": "Flash-Lite – nejrychlejší a nejlevnější, slabší překlad"}
    out = []
    for r in rows:
        if r["gemma"]:
            size = re.findall(r"-(\d+)b(?:-|$)", r["id"])
            group, sc = 2, r["ver"] * 1000 + (int(size[0]) if size else 0)  # novější, pak větší
            kind = "Gemma – otevřený model, zdarma, slabší než Gemini"
        elif r["codename"]:
            group, sc = 1, r["ver"]
            kind = "experimentální model s kódovým jménem – Google jeho vlastnosti nezveřejnil, může zmizet"
        elif r["latest"]:
            group, sc = 0, best.get(r["tier"], 0) - 0.001
            kind = kinds[r["tier"]] + " · vždy nejnovější (Google ho mění sám)"
        else:
            group = 0
            sc = r["ver"] + bonus[r["tier"]] - (0.05 if r["preview"] else 0)
            kind = kinds[r["tier"]] + (" · náhled (preview), může se změnit" if r["preview"] else "")
        out.append(((group, -sc, r["preview"], r["id"]), r["id"], f"{r['name']} – {kind}"))
    out.sort()
    return [(mid, label) for _k, mid, label in out]


class GeminiEngine(_LLMEngine):
    name = "Google Gemini"
    workers = 1  # bezplatná úroveň má nízký limit požadavků za minutu
    DEFAULT_MODEL = "gemini-3.8-flash"
    OTHER_MODELS = 8  # kolik jiných modelů zkusit, když je zvolený přetížený
    MAX_OUTPUT = 65536  # nejdelší odpověď, kterou Gemini dovolí (i s přemýšlením)

    def __init__(self, target_lang: str, api_key: str, model: str = "", notes: str = ""):
        super().__init__(target_lang, notes)
        if not api_key:
            raise EngineError("Gemini: chybí API klíč (zdarma na aistudio.google.com → Get API key).")
        self.key = api_key.strip()
        self.model = (model or self.DEFAULT_MODEL).strip()

    def _complete_json(self, system, user_parts, schema, max_tokens: int | None = None, temperature=None):
        config = {"responseMimeType": "application/json", "responseSchema": to_gemini_schema(schema)}
        if max_tokens:
            config["maxOutputTokens"] = max_tokens
        if temperature is not None:
            config["temperature"] = temperature
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": user_parts}],
            "generationConfig": config,
        }
        while True:
            data = self._generate(body)
            cands = data.get("candidates") or []
            if not cands:
                raise BadResponse(f"Gemini nevrátil odpověď ({data.get('promptFeedback', '')})")
            meta = data.get("usageMetadata", {})
            self._add_usage(meta.get("promptTokenCount"),
                            (meta.get("candidatesTokenCount") or 0) + (meta.get("thoughtsTokenCount") or 0))
            if cands[0].get("finishReason") != "MAX_TOKENS":
                break
            # Novější modely Gemini nejdřív „přemýšlejí“ a přemýšlení se počítá do limitu délky odpovědi –
            # u dlouhého zadání (vlastní popis knihy, hodně kapitol) limit vyčerpá dřív, než napíše odpověď.
            # Zkusit znovu s mnohem vyšším limitem (nejvýš 65 536, víc Gemini neumí).
            cur = config.get("maxOutputTokens")
            if not cur or cur >= self.MAX_OUTPUT:
                raise BadResponse("Gemini: odpověď byla useknuta (příliš dlouhá) – zkuste kratší zadání "
                                  "nebo méně kapitol najednou")
            config["maxOutputTokens"] = min(self.MAX_OUTPUT, cur * 4)
        text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
        return json.loads(text)

    _REPLACEMENT_RE = re.compile(r"use models/([\w.\-]+)")

    def _generate(self, body: dict) -> dict:
        """generateContent; když Google model vyřadil a v chybě doporučí nástupce, přejde na něj sám.
        Když je model přetížený (HTTP 503…) i po opakování, zkusí jiný model Gemini."""
        for attempt in range(2):
            url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
                   f"{urllib.parse.quote(self.model)}:generateContent")
            try:
                return http_json(url, data=body, headers={"x-goog-api-key": self.key}, service="Gemini",
                                 timeout=600, retries=5, backoff=(15, 30, 60, 60, 90))
            except EngineError as e:
                if gemini_overloaded(e) or (isinstance(e, RateLimited) and e.daily):
                    return self._generate_other_model(body, e)
                m = self._REPLACEMENT_RE.search(str(e)) if "HTTP 404" in str(e) else None
                if attempt or not m or m.group(1) == self.model:
                    raise
                self.model = m.group(1)
        raise AssertionError("unreachable")

    def _generate_other_model(self, body: dict, err: EngineError) -> dict:
        try:  # všechny textové modely, které klíč smí, od nejlepšího (Gemma až nakonec – slabší, ale bývá volná)
            others = [m for m, _l in gemini_model_choices(self.key) if m != self.model][:self.OTHER_MODELS]
        except EngineError:
            raise err from None
        if isinstance(err, RateLimited) and err.daily:
            others = [m for m in others if "pro" not in m] or others  # „pro“ má zdarma nejmenší denní limit
        log = getattr(self, "log", None)
        if log and others:
            log(f"⏳ Gemini: model {self.model} je přetížený – zkouším jiné dostupné modely ({len(others)})…")
        for model in others:
            url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
                   f"{urllib.parse.quote(model)}:generateContent")
            try:
                data = http_json(url, data=body, headers={"x-goog-api-key": self.key}, service="Gemini",
                                 timeout=600, retries=1, backoff=(10,))
            except EngineError as e:
                if (gemini_overloaded(e) or isinstance(e, RateLimited) or "HTTP 404" in str(e)
                        or "HTTP 400" in str(e)):
                    continue
                raise
            if getattr(self, "log", None):
                self.log(f"ℹ Gemini: model {self.model} teď nejde použít, překládám modelem {model}.")
            self.model = model  # další požadavky rovnou na model, který odpovídá
            return data
        raise err

    # --- OCR přes Gemini
    def _blocks(self, part: dict) -> list[dict]:
        schema = {"type": "OBJECT", "properties": {"blocks": {"type": "ARRAY", "items": {
            "type": "OBJECT", "properties": {"style": {"type": "STRING", "enum": BLOCK_STYLES},
                                             "text": {"type": "STRING"}}, "required": ["style", "text"]}}},
            "required": ["blocks"]}
        return self._complete_json(OCR_INSTRUCTIONS, [part, {"text": "Zpracuj tento materiál."}], schema)["blocks"]

    def image_blocks(self, path: str, translate: bool = False) -> list[dict]:
        """Text z fotky / skenu stránky – i s obrázky na stránce (ilustrace, fotky, grafy): Gemini vrátí jejich
        polohu a program je vyřízne z původní fotky (blok style="image", bajty PNG/JPEG v "image")."""
        from claude_client import _prepare_image

        media, data = _prepare_image(path)
        schema = {"type": "OBJECT", "properties": {"blocks": {"type": "ARRAY", "items": {
            "type": "OBJECT", "properties": {"style": {"type": "STRING", "enum": BLOCK_STYLES + ["image"]},
                                             "text": {"type": "STRING"},
                                             "box_2d": {"type": "ARRAY", "items": {"type": "INTEGER"}}},
            "required": ["style", "text"]}}}, "required": ["blocks"]}
        blocks = self._complete_json(OCR_INSTRUCTIONS + OCR_IMAGE_RULE,
                                     [{"inline_data": {"mime_type": media, "data": data}},
                                      {"text": "Zpracuj tento materiál."}], schema)["blocks"]
        return crop_images(path, blocks)

    def pdf_blocks(self, pdf_bytes: bytes, translate: bool = False) -> list[dict]:
        import base64

        data = base64.standard_b64encode(pdf_bytes).decode("ascii")
        return self._blocks({"inline_data": {"mime_type": "application/pdf", "data": data}})


# Psaní knihy modelem v počítači (Ollama, llama.cpp). Silný trest za opakování (1,1) v češtině škodí: koncovky
# a krátká slova (se, a, na, že) se v ohebném jazyce opakují přirozeně, model je pak obchází a sahá po slovech,
# která nedávají smysl („černá pouta, která někdy litovala“). Proto jen mírný trest a min_p, které odřízne
# nepravděpodobná slova – text drží smysl, a přesto se neopakuje.
CREATIVE_SAMPLING = {"repeat_penalty": 1.03, "min_p": 0.08, "top_p": 0.95}
# Ollama nemá DRY (trest za opakované delší úseky) – místo něj o něco silnější trest, delší okno a trest za
# slova, která už v textu jsou (menší model jinak omílá stejnou větu v jiných souvislostech)
LOOP_BOOST_MAX = 3  # po zacyklení až o 0,12 silnější trest za opakování (1,06 → 1,18)
OLLAMA_CREATIVE = {**CREATIVE_SAMPLING, "repeat_penalty": 1.06, "repeat_last_n": 1024, "presence_penalty": 0.3}
LOCAL_TEMPERATURE = 0.7  # menší model v počítači: o něco méně „fantazie“ než u velkých modelů (0,8)


class OllamaEngine(_LLMEngine):
    name = "Ollama"
    workers = 1
    max_chars = 4000
    max_items = 30
    DEFAULT_MODEL = "gemma3:12b"

    # velikost dávky překladu (znaky): menší dávka = model ji zvládne rychleji a spolehlivěji, průběh je plynulejší
    BATCHES = {"auto": "Automaticky podle modelu", "4000": "Velká (asi 4000 znaků)",
               "2000": "Střední (asi 2000 znaků)", "1000": "Malá (asi 1000 znaků)"}

    # kolik jader procesoru smí Ollama použít (num_thread) – část modelu, která se nevejde do grafické karty,
    # počítá procesor; s volným jádrem zůstanou Windows a ostatní programy plynulé
    THREADS = {"auto": "Automaticky (všechna jádra – nejrychlejší)",
               "keep1": "Nechat jedno jádro volné pro Windows",
               "1": "Jen jedno jádro (nejpomalejší, počítač nejvíc volný)"}

    def __init__(self, target_lang: str, url: str = "", model: str = "", notes: str = "", batch: str = "",
                 threads: str = ""):
        super().__init__(target_lang, notes)
        self.num_thread = self.thread_count(threads)
        self.url = (url or "http://localhost:11434").rstrip("/")
        self.model = (model or self.DEFAULT_MODEL).strip()
        self._ctx = 0  # kontext posledního dotazu (num_ctx)
        self.on_log: Callable[[str], None] | None = None  # záznam – sem se jednou napíše využití grafiky
        self._load_shown = False
        self.cancel_event: threading.Event | None = None  # Zastavit: přeruší i rozepsanou odpověď
        self._ok = False  # už jednou odpověděla → výpadek uprostřed knihy je dočasný, počkat a pokračovat
        self.max_chars = self.batch_chars(self.model, batch)
        self.max_items = max(8, self.max_chars // 130)

    @staticmethod
    def thread_count(threads: str = "", cores: int | None = None) -> int | None:
        """num_thread pro Ollamu, nebo None (automaticky = Ollama použije všechna jádra)."""
        threads = str(threads or "auto")
        if threads == "auto":
            return None
        if threads.isdigit():
            return max(1, int(threads))
        if threads == "keep1":
            return max(1, (cores or physical_cores()) - 1)
        return None

    @staticmethod
    def batch_chars(model: str, batch: str = "") -> int:
        """Znaků na dávku: nastavená velikost, nebo automaticky – větší model (10b a víc) je pomalý, dostane menší."""
        if str(batch).isdigit():
            return max(500, int(batch))
        m = re.search(r"(\d+(?:\.\d+)?)b\b", model.lower())
        return 2000 if m and float(m.group(1)) >= 10 else 4000

    # doporučené modely (název, velikost ke stažení, popis) – Nastavení → Ollama → seznam Model (local_models)
    RECOMMENDED = [
        ("gemma3:4b", "3,3 GB", "Malý a rychlý – celý se vejde i do grafické karty se 6 GB. Čeština dobrá, "
                                "u knih ale děj drží slaběji."),
        ("aya-expanse:8b", "5,1 GB", "Dělaný pro mnoho jazyků včetně češtiny. Celý se vejde do grafické karty "
                                     "s 8 GB (např. RTX 3050/3060/4060) – děj knihy drží lépe než gemma3:4b."),
        ("hf.co/mradermacher/EuroLLM-9B-Instruct-2512-GGUF:Q4_K_M", "5,6 GB",
         "EuroLLM 9B – evropský model, čeština mezi hlavními jazyky (licence Apache 2.0). Celý se vejde do grafické "
         "karty s 8 GB – rychlý a přirozenější čeština."),
        ("gemma4:12b", "7,6 GB", "Gemma 4 12B – nástupce gemma3:12b (licence Apache 2.0). S kartou 8 GB běží zčásti "
                                 "na procesoru – pomalejší, ale nejlépe drží děj. Potřebuje novou Ollamu."),
        ("gemma3:12b", "8,1 GB", "Nejlepší čeština a děj, ale potřebuje grafickou kartu s 12 GB a víc – "
                                 "s 8 GB běží napůl na procesoru a je pomalý."),
    ]

    RECOVER_TRIES = 4      # kolikrát po výpadku zkusit dávku znovu
    RECOVER_WAIT = 600     # jak dlouho (s) čekat, než se Ollama znovu rozběhne

    def _wait_until_up(self) -> bool:
        """Po pádu / restartu / aktualizaci Ollamy počká, až znovu odpovídá (nejvýš RECOVER_WAIT sekund)."""
        end = time.monotonic() + self.RECOVER_WAIT
        while True:
            if self.cancel_event is not None and self.cancel_event.wait(10):
                from claude_client import Cancelled
                raise Cancelled()
            if self.cancel_event is None:
                time.sleep(10)
            try:
                with urllib.request.urlopen(f"{self.url}/api/version", timeout=10):
                    return True
            except Exception:  # noqa: BLE001 – ještě neběží
                if time.monotonic() >= end:
                    return False

    def _complete_json(self, system, user_parts, schema, max_tokens: int | None = None, temperature=None):
        tries = 0
        while True:
            try:
                out = self._complete_once(system, user_parts, schema, max_tokens, temperature)
                self._ok = True
                OLLAMA_USED.add((self.url, self.model))
                if self.on_log is not None and not self._load_shown:  # jednou: kolik modelu běží na grafice
                    self._load_shown = True
                    note = ollama_load(self.url, self.model)
                    if note:
                        self.on_log(note)
                return out
            except EngineError:
                # první dávka: chybu hned ukázat (Ollama neběží, model chybí, nevejde se do paměti);
                # po hodinách překladu jde skoro vždy o dočasný výpadek – pád modelu, restart nebo aktualizace
                # Ollamy, uspání počítače – a překlad má počkat a pokračovat, ne skončit
                tries += 1
                if not self._ok or tries > self.RECOVER_TRIES or not self._wait_until_up():
                    raise

    def _complete_once(self, system, user_parts, schema, max_tokens: int | None = None, temperature=None):
        # Ollama má výchozí kontext jen pár tisíc tokenů – delší zadání by bez num_ctx tiše ořízla
        # kontext úměrně zadání: zbytečně velký (16–32 tisíc) si v paměti vezme gigabajty navíc a slabší počítač
        # pak Ollamu shodí („spojení vynuceně ukončeno“)
        # menší kontext = menší paměť navíc → větší část modelu se vejde do grafické karty (rychlejší než procesor)
        chars = len(system) + sum(len(p.get("text", "")) for p in user_parts)
        need = chars // 3 + (max_tokens or chars // 3) + 512  # překlad je asi stejně dlouhý jako zadání
        num_ctx = min(32768, next(n for n in (4096, 8192, 16384, 32768, 10 ** 9) if n >= need))
        # jiný kontext = Ollama model znovu načte (desítky sekund) – menší dávka si nechá dosavadní větší kontext
        if num_ctx < self._ctx:
            num_ctx = self._ctx
        self._ctx = num_ctx
        options = {"temperature": 0.2 if temperature is None else temperature, "num_ctx": num_ctx}
        if temperature is not None and temperature >= 0.5:  # psaní knihy (ne překlad): viz CREATIVE_SAMPLING
            options.update(OLLAMA_CREATIVE)
            boost = getattr(self, "_loop_boost", 0)  # model se nedávno zacyklil → přísnější trest za opakování
            if boost:
                options["repeat_penalty"] = round(OLLAMA_CREATIVE["repeat_penalty"] + 0.04 * boost, 2)
                options["presence_penalty"] = round(OLLAMA_CREATIVE["presence_penalty"] + 0.2 * boost, 2)
        if self.num_thread:
            options["num_thread"] = self.num_thread
        if max_tokens:
            # odpověď se musí vejít do kontextu i se zadáním – jinak ji Ollama uprostřed usekne
            options["num_predict"] = max(512, min(max_tokens, options["num_ctx"] - chars // 3 - 256))
        body = {
            "model": self.model, "stream": False, "format": schema, "options": options,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": "".join(p.get("text", "") for p in user_parts)}],
        }
        images = [p["inline_data"]["data"] for p in user_parts if p.get("inline_data")]
        if images:  # obrázek k popsání (model, který rozumí obrázkům: gemma3, llava…)
            body["messages"][1]["images"] = images
        try:
            # vždy po kouscích: pomalý model (větší, než se vejde do grafiky) píše i desítky minut – dokud chodí
            # text, čekání nevyprší; navíc se hned pozná zacyklení
            import gpu_guard

            # Ollama podle potřeby: neběží-li, program ji spustí (a napíše to do záznamu)
            if not self._ok:  # jen na začátku – pak už Ollama běží (a když spadne, spustí ji http_request)
                _start_ollama(self.url, self.on_log or getattr(self, "gpu_log", None), self.cancel_event)
            try:  # kreslení Stable Diffusion / FLUX a Ollama naráz se do grafiky nevejdou – počkat
                gpu_guard.acquire("ollama", getattr(self, "gpu_log", None), self.cancel_event)
            except gpu_guard.Busy as e:
                raise EngineError(str(e)) from e
            try:
                import llama_local

                if llama_local.stop():  # např. llama.cpp jako redaktor – oba modely se do grafiky nevejdou
                    log = self.on_log or getattr(self, "gpu_log", None)
                    if log:
                        log("   🧹 Uvolňuji grafickou kartu pro Ollamu: llama.cpp ukončen (spustí se, až bude potřeba)")
                data = self._chat_stream(body, self.expect_chars or max(400, len(body["messages"][1]["content"])))
            finally:
                gpu_guard.release()
        except EngineError as e:
            msg = str(e)
            if "timed out" in msg or "vypršel" in msg:
                raise EngineError(
                    f"Ollama neodpověděla ani za 30 minut – model „{self.model}“ je na tento počítač nejspíš příliš "
                    "velký (nevejde se celý do grafické karty a počítá ho procesor). Zkuste menší model, např. "
                    "gemma3:4b (Nastavení → Ollama → Model), nebo zavřete jiné programy, které používají grafiku "
                    "(i kreslení Stable Diffusion). Ověřit jde příkazem  ollama ps  (sloupec PROCESSOR).") from e
            if any(k in msg for k in ("10054", "vynuceně ukončeno", "reset by peer", "RemoteDisconnected",
                                      "ukončil spojení")):
                # Ollama běží, ale během načítání modelu spadla – skoro vždy nedostatek paměti
                raise EngineError(
                    f"Ollama spojení ukončila při načítání modelu „{self.model}“ – nejčastěji se model nevešel do "
                    "paměti (gemma3:12b potřebuje asi 9 GB volné RAM nebo paměti grafiky). Zavřete jiné programy, "
                    "nebo zvolte menší model: v příkazovém řádku  ollama pull gemma3:4b  a v Nastavení → Ollama → "
                    "Model napište gemma3:4b. Ověřit jde příkazem  ollama run " + self.model + "  ."
                ) from e
            if "spojení" in msg or "odmít" in msg:  # Ollama vůbec neběží – hláška z http_request už radí, co dělat
                raise
            if "404" in msg or "not found" in msg.lower() or "nenalezen" in msg:
                raise EngineError(f"{e} Je stažený model „{self.model}“? V příkazovém řádku: ollama list  "
                                  f"(případně ollama pull {self.model})") from e
            raise
        self._add_usage(data.get("prompt_eval_count"), data.get("eval_count"))
        content = data["message"]["content"]
        if data.get("done_reason") == "repetition":
            self._loop_boost = min(LOOP_BOOST_MAX, getattr(self, "_loop_boost", 0) + 1)
            raise BadResponse(f"model „{self.model}“ se zacyklil (opakoval stejný text) – zastaveno",
                              partial=partial_json_string(content))
        if data.get("done_reason") != "length" and getattr(self, "_loop_boost", 0):
            self._loop_boost -= 1  # povedlo se – trest zase pomalu povolit
        if data.get("done_reason") == "length":
            raise BadResponse(f"odpověď modelu „{self.model}“ se usekla – narazila na limit délky (model se mohl "
                              "zacyklit a opakovat stejný text)", partial=partial_json_string(content))
        return json.loads(content)

    def _chat_stream(self, body: dict, expect: int) -> dict:
        """/api/chat se stream=True: text chodí po kouscích, průběžně se hlásí, kolik je hotovo (on_partial 0–0,99)."""
        parts: list[str] = []
        stream = http_json_lines(f"{self.url}/api/chat", dict(body, stream=True), timeout=1800, service="Ollama",
                                 cancel=self.cancel_event)
        try:
            final = self._read_stream(stream, parts, expect)
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                close()  # zavřené spojení = Ollama přestane psát (i u zacykleného modelu)
        if self.on_partial is not None:
            self.on_partial(1.0)
        final = dict(final)
        final["message"] = {"content": "".join(parts)}
        return final

    def _read_stream(self, stream, parts: list[str], expect: int) -> dict:
        got, last, final, checked = 0, 0.0, {}, 0
        for chunk in stream:
            if chunk.get("error"):
                if "repeat" in str(chunk["error"]).lower():
                    # Ollama sama zastavila zacyklený model („token repeat limit reached“) – co stihl napsat,
                    # se použije / zkusí znovu stejně jako u zacyklení, které pozná program
                    final = {"done_reason": "repetition"}
                    break
                raise EngineError(f"Ollama: {chunk['error']}")
            piece = (chunk.get("message") or {}).get("content") or ""
            parts.append(piece)
            got += len(piece)
            if got - checked >= 1000:  # zacyklený model (opakuje stejné věty) hned zastavit, ne až na limitu
                checked = got
                if repetition_start("".join(parts)) is not None:
                    final = {"done_reason": "repetition"}
                    break
            now = time.monotonic()
            if self.on_partial is not None and now - last >= 0.5:
                last = now
                self.on_partial(min(0.99, got / max(1, expect)))
            if chunk.get("done"):
                final = chunk
                break
        return final


class OpenAICompatEngine(_LLMEngine):
    """Služby s rozhraním kompatibilním s OpenAI: OpenAI, DeepSeek, Mistral, OpenRouter, Groq…"""

    name = "OpenAI-kompatibilní"
    workers = 2
    PRESETS = {
        "OpenAI": "https://api.openai.com/v1",
        "DeepSeek": "https://api.deepseek.com/v1",
        "Mistral": "https://api.mistral.ai/v1",
        "OpenRouter": "https://openrouter.ai/api/v1",
        "Groq": "https://api.groq.com/openai/v1",
    }
    # Klíče, podle kterých jde poznat službu (DeepSeek i OpenAI mají obojí „sk-…“, ty poznat nejdou).
    KEY_PREFIXES = {"sk-or-": "OpenRouter", "gsk_": "Groq"}

    @staticmethod
    def clean_key(api_key: str) -> str:
        """Klíč zkopírovaný i s okolím z ukázky na webu služby: „export OPENROUTER_API_KEY=sk-or-…“,
        „set …=“, „$env:…=“, uvozovky, „Bearer …“ → jen samotný klíč."""
        key = (api_key or "").strip()
        key = re.sub(r"^(?:export|set|\$env:)\s*", "", key, flags=re.I).strip()
        key = re.sub(r"^[A-Za-z_][A-Za-z0-9_]*\s*=\s*", "", key).strip()
        key = re.sub(r"^bearer\s+", "", key, flags=re.I).strip()
        return key.strip("\"'` ;")

    @classmethod
    def provider_for_key(cls, api_key: str) -> str | None:
        key = cls.clean_key(api_key)
        return next((n for p, n in cls.KEY_PREFIXES.items() if key.startswith(p)), None)

    def __init__(self, target_lang: str, url: str, api_key: str, model: str, notes: str = ""):
        super().__init__(target_lang, notes)
        self.key = self.clean_key(api_key)
        if self.key.endswith("...") or self.key.endswith("…") or self.key.startswith("<"):
            raise EngineError("OpenAI-kompatibilní služba: v poli Klíč je ukázka z webu služby, ne váš klíč "
                              "(končí „...“). Vytvořte si klíč (u OpenRouteru Settings → Keys → Create Key) "
                              "a do pole vložte jen ten – začíná třeba „sk-or-v1-“.")
        url = (url or "").strip().rstrip("/")
        if url.endswith("/chat/completions"):
            url = url[: -len("/chat/completions")]
        detected = self.provider_for_key(self.key)
        # Prázdná adresa nebo výchozí adresa OpenAI s klíčem jiné služby → použij adresu té služby.
        if detected and (not url or url == self.PRESETS["OpenAI"]):
            url = self.PRESETS[detected]
        self.url = url or self.PRESETS["OpenAI"]
        self.model = (model or "").strip()
        if not self.model:
            raise EngineError("OpenAI-kompatibilní služba: zadejte v Nastavení název modelu (např. deepseek-chat).")
        if not self.key and "localhost" not in self.url and "127.0.0.1" not in self.url:
            raise EngineError("OpenAI-kompatibilní služba: chybí API klíč.")
        host = urllib.parse.urlparse(self.url).hostname or ""
        self.name = next((n for n, u in self.PRESETS.items() if host and host in u), host or self.name)

    def key_hint(self) -> str:
        detected = self.provider_for_key(self.key)
        if detected and detected != self.name:
            return (f"Klíč vypadá jako klíč služby {detected}, ale posílá se na {self.name}. "
                    f"V Nastavení vyplňte Adresu API: {self.PRESETS[detected]}")
        return (f"Zkontrolujte, že klíč patří službě {self.name} ({self.url}). Klíč z jiné služby "
                "(např. OpenRouter, DeepSeek) vyžaduje i její Adresu API – viz tlačítko Návod.")

    def _complete_json(self, system, user_parts, schema, max_tokens: int | None = None, temperature=None):
        user = "".join(p.get("text", "") for p in user_parts)
        user += ("\n\nOdpověz pouze platným JSON objektem (bez dalšího textu) přesně podle tohoto JSON Schema:\n"
                 + json.dumps(schema, ensure_ascii=False))
        body = {"model": self.model, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        # Bez limitu si OpenRouter dosadí maximum modelu (např. 16 384 tokenů) a předem na ně chce kredit.
        # Odpověď (překlad) je zhruba stejně dlouhá jako vstup: 1 token ≈ 2–3 znaky češtiny + rezerva.
        body["max_tokens"] = max_tokens or min(16384, max(1024, len(user) // 2 + 1024))
        if temperature is not None:
            body["temperature"] = temperature
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        try:
            data = http_json(f"{self.url}/chat/completions", data=body, headers=headers, service=self.name,
                             timeout=900, retries=4, backoff=(10, 20, 40, 60))
        except EngineError as e:
            if "HTTP 401" in str(e):
                raise EngineError(f"{e}\n\n{self.key_hint()}") from e
            if "HTTP 402" in str(e):
                raise EngineError(
                    f"{self.name}: na účtu není dost kreditu pro model „{self.model}“ (HTTP 402).\n\n"
                    "Model je placený. Buď v Nastavení zadejte model zdarma – u OpenRouteru končí na „:free“ "
                    "(openrouter.ai/models → filtr Prompt pricing: FREE) –, nebo si dobijte kredit.") from e
            raise
        usage = data.get("usage") or {}
        self._add_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise BadResponse(f"{self.name}: odpověď byla useknuta (příliš dlouhá)",
                              partial=partial_json_string((choice.get("message") or {}).get("content") or ""))
        content = (choice.get("message") or {}).get("content") or ""
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
        return json.loads(content)


class LlamaCppEngine(OpenAICompatEngine):
    """llama.cpp v počítači: program sám stáhne a spustí llama-server s vybraným modelem (llama_local)."""

    workers = 1

    def __init__(self, target_lang: str, notes: str = "", settings: dict | None = None):
        import llama_local

        llama_local.configure(settings)
        self.ll = llama_local
        super().__init__(target_lang, llama_local.url() + "/v1", "", llama_local.model_name(), notes)
        self.name = "llama.cpp"
        self.max_chars = OllamaEngine.batch_chars(self.model.lower().replace("-", ""), "")
        self.max_items = max(8, self.max_chars // 130)
        self.on_log: Callable[[str], None] | None = None
        self.cancel_event: threading.Event | None = None

    def _log(self, text: str):
        if self.on_log:
            self.on_log(text)

    def _complete_json(self, system, user_parts, schema, max_tokens: int | None = None, temperature=None):
        import gpu_guard

        try:
            gpu_guard.acquire("ollama", self.on_log, self.cancel_event)  # kreslení a llama.cpp se do grafiky nevejdou
        except gpu_guard.Busy as e:
            raise EngineError(str(e)) from e
        try:
            gpu_guard.free_ollama("", self.on_log)  # např. Ollama píše knihu a llama.cpp kontroluje – střídat se
            try:
                self.url = self.ll.ensure_running(self._log, self.cancel_event)
            except self.ll.LlamaError as e:
                raise EngineError(str(e)) from e
            return self._ask(system, user_parts, schema, max_tokens, temperature)
        finally:
            gpu_guard.release()

    def _ask(self, system, user_parts, schema, max_tokens, temperature):
        user = "".join(p.get("text", "") for p in user_parts)
        body = {"model": self.model, "response_format": {"type": "json_object", "schema": schema},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": max_tokens or min(16384, max(1024, len(user) // 2 + 1024)),
                # llama-server opakování ve výchozím stavu netrestá (Ollama ano) – menší model se pak u dlouhé
                # kapitoly zacyklí a píše dokola stejné věty; DRY trestá jen opakované delší úseky
                "repeat_penalty": CREATIVE_SAMPLING["repeat_penalty"], "repeat_last_n": 256,
                "dry_multiplier": 0.8, "dry_base": 1.75, "dry_allowed_length": 5,
                "min_p": CREATIVE_SAMPLING["min_p"], "top_p": CREATIVE_SAMPLING["top_p"]}
        boost = getattr(self, "_loop_boost", 0)  # model se nedávno zacyklil → přísnější trest (jako u Ollamy)
        if boost:
            body.update(repeat_penalty=round(CREATIVE_SAMPLING["repeat_penalty"] + 0.03 * boost, 2),
                        dry_multiplier=round(0.8 + 0.2 * boost, 2), presence_penalty=round(0.2 * boost, 2))
        if temperature is not None:
            body["temperature"] = temperature
        url = f"{self.url}/chat/completions"
        with_schema = user + ("\n\nOdpověz pouze platným JSON objektem přesně podle tohoto JSON Schema:\n"
                              + json.dumps(schema, ensure_ascii=False))
        if getattr(self, "_no_grammar", False):
            data = http_json(url, data=self._free_body(body, with_schema), service=self.name, timeout=1800,
                             retries=1)
        else:
            try:
                data = http_json(url, data=body, service=self.name, timeout=1800, retries=2, backoff=(5, 15))
            except EngineError as e:
                if "HTTP 400" not in str(e):
                    raise
                grammar = "grammar" in str(e).lower()
                data = None
                if not grammar:  # schéma, které gramatika serveru neumí → jen „nějaký JSON“ a schéma do pokynů
                    body["response_format"] = {"type": "json_object"}
                    body["messages"][1]["content"] = with_schema
                    try:
                        data = http_json(url, data=body, service=self.name, timeout=1800, retries=1)
                    except EngineError as e2:
                        if "HTTP 400" not in str(e2):
                            raise
                if data is None:
                    # šablona modelu (např. Gemma 4) se s gramatikou llama.cpp nesnese („Unexpected empty grammar
                    # stack“) → bez gramatiky, JSON jen podle pokynů; u tohoto modelu už napořád
                    self._no_grammar = True
                    data = http_json(url, data=self._free_body(body, with_schema), service=self.name,
                                     timeout=1800, retries=1)
        usage = data.get("usage") or {}
        self._add_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            import llama_local

            ctx = int(llama_local.SETTINGS.get("ctx") or 8192)
            used = int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)
            why = (f"došel kontext ({used} z {ctx} tokenů) – v Nastavení → llama.cpp → Kontext zvolte 16 000 tokenů"
                   if used >= ctx * 0.9 else "model se nejspíš zacyklil a opakoval stejný text")
            if used < ctx * 0.9:
                self._loop_boost = min(LOOP_BOOST_MAX, boost + 1)
            raise BadResponse(f"{self.name}: odpověď byla useknuta – {why}",
                              partial=partial_json_string((choice.get("message") or {}).get("content") or ""))
        if boost:
            self._loop_boost = boost - 1  # povedlo se – trest zase pomalu povolit
        content = (choice.get("message") or {}).get("content") or ""
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)  # Qwen 3 „přemýšlí“ nahlas
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
        if getattr(self, "_no_grammar", False) and not content.startswith("{"):
            a, b = content.find("{"), content.rfind("}")  # bez gramatiky: JSON může mít před sebou text
            if a >= 0 and b > a:
                content = content[a:b + 1]
        return json.loads(content)

    @staticmethod
    def _free_body(body: dict, user_with_schema: str) -> dict:
        """Dotaz bez gramatiky (response_format): JSON podle pokynů, bez „přemýšlení“ modelu."""
        free = {k: v for k, v in body.items() if k != "response_format"}
        free["messages"] = [body["messages"][0], {"role": "user", "content": user_with_schema}]
        free["chat_template_kwargs"] = {"enable_thinking": False}
        return free


class OfflineEngine(Engine):
    """Překlad v počítači bez internetu (modely Argos Translate) – viz offline_mt.py."""

    name = "Offline (v počítači)"
    max_chars = 6000
    max_items = 40
    workers = 1  # model běží na všech jádrech procesoru sám

    def __init__(self, target_lang: str, source: str = ""):
        super().__init__(target_lang)
        import offline_mt

        self.mt = offline_mt
        self.dst = offline_mt.code_of(target_lang) or self.iso
        self.src = offline_mt.code_of(source) if source else None
        self.sources = sorted({a for a, _b in offline_mt.installed()} | {"en"})
        if not any(offline_mt.route(a, self.dst) for a in self.sources if a != self.dst):
            raise EngineError(offline_mt.missing_message("en", self.dst))
        self.translator = offline_mt.OfflineTranslator()
        self.lock = threading.Lock()

    def _source(self, texts: list[str]) -> str:
        with self.lock:  # jazyk originálu se zjistí z prvních úseků a pak drží pro celý dokument
            if not self.src:
                cands = [a for a in self.sources if a != self.dst and self.mt.route(a, self.dst)]
                found = self.mt.detect_language(" ".join(texts), cands)
                if found:
                    self.src = found
            return self.src or "en"

    def translate_batch(self, texts, markup, context):
        prepared, tag_lists = [], []
        for t in texts:
            if markup:  # vnitřní značky (tučné…) model neumí – přeloží se čistý text
                plain, tags = protect_tags(re.sub(r"\s*\n\s*", " ", t))
                plain = re.sub(r"\s*\{\{\d+\}\}\s*", " ", plain).strip()
            else:
                plain, tags = t, []
            prepared.append(plain)
            tag_lists.append(tags)
        src = self._source(prepared)
        if src == self.dst:
            return list(texts)
        try:
            result = self.translator.translate(prepared, src, self.dst)
        except RuntimeError as e:
            raise EngineError(str(e)) from e
        return [restore_tags(r, tags) if markup else r for r, tags in zip(result, tag_lists)]


ENGINE_LABELS = {
    "claude": "Claude API – placený, nejlepší kvalita",
    "deepl": "DeepL API Free – zdarma 500 000 znaků/měsíc",
    "google": "Google Překladač – zdarma, bez klíče (u velkých knih pomaleji)",
    "google_cloud": "Google Cloud Translation – zdarma 500 000 znaků/měsíc, s klíčem",
    "microsoft": "Microsoft Translator – zdarma 2 mil. znaků/měsíc",
    "microsoft_doc": "Microsoft – překlad celých dokumentů se zachováním vzhledu (DOCX, PDF, PPTX…)",
    "gemini": "Google Gemini – bezplatná úroveň s limity",
    "ollama": "Ollama – AI v počítači, offline, zdarma",
    "llamacpp": "llama.cpp – AI v počítači bez Ollamy (program stáhne sám), zdarma",
    "openai": "OpenAI-kompatibilní – OpenAI, DeepSeek, Mistral, OpenRouter, Groq…",
    "libre": "LibreTranslate – vlastní server (pro pokročilé), zdarma",
    "offline": "Offline v počítači (Argos) – zdarma, bez internetu",
}

OCR_LABELS = {
    "tesseract": "Tesseract – zdarma, offline",
    "gemini": "Google Gemini – bezplatná úroveň",
    "claude": "Claude – placený, nejlepší",
}


# =================================================== obal s dávkováním
class EngineTranslator:
    """Dávkování, paralelní běh a opakování pro libovolný Engine (stejné rozhraní jako ClaudeTranslator)."""

    def __init__(self, engine: Engine, log: Callable[[str], None] = print, cancel_event: threading.Event | None = None):
        self.engine = engine
        self.target_lang = engine.target_lang
        self.workers = engine.workers
        self.log = log
        self.cancel_event = cancel_event or threading.Event()
        if isinstance(engine, LibreTranslateEngine):
            engine.on_log = log  # spouštění serveru LibreTranslate je vidět v záznamu
            engine.cancel_event = self.cancel_event
        if isinstance(engine, (OllamaEngine, LlamaCppEngine)):
            engine.on_log = log  # Ollama napíše do záznamu, kolik modelu běží na grafické kartě
            engine.cancel_event = self.cancel_event  # Zastavit přeruší i rozpracovanou dávku
        self.chars = 0
        self._lock = threading.Lock()
        # náhradní překladače, když služba omezí požadavky (HTTP 429) i po čekání: [(název, továrna)]
        self.fallbacks: list = []
        self.switched = False

    def _switch_engine(self, failed: Engine, err: Exception) -> bool:
        """Služba omezila požadavky (např. vyčerpaný denní limit Gemini) → zbytek přeloží náhradní překladač."""
        with self._lock:
            if self.engine is not failed:  # jiné vlákno už přepnulo
                return True
            while self.fallbacks:
                name, factory = self.fallbacks.pop(0)
                if name == failed.name:
                    continue
                try:
                    eng = factory()
                except EngineError:
                    continue
                self.log(f"⚠ {err}")
                self.log(f"↪ Zbytek překládám přes {eng.name}" + (" – vlastní pokyny a slovníček u něj neplatí"
                                                                   if isinstance(failed, _LLMEngine) else "") + ".")
                self.engine = eng
                self.switched = True
                return True
        return False

    def _batches(self, texts: list[str]) -> list[list[int]]:
        out, cur, size = [], [], 0
        for i, t in enumerate(texts):
            if cur and (size + len(t) > self.engine.max_chars or len(cur) >= self.engine.max_items):
                out.append(cur)
                cur, size = [], 0
            cur.append(i)
            size += len(t)
        if cur:
            out.append(cur)
        return out

    def _run(self, texts, markup, context) -> list[str]:
        if self.cancel_event.is_set():
            from claude_client import Cancelled
            raise Cancelled()
        engine = self.engine
        try:
            out = engine.translate_batch(texts, markup, context)
            with self._lock:
                self.chars += sum(len(t) for t in texts)
            return out
        except BadResponse as e:
            if len(texts) > 1:
                mid = len(texts) // 2
                return self._run(texts[:mid], markup, context) + self._run(texts[mid:], markup, context)
            self.log(f"  ! Úsek se nepodařilo přeložit ({e}), ponechán originál: {texts[0][:60]!r}")
            return texts
        except RateLimited as e:
            if self._switch_engine(engine, e):
                return self._run(texts, markup, context)
            raise

    def translate_segments(self, segments, markup, progress=None, context=""):
        result = list(segments)
        todo = [i for i, s in enumerate(segments) if s.strip()]
        if not todo:
            return result
        sub = [segments[i] for i in todo]
        self.log(f"Překládám {len(sub)} úseků přes {self.engine.name} ({sum(len(s) for s in sub):,} znaků)".replace(
            ",", " "))
        batches = self._batches(sub)
        done = 0
        # Ollama (jedna dávka naráz) hlásí průběh i uvnitř dávky – ukazatel se hýbe, ne jen po celých dávkách
        live = progress is not None and self.workers == 1 and isinstance(self.engine, _LLMEngine)
        if live:
            self.engine.on_partial = lambda f: progress(min(1.0, (done + f) / len(batches)))
        try:
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                for batch, out in pool.map(lambda b: (b, self._run([sub[i] for i in b], markup, context)), batches):
                    for local_i, t in zip(batch, out):
                        result[todo[local_i]] = t
                    done += 1
                    if progress:
                        progress(done / len(batches))
        finally:
            if live:
                self.engine.on_partial = None
        return result

    def cost_summary(self) -> str:
        s = f"{self.engine.name}: přeloženo {self.chars:,} znaků (zdarma v rámci limitu služby)".replace(",", " ")
        extra = self.engine.usage_info()
        return f"{s}\n{extra}" if extra else s


# ========================================================== Tesseract
def find_tesseract(custom: str | None = None) -> str | None:
    cands = [custom] if custom else []
    cands.append(shutil.which("tesseract"))
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            cands.append(os.path.join(base, "Tesseract-OCR", "tesseract.exe"))
    from components import bundled_exe

    cands.append(bundled_exe("Tesseract-OCR", "tesseract"))  # přibalený k programu
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def text_to_paragraphs(text: str) -> list[str]:
    """Spojí řádky z OCR / PDF do odstavců (a slova rozdělená spojovníkem)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x0c", "\n\n")
    paragraphs: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        longest = max(len(ln) for ln in lines)
        cur = lines[0]
        for prev, ln in zip(lines, lines[1:]):
            ends_sentence = re.search(r"[.!?…:\"”»]$", prev) is not None
            short = len(prev) < 0.7 * longest
            if ends_sentence and short:
                paragraphs.append(cur)
                cur = ln
            elif cur.endswith("-") and ln[:1].islower():
                cur = cur[:-1] + ln
            else:
                cur = f"{cur} {ln}"
        paragraphs.append(cur)
    return paragraphs


class TesseractOCR:
    workers = 2

    def __init__(self, lang: str = "eng", exe: str | None = None, log: Callable[[str], None] = print):
        self.exe = find_tesseract(exe)
        if not self.exe:
            raise EngineError(
                "Tesseract nebyl nalezen. Nainstalujte ho v programu: Nastavení → Součásti → Nainstalovat Tesseract "
                "(nebo ručně z https://github.com/UB-Mannheim/tesseract/releases)."
            )
        self.lang = (lang or "eng").strip().replace(",", "+").replace(" ", "")
        self.log = log
        self._tessdata: str | None = None
        self._prepared = False
        self._lock = threading.Lock()

    def _prepare(self):
        """Chybějící jazyky stáhne do složky programu (jen jednou)."""
        with self._lock:
            if self._prepared:
                return
            from components import ensure_ocr_languages

            folder = ensure_ocr_languages(self.lang.split("+"), self.exe, self.log)
            self._tessdata = str(folder) if folder else None
            self._prepared = True

    def _ocr_png(self, png_path: str) -> str:
        self._prepare()
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        cmd = [self.exe, png_path, "stdout", "-l", self.lang, "--psm", "3"]
        if self._tessdata:
            cmd += ["--tessdata-dir", self._tessdata]
        proc = subprocess.run(cmd, capture_output=True, creationflags=flags)
        err = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0:
            if "Failed loading language" in err or "Error opening data file" in err:
                raise EngineError(f"Tesseract nemá jazyk „{self.lang}“. Stáhněte ho v Nastavení → Součásti.")
            raise EngineError(f"Tesseract selhal: {err[-500:]}")
        return proc.stdout.decode("utf-8", errors="replace")

    def _ocr_image(self, img) -> str:
        with tempfile.TemporaryDirectory(prefix="prekladac_ocr_") as tmp:
            p = os.path.join(tmp, "page.png")
            img.save(p)
            return self._ocr_png(p)

    def image_blocks(self, path: str, translate: bool = False) -> list[dict]:
        from PIL import Image, ImageOps

        img = ImageOps.exif_transpose(Image.open(path))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        return [{"style": "paragraph", "text": p} for p in text_to_paragraphs(self._ocr_image(img))]

    def pdf_blocks(self, pdf_bytes: bytes, translate: bool = False) -> list[dict]:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(pdf_bytes)
        blocks: list[dict] = []
        try:
            for i in range(len(pdf)):
                page = pdf[i]
                text = page.get_textpage().get_text_range()
                if len(text.strip()) < 30:  # stránka bez textové vrstvy → sken → OCR
                    text = self._ocr_image(page.render(scale=300 / 72).to_pil())
                blocks.extend({"style": "paragraph", "text": p} for p in text_to_paragraphs(text))
        finally:
            pdf.close()
        return blocks

    def cost_summary(self) -> str:
        return ""


# ============================================================ pipeline
class Pipeline:
    """Spojí OCR (Tesseract/Gemini/Claude) s libovolným překladačem."""

    def __init__(self, segs, ocr, target_lang: str, document_translator=None):
        self.segs = segs  # může být None, když se jen přepisuje text bez překladu
        self.ocr = ocr
        self.document_translator = document_translator  # celé soubory (Microsoft), jinak None
        self.target_lang = target_lang
        self.workers = getattr(ocr, "workers", 2) if ocr is not None else getattr(segs, "workers", 2)

    def translate_segments(self, segments, markup, progress=None, context=""):
        if self.segs is None:
            raise EngineError("Není nastaven překladač.")
        return self.segs.translate_segments(segments, markup, progress=progress, context=context)

    def _need_ocr(self):
        if self.ocr is None:
            raise EngineError("Není nastaveno OCR pro obrázky a skeny.")
        return self.ocr

    def _translate_blocks(self, blocks: list[dict]) -> list[dict]:
        pieces, where = [], []
        for bi, b in enumerate(blocks):
            if not b["text"].strip():
                continue  # obrázek bez popisku
            cells = b["text"].split(" | ") if b["style"] == "table_row" else [b["text"]]
            for ci, c in enumerate(cells):
                pieces.append(c)
                where.append((bi, ci, len(cells)))
        out = self.translate_segments(pieces, markup=False)
        rows: dict[int, list[str]] = {}
        for (bi, ci, n), t in zip(where, out):
            rows.setdefault(bi, [""] * n)[ci] = t
        return [dict(b, text=" | ".join(rows.get(bi, [b["text"]]))) for bi, b in enumerate(blocks)]

    def image_blocks(self, path: str, translate: bool) -> list[dict]:
        blocks = self._need_ocr().image_blocks(path, False)
        return self._translate_blocks(blocks) if translate else blocks

    def pdf_blocks(self, pdf_bytes: bytes, translate: bool) -> list[dict]:
        blocks = self._need_ocr().pdf_blocks(pdf_bytes, False)
        return self._translate_blocks(blocks) if translate else blocks

    def cost_summary(self) -> str:
        parts = []
        for obj in (self.document_translator, self.segs, self.ocr):
            if obj is not None and hasattr(obj, "cost_summary"):
                s = obj.cost_summary()
                if s and s not in parts:
                    parts.append(s)
        return "\n".join(parts)
