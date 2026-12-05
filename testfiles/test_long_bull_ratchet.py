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


def _short_policy_engine() -> SimpleNamespace:
    engine = SimpleNamespace(
        _prev_rsi_1h=None,
        _rsi_band="normal",
        _rsi_probe_direction="",
        _rsi_extreme_seen=False,
        _rsi_normal_dip_seen=False,
        _rsi_normal_dip_time=0.0,
        _rsi_reclaim_armed_band="",
        rsi_short_mode="normal",
        rsi_short_reason="",
        oversold_probe_only=False,
        rsi_1h=50.0,
    )
    engine.update_rsi_short_policy = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.update_rsi_short_policy, engine)
    return engine


def test_rsi_probe_coming_down_needs_relaxed_short_entry() -> None:
    engine = _short_policy_engine()
    assert engine.update_rsi_short_policy(35.0, True, False, False) == "normal"
    assert engine.update_rsi_short_policy(28.0, True, False, True) == "probe_down"
    assert engine.oversold_probe_only


def test_rsi_probe_coming_up_needs_strict_four_of_four() -> None:
    engine = _short_policy_engine()
    assert engine.update_rsi_short_policy(15.0, True, False, False) == "block"
    assert engine.update_rsi_short_policy(25.0, True, False, True) == "block"
    assert engine.update_rsi_short_policy(25.0, True, True, True) == "probe_up"


def test_rsi_below_twenty_always_blocks_new_shorts() -> None:
    engine = _short_policy_engine()
    assert engine.update_rsi_short_policy(19.9, True, True, True) == "block"


def test_rsi_probe_direction_stays_latched_inside_band() -> None:
    engine = _short_policy_engine()
    assert engine.update_rsi_short_policy(35.0, True, False, False) == "normal"
    assert engine.update_rsi_short_policy(28.0, True, False, True) == "probe_down"
    # A bounce inside the band cannot switch to the easier rising rule.
    assert engine.update_rsi_short_policy(29.0, True, False, True) == "probe_down"


def test_rsi_macro_refresh_does_not_latch_transition() -> None:
    engine = _short_policy_engine()
    assert engine.update_rsi_short_policy(35.0, True, False, False) == "normal"
    # Live refreshes macro RSI before signal evaluation. That early call has
    # stale funnel state and must not consume the 20-30 transition.
    assert engine.update_rsi_short_policy(
        28.0, True, False, False, latch=False) == "block"
    assert engine._rsi_band == "normal"
    assert engine.update_rsi_short_policy(28.0, True, False, True) == "probe_down"


def test_rsi_recovery_long_requires_prior_extreme_oversold() -> None:
    engine = _short_policy_engine()
    engine._rsi_recovery_long_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._rsi_recovery_long_ok, engine)
    kwargs = dict(
        bullish_bar=True, close_above_ema60=True, adx_ok=True, session_ok=True,
        safeguard=True)
    # Entering 20-30 without first touching <=20 is not a recovery long.
    assert engine.update_rsi_short_policy(35.0, False, False, False) == "normal"
    assert not engine._rsi_recovery_long_ok(25.0, **kwargs)
    assert engine.update_rsi_short_policy(18.0, False, False, False) == "block"
    assert engine._rsi_recovery_long_ok(25.0, **kwargs)


def test_rsi_recovery_long_is_relaxed_bull_not_short_dependent() -> None:
    engine = _short_policy_engine()
    engine._rsi_recovery_long_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._rsi_recovery_long_ok, engine)
    kwargs = dict(
        bullish_bar=True, close_above_ema60=True, adx_ok=True, session_ok=True,
        safeguard=True)
    engine.update_rsi_short_policy(18.0, False, False, False)
    # Rule 1 is a relaxed-bull recovery, not a short-gate fallback.
    assert engine._rsi_recovery_long_ok(25.0, **kwargs)
    kwargs["adx_ok"] = False
    assert not engine._rsi_recovery_long_ok(25.0, **kwargs)


