"""Tests for dedicated dual-side sub-market sleeves."""

import asyncio
import json
import time
from types import SimpleNamespace

import pandas as pd
import pytest

import live.slot_engine as slot_engine
import live.copier_trading as copier_trading


MAIN = "SOL/USDT:USDT"


class FakeSleeveEngine(slot_engine.PluginSlotEngine):
    def __init__(self, ranked, cfg):
        self.market = MAIN
        self.sub_market_main_market = MAIN
        self.sub_market_last_exit = {}
        self.sub_market_scan = {}
        self.sub_market_scan_ts = 0.0
        self._ranked = ranked
        self._cfg = cfg
        self.opened = []
        self.closed = []
        self.dry_run = True
        self.account_equity = 1000.0
        self.free_margin = 1000.0
        self.max_portfolio_notional_pct = 5.0
        self.base_leverage = 5
        self.trade_setup_ready = True
        self.exchange = None
        self.sub_market_slots = {}
        self._init_sub_market_slots()
        # --- traffic-light entry mocks (candidate_for pipeline) ---
        self._fake_traffic_by_market: dict[str, dict | None] = {}
        self._fake_frames: dict | None = None
        self._fake_timing = {"ok": True, "reason": "ok", "meta": {}}
        self._fake_funnel = {
            "ok": True, "reason": "ok",
            "meta": {"funnel_score": 4, "funnel_min_score": 4, "fresh_44": True},
        }
        self._fake_governor = None
        # Attributes read by inherited directional_regime() (FakeSleeveEngine
        # skips super().__init__()):
        self.depth_bias_side = ""
        self.depth_btc_bias_side = ""
        self.fng_value = 50
        self.bull_regime = False
        self.macro_pass = False
        self.liq_total_24h = 0.0
        self.liq_last_update = 0.0
        self.depth_imbalance = 0.0
        self.depth_btc_imbalance = 0.0

    def _sub_market_config(self):
        c = dict(self._cfg)
        c.setdefault("governor_sizing", False)
        c.setdefault("train_enabled", False)
        return c

    async def _scan_all_markets(self, **kwargs):
        return dict(self._ranked)

    async def _open_sub_market_slot(self, market, info, cfg):
        self.opened.append(market)
        return {"status": "ok", "slot": 11}

    async def _sub_market_short_strategy_signal(self, market, info, cfg=None):
        signal = info.get("strategy_signal")
        if not isinstance(signal, dict):
            return None
        side = str(signal.get("side", "short") or "short").lower()
        if not self._sub_side_allowed(cfg or self._cfg, side):
            return None
        return dict(signal)

    async def _close_sub_market_slot(self, slot_no, reason, exit_price=None,
                                     **kwargs):
        self.closed.append((slot_no, reason))
        return True


    async def _fetch_sub_market_frames(self, market):
        if self._fake_frames is not None:
            return self._fake_frames
        idx = pd.date_range("2024-01-01", periods=60, freq="1min")
        base = pd.DataFrame({
            "timestamp": idx.astype("int64") // 10**6,
            "open": 100.0, "high": 101.0, "low": 99.0,
            "close": 100.0, "volume": 10.0,
        })
        return {"1m": base.copy(), "5m": base.copy()}

    def _phase_sequence_for_side(self, scope, phase, side, advance=True, **kwargs):
        sym = (
            str(scope)
            .replace("SUB_LONG:", "")
            .replace("SUB:", "")
            .strip()
            .upper()
        )
        store = getattr(self, "_phase_sequences", None)
        if not isinstance(store, dict):
            store = {}
            self._phase_sequences = store
        if self._fake_traffic_by_market:
            traffic = self._fake_traffic_by_market.get(sym)
            if traffic is None:
                traffic = {
                    "light": "RED", "permission_allowed": False,
                    "entry_allowed": False, "transition": "",
                    "kdj_continuation": False, "kdj_exhaustion": False,
                    "reason": "mock blocked", "sequence_met": False,
                }
            else:
                traffic = dict(traffic)
        else:
            return super()._phase_sequence_for_side(
                scope, phase, side, advance=advance, **kwargs
            )
        store[scope] = dict(traffic)
        return traffic

    def _sub_market_training_gate(self, market, cfg, side=None):
        return (True, "disabled")

    def _sub_market_entry_timing(self, frames, signal, cfg=None):
        return dict(self._fake_timing)

    def _sub_market_funnel_confirm(self, frames, signal, cfg=None):
        return dict(self._fake_funnel)

    def _sub_market_governor_verdict(self, market, strategy_key, entry_type, cfg,
                                       signal=None):
        return self._fake_governor

def _cfg(**overrides):
    cfg = {
        "enabled": True,
        "main_market": MAIN,
        "min_score": 45.0,
        "exit_score": 25.0,
        "sl_pct": 2.0,
        "tp_pct": 4.0,
        "risk_pct": 1.0,
        "budget_pct": 60.0,
        "slot_margin_pct": 20.0,
        "leverage": 3,
        "scan_interval_sec": 60,
        "cooldown_sec": 300,
        "max_markets": 60,
        "sub_markets_mode": "auto",
        "sub_markets": [],
        "exit_probe": False,
    }
    cfg.update(overrides)
    return cfg


def _set_vote(engine, side="short", share=1.0):
    share = min(1.0, max(0.5, float(share)))
    long_weight = share if side == "long" else 1.0 - share
    engine.directional_regime = lambda: {
        "state": side,
        "raw_state": side,
        "long_weight": long_weight,
        "short_weight": 1.0 - long_weight,
    }


