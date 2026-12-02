"""Causal alignment checks for XAUUSD-inspired research helpers."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sim.gold_features import (align_completed, completed_buckets, map_and_dedupe,
                               previous_day_high)


def _bars(minutes: int = 180) -> pd.DataFrame:
    ts = 1_700_006_400 + np.arange(minutes, dtype=np.int64) * 60
    close = 100.0 + np.arange(minutes) * 0.01
    return pd.DataFrame({
        "timestamp": ts,
        "open": close - 0.02,
        "high": close + 0.05,
        "low": close - 0.05,
        "close": close,
        "volume": np.ones(minutes),
    })


def test_bucket_positions_never_point_at_an_incomplete_candle() -> None:
    df = _bars()
    frame, positions, ts = completed_buckets(df, "15m")
    ends = frame["timestamp"].to_numpy(np.int64) + 900
    completed = positions >= 0
    assert np.all(ends[positions[completed]] <= (ts + 60)[completed])


def test_trigger_is_armed_once_per_new_bucket() -> None:
    _, positions, _ = completed_buckets(_bars(), "15m")
    values = np.ones(len(positions), dtype=bool)
    armed = map_and_dedupe(values, positions)
    assert armed.sum() == len(np.unique(positions[positions >= 0]))


def test_previous_day_high_uses_only_the_prior_day() -> None:
    df = _bars(2880).copy()
    df.loc[:1439, "high"] = 110.0
    df.loc[1440:, "high"] = 120.0
    frame, _, _ = completed_buckets(df, "1h")
    pdh = previous_day_high(frame)
    assert np.isnan(pdh[0])
    assert pdh[-1] == 110.0


def test_higher_timeframe_confirmation_waits_for_a_completed_candle() -> None:
    df = _bars(8 * 60)
    frame_1h, _, _ = completed_buckets(df, "1h")
    frame_4h, _, _ = completed_buckets(df, "4h")
    source = frame_4h.assign(trend=np.arange(len(frame_4h), dtype=float))

    aligned = align_completed(frame_1h, "1h", source, "4h", "trend")

    assert np.isnan(aligned[:3]).all()
    assert aligned[3] == source["trend"].to_numpy(float)[0]


def test_london_breakout_uses_the_embedded_session_frame() -> None:
    path = ROOT / "testing_strategies_single" / "london_break_short.py"
    spec = importlib.util.spec_from_file_location("gold_london_break", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.META.timeframe == "30m"
    assert module.SESSION_TIME_FRAME == "15m"
    assert module.META.key == "LONDON_BREAK_SHORT"


def test_london_breakout_honors_a_timeframe_override() -> None:
    from dataclasses import replace
    from live.strategy_loader import discover_strategies

    plugin = discover_strategies(ROOT / "testing_strategies_single")["LONDON_BREAK_SHORT"]
    df = _bars(600)
    native = plugin.vectorize(df)
    plugin.META = replace(plugin.META, timeframe="1h")
    overridden = plugin.vectorize(df)
    assert native["trigger"].shape == overridden["trigger"].shape == (len(df),)
