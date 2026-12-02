"""Bollinger rejection + KDJ exhaustion, verified by a completed 4H trend."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import align_completed, completed_buckets, ema, map_and_dedupe

META = StrategyMeta(
    key="BB_KDJ_TREND_CONFLUENCE",
    name="BB + KDJ 4H Bear Confluence",
    tier=2,
    weight=75,
    timeframe="30m",
    tp1_r=1.8,
    tp2_r=3.4,
    be_r=1.0,
    sl_atr_mult=1.5,
    trailing_start_r=1.5,
    trailing_distance_r=0.75,
    win_rate=50.0,
    max_dd=20.0,
    description=("Bollinger upper-band rejection and KDJ J-hook agree while "
                 "the completed 4H candle is not in a bullish EMA200 trend"),
)

TREND_TIMEFRAME = "4h"
TREND_EMA_SPAN = 200
KDJ_HOOK_LOOKBACK = 3


def _map_values(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values, dtype=float)[safe]
    mapped[positions < 0] = -100.0
    return mapped


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    close = frame["close"].to_numpy(float)
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)

    mid = pd.Series(close).rolling(20).mean().to_numpy(float)
    std = pd.Series(close).rolling(20).std(ddof=0).to_numpy(float)
    upper = mid + 2.0 * std
    prev_above = np.r_[False, close[:-1] > upper[:-1]]
    bb_reject = prev_above & (close < upper) & (close > mid)
    band_width = np.maximum(upper - mid, 1e-9)
    bb_progress = np.where(
        close > upper, 95.0,
        np.where(close > mid, np.clip((upper - close) / band_width * 100.0,
                                      -100.0, 95.0), -20.0),
    )

    low9 = pd.Series(low).rolling(9).min().to_numpy(float)
    high9 = pd.Series(high).rolling(9).max().to_numpy(float)
    rsv = (close - low9) / (high9 - low9 + 1e-9) * 100.0
    k = pd.Series(rsv).ewm(alpha=1 / 3.0, adjust=False).mean().to_numpy(float)
    d = pd.Series(k).ewm(alpha=1 / 3.0, adjust=False).mean().to_numpy(float)
    j = 3.0 * k - 2.0 * d
    hook = np.r_[False, (j[1:] < j[:-1]) & (j[:-1] >= 80.0)]
    kdj_hook = pd.Series(hook).rolling(
        KDJ_HOOK_LOOKBACK, min_periods=1).max().to_numpy(float) > 0.5

    trend_frame, _, _ = completed_buckets(df_1m, TREND_TIMEFRAME)
    trend_close = trend_frame["close"].to_numpy(float)
    trend_ema = ema(trend_close, TREND_EMA_SPAN)
    trend_ready = np.isfinite(trend_ema)
    trend_bullish = ema(trend_close, 20) > ema(trend_close, 50)
    trend_bear = np.where(trend_ready, ~trend_bullish, False).astype(float)
    aligned_trend = align_completed(
        frame, timeframe,
        trend_frame.assign(trend=trend_bear), TREND_TIMEFRAME, "trend")
    trend_ok = np.nan_to_num(aligned_trend, nan=0.0) > 0.5

    trigger = kdj_hook & (close < upper) & trend_ok & np.isfinite(mid)
    proximity = np.where(trigger, 85.0,
                         np.where(trend_ok,
                                  np.minimum(bb_progress, np.clip(j, -100.0, 120.0)),
                                  -100.0))
    proximity = np.nan_to_num(proximity, nan=-100.0,
                              posinf=120.0, neginf=-100.0)
    proximity = np.clip(proximity, -100.0, 120.0)
    return (map_and_dedupe(trigger, positions),
            _map_values(proximity, positions), ts)


class BbKdjTrendConfluence:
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
