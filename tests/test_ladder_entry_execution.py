"""Entry-execution checks for the market-order ladder path."""

from __future__ import annotations

import asyncio
import json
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


def test_ladder_band_is_anchored_one_below_and_four_above_entry(monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 1.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 4.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    slot = _slot()
    result = asyncio.run(engine._place_ladder_entry(
        slot, "TEST", "short", 100.0, 3.0,
        3000.0, 30.0, 3333.0, 3000.0, 1.0,
        1.0, 1, 105.0, 95.0, 90.0, 1.0, 2.0, 0.8))

    assert result["effective_count"] == 30
    assert slot.ladder_lower_band == pytest.approx(99.0)
    assert slot.ladder_upper_band == pytest.approx(104.0)
    assert result["rungs"][0]["price"] == pytest.approx(99.0)
    assert result["rungs"][-1]["price"] == pytest.approx(104.0)


def test_long_ladder_mirrors_below_and_above_range(monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 30)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 1.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 4.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    slot = _slot()
    result = asyncio.run(engine._place_ladder_entry(
        slot, "TEST", "long", 100.0, 3.0,
        3000.0, 30.0, 3333.0, 3000.0, 1.0,
        1.0, 1, 95.0, 105.0, 110.0, 1.0, 2.0, 0.8))

    assert result["effective_count"] == 30
    assert slot.ladder_lower_band == pytest.approx(96.0)
    assert slot.ladder_upper_band == pytest.approx(101.0)
    assert result["rungs"][0]["price"] == pytest.approx(101.0)
    assert result["rungs"][-1]["price"] == pytest.approx(96.0)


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


def test_unvoted_budget_wins_equal_chunk_count_with_larger_allocation(
        monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 10)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    result = asyncio.run(engine._place_ladder_entry(
        _slot(), "TEST", "short", 60.5, 3.0,
        60.5, 1.0, 69.56, 242.0, 0.25,
        2.0, 1, 63.5, 57.0, 55.0, 1.0, 2.0, 0.8,
        lookback_low=58.0, lookback_high=62.0,
        fallback_qty=2.5))

    assert result["fallback_used"] is True
    assert result["vote_budget_effective"] == pytest.approx(1.0)
    assert result["effective_count"] == 10
    assert len(result["rungs"]) == 10
    assert sum(r["size"] for r in result["rungs"]) == pytest.approx(2.5)


def test_vote_budget_stays_when_unvoted_budget_cannot_add_chunks(
        monkeypatch):
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_ENABLED", True)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_COUNT", 10)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_FIXED_MARGIN_PCT", 0.0)
    monkeypatch.setattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05)

    engine = _engine()
    result = asyncio.run(engine._place_ladder_entry(
        _slot(), "TEST", "short", 60.5, 3.0,
        544.5, 9.0, 69.56, 242.0, 0.25,
        2.0, 1, 63.5, 57.0, 55.0, 1.0, 2.0, 0.8,
        lookback_low=58.0, lookback_high=62.0,
        fallback_qty=2.5))

    assert result["fallback_used"] is False
    assert result["vote_budget_effective"] == pytest.approx(0.25)
    assert result["effective_count"] == 10
    assert sum(r["size"] for r in result["rungs"]) == pytest.approx(9.0)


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


def test_load_statistics_restores_pending_ladder_rungs(tmp_path):
    engine = _engine()
    engine.stats_file = str(tmp_path / "statistics.json")
    engine.ladder_rungs = {}
    engine.ladder_order_map = {}
    engine.total_realized_pnl = 0.0
    engine.start_equity = 0.0
    engine.start_equity_set = False
    engine.start_margin = 0.0
    engine.start_margin_set = False
    engine.total_closed_trades = 0
    engine.total_win_trades = 0
    engine.daily_pnl_date = ""
    engine.daily_realized_pnl = 0.0
    rungs = [
        {"idx": 0, "price": 99.0, "size": 0.1, "filled": True},
        {"idx": 1, "price": 99.17, "size": 0.1, "filled": False},
    ]
    (tmp_path / "statistics.json").write_text(json.dumps({
        "active_slots": {},
        "ladder_rungs": {"1": rungs},
    }), encoding="utf-8")

    engine.load_statistics()

    assert engine.ladder_rungs[1] == rungs


