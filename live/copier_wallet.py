"""Small SQLite credit ledger for copier rental payments and hourly charges."""
from __future__ import annotations

import os
import sqlite3
import time
import json
import urllib.request
from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from pathlib import Path


DEFAULT_DB = "state/copier_wallet.sqlite3"
RENTAL_RATE_UNITS_PER_HOUR = 8_200_000


def rental_minute_cost(minute_key: int) -> int:
    """Prorate 0.0082 credits exactly across 60 minute debits."""
    key = int(minute_key)
    if key < 0:
        raise WalletError("invalid minute key")
    rate = RENTAL_RATE_UNITS_PER_HOUR
    return ((key + 1) * rate // 60) - (key * rate // 60)


class WalletError(ValueError):
    pass


class CopierWallet:
    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = Path(path or os.getenv("COPIER_WALLET_DB", DEFAULT_DB))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS wallets (
                    user_id TEXT PRIMARY KEY,
                    balance_units INTEGER NOT NULL DEFAULT 0 CHECK(balance_units >= 0)
                );
                CREATE TABLE IF NOT EXISTS deposits (
                    txid TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    amount_units INTEGER NOT NULL CHECK(amount_units > 0),
                    amount_sun INTEGER NOT NULL CHECK(amount_sun > 0),
                    trx_usdt REAL NOT NULL CHECK(trx_usdt > 0),
                    block_number INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS charges (
                    user_id TEXT NOT NULL,
                    minute_key INTEGER NOT NULL,
                    amount_units INTEGER NOT NULL CHECK(amount_units > 0),
                    PRIMARY KEY(user_id, minute_key)
                );
            """)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        return db

    def balance_units(self, user_id: object) -> int:
        with closing(self._connect()) as db:
            row = db.execute("SELECT balance_units FROM wallets WHERE user_id=?",
                              (str(user_id),)).fetchone()
            return int(row[0]) if row else 0

    def credit_deposit(self, user_id: object, txid: str, amount_sun: int,
                       trx_usdt: float, block_number: int) -> int:
        """Credit a confirmed deposit once; units are USD nanodollars."""
        if (not txid or isinstance(amount_sun, bool) or amount_sun <= 0
                or trx_usdt <= 0 or block_number <= 0):
            raise WalletError("invalid deposit")
        try:
            amount_units = int((Decimal(amount_sun) * Decimal(str(trx_usdt))
                                * Decimal(1000)).to_integral_value(rounding=ROUND_DOWN))
        except (InvalidOperation, ValueError) as exc:
            raise WalletError("invalid TRX/USDT quote") from exc
        if amount_units <= 0:
            raise WalletError("deposit is below the minimum credit amount")
        uid = str(user_id)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO deposits VALUES (?, ?, ?, ?, ?, ?)",
                           (txid.lower(), uid, amount_units, amount_sun,
                            float(trx_usdt), int(block_number)))
                db.execute("INSERT INTO wallets(user_id,balance_units) VALUES (?,?) "
                           "ON CONFLICT(user_id) DO UPDATE SET "
                           "balance_units=balance_units+excluded.balance_units",
                           (uid, amount_units))
                db.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                db.execute("ROLLBACK")
                raise WalletError("transaction hash was already credited") from exc
            except Exception:
                db.execute("ROLLBACK")
                raise
        return amount_units

    def charge_minute(self, user_id: object, minute_key: int,
                      amount_units: int) -> bool:
        """Charge one active rental minute once; false means insufficient balance."""
        uid = str(user_id)
        if not uid or int(minute_key) < 0 or int(amount_units) <= 0:
            raise WalletError("invalid minute charge")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute("SELECT 1 FROM charges WHERE user_id=? AND minute_key=?",
                              (uid, int(minute_key))).fetchone():
                    db.execute("COMMIT")
                    return True
                row = db.execute("SELECT balance_units FROM wallets WHERE user_id=?",
                                 (uid,)).fetchone()
                if not row or int(row[0]) < int(amount_units):
                    db.execute("ROLLBACK")
                    return False
                db.execute("UPDATE wallets SET balance_units=balance_units-? WHERE user_id=?",
                           (int(amount_units), uid))
                db.execute("INSERT INTO charges VALUES (?,?,?)",
                           (uid, int(minute_key), int(amount_units)))
                db.execute("COMMIT")
                return True
            except Exception:
                db.execute("ROLLBACK")
                raise


def fetch_trx_usdt_price(*, opener=None, now: float | None = None) -> float:
    """Fetch a fresh public TRX/USD quote; reject stale or malformed data."""
    return fetch_trx_prices(opener=opener, now=now)[0]


def fetch_trx_prices(*, opener=None, now: float | None = None) -> tuple[float, float]:
    """Return fresh TRX/USD and TRX/PHP quotes from the same price snapshot."""
    url = ("https://api.coingecko.com/api/v3/simple/price?ids=tron"
           "&vs_currencies=usd%2Cphp&include_last_updated_at=true")
    fetch = opener or urllib.request.urlopen
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with fetch(request, timeout=8) as response:
            payload = json.loads(response.read(32_769).decode("utf-8"))
        row = payload["tron"]
        price_usd = float(row["usd"])
        price_php = float(row["php"])
        updated_at = int(row["last_updated_at"])
    except Exception as exc:
        raise WalletError("TRX/USDT price quote unavailable") from exc
    current = time.time() if now is None else float(now)
    if (price_usd <= 0 or price_php <= 0 or updated_at <= 0 or updated_at > current + 30
            or current - updated_at > 300):
        raise WalletError("TRX/USDT price quote is stale or invalid")
    return price_usd, price_php
