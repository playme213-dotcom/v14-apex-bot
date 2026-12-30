"""Next-lower price-reaction context for bottom monitoring."""

import json
from pathlib import Path

import numpy as np

from live.price_reaction_learner import (
    PriceReactionLearner,
    ReactionConfig,
    ZoneStats,
)
from live.price_reaction_tracker import PriceReactionTracker


def _zone(center: float, lo: float, hi: float, touches: int = 20,
          reversal: float = 0.8) -> ZoneStats:
    bounces = int(round(touches * reversal))
    return ZoneStats(
        zone_lo=lo,
        zone_hi=hi,
        zone_center=center,
        touches=touches,
        bounces=bounces,
        continues=touches - bounces,
    )


def test_learner_skips_overlap_and_measures_lower_zone_reach():
    learner = PriceReactionLearner(ReactionConfig(reach_horizon_bars=4))
    current = _zone(100.0, 99.5, 100.5)
    overlap = _zone(99.8, 99.3, 100.3)
    lower = _zone(98.0, 97.5, 98.5, reversal=0.85)
    zone_map = {
        "100.0000": current,
        "99.8000": overlap,
        "98.0000": lower,
    }
    lows = np.array([
        100.0, 100.0, 99.0, 99.0, 99.0, 99.0, 98.4,
        99.0, 99.0, 99.0, 99.0, 99.0, 99.1, 99.0,
    ], dtype=float)
    indices = {"100.0000": [2, 6], "99.8000": [3], "98.0000": [4]}

    learner._annotate_next_lower_zones(zone_map, lows, indices, len(lows))

    assert current.next_lower_center == 98.0
    assert current.next_lower_hi == 98.5
    assert current.next_lower_touches == 20
    assert current.next_lower_reversal_rate == 0.85
    assert current.next_lower_reach_attempts == 2
    assert current.next_lower_reached == 1
    assert current.next_lower_reach_rate == 0.5
    assert current.next_lower_reach_horizon_bars == 4


def test_tracker_uses_stored_next_lower_and_reach_data(tmp_path: Path):
    zones = [{
        "zone_center": 100.0,
        "zone_lo": 99.5,
        "zone_hi": 100.5,
        "bias": "SUPPORT",
        "touches": 20,
        "reversal_rate": 0.85,
        "bounce_rate": 0.7,
        "reject_rate": 0.15,
        "continue_rate": 0.1,
        "chop_rate": 0.05,
        "approach_up": 15,
        "approach_down": 5,
        "sweeps": 2,
        "next_lower_center": 98.0,
        "next_lower_lo": 97.5,
        "next_lower_hi": 98.5,
        "next_lower_touches": 30,
        "next_lower_reversal_rate": 0.75,
        "next_lower_reach_attempts": 20,
        "next_lower_reached": 8,
        "next_lower_reach_rate": 0.4,
        "next_lower_reach_horizon_bars": 240,
    }]
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps({"zones": zones}), encoding="utf-8")
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = str(summary)
    tracker.reload()

    ctx = tracker.get_context(100.0, "short")

    assert ctx.next_lower_center == 98.0
    assert ctx.next_lower_reach_probability == 0.4
    assert ctx.next_lower_reach_attempts == 20
    assert ctx.next_lower_distance_pct == -2.0
    assert ctx.bottom_candidate is True
    assert ctx.bottom_confidence == 0.85


def test_tracker_fallback_skips_overlap_without_faking_probability(tmp_path: Path):
    zones = [
        {"zone_center": 100.0, "zone_lo": 99.8, "zone_hi": 100.2,
         "touches": 20, "reversal_rate": 0.8, "bias": "SUPPORT"},
        {"zone_center": 99.9, "zone_lo": 99.5, "zone_hi": 100.3,
         "touches": 20, "reversal_rate": 0.8, "bias": "NEUTRAL"},
        {"zone_center": 98.0, "zone_lo": 97.5, "zone_hi": 98.5,
         "touches": 30, "reversal_rate": 0.75, "bias": "SUPPORT"},
    ]
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps({"zones": zones}), encoding="utf-8")
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
        zone_pct=0.005,
    )
    tracker.summary_path = str(summary)
    tracker.reload()

    ctx = tracker.get_context(100.0, "short")

    assert ctx.next_lower_center == 98.0
    assert ctx.next_lower_reach_probability is None
    assert ctx.next_lower_distance_pct == -2.0