def test_sub_market_pnl_uses_contract_size(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    assert engine.sub_market_open_slot(
        11, "BTC/USDT:USDT", 100.0, 2.0, 98.0, contract_size=0.5)
    assert engine.sub_market_slots[11]["notional"] == 100.0
    closed = engine.sub_market_close_slot(11, 90.0)
    assert closed["unrealized_pnl"] == 10.0


def test_sub_market_book_is_compact_three_slots(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    assert sorted(engine.sub_market_slots) == [11, 12, 13]
    assert engine.sub_market_slot_available() == 11
    for slot_no in (11, 12, 13):
        engine.sub_market_slots[slot_no]["status"] = "open"
    assert engine.sub_market_slot_available() is None
    assert engine.swing_slot_available() is None


def test_legacy_open_sub_slots_drain_but_are_not_reused(tmp_path, monkeypatch):
    state_file = tmp_path / "slots.json"
    state_file.write_text(json.dumps({"slots": {
        "14": {"slot_no": 14, "market": "ETH/USDT:USDT", "side": "long",
               "status": "open", "entry_price": 100.0, "size": 1.0},
        "15": {"slot_no": 15, "market": "XRP/USDT:USDT", "status": "empty"},
    }}), encoding="utf-8")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", state_file)

    engine = SleeveOpenEngine()

    # An open pre-compaction sleeve keeps its recorded side, while an empty
    # legacy slot is dropped and never offered for new entries.
    assert engine.sub_market_slots[14]["status"] == "open"
    assert engine.sub_market_slots[14]["side"] == "long"
    assert 15 not in engine.sub_market_slots
    assert sorted(k for k in engine.sub_market_slots if 11 <= k <= 15) == [11, 12, 13, 14]
    for slot_no in (11, 12, 13):
        engine.sub_market_slots[slot_no]["status"] = "open"
    assert engine.sub_market_slot_available() is None


def test_autopilot_opens_sub_market_only_when_main_is_not_bearish(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "ETH/USDT:USDT": {"score": 65.0, "price": 50.0, "supertrend": -1,
                          "ema_bearish": True, "rsi": 65.0, "drop_pct": 2.0,
                          "strategy_signal": {"strategy": "CARTER_SQZ",
                                              "side": "short"}},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == ["ETH/USDT:USDT"]
    assert engine.market == MAIN


def test_autopilot_rejects_bearish_market_without_short_strategy_signal(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "ETH/USDT:USDT": {"score": 70.0, "price": 50.0, "supertrend": -1,
                          "ema_bearish": True, "rsi": 30.0, "drop_pct": 2.0},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == []


def test_autopilot_rejects_long_strategy_signal(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "ETH/USDT:USDT": {"score": 70.0, "price": 50.0, "supertrend": -1,
                          "ema_bearish": True, "rsi": 30.0, "drop_pct": 2.0,
                          "strategy_signal": {"strategy": "LONG_ONLY",
                                              "side": "long"}},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == []


def test_autopilot_closes_sleeves_when_main_turns_bearish(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 80.0, "price": 100.0, "supertrend": -1,
               "ema_bearish": True, "rsi": 35.0, "drop_pct": 3.0},
        "ETH/USDT:USDT": {"score": 70.0, "price": 50.0},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    engine.market_state = 1
    engine.bull_regime = False
    engine.d1_valid = True
    engine.h4_valid = True
    engine.h1_valid = True
    engine.macro_pass = True
    engine.sub_market_open_slot(11, "ETH/USDT:USDT", 50.0, 1.0, 49.0)
    engine.sub_market_slots[11]["status"] = "open"
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.closed == [(11, "MAIN_BEARISH_PRIORITY")]
    assert engine.opened == []
    assert engine.market == MAIN


def test_weak_bearish_main_does_not_block_sniping(tmp_path, monkeypatch):
    """A stale Supertrend/ADX score must not count as strong main priority."""
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 55.0, "price": 100.0, "supertrend": -1,
               "ema_bearish": False, "rsi": 58.0, "drop_pct": -1.1},
        "ETH/USDT:USDT": {"score": 65.0, "price": 50.0, "supertrend": -1,
                          "ema_bearish": True, "rsi": 65.0, "drop_pct": 2.0,
                          "strategy_signal": {"strategy": "TAKER_DELTA_BURST",
                                              "side": "short"}},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    engine.market_state = 1
    engine.bull_regime = False
    engine.d1_valid = False
    engine.h4_valid = True
    engine.h1_valid = False
    engine.macro_pass = False
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == ["ETH/USDT:USDT"]
    assert engine.closed == []


def test_autopilot_blocks_direct_bear_without_weak_bear_step(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "ETH/USDT:USDT": {
            "score": 80.0, "price": 50.0, "supertrend": -1,
            "ema_bearish": True, "rsi": 65.0, "drop_pct": 3.0,
            "phase": "BEAR", "bias": "BEARISH",
            "strategy_signal": {"strategy": "CARTER_SQZ", "side": "short"},
        },
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    engine._fake_traffic_by_market = {
        "ETH/USDT:USDT": None  # direct bear phase -> RED, blocked
    }
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == []
    assert engine._phase_sequences["SUB:ETH/USDT:USDT"]["light"] == "RED"


def test_scan_phase_classifies_weak_and_strong_bearish():
    weak = {"score": 55.0, "supertrend": -1, "ema_bearish": False,
            "rsi": 58.0, "drop_pct": -1.1}
    strong = {"score": 80.0, "supertrend": -1, "ema_bearish": True,
              "rsi": 35.0, "drop_pct": 3.0}
    assert slot_engine.PluginSlotEngine._scan_phase(weak, 45.0)[0] == "WEAK BEAR"
    assert slot_engine.PluginSlotEngine._scan_phase(strong, 45.0)[0] == "BEAR"


def test_auto_main_market_follows_engine_market(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_CONFIG_FILE", tmp_path / "cfg.json")
    monkeypatch.setenv("SUB_MARKET_MAIN", "auto")
    engine = FakeSleeveEngine({}, _cfg(main_market="auto"))
    engine.market = "AVAX/USDT:USDT"
    cfg = slot_engine.PluginSlotEngine._sub_market_config(engine)
    assert cfg["main_market"] == "AVAX/USDT:USDT"


def test_sub_market_timing_config_defaults_on_and_survives_save(tmp_path, monkeypatch):
    config_file = tmp_path / "cfg.json"
    monkeypatch.setattr(slot_engine, "SUB_MARKET_CONFIG_FILE", config_file)
    monkeypatch.delenv("SUB_MARKET_ENTRY_TIMING", raising=False)
    monkeypatch.delenv("SUB_MARKET_BOUNCE_REJECT", raising=False)
    monkeypatch.delenv("SUB_MARKET_LEVERAGE", raising=False)
    engine = FakeSleeveEngine({}, _cfg())

    cfg = slot_engine.PluginSlotEngine._sub_market_config(engine)
    assert cfg["entry_timing"] is True
    assert cfg["bounce_reject"] is True
    assert cfg["max_chase_atr"] == 6.0
    assert cfg["governor_sizing"] is True
    assert cfg["governor_min_own_trades"] == 5
    assert cfg["volatility_guard"] is True
    assert cfg["max_atr_pct"] == 2.5
    assert cfg["atr_sl_mult"] == 1.5
    assert cfg["budget_pct"] == 60
    assert cfg["slot_margin_pct"] == 20
    assert cfg["leverage"] == 5
    assert cfg["exhaustion_guard"] is True
    assert cfg["exhaustion_score"] == 60

    config_file.write_text(json.dumps({
        "entry_timing": False, "bounce_reject": "0", "max_chase_atr": 2.4,
    }), encoding="utf-8")
    cfg = slot_engine.PluginSlotEngine._sub_market_config(engine)
    assert cfg["entry_timing"] is False
    assert cfg["bounce_reject"] is False
    assert cfg["max_chase_atr"] == 2.4


def test_sub_market_config_migrates_legacy_3x_default_to_5x(
        tmp_path, monkeypatch):
    config_file = tmp_path / "cfg.json"
    monkeypatch.setattr(slot_engine, "SUB_MARKET_CONFIG_FILE", config_file)
    monkeypatch.delenv("SUB_MARKET_LEVERAGE", raising=False)
    config_file.write_text(json.dumps({"leverage": 3}), encoding="utf-8")
    engine = FakeSleeveEngine({}, _cfg())

    cfg = slot_engine.PluginSlotEngine._sub_market_config(engine)
    saved = json.loads(config_file.read_text(encoding="utf-8"))

    assert cfg["leverage"] == 5
    assert saved["leverage"] == 5
    assert saved["schema"] == "vultr.sub-market-config.v3"

    saved["leverage"] = 3
    config_file.write_text(json.dumps(saved), encoding="utf-8")
    cfg = slot_engine.PluginSlotEngine._sub_market_config(engine)
    assert cfg["leverage"] == 3


class SleeveOpenEngine(slot_engine.PluginSlotEngine):
    def __init__(self):
        self.sub_market_slots = {}
        self._init_sub_market_slots()
        self.dry_run = True
        self.account_equity = 1000.0
        self.free_margin = 1000.0
        self.max_portfolio_notional_pct = 5.0
        self.base_leverage = 5
        self.settle = "USDT"
        self.sub_market_last_exit = {}


class LiveSleeveExchange:
    def __init__(self):
        self.markets = {"BTC/USDT:USDT": {
            "active": True, "swap": True, "settle": "USDT",
            "contractSize": 1.0, "limits": {"amount": {"min": 0.001}},
        }}
        self.orders = []
        self.cancelled = []

    def amount_to_precision(self, market, amount):
        return f"{float(amount):.3f}"

    def price_to_precision(self, market, price):
        return f"{float(price):.6f}"

    async def fetch_balance(self, params=None):
        return {"USDT": {"free": 1000.0, "total": 1000.0}}

    async def fetch_order_book(self, market, limit=5):
        return {"bids": [[99.99, 10.0]], "asks": [[100.01, 10.0]]}

    async def cancel_order(self, order_id, market=None, params=None):
        self.cancelled.append((order_id, market, params))
        return {"id": order_id}

    async def create_order(self, market, kind, side, amount, price=None, params=None):
        order_id = f"order-{len(self.orders) + 1}"
        self.orders.append((market, kind, side, amount, price, params, order_id))
        if side == "sell":
            return {"id": order_id, "average": 100.0, "filled": amount}
        return {"id": order_id}


def test_sub_market_governor_uses_sol_prior_until_market_learns(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR", tmp_path / "gov")
    engine = SleeveOpenEngine()
    engine.market = MAIN
    engine.governor = slot_engine.Governor()
    engine.governor.buckets["SHORT|BOUNCE"] = slot_engine.governor_mod.Bucket(
        trades=10, wins=7, reward_r=6.0)
    engine.strategy_pool = {"SR_EMA_1H": SimpleNamespace(timeframe="1h")}

    verdict = engine._sub_market_governor_verdict(
        "ETH/USDT:USDT", "SR_EMA_1H", "BOUNCE", _cfg(),
        {"atr_pct": 0.01, "rsi": 62.0, "supertrend": -1.0,
         "volume_ratio": 1.2})

    assert verdict.trades == 10
    assert verdict.source == "PRIOR"
    assert verdict.leverage == 3
    assert "eth_usdt_usdt.json" in str(
        engine._sub_market_governor_path("ETH/USDT:USDT"))


def test_sub_market_governor_learns_market_locally_not_main(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR", tmp_path / "gov")
    engine = SleeveOpenEngine()
    engine.market = MAIN
    engine.governor = slot_engine.Governor()
    engine.governor.buckets["SHORT|BOUNCE"] = slot_engine.governor_mod.Bucket(
        trades=10, wins=7, reward_r=6.0)
    engine.strategy_pool = {"SR_EMA_1H": SimpleNamespace(timeframe="1h")}
    engine.sub_market_open_slot(11, "ETH/USDT:USDT", 100.0, 1.0, 102.0)
    engine.sub_market_slots[11].update({
        "paper": True, "strategy": "SR_EMA_1H", "entry_type": "BOUNCE",
        "risk_per_unit": 2.0, "entry_atr_pct": 0.01,
        "entry_rsi": 62.0, "entry_supertrend": -1.0,
        "entry_volume_ratio": 1.2,
    })

    asyncio.run(engine._close_sub_market_slot(11, "TP", 90.0))

    local = engine._sub_market_governors["ETH/USDT:USDT"]
    assert local.buckets["SHORT|BOUNCE"].trades == 1
    assert engine.governor.buckets["SHORT|BOUNCE"].trades == 10
    assert engine._sub_market_governor_path("ETH/USDT:USDT").is_file()


def test_sub_market_open_applies_governor_leverage_without_size_mult(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    result = asyncio.run(engine._open_sub_market_slot(
        "ETH/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0,
         "governor_leverage": 2,
         "governor_size_mult": 0.5, "governor_level": 2},
        _cfg()))

    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["leverage"] == 1.0
    assert slot["entry_lev"] == 1.0
    assert slot["entry_cap"] == 3
    assert slot["governor_base_leverage"] == 2.0
    assert slot["vote_leverage_at_entry"] == 1.0
    assert slot["vote_leverage_peak"] == 1.0
    assert slot["governor_level"] == 2
    assert slot["notional"] == 200.0
    assert slot["entry_margin"] == 200.0
    assert slot["risk_per_unit"] == 5.0


def test_sub_market_live_entry_runs_full_account_preflight(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    calls = []

    async def fake_prepare(exchange, market, leverage, *, require_flat=True):
        calls.append((exchange, market, leverage, require_flat))

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.trade_setup_ready = True
    engine.exchange = LiveSleeveExchange()

    result = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        _cfg()))

    assert result["status"] == "ok"
    assert calls == [(engine.exchange, "BTC/USDT:USDT", 5, False)]
    slot = engine.sub_market_slots[11]
    assert slot["order_id"] == "order-1"
    assert slot["market_leverage"] == 5
    assert slot["entry_cap"] == 3
    assert slot["ladder_total_chunks"] == 30
    assert slot["ladder_max_chunks"] == 30
    assert slot["ladder_chunk_index"] == 2
    assert slot["ladder_lower_band"] == pytest.approx(99.0)
    assert slot["ladder_upper_band"] == pytest.approx(104.0)
    assert sum(1 for rung in slot["ladder_rungs"] if rung["filled"]) == 1
    assert sum(1 for rung in slot["ladder_rungs"] if not rung["filled"]) == 29
    first_rung = slot["ladder_rungs"][0]
    assert engine.exchange.orders[0][3] == pytest.approx(first_rung["size"])
    assert slot["entry_lev"] == pytest.approx(
        first_rung["filled_size"] * 100.0 / slot["entry_margin"])
    assert engine.trade_setup_leverage == 5


class LadderFillExchange(LiveSleeveExchange):
    def __init__(self):
        super().__init__()
        self.entry_fill_price = 100.0

    async def create_order(self, market, kind, side, amount, price=None,
                           params=None):
        params = params or {}
        if kind == "market" and params.get("reduceOnly") is False:
            order_id = f"order-{len(self.orders) + 1}"
            self.orders.append((market, kind, side, amount, price, params,
                                order_id))
            return {"id": order_id, "average": self.entry_fill_price,
                    "filled": amount}
        return await super().create_order(
            market, kind, side, amount, price, params)


def test_sub_market_live_ladder_fills_next_chunk_and_replaces_stop(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")

    async def fake_prepare(*_args, **_kwargs):
        return None

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.trade_setup_ready = True
    engine.exchange = LadderFillExchange()
    cfg = _cfg()

    opened = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        cfg))
    assert opened["status"] == "ok"
    slot = engine.sub_market_slots[11]
    old_stop_id = slot["stop_order_id"]
    old_size = slot["size"]

    engine.exchange.entry_fill_price = 99.0
    filled = asyncio.run(engine._monitor_sub_market_ladders(
        cfg, ranked={"BTC/USDT:USDT": {"price": 99.0}}))

    assert filled == 1
    assert slot["ladder_chunk_index"] == 3
    assert slot["size"] > old_size
    assert sum(1 for rung in slot["ladder_rungs"] if rung["filled"]) == 2
    assert old_stop_id in [row[0] for row in engine.exchange.cancelled]
    latest_stop = next(
        row for row in reversed(engine.exchange.orders)
        if (row[5] or {}).get("stopLossPrice") is not None)
    assert latest_stop[5]["stopLossPrice"] == pytest.approx(slot["sl_price"])
    assert latest_stop[3] == pytest.approx(slot["size"])


def test_sub_ladder_minimum_checker_reduces_chunks_to_pair_floor(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    engine.exchange = LiveSleeveExchange()
    engine.exchange.markets["BTC/USDT:USDT"]["limits"]["amount"]["min"] = 0.5
    cfg = _cfg(ladder_entry_count=30, ladder_lower_band_pct=1.0,
               ladder_upper_band_pct=4.0)

    plan = engine._build_sub_ladder_plan(
        "BTC/USDT:USDT", "short", 100.0, total_qty=2.0,
        allocated_margin=200.0, cfg=cfg)

    assert plan["ok"] is True
    assert plan["requested_count"] == 30
    assert plan["effective_count"] == 4
    assert plan["max_chunks"] == 4
    assert [rung["size"] for rung in plan["rungs"]] == [0.5] * 4
    assert len({rung["price"] for rung in plan["rungs"]}) == 4


def test_sub_ladder_vote_growth_increases_pending_chunk_sizes(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")

    async def fake_prepare(*_args, **_kwargs):
        return None

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.trade_setup_ready = True
    engine.exchange = LadderFillExchange()
    cfg = _cfg()
    asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        cfg))
    slot = engine.sub_market_slots[11]
    first_filled_size = slot["ladder_rungs"][0]["filled_size"]
    old_pending = sum(r["size"] for r in slot["ladder_rungs"]
                      if not r["filled"])

    changed = engine._resize_sub_ladder_for_vote(
        11, slot, target_qty=4.0, price=100.0,
        current_leverage=2.0, cfg=cfg, now=time.time())

    assert changed is True
    assert slot["ladder_rungs"][0]["filled_size"] == first_filled_size
    new_pending = sum(r["size"] for r in slot["ladder_rungs"]
                      if not r["filled"])
    assert new_pending > old_pending
    assert slot["vote_leverage_peak"] >= 2.0


def test_legacy_open_sub_slot_adopts_ladder_metadata_from_old_save(
        tmp_path, monkeypatch):
    state_file = tmp_path / "slots.json"
    state_file.write_text(json.dumps({"slots": {
        "13": {
            "slot_no": 13, "market": "ZEC/USDT:USDT", "side": "long",
            "status": "open", "entry_price": 100.0, "size": 2.0,
            "entry_margin": 100.0, "contract_size": 0.5,
            "opened_at": 1234.0, "order_id": "legacy-order",
            "sl_pct": 5.0, "tp_pct": 4.0,
            "sl_price": 95.0, "tp_price": 104.0,
            "stop_order_id": "legacy-stop",
        },
    }}), encoding="utf-8")
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_STATE_FILE", state_file)
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_CONFIG_FILE", tmp_path / "missing.json")
    monkeypatch.setattr(
        slot_engine.ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 1.0)
    monkeypatch.setattr(
        slot_engine.ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 4.0)

    engine = SleeveOpenEngine()

    slot = engine.sub_market_slots[13]
    assert slot["ladder_total_chunks"] == 1
    assert slot["ladder_chunk_index"] == 1
    assert slot["ladder_max_chunks"] == 1
    assert slot["ladder_anchor_price"] == pytest.approx(100.0)
    # Long mirrors short: short uses 1% below / 4% above, long 4%/1%.
    assert slot["ladder_lower_band"] == pytest.approx(96.0)
    assert slot["ladder_upper_band"] == pytest.approx(101.0)
    rungs = slot["ladder_rungs"]
    assert len(rungs) == 1
    assert rungs[0]["filled"] is True
    assert rungs[0]["price"] == pytest.approx(100.0)
    assert rungs[0]["filled_size"] == pytest.approx(2.0)
    assert rungs[0]["size"] == pytest.approx(2.0)
    assert rungs[0]["contract_size"] == pytest.approx(0.5)
    assert rungs[0]["order_id"] == "legacy-order"

    saved = json.loads(state_file.read_text(encoding="utf-8"))["slots"]["13"]
    assert saved["ladder_total_chunks"] == 1
    assert saved["ladder_chunk_index"] == 1
    assert saved["ladder_lower_band"] == pytest.approx(96.0)
    assert saved["ladder_upper_band"] == pytest.approx(101.0)
    assert len(saved["ladder_rungs"]) == 1


def test_legacy_adopted_sub_ladder_grows_pending_chunks_on_vote(
        tmp_path, monkeypatch):
    state_file = tmp_path / "slots.json"
    state_file.write_text(json.dumps({"slots": {
        "13": {
            "slot_no": 13, "market": "ZEC/USDT:USDT", "side": "long",
            "status": "open", "entry_price": 100.0, "size": 1.0,
            "entry_margin": 100.0, "contract_size": 1.0,
            "opened_at": 1234.0, "order_id": "legacy-order",
            "sl_pct": 5.0, "tp_pct": 4.0,
        },
    }}), encoding="utf-8")
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_STATE_FILE", state_file)
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_CONFIG_FILE", tmp_path / "missing.json")
    monkeypatch.setattr(
        slot_engine.ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 1.0)
    monkeypatch.setattr(
        slot_engine.ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 4.0)
    monkeypatch.setattr(
        slot_engine.ENGINE, "LADDER_ENTRY_COUNT", 30)

    engine = SleeveOpenEngine()
    slot = engine.sub_market_slots[13]
    assert len(slot["ladder_rungs"]) == 1
    assert slot["ladder_rungs"][0]["filled"] is True

    changed = engine._resize_sub_ladder_for_vote(
        13, slot, target_qty=4.0, price=98.0,
        current_leverage=4.0, cfg=_cfg(), now=time.time())

    assert changed is True
    filled = [r for r in slot["ladder_rungs"] if r["filled"]]
    pending = [r for r in slot["ladder_rungs"] if not r["filled"]]
    assert len(filled) == 1
    assert len(pending) >= 1
    assert slot["ladder_chunk_index"] == 2
    assert slot["ladder_total_chunks"] == len(slot["ladder_rungs"])
    assert slot["ladder_max_chunks"] >= len(slot["ladder_rungs"])
    assert len({r["price"] for r in slot["ladder_rungs"]}) == len(
        slot["ladder_rungs"])
    assert all(r["price"] < 98.0 for r in pending)
    assert sum(r["size"] for r in pending) == pytest.approx(3.0, rel=1e-3)


def test_sub_stop_is_tracked_and_classified_for_conditional_tracker(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "size": 1.0,
        "stop_order_id": "sub-stop-11",
    })

    assert "sub-stop-11" in engine._tracked_conditional_order_ids()
    assert engine._conditional_order_owner("sub-stop-11") == "SUB-11"


def test_full_market_reconcile_preserves_sub_conditional_stop(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.ladder_order_map = {}
    engine.slots = {}
    engine.master_stop_order_id = None
    engine.long_stop_order_id = None
    engine._last_full_market_reconcile = 0.0
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "size": 1.0,
        "stop_order_id": "sub-stop-11",
    })

    async def open_orders(_market):
        return []

    async def positions(_markets):
        return []

    async def price_orders():
        return [{"id": "sub-stop-11"}]

    cancelled = []

    async def cancel_order(*args, **kwargs):
        cancelled.append((args, kwargs))

    engine.exchange = SimpleNamespace(
        fetch_open_orders=open_orders,
        fetch_positions=positions,
        cancel_order=cancel_order,
    )
    monkeypatch.setattr(engine, "list_price_orders", price_orders)

    asyncio.run(engine._reconcile_all_market_orders())

    assert cancelled == []


def test_safety_reconcile_rearms_stale_sub_conditional_stop(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.master_stop_order_id = None
    engine.long_stop_order_id = None
    engine.long_bull_active = False
    engine.long_bull_size = 0.0
    engine.slots = {}
    engine.last_reconcile_time = 0.0
    engine.trade_setup_ready = True
    engine.conditional_order_last_error = ""
    engine.conditional_order_ledger = {}
    engine.safety_halt = False
    engine.safety_halt_reason = ""
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "size": 1.0,
        "stop_order_id": "stale-sub-stop",
    })

    async def price_orders():
        return []

    async def sync_ledger():
        return []

    rearmed = []

    async def arm_stop(slot_no):
        rearmed.append(slot_no)
        engine.sub_market_slots[slot_no]["stop_order_id"] = "fresh-sub-stop"
        return True

    monkeypatch.setattr(engine, "list_price_orders", price_orders)
    monkeypatch.setattr(engine, "sync_conditional_order_ledger", sync_ledger)
    monkeypatch.setattr(engine, "_arm_sub_market_stop", arm_stop)

    asyncio.run(engine.reconcile_active_order_status())

    assert rearmed == [11]
    assert engine.sub_market_slots[11]["stop_order_id"] == "fresh-sub-stop"
    assert engine.safety_halt is False


def test_price_order_listing_fans_out_across_main_and_sub_contracts(
        tmp_path, monkeypatch):
    monkeypatch.setattr(
        slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.market = MAIN
    engine.settle = "USDT"
    engine.conditional_order_last_error = ""
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT",
        "stop_order_id": "btc-stop",
    })
    engine.sub_market_slots[13].update({
        "status": "open", "market": "ZEC/USDT:USDT",
        "stop_order_id": "zec-stop",
    })

    calls = []

    async def price_orders(params):
        calls.append(params["contract"])
        return [{"id": f"stop-{params['contract']}",
                 "contract": params["contract"]}]

    engine.exchange = SimpleNamespace(
        market=lambda market: {"id": market.replace(
            "/", "_").replace(":USDT", "")},
        privateFuturesGetSettlePriceOrders=price_orders,
    )

    rows = asyncio.run(engine.list_price_orders())

    assert calls == ["SOL_USDT", "BTC_USDT", "ZEC_USDT"]
    assert {row["contract"] for row in rows} == {
        "SOL_USDT", "BTC_USDT", "ZEC_USDT"}
    assert engine.conditional_order_last_error == ""


def test_sub_market_volatility_guard_widens_stop_without_extreme_atr_veto(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    result = asyncio.run(engine._open_sub_market_slot(
        "ETH/USDT:USDT",
        {"price": 100.0, "atr_pct": 0.02, "phase": "WEAK BEAR", "rsi": 65.0},
        _cfg()))
    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["sl_pct"] == 5.0
    assert slot["sl_price"] == 105.0
    assert slot["tp_price"] == 95.0

    widened = asyncio.run(engine._open_sub_market_slot(
        "SOL/USDT:USDT",
        {"price": 100.0, "atr_pct": 0.035, "phase": "WEAK BEAR", "rsi": 65.0},
        _cfg()))
    assert widened["status"] == "ok"
    widened_slot = engine.sub_market_slots[12]
    assert widened_slot["sl_pct"] == pytest.approx(5.25)
    assert widened_slot["sl_price"] == pytest.approx(105.25)
    assert widened_slot["tp_price"] == pytest.approx(94.75)


def test_sub_market_tp1_cannot_be_closer_than_sl_floor(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    result = asyncio.run(engine._open_sub_market_slot(
        "ETH/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        _cfg(sl_pct=5.0, tp_pct=4.0)))

    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["sl_pct"] == 5.0
    assert slot["tp_price"] == 95.0


def test_sub_market_shared_budget_caps_all_sleeves(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    # A 1x ORANGE probe consumes margin at 1x, so a 10% shared budget allows
    # one $100 sleeve and rejects the next probe until budget is released.
    cfg = _cfg(budget_pct=10.0, slot_margin_pct=10.0)

    first = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        cfg))
    second = asyncio.run(engine._open_sub_market_slot(
        "ETH/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        cfg))
    blocked = asyncio.run(engine._open_sub_market_slot(
        "DOGE/USDT:USDT",
        {"price": 1.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        cfg))

    assert first["status"] == "ok"
    assert second["status"] == "error"
    assert engine.sub_market_slots[11]["notional"] == 100.0
    assert engine.sub_market_slots[12]["status"] == "empty"
    assert engine.sub_market_slots[13]["status"] == "empty"
    assert engine.sub_market_margin_used() == pytest.approx(100.0)
    assert blocked["status"] == "error"
    assert "Shared SUB budget exhausted" in blocked["message"]


def test_autopilot_skips_exhausted_market_for_clean_candidate(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    strategy = {"strategy": "CARTER_SQZ", "side": "short"}
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "HOT/USDT:USDT": {
            "score": 98.0, "price": 10.0, "supertrend": -1,
            "ema_bearish": True, "rsi": 8.0, "drop_pct": 30.0,
            "adx": 38.0, "exhaustion": 80.0, "exhausted": True,
            "strategy_signal": strategy,
        },
        "CLEAN/USDT:USDT": {
            "score": 65.0, "price": 50.0, "supertrend": -1,
            "ema_bearish": True, "rsi": 65.0, "drop_pct": 5.0,
            "adx": 28.0, "exhaustion": 15.0, "exhausted": False,
            "strategy_signal": strategy,
        },
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    engine._fake_traffic_by_market = {
        "HOT/USDT:USDT": None,  # exhausted -> RED blocked
        "CLEAN/USDT:USDT": {
            "light": "ORANGE", "permission_allowed": True,
            "entry_allowed": True, "transition": "1->2",
            "kdj_continuation": False, "kdj_exhaustion": False,
            "reason": "mock clean", "sequence_met": True,
        },
    }

    hot_priority = engine._sub_market_quality_score(ranked["HOT/USDT:USDT"], _cfg())
    clean_priority = engine._sub_market_quality_score(ranked["CLEAN/USDT:USDT"], _cfg())
    asyncio.run(engine._sub_market_autopilot_tick())

    assert clean_priority > hot_priority
    assert engine.opened == ["CLEAN/USDT:USDT"]


def test_autopilot_opens_traffic_orange_candidate_without_technical_vetoes(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "ETH/USDT:USDT": {
            "score": 15.0, "price": 50.0, "phase": "WEAK BEAR",
            "bias": "BEARISH", "supertrend": 1, "ema_bearish": False,
            "rsi": 8.0, "drop_pct": -1.0, "atr_pct": 0.04,
            "exhaustion": 99.0, "exhausted": True, "volume_usdt": 1.0,
            "strategy_signal": {"strategy": "CARTER_SQZ", "side": "short"},
        },
    }
    engine = FakeSleeveEngine(ranked, _cfg())

    asyncio.run(engine._sub_market_autopilot_tick())

    assert engine.opened == ["ETH/USDT:USDT"]
    assert engine._phase_sequences["SUB:ETH/USDT:USDT"]["light"] == "ORANGE"


def test_auto_pick_ranks_but_does_not_hard_filter_trend_and_phase(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        "ETH/USDT:USDT": {
            "score": 30.0, "price": 50.0, "phase": "WEAK BEAR",
            "bias": "BEARISH", "supertrend": 1, "ema_bearish": False,
            "rsi": 80.0, "drop_pct": -2.0,
        },
    }
    cfg = _cfg(sub_market_candidate_pools={"ALTS": ["ETH/USDT:USDT"]})
    engine = FakeSleeveEngine(ranked, cfg)

    picks = engine._auto_pick_sub_markets(cfg, ranked, "BULL", "BULL")

    assert picks == ["ETH/USDT:USDT"]


def test_auto_pick_prefers_actionable_metal_over_weak_phase_bonus(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        "XAU/USDT:USDT": {
            "score": 87.0, "price": 3600.0, "phase": "BULL",
            "bias": "BULLISH", "supertrend": 1, "ema_bullish": True,
            "rsi": 65.0, "adx": 25.0, "atr_pct": 0.03,
            "side_views": {
                "long": {
                    "score": 87.0, "phase": "BULL", "bias": "BULLISH",
                    "supertrend": 1, "ema_bullish": True, "rsi": 65.0,
                    "adx": 25.0, "atr_pct": 0.03,
                },
                "short": {
                    "score": 15.0, "phase": "NEUTRAL", "bias": "NEUTRAL",
                    "supertrend": 1, "ema_bearish": False, "rsi": 65.0,
                    "adx": 25.0, "atr_pct": 0.03,
                },
            },
        },
        "XAUT/USDT:USDT": {
            "score": 42.0, "price": 3600.0, "phase": "WEAK BULL",
            "bias": "BULLISH", "supertrend": 1, "ema_bullish": True,
            "rsi": 53.0, "adx": 16.0, "atr_pct": 0.02,
            "side_views": {
                "long": {
                    "score": 42.0, "phase": "WEAK BULL", "bias": "BULLISH",
                    "supertrend": 1, "ema_bullish": True, "rsi": 53.0,
                    "adx": 16.0, "atr_pct": 0.02,
                },
                "short": {
                    "score": 15.0, "phase": "NEUTRAL", "bias": "NEUTRAL",
                    "supertrend": 1, "ema_bearish": False, "rsi": 53.0,
                    "adx": 16.0, "atr_pct": 0.02,
                },
            },
        },
    }
    cfg = _cfg(direction_mode="both", sub_market_candidate_pools={
        "metals": ["XAUT/USDT:USDT", "XAU/USDT:USDT"],
    })
    engine = FakeSleeveEngine(ranked, cfg)

    picks = engine._auto_pick_sub_markets(cfg, ranked, "BEAR", "BEAR")

    assert picks == ["XAU/USDT:USDT"]


class _SignalPlugin:
    def __init__(self, signal):
        self.signal = signal

    def evaluate(self, df_1m, df_5m, df_15m, ctx):
        return self.signal


class StrategyFilterEngine(SleeveOpenEngine):
    def __init__(self, signals):
        super().__init__()
        self.strategy_pool = {
            key: SimpleNamespace(enabled=True, weight=1, tier=1)
            for key in signals
        }
        self.plugin_strategies = {
            key: _SignalPlugin(signal) for key, signal in signals.items()
        }

    def _sub_market_strategy_context(self, frames, info):
        return {"phase": "BEAR"}


def test_strategy_filter_accepts_only_short_trigger(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = StrategyFilterEngine({
        "LONG_SIGNAL": slot_engine.Signal(True, 90.0, side="long"),
        "SHORT_SIGNAL": slot_engine.Signal(True, 80.0, side="short"),
    })

    picked = engine._evaluate_sub_market_strategy_frames(
        {}, {"market": "ETH/USDT:USDT", "phase": "BEAR", "bias": "BEARISH"})

    assert picked is not None
    assert picked["strategy"] == "SHORT_SIGNAL"
    assert picked["side"] == "short"


def test_strategy_filter_rejects_long_only_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = StrategyFilterEngine({
        "LONG_SIGNAL": slot_engine.Signal(True, 90.0, side="long"),
    })

    picked = engine._evaluate_sub_market_strategy_frames(
        {}, {"market": "ETH/USDT:USDT", "phase": "BEAR", "bias": "BEARISH"})

    assert picked is None


def test_strategy_filter_long_mode_accepts_long_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = StrategyFilterEngine({
        "LONG_SIGNAL": slot_engine.Signal(True, 90.0, side="long"),
    })

    picked = engine._evaluate_sub_market_strategy_frames(
        {}, {"market": "ETH/USDT:USDT", "direction_mode": "long",
             "phase": "WEAK BULL", "bias": "BULLISH"})

    assert picked is not None
    assert picked["side"] == "long"


def test_strategy_filter_both_mode_accepts_long_and_short_pools(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = StrategyFilterEngine({
        "LONG_SIGNAL": slot_engine.Signal(True, 90.0, side="long"),
        "SHORT_SIGNAL": slot_engine.Signal(True, 80.0, side="short"),
    })

    picked = engine._evaluate_sub_market_strategy_frames(
        {}, {"market": "ETH/USDT:USDT", "direction_mode": "both",
             "phase": "WEAK BULL", "bias": "BULLISH"})

    assert picked is not None
    assert picked["strategy"] == "LONG_SIGNAL"
    assert picked["side"] == "long"


def test_strategy_filter_both_mode_rejects_short_signal_in_bull_context(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = StrategyFilterEngine({
        "SHORT_SIGNAL": slot_engine.Signal(True, 90.0, side="short"),
    })

    picked = engine._evaluate_sub_market_strategy_frames(
        {}, {"market": "XAUT/USDT:USDT", "direction_mode": "both",
             "phase": "WEAK BULL", "bias": "BULLISH"})

    assert picked is None


def _timing_frame(last_bars, spike_index=None):
    rows = []
    for i in range(20):
        close = 100.0 - i * 0.25
        rows.append({"open": close + 0.05, "high": close + 0.55,
                     "low": close - 0.45, "close": close, "volume": 100.0})
    for i in range(20):
        close = 95.0 - i * 0.25
        rows.append({"open": close + 0.05, "high": close + 0.55,
                     "low": close - 0.45, "close": close, "volume": 100.0})
    for i in range(20):
        close = 90.0 + (0.2 if i % 2 else -0.2)
        rows.append({"open": close + 0.05, "high": close + 0.55,
                     "low": close - 0.45, "close": close, "volume": 100.0})
    if spike_index is not None:
        rows[spike_index]["high"] = 110.0
    rows.extend(last_bars)
    forming = dict(rows[-1])
    forming["open"] = forming["close"]
    forming["high"] = forming["close"] + 0.05
    forming["low"] = forming["close"] - 0.05
    rows.append(forming)
    return pd.DataFrame(rows)


def _timing_frames(last_bars, spike_index=None):
    five = _timing_frame([
        {"open": 90.2, "high": 90.8, "low": 89.2, "close": 89.5, "volume": 100.0},
    ], spike_index=spike_index)
    return {"1m": _timing_frame(last_bars, spike_index=spike_index), "5m": five}


def _bounce_signal(entry_type="BOUNCE"):
    return {"strategy": "SR_EMA_1H", "side": "short", "entry_type": entry_type}


def test_entry_timing_blocks_active_bounce():
    frames = _timing_frames([
        {"open": 91.5, "high": 92.0, "low": 90.9, "close": 91.4, "volume": 100.0},
        {"open": 90.8, "high": 92.0, "low": 90.7, "close": 91.9, "volume": 100.0},
    ])

    timing = slot_engine.PluginSlotEngine._sub_market_entry_timing(
        frames, {"market": "ETH/USDT:USDT"}, _bounce_signal(), _cfg())

    assert timing["ok"] is False
    assert "bounce still rising" in timing["reason"]


def test_entry_timing_accepts_confirmed_bounce_down():
    frames = _timing_frames([
        {"open": 90.4, "high": 90.9, "low": 89.9, "close": 90.5, "volume": 100.0},
        {"open": 90.6, "high": 91.4, "low": 90.2, "close": 91.2, "volume": 100.0},
        {"open": 91.3, "high": 91.9, "low": 91.0, "close": 91.8, "volume": 100.0},
        {"open": 91.9, "high": 92.4, "low": 91.5, "close": 92.2, "volume": 100.0},
        {"open": 92.0, "high": 92.3, "low": 90.5, "close": 90.7, "volume": 100.0},
    ])

    timing = slot_engine.PluginSlotEngine._sub_market_entry_timing(
        frames, {"market": "ETH/USDT:USDT"}, _bounce_signal(), _cfg())

    assert timing["ok"] is True
    assert timing["meta"]["entry_timing"] == "BOUNCE_DOWN"
    assert timing["meta"]["timing_chase_atr"] <= 1.8


def test_entry_timing_bounce_requires_rejection_candle():
    frames = _timing_frames([
        {"open": 90.4, "high": 90.9, "low": 89.9, "close": 90.5, "volume": 100.0},
        {"open": 90.6, "high": 91.4, "low": 90.2, "close": 91.2, "volume": 100.0},
        {"open": 91.3, "high": 91.9, "low": 91.0, "close": 91.8, "volume": 100.0},
        {"open": 91.9, "high": 92.4, "low": 91.5, "close": 92.2, "volume": 100.0},
        {"open": 91.2, "high": 92.1, "low": 90.5, "close": 91.6, "volume": 100.0},
        {"open": 91.4, "high": 91.5, "low": 90.6, "close": 90.8, "volume": 100.0},
    ])

    timing = slot_engine.PluginSlotEngine._sub_market_entry_timing(
        frames, {"market": "ETH/USDT:USDT"}, _bounce_signal(), _cfg())

    assert timing["ok"] is False
    assert "rejection" in timing["reason"]


def test_entry_timing_blocks_chasing_below_bounce_high():
    frames = _timing_frames([
        {"open": 90.4, "high": 90.9, "low": 89.9, "close": 90.5, "volume": 100.0},
        {"open": 90.6, "high": 91.4, "low": 90.2, "close": 91.2, "volume": 100.0},
        {"open": 91.3, "high": 91.9, "low": 91.0, "close": 91.8, "volume": 100.0},
        {"open": 91.9, "high": 92.4, "low": 91.5, "close": 92.2, "volume": 100.0},
        {"open": 92.0, "high": 92.3, "low": 90.5, "close": 90.7, "volume": 100.0},
    ], spike_index=58)

    timing = slot_engine.PluginSlotEngine._sub_market_entry_timing(
        frames, {"market": "ETH/USDT:USDT"}, _bounce_signal("BREAKOUT"), _cfg())

    assert timing["ok"] is False
    assert "ATR below bounce high" in timing["reason"]


def test_entry_timing_can_be_disabled():
    frames = _timing_frames([
        {"open": 91.5, "high": 92.0, "low": 90.9, "close": 91.4, "volume": 100.0},
        {"open": 90.8, "high": 92.0, "low": 90.7, "close": 91.9, "volume": 100.0},
    ])

    timing = slot_engine.PluginSlotEngine._sub_market_entry_timing(
        frames, {"market": "ETH/USDT:USDT"}, _bounce_signal(),
        _cfg(entry_timing=False))

    assert timing["ok"] is True


def test_sub_market_short_stop_is_above_entry_and_target_below(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    result = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        _cfg()))

    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["side"] == "short"
    assert slot["sl_price"] == 105.0
    assert slot["tp_price"] == 95.0
    assert slot["tp2_price"] == 90.0
    assert slot["leverage"] == 1
    assert slot["entry_lev"] == 1
    assert slot["entry_cap"] == 3
    assert slot["be_price"] == 100.0
    assert slot["be_active"] is False
    assert slot["market"] == "BTC/USDT:USDT"


def test_sub_market_open_rejects_long_side_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    result = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT", {"price": 100.0, "score": 80.0, "side": "long"}, _cfg()))

    assert result["status"] == "error"
    assert "SHORT-only" in result["message"]
    assert engine.sub_market_slots[11]["status"] == "empty"


def test_sub_market_direction_mode_matrix():
    assert slot_engine.PluginSlotEngine._sub_allowed_sides(
        {"direction_mode": "short"}) == ("short",)
    assert slot_engine.PluginSlotEngine._sub_allowed_sides(
        {"direction_mode": "long"}) == ("long",)
    assert slot_engine.PluginSlotEngine._sub_allowed_sides(
        {"direction_mode": "both"}) == ("short", "long")


def test_sub_side_info_uses_side_specific_phase_and_trend_fields():
    info = {
        "side": "short", "score": 80.0, "phase": "BEAR",
        "bias": "BEARISH", "supertrend": -1, "rsi": 35.0,
        "traffic_light": "GREEN", "traffic_permission_allowed": True,
        "side_views": {
            "short": {
                "side": "short", "score": 80.0, "phase": "BEAR",
                "bias": "BEARISH", "supertrend": -1, "rsi": 35.0,
            },
            "long": {
                "side": "long", "score": 72.0, "phase": "BULL",
                "bias": "BULLISH", "supertrend": 1, "rsi": 65.0,
                "kdj_j": 61.0,
            },
        },
    }

    long_row = slot_engine.PluginSlotEngine._sub_side_info(
        info, "long", 45.0)

    assert long_row["side"] == "long"
    assert long_row["score"] == 72.0
    assert long_row["phase"] == "BULL"
    assert long_row["bias"] == "BULLISH"
    assert long_row["supertrend"] == 1
    assert long_row["kdj_j"] == 61.0
    assert "traffic_light" not in long_row
    assert "traffic_permission_allowed" not in long_row


def test_sub_scan_both_mode_keeps_both_phases_and_uses_configured_ranking(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    cfg = _cfg(direction_mode="both", sub_market_phase_confirm_enabled=False)
    engine = FakeSleeveEngine({}, cfg)
    engine.settle = "USDT"

    class ScanExchange:
        markets = {
            "ETH/USDT:USDT": {
                "active": True, "swap": True, "settle": "USDT",
            },
        }

        async def fetch_tickers(self):
            return {"ETH/USDT:USDT": {"quoteVolume": 1_000_000_000.0}}

        async def fetch_ohlcv(self, _sym, timeframe="1h", limit=120):
            return [[i, 100.0, 101.0, 99.0, 100.5, 1.0]
                    for i in range(max(120, limit))]

    engine.exchange = ScanExchange()
    monkeypatch.setattr(
        slot_engine.PluginSlotEngine, "_bearish_score",
        staticmethod(lambda _df: (30.0, {
            "rsi": 35.0, "st": -1, "ema": 1, "adx": 35.0,
            "drop": 4.0,
        })))
    monkeypatch.setattr(
        slot_engine.PluginSlotEngine, "_bullish_score",
        staticmethod(lambda _df: (88.0, {
            "rsi": 70.0, "st": 1, "ema_bullish": True, "adx": 40.0,
            "rise_pct": 8.0,
        })))
    monkeypatch.setattr(
        slot_engine.PluginSlotEngine, "_phase_confirm",
        lambda _self, _sym, _df, info, _min_score, _cfg, side="short": (
            ("BULL", "BULLISH") if side == "long" else ("BEAR", "BEARISH")))
    monkeypatch.setattr(
        slot_engine.PluginSlotEngine, "_phase_sequence_for_side",
        lambda _self, *_args, **_kwargs: {
            "light": "GREEN", "permission_allowed": True,
            "entry_allowed": True, "scale_allowed": False,
        })
    monkeypatch.setattr(slot_engine, "traffic_kdj_context", lambda _df: {
        "state": "NEUTRAL", "j": 50.0, "prev_j": 49.0, "slope": 1.0,
    })
    monkeypatch.setattr(slot_engine, "traffic_atr_spike_context",
                        lambda _df: {"state": "ATR_NORMAL", "atr": 2.0,
                                     "atr_pct": 1.5, "atr_avg": 1.6,
                                     "spike": False, "direction": "neutral",
                                     "magnitude": 1.25})

    ranked = asyncio.run(slot_engine.PluginSlotEngine._scan_all_markets(
        engine, max_markets=1, symbols=["ETH/USDT:USDT"],
        phase_cfg=cfg))

    row = ranked["ETH/USDT:USDT"]
    assert row["side"] == "long"
    assert row["phase"] == "BULL"
    assert row["side_views"]["long"]["phase"] == "BULL"
    assert row["side_views"]["short"]["phase"] == "BEAR"
    assert row["side_views"]["long"]["supertrend"] == 1
    assert row["side_views"]["short"]["supertrend"] == -1
    assert row["side_views"]["long"]["traffic_light"] == "GREEN"
    assert "traffic_light" not in row["side_views"]["short"]
    assert row["side_views"]["short"]["kdj_j"] == 50.0
    assert row["side_views"]["short"]["atr_state"] == "ATR_NORMAL"
    opposite = slot_engine.PluginSlotEngine._sub_side_info(
        row, "short", 45.0)
    assert "traffic_light" not in opposite
    assert opposite["kdj_j"] == 50.0
    assert opposite["atr_state"] == "ATR_NORMAL"


def test_sub_market_long_open_uses_buy_order_and_long_levels(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")

    async def fake_prepare(_exchange, _market, _leverage, *, require_flat=True):
        assert require_flat is False

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.trade_setup_ready = True
    engine.exchange = LiveSleeveExchange()

    result = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BULL", "rsi": 60.0,
         "side": "long"},
        _cfg(direction_mode="long", leverage=5)))

    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["side"] == "long"
    assert slot["entry_cap"] == 2
    assert slot["sl_price"] == 95.0
    assert slot["tp_price"] == 105.0
    assert slot["tp2_price"] == 110.0
    assert engine.exchange.orders[0][2] == "buy"
    close_orders = [row for row in engine.exchange.orders if row[2] == "sell"]
    assert len(close_orders) == 2


def test_sub_open_uses_margin_times_vote_boosted_leverage(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    _set_vote(engine, "short", 1.0)

    result = asyncio.run(engine._open_sub_market_slot(
        "ETH/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0,
         "governor_leverage": 2, "governor_level": 2},
        _cfg(risk_pct=20.0)))

    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["entry_cap"] == 3.0
    assert slot["governor_base_leverage"] == 2.0
    assert slot["vote_leverage_at_entry"] == 3.0
    assert slot["vote_leverage_peak"] == 3.0
    assert slot["notional"] == 600.0
    assert slot["entry_margin"] == 200.0
    assert slot["entry_lev"] == 3.0
    assert slot["vote_base_notional"] == 0.0
    assert slot["vote_budget_at_entry"] == 0.0
    assert slot["vote_budget_peak"] == 0.0
    assert engine.sub_market_margin_used() == 200.0


def test_sub_live_open_rejects_order_above_leverage_target(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")

    async def fake_prepare(*_args, **_kwargs):
        return None

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.exchange = LiveSleeveExchange()
    engine.exchange.markets["BTC/USDT:USDT"]["limits"]["amount"]["min"] = 3.0

    result = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "WEAK BEAR", "rsi": 65.0},
        _cfg()))

    assert result["status"] == "error"
    assert "Minimum exchange order" in result["message"]
    assert engine.exchange.orders == []
    assert engine.sub_market_slots[11]["status"] == "empty"


def test_sub_vote_resize_uses_current_mark_price(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    _set_vote(engine, "short", 1.0)
    slot = {"side": "short", "entry_price": 110.0, "size": 2.0,
            "contract_size": 1.0, "entry_margin": 200.0,
            "entry_cap": 3.0, "governor_base_leverage": 2.0}

    target = engine._sub_vote_resize_target_qty(slot, 120.0, _cfg())

    assert target == pytest.approx(600.0 / 120.0)


def test_sub_vote_resize_flattens_on_stop_rearm_failure(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")

    async def fake_prepare(*_args, **_kwargs):
        return None

    class ResizeExchange:
        markets = {}

        def amount_to_precision(self, _market, amount):
            return amount

        async def cancel_order(self, *_args, **_kwargs):
            return {"id": "cancelled"}

        async def create_order(self, *_args, **_kwargs):
            return {"id": "resize-1", "average": 100.0, "filled": 1.0}

    async def fail_stop(_slot_no):
        return False

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = FakeSleeveEngine({}, _cfg())
    engine.dry_run = False
    engine.exchange = ResizeExchange()
    _set_vote(engine, "long", 1.0)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "long",
        "entry_price": 100.0, "size": 2.0, "contract_size": 1.0,
        "entry_margin": 200.0, "entry_cap": 5.0,
        "governor_base_leverage": 1.0, "entry_lev": 1.0,
        "vote_leverage_at_entry": 1.0, "vote_leverage_peak": 1.0,
        "notional": 200.0, "paper": False,
    })
    monkeypatch.setattr(
        engine, "_sub_vote_resize_target_qty", lambda *_args: 3.0)
    monkeypatch.setattr(engine, "_arm_sub_market_stop", fail_stop)

    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))

    assert engine.closed == [(11, "VOTE_RESIZE_STOP_FAILED")]


def test_sub_vote_resize_never_decreases(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    _set_vote(engine, "short", 0.55)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 8.0, "contract_size": 1.0,
        "notional": 800.0, "entry_margin": 200.0, "entry_cap": 5.0,
        "governor_base_leverage": 1.0, "entry_lev": 4.0,
        "vote_leverage_at_entry": 4.0, "vote_leverage_peak": 4.0,
        "paper": True, "sl_price": 110.0,
    })

    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))

    assert slot["size"] == 8.0
    assert slot["entry_margin"] == pytest.approx(200.0)
    assert slot["entry_lev"] == pytest.approx(4.0)
    assert slot["vote_leverage_peak"] == pytest.approx(4.0)


def test_sub_vote_resize_increases_in_range(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    _set_vote(engine, "short", 1.0)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 5.0, "contract_size": 1.0,
        "notional": 500.0, "entry_margin": 200.0, "entry_cap": 5.0,
        "governor_base_leverage": 1.0, "entry_lev": 2.5,
        "vote_leverage_at_entry": 2.5, "vote_leverage_peak": 2.5,
        "paper": True, "sl_price": 110.0,
    })

    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))

    assert slot["size"] == pytest.approx(10.0)
    assert slot["entry_margin"] == pytest.approx(200.0)
    assert slot["entry_lev"] == pytest.approx(5.0)
    assert slot["vote_leverage_peak"] == pytest.approx(5.0)


