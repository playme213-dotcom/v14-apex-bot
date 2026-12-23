"""Tests for dedicated short-only sub-market sleeves."""

import asyncio
import json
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

    def _sub_market_config(self):
        return dict(self._cfg)

    async def _scan_all_markets(self, **kwargs):
        return dict(self._ranked)

    async def _open_sub_market_slot(self, market, info, cfg):
        self.opened.append(market)
        return {"status": "ok", "slot": 11}

    async def _sub_market_short_strategy_signal(self, market, info, cfg=None):
        signal = info.get("strategy_signal")
        if not isinstance(signal, dict):
            return None
        if str(signal.get("side", "short") or "short").lower() != "short":
            return None
        return dict(signal)

    async def _close_sub_market_slot(self, slot_no, reason, exit_price=None,
                                     **kwargs):
        self.closed.append((slot_no, reason))
        return True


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

    # An open pre-compaction sleeve keeps being managed SHORT-only, while an
    # empty legacy slot is dropped and never offered for new entries.
    assert engine.sub_market_slots[14]["status"] == "open"
    assert engine.sub_market_slots[14]["side"] == "short"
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
    assert cfg["max_chase_atr"] == 1.8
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
    assert saved["schema"] == "vultr.sub-market-config.v2"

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


def test_sub_market_open_applies_governor_leverage_and_size(tmp_path, monkeypatch):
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
    assert slot["entry_cap"] == 2
    assert slot["governor_level"] == 2
    assert slot["notional"] == 100.0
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
    assert engine.sub_market_slots[11]["order_id"] == "order-1"
    assert engine.sub_market_slots[11]["market_leverage"] == 5
    assert engine.sub_market_slots[11]["entry_lev"] == 1
    assert engine.sub_market_slots[11]["entry_cap"] == 3
    assert engine.trade_setup_leverage == 5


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
    engine.sub_market_slots[11].update({
        "status": "open", "market": "ETH/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 2.0, "notional": 200.0,
        "contract_size": 1.0, "entry_lev": 1.0, "entry_cap": 3.0,
        "leverage": 1.0, "scale_stage": 1, "entry_margin": 100.0,
        "paper": True,
    })
    slot = engine.sub_market_slots[11]
    cfg = _cfg(leverage=3)

    held = asyncio.run(engine._scale_sub_market_slot(
        11, 100.0, {"phase": "BEAR", "rsi": 65.0}, cfg))
    assert held is False
    assert slot["scale_stage"] == 1
    assert slot["size"] == 2.0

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
    assert slot["entry_lev"] == pytest.approx(3.0)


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
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 2.0, "notional": 200.0,
        "contract_size": 1.0, "entry_lev": 1.0, "entry_cap": 3.0,
        "market_leverage": 1.0, "leverage": 1.0, "scale_stage": 1,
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
    engine.sub_market_slots[11].update({
        "status": "open", "market": "BTC/USDT:USDT", "side": "short",
        "entry_price": 100.0, "size": 2.0, "notional": 200.0,
        "contract_size": 1.0, "entry_lev": 1.0, "entry_cap": 3.0,
        "market_leverage": 3.0, "leverage": 1.0, "scale_stage": 1,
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


def test_restored_sub_market_state_is_forced_to_short(tmp_path, monkeypatch):
    state_file = tmp_path / "slots.json"
    state_file.write_text(json.dumps({"slots": {"11": {
        "slot_no": 11, "market": "BTC/USDT:USDT", "side": "long",
        "status": "open", "entry_price": 100.0, "size": 1.0,
    }}}), encoding="utf-8")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", state_file)

    engine = SleeveOpenEngine()

    assert engine.sub_market_slots[11]["side"] == "short"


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
