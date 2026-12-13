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


def credit_amount_units(amount: str | Decimal) -> int:
    """Parse a positive credit amount into exact nanocredit ledger units."""
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, ValueError) as exc:
        raise WalletError("invalid credit amount") from exc
    if not value.is_finite() or value <= 0:
        raise WalletError("credit amount must be positive")
    units = value * Decimal(1_000_000_000)
    if units != units.to_integral_value():
        raise WalletError("credit amount supports at most 9 decimal places")
    amount_units = int(units)
    if amount_units > 9_223_372_036_854_775_807:
        raise WalletError("credit amount exceeds the wallet limit")
    return amount_units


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
                CREATE TABLE IF NOT EXISTS admin_credits (
                    adjustment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    amount_units INTEGER NOT NULL CHECK(amount_units > 0),
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS copier_positions (
                    user_id TEXT NOT NULL,
                    trade_id TEXT NOT NULL,
                    market TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('long','short')),
                    contracts REAL NOT NULL CHECK(contracts > 0),
                    protective_orders TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'open',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(user_id, trade_id)
                );
                CREATE TABLE IF NOT EXISTS copier_mirror_ratios (
                    user_id TEXT NOT NULL,
                    market TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('long','short')),
                    trade_id TEXT NOT NULL,
                    ratio REAL NOT NULL CHECK(ratio > 0),
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(user_id, market, side, trade_id)
                );
                CREATE TABLE IF NOT EXISTS copier_order_map (
                    user_id TEXT NOT NULL,
                    source_order_id TEXT NOT NULL,
                    follower_order_id TEXT NOT NULL,
                    market TEXT NOT NULL,
                    needs_cancel INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(user_id, source_order_id)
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

    def admin_credit(self, admin_id: object, user_id: object,
                     amount_units: int) -> int:
        """Add an administrator-authorized credit adjustment atomically."""
        admin = str(admin_id).strip()
        uid = str(user_id).strip()
        if (not admin or admin == "None" or not uid or uid == "None"
                or isinstance(amount_units, bool) or int(amount_units) <= 0):
            raise WalletError("invalid administrator credit")
        units = int(amount_units)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO wallets(user_id,balance_units) VALUES (?,?) "
                           "ON CONFLICT(user_id) DO UPDATE SET "
                           "balance_units=balance_units+excluded.balance_units",
                           (uid, units))
                db.execute("INSERT INTO admin_credits(admin_id,user_id,amount_units,created_at) "
                           "VALUES (?,?,?,?)", (admin, uid, units, time.time()))
                balance = int(db.execute(
                    "SELECT balance_units FROM wallets WHERE user_id=?", (uid,)
                ).fetchone()[0])
                db.execute("COMMIT")
                return balance
            except Exception:
                db.execute("ROLLBACK")
                raise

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

    def record_copier_position(self, user_id: object, trade_id: str, market: str,
                               side: str, contracts: float,
                               protective_orders: list[str] | None = None) -> None:
        import math
        try:
            amount = float(contracts)
        except (TypeError, ValueError, OverflowError) as exc:
            raise WalletError("invalid tracked copier position") from exc
        trade_id = str(trade_id).strip()
        market = str(market).strip()
        if (not trade_id or not market or side not in ("long", "short")
                or not math.isfinite(amount) or amount <= 0
                or (protective_orders is not None
                    and not isinstance(protective_orders, list))):
            raise WalletError("invalid tracked copier position")
        order_ids = []
        for order in protective_orders or []:
            order_id = str(order.get("id") or "").strip() if isinstance(order, dict) else str(order).strip()
            if not order_id:
                raise WalletError("invalid tracked protective order")
            order_ids.append(order_id)
        with closing(self._connect()) as db:
            db.execute("INSERT INTO copier_positions VALUES (?,?,?,?,?,?,?,?) "
                       "ON CONFLICT(user_id,trade_id) DO UPDATE SET "
                       "market=excluded.market, side=excluded.side, contracts=excluded.contracts, "
                       "protective_orders=excluded.protective_orders, "
                       "status='open', updated_at=excluded.updated_at",
                       (str(user_id), str(trade_id), str(market), side,
                        amount, json.dumps(order_ids),
                        "open", time.time()))

    def open_copier_positions(self, user_id: object) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT trade_id,market,side,contracts,protective_orders "
                              "FROM copier_positions WHERE user_id=? AND status='open'",
                              (str(user_id),)).fetchall()
        result = []
        for row in rows:
            try:
                orders = json.loads(row["protective_orders"])
                if not isinstance(orders, list) or any(not isinstance(order, str) or not order
                                                        for order in orders):
                    raise ValueError("invalid protective order list")
                result.append({"trade_id": row["trade_id"], "market": row["market"],
                               "side": row["side"], "contracts": float(row["contracts"]),
                               "protective_orders": orders})
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise WalletError("tracked copier position record is malformed") from exc
        return result

    def mark_copier_positions_closed(self, user_id: object,
                                     trade_ids: list[str]) -> None:
        if not trade_ids:
            return
        with closing(self._connect()) as db:
            db.executemany("UPDATE copier_positions SET status='closed',updated_at=? "
                           "WHERE user_id=? AND trade_id=?",
                           [(time.time(), str(user_id), str(trade_id))
                            for trade_id in trade_ids])

    def copier_ratio(self, user_id: object, market: str, side: str,
                     trade_id: str) -> float | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT ratio FROM copier_mirror_ratios "
                             "WHERE user_id=? AND market=? AND side=? AND trade_id=?",
                             (str(user_id), str(market), str(side), str(trade_id))).fetchone()
        return float(row[0]) if row else None

    def set_copier_ratio(self, user_id: object, market: str, side: str,
                         trade_id: str, ratio: float) -> None:
        import math
        value = float(ratio)
        if side not in ("long", "short") or not math.isfinite(value) or value <= 0:
            raise WalletError("invalid copier margin ratio")
        with closing(self._connect()) as db:
            db.execute("INSERT INTO copier_mirror_ratios VALUES (?,?,?,?,?,?) "
                       "ON CONFLICT(user_id,market,side,trade_id) DO UPDATE SET "
                       "ratio=excluded.ratio,updated_at=excluded.updated_at",
                       (str(user_id), str(market), side, str(trade_id), value, time.time()))

    def clear_copier_ratio(self, user_id: object, market: str, side: str,
                           trade_id: str) -> None:
        with closing(self._connect()) as db:
            db.execute("DELETE FROM copier_mirror_ratios "
                       "WHERE user_id=? AND market=? AND side=? AND trade_id=?",
                       (str(user_id), str(market), str(side), str(trade_id)))

    def clear_copier_ratios(self, user_id: object) -> None:
        with closing(self._connect()) as db:
            db.execute("DELETE FROM copier_mirror_ratios WHERE user_id=?", (str(user_id),))

    def map_copier_order(self, user_id: object, source_order_id: str,
                         follower_order_id: str, market: str,
                         needs_cancel: bool = False) -> None:
        if not source_order_id or not follower_order_id or not market:
            raise WalletError("invalid copier order mapping")
        with closing(self._connect()) as db:
            db.execute("INSERT INTO copier_order_map VALUES (?,?,?,?,?) "
                       "ON CONFLICT(user_id,source_order_id) DO UPDATE SET "
                       "follower_order_id=excluded.follower_order_id,market=excluded.market, "
                       "needs_cancel=excluded.needs_cancel",
                       (str(user_id), str(source_order_id), str(follower_order_id),
                        str(market), int(bool(needs_cancel))))

    def copier_order_id(self, user_id: object, source_order_id: str) -> str | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT follower_order_id FROM copier_order_map "
                             "WHERE user_id=? AND source_order_id=?",
                             (str(user_id), str(source_order_id))).fetchone()
        return str(row[0]) if row else None

    def unmap_copier_order(self, user_id: object, source_order_id: str) -> None:
        with closing(self._connect()) as db:
            db.execute("DELETE FROM copier_order_map WHERE user_id=? AND source_order_id=?",
                       (str(user_id), str(source_order_id)))

    def open_copier_order_ids(self, user_id: object) -> list[str]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT follower_order_id FROM copier_order_map "
                               "WHERE user_id=? AND needs_cancel=1", (str(user_id),)).fetchall()
        return [str(row[0]) for row in rows]

    def close_copier_order_mapping(self, user_id: object,
                                   follower_order_id: str) -> None:
        with closing(self._connect()) as db:
            db.execute("DELETE FROM copier_order_map "
                       "WHERE user_id=? AND follower_order_id=?",
                       (str(user_id), str(follower_order_id)))

    def clear_copier_orders(self, user_id: object) -> None:
        with closing(self._connect()) as db:
            db.execute("DELETE FROM copier_order_map WHERE user_id=?", (str(user_id),))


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