def test_sub_vote_resize_blocked_when_strategy_over_range(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    _set_vote(engine, "short", 1.0)

    async def over_range(*_args, **_kwargs):
        return 120.0

    monkeypatch.setattr(engine, "_sub_strategy_proximity_live", over_range)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 5.0, "contract_size": 1.0,
        "notional": 500.0, "entry_margin": 200.0, "entry_cap": 5.0,
        "governor_base_leverage": 1.0, "entry_lev": 2.5,
        "vote_leverage_at_entry": 2.5, "vote_leverage_peak": 2.5,
        "paper": True, "sl_price": 110.0,
        "strategy": "TEST_STRATEGY",
    })

    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))

    assert slot["size"] == 5.0
    assert slot["entry_lev"] == pytest.approx(2.5)
    assert slot["vote_leverage_peak"] == pytest.approx(2.5)


def test_legacy_sub_slot_can_ratchet_up(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    _set_vote(engine, "short", 0.5)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 2.0, "contract_size": 1.0,
        "notional": 200.0,
        "entry_margin": 200.0, "entry_cap": 5.0,
        "paper": True, "sl_price": 110.0,
    })

    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))
    assert slot["size"] == 2.0
    assert slot["entry_margin"] == pytest.approx(200.0)
    assert slot["governor_base_leverage"] == pytest.approx(1.0)
    assert slot["vote_leverage_peak"] == pytest.approx(1.0)

    engine._last_sub_vote_resize_sweep = 0.0
    slot["last_vote_resize_at"] = 0.0
    _set_vote(engine, "short", 1.0)
    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))
    assert slot["size"] == pytest.approx(10.0)
    assert slot["entry_margin"] == pytest.approx(200.0)
    assert slot["entry_lev"] == pytest.approx(5.0)
    assert slot["vote_leverage_peak"] == pytest.approx(5.0)


