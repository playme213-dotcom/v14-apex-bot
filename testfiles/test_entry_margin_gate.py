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
                              tp2_r=3.0, be_r=0.9, win_rate=60.0, max_dd=10.0)
    assert strat.last_margin_reject_time == 0.0
    eng._record_entry_rejection(slot, strat, "gateio insufficient margin")
    assert strat.last_margin_reject_msg == "gateio insufficient margin"
    assert strat.last_margin_reject_time > 0.0


def test_backoff_state_is_in_the_saved_payload_keys() -> None:
    import inspect
    src = inspect.getsource(E.V14MultiSlotPortfolioEngine.save_statistics)
    assert "last_margin_reject_time" in src
    assert "last_margin_reject_msg" in src
