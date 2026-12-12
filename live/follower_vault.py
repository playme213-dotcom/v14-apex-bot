"""Encrypted storage for approved copy-trading follower credentials.

The encryption key is supplied out of band through FOLLOWER_VAULT_KEY_FILE;
credential data never contains that key. This module does not submit orders.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class FollowerVaultError(Exception):
    """Base error for vault operations."""


class VaultNotConfigured(FollowerVaultError):
    """The external master key is missing or invalid."""


class FollowerVault:
    FORMAT_VERSION = 1
    KEY_BYTES = 32

    def __init__(self, data_path: str | Path | None = None,
                 key_path: str | Path | None = None) -> None:
        self.data_path = Path(data_path or os.getenv(
            "FOLLOWER_VAULT_FILE", "follower_credentials.enc.json"))
        self.key_path = Path(key_path or os.getenv(
            "FOLLOWER_VAULT_KEY_FILE", "follower_vault.key"))

    def _key(self) -> bytes:
        try:
            key = self.key_path.read_bytes()
        except OSError as exc:
            raise VaultNotConfigured(
                f"Vault key unavailable at {self.key_path}; credentials were not stored") from exc
        if len(key) != self.KEY_BYTES:
            raise VaultNotConfigured("Vault key must contain exactly 32 raw bytes")
        return key

    def _read_records(self) -> dict[str, dict]:
        if not self.data_path.exists():
            return {}
        try:
            payload = json.loads(self.data_path.read_text(encoding="utf-8"))
            if payload.get("version") != self.FORMAT_VERSION:
                raise FollowerVaultError("Unsupported follower vault format")
            records = {}
            aes = AESGCM(self._key())
            for follower_id, record in payload.get("followers", {}).items():
                nonce = bytes.fromhex(record["nonce"])
                ciphertext = bytes.fromhex(record["ciphertext"])
                plaintext = aes.decrypt(nonce, ciphertext,
                                        str(follower_id).encode("utf-8"))
                value = json.loads(plaintext.decode("utf-8"))
                if not isinstance(value, dict):
                    raise FollowerVaultError("Invalid follower credential record")
                records[str(follower_id)] = value
            return records
        except FollowerVaultError:
            raise
        except Exception as exc:
            raise FollowerVaultError("Follower vault could not be authenticated") from exc

    def _write_records(self, records: dict[str, dict]) -> None:
        aes = AESGCM(self._key())
        followers = {}
        for follower_id, value in records.items():
            nonce = os.urandom(12)
            ciphertext = aes.encrypt(
                nonce, json.dumps(value, separators=(",", ":")).encode("utf-8"),
                str(follower_id).encode("utf-8"))
            followers[str(follower_id)] = {
                "nonce": nonce.hex(), "ciphertext": ciphertext.hex(),
            }
        payload = json.dumps({"version": self.FORMAT_VERSION,
                              "followers": followers}, separators=(",", ":"))
        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".follower-vault-",
                                         dir=str(self.data_path.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.data_path)
            os.chmod(self.data_path, 0o600)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def put(self, follower_id: str, api_key: str, api_secret: str) -> None:
        follower_id = str(follower_id).strip()
        if not follower_id or not api_key or not api_secret:
            raise ValueError("follower id, API key, and API secret are required")
        if follower_id == "None":
            raise ValueError("invalid follower id")
        records = self._read_records()
        records[follower_id] = {"api_key": api_key, "api_secret": api_secret}
        self._write_records(records)

    def get(self, follower_id: str) -> dict[str, str] | None:
        record = self._read_records().get(str(follower_id))
        return dict(record) if record else None

    def delete(self, follower_id: str) -> bool:
        records = self._read_records()
        if str(follower_id) not in records:
            return False
        del records[str(follower_id)]
        self._write_records(records)
        return True

    def follower_ids(self) -> list[str]:
        return sorted(self._read_records())


def create_vault_key(path: str | Path) -> None:
    """Create an external 0600 key file; refuse to replace an existing key."""
    key_path = Path(path)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(os.urandom(FollowerVault.KEY_BYTES))
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try:
            key_path.unlink()
        except OSError:
            pass
        raise