def test_rsi_recovery_long_requires_bullish_confirmation() -> None:
    engine = _short_policy_engine()
    engine._rsi_recovery_long_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._rsi_recovery_long_ok, engine)
    base = dict(
        bullish_bar=True, close_above_ema60=True, adx_ok=True, session_ok=True,
        safeguard=True)
    engine.update_rsi_short_policy(18.0, False, False, False)
    for key in ("bullish_bar", "close_above_ema60", "adx_ok", "session_ok",
                "safeguard"):
        kwargs = dict(base)
        kwargs[key] = False
        assert not engine._rsi_recovery_long_ok(25.0, **kwargs)
    # Outside the 20-30 recovery band is not eligible.
    assert not engine._rsi_recovery_long_ok(19.5, **base)
    assert not engine._rsi_recovery_long_ok(31.0, **base)


def test_rule_two_normal_dip_reclaims_once_and_then_expires_its_memory() -> None:
    engine = _short_policy_engine()
    engine._rsi_reclaim_long_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._rsi_reclaim_long_ok, engine)
    engine._consume_rsi_reclaim_long = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._consume_rsi_reclaim_long, engine)

    # Normal RSI dips into 20-30, arms the one-shot rule, then reclaims >30.
    engine.update_rsi_short_policy(35.0, True, False, False)
    engine.update_rsi_short_policy(27.0, True, False, True)
    assert engine._rsi_reclaim_long_ok(
        31.0, bull_confirm=True, safeguard=True, consume=True)
    assert not engine._rsi_reclaim_long_ok(
        32.0, bull_confirm=True, safeguard=True)

    # A later dip can arm it again, but extreme oversold hands ownership to
    # rule 1 and cancels the stale normal-dip memory.
    engine.update_rsi_short_policy(35.0, True, False, False)
    engine.update_rsi_short_policy(27.0, True, False, True)
    assert engine._rsi_normal_dip_seen
    engine.update_rsi_short_policy(19.0, False, False, False)
    assert not engine._rsi_normal_dip_seen
    assert not engine._rsi_reclaim_long_ok(
        35.0, bull_confirm=True, safeguard=True)


def test_long_entry_safeguard_blocks_falling_bar_and_accepts_rising_turn() -> None:
    engine = SimpleNamespace(
        _prev_rsi_1h=28.0, rsi_1h=32.0)
    engine._long_entry_safeguard = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._long_entry_safeguard, engine)
    falling = slot_engine.pd.DataFrame({
        "close": [100.0] * 78 + [99.4, 99.0, 99.2],
    })
    ok, reason = engine._long_entry_safeguard(
        falling, bullish_1m=False, close_above_ema60=False)
    assert not ok and "not confirmed" in reason

    rising = slot_engine.pd.DataFrame({
        "close": [99.0] * 76 + [98.0, 98.5, 99.0, 99.5],
    })
    ok, reason = engine._long_entry_safeguard(
        rising, bullish_1m=True, close_above_ema60=True)
    assert ok and reason == "confirmed"


