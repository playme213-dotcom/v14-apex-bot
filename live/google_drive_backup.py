"""Encrypted, off-site backups of the copier credit ledger to Google Drive."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CONFIG_VERSION = 1
BACKUP_MAGIC = b"V14COPIERWALLET1\0"
DRIVE_API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
_CONFIG_AAD = b"v14-google-drive-backup-config-v1"
_SETUP_LOCK = threading.Lock()


class DriveBackupError(RuntimeError):
    """Safe error for backup and authorization failures."""


def issue_setup_link(admin_id: object, public_url: str,
                     now: float | None = None) -> str:
    """Issue a short-lived one-use setup link for the configured Telegram admin."""
    admin_id = str(admin_id).strip()
    if not admin_id.isdigit() or admin_id != os.getenv("TELEGRAM_CHAT_ID", "").strip():
        raise DriveBackupError("Only the configured Telegram admin can connect Drive.")
    if not public_url.startswith("https://"):
        raise DriveBackupError("Drive setup requires HTTPS.")
    token = secrets.token_urlsafe(32)
    path = Path(os.getenv("GOOGLE_DRIVE_SETUP_TOKEN_FILE",
                          "state/google_drive_setup_tokens.json"))
    try:
        records = json.loads(path.read_text())
        if not isinstance(records, dict):
            records = {}
    except (OSError, ValueError):
        records = {}
    records = {key: value for key, value in records.items()
               if isinstance(value, dict) and float(value.get("expires", 0)) > time.time()}
    records[hashlib.sha256(token.encode()).hexdigest()] = {
        "admin_id": admin_id,
        "expires": (time.time() if now is None else now) + 20 * 60,
    }
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".drive-setup-token-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(records, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    return public_url.rstrip("/") + "/drive-configure#token=" + token


def configure_from_setup(token: str, config: dict) -> None:
    """Consume admin token, validate Drive auth, then encrypt configuration."""
    path = Path(os.getenv("GOOGLE_DRIVE_SETUP_TOKEN_FILE",
                          "state/google_drive_setup_tokens.json"))
    with _SETUP_LOCK:
        try:
            records = json.loads(path.read_text())
        except Exception as exc:
            raise DriveBackupError("Drive setup link is invalid or expired.") from exc
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        grant = records.get(token_hash)
        if (not isinstance(grant, dict)
                or grant.get("admin_id") != os.getenv("TELEGRAM_CHAT_ID", "").strip()
                or float(grant.get("expires", 0)) < time.time()):
            raise DriveBackupError("Drive setup link is invalid or expired.")
        for field in ("client_id", "client_secret", "refresh_token", "backup_key"):
            if not isinstance(config.get(field), str) or not config[field]:
                raise DriveBackupError("Google Drive setup data is incomplete.")
        try:
            if len(base64.b64decode(config["backup_key"], validate=True)) != 32:
                raise ValueError
        except Exception as exc:
            raise DriveBackupError("Backup encryption key is invalid.") from exc
        access = _access_token(config)
        _find_or_create_folder(access)
        del records[token_hash]
        fd, tmp = tempfile.mkstemp(prefix=".drive-setup-token-", dir=path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(records, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
            os.chmod(path, 0o600)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
        save_config(config)


def _read_key(path: str | Path | None = None) -> bytes:
    key_path = Path(path or os.getenv("FOLLOWER_VAULT_KEY_FILE", "follower_vault.key"))
    try:
        key = key_path.read_bytes()
    except OSError as exc:
        raise DriveBackupError("Backup encryption key is unavailable.") from exc
    if len(key) != 32:
        raise DriveBackupError("Backup encryption key has an invalid format.")
    return key


def _config_path() -> Path:
    return Path(os.getenv("GOOGLE_DRIVE_BACKUP_CONFIG",
                          "state/google_drive_backup.enc.json"))


def save_config(config: dict, path: str | Path | None = None,
                key_path: str | Path | None = None) -> None:
    required = ("client_id", "client_secret", "refresh_token", "backup_key")
    if any(not isinstance(config.get(k), str) or not config[k] for k in required):
        raise DriveBackupError("Google Drive setup data is incomplete.")
    try:
        if len(base64.b64decode(config["backup_key"], validate=True)) != 32:
            raise ValueError
    except Exception as exc:
        raise DriveBackupError("Backup encryption key is invalid.") from exc
    plaintext = json.dumps({k: config[k] for k in required},
                           separators=(",", ":")).encode()
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_read_key(key_path)).encrypt(nonce, plaintext, _CONFIG_AAD)
    target = Path(path or _config_path())
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".drive-config-", dir=target.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps({"version": CONFIG_VERSION,
                                     "nonce": nonce.hex(),
                                     "ciphertext": ciphertext.hex()},
                                    separators=(",", ":")).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def load_config(path: str | Path | None = None,
                key_path: str | Path | None = None) -> dict:
    target = Path(path or _config_path())
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        if payload.get("version") != CONFIG_VERSION:
            raise ValueError
        plaintext = AESGCM(_read_key(key_path)).decrypt(
            bytes.fromhex(payload["nonce"]), bytes.fromhex(payload["ciphertext"]),
            _CONFIG_AAD)
        result = json.loads(plaintext)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except DriveBackupError:
        raise
    except Exception as exc:
        raise DriveBackupError("Google Drive backup configuration cannot be authenticated.") from exc


def _request_json(url: str, *, data: bytes | None = None,
                  headers: dict | None = None, method: str | None = None) -> dict:
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            raw = response.read(2_000_000)
        parsed = json.loads(raw) if raw else {}
        if not isinstance(parsed, dict):
            raise ValueError
        return parsed
    except Exception as exc:
        raise DriveBackupError("Google Drive request failed.") from exc


def _access_token(config: dict) -> str:
    body = urllib.parse.urlencode({
        "client_id": config["client_id"],
        "client_secret": config["client_secret"],
        "refresh_token": config["refresh_token"],
        "grant_type": "refresh_token",
    }).encode()
    result = _request_json("https://oauth2.googleapis.com/token", data=body,
                           headers={"Content-Type": "application/x-www-form-urlencoded"})
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise DriveBackupError("Google Drive authorization expired; reconnect the account.")
    return token


def _drive_headers(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def _find_or_create_folder(token: str) -> str:
    q = "name='V14 Copier Backups' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    url = DRIVE_API + "/files?" + urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name)", "pageSize": "100"})
    files = _request_json(url, headers=_drive_headers(token)).get("files", [])
    if files:
        return str(files[0]["id"])
    body = json.dumps({"name": "V14 Copier Backups",
                       "mimeType": "application/vnd.google-apps.folder"}).encode()
    result = _request_json(DRIVE_API + "/files", data=body,
                           headers={**_drive_headers(token),
                                    "Content-Type": "application/json"})
    if not result.get("id"):
        raise DriveBackupError("Could not create the private backup folder in Drive.")
    return str(result["id"])


def _multipart_upload(token: str, folder_id: str, name: str, payload: bytes) -> str:
    boundary = "v14_" + secrets.token_hex(16)
    metadata = json.dumps({"name": name, "parents": [folder_id]}).encode()
    body = (b"--" + boundary.encode() + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            + metadata + b"\r\n--" + boundary.encode()
            + b"\r\nContent-Type: application/octet-stream\r\n\r\n" + payload
            + b"\r\n--" + boundary.encode() + b"--")
    result = _request_json(UPLOAD_API + "?uploadType=multipart&fields=id,name",
                           data=body, headers={**_drive_headers(token),
                                               "Content-Type": f"multipart/related; boundary={boundary}"})
    if not result.get("id"):
        raise DriveBackupError("Google Drive did not confirm the backup upload.")
    return str(result["id"])


def _prune(token: str, folder_id: str, keep: int) -> None:
    q = (f"'{folder_id}' in parents and trashed=false and "
         "name contains 'v14_copier_wallet_'")
    url = DRIVE_API + "/files?" + urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name,createdTime)", "orderBy": "createdTime desc",
         "pageSize": "1000"})
    files = _request_json(url, headers=_drive_headers(token)).get("files", [])
    for item in files[keep:]:
        fid = urllib.parse.quote(str(item.get("id", "")), safe="")
        if fid:
            _request_json(DRIVE_API + "/files/" + fid,
                          headers=_drive_headers(token), method="DELETE")


def _encrypted_snapshot(database: str | Path, backup_key: bytes) -> bytes:
    source_path = Path(database)
    if not source_path.is_file():
        raise DriveBackupError("Copier wallet database is missing.")
    fd, temp_name = tempfile.mkstemp(prefix=".wallet-snapshot-")
    os.fchmod(fd, 0o600)
    os.close(fd)
    try:
        with sqlite3.connect(f"file:{source_path.resolve()}?mode=ro", uri=True,
                             timeout=20) as source, sqlite3.connect(temp_name) as target:
            source.backup(target)
        snapshot = Path(temp_name).read_bytes()
        nonce = secrets.token_bytes(12)
        return BACKUP_MAGIC + nonce + AESGCM(backup_key).encrypt(nonce, snapshot, BACKUP_MAGIC)
    except Exception as exc:
        if isinstance(exc, DriveBackupError):
            raise
        raise DriveBackupError("Could not create an authenticated wallet snapshot.") from exc
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def backup_wallet(database: str | Path | None = None, *, keep: int = 300) -> str:
    """Upload one consistent, locally encrypted SQLite snapshot to Drive."""
    config = load_config()
    try:
        backup_key = base64.b64decode(config["backup_key"], validate=True)
    except Exception as exc:
        raise DriveBackupError("Backup encryption key is invalid.") from exc
    if len(backup_key) != 32:
        raise DriveBackupError("Backup encryption key is invalid.")
    db_path = database or os.getenv("COPIER_WALLET_DB", "state/copier_wallet.sqlite3")
    payload = _encrypted_snapshot(db_path, backup_key)
    token = _access_token(config)
    folder_id = _find_or_create_folder(token)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    _multipart_upload(token, folder_id, f"v14_copier_wallet_{stamp}.enc", payload)
    _prune(token, folder_id, max(1, min(int(keep), 1000)))
    return stamp


def decrypt_snapshot(payload: bytes, backup_key: bytes) -> bytes:
    """Decrypt a downloaded wallet backup; caller validates/restores the SQLite bytes."""
    if len(backup_key) != 32 or not payload.startswith(BACKUP_MAGIC):
        raise DriveBackupError("Backup format or recovery key is invalid.")
    nonce_start = len(BACKUP_MAGIC)
    nonce = payload[nonce_start:nonce_start + 12]
    try:
        return AESGCM(backup_key).decrypt(
            nonce, payload[nonce_start + 12:], BACKUP_MAGIC)
    except Exception as exc:
        raise DriveBackupError("Backup authentication failed; no data was restored.") from exc
