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
from typing import Callable, Mapping

from live.copier_wallet import (
    CopierWallet,
    WalletError,
    fetch_trx_usdt_price,
)
from live.follower_vault import FollowerVault
from live.qr_svg import qr_svg
from live.tron_payments import (
    PaymentVerificationError,
    _decode_address,
    verify_trx_payment,
)

API_PREFIX = "/api/v4"
GATE_HOST = "https://api.gateio.ws"
MAX_BODY = 16 * 1024
TOKEN_TTL_SECONDS = 15 * 60
TOPUP_TOKEN_TTL_SECONDS = 30 * 60
MONITOR_TOKEN_TTL_SECONDS = 24 * 60 * 60
_ENROLL_LOCK = threading.Lock()
_PORTAL_TOKEN_LOCK = threading.Lock()


class EnrollmentError(Exception):
    """Safe, user-displayable failure; never include submitted credentials."""


class PortalError(EnrollmentError):
    """Safe, user-displayable failure for top-up and monitor portal requests."""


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


def _portal_token_path(token_path: str | Path | None = None) -> Path:
    return Path(token_path or os.getenv(
        "FOLLOWER_PORTAL_TOKEN_FILE", "state/follower_portal_tokens.json"))


def _write_private_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + f".{secrets.token_hex(4)}.tmp")
    temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def issue_portal_link(scope: str, telegram_id: str, public_url: str,
                      *, ttl_seconds: int = TOPUP_TOKEN_TTL_SECONDS,
                      token_path: str | Path | None = None,
                      now: float | None = None) -> str:
    """Issue a scoped HTTPS portal token and place it in the URL fragment."""
    scope = str(scope).strip().lower()
    if scope not in ("topup", "monitor"):
        raise ValueError("Unsupported portal scope")
    telegram_id = str(telegram_id).strip()
    if not telegram_id.isdigit():
        raise ValueError("Telegram ID must be numeric")
    if not str(public_url).startswith("https://"):
        raise ValueError("Portal URL must use HTTPS")
    current = time.time() if now is None else float(now)
    ttl = max(60, int(ttl_seconds))
    path = _portal_token_path(token_path)
    token = secrets.token_urlsafe(32)
    with _PORTAL_TOKEN_LOCK:
        records = _read_json(path, {})
        if not isinstance(records, dict):
            records = {}
        records = {
            key: value for key, value in records.items()
            if isinstance(value, dict) and float(value.get("expires", 0)) > current
        }
        records[hashlib.sha256(token.encode()).hexdigest()] = {
            "scope": scope,
            "telegram_id": telegram_id,
            "expires": current + ttl,
        }
        _write_private_json(path, records)
    return str(public_url).rstrip("/") + f"/{scope}#token={token}"


def issue_topup_link(telegram_id: str, public_url: str, *,
                     token_path: str | Path | None = None,
                     now: float | None = None) -> str:
    return issue_portal_link(
        "topup", telegram_id, public_url, ttl_seconds=TOPUP_TOKEN_TTL_SECONDS,
        token_path=token_path, now=now)


def issue_monitor_link(telegram_id: str, public_url: str, *,
                       token_path: str | Path | None = None,
                       now: float | None = None) -> str:
    ttl = int(os.getenv("MONITOR_LINK_TTL_SECONDS", str(MONITOR_TOKEN_TTL_SECONDS)))
    return issue_portal_link(
        "monitor", telegram_id, public_url, ttl_seconds=ttl,
        token_path=token_path, now=now)


def portal_identity(token: str, scope: str, *,
                    token_path: str | Path | None = None,
                    now: float | None = None) -> str:
    """Resolve a valid scoped token to its Telegram ID."""
    scope = str(scope).strip().lower()
    path = _portal_token_path(token_path)
    records = _read_json(path, {})
    grant = records.get(hashlib.sha256(str(token).encode()).hexdigest()) if isinstance(records, dict) else None
    current = time.time() if now is None else float(now)
    if (not isinstance(grant, dict) or grant.get("scope") != scope
            or not str(grant.get("telegram_id", "")).isdigit()
            or float(grant.get("expires", 0)) <= current):
        label = "top-up" if scope == "topup" else "monitor"
        raise PortalError(f"This {label} link is invalid or expired. Request a new link from the bot.")
    return str(grant["telegram_id"])