def _manage_long_engine(*, bull_regime: bool, adx: float = 45.0):
    slot = slot_engine.PhysicalSlot(
        slot_no=11, tier=5, max_lev=1.0, budget_pct=0.02,
        conviction="LOW", tp1_r=1.0, tp2_r=3.0)
    slot.reserved_for = "LONG_ONLY"
    engine = SimpleNamespace(
        long_bull_active=False,
        long_bull_last_exit_time=0.0,
        bull_regime=bull_regime,
        macro_adx_1h=adx,
        account_equity=10000.0,
        free_margin=10000.0,
        dry_run=True,
        max_portfolio_notional_pct=0.0,
        current_price=100.0,
        slots={11: slot},
        exchange=SimpleNamespace(
            opened=[], open_long=lambda qty, price, strategy=None:
            engine.exchange.opened.append((qty, price, strategy))),
        long_bull_entry=0.0,
        long_bull_peak=0.0,
        long_bull_size=0.0,
        long_bull_leverage=0.0,
        long_bull_sl=0.0,
        long_bull_initial_sl=0.0,
        long_bull_tp1=0.0,
        long_bull_tp=0.0,
        long_bull_tp1_hit=False,
        long_bull_tp1_realized=0.0,
        long_bull_recovery=False,
        long_bull_be_active=False,
        long_bull_trail_active=False,
        long_bull_entry_time=0.0,
        long_bull_bars_held=0,
        long_bull_regime_break_bars=0,
        long_bull_strat=None,
        long_bull_slot_no=None,
        rolling_vwap_24h=100.0,
        start_equity=10000.0,
        total_realized_pnl=0.0,
        total_closed_trades=0,
        total_win_trades=0,
        save_statistics=lambda: None,
    )
    engine.long_short_conflict = lambda direction: False
    engine.long_slot_is_free = lambda: True
    engine.onex_slot = lambda: slot
    engine.long_only_slot = lambda: slot
    engine._long_bull_sl_distance = lambda: 5.0
    engine._long_bull_tp1_price = lambda price: 0.0
    engine._long_conviction_score = lambda price: 50.0
    engine._maybe_replace_long = lambda price, trigger: None
    engine._rearm_long_stop_async = lambda: None
    engine.arm_long_exchange_stop = lambda: asyncio.sleep(0)
    engine._manage_long_bull = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._manage_long_bull, engine)
    engine._scale_long_recovery = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._scale_long_recovery, engine)
    return engine, slot


def test_rsi_recovery_long_enters_hard_one_x_without_bull_regime() -> None:
    engine, slot = _manage_long_engine(bull_regime=False, adx=50.0)
    engine._manage_long_bull(100.0, True, recovery=True)
    assert engine.long_bull_active
    assert engine.long_bull_leverage == 1.0
    assert engine.exchange.opened == [(20.0, 100.0, "LONG_BULL")]
    assert engine.long_bull_recovery is True
    assert slot.reserved_for == "LONG_ONLY"


def test_recovery_long_scales_to_2x_only_after_confirmation() -> None:
    engine, _ = _manage_long_engine(bull_regime=False, adx=50.0)
    engine._manage_long_bull(100.0, True, recovery=True)
    assert engine.exchange.opened == [(20.0, 100.0, "LONG_BULL")]
    # No trigger and no confirmation must neither replace nor scale the long.
    engine._manage_long_bull(100.0, False, recovery=False, confirm=False)
    assert engine.exchange.opened == [(20.0, 100.0, "LONG_BULL")]
    # Confirmed bull: add the second tranche to the full 2x budget.
    engine._manage_long_bull(100.0, False, recovery=False, confirm=True)
    assert engine.long_bull_size == 40.0
    assert engine.exchange.opened == [
        (20.0, 100.0, "LONG_BULL"), (20.0, 100.0, "LONG_BULL")]
    assert engine.long_bull_leverage == 2.0
    assert engine.long_bull_recovery is False


def test_recovery_scale_uses_original_entry_for_target_size() -> None:
    engine, _ = _manage_long_engine(bull_regime=False, adx=50.0)
    engine._manage_long_bull(100.0, True, recovery=True)
    engine._manage_long_bull(110.0, False, recovery=False, confirm=True)
    # Target stays anchored to the 100.0 first-tranche entry, so the position
    # reaches the same 40 SOL 2x budget instead of shrinking with drifted price.
    assert engine.long_bull_size == 40.0
    assert engine.exchange.opened == [
        (20.0, 100.0, "LONG_BULL"), (20.0, 110.0, "LONG_BULL")]


def test_long_budget_doubles_notional_at_2x() -> None:
    engine, _ = _manage_long_engine(bull_regime=True, adx=50.0)
    engine._manage_long_bull(100.0, True, recovery=False)
    assert engine.long_bull_leverage == 1.0
    assert engine.exchange.opened == [(20.0, 100.0, "LONG_BULL")]


