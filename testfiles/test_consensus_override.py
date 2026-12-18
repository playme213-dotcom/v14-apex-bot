"""Broker consensus override: 50% = 1x, 75% = 2x, below 50% = blocked."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))

from live import slot_engine as SE  # noqa: E402

E = SE.ENGINE


def _engine(proximities: dict[str, float], enabled=None):
    eng = object.__new__(E.V14MultiSlotPortfolioEngine)
    keys = list(enabled or proximities)
    eng.strategy_pool = {
        key: SimpleNamespace(
            enabled=True,
            proximity_pct=float(proximities.get(key, -100.0)),
        )
        for key in keys
    }
    return eng


@pytest.fixture(autouse=True)
def _consensus_on(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(E, "BROKER_CONSENSUS_ENABLED", True)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_MIN_VOTES", 2)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_1X_PCT", 50.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_2X_PCT", 75.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_1X_LEV", 1.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_2X_LEV", 2.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_STRIKE_MIN", 50.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_STRIKE_2X_MIN", 75.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_STRIKE_MAX", 90.0)


def test_consensus_thresholds_are_50_and_75_percent() -> None:
    cls = E.V14MultiSlotPortfolioEngine
    assert cls.consensus_leverage_for(1, 4, 60.0) == 0.0
    assert cls.consensus_leverage_for(2, 4, 60.0) == 1.0
    assert cls.consensus_leverage_for(3, 4, 80.0) == 2.0
    assert cls.consensus_leverage_for(4, 4, 85.0) == 2.0


def test_consensus_requires_matching_strike_zone() -> None:
    cls = E.V14MultiSlotPortfolioEngine
    assert cls.consensus_leverage_for(2, 4, 60.0) == 1.0
    assert cls.consensus_leverage_for(2, 4, 74.99) == 1.0
    assert cls.consensus_leverage_for(2, 4, 75.0) == 0.0
    assert cls.consensus_leverage_for(2, 4, 80.0) == 0.0
    assert cls.consensus_leverage_for(3, 4, 70.0) == 0.0
    assert cls.consensus_leverage_for(3, 4, 74.99) == 0.0
    assert cls.consensus_leverage_for(3, 4, 75.0) == 2.0
    assert cls.consensus_leverage_for(3, 4, 80.0) == 2.0
    assert cls.consensus_leverage_for(3, 4, 90.0) == 2.0
    assert cls.consensus_leverage_for(3, 4, 90.01) == 0.0
    assert cls.consensus_leverage_for(4, 4, 95.0) == 0.0
    assert cls.consensus_leverage_for(3, 4) == 0.0


def test_consensus_uses_enabled_strategies_as_denominator() -> None:
    eng = _engine({"A": 65.0, "B": -10.0, "C": 60.0, "D": 55.0, "E": -20.0})
    keys, lev, votes, total = eng.consensus_dispatch_candidates(
        ["A", "C", "D"], {"A": 65.0, "C": 60.0, "D": 55.0})
    assert keys == ["A", "C", "D"]
    assert (votes, total) == (3, 5)
    assert lev == 1.0


def test_below_majority_returns_no_override() -> None:
    eng = _engine({"A": 80.0, "B": -10.0, "C": -20.0, "D": -30.0})
    keys, lev, votes, total = eng.consensus_dispatch_candidates(
        ["A"], {"A": 80.0})
    assert keys == []
    assert lev == 0.0
    assert (votes, total) == (1, 4)


def test_consensus_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(E, "BROKER_CONSENSUS_ENABLED", False)
    assert E.V14MultiSlotPortfolioEngine.consensus_leverage_for(4, 4, 85.0) == 0.0


def test_consensus_only_when_the_normal_entry_is_blocked() -> None:
    cls = E.V14MultiSlotPortfolioEngine
    assert not cls.consensus_requires_entry_block(True, True, False, True)
    assert cls.consensus_requires_entry_block(False, True, False, True)
    assert cls.consensus_requires_entry_block(True, False, False, False)
    assert cls.consensus_requires_entry_block(True, True, True, False)


def test_consensus_budget_is_one_fifth_or_two_fifths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(E, "BROKER_CONSENSUS_1X_NOTIONAL_FRAC", 0.2)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_2X_NOTIONAL_FRAC", 0.4)
    eng = object.__new__(E.V14MultiSlotPortfolioEngine)
    eng.account_equity = 1000.0
    eng.max_portfolio_notional_pct = 5.0
    assert eng.consensus_notional_budget(1.0) == pytest.approx(1000.0)
    assert eng.consensus_notional_budget(2.0) == pytest.approx(2000.0)


def test_consensus_entry_has_broker_owned_exit_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(E, "TP1_1TO1", False)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_TP1_R", 1.5)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_TP2_R", 3.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_BE_R", 1.0)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_TRAIL_START_R", 1.5)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_TRAIL_DISTANCE_R", 0.75)
    monkeypatch.setattr(E, "BROKER_CONSENSUS_TIME_STOP_MIN", 360.0)
    eng = object.__new__(E.V14MultiSlotPortfolioEngine)
    slot = E.PhysicalSlot(slot_no=9, tier=4, max_lev=1.0, budget_pct=0.082)
    eng._configure_consensus_slot(slot)
    assert (slot.tp1_r, slot.tp2_r, slot.be_r) == (1.5, 3.0, 1.0)
    assert (slot.trailing_start_r, slot.trailing_distance_r) == (1.5, 0.75)
    assert slot.time_stop_min == 360.0