def _registry_path() -> Path:
    return Path(os.getenv("TELEGRAM_USER_REGISTRY_FILE", "telegram_user_registry.json"))


def _topup_context_for_uid(uid: str, *, registry_path: str | Path | None = None,
                           vault: FollowerVault | None = None,
                           wallet: CopierWallet | None = None) -> dict:
    telegram_id = str(uid).strip()
    registry = _read_json(Path(registry_path or _registry_path()), {})
    record = registry.get(telegram_id) if isinstance(registry, dict) else None
    if not isinstance(record, dict) or record.get("status") != "approved":
        raise PortalError("Register with the Telegram bot and wait for approval before topping up.")
    try:
        keys = (vault or FollowerVault()).get(telegram_id)
    except Exception as exc:
        raise PortalError("Could not open the secure credential vault. Contact the administrator.") from exc
    if not keys:
        raise PortalError("Complete secure API setup in Telegram before topping up.")
    address = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
    if not address:
        raise PortalError("TRX deposits are not configured yet. Contact the administrator.")
    try:
        _decode_address(address)
    except Exception as exc:
        raise PortalError("The TRX receiving address is not configured correctly. Contact the administrator.") from exc
    wallet_obj = wallet or CopierWallet()
    balance_units = int(wallet_obj.balance_units(telegram_id))
    return {
        "telegram_id": telegram_id,
        "balance": balance_units / 1_000_000_000,
        "address": address,
        "qr_svg": qr_svg(address),
    }


def topup_context(token: str, *, token_path: str | Path | None = None,
                  registry_path: str | Path | None = None,
                  vault: FollowerVault | None = None,
                  wallet: CopierWallet | None = None,
                  now: float | None = None) -> dict:
    uid = portal_identity(token, "topup", token_path=token_path, now=now)
    return _topup_context_for_uid(
        uid, registry_path=registry_path, vault=vault, wallet=wallet)


def _notify_topup_telegram(uid: str, message: str) -> None:
    try:
        import asyncio
        from live.telegram_alerts import TelegramAlerter
        alerter = TelegramAlerter()
        if alerter.enabled:
            asyncio.run(alerter.send(
                message, key=f"topup:https:{uid}", force=True, chat_id=uid))
    except Exception:
        return


def confirm_topup(token: str, txid: str, *,
                  token_path: str | Path | None = None,
                  registry_path: str | Path | None = None,
                  vault: FollowerVault | None = None,
                  wallet: CopierWallet | None = None,
                  verify_payment: Callable[..., object] = verify_trx_payment,
                  fetch_price: Callable[..., float] = fetch_trx_usdt_price,
                  notifier: Callable[[str, str], None] | None = _notify_topup_telegram,
                  now: float | None = None) -> dict:
    """Verify a submitted TRX hash and credit the linked copier wallet once."""
    uid = portal_identity(token, "topup", token_path=token_path, now=now)
    context = _topup_context_for_uid(
        uid, registry_path=registry_path, vault=vault, wallet=wallet)
    clean_txid = str(txid or "").strip().lower()
    if not clean_txid:
        raise PortalError("Enter the TRON transaction hash after sending TRX.")
    payment = verify_payment(clean_txid, context["address"])
    price = float(fetch_price())
    if not math.isfinite(price) or price <= 0:
        raise PortalError("Could not fetch a valid TRX/USDT quote. No credit was applied; try again later.")
    wallet_obj = wallet or CopierWallet()
    credited_units = int(wallet_obj.credit_deposit(
        uid, payment.txid, payment.amount_sun, price, payment.block_number))
    balance_units = int(wallet_obj.balance_units(uid))
    credited = credited_units / 1_000_000_000
    balance = balance_units / 1_000_000_000
    result = {
        "telegram_id": uid,
        "txid": str(payment.txid),
        "amount_trx": float(payment.amount_trx),
        "trx_usdt": price,
        "credited": credited,
        "balance": balance,
        "block_number": int(payment.block_number),
        "message": (
            f"Deposit confirmed: {float(payment.amount_trx):.6f} TRX x "
            f"${price:.6f} = {credited:.6f} credits. New balance: {balance:.6f} credits."
        ),
    }
    if notifier is not None:
        try:
            notifier(uid, f"✅ HTTPS top-up confirmed\n{result['message']}")
        except Exception:
            pass
    return result


