"""Long overlay breakeven and trailing-stop behavior."""
from __future__ import annotations

import importlib.util
import os
import time
import asyncio
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))
_SPEC = importlib.util.spec_from_file_location(
    "long_bull_test_engine", ROOT / "for_improvement" / "slot_engine.py")
slot_engine = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(slot_engine)


def _engine(monkeypatch: pytest.MonkeyPatch, *, be_r: float = 1.0,
            trail_start: float = 1.5, trail_distance: float = 0.75):
    monkeypatch.setattr(slot_engine, "ENABLE_LONG_BULL", True)
    # These tests pin the legacy (non-runner) model: TP1 trim + BE, then trail.
    monkeypatch.setattr(slot_engine, "LONG_BULL_PURE_RUNNER", False)
    monkeypatch.setattr(slot_engine, "LONG_BULL_BE_R", be_r)
    monkeypatch.setattr(slot_engine, "LONG_BULL_BE_LOCK_R", 0.0)
    monkeypatch.setattr(slot_engine, "LONG_BULL_TRAIL_START_R", trail_start)
    monkeypatch.setattr(slot_engine, "LONG_BULL_TRAIL_DISTANCE_R", trail_distance)
    engine = SimpleNamespace(
        long_bull_active=True,
        long_bull_entry=100.0,
        long_bull_initial_sl=95.0,
        long_bull_sl=95.0,
        long_bull_tp1=0.0,
        long_bull_tp=115.0,
        long_bull_tp1_hit=False,
        long_bull_tp1_realized=0.0,
        long_bull_entry_time=time.time(),
        long_bull_be_active=False,
        long_bull_trail_active=False,
        dry_run=True,
        rearm_calls=0,
        closed=[],
    )
    engine._rearm_long_stop_async = lambda: setattr(
        engine, "rearm_calls", engine.rearm_calls + 1)
    engine._close_long_bull = lambda price, reason: engine.closed.append(
        (price, reason))
    engine._ratchet_long_stop = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._ratchet_long_stop, engine)
    engine._trim_long_bull_tp1 = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._trim_long_bull_tp1, engine)
    return engine


def test_long_breakeven_moves_stop_to_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(monkeypatch, trail_start=0.0, trail_distance=0.0)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 105.0)
    assert engine.long_bull_sl == 100.0
    assert engine.long_bull_be_active
    assert engine.rearm_calls == 1
    assert engine.closed == []


def test_long_trailing_stop_only_ratchets_up(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(monkeypatch, be_r=0.0)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 108.0)
    assert engine.long_bull_sl == pytest.approx(104.25)
    assert engine.long_bull_trail_active
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 106.0)
    assert engine.long_bull_sl == pytest.approx(104.25)
    assert engine.rearm_calls == 1


def test_long_ratcheted_stop_triggers_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(monkeypatch, be_r=1.0, trail_start=0.0, trail_distance=0.0)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 105.0)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 99.99)
    assert engine.closed == [(99.99, "LONG_SL")]


def test_long_hard_tp_is_ten_atr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slot_engine, "LONG_BULL_ATR_MODE", "legacy")
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP_ATR", 10.0)
    engine = SimpleNamespace(macro_atr_1h=2.0)
    assert slot_engine.V14MultiSlotPortfolioEngine._long_bull_tp_price(
        engine, 100.0, 3.0) == 120.0


def test_long_tp_can_fall_back_to_r_multiple(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slot_engine, "LONG_BULL_ATR_MODE", "legacy")
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP_ATR", 0.0)
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP_R", 3.0)
    engine = SimpleNamespace(macro_atr_1h=2.0)
    assert slot_engine.V14MultiSlotPortfolioEngine._long_bull_tp_price(
        engine, 100.0, 3.0) == 109.0


def test_long_atr_base_uses_4h_stop_and_tp1_with_1d_final_tp(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slot_engine, "LONG_BULL_ATR_MODE", "atr_base")
    monkeypatch.setattr(slot_engine, "LONG_BULL_SL_4H_ATR", 1.0)
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP1_4H_ATR", 1.0)
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP_1D_ATR", 1.0)
    engine = SimpleNamespace(macro_atr_1h=1.5, macro_atr_4h=2.0, macro_atr_1d=8.0)
    assert slot_engine.V14MultiSlotPortfolioEngine._long_bull_sl_distance(engine) == 2.0
    assert slot_engine.V14MultiSlotPortfolioEngine._long_bull_tp1_price(
        engine, 100.0) == 102.0
    assert slot_engine.V14MultiSlotPortfolioEngine._long_bull_tp_price(
        engine, 100.0, 2.0) == 108.0


