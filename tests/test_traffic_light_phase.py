"""Hard RED -> ORANGE -> GREEN phase sequence for main and SUB trading."""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

os.environ["LOG_DIR"] = str(Path(__file__).resolve().parents[1] / "sim" / "logs")
os.environ["V14_TRACE"] = "0"

import live.slot_engine as live_engine
import live.timeframe_features as timeframe_features

BASE = live_engine.ENGINE
PluginSlotEngine = live_engine.PluginSlotEngine


def _kdj(*, continuation: bool = False, exhaustion: bool = False) -> dict:
    if exhaustion:
        return {
            "state": "BEAR_EXHAUSTION", "has_data": True,
            "j": 16.0, "prev_j": 13.0, "slope": 3.0,
            "trigger": False, "proximity": 0.0,
            "continuation": False, "exhaustion": True, "bars": 40,
        }
    if continuation:
        return {
            "state": "BEAR_CONTINUATION", "has_data": True,
            "j": 62.0, "prev_j": 65.0, "slope": -3.0,
            "trigger": False, "proximity": 70.0,
            "continuation": True, "exhaustion": False, "bars": 40,
        }
    return {
        "state": "NEUTRAL", "has_data": True,
        "j": 48.0, "prev_j": 48.0, "slope": 0.0,
        "trigger": False, "proximity": 50.0,
        "continuation": False, "exhaustion": False, "bars": 40,
    }


def _phase_caps(phase: str) -> dict:
    return {"phase": phase, "bias": "NEUTRAL", "short_max": 0.0,
            "long_max": 0.0}


def _engine():
    engine = object.__new__(PluginSlotEngine)
    engine._phase_sequences = {}
    engine._strat_entry_meta = {"X_TEST": {"side": "short"}}
    engine._governor_last = {}
    engine._journal_mode = "live"
    engine.dry_run = True
    engine._test_rsi = 65.0
    slot = BASE.PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=1.0 / 3.0,
        tp1_r=1.5, tp2_r=3.0, sl_dist=0.1)
    engine.slots = {1: slot}
    engine.bottom_exhaustion = lambda: {"ok": False, "score": 0.0}
    engine._slot_is_enabled = lambda slot: True

    def snapshot(strat_key, side=None):
        prior = engine._strat_entry_meta.get(strat_key) or {}
        engine._strat_entry_meta[strat_key] = {
            **prior,
            "tf": "1h",
            "sr": "",
            "side": str(side or prior.get("side") or "short"),
        }

    engine._snapshot_entry_meta = snapshot
    engine._indicator_snapshot = lambda _key, _price: {"rsi": engine._test_rsi}
    engine._governor_verdict = lambda *_args, **_kwargs: SimpleNamespace(
        cell="SHORT|BOUNCE", level=2, leverage=4.0, size_mult=1.0,
        warnings=(), cap=None, wr=55.0, avg_r=0.4, trades=30,
        indicator_level=0, indicator_filters=())
    engine._governor_gate = lambda _verdict: (True, "")
    engine._market_context = lambda: (50, "NO_DATA")
    engine._beta_tp_room_ok = lambda *_args, **_kwargs: True
    engine._spread_ok = lambda *_args, **_kwargs: True
    engine._tf_atr_ref = lambda *_args, **_kwargs: 0.0
    return engine, slot


def _patch_main_super(monkeypatch):
    calls = []

    async def fake_allocate(self, slot_no, strat_key, current_price,
                            lookback_high, direction="short", **kwargs):
        slot = self.slots[slot_no]
        calls.append({
            "max_lev": slot.max_lev,
            "governor_owns_lev": self._governor_owns_lev,
            "direction": direction,
            "bypass": kwargs.get("bypass_entry_filter"),
        })
        slot.entry_cap = float(slot.max_lev)
        return {"status": "ok"}

    monkeypatch.setattr(
        BASE.V14MultiSlotPortfolioEngine, "allocate_and_enter", fake_allocate)
    return calls


def test_traffic_state_requires_red_orange_green_in_order():
    advance = PluginSlotEngine._advance_traffic_light

    red = advance(None, "BULL")
    assert red["light"] == "RED"
    assert red["entry_allowed"] is False
    assert red["scale_allowed"] is False

    orange = advance(red, "WEAK BEAR")
    assert orange["light"] == "ORANGE"
    assert orange["entry_allowed"] is True
    assert orange["scale_allowed"] is False

    green = advance(orange, "BEAR")
    assert green["light"] == "GREEN"
    assert green["entry_allowed"] is False
    assert green["scale_allowed"] is True

    direct = advance(red, "BEAR")
    assert direct["light"] == "RED"
    assert direct["sequence_met"] is False
    assert "WEAK BEAR step not confirmed" in direct["reason"]