def test_sub_vote_resize_partial_fill_keeps_ratchet_open(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")

    async def fake_prepare(*_args, **_kwargs):
        return None

    async def ok_arm(*_args, **_kwargs):
        return True

    class PartialResizeExchange:
        markets = {}

        def amount_to_precision(self, _market, amount):
            return amount

        async def cancel_order(self, *_args, **_kwargs):
            return {"id": "cancelled"}

        async def create_order(self, *_args, **_kwargs):
            return {"id": "resize-1", "average": 100.0, "filled": 1.0}

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = FakeSleeveEngine({}, _cfg())
    engine.dry_run = False
    engine.exchange = PartialResizeExchange()
    _set_vote(engine, "short", 1.0)
    monkeypatch.setattr(engine, "_arm_sub_market_stop", ok_arm)
    monkeypatch.setattr(engine, "_arm_sub_market_tp", ok_arm)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 5.0, "contract_size": 1.0,
        "notional": 500.0, "entry_margin": 200.0, "entry_cap": 5.0,
        "governor_base_leverage": 1.0, "entry_lev": 2.5,
        "vote_leverage_at_entry": 2.5, "vote_leverage_peak": 2.5,
        "paper": False, "sl_price": 110.0,
    })

    asyncio.run(engine._resize_sub_market_slots_for_vote(
        {slot["market"]: {"price": 100.0}}, _cfg()))

    assert slot["size"] == pytest.approx(6.0)
    # Only the filled portion advances effective leverage, so a later sweep tops up.
    assert slot["entry_margin"] == pytest.approx(200.0)
    assert slot["entry_lev"] == pytest.approx(3.0)
    assert slot["vote_leverage_peak"] == pytest.approx(3.0)


