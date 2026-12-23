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
