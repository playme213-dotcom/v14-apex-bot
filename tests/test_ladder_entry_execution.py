"""Entry-execution checks for the market-order ladder path."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import live.slot_engine as live_engine
import live.copier_trading as copier_trading

ENGINE = live_engine.ENGINE
PluginSlotEngine = live_engine.PluginSlotEngine
PhysicalSlot = ENGINE.PhysicalSlot


class _Exchange:
    def __init__(self, market_spec, order_result=None):
        self.market_spec = market_spec
        self.order_result = order_result or {
            "id": "ord-ladder-1", "status": "closed",
            "average": 60.10, "filled": 0.1,
        }
        self.orders = []
        self.cancelled = []
        self.fetched_open_orders = 0

    def market(self, symbol):
        return self.market_spec if symbol == "SOL/USDT:USDT" else {}

    async def create_order(self, symbol, order_type, side, amount,
                           price=None, params=None):
        self.orders.append((symbol, order_type, side, amount, params))
        return dict(self.order_result)

    async def cancel_order(self, order_id, symbol=None, params=None):
        self.cancelled.append(str(order_id))
        return {"id": order_id, "status": "canceled"}

    async def fetch_open_orders(self, symbol):
        self.fetched_open_orders += 1
        return []


def _market_spec(price_tick=0.01, amount_step=0.1, amount_min=0.1,
                 cost_min=None):
    return {
        "contractSize": 1.0,
        "precision": {"price": price_tick, "amount": amount_step},
        "limits": {
            "amount": {"min": amount_min, "max": 300000.0},
            "cost": {"min": cost_min, "max": None},
        },
    }


def _engine(exchange=None):
    engine = object.__new__(PluginSlotEngine)
    engine.market = "SOL/USDT:USDT"
    engine.exchange = exchange or _Exchange(_market_spec())
    engine.dry_run = True
    engine.base_leverage = 5.0
    engine.account_equity = 208.71
    engine.ladder_rungs = {}
    engine.ladder_order_map = {}
    engine.strategy_pool = {}
    engine._entry_counts = {}
    engine.save_statistics = lambda: None
    engine.record_notional_peak = lambda price: None
    return engine


def _slot():
    slot = PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=1.0 / 3.0)
    slot.occupied = True
    slot.active_strat_key = "TEST"
    return slot


def _armed_ladder(engine, price=60.5, lower=58.0, upper=62.0):
    return asyncio.run(engine._place_ladder_entry(
        _slot(), "TEST", "short", price, 3.0,
        3000.0, 50.0, 3333.0, 3000.0, 1.0,
        1.0, 1, 63.5, 57.0, 55.0, 1.0, 2.0, 0.8,
        lookback_low=lower, lookback_high=upper))


def test_preferred_chunks_are_reduced_when_vote_budget_cannot_fund_them(monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    slot = _slot()
    result = asyncio.run(engine._place_ladder_entry(
        slot, "TEST", "short", 60.5, 3.0,
        6.05, 0.1, 69.57, 69.57, 0.1,
        1.0, 1, 63.5, 57.0, 55.0, 1.0, 2.0, 0.8,
        lookback_low=58.0, lookback_high=62.0))

    assert result["requested_count"] == 30
    assert result["effective_count"] == 1
    assert len(result["rungs"]) == 1
    assert result["rungs"][0]["size"] == pytest.approx(0.1)
    assert result["rungs"][0]["price"] == pytest.approx(58.0)
    assert slot.ladder_total_chunks == 1
    assert slot.ladder_lower_band == pytest.approx(58.0)
    assert slot.ladder_upper_band == pytest.approx(62.0)


def test_preferred_chunks_are_kept_when_pair_and_budget_accept_them(monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    result = _armed_ladder(engine)

    assert result["requested_count"] == 30
    assert result["effective_count"] == 30
    assert len(result["rungs"]) == 30
    assert sum(r["size"] for r in result["rungs"]) == pytest.approx(50.0)
    prices = [r["price"] for r in result["rungs"]]
    assert len(set(prices)) == 30
    assert prices[0] == pytest.approx(58.0)
    assert prices[-1] == pytest.approx(62.0)


def test_preferred_chunks_are_reduced_by_pair_price_step_and_range(monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.5)

    engine = _engine()
    result = _armed_ladder(engine, price=60.4, lower=60.0, upper=60.8)

    assert result["requested_count"] == 30
    assert result["effective_count"] == 3
    assert len(result["rungs"]) == 3
    assert result["min_step_price"] == pytest.approx(0.302)


def test_vote_budget_auto_off_fallback_recovers_pair_lot_capacity(monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    slot = _slot()
    result = asyncio.run(engine._place_ladder_entry(
        slot, "TEST", "short", 60.5, 3.0,
        13.91, 0.2, 69.56, 139.12, 0.1,
        2.0, 1, 63.5, 57.0, 55.0, 1.0, 2.0, 0.8,
        lookback_low=58.0, lookback_high=62.0,
        fallback_qty=2.3))

    assert result["fallback_used"] is True
    assert result["vote_budget"] == pytest.approx(0.1)
    assert result["vote_budget_effective"] == pytest.approx(1.0)
    assert result["requested_count"] == 30
    assert result["effective_count"] == 23
    assert len(result["rungs"]) == 23
    assert sum(r["size"] for r in result["rungs"]) == pytest.approx(2.3)
    assert result["target_notional"] == pytest.approx(139.15)
    assert slot.ladder_total_chunks == 23


def test_vote_budget_fallback_keeps_preferred_count_when_leverage_funds_it(
        monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    result = asyncio.run(engine._place_ladder_entry(
        _slot(), "TEST", "short", 60.5, 3.0,
        34.79, 0.6, 69.56, 347.80, 0.1,
        5.0, 2, 63.5, 57.0, 55.0, 1.0, 2.0, 0.8,
        lookback_low=58.0, lookback_high=62.0,
        fallback_qty=5.8))

    assert result["fallback_used"] is True
    assert result["vote_budget_effective"] == pytest.approx(1.0)
    assert result["effective_count"] == 30
    assert len(result["rungs"]) == 30
    assert sum(r["size"] for r in result["rungs"]) == pytest.approx(5.8)


def test_cancel_clears_filled_and_pending_rungs_for_closed_slot():
    engine = _engine()
    engine.ladder_rungs[1] = [
        {"idx": 0, "price": 60.0, "filled": True, "order_id": "old-filled"},
        {"idx": 1, "price": 60.5, "filled": False, "order_id": None},
    ]
    engine.ladder_order_map = {"old-filled": (1, 60.0)}

    cancelled = asyncio.run(engine._cancel_ladder_rungs(1))

    assert cancelled == 1
    assert 1 not in engine.ladder_rungs
    assert engine.ladder_order_map == {}


def test_market_ladder_reconcile_skips_limit_order_fetch():
    engine = _engine()
    engine.ladder_rungs[1] = [
        {"idx": 0, "price": 60.0, "filled": True, "order_id": "market-filled"},
        {"idx": 1, "price": 60.5, "filled": False, "order_id": None},
    ]

    asyncio.run(engine._reconcile_ladder_fills(60.0))

    assert engine.exchange.fetched_open_orders == 0


def test_ladder_post_entry_sets_trade_state_and_marks_strategy_in_position():
    engine = _engine()
    engine.strategy_pool["TEST"] = SimpleNamespace(
        key="TEST", current_slot_no=None, last_exit_time=0.0,
        last_exit_reason="")
    slot = _slot()
    slot.occupied = False
    slot.active_strat_key = None

    engine._run_ladder_post_entry(
        slot, "TEST", "short", 60.5, 3.0,
        63.5, 57.5, 54.5, 1, 1.0, 2.0, 0.8,
        1234.0, 1.0, vote_base_notional=69.57, vote_budget=0.1)

    assert slot.occupied is True
    assert slot.active_strat_key == "TEST"
    assert slot.sl_price == pytest.approx(63.5)
    assert slot.tp1_price == pytest.approx(57.5)
    assert slot.tp2_price == pytest.approx(54.5)
    assert slot.vote_base_notional == pytest.approx(69.57)
    assert slot.vote_budget_at_entry == pytest.approx(0.1)
    assert engine.strategy_pool["TEST"].current_slot_no == 1


@pytest.mark.parametrize("order,rejected", [
    ({"id": "1", "status": "closed"}, False),
    ({"id": "2", "status": "finished"}, False),
    ({"id": "3", "status": "rejected"}, True),
    ({"id": "4", "status": "closed", "finish_as": "reduce_only"}, True),
    ({"id": "5", "status": "open", "error": "boom"}, True),
    (None, True),
])
def test_order_rejected_status_contract(order, rejected):
    assert ENGINE.order_rejected(order) is rejected


def test_market_rung_rejection_keeps_rung_pending_and_acceptance_aggregates(
        monkeypatch):
    engine = _engine(_Exchange(
        _market_spec(),
        order_result={"id": "bad", "status": "rejected"}))
    engine.dry_run = False
    slot = _slot()
    slot.size = 0.0
    slot.entry_price = 0.0
    slot.ladder_total_chunks = 1
    rung = {
        "idx": 0, "price": 58.0, "size": 0.1, "margin": 1.16,
        "filled": False, "filled_size": 0.0,
    }
    engine.ladder_rungs[1] = [rung]
    stop_calls = []

    async def _noop(*args, **kwargs):
        return None

    async def _prepare(*args, **kwargs):
        return None

    async def _stop(slot_arg):
        stop_calls.append(slot_arg.slot_no)

    monkeypatch.setattr(copier_trading, "prepare_copier_account", _prepare)
    engine.arm_slot_exchange_stop = _stop

    asyncio.run(engine._execute_market_ladder_rung(slot, rung, 58.0))
    assert rung["filled"] is False
    assert slot.size == 0.0
    assert stop_calls == []

    engine.exchange.order_result = {
        "id": "good", "status": "closed", "average": 60.10, "filled": 0.1,
    }
    asyncio.run(engine._execute_market_ladder_rung(slot, rung, 60.0))
    assert rung["filled"] is True
    assert rung["filled_price"] == pytest.approx(60.10)
    assert slot.entry_price == pytest.approx(60.10)
    assert slot.size == pytest.approx(0.1)
    assert slot.ladder_chunk_index == 1
    assert stop_calls == [1]
