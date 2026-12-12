import base64
import json
import sqlite3

import pytest

from live import google_drive_backup as drive


def test_drive_config_is_encrypted_and_round_trips(tmp_path, monkeypatch):
    key_path = tmp_path / "vault.key"
    key_path.write_bytes(b"k" * 32)
    config_path = tmp_path / "drive.enc"
    monkeypatch.setenv("FOLLOWER_VAULT_KEY_FILE", str(key_path))
    config = {"client_id": "client-id", "client_secret": "private-secret",
              "refresh_token": "refresh-private",
              "backup_key": base64.b64encode(b"b" * 32).decode()}
    drive.save_config(config, config_path)
    raw = config_path.read_text()
    assert "private-secret" not in raw
    assert "refresh-private" not in raw
    assert drive.load_config(config_path) == config


def test_drive_setup_token_is_admin_bound_and_single_use(tmp_path, monkeypatch):
    key_path = tmp_path / "vault.key"
    key_path.write_bytes(b"k" * 32)
    config_path = tmp_path / "drive.enc"
    token_path = tmp_path / "setup-tokens.json"
    monkeypatch.setenv("FOLLOWER_VAULT_KEY_FILE", str(key_path))
    monkeypatch.setenv("GOOGLE_DRIVE_BACKUP_CONFIG", str(config_path))
    monkeypatch.setenv("GOOGLE_DRIVE_SETUP_TOKEN_FILE", str(token_path))
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    link = drive.issue_setup_link("12345", "https://bot.example", now=1000)
    token = link.split("#token=", 1)[1]
    config = {"client_id": "client-id", "client_secret": "secret",
              "refresh_token": "refresh",
              "backup_key": base64.b64encode(b"z" * 32).decode()}
    monkeypatch.setattr(drive, "_access_token", lambda _config: "access")
    monkeypatch.setattr(drive, "_find_or_create_folder", lambda _token: "folder-id")
    monkeypatch.setattr(drive.time, "time", lambda: 1001)
    drive.configure_from_setup(token, config)
    assert drive.load_config() == config
    with pytest.raises(drive.DriveBackupError):
        drive.configure_from_setup(token, config)


def test_wallet_snapshot_is_consistent_and_authenticated(tmp_path):
    db_path = tmp_path / "wallet.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE wallets(user_id TEXT PRIMARY KEY, balance_units INTEGER)")
        db.execute("INSERT INTO wallets VALUES ('123', 4500000000)")
    encrypted = drive._encrypted_snapshot(db_path, b"x" * 32)
    restored_bytes = drive.decrypt_snapshot(encrypted, b"x" * 32)
    restored_path = tmp_path / "restored.sqlite3"
    restored_path.write_bytes(restored_bytes)
    with sqlite3.connect(restored_path) as db:
        assert db.execute("SELECT * FROM wallets").fetchone() == ("123", 4500000000)
    with pytest.raises(drive.DriveBackupError):
        drive.decrypt_snapshot(encrypted, b"y" * 32)


def test_backup_uploads_only_authenticated_ciphertext(tmp_path, monkeypatch):
    key_path = tmp_path / "vault.key"
    key_path.write_bytes(b"k" * 32)
    database = tmp_path / "wallet.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE wallets(user_id TEXT, balance_units INTEGER)")
        db.execute("INSERT INTO wallets VALUES ('42', 1234567890)")
    monkeypatch.setenv("FOLLOWER_VAULT_KEY_FILE", str(key_path))
    monkeypatch.setenv("GOOGLE_DRIVE_BACKUP_CONFIG", str(tmp_path / "drive.enc"))
    backup_key = b"r" * 32
    drive.save_config({"client_id": "id", "client_secret": "secret",
                       "refresh_token": "refresh",
                       "backup_key": base64.b64encode(backup_key).decode()})
    uploaded = {}
    monkeypatch.setattr(drive, "_access_token", lambda _config: "access")
    monkeypatch.setattr(drive, "_find_or_create_folder", lambda _token: "folder")
    monkeypatch.setattr(drive, "_multipart_upload",
                        lambda _token, _folder, name, payload:
                        uploaded.update(name=name, payload=payload) or "file-id")
    monkeypatch.setattr(drive, "_prune", lambda *_args: None)
    drive.backup_wallet(database)
    assert uploaded["name"].startswith("v14_copier_wallet_")
    assert b"1234567890" not in uploaded["payload"]
    restored = drive.decrypt_snapshot(uploaded["payload"], backup_key)
    copy = tmp_path / "copy.sqlite3"
    copy.write_bytes(restored)
    with sqlite3.connect(copy) as db:
        assert db.execute("SELECT balance_units FROM wallets WHERE user_id='42'").fetchone() == (1234567890,)


def test_wrong_admin_cannot_issue_drive_link(monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    with pytest.raises(drive.DriveBackupError):
        drive.issue_setup_link("54321", "https://bot.example")