def test_traffic_state_falls_back_and_resets():
    advance = PluginSlotEngine._advance_traffic_light
    green = advance(advance(advance(None, "BULL"), "WEAK BEAR"), "BEAR")

    fallback = advance(green, "WEAK BEAR")
    assert fallback["light"] == "RED"
    assert fallback["stage"] == 0
    assert fallback["entry_allowed"] is False
    assert fallback["scale_allowed"] is False
    assert fallback["retest_from_green"] is True
    assert fallback["kdj_state"] == "NO_DATA"
    assert "3 -> 2" in fallback["reason"]

    # 3 -> 2 -> 3 must not skip the reset and reclaim GREEN directly.
    retest = advance(fallback, "BEAR")
    assert retest["light"] == "RED"
    assert retest["scale_allowed"] is False

    # A persisted WEAK BEAR does not silently dissolve a RED 3 -> 2 reset.
    persisted = advance(fallback, "WEAK BEAR")
    assert persisted["light"] == "RED"

    # A true reset to BULL starts a fresh 1 -> 2 -> 3 sequence.
    restarted = advance(fallback, "BULL")
    restart_orange = advance(restarted, "WEAK BEAR")
    assert restart_orange["light"] == "ORANGE"
    assert advance(restart_orange, "BEAR")["light"] == "GREEN"

    # Starting directly on phase 3 is held at RED, and 3 -> 2 resets to RED.
    direct_start = advance(None, "BEAR")
    assert direct_start["light"] == "RED"
    reset = advance(direct_start, "WEAK BEAR")
    assert reset["light"] == "RED"
    orange = advance(advance(reset, "BULL"), "WEAK BEAR")
    assert orange["light"] == "ORANGE"
    assert advance(orange, "BEAR")["light"] == "GREEN"

    for reset_phase in ("BULL", "CONSOLIDATION", "NEUTRAL"):
        reset = advance(green, reset_phase)
        assert reset["light"] == "RED"
        assert reset["sequence_met"] is False


def test_3_to_2_uses_kdj_continuation_or_exhaustion():
    advance = PluginSlotEngine._advance_traffic_light
    green = advance(advance(advance(None, "BULL"), "WEAK BEAR"), "BEAR")

    continued = advance(green, "WEAK BEAR", _kdj(continuation=True))
    assert continued["light"] == "ORANGE"
    assert continued["entry_allowed"] is True
    assert continued["retest_from_green"] is True
    assert continued["kdj_continuation"] is True
    assert continued["kdj_j"] == 62.0
    assert continued["raw_phase"] == "WEAK BEAR"
    assert "3 -> 2" in continued["reason"]
    assert "continuation" in continued["reason"]

    exhausted = advance(green, "WEAK BEAR", _kdj(exhaustion=True))
    assert exhausted["light"] == "RED"
    assert exhausted["stage"] == 0
    assert exhausted["kdj_exhaustion"] is True
    assert "exhaustion" in exhausted["reason"]

    neutral = advance(green, "WEAK BEAR", _kdj())
    assert neutral["light"] == "RED"
    assert "no KDJ continuation edge" in neutral["reason"]


def test_3_to_2_to_3_reclaim_requires_kdj_continuation():
    advance = PluginSlotEngine._advance_traffic_light
    green = advance(advance(advance(None, "BULL"), "WEAK BEAR"), "BEAR")

    orange_retest = advance(green, "WEAK BEAR", _kdj(continuation=True))
    reclaimed = advance(orange_retest, "BEAR", _kdj(continuation=True))
    assert reclaimed["light"] == "GREEN"
    assert reclaimed["scale_allowed"] is True
    assert reclaimed["transition"] == "3->2->3"
    assert "KDJ" in reclaimed["reason"]

    denied_exhaustion = advance(orange_retest, "BEAR", _kdj(exhaustion=True))
    assert denied_exhaustion["light"] == "RED"
    assert denied_exhaustion["scale_allowed"] is False
    assert "denied" in denied_exhaustion["reason"]

    red_retest = advance(green, "WEAK BEAR", _kdj(exhaustion=True))
    denied_neutral = advance(red_retest, "BEAR", _kdj())
    assert denied_neutral["light"] == "RED"
    assert denied_neutral["scale_allowed"] is False


def test_repeat_phase_call_is_idempotent_for_scan_open_paths():
    advance = PluginSlotEngine._advance_traffic_light
    red = advance(None, "BEAR")
    assert advance(red, "BEAR")["light"] == "RED"

    orange = advance(red, "WEAK BEAR", _kdj(continuation=True))
    repeated = advance(orange, "WEAK BEAR")
    assert repeated["light"] == "ORANGE"
    assert repeated["stage"] == 1
    assert repeated["kdj_continuation"] is True