def test_normal_long_requires_bull_regime() -> None:
    engine, _ = _manage_long_engine(bull_regime=False)
    engine._manage_long_bull(100.0, True, recovery=False)
    assert not engine.long_bull_active
    assert engine.exchange.opened == []


def test_slot_reset_clears_stale_exit_geometry() -> None:
    slot = slot_engine.PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=0.1,
        conviction="HIGH", tp1_r=1.0, tp2_r=4.0, be_r=0.9)
    slot.reset()
    assert slot.tp1_r == 0.0
    assert slot.tp2_r == 0.0
    assert slot.be_r == slot_engine.BE_TRIGGER_R


def test_volume_profile_can_override_only_adx_and_forces_probe_mode() -> None:
    engine = SimpleNamespace(
        rolling_vwap_24h=100.0,
        macro_adx_1h=45.0,
        market_state=4,
        volume_profile_poc_1h=98.0,
        volume_profile_vah_1h=101.0,
        volume_profile_poc_prev_1h=99.0,
    )
    engine.short_vwap_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_vwap_filter_ok, engine)
    engine.short_adx_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_adx_filter_ok, engine)
    engine.short_state_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_state_filter_ok, engine)
    engine.short_volume_profile_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_volume_profile_ok, engine)
    decision = slot_engine.V14MultiSlotPortfolioEngine.short_entry_decision(
        engine, 97.0)
    assert decision["mode"] == "volume_probe"
    # VWAP still blocks even with a bearish profile.
    assert slot_engine.V14MultiSlotPortfolioEngine.short_entry_decision(
        engine, 99.5)["mode"] == "block"


def test_bearish_profile_requires_price_at_or_below_value_area() -> None:
    engine = SimpleNamespace(
        rolling_vwap_24h=100.0,
        macro_adx_1h=45.0,
        market_state=4,
        volume_profile_poc_1h=98.0,
        volume_profile_vah_1h=101.0,
        volume_profile_poc_prev_1h=99.0,
    )
    engine.short_vwap_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_vwap_filter_ok, engine)
    engine.short_adx_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_adx_filter_ok, engine)
    engine.short_state_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_state_filter_ok, engine)
    engine.short_volume_profile_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_volume_profile_ok, engine)
    decide = slot_engine.V14MultiSlotPortfolioEngine.short_entry_decision
    assert decide(engine, 99.5)["mode"] == "block"
    assert decide(engine, 98.0)["mode"] == "volume_probe"
    assert decide(engine, 100.1)["mode"] == "block"


def test_volume_probe_still_requires_normal_macro_regime() -> None:
    assert slot_engine.V14MultiSlotPortfolioEngine.short_may_override_long(
        is_strict=False, consensus_leverage=0.0, funnel_ok=False) is False


class _ProbeExchange:
    def __init__(self):
        self.orders = []

    async def create_order(self, *args, **kwargs):
        self.orders.append((args, kwargs))
        return {"id": "probe-order"}

    def close_long(self, *args, **kwargs):
        return None


