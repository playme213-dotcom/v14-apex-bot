"""HTTPS-only, fail-closed Gate follower credential enrollment.

This service accepts credentials only for an approved Telegram user.
It validates the key's own Gate permission record and available futures margin
before writing anything to the AES-GCM vault. It does not place orders.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from live.follower_vault import FollowerVault

API_PREFIX = "/api/v4"
GATE_HOST = "https://api.gateio.ws"
MAX_BODY = 16 * 1024
TOKEN_TTL_SECONDS = 15 * 60
_ENROLL_LOCK = threading.Lock()


class EnrollmentError(Exception):
    """Safe, user-displayable failure; never include submitted credentials."""


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def issue_enrollment_link(telegram_id: str, public_url: str,
                          token_path: str | Path | None = None,
                          now: float | None = None) -> str:
    """Issue a short-lived one-use token; caller must already authorize user."""
    telegram_id = str(telegram_id).strip()
    if not telegram_id.isdigit():
        raise ValueError("Telegram ID must be numeric")
    if not public_url.startswith("https://"):
        raise ValueError("Enrollment URL must use HTTPS")
    path = Path(token_path or os.getenv(
        "FOLLOWER_ENROLLMENT_TOKEN_FILE", "follower_enrollment_tokens.json"))
    tokens = _read_json(path, {})
    token = secrets.token_urlsafe(32)
    tokens[hashlib.sha256(token.encode()).hexdigest()] = {
        "telegram_id": telegram_id,
        "expires": (time.time() if now is None else now) + TOKEN_TTL_SECONDS,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(tokens, separators=(",", ":")), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    os.chmod(path, 0o600)
    return public_url.rstrip("/") + "/setup#token=" + token


def enrollment_identity(token: str,
                       token_path: str | Path | None = None) -> str:
    """Resolve the Telegram ID bound to a valid enrollment token."""
    path = Path(token_path or os.getenv(
        "FOLLOWER_ENROLLMENT_TOKEN_FILE", "follower_enrollment_tokens.json"))
    records = _read_json(path, {})
    grant = records.get(hashlib.sha256(str(token).encode()).hexdigest())
    if (not isinstance(grant, dict) or not str(grant.get("telegram_id", "")).isdigit()
            or float(grant.get("expires", 0)) < time.time()):
        raise EnrollmentError("This setup link is invalid or expired. Request a new link from the bot administrator.")
    return str(grant["telegram_id"])


def _gate_request(api_key: str, api_secret: str, path: str,
                  opener=urllib.request.urlopen) -> object:
    timestamp = str(int(time.time()))
    body_hash = hashlib.sha512(b"").hexdigest()
    sign_string = f"GET\n{API_PREFIX}{path}\n\n{body_hash}\n{timestamp}"
    signature = hmac.new(api_secret.encode(), sign_string.encode(),
                         hashlib.sha512).hexdigest()
    request = urllib.request.Request(
        GATE_HOST + API_PREFIX + path,
        headers={"KEY": api_key, "Timestamp": timestamp,
                 "SIGN": signature, "Accept": "application/json"})
    try:
        with opener(request, timeout=8) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise EnrollmentError("Gate could not verify this API key. Check it and try again.") from exc


def validate_gate_credentials(api_key: str, api_secret: str,
                              minimum_margin: float | None = None,
                              request: Callable[..., object] = _gate_request) -> float:
    """Require identifiable futures-only permissions and adequate USDT margin."""
    if not api_key.strip() or not api_secret.strip():
        raise EnrollmentError("Enter both the API key and secret.")
    keys = request(api_key, api_secret, "/account/main_keys")
    if not isinstance(keys, list):
        raise EnrollmentError("Gate did not return verifiable API-key permissions; key rejected.")
    prefix = api_key[:12]
    matches = [row for row in keys if isinstance(row, dict)
               and str(row.get("key", "")).startswith(prefix)]
    if len(matches) != 1:
        raise EnrollmentError("Could not verify this key's permissions. Revoke it and create a dedicated futures-only key.")
    row = matches[0]
    permissions = row.get("perms")
    if not isinstance(permissions, list):
        raise EnrollmentError("Gate permissions are unavailable; key rejected for safety.")
    names = {str(item.get("name", "")).lower(): bool(item.get("read_only"))
             for item in permissions if isinstance(item, dict)}
    if "futures" not in names or names["futures"]:
        raise EnrollmentError("This key needs read-write futures permission. Revoke it and create a dedicated futures key.")
    forbidden = {"withdrawal", "withdrawals", "wallet", "spot", "margin"}
    enabled_forbidden = forbidden.intersection(names)
    if enabled_forbidden:
        raise EnrollmentError("This key has wallet, transfer, or withdrawal access. Revoke it immediately and create a futures-only key with withdrawals disabled.")

    account = request(api_key, api_secret, "/futures/usdt/accounts")
    if not isinstance(account, dict):
        raise EnrollmentError("Could not verify the USDT futures account balance; key rejected.")
    try:
        available = float(account.get("available", account.get("available_balance")))
    except (TypeError, ValueError):
        raise EnrollmentError("Gate did not return an available futures margin value; key rejected.")
    floor = (float(minimum_margin) if minimum_margin is not None else
             float(os.getenv("FOLLOWER_MIN_MARGIN_USDT", "0")))
    if floor <= 0:
        raise EnrollmentError("The operator has not configured the required minimum futures margin. Contact the administrator.")
    if available <= 0 or available < floor:
        raise EnrollmentError(f"Insufficient available futures margin. Available: {available:.4f} USDT; required minimum: {floor:.4f} USDT.")
    return available


def fetch_futures_margin(api_key: str, api_secret: str,
                         request: Callable[..., object] = _gate_request) -> dict[str, float]:
    """Read safe USDT futures margin fields for the admin copier monitor."""
    account = request(api_key, api_secret, "/futures/usdt/accounts")
    if not isinstance(account, dict):
        raise EnrollmentError("Gate did not return futures account margin data.")
    result = {}
    for source, target in (("available", "available"),
                           ("unrealised_pnl", "unrealized_pnl"),
                           ("order_margin", "order_margin")):
        try:
            value = float(account.get(source, 0) or 0)
        except (TypeError, ValueError) as exc:
            raise EnrollmentError("Gate returned malformed futures margin data.") from exc
        if not math.isfinite(value):
            raise EnrollmentError("Gate returned malformed futures margin data.")
        result[target] = value
    if "available" not in account:
        raise EnrollmentError("Gate did not return available futures margin.")
    return result


def _enroll_once(telegram_id: str, token: str, api_key: str, api_secret: str,
                 registry_path: str | Path | None,
                 token_path: str | Path | None,
                 vault: FollowerVault | None,
                 validator: Callable[..., float]) -> float:
    """Consume token, enforce approval, validate, then encrypt and save."""
    registry_file = Path(registry_path or os.getenv(
        "TELEGRAM_USER_REGISTRY_FILE", "telegram_user_registry.json"))
    tokens_file = Path(token_path or os.getenv(
        "FOLLOWER_ENROLLMENT_TOKEN_FILE", "follower_enrollment_tokens.json"))
    registry = _read_json(registry_file, {})
    record = registry.get(str(telegram_id)) if isinstance(registry, dict) else None
    if not isinstance(record, dict) or record.get("status") != "approved":
        raise EnrollmentError("Register with the Telegram bot before setting up credentials.")
    try:
        copier_limit = min(5, max(1, int(os.getenv("TELEGRAM_MAX_COPIER_SLOTS", "5"))))
    except (TypeError, ValueError):
        copier_limit = 5
    seated = sum(1 for row in registry.values()
                 if isinstance(row, dict) and row.get("status") == "approved"
                 and row.get("slot") is not None)
    if seated > copier_limit:
        raise EnrollmentError("Copier capacity is exceeded. Contact the administrator before setting up credentials.")
    tokens = _read_json(tokens_file, {})
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    grant = tokens.get(token_hash)
    if not isinstance(grant, dict) or grant.get("telegram_id") != str(telegram_id):
        raise EnrollmentError("This setup link is invalid or already used. Request a new link from the bot administrator.")
    if float(grant.get("expires", 0)) < time.time():
        del tokens[token_hash]
        tokens_file.write_text(json.dumps(tokens), encoding="utf-8")
        raise EnrollmentError("This setup link expired. Request a new one from the bot administrator.")

    # Validate while token is still valid, but never persist plaintext. Consume
    # the one-time token before vault write so an error cannot permit replay.
    margin = validator(api_key, api_secret)
    del tokens[token_hash]
    temporary = tokens_file.with_name(tokens_file.name + ".tmp")
    temporary.write_text(json.dumps(tokens, separators=(",", ":")), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, tokens_file)
    (vault or FollowerVault()).put(str(telegram_id), api_key, api_secret)
    return margin


def enroll(telegram_id: str, token: str, api_key: str, api_secret: str,
           registry_path: str | Path | None = None,
           token_path: str | Path | None = None,
           vault: FollowerVault | None = None,
           validator: Callable[..., float] = validate_gate_credentials) -> float:
    """Serialize submissions so one enrollment token cannot be replayed in parallel."""
    with _ENROLL_LOCK:
        return _enroll_once(telegram_id, token, api_key, api_secret,
                            registry_path, token_path, vault, validator)


HTML = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Secure copier setup</title><style>*{box-sizing:border-box}body{margin:0;padding:28px 16px;background:#f2f5fa;color:#172033;font:16px/1.5 system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}main{width:min(100%,620px);margin:5vh auto;padding:28px;background:#fff;border:1px solid #cbd5e1;border-radius:14px;box-shadow:0 8px 28px #17203312}h1{margin:0 0 12px;font-size:25px}h2{margin:0 0 8px;font-size:18px}p{color:#475569}.guide{margin:20px 0;padding:16px 18px;border:1px solid #b9c7d8;border-left:4px solid #2563eb;border-radius:8px;background:#f8fafc}.guide ol{margin:8px 0 0;padding-left:22px}.guide li{margin:8px 0}label{display:block;margin:18px 0 6px;font-weight:600}input{display:block;width:100%;min-height:46px;margin-top:6px;padding:10px 12px;border:1px solid #8794a6;border-radius:7px;background:#fff;color:#172033;font:inherit;outline:none}input:focus{border-color:#2563eb;box-shadow:0 0 0 3px #2563eb24}input[readonly]{background:#f1f5f9;color:#475569}button{width:100%;min-height:46px;margin-top:22px;border:1px solid #1d4ed8;border-radius:7px;background:#2563eb;color:white;font:600 16px system-ui;cursor:pointer}button:disabled{border-color:#94a3b8;background:#94a3b8;cursor:not-allowed}#result{min-height:24px;margin-bottom:0}</style></head><body><main><h1>Secure copier setup</h1><p>Before entering credentials, create a dedicated Gate APIv4 key with the permissions below. Credentials are sent only over HTTPS, checked, and saved encrypted.</p><section class=guide><h2>Gate API key creation guide</h2><ol><li>Sign in to Gate.com. Open your profile menu → <b>API Management</b> (or APIv4 Keys) → create an APIv4 key.</li><li>Name it for this copier bot. Choose <b>Futures / Perpetual contract: Read-Write</b>.</li><li>Set <b>Spot, Margin, Wallet, and Withdrawal to Disabled</b>. Do not enable wallet transfers or withdrawals.</li><li>Enable the IP allowlist and add the bot server IP: <b>45.76.202.148</b>.</li><li>Finish Gate’s security verification, then enter the API key and secret below. Never send them in Telegram or to another person.</li></ol><p>If any permission is wrong, revoke the key in Gate and create a new one before continuing.</p></section><label>Telegram ID <input id=uid readonly autocomplete=off></label><label>Gate API key <input id=key autocomplete=off></label><label>Gate API secret <input id=secret type=password autocomplete=new-password></label><button id=submit disabled>Validate and save</button><p id=result role=status>Checking secure setup link…</p></main><script>const token=new URLSearchParams(location.hash.slice(1)).get('token')||'';history.replaceState(null,'',location.pathname);const result=document.querySelector('#result');(async()=>{try{const r=await fetch('/identity',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});const d=await r.json();if(!r.ok)throw Error();document.querySelector('#uid').value=d.telegram_id;document.querySelector('#submit').disabled=false;result.textContent='Telegram account verified. Enter your Gate credentials below.'}catch(e){result.textContent='This setup link is invalid or expired. Request a new one from the bot administrator.'}})();document.querySelector('#submit').onclick=async()=>{result.textContent='Validating…';try{const r=await fetch('/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token,telegram_id:document.querySelector('#uid').value,key:document.querySelector('#key').value,secret:document.querySelector('#secret').value})});const d=await r.json();result.textContent=d.message;document.querySelector('#key').value='';document.querySelector('#secret').value=''}catch(e){result.textContent='Could not reach secure setup. Try again later.'}};</script></body></html>"""


