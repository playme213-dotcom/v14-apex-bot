#!/usr/bin/env python3
"""Pre-trade margin gate: sizing cap, insufficient-margin block, reject backoff."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))

from live import slot_engine as SE  # noqa: E402

E = SE.ENGINE


def bare_engine(equity: float, free_margin: float, dry_run: bool = False):
    eng = object.__new__(E.V14MultiSlotPortfolioEngine)
    eng.account_equity = equity
    eng.free_margin = free_margin
    eng.dry_run = dry_run
    eng.total_realized_pnl = 0.0
    eng.total_closed_trades = 0
    eng.total_win_trades = 0
    eng.daily_realized_pnl = 0.0
    eng.daily_pnl_date = "2026-12-01"
    eng.stats_file = "/tmp/v14_margin_gate_stats.json"
    return eng


def test_affordable_margin_keeps_the_cash_buffer() -> None:
    eng = bare_engine(220.60, 220.60)
    assert eng.affordable_margin(34.09) == pytest.approx(34.09)
    assert eng.affordable_margin(1_000.0) == pytest.approx(220.60 - E.MIN_FREE_MARGIN_USD)


def test_affordable_margin_never_goes_negative() -> None:
    eng = bare_engine(220.60, 1.0)
    assert eng.affordable_margin(50.0) == 0.0


def test_six_x_notional_needs_more_than_equity_at_five_x_leverage() -> None:
    """The dashboard's 6x notional cap is arithmetically unaffordable."""
    equity = 220.60
    notional = equity * 6.0
    required_margin = notional / E.BASE_LEVERAGE
    assert required_margin > equity
    assert required_margin == pytest.approx(264.72, abs=0.01)


def test_equity_notional_ceiling_matches_five_x_margin() -> None:
    """95% of equity notional needs 95% of equity as margin at 5x."""
    equity = 220.60
    assert (equity * 0.95) / E.BASE_LEVERAGE == pytest.approx(equity * 0.19)


def test_rejection_records_backoff_and_message() -> None:
    eng = bare_engine(220.60, 220.60)
    eng.save_statistics = lambda: None
    slot = E.PhysicalSlot(slot_no=3, tier=2, max_lev=4.0, budget_pct=0.12)
    strat = E.StrategyProfile("X_TEST", "Test", tier=2, weight=50, tp1_r=1.5,
                              tp2_r=3.0, win_rate=60.0, max_dd=10.0)
    assert strat.last_margin_reject_time == 0.0
    eng._record_entry_rejection(slot, strat, "gateio insufficient margin")
    assert strat.last_margin_reject_msg == "gateio insufficient margin"
    assert strat.last_margin_reject_time > 0.0


def test_backoff_state_is_in_the_saved_payload_keys() -> None:
    import inspect
    src = inspect.getsource(E.V14MultiSlotPortfolioEngine.save_statistics)
    assert "last_margin_reject_time" in src
    assert "last_margin_reject_msg" in src


def tier_engine(equity: float = 1_000.0):
    eng = object.__new__(E.V14MultiSlotPortfolioEngine)
    eng.account_equity = equity
    eng.base_leverage = 5.0
    eng.slots = {
        1: E.PhysicalSlot(1, 1, 5.0, 0.30),
        2: E.PhysicalSlot(2, 2, 4.0, 0.25),
        3: E.PhysicalSlot(3, 3, 3.0, 0.20),
        4: E.PhysicalSlot(4, 4, 2.0, 0.075),
        5: E.PhysicalSlot(5, 4, 2.0, 0.075),
        6: E.PhysicalSlot(6, 5, 1.0, 0.05),
        7: E.PhysicalSlot(7, 5, 1.0, 0.05),
        8: E.PhysicalSlot(8, 5, 2.0, 0.02, reserved_for="LONG_ONLY"),
    }
    return eng


def test_five_tier_ranks_are_distinct_and_ordered() -> None:
    engine = tier_engine()
    ranks = [engine.tier_rank(engine.slots[number]) for number in (1, 2, 3, 4, 6)]
    assert ranks == [1, 2, 3, 4, 5]
    assert len(set(ranks)) == 5


def test_tier_budgets_use_requested_split_and_total_100() -> None:
    budgets = [E.TIER_TOTAL_BUDGET_PCT[tier] for tier in (1, 2, 3, 4, 5)]
    assert budgets == [30.0, 25.0, 20.0, 15.0, 10.0]
    assert sum(budgets) == pytest.approx(100.0)


def test_per_slot_budget_is_tier_total_divided_by_slot_count() -> None:
    engine = tier_engine(1_000.0)
    for tier in (1, 2, 3, 4, 5):
        total_notional = engine.tier_notional_capacity(tier)
        expected = total_notional / engine.tier_slot_count(tier)
        assert engine.tier_target_notional(tier) == pytest.approx(expected)


def test_dashboard_budget_is_a_fraction_not_a_percent() -> None:
    """A 30% tier on its one 5x slot must display as 30%, not 3000%."""
    engine = E.V14MultiSlotPortfolioEngine()
    assert engine.slots[1].budget_pct == pytest.approx(0.30)
    assert engine.slots[1].budget_pct * 100 == pytest.approx(30.0)
    assert engine.long_only_slot().budget_pct == pytest.approx(0.20)


def test_tier_budget_split_and_long_allocation() -> None:
    assert E.TIER_TOTAL_BUDGET_PCT == {
        1: pytest.approx(30.0), 2: pytest.approx(25.0),
        3: pytest.approx(20.0), 4: pytest.approx(15.0),
        5: pytest.approx(10.0),
    }
    engine = E.V14MultiSlotPortfolioEngine()
    assert engine.slots[2].budget_pct == pytest.approx(0.25)
    assert engine.slots[3].budget_pct == pytest.approx(0.20)
    assert engine.slots[4].budget_pct == pytest.approx(0.075)
    assert engine.slots[5].budget_pct == pytest.approx(0.075)
    assert engine.slots[6].budget_pct == pytest.approx(0.05)
    assert engine.slots[7].budget_pct == pytest.approx(0.05)
    assert engine.long_only_slot().budget_pct == pytest.approx(0.20)


def test_engine_version_matches_release_version() -> None:
    release = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert E.ENGINE_VERSION == release


def test_1x_occupancy_does_not_pool_with_2x_budget() -> None:
    engine = tier_engine(1_000.0)
    two_x_capacity = engine.tier_notional_capacity(4)
    engine.slots[6].occupied = True
    engine.slots[6].entry_price = 100.0
    engine.slots[6].size = 1.0
    assert engine.tier_available_notional(4) == pytest.approx(two_x_capacity)
    assert engine.tier_available_notional(5) < engine.tier_notional_capacity(5)


def test_long_only_slot_is_excluded_from_short_tier_budget() -> None:
    engine = tier_engine(1_000.0)
    assert engine.tier_slot_count(5) == 2
    assert engine.long_only_slot().slot_no == 8
    assert engine.tier_used_notional(5) == 0.0