def monitor_identity(token: str, *, token_path: str | Path | None = None,
                     now: float | None = None) -> str:
    """Authorize either a static MONITOR_ACCESS_TOKEN or an expiring TG link."""
    supplied = str(token or "")
    configured = os.getenv("MONITOR_ACCESS_TOKEN", "").strip()
    if configured and hmac.compare_digest(supplied, configured):
        return "monitor-access-token"
    return portal_identity(supplied, "monitor", token_path=token_path, now=now)


def _sanitized_monitor_snapshot(snapshot: Mapping) -> dict:
    allowed = (
        "timestamp", "engine_version", "elapsed_seconds", "market", "dry_run",
        "safety_halt", "safety_halt_reason", "copier_shadow_test_mode",
        "market_data_age", "price", "equity", "free_margin", "rpnl",
        "rpnl_pct", "market_state", "rsi_1h", "rsi_mode", "supertrend_4h",
        "adx_1h", "atr_1h", "macro_pass", "macro_reasons",
        "safeguard_reasons", "invalidation_reasons", "directional",
        "phase_confirmation", "account_setup", "ticker", "funnel",
        "entry_gate", "signal_availability", "totals", "slots",
        "occupied_count", "long", "long_active", "broker", "fear_greed",
        "strategies", "sub_market",
    )
    payload = {key: snapshot.get(key) for key in allowed if key in snapshot}
    sub_market = payload.get("sub_market")
    if isinstance(sub_market, dict):
        clean_sub = dict(sub_market)
        clean_sub.pop("scan", None)
        clean_sub.pop("sol_priors", None)
        payload["sub_market"] = clean_sub
    depth = snapshot.get("depth")
    if isinstance(depth, Mapping):
        clean_depth = dict(depth)
        for key in ("bid_ladder", "ask_ladder", "btc_bid_ladder", "btc_ask_ladder"):
            clean_depth.pop(key, None)
        payload["depth"] = clean_depth
    return payload


def monitor_payload(snapshot_fn: Callable[[], Mapping] | None = None) -> dict:
    """Fetch and sanitize display-only engine state for the HTTPS monitor."""
    if snapshot_fn is None:
        from live.tui.client import snapshot as snapshot_fn
    snapshot = snapshot_fn()
    if not isinstance(snapshot, Mapping) or snapshot.get("status") == "error":
        raise RuntimeError("Engine monitor is unavailable.")
    return _sanitized_monitor_snapshot(snapshot)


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


