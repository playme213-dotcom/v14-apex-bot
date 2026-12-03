#!/usr/bin/env python3
"""Smoke tests for the TradingView-inspired testing plugins."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live.strategy_loader import discover_strategies


PLUGIN_DIR = ROOT / "testing_strategies"
TV_KEYS = {"TV_UTBOT_FLIP", "TV_TTM_SQUEEZE", "TV_FIB_GOLDEN", "TV_VCP_BREAK"}


def _synthetic_1m(bars: int = 25_000) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    ts = 1_764_028_800 + np.arange(bars, dtype=np.int64) * 60
    drift = np.sin(np.arange(bars) / 480.0) * 0.00004
    returns = rng.normal(0.0, 0.0007, bars) + drift
    close = 150.0 * np.exp(np.cumsum(returns))
    open_ = np.r_[close[0], close[:-1]]
    spread = np.abs(rng.normal(0.0, 0.0005, bars)) + 0.00015
    high = np.maximum(open_, close) * (1.0 + spread)
    low = np.minimum(open_, close) * (1.0 - spread)
    volume = rng.lognormal(mean=8.0, sigma=0.65, size=bars)
    return pd.DataFrame({
        "timestamp": ts,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    })


def test_tradingview_plugins_are_discovered() -> None:
    plugins = discover_strategies(PLUGIN_DIR)
    assert TV_KEYS <= set(plugins)
    for key in TV_KEYS:
        assert plugins[key].META.timeframe in {"15m", "30m", "1h", "2h", "4h", "6h", "12h"}


def test_tradingview_vectors_are_aligned_finite_and_causal() -> None:
    frame = _synthetic_1m()
    plugins = discover_strategies(PLUGIN_DIR)
    for key in sorted(TV_KEYS):
        vectors = plugins[key].vectorize(frame)
        trigger = np.asarray(vectors["trigger"])
        proximity = np.asarray(vectors["proximity"])
        assert trigger.shape == (len(frame),), key
        assert proximity.shape == (len(frame),), key
        assert trigger.dtype == bool, key
        assert np.isfinite(proximity).all(), key
        assert not trigger[:200].any(), key
        assert np.all(proximity[:200] == -100.0), key


def test_tradingview_vectors_have_no_future_lookahead() -> None:
    frame = _synthetic_1m()
    plugins = discover_strategies(PLUGIN_DIR)
    cutoff = 21_600
    mutated = frame.copy()
    mutated.loc[cutoff + 1:, ["open", "high", "low", "close", "volume"]] *= 2.5
    for key in sorted(TV_KEYS):
        original = plugins[key].vectorize(frame)
        changed = discover_strategies(PLUGIN_DIR)[key].vectorize(mutated)
        assert np.array_equal(
            np.asarray(original["trigger"])[:cutoff + 1],
            np.asarray(changed["trigger"])[:cutoff + 1],
        ), key
        assert np.allclose(
            np.asarray(original["proximity"])[:cutoff + 1],
            np.asarray(changed["proximity"])[:cutoff + 1],
        ), key