def test_entry_ladder_band_prices_mirror_long_side():
    assert ENGINE.entry_ladder_band_prices(60.0, "short", 1.0, 4.0) == (
        pytest.approx(59.4), pytest.approx(62.4))
    assert ENGINE.entry_ladder_band_prices(60.0, "long", 1.0, 4.0) == (
        pytest.approx(57.6), pytest.approx(60.6))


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


def _strategy_stub(key="TEST"):
    return SimpleNamespace(
        key=key, current_slot_no=None, last_exit_time=0.0,
        last_exit_reason="", live_closed_trades=0, live_realized_pnl=0.0,
        live_win_trades=0, consec_losses=0, paused_until=0.0)


def _transfer_pair(source_size=0.3, source_entry=100.0,
                   source_direction="short"):
    source = _slot()
    source.slot_no = 1
    source.direction = source_direction
    source.entry_price = source_entry
    source.size = source_size
    source.sl_dist = 5.0
    source.sl_price = (source_entry + 5.0 if source_direction == "short"
                       else source_entry - 5.0)
    source.transfer_target_slot_no = 2
    source.transfer_mode = "source"
    target = _slot()
    target.slot_no = 2
    target.direction = "long" if source_direction == "short" else "short"
    target.entry_price = 0.0
    target.size = 0.0
    target.transfer_source_slot_no = 1
    target.transfer_mode = "target"
    return source, target


def test_directional_gap_check_uses_prior_entry_percentage():
    assert ENGINE.directional_entry_gap_check(98.6, [100.0], 1.5, "short")[0]
    assert not ENGINE.directional_entry_gap_check(98.5, [100.0], 1.5, "short")[0]
    assert ENGINE.directional_entry_gap_check(101.4, [100.0], 1.5, "long")[0]
    assert not ENGINE.directional_entry_gap_check(101.5, [100.0], 1.5, "long")[0]
    assert not ENGINE.directional_entry_gap_check(99.0, [100.0], 0.0, "long")[0]


def test_opposite_transfer_source_requires_profit_and_direction_gap():
    engine = _engine()
    source = _slot()
    source.slot_no = 1
    source.direction = "short"
    source.entry_price = 100.0
    source.size = 0.3
    source.sl_dist = 5.0
    engine.slots = {1: source}

    assert engine._select_opposite_transfer_source("long", 99.0, 1.5) is None
    assert engine._select_opposite_transfer_source("long", 101.0, 0.0) is None
    assert engine._select_opposite_transfer_source(
        "long", 98.5, 1.5) is source


def test_partial_transfer_reduces_source_and_rearms_its_stop():
    engine = _engine()
    source, target = _transfer_pair(source_size=0.3, source_entry=100.0)
    engine.slots = {1: source, 2: target}
    engine.strategy_pool = {"TEST": _strategy_stub()}
    engine.total_realized_pnl = 0.0
    engine.daily_pnl_date = ""
    engine.daily_realized_pnl = 0.0

    ok, closed, fill = asyncio.run(
        engine._partial_close_slot_for_transfer(source, 0.1, 98.0, "TEST"))

    assert ok is True
    assert closed == pytest.approx(0.1)
    assert fill == pytest.approx(98.0)
    assert source.size == pytest.approx(0.2)
    assert source.transfer_closed_qty == pytest.approx(0.1)
    assert source.transfer_realized_usd == pytest.approx(0.2)
    assert engine.total_realized_pnl == pytest.approx(0.2)
    assert engine.daily_realized_pnl == pytest.approx(0.2)


def test_full_transfer_finalizes_source_and_clears_target_link():
    engine = _engine()
    source, target = _transfer_pair(source_size=0.1, source_entry=100.0)
    target.transfer_pending_qty = 0.1
    engine.slots = {1: source, 2: target}
    engine.strategy_pool = {"TEST": _strategy_stub()}
    engine.total_realized_pnl = 0.0
    engine.total_closed_trades = 0
    engine.total_win_trades = 0
    engine.daily_pnl_date = ""
    engine.daily_realized_pnl = 0.0

    asyncio.run(engine._reconcile_transfer_closes(90.0))

    assert source.occupied is False
    assert source.transfer_target_slot_no == 0
    assert target.occupied is True
    assert target.transfer_source_slot_no == 0
    assert target.transfer_pending_qty == 0.0
    assert target.transfer_mode == ""
    assert engine.total_realized_pnl == pytest.approx(1.0)
    assert engine.total_closed_trades == 1
    assert engine.total_win_trades == 1
    assert engine.strategy_pool["TEST"].live_closed_trades == 1
    assert engine.strategy_pool["TEST"].live_win_trades == 1


