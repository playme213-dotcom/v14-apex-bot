"""Hard RED -> ORANGE -> GREEN phase sequence for main and SUB trading."""

import asyncio
import os
import time
from pathlib import Path
from types import SimpleNamespace

os.environ["LOG_DIR"] = str(Path(__file__).resolve().parents[1] / "sim" / "logs")
os.environ["V14_TRACE"] = "0"

import live.slot_engine as live_engine
import live.timeframe_features as timeframe_features
from live import strategy_pool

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
    engine.safety_halt = False
    engine.copy_paper_signals = False
    engine.trade_setup_ready = True
    engine.funnel_pass_strict = True
    engine.funnel_pass_relaxed = True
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


def _base_engine():
    """Minimal traffic-owned engine that reaches the inherited allocator."""
    engine = object.__new__(PluginSlotEngine)
    slot = BASE.PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=1.0 / 3.0,
        tp1_r=1.5, tp2_r=3.0, sl_dist=0.1)
    strat = SimpleNamespace(
        key="X_TEST", name="Test", enabled=True, is_paused=False,
        paused_until=0.0, in_position=False, last_margin_reject_time=0.0,
        last_margin_reject_msg="", proximity_pct=50.0, last_exit_time=0.0,
        last_exit_reason="", last_conviction_score=70.0, conviction="HIGH",
        tp1_r=1.5, tp2_r=3.0, time_stop_min=360.0, reduced=False,
        weight=50, tier=1)
    engine.slots = {1: slot}
    engine.strategy_pool = {"X_TEST": strat}
    engine._strat_entry_meta = {
        "X_TEST": {"side": "short", "traffic_eligible": True,
                   "sr": "", "desirability": 0.0}}
    engine.traffic_gate_owned = True
    engine.funnel_pass_strict = True
    engine.funnel_pass_relaxed = True
    engine.last_market_data_time = time.time()
    engine.safety_halt = False
    engine.safety_halt_reason = ""
    engine.copy_paper_signals = False
    engine.telegram = None
    engine.market = "X_TEST"
    engine.current_price = 100.0
    engine.account_equity = 10000.0
    engine.free_margin = 10000.0
    engine.dry_run = True
    engine.base_leverage = 5.0
    engine.daily_pnl_date = time.strftime("%Y-%m-%d", time.gmtime())
    engine.daily_realized_pnl = 0.0
    engine.macro_atr_1h = 2.0
    engine.macro_atr_4h = 0.0
    engine.macro_atr_1d = 0.0
    engine.bull_regime = False
    engine.macro_pass = False
    engine.rsi_1h = 50.0
    engine.depth_last_update = 0.0
    engine.depth_bid_levels_map = {}
    engine.depth_ask_levels_map = {}
    engine.depth_bid_vacuum_levels = 0
    engine.depth_ask_vacuum_levels = 0
    engine.depth_bias_side = ""
    engine.depth_bias_strength = 0.0
    engine.depth_btc_bias_side = ""
    engine.depth_btc_imbalance_pct = 0.0
    engine.rolling_vwap_24h = 100.0
    engine.macro_adx_1h = 45.0
    engine.market_state = 4
    engine.volume_profile_poc_1h = 98.0
    engine.volume_profile_vah_1h = 101.0
    engine.volume_profile_poc_prev_1h = 99.0
    engine.rsi_short_mode = "normal"
    engine.volume_probe_active = False
    engine.entry_volume_ratio = 0.0
    engine.sl_atr_source = "1h"
    engine.sl_atr_mult_override = None
    engine.sl_atr_exact = False
    engine.max_slot_notional_pct = 0.0
    engine.max_portfolio_notional_pct = 0.0
    engine._per_slot_budget = False
    engine._governor_owns_lev = False
    engine._gov_mult = 1.0
    engine.fng_value = 50.0
    engine._entry_intents = {}
    engine._entry_counts = {}
    engine.long_short_conflict = lambda direction: False
    engine.fng_entry_allowed = lambda direction: True
    engine.liquidation_entry_guard = lambda direction: {"ok": True, "reason": ""}
    engine.depth_entry_guard = lambda direction: {"ok": True, "reason": ""}

    def _forbidden_direction_gate(*_args, **_kwargs):
        raise AssertionError("VWAP/direction gate must not run when traffic owns permission")

    engine.entry_direction_gate = _forbidden_direction_gate
    engine.short_entry_decision = lambda price: {"mode": "block", "reason": "low RSI"}
    engine.tier_rank = lambda slot: 1
    engine.tier_target_notional = lambda tier: 1000.0
    engine.tier_stop_risk = lambda tier: 0.0
    engine.stage_notional_factor = lambda slot, stage: 1.0
    engine.long_entry_notional = lambda: 0.0
    engine.portfolio_notional_limit = lambda: 50000.0
    engine.slot_notional_limit = lambda: 50000.0
    engine.current_portfolio_notional = lambda price: 0.0
    engine.slot_entry_notional = lambda slot: 0.0
    engine._conviction_score = lambda *_args, **_kwargs: 70.0
    engine._configure_strategy_slot = lambda slot, strat: None
    engine._configure_consensus_slot = lambda slot: None
    engine.record_notional_peak = lambda price: None

    async def _noop(*_args, **_kwargs):
        return None

    engine.arm_slot_exchange_stop = _noop
    engine.rearm_exchange_master_stop_loss = _noop
    engine.save_statistics = lambda: None
    engine.directional_regime = lambda: {}
    engine.liquidation_flow_side = lambda: ""
    return engine, slot, strat