TOPUP_HTML = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>V14 TRX top-up</title><style>*{box-sizing:border-box}body{margin:0;padding:24px 14px;background:#0b1220;color:#e5edf8;font:16px/1.5 system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}main{width:min(100%,720px);margin:2vh auto}.card{background:#111c2f;border:1px solid #2a3b57;border-radius:16px;padding:24px;box-shadow:0 14px 45px #0006}h1{margin:0 0 8px;font-size:26px}h2{margin:0 0 10px;font-size:19px}p{color:#aab9cd;margin:8px 0}.muted{color:#7f91aa}.grid{display:grid;grid-template-columns:220px minmax(0,1fr);gap:22px;align-items:center;margin:22px 0}.qr{width:220px;height:220px;padding:10px;border-radius:14px;background:#fff;display:grid;place-items:center}.qr svg{width:100%;height:100%}.label{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#8fa6c4;margin-top:14px}.address{display:block;padding:12px;margin:7px 0 10px;border:1px solid #344863;border-radius:9px;background:#0a1424;color:#8be9b5;font:600 14px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all}.balance{font-size:21px;font-weight:700;color:#fff}.steps{margin:18px 0;padding:16px;border:1px solid #2d4262;border-radius:11px;background:#0d1729}.steps ol{margin:8px 0 0;padding-left:22px}.steps li{margin:7px 0;color:#c6d2e3}label{display:block;margin:16px 0 6px;font-weight:650}input{display:block;width:100%;min-height:48px;padding:11px 12px;border:1px solid #506885;border-radius:9px;background:#091221;color:#fff;font:15px ui-monospace,SFMono-Regular,Menlo,monospace;outline:none}input:focus{border-color:#59a1ff;box-shadow:0 0 0 3px #59a1ff33}button{min-height:44px;padding:10px 16px;border:1px solid #2563eb;border-radius:9px;background:#2563eb;color:#fff;font:650 15px system-ui;cursor:pointer}button:disabled{opacity:.55;cursor:wait}.wide{width:100%;margin-top:18px;min-height:50px;font-size:16px}.secondary{background:#172944;border-color:#3a5273}.result{min-height:24px;margin-top:14px;padding:12px;border-radius:9px;display:none;white-space:pre-wrap}.result.ok{display:block;background:#103625;border:1px solid #2e8b61;color:#a7f3d0}.result.bad{display:block;background:#3b1820;border:1px solid #7f3344;color:#fecdd3}.fallback{margin-top:16px;padding:15px;border-left:4px solid #f59e0b;border-radius:8px;background:#261e10;color:#fde7b0}.hidden{display:none}@media(max-width:600px){.grid{grid-template-columns:1fr;justify-items:center}.grid>div:last-child{width:100%}.qr{width:200px;height:200px}} .error{color:#fecdd3}</style></head><body><main><section class=card><h1>V14 TRX top-up</h1><p>Send native TRX on the TRON network. After the transfer is confirmed, submit its transaction hash here for automatic verification and credit.</p><p id=status role=status>Checking secure top-up link…</p><div id=content class=hidden><div class=grid><div class=qr id=qr></div><div><div class=label>Current credits</div><div class=balance id=balance>—</div><div class=label>TRON receiving address</div><code class=address id=address></code><button class=secondary id=copy type=button>Copy address</button></div></div><section class=steps><h2>How to top up</h2><ol><li>Scan the QR code or copy the exact TRON address above.</li><li>Send native TRX on the TRON network only. Do not use another network or token.</li><li>Wait until the transfer is confirmed and solidified on-chain.</li><li>Paste the 64-character transaction hash below and tap <b>Confirm top-up</b>.</li></ol></section><div class=fallback><b>Telegram backup:</b> if this HTTPS page is unavailable or confirmation fails, return to the Telegram bot and send <code>/deposit YOUR_TRANSACTION_HASH</code>. Never send API keys, secrets, recovery phrases, or OTPs here or in Telegram.</div><label for=txid>TRON transaction hash</label><input id=txid maxlength=64 autocomplete=off autocapitalize=off spellcheck=false placeholder="64-character transaction hash"><button class=wide id=confirm type=button disabled>Confirm top-up</button><div class=result id=result role=status></div></div></section></main><script>const token=new URLSearchParams(location.hash.slice(1)).get('token')||'';history.replaceState(null,'',location.pathname);const $=id=>document.getElementById(id);const status=$('status'),content=$('content'),result=$('result'),txid=$('txid'),confirm=$('confirm');async function post(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});let d={};try{d=await r.json()}catch(e){}if(!r.ok)throw new Error(d.message||'Request failed safely.');return d}(async()=>{try{const d=await post('/topup/identity',{token});$('qr').innerHTML=d.qr_svg;$('address').textContent=d.address;$('balance').textContent=Number(d.balance).toFixed(6)+' credits';content.classList.remove('hidden');confirm.disabled=false;status.textContent='Telegram account verified. Credits appear only after on-chain verification.'}catch(e){status.textContent=e.message||'This top-up link is invalid or expired. Request a new link from Telegram.';status.className='error'}})();$('copy').onclick=async()=>{const value=$('address').textContent;try{await navigator.clipboard.writeText(value);$('copy').textContent='Copied'}catch(e){const range=document.createRange();range.selectNodeContents($('address'));const selection=getSelection();selection.removeAllRanges();selection.addRange(range);$('copy').textContent='Address selected'}};confirm.onclick=async()=>{const hash=txid.value.trim();if(!hash){result.className='result bad';result.textContent='Enter the TRON transaction hash.';return}confirm.disabled=true;result.className='result';result.textContent='Verifying the transaction and updating your balance…';try{const d=await post('/topup/confirm',{token,txid:hash});result.className='result ok';result.textContent=d.message;$('balance').textContent=Number(d.balance).toFixed(6)+' credits';txid.value=''}catch(e){result.className='result bad';result.textContent=(e.message||'Could not verify and credit that transaction.')+' If HTTPS remains unavailable, return to Telegram and send /deposit '+hash}finally{confirm.disabled=false}};</script></body></html>"""


MONITOR_HTML = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>V14 Remote Monitor</title><style>*{box-sizing:border-box}body{margin:0;background:#08101d;color:#e6eefb;font:14px/1.45 system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}.wrap{width:min(100%,1320px);margin:0 auto;padding:22px 16px 40px}header{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-bottom:18px}h1{font-size:24px;margin:0}.sub{color:#8ca0bb;margin-top:3px}.pill{display:inline-flex;align-items:center;gap:7px;padding:6px 10px;border-radius:999px;border:1px solid #334762;background:#101d31;font-weight:650}.dot{width:9px;height:9px;border-radius:50%;background:#f59e0b}.dot.ok{background:#22c55e}.dot.bad{background:#ef4444}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:14px 0}.card{background:#0e1a2c;border:1px solid #263a57;border-radius:13px;padding:14px}.k{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#8297b4}.v{font-size:21px;font-weight:750;margin-top:6px;color:#fff}.small{font-size:12px;color:#91a5c0;margin-top:3px}.panel{background:#0e1a2c;border:1px solid #263a57;border-radius:14px;padding:16px;margin:14px 0}.panel h2{font-size:17px;margin:0 0 12px}.two{display:grid;grid-template-columns:1fr 1fr;gap:14px}.kv{display:grid;grid-template-columns:150px 1fr;gap:7px 12px}.kv div:nth-child(odd){color:#8ca0bb}.kv div:nth-child(even){color:#edf4ff;overflow-wrap:anywhere}.light{padding:3px 8px;border-radius:999px;font-weight:750;font-size:12px}.light.GREEN{background:#123e2c;color:#7ff0b4}.light.ORANGE{background:#49310d;color:#ffd17b}.light.RED{background:#471923;color:#ff9aae}.phase-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.phase-card{background:#0a1424;border:1px solid #293d5a;border-radius:12px;padding:13px;transition:border-color .2s,box-shadow .2s}.phase-card.active{border-color:#4d96ff;box-shadow:0 0 0 2px #4d96ff33}.phase-title{display:flex;justify-content:space-between;gap:8px;font-weight:750}.phase-market{color:#85c9ff;font:700 13px ui-monospace,SFMono-Regular,Menlo,monospace;margin:7px 0}.phase-line{color:#9fb1c9;font-size:12px;margin:3px 0}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;min-width:760px}th,td{padding:9px 10px;border-bottom:1px solid #20324d;text-align:left;white-space:nowrap}th{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#8297b4}.pos{color:#72edaa}.neg{color:#ff8da1}.error{padding:14px;border:1px solid #843a49;border-radius:10px;background:#3a1720;color:#ffd1d9;display:none}.footer{margin-top:15px;color:#70849f;font-size:12px}@media(max-width:780px){.two,.phase-grid{grid-template-columns:1fr}.kv{grid-template-columns:110px 1fr}h1{font-size:20px}}</style></head><body><div class=wrap><header><div><h1>V14 Remote Monitor</h1><div class=sub>Read-only HTTPS dashboard · no trading controls</div></div><div class=pill><span id=dot class="dot ok"></span><span id=connection>Connecting</span></div></header><div id=error class=error role=alert></div><section id=summary class=cards></section><div class=two><section class=panel><h2>Main market & phase</h2><div id=main class=kv>Waiting for engine…</div></section><section class=panel><h2>Sub-market sniper</h2><div id=sub class=kv>Waiting for engine…</div></section></div><section class=panel><h2>Rotating phase views</h2><div id=phases class=phase-grid></div></section><section class=panel><h2>Open positions</h2><div class=table-wrap><table><thead><tr><th>Book</th><th>Slot</th><th>Market</th><th>Side</th><th>Strategy</th><th>Entry</th><th>SL</th><th>TP1</th><th>TP2</th><th>Size</th><th>Notional</th><th>uPnL</th></tr></thead><tbody id=slots></tbody></table></div></section><div class=footer>Auto-refreshes every 3 seconds. The monitor link is short-lived and grants read-only display access only.</div></div><script>const token=new URLSearchParams(location.hash.slice(1)).get('token')||'';history.replaceState(null,'',location.pathname);const $=id=>document.getElementById(id);let latest=null,phaseIndex=0;const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));const num=v=>Number.isFinite(Number(v))?Number(v):0;const fmt=(v,d=2)=>{const n=num(v);return n.toLocaleString(undefined,{minimumFractionDigits:d,maximumFractionDigits:d})};const money=(v,d=2)=>{const n=num(v);return (n<0?'-':'')+'$'+Math.abs(n).toLocaleString(undefined,{minimumFractionDigits:d,maximumFractionDigits:d})};const signedMoney=v=>{const n=num(v);return (n>=0?'+':'-')+'$'+Math.abs(n).toFixed(2)};const signedPct=v=>{const n=num(v);return (n>=0?'+':'')+fmt(n,2)+'%'};const lightBadge=v=>`<span class="light ${esc(v)}">${esc(v||'—')}</span>`;function card(k,v,small=''){return `<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div>${small?`<div class="small">${esc(small)}</div>`:''}</div>`}function renderSummary(d){const totals=d.totals||{},broker=d.broker||{},netUpnl=broker.upnl!=null?broker.upnl:totals.upnl,netEntry=num(broker.entry_notional||totals.notional),netPct=broker.upnl_pct!=null?broker.upnl_pct:(netEntry>0?num(netUpnl)/netEntry*100:0),dayPct=totals.daily_pct!=null?totals.daily_pct:(num(d.equity)>0?num(totals.daily)/num(d.equity)*100:0);$('summary').innerHTML=[card('Engine',d.engine_version||'—',d.dry_run?'PAPER / DRY RUN':'LIVE'),card('Safety',d.safety_halt?'HALT':'CLEAR',d.safety_halt_reason||'No halt'),card('Main market',d.market||'—',`data age ${fmt(d.market_data_age,0)}s`),card('Price',fmt(d.price,4)),card('Equity',money(d.equity),`free ${money(d.free_margin)}`),card('Net uPnL',signedMoney(netUpnl),signedPct(netPct)),card('Realized PnL',signedMoney(d.rpnl),signedPct(d.rpnl_pct)),card('Daily PnL',signedMoney(totals.daily),signedPct(dayPct)),card('Notional use',fmt(totals.notional_util_pct,1)+'%',`${money(totals.notional,0)} / ${money(totals.max_notional,0)}`)].join('')}function renderMain(d){const p=d.phase_confirmation||{},dir=d.directional||{},sub=d.sub_market||{};const rows=[['Market',esc(d.market||'—')],['Locked side','SHORT ONLY'],['Macro phase',esc(p.raw_phase||p.phase||sub.main_phase||'NEUTRAL')],['Directional',esc(dir.state||'neutral')],['Traffic light',lightBadge(p.light||'RED')],['Phase reason',esc(p.reason||'—')],['RSI 1h',fmt(d.rsi_1h,1)+' · '+esc(d.rsi_mode||'')],['Supertrend 4h',esc(d.supertrend_4h||0)],['ADX 1h',fmt(d.adx_1h,1)],['ATR 1h',fmt(d.atr_1h,4)],['Macro pass',d.macro_pass?'YES':'NO']];$('main').innerHTML=rows.map(([k,v])=>`<div>${esc(k)}</div><div>${v}</div>`).join('')}function renderSub(d){const s=d.sub_market||{};const rows=[['Main market',esc(s.main_market||d.market||'—')],['Active engine market',esc(s.active_market||d.market||'—')],['Sniped sub market',esc(s.picked_market||s.active_sub_market||'none')],['Auto snipe',s.auto_snipe?'ON':'OFF'],['Mode',esc(s.mode||'—')],['Leverage cap',fmt(s.leverage,0)+'x'],['Slots',`${esc(s.slots_open_count||0)} / 3`],['Sub notional',money(s.slots_total_notional,2)],['Available slot',esc(s.next_slot||'none')],['Picked light',lightBadge(s.picked_light||'RED')],['Picked reason',esc(s.picked_light_reason||'—')]];$('sub').innerHTML=rows.map(([k,v])=>`<div>${esc(k)}</div><div>${v}</div>`).join('')}function renderPhases(d){const views=(d.sub_market||{}).phase_views||[];if(!views.length){$('phases').innerHTML='<div class="phase-line">No phase views available yet.</div>';return}$('phases').innerHTML=views.map((v,i)=>{const light=v.light||'RED';return `<article class="phase-card ${i===phaseIndex?'active':''}"><div class="phase-title"><span>${esc(v.label||v.type||'SUB')}</span>${lightBadge(light)}</div><div class="phase-market">${esc(v.market||'NO CANDIDATE')} · ${esc(v.slot_id||'unassigned')}</div><div class="phase-line">Phase: <b>${esc(v.phase||v.raw_phase||'NEUTRAL')}</b> · Bias: ${esc(v.bias||'—')} · Score ${fmt(v.score,1)}</div><div class="phase-line">KDJ ${esc(v.kdj_state||'NO_DATA')} · J ${v.kdj_j==null?'—':fmt(v.kdj_j,1)} · slope ${v.kdj_slope==null?'—':fmt(v.kdj_slope,2)} · continuation ${v.kdj_continuation?'yes':'no'}</div><div class="phase-line">RSI ${fmt(v.rsi,1)} · ST ${esc(v.supertrend||0)} · ADX ${fmt(v.adx,1)} · drop ${fmt(v.drop_pct,2)}%</div><div class="phase-line">Exhaustion ${fmt(v.exhaustion,1)} ${v.exhausted?'EXHAUSTED':'clear'} ${esc((v.exhaust_reasons||[]).join('; '))}</div><div class="phase-line">${esc(v.strategy||'—')} · ${esc(v.entry_type||'—')} · <b>SHORT ONLY</b></div><div class="phase-line">${esc(v.reason||'')}</div></article>`}).join('')}function slotRow(book,slotNo,slot,marketDefault){const occupied=Boolean(slot&&slot.occupied);const side=occupied?(slot.side||'short'):'—';const pnl=num(slot&&(slot.pnl_usd||slot.upnl));return `<tr><td>${esc(book)}</td><td>${esc(slotNo)}</td><td>${esc((slot&&slot.market)||marketDefault||'—')}</td><td>${esc(String(side).toUpperCase())}</td><td>${esc((slot&&slot.strategy)||'—')}</td><td>${occupied?fmt(slot.entry,4):'—'}</td><td>${occupied?fmt(slot.sl,4):'—'}</td><td>${occupied?fmt(slot.tp1||slot.tp_price,4):'—'}</td><td>${occupied?fmt(slot.tp2||slot.tp2_price,4):'—'}</td><td>${occupied?fmt(slot.size,4):'—'}</td><td>${occupied?money(slot.notional,2):'—'}</td><td class="${pnl>=0?'pos':'neg'}">${occupied?signedMoney(pnl):'—'}</td></tr>`}function renderSlots(d){const rows=[];for(const s of (d.slots||[])){rows.push(slotRow('MAIN',('SLOT-'+String(s.slot_no||0).padStart(2,'0')),s,d.market))}const sub=d.sub_market||{};for(const [no,s] of Object.entries(sub.slots||{})){const copy=Object.assign({},s,{occupied:s.status==='open',entry:s.entry_price||s.entry,tp1:s.tp_price||s.tp1,notional:s.notional||num(s.size)*num(s.entry_price)||num(s.size)*num(s.entry)});rows.push(slotRow('SUB','SUB-'+String(Number(no)-10>0?Number(no)-10:no).padStart(2,'0'),copy,s.market))}$('slots').innerHTML=rows.length?rows.join(''):'<tr><td colspan="12">No slots reported.</td></tr>'}function render(d){latest=d;renderSummary(d);renderMain(d);renderSub(d);renderPhases(d);renderSlots(d)}async function refresh(){try{const r=await fetch('/monitor/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});const d=await r.json();if(!r.ok)throw new Error(d.message||'Monitor request failed.');render(d);$('dot').className='dot ok';$('connection').textContent='Connected · '+new Date().toLocaleTimeString();$('error').style.display='none'}catch(e){$('dot').className='dot bad';$('connection').textContent='Disconnected';$('error').textContent=e.message||'Monitor unavailable. This link may have expired.';$('error').style.display='block'}}refresh();setInterval(refresh,3000);setInterval(()=>{if(latest){const views=(latest.sub_market||{}).phase_views||[];if(views.length){phaseIndex=(phaseIndex+1)%views.length;renderPhases(latest)}}},3000);</script></body></html>"""


def build_handler(origin: str, enroll_fn: Callable = enroll,
                  topup_context_fn: Callable | None = None,
                  topup_confirm_fn: Callable | None = None,
                  monitor_payload_fn: Callable | None = None,
                  monitor_auth_fn: Callable | None = None):
    context_fn = topup_context_fn or topup_context
    confirm_fn = topup_confirm_fn or confirm_topup
    payload_fn = monitor_payload_fn or monitor_payload
    auth_fn = monitor_auth_fn or monitor_identity

    class Handler(BaseHTTPRequestHandler):
        server_version = "FollowerSetup"
        sys_version = ""

        def log_message(self, fmt, *args):
            return

        def _headers(self, status: int, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Pragma", "no-cache")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("Strict-Transport-Security", "max-age=31536000")

        def _read_payload(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except (TypeError, ValueError):
                return None, 400
            if length <= 0:
                return None, 400
            if length > MAX_BODY:
                return None, 413
            try:
                payload = json.loads(self.rfile.read(length))
            except Exception:
                return None, 400
            if not isinstance(payload, dict):
                return None, 400
            return payload, None

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            pages = {
                "/setup": HTML,
                "/topup": TOPUP_HTML,
                "/monitor": MONITOR_HTML,
            }
            if path == "/drive-configure":
                self._headers(200, "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"Use the local V14Apex Google Drive authorization helper to finish setup.\n")
                return
            if path not in pages:
                self._headers(404, "text/plain; charset=utf-8")
                self.end_headers()
                return
            self._headers(200, "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(pages[path].encode())

        def do_POST(self):
            if self.headers.get("Origin") != origin:
                self._reply(403, {"message": "Request rejected."})
                return
            if self.path == "/identity":
                payload, error = self._read_payload()
                if error:
                    self._reply(error, {"message": "Setup link is invalid or expired."})
                    return
                try:
                    telegram_id = enrollment_identity(str(payload.get("token", "")))
                except Exception:
                    self._reply(400, {"message": "Setup link is invalid or expired."})
                    return
                self._reply(200, {"telegram_id": telegram_id})
                return
            if self.path == "/drive-configure":
                payload, error = self._read_payload()
                if error:
                    self._reply(error, {"message": "Request rejected."})
                    return
                try:
                    from live.google_drive_backup import configure_from_setup
                    config = {key: str(payload.get(key, "")) for key in
                              ("client_id", "client_secret", "refresh_token", "backup_key")}
                    configure_from_setup(str(payload.get("token", "")), config)
                except Exception:
                    self._reply(400, {"message": "Drive setup failed safely. Request a new setup link and retry."})
                    return
                self._reply(200, {"message": "Google Drive connected. The authorization details were encrypted on the server."})
                return
            if self.path == "/topup/identity":
                payload, error = self._read_payload()
                if error:
                    self._reply(error, {"message": "Top-up request is invalid."})
                    return
                try:
                    result = context_fn(str(payload.get("token", "")))
                except EnrollmentError as exc:
                    self._reply(400, {"message": str(exc)})
                    return
                except Exception:
                    self._reply(400, {"message": "Top-up is unavailable. Return to Telegram and use /deposit TRANSACTION_HASH."})
                    return
                self._reply(200, result if isinstance(result, dict) else {"message": "Top-up link verified."})
                return
            if self.path == "/topup/confirm":
                payload, error = self._read_payload()
                if error:
                    self._reply(error, {"message": "Top-up request is invalid."})
                    return
                try:
                    result = confirm_fn(
                        str(payload.get("token", "")), str(payload.get("txid", "")))
                except PaymentVerificationError as exc:
                    self._reply(400, {"message": str(exc)})
                    return
                except WalletError as exc:
                    self._reply(409, {"message": str(exc)})
                    return
                except EnrollmentError as exc:
                    self._reply(400, {"message": str(exc)})
                    return
                except Exception:
                    self._reply(400, {"message": "Could not verify and credit that transaction. Check the hash, or return to Telegram and use /deposit TRANSACTION_HASH."})
                    return
                response = dict(result) if isinstance(result, dict) else {"message": "Deposit confirmed."}
                response["ok"] = True
                self._reply(200, response)
                return
            if self.path == "/monitor/status":
                payload, error = self._read_payload()
                if error:
                    self._reply(error, {"message": "Monitor request is invalid."})
                    return
                token = str(payload.get("token", ""))
                try:
                    auth_fn(token)
                except Exception:
                    self._reply(401, {"message": "Monitor link is invalid or expired. Request a new link from Telegram."})
                    return
                try:
                    result = payload_fn()
                except Exception:
                    self._reply(503, {"message": "Engine monitor is temporarily unavailable."})
                    return
                response = dict(result) if isinstance(result, dict) else {}
                response["ok"] = True
                self._reply(200, response)
                return
            if self.path != "/submit":
                self._reply(404, {"message": "Not found."})
                return
            payload, error = self._read_payload()
            if error:
                self._reply(error, {"message": "Setup request is invalid."})
                return
            try:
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