def test_failed_transfer_close_keeps_pending_and_restores_stop(monkeypatch):
    exchange = _Exchange(
        _market_spec(), order_result={"id": "bad", "status": "rejected"})
    engine = _engine(exchange)
    engine.dry_run = False
    source, target = _transfer_pair(source_size=0.3, source_entry=100.0)
    target.transfer_pending_qty = 0.1
    engine.slots = {1: source, 2: target}
    engine.total_realized_pnl = 0.0
    engine.daily_pnl_date = ""
    engine.daily_realized_pnl = 0.0
    stop_calls = []

    async def _cancel(slot):
        stop_calls.append(("cancel", slot.slot_no))

    async def _arm(slot):
        stop_calls.append(("arm", slot.slot_no))

    engine.cancel_slot_exchange_stop = _cancel
    engine.arm_slot_exchange_stop = _arm

    asyncio.run(engine._reconcile_transfer_closes(98.0))

    assert target.transfer_pending_qty == pytest.approx(0.1)
    assert source.size == pytest.approx(0.3)
    assert source.transfer_closed_qty == 0.0
    assert engine.total_realized_pnl == 0.0
    assert stop_calls == [("cancel", 1), ("arm", 1)]
    assert exchange.orders[-1][2] == "buy"
    assert exchange.orders[-1][4]["reduceOnly"] is True


def test_market_ladder_fill_drains_matching_transfer_close():
    engine = _engine()
    source, target = _transfer_pair(source_size=0.3, source_entry=100.0)
    target.active_strat_key = "TEST"
    target.ladder_total_chunks = 30
    engine.slots = {1: source, 2: target}
    engine.total_realized_pnl = 0.0
    engine.daily_pnl_date = ""
    engine.daily_realized_pnl = 0.0
    rung = {
        "idx": 0, "price": 60.0, "size": 0.1, "margin": 1.2,
        "filled": False, "filled_size": 0.0, "contract_size": 1.0,
    }
    engine.ladder_rungs[2] = [rung]

    asyncio.run(engine._execute_market_ladder_rung(target, rung, 60.0))

    assert rung["filled"] is True
    assert target.size == pytest.approx(0.1)
    assert target.transfer_pending_qty == 0.0
    assert source.size == pytest.approx(0.2)
    assert source.transfer_closed_qty == pytest.approx(0.1)
    assert engine.total_realized_pnl == pytest.approx(4.0)


def test_overwhelming_side_close_skips_active_transfer_target():
    engine = _engine()
    source, target = _transfer_pair(source_size=0.3, source_entry=100.0)
    target.entry_price = 100.0
    target.size = 0.1
    other = _slot()
    other.slot_no = 3
    other.direction = "long"
    other.entry_price = 100.0
    other.size = 0.1
    engine.slots = {1: source, 2: target, 3: other}
    closed = []

    async def _close(slot, reason="MANUAL"):
        closed.append((slot.slot_no, reason))
        return True

    engine.close_slot = _close

    async def _run():
        engine._close_opposing_side_when_overwhelming(90.0)
        await asyncio.sleep(0)

    asyncio.run(_run())

    assert [slot_no for slot_no, _reason in closed] == [3]
    assert closed[0][1] == "OPPOSING_SHORT_OVERWHELMING"


def test_slot_reset_clears_transfer_ledger():
    slot = _slot()
    slot.transfer_source_slot_no = 1
    slot.transfer_target_slot_no = 2
    slot.transfer_pending_qty = 0.3
    slot.transfer_closed_qty = 0.2
    slot.transfer_realized_usd = 12.5
    slot.transfer_mode = "source"

    slot.reset()

    assert slot.transfer_source_slot_no == 0
    assert slot.transfer_target_slot_no == 0
    assert slot.transfer_pending_qty == 0.0
    assert slot.transfer_closed_qty == 0.0
    assert slot.transfer_realized_usd == 0.0
    assert slot.transfer_mode == ""
