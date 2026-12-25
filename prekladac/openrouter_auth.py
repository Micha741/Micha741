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
import threading
import urllib.parse

from free_engines import EngineError, http_json

AUTH_URL = "https://openrouter.ai/auth"
KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
MODELS_URL = "https://openrouter.ai/api/v1/models"
API_URL = "https://openrouter.ai/api/v1"
PORTS = (3000, 3001, 3002)  # OpenRouter povoluje návrat na localhost; 3000 je jeho výchozí příklad
LOGIN_TIMEOUT = 300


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


def start_callback_server() -> http.server.HTTPServer:
    """Server na localhostu pro návrat z OpenRouteru (první volný port z PORTS)."""
    last = None
    for port in PORTS:
        try:
            srv = http.server.HTTPServer(("127.0.0.1", port), _Handler)
        except OSError as e:
            last = e
            continue
        srv.result = None  # type: ignore[attr-defined]
        srv.error = ""  # type: ignore[attr-defined]
        srv.done = threading.Event()  # type: ignore[attr-defined]
        srv.timeout = 0.5
        return srv
    raise EngineError(f"OpenRouter: nepodařilo se otevřít místní port pro přihlášení ({last}). "
                      "Zavřete program, který používá port 3000, nebo vložte klíč ručně.")


def wait_for_code(srv, cancel: threading.Event | None = None, timeout: float = LOGIN_TIMEOUT) -> str:
    import time

    end = time.monotonic() + timeout
    try:
        while not srv.done.is_set():
            if cancel is not None and cancel.is_set():
                raise EngineError("OpenRouter: přihlášení zrušeno.")
            if time.monotonic() > end:
                raise EngineError("OpenRouter: přihlášení vypršelo (5 minut) – zkuste to znovu.")
            srv.handle_request()
    finally:
        srv.server_close()
    if not srv.result:
        raise EngineError("OpenRouter: přístup nebyl povolen" + (f" ({srv.error})." if srv.error else "."))
    return srv.result


def exchange_code(code: str, verifier: str) -> str:
    """Kód z přesměrování → API klíč."""
    r = http_json(KEYS_URL, data={"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
                  method="POST", timeout=60, retries=2, service="OpenRouter")
    key = (r or {}).get("key") or ""
    if not key:
        raise EngineError("OpenRouter: místo klíče přišla neočekávaná odpověď – zkuste se přihlásit znovu.")
    return key


def login(open_browser, cancel: threading.Event | None = None, log=None) -> str:
    """Celé přihlášení: open_browser(url) otevře prohlížeč. Vrátí API klíč."""
    verifier, challenge = pkce_pair()
    srv = start_callback_server()
    callback = f"http://localhost:{srv.server_address[1]}/"
    open_browser(auth_url(callback, challenge))
    if log:
        log("🌐 V prohlížeči se přihlaste k OpenRouteru a klikněte na Authorize / Povolit…")
    code = wait_for_code(srv, cancel)
    if log:
        log("… přihlášení potvrzeno, získávám klíč")
    return exchange_code(code, verifier)


def _is_free(m: dict) -> bool:
    if str(m.get("id", "")).endswith(":free"):
        return True
    p = m.get("pricing") or {}
    try:
        return float(p.get("prompt", 1)) == 0 and float(p.get("completion", 1)) == 0
    except (TypeError, ValueError):
        return False


def free_models(models: list[dict] | None = None) -> list[tuple[str, str]]:
    """Modely zdarma (id, popis) – textové, seřazené podle velikosti kontextu. models = data z /models (testy)."""
    if models is None:
        models = (http_json(MODELS_URL, timeout=60, retries=2, service="OpenRouter") or {}).get("data") or []
    out = []
    for m in models:
        mid = str(m.get("id") or "")
        if not mid or not _is_free(m):
            continue
        mods = (m.get("architecture") or {}).get("output_modalities") or ["text"]
        if "text" not in mods:
            continue
        ctx = int(m.get("context_length") or 0)
        name = str(m.get("name") or mid)
        out.append((ctx, mid, f"{name} – {ctx // 1000} tis. kontextu" if ctx else name))
    out.sort(key=lambda t: (-t[0], t[1]))
    return [(mid, text) for _ctx, mid, text in out]
