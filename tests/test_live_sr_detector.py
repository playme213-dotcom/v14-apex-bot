"""Live price-reaction structure must come from the latest completed candles."""

import json

import numpy as np
import pandas as pd
from types import SimpleNamespace

from live.live_sr_detector import LiveSRDetector
from live.price_reaction_tracker import PriceReactionTracker
from live.strategies import price_reaction


def _live_frame(*, forming_noise: bool = False) -> pd.DataFrame:
    count = 121
    index = np.arange(count)
    close = 59.07 - (index % 20) * 0.006
    open_ = close + 0.025
    high = open_ + 0.02
    low = close - 0.01
    volume = np.full(count, 1000.0)
    frame = pd.DataFrame({
        "timestamp": index * 900,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    })
    if forming_noise:
        frame.loc[count - 1, ["open", "high", "low", "close", "volume"]] = [
            70.0, 72.0, 69.0, 71.0, 50_000.0]
    return frame


def _write_learned_zone(tmp_path, center: float) -> str:
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps({"zones": [{
        "zone_center": center,
        "zone_lo": center - 0.15,
        "zone_hi": center + 0.15,
        "bias": "RESISTANCE",
        "touches": 20,
        "reversal_rate": 0.80,
        "reversal_confidence": 0.80,
        "approach_down": 16,
        "approach_up": 4,
    }]}), encoding="utf-8")
    return str(summary)


def test_live_detector_scores_four_inputs_and_ignores_forming_noise():
    zones = LiveSRDetector().detect(_live_frame(forming_noise=True), 58.95)

    live = [zone for zone in zones if abs(zone["zone_center"] - 58.95) < 0.05]
    assert live
    zone = live[0]
    assert zone["source"] == "LIVE"
    assert zone["bias"] == "RESISTANCE"
    assert zone["touches"] >= 4
    assert zone["tpo_count"] >= 2
    assert zone["avg_volume_ratio"] > 0
    assert zone["delta_balance"] < 0
    assert zone["reversal_rate"] >= 0.45
    assert all(zone["chop_rate"] >= 0 for zone in zones)
    assert all(zone["continue_rate"] >= 0 for zone in zones)
    assert all(zone["chop_rate"] + zone["continue_rate"] <= 1.0001
               for zone in zones)
    assert any(zone["chop_rate"] > 0 for zone in zones)
    assert all(zone["zone_center"] < 60 for zone in zones)


def test_live_detector_drops_sparse_outlier_noise():
    frame = _live_frame()
    close = 60.0 + (np.arange(len(frame)) % 7) * 0.01
    frame["open"] = close + 0.02
    frame["high"] = frame["open"] + 0.02
    frame["low"] = close - 0.01
    frame["close"] = close
    for row in (20, 40, 60):
        frame.loc[row, ["open", "high", "low", "close", "volume"]] = [
            70.0, 70.2, 69.8, 70.0, 5000.0]

    zones = LiveSRDetector().detect(frame, 60.0)

    assert all(abs(float(zone["zone_center"]) - 70.0) > 0.2 for zone in zones)


def test_live_detector_drops_non_finite_ohlcv_rows():
    frame = _live_frame()
    frame.loc[50, ["high", "low", "volume"]] = [np.nan, np.nan, np.nan]
    clean_frame = frame.drop(index=50).reset_index(drop=True)

    noisy_zones = LiveSRDetector().detect(frame, 58.95)
    clean_zones = LiveSRDetector().detect(clean_frame, 58.95)

    assert noisy_zones == clean_zones
    for zone in noisy_zones:
        assert np.isfinite(zone["live_score"])
        assert np.isfinite(zone["delta_balance"])
        assert abs(zone["delta_balance"]) <= 1.0


def test_live_detector_does_not_count_consecutive_bars_as_retests():
    count = 121
    close = np.full(count, 100.0)
    close[70:81] = np.linspace(100.0, 99.3, 11)
    close[81:85] = 99.0
    open_ = close + 0.02
    frame = pd.DataFrame({
        "timestamp": np.arange(count) * 900,
        "open": open_,
        "high": open_ + 0.02,
        "low": close - 0.01,
        "close": close,
        "volume": np.full(count, 1000.0),
    })

    zones = LiveSRDetector().detect(frame, 100.0)

    assert all(abs(float(zone["zone_center"]) - 99.0) > 0.1 for zone in zones)


def test_tracker_prefers_live_zone_and_uses_learned_zone_as_support(tmp_path):
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = _write_learned_zone(tmp_path, 58.95)
    tracker.reload()
    tracker.update_market(_live_frame(), 58.95)
    for price in (59.20, 59.15, 59.10, 59.05, 59.00, 58.95):
        tracker.update_price(price)

    ctx = tracker.get_context(58.95, "short")

    assert ctx.source == "LIVE+LEARNED"
    assert ctx.in_zone is True
    assert ctx.bias == "RESISTANCE"
    assert ctx.approach_dir == "DOWN"
    assert ctx.delta_balance < 0
    assert ctx.live_score >= tracker.min_live_zone_score
    assert ctx.live_zone_count > 0