def test_tracker_never_reports_next_lower_above_current_price():
    tracker = PriceReactionTracker(
        watchlist_path='/tmp/missing-rx-watchlist.json',
        reaction_log_path='/tmp/missing-rx-reactions.jsonl',
    )
    tracker.zones = [
        {"zone_center": 58.93, "zone_lo": 58.78, "zone_hi": 59.08,
         "touches": 22, "reversal_rate": 0.8, "bias": "SUPPORT",
         "next_lower_center": 58.63, "next_lower_lo": 58.48,
         "next_lower_hi": 58.78, "next_lower_touches": 20,
         "next_lower_reversal_rate": 0.7,
         "next_lower_reach_attempts": 10, "next_lower_reached": 6,
         "next_lower_reach_rate": 0.6,
         "next_lower_reach_horizon_bars": 240},
    ]
    # Current price is below the stored next lower target, so it cannot be a
    # downward reach target from here.
    tracker.enabled = True
    ctx = tracker.get_context(58.50, "short")
    assert ctx.next_lower_center is None
    assert ctx.next_lower_reach_probability is None


def test_tracker_is_always_enabled_even_with_stale_env_toggle(monkeypatch):
    monkeypatch.setenv("PRICE_REACTION_ENABLED", "0")
    tracker = PriceReactionTracker(
        watchlist_path='/tmp/missing-rx-watchlist.json',
        reaction_log_path='/tmp/missing-rx-reactions.jsonl',
    )
    assert tracker.enabled is True


def test_price_reaction_plugin_fires_when_price_falls_into_resistance(tmp_path: Path):
    from live.strategies import price_reaction

    zones = [{
        "zone_center": 100.0,
        "zone_lo": 99.8,
        "zone_hi": 100.2,
        "bias": "RESISTANCE",
        "touches": 20,
        "reversal_rate": 0.70,
        "bounce_rate": 0.65,
        "reject_rate": 0.05,
        "continue_rate": 0.20,
        "chop_rate": 0.10,
        "approach_up": 5,
        "approach_down": 15,
        "sweeps": 1,
        "reversal_confidence": 0.70,
        "breakout_risk": False,
    }]
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps({"zones": zones}), encoding="utf-8")
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = str(summary)
    tracker.reload()
    for price in (100.8, 100.6, 100.4, 100.2, 100.0):
        tracker.update_price(price)

    ctx = tracker.get_context(100.0, "short")
    signal = price_reaction.evaluate(
        None, None, None, {"price_reaction": {
            "enabled": True,
            "in_zone": ctx.in_zone,
            "confirmation_score": ctx.confirmation_score,
            "touches": ctx.touches,
            "bias": ctx.bias,
            "approach_dir": ctx.approach_dir,
            "reversal_rate": ctx.reversal_rate,
        }})

    assert ctx.approach_dir == "DOWN"
    assert ctx.in_zone is True
    assert signal.trigger is True
    assert signal.side == "short"


def test_live_price_sync_feeds_unique_ticks_for_approach_direction(tmp_path: Path):
    from live.slot_engine import PluginSlotEngine

    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    engine = object.__new__(PluginSlotEngine)
    engine._price_reaction = tracker

    for price in (100.0, 100.0, 99.8, 99.5):
        engine.current_price = price
        engine._sync_price_reaction_price()

    assert [price for _ts, price in tracker.price_history] == [100.0, 99.8, 99.5]