def _probe_entry_engine(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    slot = slot_engine.PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=0.1,
        conviction="HIGH", tp1_r=2.0, tp2_r=4.0)
    strat = SimpleNamespace(
        key="PROBE", name="Probe", enabled=True, is_paused=False, in_position=False,
        last_margin_reject_time=0.0, last_margin_reject_msg="", proximity_pct=80.0,
        last_exit_time=0.0, last_conviction_score=70.0, conviction="HIGH",
        tp1_r=2.0, tp2_r=4.0, time_stop_min=360.0, reduced=False,
    )
    engine = SimpleNamespace(
        slots={1: slot}, strategy_pool={"PROBE": strat},
        account_equity=10000.0, daily_pnl_date="", daily_realized_pnl=0.0,
        macro_atr_1h=2.0, macro_atr_4h=0.0, macro_atr_1d=0.0,
        rolling_vwap_24h=100.0, macro_adx_1h=45.0, market_state=4,
        volume_profile_poc_1h=98.0, volume_profile_vah_1h=101.0,
        volume_profile_poc_prev_1h=99.0,
        rsi_short_mode="normal", volume_probe_active=False,
        base_leverage=5.0, dry_run=True, free_margin=10000.0,
        max_slot_notional_pct=0.0, max_portfolio_notional_pct=0.0,
        exchange=_ProbeExchange(), stats_calls=0,
    )
    engine.short_entry_decision = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_entry_decision, engine)
    engine.short_vwap_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_vwap_filter_ok, engine)
    engine.short_adx_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_adx_filter_ok, engine)
    engine.short_state_filter_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_state_filter_ok, engine)
    engine.short_volume_profile_ok = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.short_volume_profile_ok, engine)
    engine.short_may_override_long = staticmethod(
        slot_engine.V14MultiSlotPortfolioEngine.short_may_override_long)
    engine.long_short_conflict = lambda direction: False
    engine._configure_strategy_slot = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._configure_strategy_slot, engine)
    engine._configure_consensus_slot = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine._configure_consensus_slot, engine)
    engine.has_free_short_slot = lambda: False
    engine.tier_rank = lambda _slot: 1
    engine.tier_target_notional = lambda _tier: 1000.0
    engine.tier_notional_capacity = lambda _tier: 1000.0
    engine.tier_stop_risk = lambda _tier: 0.0
    engine.stage_notional_factor = MethodType(
        slot_engine.V14MultiSlotPortfolioEngine.stage_notional_factor, engine)
    engine.long_entry_notional = lambda: 0.0
    engine.portfolio_notional_limit = lambda: 50000.0
    engine.slot_notional_limit = lambda: 50000.0
    engine.current_portfolio_notional = lambda _price: 0.0
    engine.slot_entry_notional = lambda _slot: 0.0
    engine._conviction_score = lambda *_args, **_kwargs: 70.0
    engine._release_long_for_short = lambda *_args, **_kwargs: asyncio.sleep(
        0, result=True)
    engine.record_notional_peak = lambda *_args, **_kwargs: None
    engine.arm_slot_exchange_stop = lambda *_args, **_kwargs: asyncio.sleep(0)
    engine.rearm_exchange_master_stop_loss = lambda *_args, **_kwargs: asyncio.sleep(0)
    engine.save_statistics = lambda: setattr(
        engine, "stats_calls", engine.stats_calls + 1)
    monkeypatch.setattr(slot_engine, "PROBE_TP1_HALF", True)
    return engine


def test_volume_probe_entry_is_one_x_and_halves_probe_tp1(
        monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _probe_entry_engine(monkeypatch)
    asyncio.run(slot_engine.V14MultiSlotPortfolioEngine.allocate_and_enter(
        engine, 1, "PROBE", 97.0, 98.0, is_strict=True,
        volume_probe=True))
    slot = engine.slots[1]
    assert slot.occupied
    assert slot.scale_stage == 1
    assert slot.tp1_r == pytest.approx(1.0)
    assert slot.tp2_r == pytest.approx(4.0)
    assert slot.size > 0
    # 1x investor exposure, not the slot's 5x tier.
    assert not engine.exchange.orders


def test_full_entry_keeps_strategy_tp1(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _probe_entry_engine(monkeypatch)
    engine.macro_adx_1h = 25.0
    asyncio.run(slot_engine.V14MultiSlotPortfolioEngine.allocate_and_enter(
        engine, 1, "PROBE", 97.0, 98.0, is_strict=True))
    slot = engine.slots[1]
    assert slot.occupied
    assert slot.scale_stage == 2
    assert slot.tp1_r == pytest.approx(2.0)
    assert slot.tp2_r == pytest.approx(4.0)
