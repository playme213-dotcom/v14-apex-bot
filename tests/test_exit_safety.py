"""Fill-confirmation safety for closes, TP1, and scale-ins."""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("LOG_DIR", str(Path(__file__).resolve().parents[1] / "sim" / "logs"))

from for_improvement import slot_engine as base


class FakeExchange:
    def __init__(self, positions=None, order_result=None, raise_on_order=False):
        self.positions = positions or []
        self.order_result = order_result or {"id": "ord-1", "status": "closed"}
        self.raise_on_order = raise_on_order
        self.orders = []
        self.cancelled = []
        self.leverage_calls = []
        self.events = []

    async def fetch_positions(self, symbols):
        return list(self.positions)

    async def create_order(self, market, kind, side, amount, price=None, params=None):
        self.events.append("create_order")
        self.orders.append({"market": market, "kind": kind, "side": side,
                            "amount": amount, "params": dict(params or {})})
        if self.raise_on_order:
            raise RuntimeError("exchange rejected")
        return dict(self.order_result)

    async def cancel_order(self, order_id, market, params=None):
        self.cancelled.append(str(order_id))
        return {"id": order_id, "status": "canceled"}

    async def set_position_mode(self, hedged, symbol=None):
        return {"mode": "dual"}

    async def set_leverage(self, leverage, symbol=None, params=None):
        self.events.append("set_leverage")
        self.leverage_calls.append(
            (leverage, symbol, dict(params or {})))
        return {"leverage": str(leverage), "pos_margin_mode": "isolated",
                "cross_leverage_limit": "0"}


def _slot(direction="short", size=2.0):
    slot = base.PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=1.0 / 3.0,
        tp1_r=1.5, tp2_r=3.0, sl_dist=0.1)
    slot.occupied = True
    slot.active_strat_key = "X_TEST"
    slot.entry_price = 100.0
    slot.sl_price = 99.5 if direction == "long" else 100.5
    slot.tp1_price = 100.15 if direction == "long" else 99.85
    slot.tp2_price = 100.3 if direction == "long" else 99.7
    slot.size = size
    slot.entry_time = time.time() - 7200.0
    slot.scale_stage = 1
    slot.direction = direction
    slot.stop_order_id = "stop-1"
    return slot


def _strat():
    return base.StrategyProfile(
        "X_TEST", "Test", tier=1, weight=50, tp1_r=1.5, tp2_r=3.0,
        win_rate=60.0, max_dd=10.0)


def _close_engine(exchange, direction="short"):
    eng = object.__new__(base.V14MultiSlotPortfolioEngine)
    eng.dry_run = False
    eng.market = "SOL/USDT:USDT"
    eng.current_price = 95.0
    eng.exchange = exchange
    eng.copy_paper_signals = False
    eng.long_bull_active = False
    eng.strategy_pool = {"X_TEST": _strat()}
    eng.slots = {1: _slot(direction)}
    eng.total_realized_pnl = 0.0
    eng.total_closed_trades = 0
    eng.total_win_trades = 0
    eng.daily_realized_pnl = 0.0
    eng.daily_pnl_date = time.strftime("%Y-%m-%d", time.gmtime())
    eng.saved = 0
    eng.save_statistics = lambda: setattr(eng, "saved", eng.saved + 1)
    return eng


@pytest.mark.parametrize("exchange", [
    FakeExchange(
        positions=[{"symbol": "SOL/USDT:USDT", "side": "short", "contracts": 2.0}],
        order_result={"id": "ord-1", "status": "rejected"}),
    FakeExchange(
        positions=[{"symbol": "SOL/USDT:USDT", "side": "short", "contracts": 2.0}],
        raise_on_order=True),
])
def test_close_failure_keeps_slot_occupied_and_books_nothing(exchange):
    eng = _close_engine(exchange)
    slot = eng.slots[1]
    closed = asyncio.run(eng.close_slot(slot, reason="SL"))
    assert closed is False
    assert slot.occupied is True
    assert slot.size == pytest.approx(2.0)
    assert slot.active_strat_key == "X_TEST"
    assert slot.stop_order_id == "stop-1"
    assert exchange.cancelled == []
    assert eng.total_realized_pnl == 0.0
    assert eng.total_closed_trades == 0
    assert eng.saved == 0


def test_close_books_pnl_only_after_confirmed_fill_and_calls_hook():
    exchange = FakeExchange(positions=[
        {"symbol": "SOL/USDT:USDT", "side": "short", "contracts": 2.0}])
    eng = _close_engine(exchange)
    hooks = []
    eng._on_slot_closed = lambda slot, reason: hooks.append(reason)
    slot = eng.slots[1]
    closed = asyncio.run(eng.close_slot(slot, reason="SL"))
    assert closed is True
    assert exchange.orders and exchange.orders[0]["side"] == "buy"
    assert exchange.orders[0]["params"]["reduceOnly"] is True
    assert exchange.cancelled == ["stop-1"]
    assert hooks == ["SL"]
    assert eng.total_closed_trades == 1
    assert eng.total_realized_pnl == pytest.approx(10.0)
    assert slot.occupied is False
    assert slot.active_strat_key is None