def test_sub_market_open_requires_orange_but_ignores_technical_vetoes(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    direct_bear = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT",
        {"price": 100.0, "score": 80.0, "phase": "BEAR", "rsi": 65.0},
        _cfg()))
    allowed = asyncio.run(engine._open_sub_market_slot(
        "ETH/USDT:USDT",
        {"price": 100.0, "score": 5.0, "phase": "WEAK BEAR", "rsi": 10.0,
         "atr_pct": 0.04, "exhaustion": 99.0, "exhausted": True,
         "supertrend": 1, "ema_bearish": False},
        _cfg()))

    assert direct_bear["status"] == "error"
    assert "Traffic light blocked" in direct_bear["message"]
    assert allowed["status"] == "ok"
    assert engine.sub_market_slots[11]["status"] == "open"
    assert engine.sub_market_slots[11]["entry_rsi"] == 10.0


def test_sub_market_scale_requires_green_after_orange(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()
    engine._phase_sequences = {}
    engine._save_sub_market_slots = lambda: None
    engine.portfolio_notional_limit = lambda: 100000.0
    _set_vote(engine, "short", 1.0)
    engine.sub_market_slots[11].update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 1.0, "notional": 100.0,
        "contract_size": 1.0, "entry_lev": 1.0, "entry_cap": 3.0,
        "leverage": 1.0, "scale_stage": 1, "entry_margin": 100.0,
        "governor_base_leverage": 1.0,
        "vote_leverage_at_entry": 1.0, "vote_leverage_peak": 1.0,
        "paper": True, "vote_budget_at_entry": 0.0,
        "vote_budget_peak": 0.0,
    })
    slot = engine.sub_market_slots[11]
    cfg = _cfg(leverage=3)

    held = asyncio.run(engine._scale_sub_market_slot(
        11, 100.0, {"phase": "BEAR", "rsi": 65.0}, cfg))
    assert held is False
    assert slot["scale_stage"] == 1
    assert slot["size"] == 1.0

    reset = engine._phase_sequence(
        "SUB:ETH/USDT:USDT", "BULL", advance=True)
    assert reset["light"] == "RED"
    orange = engine._phase_sequence(
        "SUB:ETH/USDT:USDT", "WEAK BEAR", advance=True)
    assert orange["light"] == "ORANGE"
    scaled = asyncio.run(engine._scale_sub_market_slot(
        11, 100.0, {"phase": "BEAR", "rsi": 65.0}, cfg))
    assert scaled is True
    assert slot["scale_stage"] == 2
    assert slot["size"] == pytest.approx(3.0)
    assert slot["entry_margin"] == pytest.approx(100.0)
    assert slot["entry_lev"] == pytest.approx(3.0)
    assert slot["governor_base_leverage"] == pytest.approx(1.0)
    assert slot["vote_leverage_at_entry"] == pytest.approx(1.0)
    assert slot["vote_leverage_peak"] == pytest.approx(3.0)
    assert slot["vote_budget_at_entry"] == 0.0
    assert slot["vote_budget_peak"] == 0.0


