"""🔑 Přihlášení k OpenRouteru (OAuth PKCE) a seznam modelů zdarma.

Postup podle dokumentace OpenRouteru: prohlížeč otevře openrouter.ai/auth s výzvou (code_challenge), uživatel
se přihlásí a povolí přístup, OpenRouter přesměruje na http://localhost:3000/?code=… – tam čeká malý server
programu. Kód se pak vymění za API klíč (POST /api/v1/auth/keys s code_verifier). Heslo program nevidí, klíč
se uloží šifrovaně jako ostatní klíče."""
from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import selectors
import socket
import threading
import urllib.parse

from free_engines import EngineError, http_json

AUTH_URL = "https://openrouter.ai/auth"
KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
MODELS_URL = "https://openrouter.ai/api/v1/models"
API_URL = "https://openrouter.ai/api/v1"
PORTS = (3000, 3001, 3002)  # OpenRouter povoluje návrat na localhost; 3000 je jeho výchozí příklad
LOGIN_TIMEOUT = 900  # 15 min – na stránce OpenRouteru se někdy musí ještě něco nastavit (štítek klíče…)


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, code_challenge S256)."""
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii")
    return verifier, challenge.rstrip("=")


def auth_url(callback: str, challenge: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode(
        {"callback_url": callback, "code_challenge": challenge, "code_challenge_method": "S256"})


PAGE = ("<!doctype html><meta charset=utf-8><title>Překladač</title>"
        "<body style='font-family:sans-serif;text-align:center;margin-top:15%'>"
        "<h2>{}</h2><p>{}</p></body>")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        code = (q.get("code") or [""])[0]
        if not code and not q.get("error"):
            self.send_response(404)
            self.end_headers()
            return
        self.server.result = code or None  # type: ignore[attr-defined]
        self.server.error = (q.get("error") or [""])[0]  # type: ignore[attr-defined]
        ok = bool(code)
        body = PAGE.format("✓ Přihlášeno" if ok else "✗ Přihlášení se nepovedlo",
                           "Můžete zavřít tuto stránku a vrátit se do Překladače." if ok
                           else "Zkuste to v Překladači znovu.").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.server.done.set()  # type: ignore[attr-defined]

    def log_message(self, *a):  # bez výpisu do konzole
        pass


class _V6Server(http.server.HTTPServer):
    address_family = socket.AF_INET6


class CallbackServers:
    """Návrat z OpenRouteru na http://localhost:PORT – prohlížeč ve Windows zkouší „localhost“ často nejdřív
    jako IPv6 (::1), proto se poslouchá na obou adresách (jen v tomto počítači, ne v síti)."""

    def __init__(self, servers: list):
        self.servers = servers
        self.port = servers[0].server_address[1]
        self.done = threading.Event()
        self.result: str | None = None
        self.error = ""
        for srv in servers:
            srv.result, srv.error, srv.done = None, "", self.done

    def collect(self):
        for srv in self.servers:
            if srv.result or srv.error:
                self.result, self.error = srv.result, srv.error

    def close(self):
        for srv in self.servers:
            try:
                srv.server_close()
            except OSError:
                pass


def start_callback_server() -> CallbackServers:
    """Server na localhostu pro návrat z OpenRouteru (první volný port z PORTS, IPv4 i IPv6)."""
    last = None
    for port in PORTS:
        try:
            v4 = http.server.HTTPServer(("127.0.0.1", port), _Handler)
        except OSError as e:
            last = e
            continue
        servers = [v4]
        try:
            servers.append(_V6Server(("::1", port), _Handler))
        except OSError:
            pass  # počítač bez IPv6 – stačí IPv4
        return CallbackServers(servers)
    raise EngineError(f"OpenRouter: nepodařilo se otevřít místní port pro přihlášení ({last}). "
                      "Zavřete program, který používá port 3000, nebo vložte klíč ručně.")


def wait_for_code(cb: CallbackServers, cancel: threading.Event | None = None,
                  timeout: float = LOGIN_TIMEOUT) -> str:
    import time

    end = time.monotonic() + timeout
    sel = selectors.DefaultSelector()
    for srv in cb.servers:
        sel.register(srv.socket, selectors.EVENT_READ, srv)
    try:
        while not cb.done.is_set():
            if cancel is not None and cancel.is_set():
                raise EngineError("OpenRouter: přihlášení zrušeno.")
            if time.monotonic() > end:
                raise EngineError("OpenRouter: přihlášení vypršelo (15 minut) – zkuste to znovu.")
            for key, _ev in sel.select(0.5):
                key.data._handle_request_noblock()
    finally:
        sel.close()
        cb.close()
    cb.collect()
    if not cb.result:
        raise EngineError("OpenRouter: přístup nebyl povolen" + (f" ({cb.error})." if cb.error else "."))
    return cb.result


def code_from_text(text: str) -> str:
    """Kód z vložené adresy „http://localhost:3000/?code=…“ (nebo jen samotný kód)."""
    text = (text or "").strip()
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(text).query)
    if q.get("code"):
        return q["code"][0].strip()
    return text if text and "/" not in text and " " not in text and len(text) >= 8 else ""