def _scale_engine(direction="long", exchange=None):
    slot = _slot(direction=direction, size=2.0)
    eng = object.__new__(base.V14MultiSlotPortfolioEngine)
    eng.dry_run = False
    eng.market = "SOL/USDT:USDT"
    eng.current_price = 100.0
    eng.exchange = exchange or FakeExchange()
    eng.copy_paper_signals = False
    eng.copier_shadow_test_mode = False
    eng.strategy_pool = {"X_TEST": _strat()}
    eng.strategy_pool["X_TEST"].proximity_pct = 75.0
    eng.slots = {1: slot}
    eng.account_equity = 1000.0
    eng.free_margin = 1000.0
    eng.max_slot_notional_pct = 0.0
    eng.max_portfolio_notional_pct = 0.0
    eng.funnel_pass_strict = True
    eng.rsi_short_mode = "normal"
    eng.volume_probe_active = False
    eng.long_short_conflict = lambda direction: False
    eng.record_notional_peak = lambda price: None
    eng.save_statistics = lambda: None

    async def _noop(*args, **kwargs):
        return None

    eng.arm_slot_exchange_stop = _noop
    eng.rearm_exchange_master_stop_loss = _noop
    return eng, slot


@pytest.mark.parametrize("direction,side,sign", [
    ("long", "buy", 1.0),
    ("short", "sell", -1.0),
])
def test_scale_in_is_direction_aware(direction, side, sign):
    exchange = FakeExchange()
    eng, slot = _scale_engine(direction=direction, exchange=exchange)
    asyncio.run(eng.scale_in_slot(1, 100.0, 105.0))
    assert exchange.orders, "scale-in should submit an order"
    assert exchange.leverage_calls == [
        (5, "SOL/USDT:USDT", {"marginMode": "isolated"})]
    assert exchange.events.index("set_leverage") < exchange.events.index(
        "create_order")
    assert exchange.orders[0]["side"] == side
    assert exchange.orders[0]["amount"] > 2.0
    assert slot.scale_stage == 2
    assert slot.tp1_price == pytest.approx(slot.entry_price + sign * slot.tp1_r * slot.sl_dist, abs=0.01)
    assert slot.tp2_price == pytest.approx(slot.entry_price + sign * slot.tp2_r * slot.sl_dist, abs=0.01)


def test_scale_in_rejected_order_keeps_probe_size():
    exchange = FakeExchange(order_result={"id": "x", "status": "rejected"})
    eng, slot = _scale_engine(direction="long", exchange=exchange)
    asyncio.run(eng.scale_in_slot(1, 100.0, 105.0))
    assert slot.scale_stage == 1
    assert slot.size == pytest.approx(2.0)


def test_scale_in_preserves_margin_and_ratchets_vote_leverage():
    eng, slot = _scale_engine(direction="long")
    slot.size = 1.0
    slot.allocated_margin = 100.0
    slot.entry_cap = 5.0
    slot.governor_base_leverage = 1.0
    slot.vote_leverage_at_entry = 1.0
    slot.vote_leverage_peak = 1.0
    slot.entry_lev = 1.0
    eng.directional_regime = lambda: {
        "state": "long", "raw_state": "long",
        "long_weight": 0.75, "short_weight": 0.25,
    }

    asyncio.run(eng.scale_in_slot(1, 100.0, 105.0))

    assert slot.allocated_margin == pytest.approx(100.0)
    assert slot.governor_base_leverage == pytest.approx(1.0)
    assert slot.vote_leverage_at_entry == pytest.approx(1.0)
    assert slot.vote_leverage_peak == pytest.approx(3.0)
    assert slot.entry_lev == pytest.approx(3.0)
    assert slot.size == pytest.approx(3.0)
    assert slot.vote_budget_at_entry == 0.0
    assert slot.vote_budget_peak == 0.0


def test_scale_in_keeps_structural_margin_when_free_margin_is_tighter():
    eng, slot = _scale_engine(direction="long")
    slot.size = 1.0
    slot.allocated_margin = 100.0
    slot.entry_cap = 5.0
    slot.governor_base_leverage = 1.0
    slot.vote_leverage_at_entry = 1.0
    slot.vote_leverage_peak = 1.0
    slot.entry_lev = 1.0
    eng.free_margin = 70.0
    eng.directional_regime = lambda: {
        "state": "long", "raw_state": "long",
        "long_weight": 1.0, "short_weight": 0.0,
    }

    asyncio.run(eng.scale_in_slot(1, 100.0, 105.0))

    expected_size = (70.0 - base.MIN_FREE_MARGIN_USD) * 5.0 / 100.0
    assert slot.allocated_margin == pytest.approx(100.0)
    assert slot.size == pytest.approx(expected_size)
    assert slot.entry_lev == pytest.approx(expected_size)
    assert slot.vote_leverage_peak == pytest.approx(expected_size)