def test_sub_market_live_scale_drives_exchange_leverage_to_cap(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    leverage_calls = []

    async def fake_prepare(exchange, market, leverage, *, require_flat=True):
        leverage_calls.append((exchange, market, leverage, require_flat))

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.exchange = LiveSleeveExchange()
    engine._phase_sequences = {}
    engine._save_sub_market_slots = lambda: None
    engine.portfolio_notional_limit = lambda: 100000.0
    _set_vote(engine, "short", 1.0)
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 1.0, "notional": 100.0,
        "contract_size": 1.0, "entry_lev": 1.0, "entry_cap": 3.0,
        "market_leverage": 1.0, "leverage": 1.0, "scale_stage": 1,
        "governor_base_leverage": 1.0,
        "vote_leverage_at_entry": 1.0, "vote_leverage_peak": 1.0,
        "entry_margin": 100.0, "paper": False, "sl_price": 105.0,
        "tp_price": 95.0, "stop_order_id": "stop-1", "tp_order_id": "tp-1",
    })
    slot = engine.sub_market_slots[11]

    engine._phase_sequence("SUB:BTC/USDT:USDT", "BULL", advance=True)
    engine._phase_sequence("SUB:BTC/USDT:USDT", "WEAK BEAR", advance=True)
    scaled = asyncio.run(engine._scale_sub_market_slot(
        11, 100.0, {"phase": "BEAR", "rsi": 65.0}, _cfg(leverage=3)))

    assert scaled is True
    assert leverage_calls == [
        (engine.exchange, "BTC/USDT:USDT", 5, False)]
    assert slot["market_leverage"] == 5.0
    assert slot["entry_lev"] == pytest.approx(3.0)
    assert slot["size"] == pytest.approx(3.0)
    assert engine.trade_setup_leverage == 5