def _tp1_engine(monkeypatch: pytest.MonkeyPatch):
    engine = _engine(monkeypatch)
    engine.long_bull_size = 2.0
    engine.long_bull_tp1 = 102.0
    engine.long_bull_tp1_hit = False
    engine.long_bull_tp1_realized = 0.0
    engine.total_realized_pnl = 0.0
    engine.daily_realized_pnl = 0.0
    engine.save_statistics = lambda: None
    engine.exchange = SimpleNamespace(
        close_long=lambda qty, price, reason, strategy: engine.closed.append(
            (qty, price, reason)))
    engine._submit_long_exit = lambda qty: None
    return engine


def test_long_tp1_trims_half_and_moves_runner_to_breakeven(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP1_TRIM_PCT", 0.5)
    engine = _tp1_engine(monkeypatch)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 102.0)
    assert engine.long_bull_size == 1.0
    assert engine.long_bull_tp1_hit
    assert engine.long_bull_tp1_realized == pytest.approx(2.0)
    # BE or better: the post-TP1 TP1-distance trail may ratchet above entry.
    assert engine.long_bull_sl >= 100.0
    assert engine.rearm_calls == 1
    assert engine.closed == [(1.0, 102.0, "LONG_TP1")]


def test_long_tp1_does_not_trigger_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slot_engine, "LONG_BULL_TP1_TRIM_PCT", 0.5)
    engine = _tp1_engine(monkeypatch)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 103.0)
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 104.0)
    assert engine.long_bull_tp1_realized == pytest.approx(3.0)
    assert engine.closed == [(1.0, 103.0, "LONG_TP1")]
    assert engine.long_bull_size == 1.0


def test_pure_runner_long_has_no_tp1_trim_and_trails_early(
        monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _tp1_engine(monkeypatch)
    engine.long_bull_size = 2.0
    engine.long_bull_tp1 = 102.0
    monkeypatch.setattr(slot_engine, "LONG_BULL_PURE_RUNNER", True)
    monkeypatch.setattr(slot_engine, "LONG_BULL_RUNNER_TRAIL_START_R", 0.4)
    monkeypatch.setattr(slot_engine, "LONG_BULL_RUNNER_TRAIL_DISTANCE_R", 0.75)
    # Price crosses where TP1 would have been; pure runner must NOT trim.
    slot_engine.V14MultiSlotPortfolioEngine.manage_long_bull_exits(engine, 103.0)
    assert engine.long_bull_size == 2.0
    assert engine.long_bull_tp1_realized == 0.0
    assert not engine.long_bull_tp1_hit
    # Trail armed early (favorable R=0.6 >= 0.4). At +3 the 0.75R trail sits
    # below entry because R (5) is wide; it is not yet a profit lock.
    assert engine.long_bull_trail_active
    assert engine.long_bull_sl == pytest.approx(99.25)
    assert engine.closed == []


def test_long_short_conflict_is_mutually_exclusive() -> None:
    engine = SimpleNamespace(
        long_bull_active=True,
        slots={9: SimpleNamespace(occupied=False, reserved_for="LONG_ONLY")},
    )
    engine.has_open_short = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.has_open_short, engine)
    engine.is_long_slot = staticmethod(
        lambda slot: slot.reserved_for == "LONG_ONLY")
    engine.long_short_conflict = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.long_short_conflict, engine)
    assert engine.long_short_conflict("short")
    assert not engine.long_short_conflict("long")
    engine.long_bull_active = False
    engine.slots[3] = SimpleNamespace(occupied=True, reserved_for=None)
    assert engine.long_short_conflict("long")
    assert not engine.long_short_conflict("short")


def test_only_strict_or_consensus_short_may_override_a_long() -> None:
    cls = slot_engine.V14MultiSlotPortfolioEngine
    assert cls.short_may_override_long(True, 0.0, True)
    assert cls.short_may_override_long(False, 1.0, False)
    assert cls.short_may_override_long(False, 2.0, False)
    assert not cls.short_may_override_long(False, 0.0, True)
    assert not cls.short_may_override_long(True, 0.0, False)


def test_short_override_closes_long_before_returning() -> None:
    calls = []
    engine = SimpleNamespace(
        long_bull_active=True,
        long_bull_last_exit_time=123.0,
        has_open_short=lambda: False,
    )

    def close_long(price, reason):
        calls.append((price, reason))
        engine.long_bull_active = False

    engine._close_long_bull = close_long
    result = asyncio.run(
        slot_engine.V14MultiSlotPortfolioEngine._release_long_for_short(
            engine, 101.0, "TEST_STRAT", "STRICT"))
    assert result
    assert calls == [(101.0, "SHORT_OVERRIDE_STRICT")]
    assert engine.long_bull_last_exit_time == 123.0


def test_short_override_aborts_if_long_remains_open() -> None:
    engine = SimpleNamespace(
        long_bull_active=True,
        long_bull_last_exit_time=123.0,
        has_open_short=lambda: False,
    )
    engine._close_long_bull = lambda price, reason: None
    result = asyncio.run(
        slot_engine.V14MultiSlotPortfolioEngine._release_long_for_short(
            engine, 101.0, "TEST_STRAT", "CONSENSUS"))
    assert not result