def test_tracker_merges_watchlist_near_price_when_summary_is_stale(tmp_path: Path):
    from live.strategies import price_reaction

    old_zone = {
        "zone_center": 120.0, "zone_lo": 119.8, "zone_hi": 120.2,
        "bias": "SUPPORT", "touches": 20, "reversal_rate": 0.6,
    }
    support_zone = {
        "zone_center": 58.8, "zone_lo": 58.6, "zone_hi": 59.0,
        "bias": "SUPPORT", "touches": 30, "reversal_rate": 0.9,
        "reversal_confidence": 0.9,
    }
    near_zone = {
        "zone_center": 59.0, "zone_lo": 58.8, "zone_hi": 59.2,
        "bias": "RESISTANCE", "touches": 22, "reversal_rate": 0.86,
        "bounce_rate": 0.72, "reject_rate": 0.14, "continue_rate": 0.10,
        "chop_rate": 0.04, "approach_up": 5, "approach_down": 17,
        "sweeps": 2, "reversal_confidence": 0.86,
        "breakout_risk": False,
    }
    summary = tmp_path / "summary.json"
    watchlist = tmp_path / "watchlist.json"
    summary.write_text(json.dumps({"zones": [old_zone]}), encoding="utf-8")
    watchlist.write_text(json.dumps({"watchlist": [
        support_zone, near_zone,
    ]}), encoding="utf-8")
    tracker = PriceReactionTracker(
        watchlist_path=str(watchlist),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = str(summary)
    tracker.reload()
    for price in (60.0, 59.7, 59.4, 59.1, 59.0):
        tracker.update_price(price)

    ctx = tracker.get_context(59.0, "short")
    signal = price_reaction.evaluate(None, None, None, {
        "price_reaction": {
            "enabled": True,
            "in_zone": ctx.in_zone,
            "confirmation_score": ctx.confirmation_score,
            "touches": ctx.touches,
            "bias": ctx.bias,
            "approach_dir": ctx.approach_dir,
            "reversal_rate": ctx.reversal_rate,
        }
    })

    assert any(z["zone_center"] == 120.0 for z in tracker.zones)
    assert ctx.in_zone is True
    assert ctx.bias == "RESISTANCE"
    assert ctx.approach_dir == "DOWN"
    assert signal.trigger is True


def test_tracker_loads_legacy_reaction_watchlist_beside_summary(tmp_path: Path):
    summary = tmp_path / "price_reaction_summary.json"
    watchlist = tmp_path / "price_watchlist.json"
    legacy = tmp_path / "price_reaction_watchlist.json"
    summary.write_text(json.dumps({"zones": [{
        "zone_center": 120.0, "zone_lo": 119.8, "zone_hi": 120.2,
        "bias": "RESISTANCE", "touches": 20, "reversal_rate": 0.7,
    }]}), encoding="utf-8")
    watchlist.write_text(json.dumps({"watchlist": [{
        "zone_center": 121.0, "zone_lo": 120.8, "zone_hi": 121.2,
        "bias": "SUPPORT", "touches": 20, "reversal_rate": 0.7,
    }]}), encoding="utf-8")
    legacy.write_text(json.dumps({"zones": [{
        "zone_center": 59.0, "zone_lo": 58.8, "zone_hi": 59.2,
        "bias": "RESISTANCE", "touches": 22, "reversal_rate": 0.86,
    }]}), encoding="utf-8")

    tracker = PriceReactionTracker(
        watchlist_path=str(watchlist),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = str(summary)
    tracker.reload()

    centers = {round(zone["zone_center"], 2) for zone in tracker.zones}
    assert centers == {59.0, 120.0, 121.0}


def test_tracker_watchlist_overrides_stale_summary_duplicate_freshness(tmp_path: Path):
    summary = tmp_path / "price_reaction_summary.json"
    watchlist = tmp_path / "price_watchlist.json"
    summary.write_text(json.dumps({"zones": [{
        "zone_center": 59.0,
        "zone_lo": 58.8,
        "zone_hi": 59.2,
        "bias": "RESISTANCE",
        "touches": 12,
        "reversal_rate": 0.45,
        "approach_down": 3,
    }]}), encoding="utf-8")
    watchlist.write_text(json.dumps({"watchlist": [{
        "zone_center": 59.0,
        "bias": "RESISTANCE",
        "touches": 24,
        "reversal_rate": 0.82,
        "approach_down": 18,
    }]}), encoding="utf-8")

    tracker = PriceReactionTracker(
        watchlist_path=str(watchlist),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = str(summary)
    tracker.reload()

    zone = tracker.zones[0]
    assert zone["touches"] == 24
    assert zone["reversal_rate"] == 0.82
    assert zone["approach_down"] == 18
    assert zone["zone_lo"] == 58.8
    assert zone["zone_hi"] == 59.2


def test_sub_tracker_does_not_load_global_legacy_watchlist(tmp_path: Path):
    global_legacy = tmp_path / "price_reaction_watchlist.json"
    global_legacy.write_text(json.dumps({"zones": [{
        "zone_center": 59.0,
        "zone_lo": 58.8,
        "zone_hi": 59.2,
        "bias": "RESISTANCE",
        "touches": 25,
        "reversal_rate": 0.9,
    }]}), encoding="utf-8")
    sub_watchlist = tmp_path / "price_reaction_SOL_USDT_watchlist.json"
    sub_summary = tmp_path / "price_reaction_SOL_USDT_summary.json"
    sub_watchlist.write_text(json.dumps({"watchlist": [{
        "zone_center": 140.0,
        "zone_lo": 139.8,
        "zone_hi": 140.2,
        "bias": "SUPPORT",
        "touches": 15,
        "reversal_rate": 0.7,
    }]}), encoding="utf-8")
    sub_summary.write_text(json.dumps({"zones": [{
        "zone_center": 137.0,
        "zone_lo": 136.8,
        "zone_hi": 137.2,
        "bias": "RESISTANCE",
        "touches": 18,
        "reversal_rate": 0.75,
    }]}), encoding="utf-8")

    tracker = PriceReactionTracker(
        watchlist_path=str(sub_watchlist),
        reaction_log_path=str(tmp_path / "reactions_sol.jsonl"),
    )
    tracker.summary_path = str(sub_summary)
    tracker.reload()

    centers = {round(zone["zone_center"], 2) for zone in tracker.zones}
    assert centers == {137.0, 140.0}