def test_tracker_uses_learned_zone_when_live_detector_has_no_map(tmp_path):
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = _write_learned_zone(tmp_path, 58.95)
    tracker.reload()
    for price in (59.20, 59.15, 59.10, 59.05, 59.00, 58.95):
        tracker.update_price(price)

    ctx = tracker.get_context(58.95, "short")

    assert ctx.source == "LEARNED"
    assert ctx.in_zone is True
    assert ctx.live_zone_count == 0


def test_tracker_live_zone_is_not_overridden_by_unaligned_learned_zone(tmp_path):
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.summary_path = _write_learned_zone(tmp_path, 58.95)
    tracker.reload()
    tracker.live_zones = [{
        "zone_center": 58.95,
        "zone_lo": 58.80,
        "zone_hi": 59.10,
        "bias": "SUPPORT",
        "touches": 20,
        "reversal_rate": 0.80,
        "reversal_confidence": 0.80,
        "live_score": 0.80,
    }]
    for price in (59.20, 59.15, 59.10, 59.05, 59.00, 58.95):
        tracker.update_price(price)

    ctx = tracker.get_context(58.95, "short")

    assert ctx.source == "LIVE"
    assert ctx.bias == "SUPPORT"
    assert ctx.approach_dir == "DOWN"


def test_tracker_uses_nearest_live_zone_when_price_is_outside(tmp_path):
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.live_zones = [{
        "zone_center": 59.20,
        "zone_lo": 59.10,
        "zone_hi": 59.30,
        "bias": "RESISTANCE",
        "touches": 8,
        "reversal_rate": 0.70,
        "reversal_confidence": 0.70,
        "live_score": 0.70,
    }]
    tracker.update_price(58.95)

    ctx = tracker.get_context(58.95, "short")

    assert ctx.source == "LIVE"
    assert ctx.zone_center == 59.20
    assert ctx.in_zone is False


def test_engine_price_reaction_context_feeds_latest_candles():
    from live.slot_engine import PluginSlotEngine

    seen = {}
    tracker = SimpleNamespace(
        update_market=lambda frame, price: seen.setdefault(
            "update", (len(frame), price)),
        get_context=lambda *_args: None,
    )
    engine = object.__new__(PluginSlotEngine)
    engine._price_reaction = tracker
    engine._sync_price_reaction_price = lambda: None
    engine.current_price = 58.95
    engine.SUB_MARKET_SIDE = "short"
    frame = _live_frame()

    result = engine._price_reaction_context(frame)

    assert result == {"enabled": False}
    assert seen["update"] == (len(frame), 58.95)


def test_engine_sub_price_reaction_context_feeds_latest_candles(tmp_path):
    from live.slot_engine import PluginSlotEngine

    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    for prior_price in (59.30, 59.20, 59.10):
        tracker.update_price(prior_price)
    engine = object.__new__(PluginSlotEngine)
    engine._sub_price_reaction_trackers = {
        "SOL/USDT:USDT": tracker,
    }

    ctx = engine._sub_price_reaction_context(
        "SOL/USDT:USDT", 58.95, "short", df_1m=_live_frame())

    assert ctx["enabled"] is True
    assert ctx["source"] in ("LIVE", "LIVE+LEARNED")
    assert ctx["live_zone_count"] > 0
    assert ctx["approach_dir"] == "DOWN"


def test_price_reaction_neutralizes_high_volume_breakout_risk(tmp_path):
    tracker = PriceReactionTracker(
        watchlist_path=str(tmp_path / "missing.json"),
        reaction_log_path=str(tmp_path / "reactions.jsonl"),
    )
    tracker.live_zones = [{
        "zone_center": 58.95,
        "zone_lo": 58.80,
        "zone_hi": 59.10,
        "bias": "RESISTANCE",
        "touches": 20,
        "reversal_rate": 0.90,
        "reversal_confidence": 0.90,
        "avg_volume_ratio": 2.0,
        "breakout_risk": True,
        "live_score": 0.90,
    }]
    for price in (59.20, 59.15, 59.10, 59.05, 59.00, 58.95):
        tracker.update_price(price)

    ctx = tracker.get_context(58.95, "short")

    assert ctx.confirmation_score == 0.5


def test_price_reaction_strategy_blocks_high_volume_breakout_risk():
    signal = price_reaction.evaluate(None, None, None, {
        "price": 59.0,
        "price_reaction": {
            "enabled": True,
            "in_zone": True,
            "confirmation_score": 0.80,
            "touches": 20,
            "bias": "RESISTANCE",
            "approach_dir": "DOWN",
            "reversal_rate": 0.80,
            "breakout_risk": True,
            "avg_volume_ratio": 2.0,
        },
    })

    assert signal.trigger is False


def test_price_reaction_rejects_strong_but_distant_learned_zone():
    base = {
        "enabled": True,
        "confirmation_score": 0.90,
        "touches": 25,
        "bias": "RESISTANCE",
        "approach_dir": "DOWN",
        "reversal_rate": 0.90,
    }
    far = price_reaction.evaluate(None, None, None, {
        "price": 59.0,
        "price_reaction": {
            **base,
            "in_zone": False,
            "zone_lo": 60.0,
            "zone_hi": 60.2,
        },
    })
    near = price_reaction.evaluate(None, None, None, {
        "price": 59.0,
        "price_reaction": {
            **base,
            "in_zone": False,
            "zone_lo": 59.02,
            "zone_hi": 59.20,
        },
    })

    assert far.trigger is False
    assert near.trigger is True