def build_handler(origin: str, enroll_fn: Callable = enroll):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FollowerSetup"
        sys_version = ""

        def log_message(self, fmt, *args):
            # Never write request bodies, query strings, or headers to logs.
            return

        def _headers(self, status: int, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("Strict-Transport-Security", "max-age=31536000")

        def do_GET(self):
            if self.path.split("?", 1)[0] == "/drive-configure":
                self._headers(200, "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Use the local V14Apex Google Drive authorization helper to finish setup.\n")
                return
            if self.path.split("?", 1)[0] != "/setup":
                self._headers(404, "text/plain; charset=utf-8")
                self.end_headers()
                return
            self._headers(200, "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML.encode())

        def do_POST(self):
            if self.path == "/identity":
                if self.headers.get("Origin") != origin:
                    self._reply(403, {"message": "Request rejected."})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > MAX_BODY:
                        raise ValueError
                    payload = json.loads(self.rfile.read(length))
                    telegram_id = enrollment_identity(str(payload.get("token", "")))
                except Exception:
                    self._reply(400, {"message": "Setup link is invalid or expired."})
                    return
                self._reply(200, {"telegram_id": telegram_id})
                return
            if self.path == "/drive-configure":
                if self.headers.get("Origin") != origin:
                    self._reply(403, {"message": "Request rejected."})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length <= 0 or length > MAX_BODY:
                    self._reply(413, {"message": "Request too large."})
                    return
                try:
                    from live.google_drive_backup import configure_from_setup
                    payload = json.loads(self.rfile.read(length))
                    config = {key: str(payload.get(key, "")) for key in
                              ("client_id", "client_secret", "refresh_token", "backup_key")}
                    configure_from_setup(str(payload.get("token", "")), config)
                except Exception:
                    self._reply(400, {"message": "Drive setup failed safely. Request a new setup link and retry."})
                    return
                self._reply(200, {"message": "Google Drive connected. The authorization details were encrypted on the server."})
                return
            if self.path != "/submit" or self.headers.get("Origin") != origin:
                self._reply(403, {"message": "Request rejected."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_BODY:
                self._reply(413, {"message": "Request too large."})
                return
            try:
                payload = json.loads(self.rfile.read(length))
                uid = str(payload.get("telegram_id", ""))
                margin = enroll_fn(uid, str(payload.get("token", "")),
                                   str(payload.get("key", "")),
                                   str(payload.get("secret", "")))
            except EnrollmentError as exc:
                self._reply(400, {"message": str(exc)})
                return
            except Exception:
                self._reply(400, {"message": "Setup failed safely. No credentials were accepted."})
                return
            self._reply(200, {"message": f"Credentials validated and encrypted. Available futures margin: {margin:.4f} USDT."})

        def _reply(self, status: int, data: dict):
            body = json.dumps(data).encode()
            self._headers(status, "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def create_https_server() -> ThreadingHTTPServer:
    """Bind the local service, behind HTTPS termination when configured."""
    origin = os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/")
    cert = os.getenv("FOLLOWER_TLS_CERT", "")
    key = os.getenv("FOLLOWER_TLS_KEY", "")
    if not origin.startswith("https://") or not cert or not key:
        raise RuntimeError("Set FOLLOWER_SETUP_ORIGIN, FOLLOWER_TLS_CERT, and FOLLOWER_TLS_KEY before enabling credential intake")
    host = os.getenv("FOLLOWER_SETUP_BIND", "127.0.0.1")
    port = int(os.getenv("FOLLOWER_SETUP_PORT", "8443"))
    server = ThreadingHTTPServer((host, port), build_handler(origin))
    if os.getenv("FOLLOWER_TLS_TERMINATED", "").lower() in ("1", "true", "yes"):
        if host not in ("127.0.0.1", "::1", "localhost"):
            server.server_close()
            raise RuntimeError("TLS-terminated enrollment must bind only to loopback")
        return server
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def start_https_thread() -> threading.Thread | None:
    """Start HTTPS only when configured; otherwise leave credential intake off."""
    if not (os.getenv("FOLLOWER_SETUP_ORIGIN") and os.getenv("FOLLOWER_TLS_CERT")
            and os.getenv("FOLLOWER_TLS_KEY")):
        return None
    server = create_https_server()
    thread = threading.Thread(target=server.serve_forever,
                              name="follower-https", daemon=True)
    thread.start()
    return thread
