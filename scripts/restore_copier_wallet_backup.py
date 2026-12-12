#!/usr/bin/env python3
"""Decrypt and validate a downloaded V14 copier wallet backup."""
from __future__ import annotations

import argparse
import os
import sqlite3
import tempfile
from pathlib import Path

from live.google_drive_backup import decrypt_snapshot


def restore(encrypted: Path, key_file: Path, destination: Path,
           replace_existing: bool = False) -> None:
    if destination.exists() and not replace_existing:
        raise RuntimeError(f"{destination} already exists; stop the bot and pass --replace after confirming the restore target.")
    key = key_file.read_bytes()
    plaintext = decrypt_snapshot(encrypted.read_bytes(), key)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix=".wallet-restore-", dir=destination.parent)
    os.fchmod(fd, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(plaintext)
            stream.flush()
            os.fsync(stream.fileno())
        with sqlite3.connect(temp_name) as db:
            integrity = db.execute("PRAGMA integrity_check").fetchone()
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"wallets", "deposits", "charges"}
        if integrity != ("ok",) or not required.issubset(tables):
            raise RuntimeError("Backup is not a valid copier wallet database; destination was not changed.")
        os.replace(temp_name, destination)
        os.chmod(destination, 0o600)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("encrypted_backup", type=Path,
                        help="encrypted .enc file downloaded from Drive")
    parser.add_argument("--key", type=Path,
                        default=Path.home() / ".config/v14-apex/copier-backup.key")
    parser.add_argument("--output", type=Path, default=Path("state/copier_wallet.sqlite3"))
    parser.add_argument("--replace", action="store_true",
                        help="replace an existing wallet database after stopping the bot")
    args = parser.parse_args()
    restore(args.encrypted_backup, args.key, args.output, args.replace)
    print(f"Verified wallet database restored to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