def exchange_code(code: str, verifier: str) -> str:
    """Kód z přesměrování → API klíč."""
    r = http_json(KEYS_URL, data={"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
                  method="POST", timeout=60, retries=2, service="OpenRouter")
    key = (r or {}).get("key") or ""
    if not key:
        raise EngineError("OpenRouter: místo klíče přišla neočekávaná odpověď – zkuste se přihlásit znovu.")
    return key


_pending_verifier: str | None = None  # pro ruční vložení adresy, když se prohlížeč do programu nedovolá


def login(open_browser, cancel: threading.Event | None = None, log=None) -> str:
    """Celé přihlášení: open_browser(url) otevře prohlížeč. Vrátí API klíč."""
    global _pending_verifier
    verifier, challenge = pkce_pair()
    _pending_verifier = verifier
    cb = start_callback_server()
    callback = f"http://localhost:{cb.port}/"
    open_browser(auth_url(callback, challenge))
    if log:
        log("🌐 V prohlížeči se přihlaste k OpenRouteru a klikněte na Authorize / Povolit…")
    code = wait_for_code(cb, cancel)
    if log:
        log("… přihlášení potvrzeno, získávám klíč")
    return exchange_code(code, verifier)


def finish_manually(text: str) -> str:
    """Prohlížeč ukázal „localhost odmítl připojení“: adresu z něj (s ?code=…) vymění za klíč."""
    code = code_from_text(text)
    if not code:
        raise EngineError("OpenRouter: v textu není kód – zkopírujte celou adresu z prohlížeče "
                          "(začíná http://localhost:3000/?code=).")
    if not _pending_verifier:
        raise EngineError("OpenRouter: nejdřív klikněte na 🔑 Přihlásit k OpenRouteru (kód patří k přihlášení "
                          "zahájenému v tomto spuštění programu).")
    return exchange_code(code, _pending_verifier)


def _is_free(m: dict) -> bool:
    if str(m.get("id", "")).endswith(":free"):
        return True
    p = m.get("pricing") or {}
    try:
        return float(p.get("prompt", 1)) == 0 and float(p.get("completion", 1)) == 0
    except (TypeError, ValueError):
        return False


# modely, které umějí dobře česky / překládat – nahoru nabídky (ostatní podle velikosti kontextu)
GOOD = ("deepseek", "gemma", "llama", "qwen", "mistral", "gpt-oss", "glm", "kimi", "nemotron")
NOT_TEXT = ("lyria", "image", "tts", "audio", "embed", "guard", "moderation", "whisper", "veo", "imagen")


def free_models(models: list[dict] | None = None) -> list[tuple[str, str]]:
    """Textové modely zdarma (id, popis) – známé dobré rodiny nahoře. models = data z /models (testy)."""
    if models is None:
        models = (http_json(MODELS_URL, timeout=60, retries=2, service="OpenRouter") or {}).get("data") or []
    out = []
    for m in models:
        mid = str(m.get("id") or "")
        low = mid.lower()
        if not mid or not _is_free(m) or any(w in low for w in NOT_TEXT):
            continue
        arch = m.get("architecture") or {}
        outs = arch.get("output_modalities") or ["text"]
        if list(outs) != ["text"] or "text" not in (arch.get("input_modalities") or ["text"]):
            continue  # hudba, obrázky, řeč – na překlad nejdou
        ctx = int(m.get("context_length") or 0)
        name = str(m.get("name") or mid)
        text = f"{name} – {ctx // 1000} tis. kontextu" if ctx else name
        if low.startswith("openrouter/"):  # Free Models Router: sám vybere model zdarma, který je právě dostupný
            rank, text = 0, f"{name} – sám vybere dostupný model zdarma (nejjistější)"
        else:
            rank = 1 if any(g in low for g in GOOD) else 2
        out.append((rank, -ctx, mid, text))
    out.sort()
    return [(mid, text) for _r, _c, mid, text in out]