def test_sub_market_live_scale_always_sets_exchange_leverage_first(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    leverage_calls = []

    async def fake_prepare(exchange, market, leverage, *, require_flat=True):
        leverage_calls.append((exchange, market, leverage, require_flat))

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = SleeveOpenEngine()
    engine.dry_run = False
    engine.exchange = LiveSleeveExchange()
    engine._phase_sequences = {}
    engine._save_sub_market_slots = lambda: None
    engine.portfolio_notional_limit = lambda: 100000.0
    _set_vote(engine, "short", 1.0)
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 1.0, "notional": 100.0,
        "contract_size": 1.0, "entry_lev": 1.0, "entry_cap": 3.0,
        "market_leverage": 3.0, "leverage": 1.0, "scale_stage": 1,
        "governor_base_leverage": 1.0,
        "vote_leverage_at_entry": 1.0, "vote_leverage_peak": 1.0,
        "entry_margin": 100.0, "paper": False, "sl_price": 105.0,
        "tp_price": 95.0, "stop_order_id": "stop-1", "tp_order_id": "tp-1",
    })
    slot = engine.sub_market_slots[11]

    engine._phase_sequence("SUB:BTC/USDT:USDT", "BULL", advance=True)
    engine._phase_sequence("SUB:BTC/USDT:USDT", "WEAK BEAR", advance=True)
    scaled = asyncio.run(engine._scale_sub_market_slot(
        11, 100.0, {"phase": "BEAR", "rsi": 65.0}, _cfg(leverage=3)))

    assert scaled is True
    assert leverage_calls == [(engine.exchange, "BTC/USDT:USDT", 5, False)]
    assert slot["market_leverage"] == 5.0
    assert slot["entry_lev"] == pytest.approx(3.0)
    assert slot["size"] == pytest.approx(3.0)