def _patch_main_super(monkeypatch):
    calls = []

    async def fake_allocate(self, slot_no, strat_key, current_price,
                            lookback_high, direction="short", **kwargs):
        slot = self.slots[slot_no]
        calls.append({
            "max_lev": slot.max_lev,
            "entry_lev": getattr(self, "_governor_entry_lev", None),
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
    assert green["entry_allowed"] is True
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


def test_main_traffic_gate_controls_permission_and_funnel_is_timing(monkeypatch):
    calls = _patch_main_super(monkeypatch)
    engine, slot = _engine()

    for phase in ("BULL", "CONSOLIDATION", "BEAR"):
        engine._phase_sequences.clear()
        engine._raw_phase_caps = lambda phase=phase: _phase_caps(phase)
        assert asyncio.run(engine.allocate_and_enter(
            1, "X_TEST", 100.0, 110.0, direction="short")) is None
    assert calls == []

    # ORANGE permission proceeds even with every non-traffic technical read
    # adverse: low RSI, bottom exhaustion and a Governor veto are advisory.
    engine._phase_sequences.clear()
    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")
    engine._test_rsi = 10.0
    engine.bottom_exhaustion = lambda: {
        "ok": True, "recovered": True, "score": 99.0, "evidence": "oversold"}
    engine._governor_gate = lambda _verdict: (False, "Governor veto")
    result = asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short"))
    assert result == {"status": "ok"}
    assert calls[-1]["max_lev"] == 1.0
    assert calls[-1]["entry_lev"] == 1.0
    assert calls[-1]["governor_owns_lev"] is True
    assert calls[-1]["direction"] == "short"
    assert calls[-1]["bypass"] is False
    assert slot.max_lev == 5.0

    # Traffic permission without funnel confirmation is a timing wait.
    engine.funnel_pass_strict = False
    engine.funnel_pass_relaxed = False
    before = len(calls)
    assert asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short")) is None
    assert len(calls) == before

    # GREEN permits fresh entry as well as scaling (orange or green gate).
    engine.funnel_pass_strict = True
    engine.funnel_pass_relaxed = True
    engine._phase_sequences.clear()
    for phase in ("BULL", "WEAK BEAR", "BEAR"):
        engine._phase_sequence("MAIN", phase, advance=True)
    engine._raw_phase_caps = lambda: _phase_caps("BEAR")
    assert engine.phase_caps()["scale_allowed"] is True
    assert engine.phase_caps()["entry_allowed"] is True
    result = asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short"))
    assert result == {"status": "ok"}
    assert len(calls) == before + 1
    assert calls[-1]["max_lev"] == 2.0


def test_price_reaction_survives_stats_reload_and_strategy_cap(monkeypatch):
    engine = object.__new__(PluginSlotEngine)
    engine.strategy_pool = {
        key: SimpleNamespace(enabled=False if key == "PRICE_REACTION" else True)
        for key in ("A", "B", "C", "PRICE_REACTION")
    }
    engine._selection_scope = None

    def fake_base_load_statistics(self):
        self.strategy_pool["PRICE_REACTION"].enabled = False

    monkeypatch.setattr(
        BASE.V14MultiSlotPortfolioEngine, "load_statistics",
        fake_base_load_statistics)
    engine.load_statistics()
    assert engine.strategy_pool["PRICE_REACTION"].enabled is True

    import live.strategy_pool as catalog
    monkeypatch.setattr(catalog, "MAX_ENABLED_STRATEGIES", 2)
    engine.save_statistics = lambda: None
    engine._persist_live_selection = lambda: None
    engine.strategy_pool["PRICE_REACTION"].enabled = False
    engine._enforce_strategy_cap()
    enabled = {key for key, profile in engine.strategy_pool.items()
               if profile.enabled}
    assert "PRICE_REACTION" in enabled
    assert len(enabled) == 2


def test_install_pool_does_not_reuse_saved_toggle_outside_launch_selection(monkeypatch):
    monkeypatch.setenv("ENABLED_STRATEGIES", "A,PRICE_REACTION")
    monkeypatch.delenv("DISABLED_STRATEGIES", raising=False)
    monkeypatch.delenv("REDUCED_STRATEGIES", raising=False)
    monkeypatch.delenv("STRATEGY_TIER_OVERRIDES", raising=False)
    monkeypatch.setattr(
        live_engine, "_profile_from_plugin",
        lambda _meta, _profile_cls: SimpleNamespace(enabled=True, reduced=False))
    monkeypatch.setattr(
        strategy_pool, "load_catalog", lambda *_args: {"_by_key": {}})

    engine = object.__new__(PluginSlotEngine)
    keys = ("A", "STALE", "PRICE_REACTION")
    engine.plugin_strategies = {
        key: SimpleNamespace(META=SimpleNamespace(default_enabled=True))
        for key in keys
    }
    engine.strategy_pool = {
        key: SimpleNamespace(enabled=False, reduced=False) for key in keys
    }
    engine._saved_strategy_states = lambda: {
        "A": True, "STALE": True, "PRICE_REACTION": False}
    engine._saved_strategy_selection = lambda: {"A", "PRICE_REACTION"}

    engine._install_plugin_pool()

    assert engine.strategy_pool["A"].enabled is True
    assert engine.strategy_pool["STALE"].enabled is False
    assert engine.strategy_pool["PRICE_REACTION"].enabled is True


def test_enforce_launch_selection_drops_stale_enabled_flags():
    engine = object.__new__(PluginSlotEngine)
    engine.plugin_strategies = {key: object() for key in ("A", "STALE")}
    engine.strategy_pool = {
        "A": SimpleNamespace(enabled=True),
        "STALE": SimpleNamespace(enabled=True),
    }
    engine._launch_selection = lambda: {"A", "PRICE_REACTION"}
    engine._saved_strategy_selection = lambda: {"A", "PRICE_REACTION"}

    engine._enforce_launch_selection()

    assert engine.strategy_pool["A"].enabled is True
    assert engine.strategy_pool["STALE"].enabled is False


def test_governor_verdict_applies_price_reaction_without_name_error():
    engine = object.__new__(PluginSlotEngine)
    engine._strategy_timeframe = lambda _key: "5m"
    engine._strat_entry_meta = {
        "PRICE_REACTION": {"entry_type": "BOUNCE"}
    }
    verdict = SimpleNamespace(
        size_mult=1.0, warnings=(), cell="SHORT|BOUNCE", level=2,
        leverage=2.0, wr=0.6, avg_r=0.5, trades=30, cap=None)
    engine.governor = SimpleNamespace(evaluate=lambda *_a, **_k: verdict)
    ctx = SimpleNamespace(
        confirmation_score=0.8, touches=20, bias="RESISTANCE",
        zone_center=58.37, continue_rate=0.2, in_zone=True)
    engine._price_reaction = SimpleNamespace(
        get_context=lambda _price, _side: ctx,
        size_multiplier=lambda _price, _side: 1.2)

    out = engine._governor_verdict(
        "SHORT", "PRICE_REACTION", 2.0, price=58.37)

    assert out is verdict
    assert out.size_mult == 1.2


def test_orange_caps_governor_leverage_at_one_or_two_x(monkeypatch):
    calls = _patch_main_super(monkeypatch)
    engine, _slot = _engine()
    engine._raw_phase_caps = lambda: _phase_caps("WEAK BEAR")
    engine._main_traffic_kdj = lambda: _kdj(continuation=False)
    engine._main_traffic_atr_spike = lambda: {}

    assert asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short")) == {"status": "ok"}
    assert engine.phase_caps()["short_max"] == 1.0
    assert calls[-1]["entry_lev"] == 1.0
    assert calls[-1]["max_lev"] == 1.0

    engine._phase_sequences.clear()
    engine._main_traffic_kdj = lambda: _kdj(continuation=True)
    engine.slots[1].max_lev = 1.0
    assert asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short")) == {"status": "ok"}
    assert engine.phase_caps()["short_max"] == 2.0
    assert calls[-1]["entry_lev"] == 2.0
    assert calls[-1]["max_lev"] == 2.0


def test_confirmed_phase_slot_uses_governor_five_x_leverage(monkeypatch):
    calls = _patch_main_super(monkeypatch)
    engine, _slot = _engine()
    engine.phase_caps = lambda: {
        "phase": "BEAR", "bias": "BEARISH", "light": "GREEN",
        "short_max": 5.0, "long_max": 0.0,
        "permission_allowed": True, "entry_allowed": True,
        "scale_allowed": True,
    }
    engine._governor_verdict = lambda *_args, **_kwargs: SimpleNamespace(
        cell="SHORT|BREAKOUT", level=5, leverage=5.0, size_mult=1.0,
        warnings=(), cap=None, wr=60.0, avg_r=0.5, trades=100,
        indicator_level=5, indicator_filters=())

    assert asyncio.run(engine.allocate_and_enter(
        1, "X_TEST", 100.0, 110.0, direction="short")) == {"status": "ok"}
    assert calls[-1]["max_lev"] == 5.0
    assert calls[-1]["entry_lev"] == 5.0


def test_price_reaction_is_always_evaluated_without_funnel():
    engine = object.__new__(PluginSlotEngine)
    engine._strat_entry_meta = {}
    profile = SimpleNamespace(
        in_position=False, desirability=0.0, proximity_pct=0.0)
    engine.strategy_pool = {"PRICE_REACTION": profile}
    engine._enabled_plugins = lambda: [("PRICE_REACTION", object())]
    signal = SimpleNamespace(
        trigger=True, proximity_pct=73.0, side="short",
        desirability=0.68, sr_level="PRICE_REACTION", entry_type="BOUNCE")
    engine._strategy_signal = lambda *_args, **_kwargs: signal

    assert engine._plugin_triggers(
        None, None, None, [], 58.37, 59.0, False, False
    ) == ["PRICE_REACTION"]
    assert engine._strat_entry_meta["PRICE_REACTION"]["side"] == "short"


def test_main_trigger_keeps_short_cohort_but_drops_advisory_desirability_and_sr():
    engine = object.__new__(PluginSlotEngine)
    engine._strat_entry_meta = {}
    engine._enabled_plugins = lambda: [("ZERO_DESIR", object())]
    engine.strategy_pool = {
        "ZERO_DESIR": SimpleNamespace(in_position=False, desirability=99.0)}
    signal = SimpleNamespace(
        trigger=True, proximity_pct=12.0, side="short", desirability=0.0,
        sr_level="", entry_type="BREAKOUT")
    engine._strategy_signal = lambda *_args, **_kwargs: signal

    # No funnel means no trigger timing yet.
    assert engine._plugin_triggers(
        None, None, None, [], 100.0, 110.0, False, False) == []

    keys = engine._plugin_triggers(
        None, None, None, [], 100.0, 110.0, True, False)
    assert keys == ["ZERO_DESIR"]
    meta = engine._strat_entry_meta["ZERO_DESIR"]
    assert meta["traffic_eligible"] is True
    assert meta["desirability"] == 0.0
    assert meta["sr"] == ""


def test_inherited_allocator_exempts_independent_signal_from_cooldown():
    engine, slot, strat = _base_engine()
    strat.last_exit_time = time.time()
    strat.last_exit_reason = "TP1"
    engine._independent_entry_keys = lambda: {"X_TEST"}

    asyncio.run(BASE.V14MultiSlotPortfolioEngine.allocate_and_enter(
        engine, 1, "X_TEST", 100.0, 101.0,
        direction="short", is_strict=True))

    assert slot.occupied is True
    assert slot.active_strat_key == "X_TEST"


def test_inherited_traffic_owned_allocation_ignores_technical_vetoes():
    engine, slot, _strat = _base_engine()

    asyncio.run(BASE.V14MultiSlotPortfolioEngine.allocate_and_enter(
        engine, 1, "X_TEST", 100.0, 101.0,
        direction="short", is_strict=True))

    assert slot.occupied is True
    assert slot.active_strat_key == "X_TEST"


def test_traffic_owned_entries_keep_operational_safety_and_risk_throttles():
    allocate = BASE.V14MultiSlotPortfolioEngine.allocate_and_enter

    # Stale data trips the operational safety halt.
    engine, slot, _ = _base_engine()
    engine.last_market_data_time = 0.0
    asyncio.run(allocate(
        engine, 1, "X_TEST", 100.0, 101.0, direction="short", is_strict=True))
    assert not slot.occupied
    assert engine.safety_halt is True

    # Existing safety halt remains a hard stop even with traffic permission.
    engine, slot, _ = _base_engine()
    engine.dry_run = False
    engine.safety_halt = True
    engine.safety_halt_reason = "exchange mismatch"
    asyncio.run(allocate(
        engine, 1, "X_TEST", 100.0, 101.0, direction="short", is_strict=True))
    assert not slot.occupied

    # Daily loss limit remains a risk throttle.
    engine, slot, _ = _base_engine()
    engine.daily_realized_pnl = -(
        engine.account_equity * BASE.DAILY_LOSS_LIMIT_PCT + 1.0)
    asyncio.run(allocate(
        engine, 1, "X_TEST", 100.0, 101.0, direction="short", is_strict=True))
    assert not slot.occupied

    # Same-strategy re-entry cooldown remains a risk throttle.
    engine, slot, strat = _base_engine()
    strat.last_exit_time = time.time()
    asyncio.run(allocate(
        engine, 1, "X_TEST", 100.0, 101.0, direction="short", is_strict=True))
    assert not slot.occupied

    # Paused strategies remain paused.
    engine, slot, strat = _base_engine()
    strat.is_paused = True
    strat.paused_until = time.time() + 3600.0
    asyncio.run(allocate(
        engine, 1, "X_TEST", 100.0, 101.0, direction="short", is_strict=True))
    assert not slot.occupied


def test_live_short_entry_status_reports_traffic_not_direction_blockers():
    engine = object.__new__(PluginSlotEngine)
    engine.safety_halt = False
    engine.copy_paper_signals = False
    engine.last_market_data_time = time.time()
    engine.phase_caps = lambda: {
        "phase": "WEAK BEAR", "light": "ORANGE",
        "sequence_met": True, "permission_allowed": True, "short_max": 1.0}
    status = engine.short_entry_gate_status(100.0)
    assert status["ok"] is True
    assert status["reason"] == "TRAFFIC ORANGE"
    assert "VWAP" not in status["reason"]
    assert "DIRECTION" not in status["reason"]

    engine.phase_caps = lambda: {
        "phase": "BULL", "light": "RED",
        "sequence_met": False, "permission_allowed": False, "short_max": 0.0}
    blocked = engine.short_entry_gate_status(100.0)
    assert blocked["ok"] is False
    assert blocked["reason"] == "TRAFFIC RED"

    engine.phase_caps = lambda: {
        "phase": "BEAR", "light": "GREEN",
        "sequence_met": True, "permission_allowed": False,
        "entry_allowed": False, "scale_allowed": True, "short_max": 5.0}
    scale_only = engine.short_entry_gate_status(100.0)
    assert scale_only["ok"] is False
    assert scale_only["reason"] == "WAIT SCALE ONLY"
    assert scale_only["mode"] == "scale"


def test_refresh_plugin_signal_state_reports_traffic_funnel_and_all_plugins():
    engine = object.__new__(PluginSlotEngine)
    engine.safety_halt = False
    engine.copy_paper_signals = False
    profiles = {
        "A": SimpleNamespace(enabled=True, in_position=False, proximity_pct=0.0),
        "B": SimpleNamespace(enabled=True, in_position=False, proximity_pct=0.0),
    }

    class _Plugin:
        def evaluate(self, *_args):
            return SimpleNamespace(
                proximity_pct=14.0, side="short", trigger=True,
                desirability=0.0, sr_level="", entry_type="BREAKOUT")

    engine.plugin_strategies = {"A": _Plugin(), "B": _Plugin()}
    engine.strategy_pool = profiles
    engine._plugin_context = lambda *_args, **_kwargs: {}

    engine.phase_caps = lambda: {
        "phase": "BULL", "light": "RED", "sequence_met": False,
        "permission_allowed": False}
    engine._refresh_plugin_signal_state(
        None, None, None, 100.0, 110.0, True, True)
    assert {p.signal_reason for p in profiles.values()} == {"TRAFFIC RED"}
    assert all(not p.signal_available for p in profiles.values())

    engine.phase_caps = lambda: {
        "phase": "WEAK BEAR", "light": "ORANGE", "sequence_met": True,
        "permission_allowed": True}
    engine._refresh_plugin_signal_state(
        None, None, None, 100.0, 110.0, False, False)
    assert {p.signal_reason for p in profiles.values()} == {"WAIT FUNNEL"}

    engine._refresh_plugin_signal_state(
        None, None, None, 100.0, 110.0, True, False)
    assert {p.signal_reason for p in profiles.values()} == {"READY"}
    assert all(p.signal_available for p in profiles.values())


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


def test_sub_traffic_advance_preserves_atr_spike_context_from_scan_row():
    """SUB traffic advances must keep the 15m ATR context (never NO_DATA)."""
    atr_fields = PluginSlotEngine._traffic_atr_spike_fields({
        "state": "ATR_NORMAL",
        "atr": 0.7,
        "atr_pct": 0.0193,
        "atr_avg": 0.875,
        "spike": False,
        "direction": "neutral",
        "magnitude": 0.8,
        "slope_pct": 0.0225,
        "slope_stiff": False,
        "close": 3634.43,
        "open": 3634.41,
        "bars": 119,
    })
    context = PluginSlotEngine._traffic_atr_spike_from_info(atr_fields)
    state = PluginSlotEngine._advance_traffic_light(
        None, "WEAK BEAR", atr_spike=context)
    assert state["light"] == "ORANGE"
    assert state["atr_state"] == "ATR_NORMAL"
    assert state["atr_bars"] == 119
    assert state["atr_magnitude"] == 0.8
    assert state["atr_slope_pct"] == 0.0225

    copied = PluginSlotEngine._traffic_info_fields(state)
    assert copied["atr_state"] == "ATR_NORMAL"
    assert copied["atr_atr"] == 0.7
    assert copied["atr_atr_avg"] == 0.875
    assert copied["atr_bars"] == 119


def test_phase_sequence_persists_across_restart(tmp_path):
    state_file = tmp_path / "phase_sequences.json"
    first = object.__new__(PluginSlotEngine)
    first.market = "SOL/USDT:USDT"
    first._phase_sequence_state_file = state_file
    first._phase_sequences = {}

    orange = first._phase_sequence("MAIN", "WEAK BEAR", advance=True)
    assert orange["light"] == "ORANGE"
    assert orange["stage"] == 1
    assert state_file.is_file()

    restarted = object.__new__(PluginSlotEngine)
    restarted.market = "SOL/USDT:USDT"
    restarted._phase_sequence_state_file = state_file
    restarted._phase_sequences = restarted._load_phase_sequences()

    green = restarted._phase_sequence("MAIN", "BEAR", advance=True)
    assert green["light"] == "GREEN"
    assert green["stage"] == 2
    assert green["transition"] == "1->2->3"


def test_phase_sequence_ignores_state_from_another_market(tmp_path):
    state_file = tmp_path / "phase_sequences.json"
    sol = object.__new__(PluginSlotEngine)
    sol.market = "SOL/USDT:USDT"
    sol._phase_sequence_state_file = state_file
    sol._phase_sequences = {}
    sol._phase_sequence("MAIN", "WEAK BEAR", advance=True)

    eth = object.__new__(PluginSlotEngine)
    eth.market = "ETH/USDT:USDT"
    eth._phase_sequence_state_file = state_file
    assert eth._load_phase_sequences() == {}
