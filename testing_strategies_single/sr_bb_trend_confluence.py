"""Resistance rejection plus Bollinger reclaim, verified by a completed 4H trend."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import align_completed, completed_buckets, ema, map_and_dedupe

META = StrategyMeta(
    key="SR_BB_TREND_CONFLUENCE",
    name="SR + BB 4H Trend Confluence",
    tier=2,
    weight=74,
    timeframe="1h",
    tp1_r=1.9,
    tp2_r=3.5,
    be_r=1.0,
    sl_atr_mult=1.5,
    trailing_start_r=1.5,
    trailing_distance_r=0.75,
    win_rate=50.0,
    max_dd=20.0,
    description=("Prior swing-high rejection with a close back inside the "
                 "Bollinger upper band, while the completed 4H trend is not bullish"),
)

TREND_TIMEFRAME = "4h"


def _map_values(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values, dtype=float)[safe]
    mapped[positions < 0] = -100.0
    return mapped


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    close = frame["close"].to_numpy(float)
    high = frame["high"].to_numpy(float)
    open_ = frame["open"].to_numpy(float)

    prior_high = pd.Series(high).rolling(20).max().shift(1).to_numpy(float)
    touched = high >= prior_high * 0.995
    sr_reject = touched & (close < prior_high) & (close < open_)

    mid = pd.Series(close).rolling(20).mean().to_numpy(float)
    std = pd.Series(close).rolling(20).std(ddof=0).to_numpy(float)
    upper = mid + 2.0 * std
    inside_band = close < upper
    sr_progress = np.clip((high / (prior_high + 1e-9) - 1.0) * 2000.0,
                          -100.0, 80.0)

    trend_frame, _, _ = completed_buckets(df_1m, TREND_TIMEFRAME)
    trend_close = trend_frame["close"].to_numpy(float)
    trend_ema20 = ema(trend_close, 20)
    trend_ema50 = ema(trend_close, 50)
    trend_ready = np.isfinite(trend_ema50)
    not_bullish = np.where(
        trend_ready, ~(trend_ema20 > trend_ema50), False).astype(float)
    aligned_trend = align_completed(
        frame, timeframe,
        trend_frame.assign(trend=not_bullish), TREND_TIMEFRAME, "trend")
    trend_ok = np.nan_to_num(aligned_trend, nan=0.0) > 0.5

    trigger = sr_reject & inside_band & trend_ok & np.isfinite(mid)
    proximity = np.where(trigger, 90.0,
                         np.where(trend_ok, sr_progress, -100.0))
    proximity = np.nan_to_num(proximity, nan=-100.0,
                              posinf=120.0, neginf=-100.0)
    proximity = np.clip(proximity, -100.0, 120.0)
    return (map_and_dedupe(trigger, positions),
            _map_values(proximity, positions), ts)


class SrBbTrendConfluence:
    META = META
    TIMEFRAME = META.timeframe

    def __init__(self):
        self._last_signal_ts = None

    def evaluate(self, df_1m, df_5m, df_15m, ctx):
        trigger, proximity, ts = _features(df_1m, self.META.timeframe)
        fired = bool(trigger[-1]) and int(ts[-1]) != self._last_signal_ts
        if fired:
            self._last_signal_ts = int(ts[-1])
        return Signal(fired, clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        trigger, proximity, _ = _features(df_1m, self.META.timeframe)
        return {"trigger": trigger, "proximity": proximity}
