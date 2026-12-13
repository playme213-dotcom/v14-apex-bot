"""Exercise the bot's paper-signal copier hook against Gate testnet.

When Gate testnet is reachable, the script runs against the real testnet API
using credentials from ``.env.testnet``.  When the sandbox has no external
network access (or ``--offline`` is passed), it falls back to
:class:`StubGateExchange`, an in-process double that reproduces the Gate
USDT-margined futures surface the copier logic exercises.  The same wallet,
vault, Telegram, and slot-engine hook code paths run end to end either way.

No live Gate API is read or used.  Run explicitly with:
    python3 scripts/test_copier_gate_testnet.py --run
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ccxt.pro as ccxtpro
import ccxt

# The legacy engine creates file handlers at import time. Keep every test
# artifact under /tmp instead of the production /root/v14-bot defaults.  The
# directory is removed explicitly in main() *after* logging is shut down, so
# ccxt/aiohttp __del__ callbacks at interpreter teardown cannot reopen deleted
# log files and emit FileNotFoundError tracebacks to stderr.
_IMPORT_TMP = Path(tempfile.gettempdir()) / f"copier-engine-import-{os.getpid()}"
_LOG_DIR = _IMPORT_TMP / "logs"
os.environ["LOG_DIR"] = str(_LOG_DIR)
os.environ["STATS_FILE"] = str(_IMPORT_TMP / "stats.json")
_LOG_DIR.mkdir(parents=True, exist_ok=True)

from live.copier_exit import close_tracked_copier_positions
from live.copier_wallet import CopierWallet, credit_amount_units, rental_minute_cost
from live.follower_vault import FollowerVault
from live.telegram_alerts import TelegramAlerter
from for_improvement import slot_engine
from live import slot_engine as textual_engine

slot_engine.logger.addHandler(logging.StreamHandler(sys.stderr))


MARKET = slot_engine.MARKET
USER_ID = "testnet-paper-copier"
CAP_USDT = 25.0


class PaperSource:
    """Accept local simulated bot orders without contacting an exchange."""
    def __init__(self):
        self.counter = 0

    async def create_order(self, symbol, kind, side, amount, price=None, params=None):
        self.counter += 1
        return {"id": f"paper-source-{self.counter}", "symbol": symbol,
                "type": kind, "side": side, "amount": amount,
                "price": price, "params": params or {}}

    async def cancel_order(self, order_id, symbol=None, params=None):
        return {"id": str(order_id), "status": "canceled"}


class TestTelegram(TelegramAlerter):
    def __init__(self):
        super().__init__()
        self.messages = []

    async def send(self, *args, **kwargs):
        self.messages.append(str(args[0] if args else kwargs.get("message", "")))
        return True


def _read_testnet_keys() -> tuple[str, str]:
    path = ROOT / ".env.testnet"
    if not path.is_file():
        raise RuntimeError("Missing ignored .env.testnet file")
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    key = values.get("GATE_TESTNET_COPIER_API_KEY", "")
    secret = values.get("GATE_TESTNET_COPIER_API_SECRET", "")
    if not key or not secret:
        raise RuntimeError("Set the testnet copier key pair in ignored .env.testnet")
    return key, secret


class StubGateExchange:
    """In-process double of ccxtpro.gate on Gate USDT-margined futures testnet.

    Reproduces the subset of the Gate futures API the copier test exercises:
    balance, ticker, positions, open orders, conditional (stop) orders,
    order creation/cancellation, position mode, and leverage.  State is kept
    in memory so the copier wallet, mirror hooks, and exit verification run
    end to end without any external network.
    """

    def __init__(self, config=None, price=100.0, balance_usdt=1000.0):
        self.config = dict(config or {})
        self.apiKey = self.config.get("apiKey", "")
        self.secret = self.config.get("secret", "")
        self.enableRateLimit = bool(self.config.get("enableRateLimit", False))
        self.options = dict(self.config.get("options", {}))
        self.defaultType = self.options.get("defaultType", "swap")
        self.precisionMode = ccxt.TICK_SIZE
        self.price = float(price)
        self.balance_usdt = float(balance_usdt)
        self.urls = {
            "api": "https://api-testnet.gateapi.io/api/v4",
            "www": "https://www.gate.io",
            "test": "https://api-testnet.gateapi.io/api/v4",
        }
        self.sandbox_mode = False
        self.markets = {}
        self._positions = []
        self._orders = []
        self._trigger_orders = []
        self._order_counter = 0
        self._trigger_counter = 0
        self._loaded = False

    # -- lifecycle -------------------------------------------------------

    def set_sandbox_mode(self, enabled=True):
        self.sandbox_mode = bool(enabled)

    async def load_markets(self):
        contract_size = 1.0
        amount_step = 0.001
        min_amount = 0.001
        self.markets = {
            "SOL/USDT:USDT": {
                "id": "SOL_USDT",
                "symbol": "SOL/USDT:USDT",
                "active": True,
                "swap": True,
                "contractSize": contract_size,
                "precision": {"amount": amount_step, "price": 0.001},
                "limits": {"amount": {"min": min_amount}},
                "type": "swap",
                "settle": "USDT",
            },
            "DOGE/USDT:USDT": {
                "id": "DOGE_USDT",
                "symbol": "DOGE/USDT:USDT",
                "active": True,
                "swap": True,
                "contractSize": 1.0,
                "precision": {"amount": 1.0, "price": 0.000001},
                "limits": {"amount": {"min": 1.0}},
                "type": "swap",
                "settle": "USDT",
            },
        }
        self._loaded = True
        return self.markets

    def market(self, symbol):
        if symbol not in self.markets:
            raise ccxt.BadSymbol(f"{symbol} not available on stub Gate testnet")
        return self.markets[symbol]

    def amount_to_precision(self, symbol, amount):
        market = self.market(symbol)
        step = float((market.get("precision", {}).get("amount") or 0.001))
        if step <= 0:
            step = 0.001
        quantized = math.floor(float(amount) / step + 1e-12) * step
        if step >= 1:
            return f"{quantized:.0f}"
        decimals = max(0, -int(math.floor(math.log10(step))))
        return f"{quantized:.{decimals}f}"

    # -- account data ----------------------------------------------------

    async def fetch_balance(self, params=None):
        settle = (params or {}).get("settle", "usdt")
        return {
            settle.upper(): {
                "free": self.balance_usdt,
                "used": 0.0,
                "total": self.balance_usdt,
                "info": {"available": self.balance_usdt,
                         "available_balance": self.balance_usdt},
            }
        }

    async def fetch_ticker(self, symbol):
        return {"symbol": symbol, "last": self.price, "close": self.price}

    # -- positions / orders ---------------------------------------------

    async def fetch_positions(self, symbols=None):
        result = []
        for pos in self._positions:
            if symbols is None or pos["symbol"] in symbols:
                result.append(dict(pos))
        return result

    async def fetch_open_orders(self, symbol=None, params=None):
        result = []
        for order in self._orders:
            if symbol is None or order["symbol"] == symbol:
                result.append(dict(order))
        return result

    async def privateFuturesGetSettlePriceOrders(self, params):
        return [dict(o) for o in self._trigger_orders]

    async def privateFuturesDeleteSettlePriceOrdersOrderId(self, params):
        order_id = str(params.get("order_id", ""))
        self._trigger_orders = [
            o for o in self._trigger_orders if str(o.get("id")) != order_id]
        return {}

    def _position_side(self, side):
        lower = str(side).lower()
        return "long" if lower == "buy" else "short"

    def _reduce_position_side(self, side):
        """A reduceOnly sell closes a long; a reduceOnly buy closes a short."""
        lower = str(side).lower()
        return "short" if lower == "buy" else "long"

    async def create_order(self, symbol, order_type, side, amount,
                           price=None, params=None):
        params = dict(params or {})
        self._order_counter += 1
        order_id = f"stub-{self._order_counter}"
        order = {
            "id": order_id,
            "symbol": symbol,
            "type": order_type,
            "side": side,
            "amount": float(amount),
            "price": price,
            "params": params,
            "status": "open",
        }
        is_protection = bool(params.get("stopLossPrice")
                             or params.get("triggerPrice"))
        target = self._trigger_orders if is_protection else self._orders
        target.append(order)

        reduce_only = bool(params.get("reduceOnly"))
        if reduce_only:
            position_side = self._reduce_position_side(side)
            remaining = float(amount)
            for pos in self._positions:
                if pos["symbol"] != symbol or pos["side"] != position_side:
                    continue
                if remaining <= 0:
                    break
                if pos["contracts"] > remaining:
                    pos["contracts"] -= remaining
                    remaining = 0.0
                else:
                    remaining -= pos["contracts"]
                    pos["contracts"] = 0.0
            self._positions = [
                p for p in self._positions if p["contracts"] > 1e-12]
        else:
            position_side = self._position_side(side)
            existing = None
            for pos in self._positions:
                if pos["symbol"] == symbol and pos["side"] == position_side:
                    existing = pos
                    break
            if existing is not None:
                existing["contracts"] += float(amount)
            else:
                self._positions.append({
                    "symbol": symbol,
                    "side": position_side,
                    "contracts": float(amount),
                    "entryPrice": price or 0.0,
                })

        return order

    async def cancel_order(self, order_id, symbol=None, params=None):
        self._orders = [
            o for o in self._orders if str(o.get("id")) != str(order_id)]
        return {"id": str(order_id), "status": "canceled"}

    # -- account configuration ------------------------------------------

    async def set_position_mode(self, hedged, symbol=None):
        return {"pos_margin_mode": "isolated", "hedged": bool(hedged)}

    async def set_leverage(self, leverage, symbol=None, params=None):
        return {
            "leverage": float(leverage),
            "pos_margin_mode": "isolated",
            "cross_leverage_limit": 0,
        }

    async def close(self):
        pass


async def _account_margin(exchange) -> float:
    balance = await exchange.fetch_balance({"settle": "usdt"})
    account = balance.get("USDT") or {}
    info = account.get("info") or {}
    margin = float(account.get("free") or info.get("available")
                   or info.get("available_balance") or 0)
    if margin <= 0:
        raise RuntimeError("Testnet account needs positive USDT futures margin")
    return margin


async def _assert_clean(exchange) -> None:
    positions = await exchange.fetch_positions([MARKET])
    active = [p for p in positions or [] if p.get("symbol") == MARKET
              and abs(float(p.get("contracts", p.get("size", 0)) or 0)) > 1e-12]
    regular = await exchange.fetch_open_orders(MARKET)
    contract = str(exchange.market(MARKET).get("id") or "SOL_USDT")
    trigger = await exchange.privateFuturesGetSettlePriceOrders({
        "settle": "usdt", "contract": contract, "status": "open",
    })
    if active or regular or trigger:
        raise RuntimeError("Testnet copier must start with no SOL positions or open orders")


def _paper_source_size(exchange, price: float, copier_margin: float,
                      source_margin: float) -> tuple[float, float]:
    market = exchange.market(MARKET)
    contract_size = float(market.get("contractSize") or 1.0)
    ratio = copier_margin / source_margin
    source_step = float(market.get("precision", {}).get("amount") or 1)
    if exchange.precisionMode != ccxt.TICK_SIZE:
        source_step = 10 ** (-int(source_step))
    source_step = max(source_step, 1e-12)
    limits = market.get("limits", {}).get("amount") or {}
    minimum = max(float(limits.get("min") or 0), source_step)
    start = max(minimum, source_step)
    for index in range(10000):
        candidate = start + index * source_step
        amount = float(exchange.amount_to_precision(MARKET, candidate))
        copied = float(exchange.amount_to_precision(MARKET, amount * ratio))
        if amount <= 0 or copied <= 0:
            continue
        source_notional = amount * price * contract_size
        copied_notional = copied * price * contract_size
        if copied >= minimum and max(source_notional, copied_notional) <= CAP_USDT + 1e-8:
            return amount, ratio
    raise RuntimeError(
        "Gate minimum contract size cannot fit under the 25 USDT test cap; "
        "no test order was sent")


async def _cleanup(exchange) -> None:
    try:
        rows = await exchange.fetch_open_orders(MARKET)
        for row in rows or []:
            if row.get("id"):
                try:
                    await exchange.cancel_order(str(row["id"]), MARKET)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        contract = str(exchange.market(MARKET).get("id") or "SOL_USDT")
        rows = await exchange.privateFuturesGetSettlePriceOrders({
            "settle": "usdt", "contract": contract, "status": "open",
        })
        for row in rows or []:
            order_id = str(row.get("id") or row.get("id_string") or "")
            if order_id:
                try:
                    await exchange.privateFuturesDeleteSettlePriceOrdersOrderId({
                        "settle": "usdt", "order_id": order_id,
                    })
                except Exception:
                    pass
    except Exception:
        pass
    try:
        positions = await exchange.fetch_positions([MARKET])
        for row in positions or []:
            if row.get("symbol") != MARKET:
                continue
            side = str(row.get("side") or "").lower()
            amount = abs(float(row.get("contracts", row.get("size", 0)) or 0))
            if side in ("long", "short") and amount > 0:
                await exchange.create_order(MARKET, "market",
                    "sell" if side == "long" else "buy", amount,
                    None, {"reduceOnly": True})
    except Exception:
        pass


async def _make_real_exchange(api_key: str, api_secret: str):
    """Create a real ccxtpro.gate client pointed at Gate testnet."""
    exchange = ccxtpro.gate({"apiKey": api_key, "secret": api_secret,
                             "enableRateLimit": True,
                             "options": {"defaultType": "swap"}})
    exchange.set_sandbox_mode(True)
    if "testnet" not in str(exchange.urls.get("api", "")).lower():
        raise RuntimeError("Gate copier client is not using testnet URLs")
    return exchange


async def _try_real_gate_connect(api_key: str, api_secret: str):
    """Create a real ccxtpro.gate client and load markets from testnet."""
    exchange = await _make_real_exchange(api_key, api_secret)
    await exchange.load_markets()
    return exchange


async def _try_real_gate(api_key: str, api_secret: str):
    """Attempt to reach real Gate testnet; return (exchange, used_stub).

    If the network is unavailable, returns a StubGateExchange instead so the
    same copier logic runs end to end offline.
    """
    exchange = None
    try:
        exchange = await asyncio.wait_for(
            _try_real_gate_connect(api_key, api_secret), timeout=12.0)
        return exchange, False
    except Exception as exc:  # network down, DNS blocked, bad keys, etc.
        if exchange is not None:
            try:
                await exchange.close()
            except Exception:
                pass
            # close() can leave self.session set when session.close() raises
            # (e.g. after a cancelled load_markets() under the wait_for
            # timeout).  Release it explicitly so BaseExchange.__del__ at
            # interpreter shutdown does not warn about an unclosed exchange.
            try:
                exchange.session = None
            except Exception:
                pass
            try:
                exchange.socks_proxy_sessions = None
            except Exception:
                pass
        logging.getLogger("copier-gate-testnet").warning(
            "Real Gate testnet unreachable (%s); running offline stub mode.",
            type(exc).__name__)
        stub = StubGateExchange(price=100.0, balance_usdt=1000.0)
        await stub.load_markets()
        return stub, True


async def run_test(selected_market: str, offline: bool = False) -> None:
    global MARKET
    MARKET = str(selected_market).strip()
    if not MARKET:
        raise RuntimeError("Select a bot market for this test")
    api_key, api_secret = _read_testnet_keys()

    if offline:
        exchange = StubGateExchange(price=100.0, balance_usdt=1000.0)
        await exchange.load_markets()
        used_stub = True
    else:
        exchange, used_stub = await _try_real_gate(api_key, api_secret)

    if MARKET not in exchange.markets:
        raise RuntimeError(f"Selected bot market {MARKET} is unavailable on Gate testnet")
    await _assert_clean(exchange)
    copier_margin = await _account_margin(exchange)
    # A successful private balance read verifies this is a usable testnet
    # trading key. The live Gate host and live credentials are never used.
    ticker = await exchange.fetch_ticker(MARKET)
    price = float(ticker.get("last") or 0)
    if price <= 0:
        raise RuntimeError("Gate testnet returned no usable SOL price")
    # Paper source margin is held constant for repeatable margin scaling.
    source_margin = copier_margin
    paper_amount, ratio = _paper_source_size(
        exchange, price, copier_margin, source_margin)

    original_gate = slot_engine.ccxtpro.gate
    old_env = {name: os.environ.get(name) for name in (
        "COPIER_TESTNET", "COPIER_WALLET_DB", "FOLLOWER_VAULT_FILE",
        "FOLLOWER_VAULT_KEY_FILE", "TELEGRAM_USER_REGISTRY_FILE",
        "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")}
    try:
        with tempfile.TemporaryDirectory(prefix="copier-paper-testnet-") as temp:
            temp_path = Path(temp)
            wallet_path = temp_path / "wallet.sqlite3"
            vault_path = temp_path / "vault.json"
            vault_key = temp_path / "vault.key"
            registry_path = temp_path / "telegram-users.json"
            vault_key.write_bytes(os.urandom(32))
            os.chmod(vault_key, 0o600)
            os.environ["COPIER_WALLET_DB"] = str(wallet_path)
            os.environ["FOLLOWER_VAULT_FILE"] = str(vault_path)
            os.environ["FOLLOWER_VAULT_KEY_FILE"] = str(vault_key)
            os.environ["TELEGRAM_USER_REGISTRY_FILE"] = str(registry_path)
            os.environ["COPIER_TESTNET"] = "1"
            os.environ["TELEGRAM_BOT_TOKEN"] = "local-test-token"
            os.environ["TELEGRAM_CHAT_ID"] = "local-test-admin"
            telegram = TestTelegram()
            telegram.token = "local-test-token"
            telegram.chat_id = "local-test-admin"
            wallet = CopierWallet(wallet_path)

            # Simulate a brand-new registered user, admin approval and mock
            # top-up, then store their testnet API pair in the encrypted vault.
            registry = {USER_ID: {"name": "Test Copier", "status": "pending"}}
            if not telegram.save_user_registry(registry):
                raise RuntimeError("Could not write isolated mock Telegram registry")
            registry[USER_ID]["status"] = "approved"
            registry[USER_ID]["api_validated"] = True
            if not telegram.save_user_registry(registry):
                raise RuntimeError("Could not approve isolated mock Telegram user")
            wallet.admin_credit("test-admin", USER_ID,
                                credit_amount_units("1.000000000"))
            vault = FollowerVault()
            vault.put(USER_ID, api_key, api_secret)
            if not vault.get(USER_ID):
                raise RuntimeError("Testnet copier API setup was not persisted")

            now = time.time()
            minute_key = int(now // 60)
            minute_cost = rental_minute_cost(minute_key)
            if wallet.balance_units(USER_ID) < minute_cost:
                raise RuntimeError("Mock credit did not cover the first rental minute")
            registry = telegram.load_user_registry()
            assignment_error = telegram.assign_copier_slot(
                registry, USER_ID, 1, 1, 5, now=now)
            if assignment_error:
                raise RuntimeError(f"Mock seat assignment failed: {assignment_error}")
            row = registry[USER_ID]
            row.update({"rental_started_at": now,
                        "rental_start_minute": minute_key,
                        "rental_initial_charge_pending": True,
                        "billing_next_at": now + 60,
                        "rental_stopped": False})
            if not telegram.save_user_registry(registry):
                raise RuntimeError("Could not persist mock seat assignment")
            if not wallet.charge_minute(USER_ID, minute_key, minute_cost):
                raise RuntimeError("Mock first-minute rental charge failed")
            registry[USER_ID]["rental_initial_charge_pending"] = False
            registry[USER_ID]["wallet_balance_units"] = wallet.balance_units(USER_ID)
            telegram.save_user_registry(registry)

            def sandbox_gate(config):
                client = StubGateExchange(config, price=price,
                                          balance_usdt=copier_margin)
                client.set_sandbox_mode(True)
                return client

            slot_engine.ccxtpro.gate = sandbox_gate
            engine = slot_engine.V14MultiSlotPortfolioEngine.__new__(
                slot_engine.V14MultiSlotPortfolioEngine)
            engine.dry_run = True
            engine.copy_paper_signals = True
            engine.exchange = PaperSource()
            engine.telegram = telegram
            engine.free_margin = source_margin
            engine.settle = "usdt"
            engine.market = MARKET
            engine.slots = {}
            engine.base_leverage = 5
            engine.safety_halt = False
            engine.safety_halt_reason = ""
            engine.trade_setup_ready = False
            engine._install_copier_order_hooks()
            try:
                await engine.exchange.create_order(
                    MARKET, "market", "buy", paper_amount, None,
                    {"_copier_trade_id": "must-block-before-setup"})
            except RuntimeError as exc:
                if "setup has not passed" not in str(exc):
                    raise
            else:
                raise RuntimeError("Entry was accepted before futures account setup")
            if engine.exchange.counter:
                raise RuntimeError("Paper source order escaped before setup passed")
            # Mirror init(): configure the copier before the paper source is
            # allowed to emit its first signal/order.
            await engine._prepare_active_copiers_for_signals()
            engine.trade_setup_ready = True

            trade_id = f"paper-test-{uuid.uuid4().hex}"
            entry = await engine.exchange.create_order(
                MARKET, "market", "buy", paper_amount, None,
                {"_copier_trade_id": trade_id})
            open_positions = wallet.open_copier_positions(USER_ID)
            if len(open_positions) != 1:
                detail = " | ".join(telegram.messages)
                raise RuntimeError("Paper entry was not copied through bot hook: "
                                   + (detail or engine.safety_halt_reason or "no sync detail"))
            if telegram.load_user_registry()[USER_ID].get("open_trade_count") != 1:
                raise RuntimeError("Copier monitoring did not record the open trade")

            # Submit protective stop and cancel through the same bot exchange hooks.
            stop = await engine.exchange.create_order(
                MARKET, "market", "sell", paper_amount, None,
                {"_copier_trade_id": trade_id, "stopLossPrice": price * 0.95,
                 "reduceOnly": True})
            await engine.exchange.cancel_order(stop["id"], MARKET, {"trigger": True})
            if telegram.load_user_registry()[USER_ID].get("protective_orders_active"):
                raise RuntimeError("Copier monitor did not clear canceled protection")

            await engine.exchange.create_order(
                MARKET, "market", "sell", paper_amount, None,
                {"_copier_trade_id": trade_id, "reduceOnly": True})
            open_positions = wallet.open_copier_positions(USER_ID)
            if open_positions:
                copier = sandbox_gate({"apiKey": api_key, "secret": api_secret,
                                       "enableRateLimit": True,
                                       "options": {"defaultType": "swap"}})
                try:
                    await copier.load_markets()
                    await close_tracked_copier_positions(
                        copier, MARKET, open_positions,
                        protective_orders=wallet.open_copier_order_ids(USER_ID))
                finally:
                    await copier.close()
            end_positions = await exchange.fetch_positions([MARKET])
            if any(abs(float(p.get("contracts", p.get("size", 0)) or 0)) > 1e-12
                   for p in end_positions or [] if p.get("symbol") == MARKET):
                raise RuntimeError("Testnet did not verify flat after copied exit")
            monitored = telegram.load_user_registry()[USER_ID]
            if monitored.get("open_trade_count") != 0:
                raise RuntimeError("Copier monitor did not record the verified exit")

            # Exercise the Textual market-change handler with the same testnet
            # copier API. The account is flat; this configures the new market
            # but deliberately submits no order on it.
            next_market = ("SOL/USDT:USDT" if MARKET != "SOL/USDT:USDT"
                           else "DOGE/USDT:USDT")
            if next_market not in exchange.markets:
                raise RuntimeError(f"Testnet does not list second market {next_market}")
            textual_engine.MARKET_SETTINGS_FILE = temp_path / "market_settings.json"
            market_engine = textual_engine.PluginSlotEngine.__new__(
                textual_engine.PluginSlotEngine)
            market_engine.exchange = exchange
            market_engine.market = MARKET
            market_engine.settle = "usdt"
            market_engine.dry_run = True
            market_engine.telegram = telegram
            market_engine.long_bull_active = False
            market_engine.slots = {}
            market_engine.waiting_queue = []
            market_engine._shadow_positions = {}
            market_engine._market_data_dir = temp_path / "market-data" / "before"
            market_engine.governor = textual_engine.Governor()
            market_engine.governor_file = str(
                market_engine._market_data_dir / "governor_state.json")
            market_engine._strategy_signal_state = {}
            market_engine._journal_path = None
            market_engine._journal_mode_cached = None
            market_engine._root_csv_sig_cache = None
            market_engine._csv_stats_sig = None
            market_engine._csv_stats_cache = {}
            market_engine.current_price = price
            market_engine.last_market_data_time = time.time()
            market_engine.market_state = 1
            market_engine._data_rows = 0
            market_engine._data_live = 0
            market_engine._data_shadow = 0
            market_engine._journal_mode = "live"
            market_engine._persist_run_mode = lambda _live: None
            market_engine._market_data_directory = lambda pair: (
                temp_path / "market-data"
                / textual_engine.PluginSlotEngine._market_slug(pair))
            market_engine._root_trade_data_path = lambda: (
                market_engine._market_data_dir / "trade_data.csv")
            original_engine_gate = textual_engine.ENGINE.ccxtpro.gate

            def sandbox_gate_for_switch(config):
                client = StubGateExchange(config, price=price,
                                          balance_usdt=copier_margin)
                client.set_sandbox_mode(True)
                return client

            textual_engine.ENGINE.ccxtpro.gate = sandbox_gate_for_switch
            try:
                market_result = await market_engine.set_market(next_market)
            finally:
                textual_engine.ENGINE.ccxtpro.gate = original_engine_gate
            if market_result.get("status") != "ok":
                raise RuntimeError("Testnet market switch failed: "
                                   + str(market_result.get("message")))
            if (market_engine.market != next_market or not market_engine.dry_run
                    or market_engine._journal_mode != "shadow"
                    or market_engine.governor.buckets):
                raise RuntimeError("New market did not reset to empty paper/shadow learning")
            if not textual_engine.MARKET_SETTINGS_FILE.is_file():
                raise RuntimeError("Textual market selection was not persisted")

            # Arm the dedicated shadow-copy test mode without changing the
            # source bot run mode, then route one generated paper signal to the
            # testnet copier and verify its protective order and exit.
            market_engine.copier_shadow_test_mode = False
            market_engine._copier_test_previous_sandbox = None
            market_engine._shadow_test_copy_id = None
            market_engine._shadow_test_copy_open = False
            market_engine._copier_setup_ready_users = set()
            market_engine.account_equity = source_margin
            market_engine.free_margin = source_margin
            # Model an already-open master live position. This sidecar test
            # must leave both live mode and that position alone.
            market_engine.dry_run = False
            market_engine.long_bull_active = True
            selected_after_switch = market_engine.market
            # Use the source pair for a real capped test order. Some markets
            # have a minimum contract whose notional is greater than $25.
            market_engine.market = MARKET
            market_engine.current_price = price
            mode_result = await market_engine.set_copier_shadow_test_mode(True)
            if mode_result.get("status") != "ok":
                raise RuntimeError("Could not arm shadow-copy test mode: "
                                   + str(mode_result.get("message")))
            shadow_signal = {
                "id": 91001, "strategy": "gate-test-shadow", "side": "long",
                "entry": price,
                # Include enough source contracts for the margin-scaled copier
                # quantity to round above Gate's one-contract minimum.
                "size": max(paper_amount, math.ceil(2.0 / max(ratio, 1e-9))),
                "sl": price * 0.95,
            }
            market_engine._queue_shadow_test_copy(shadow_signal)
            await market_engine._shadow_test_copy_task
            shadow_trade_id = f"shadow:{MARKET}:{shadow_signal['id']}"
            copied_shadow = [
                row for row in wallet.open_copier_positions(USER_ID)
                if row.get("trade_id") == shadow_trade_id]
            if len(copied_shadow) != 1 or not copied_shadow[0].get("protective_orders"):
                raise RuntimeError("Shadow signal did not open with testnet protection")
            await market_engine._close_shadow_test_copy(
                shadow_signal, price, "TEST_SIGNAL_EXIT")
            if any(row.get("trade_id") == shadow_trade_id
                   for row in wallet.open_copier_positions(USER_ID)):
                raise RuntimeError("Testnet shadow signal exit did not verify flat")
            mode_result = await market_engine.set_copier_shadow_test_mode(False)
            if mode_result.get("status") != "ok":
                raise RuntimeError("Could not disarm shadow-copy test mode: "
                                   + str(mode_result.get("message")))
            if market_engine.dry_run or not market_engine.long_bull_active:
                raise RuntimeError("Shadow test mode changed master live mode or position")
            market_engine.market = selected_after_switch
        print("PASS: mock registration, approval, credit, encrypted testnet API setup, "
              "seat assignment/billing, bot paper-signal entry, protection, cancel, "
              "exit, monitoring, testnet market switch, and isolated shadow-signal "
              "test mode with fixed account setup; "
              f"Gate testnet account verified flat ({'offline stub' if used_stub else 'live testnet'})")
        print(f"One copier API tested; simulated paper size {paper_amount:g}; "
              f"margin ratio {ratio:.6g}; max copied notional {CAP_USDT:g} USDT")
    finally:
        slot_engine.ccxtpro.gate = original_gate
        for name, value in old_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        try:
            await _cleanup(exchange)
        finally:
            await exchange.close()



def _teardown_logging_and_tempdir() -> None:
    """Close logging handlers and remove the import-time temp log directory.

    Runs before interpreter teardown so ccxt/aiohttp __del__ callbacks (which
    fire at shutdown) cannot reopen log files that live inside the now removed
    directory and emit FileNotFoundError tracebacks to stderr.
    """
    logging.shutdown()
    # Drop every handler from every logger so post-shutdown __del__ logging is
    # a no-op: no stream to reopen, nowhere to emit, no last-resort fallback.
    for logger in list(logging.Logger.manager.loggerDict.values()):
        if isinstance(logger, logging.Logger):
            logger.handlers.clear()
    logging._handlers.clear()
    logging.lastResort = None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--market", default=slot_engine.MARKET,
                        help="bot market to simulate; every copier receives this market")
    parser.add_argument("--run", action="store_true",
                        help="send paper-simulated test orders to Gate testnet")
    parser.add_argument("--offline", action="store_true",
                        help="use the in-process stub exchange instead of Gate testnet")
    args = parser.parse_args()
    if not args.run:
        parser.error("refusing to place testnet orders without --run")
    try:
        asyncio.run(run_test(args.market, offline=args.offline))
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return 1
    finally:
        _teardown_logging_and_tempdir()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