def test_main_update_uses_kdj_for_3_to_2_transition(monkeypatch):
    async def fake_update(_self):
        return None

    monkeypatch.setattr(
        BASE.V14MultiSlotPortfolioEngine, "update_macro_gates", fake_update)
    engine, _slot = _engine()
    advance = PluginSlotEngine._advance_traffic_light
    engine._phase_sequences = {
        "MAIN": advance(advance(advance(None, "BULL"), "WEAK BEAR"), "BEAR")
    }
    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")
    engine._main_traffic_kdj = lambda: _kdj(continuation=True)

    asyncio.run(engine.update_macro_gates())

    state = engine._phase_sequences["MAIN"]
    assert state["light"] == "ORANGE"
    assert state["transition"] == "3->2"
    assert state["kdj_continuation"] is True


def test_main_macro_phase_is_owned_by_macro_gates_not_kdj():
    engine, _slot = _engine()
    engine.market_state = 1
    engine.bull_regime = False
    engine.d1_valid = False
    engine.h4_valid = True
    engine.h1_valid = False
    engine.macro_pass = False

    assert engine._main_macro_phase() == ("WEAK BEAR", "BEARISH")

    engine.bull_regime = True
    assert engine._main_macro_phase() == ("BULL", "BULLISH")


def test_traffic_kdj_helper_is_causal_and_classifies_continuation(monkeypatch):
    import numpy as np
    import pandas as pd

    rows = [{"high": 101.0 + i, "low": 99.0 + i, "close": 100.0 + i}
            for i in range(40)]
    live = {"high": 500.0, "low": 1.0, "close": 250.0}
    seen = []

    def fake_kdj(high, low, close, **kwargs):
        seen.append((len(high), float(high[-1]), float(close[-1])))
        j_values = np.asarray([60.0] * (len(close) - 2) + [65.0, 62.0])
        return j_values, np.zeros(len(close)), np.full(len(close), 70.0)

    monkeypatch.setattr(timeframe_features, "kdj_peak_exhaustion", fake_kdj)
    context = timeframe_features.traffic_kdj_context(
        pd.DataFrame(rows + [live]))

    assert seen == [(40, rows[-1]["high"], rows[-1]["close"])]
    assert context["state"] == "BEAR_CONTINUATION"
    assert context["continuation"] is True
    assert context["exhaustion"] is False
    assert context["bars"] == 40


def test_phase_caps_read_does_not_advance_sequence():
    engine, _slot = _engine()
    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")

    caps = engine.phase_caps()

    assert caps["light"] == "ORANGE"
    assert caps["entry_allowed"] is True
    assert engine._phase_sequences == {}


def test_main_entry_requires_orange_and_rsi_above_sixty(monkeypatch):
    calls = _patch_main_super(monkeypatch)
    engine, slot = _engine()

    for phase in ("BULL", "CONSOLIDATION", "BEAR"):
        engine._phase_sequences.clear()
        engine._raw_phase_caps = lambda phase=phase: _phase_caps(phase)
        assert asyncio.run(engine.allocate_and_enter(
            1, "X_TEST", 100.0, 110.0, direction="short")) is None
    assert calls == []

    engine._phase_sequences.clear()
    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")
    engine._test_rsi = 60.0
    assert asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short")) is None
    assert calls == []

    engine._test_rsi = 65.0
    result = asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short"))
    assert result == {"status": "ok"}
    assert calls[-1]["max_lev"] == 4.0
    assert calls[-1]["governor_owns_lev"] is True
    assert calls[-1]["direction"] == "short"
    assert calls[-1]["bypass"] is False
    assert slot.max_lev == 5.0


def test_main_long_entry_is_blocked_even_at_orange(monkeypatch):
    calls = _patch_main_super(monkeypatch)
    engine, _slot = _engine()
    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")
    engine._strat_entry_meta["X_TEST"]["side"] = "long"

    assert asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 90.0, direction="long")) is None
    assert calls == []


def test_main_scale_requires_green_and_short_side(monkeypatch):
    calls = []

    async def fake_scale(self, slot_no, current_price, lookback_high):
        calls.append((slot_no, current_price, lookback_high))

    monkeypatch.setattr(
        BASE.V14MultiSlotPortfolioEngine, "scale_in_slot", fake_scale)
    engine, slot = _engine()
    slot.occupied = True
    slot.active_strat_key = "X_TEST"

    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")
    asyncio.run(engine.scale_in_slot(1, 100.0, 110.0))
    assert calls == []

    engine._phase_sequences.clear()
    engine._raw_phase_caps = lambda: _phase_caps("BEAR")
    asyncio.run(engine.scale_in_slot(1, 100.0, 110.0))
    assert calls == []

    engine._phase_sequence("MAIN", "WEAK BEAR", advance=True)
    asyncio.run(engine.scale_in_slot(1, 100.0, 110.0))
    assert calls == [(1, 100.0, 110.0)]

    slot.direction = "long"
    asyncio.run(engine.scale_in_slot(1, 100.0, 110.0))
    assert calls == [(1, 100.0, 110.0)]

    slot.direction = "short"
    engine._raw_phase_caps = lambda: _phase_caps("BULL")
    asyncio.run(engine.scale_in_slot(1, 100.0, 110.0))
    assert calls == [(1, 100.0, 110.0)]