def test_bear_exhaustion_flags_stretched_oversold_leg():
    rows = []
    price = 100.0
    for _ in range(70):
        close = price * 0.985
        rows.append({"open": price, "high": price * 1.002,
                     "low": close * 0.997, "close": close,
                     "volume": 100.0})
        price = close
    rows[-1]["low"] = rows[-1]["close"] * 0.97
    rows[-1]["volume"] = 300.0
    rows.append({"open": price, "high": price, "low": price,
                 "close": price, "volume": 100.0})
    frame = pd.DataFrame(rows)

    score, breakdown = slot_engine.PluginSlotEngine._bearish_score(frame)
    exhaustion = slot_engine.PluginSlotEngine._bear_exhaustion(frame, breakdown)

    assert score >= 60
    assert exhaustion["exhausted"] is True
    assert exhaustion["score"] >= 60
    assert any(reason.startswith("STRETCH") or reason.startswith("RSI")
               for reason in exhaustion["reasons"])


def test_sub_market_open_assigns_rolling_identifier(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())

    assert engine.sub_market_open_slot(11, "BTC/USDT:USDT", 100.0, 1.0, 102.0)
    assert engine.sub_market_open_slot(12, "ETH/USDT:USDT", 50.0, 1.0, 51.0)

    assert engine.sub_market_slots[11]["roll_id"] == "R0001"
    assert engine.sub_market_slots[12]["roll_id"] == "R0002"


def test_restored_sub_market_state_preserves_side(tmp_path, monkeypatch):
    state_file = tmp_path / "slots.json"
    state_file.write_text(json.dumps({"slots": {"11": {
        "slot_no": 11, "market": "BTC/USDT:USDT", "side": "long",
        "status": "open", "entry_price": 100.0, "size": 1.0,
    }}}), encoding="utf-8")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", state_file)

    engine = SleeveOpenEngine()

    assert engine.sub_market_slots[11]["side"] == "long"


def test_manage_repairs_long_style_levels_and_closes_short_on_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    cfg = _cfg()
    engine = FakeSleeveEngine({}, cfg)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "BTC/USDT:USDT", "entry_price": 100.0,
        "size": 1.0, "contract_size": 1.0, "paper": True,
        "sl_price": 98.0, "tp_price": 104.0, "sl_pct": 0.0,
    })

    asyncio.run(engine._manage_sub_market_slots(
        {"BTC/USDT:USDT": {"price": 103.0, "score": 80.0}}, cfg))

    assert engine.closed == [(11, "SL")]
    assert slot["sl_price"] == 102.0
    assert slot["tp_price"] == 96.0
    assert slot["tp2_price"] == 92.0
    assert slot["leverage"] == 3
    assert slot["be_price"] == 100.0


def test_main_budget_reclaims_best_positive_sub_and_ignores_swing(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    engine.settle = "USDT"
    engine.free_margin = 100.0

    def open_slot(slot_no, market, pnl, *, kind="sub", paper=False):
        slot = engine.sub_market_slots.setdefault(
            slot_no, dict(engine.sub_market_slots[11]))
        slot.update({
            "status": "open", "market": market, "entry_price": 100.0,
            "size": 1.0, "contract_size": 1.0, "notional": 100.0,
            "leverage": 5.0, "entry_margin": 20.0, "unrealized_pnl": pnl,
            "paper": paper, "type": kind, "side": "short",
        })

    open_slot(11, "ONE/USDT:USDT", 5.0)
    open_slot(12, "TWO/USDT:USDT", 10.0)
    open_slot(13, "SWING/USDT:USDT", 99.0, kind="swing")
    open_slot(14, "PAPER/USDT:USDT", 200.0, paper=True)

    class Exchange:
        async def fetch_ticker(self, _market):
            return {"last": 99.0}

        async def fetch_balance(self, _params):
            return {"USDT": {"free": 110.0}}

    engine.exchange = Exchange()
    freed = asyncio.run(engine._maybe_free_sub_budget(20.0))

    assert engine.closed == [(12, "MAIN_BUDGET_POSITIVE")]
    assert engine.free_margin == 110.0
    assert freed == 10.0


def test_main_budget_closes_worst_negative_sub_when_no_winner(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    engine.settle = "USDT"
    engine.free_margin = 100.0
    for slot_no, market, pnl in (
        (11, "ONE/USDT:USDT", -4.0),
        (12, "TWO/USDT:USDT", -15.0),
    ):
        engine.sub_market_slots[slot_no].update({
            "status": "open", "market": market, "entry_price": 100.0,
            "size": 1.0, "contract_size": 1.0, "notional": 100.0,
            "leverage": 5.0, "entry_margin": 20.0, "unrealized_pnl": pnl,
            "paper": False, "type": "sub", "side": "short",
        })

    class Exchange:
        async def fetch_ticker(self, _market):
            return {"last": 101.0}

        async def fetch_balance(self, _params):
            return {"USDT": {"free": 104.0}}

    engine.exchange = Exchange()
    freed = asyncio.run(engine._maybe_free_sub_budget(20.0))

    assert engine.closed == [(12, "MAIN_BUDGET_NEGATIVE")]
    assert engine.free_margin == 104.0
    assert freed == 4.0


def test_main_budget_fallback_uses_slot_snapshot_after_close_clears_it(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    engine.settle = "USDT"
    engine.free_margin = 100.0
    engine.sub_market_slots[11].update({
        "status": "open", "market": "ONE/USDT:USDT", "entry_price": 100.0,
        "size": 1.0, "contract_size": 1.0, "notional": 100.0,
        "leverage": 5.0, "entry_margin": 20.0, "unrealized_pnl": -30.0,
        "paper": False, "type": "sub", "side": "short",
    })

    class Exchange:
        async def fetch_ticker(self, _market):
            return {"last": 130.0}

        async def fetch_balance(self, _params):
            raise RuntimeError("balance temporarily unavailable")

    async def close_and_clear(slot_no, reason, exit_price=None):
        engine.closed.append((slot_no, reason))
        engine.sub_market_slot_clear(slot_no)
        return True

    engine.exchange = Exchange()
    engine._close_sub_market_slot = close_and_clear
    freed = asyncio.run(engine._maybe_free_sub_budget(20.0))

    fees = (100.0 * slot_engine.ENGINE.MAKER_FEE_PCT
            + 130.0 * slot_engine.ENGINE.TAKER_FEE_PCT)
    expected_delta = 20.0 - 30.0 - fees
    assert engine.closed == [(11, "MAIN_BUDGET_NEGATIVE")]
    assert engine.free_margin == pytest.approx(100.0 + expected_delta)
    assert freed == 0.0
