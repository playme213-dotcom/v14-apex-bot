"""XAUUSD-inspired London sweep rejection, adapted to the short-only book."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import atr, completed_buckets, map_and_dedupe

META = StrategyMeta(
    key="LONDON_SWEEP_REJECT",
    name="London Asian-High Sweep Reject",
    tier=2,
    weight=73,
    timeframe="15m",
    tp1_r=1.8,
    tp2_r=3.4,
    be_r=1.0,
    sl_atr_mult=1.5,
    trailing_start_r=1.5,
    trailing_distance_r=0.75,
    win_rate=50.0,
    max_dd=20.0,
    description="London raids the Asian high, then closes back inside the range",
)


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    start_ts = frame["timestamp"].to_numpy(np.int64)
    hour = ((start_ts // 3600) % 24).astype(int)
    day = start_ts // 86400
    high = frame["high"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    open_ = frame["open"].to_numpy(float)
    upper_wick = high - np.maximum(open_, close)
    body = np.abs(close - open_)
    vol_atr = atr(frame, 14)
    trigger = np.zeros(len(frame), dtype=bool)
    asian_high: dict[int, float] = {}
    for i in range(len(frame)):
        current_day = int(day[i])
        if hour[i] < 7:
            asian_high[current_day] = max(asian_high.get(current_day, -np.inf), high[i])
            continue
        level = asian_high.get(current_day)
        if level is None or not (7 <= hour[i] < 12):
            continue
        buffer = 0.05 * (vol_atr[i] if np.isfinite(vol_atr[i]) else 0.0)
        swept = high[i] > level + buffer
        rejected = close[i] < level and close[i] < open_[i]
        wick_ok = upper_wick[i] >= 0.5 * body[i]
        trigger[i] = bool(swept and rejected and wick_ok)
    proximity = np.where(trigger, 85.0, -20.0)
    return (map_and_dedupe(trigger, positions),
            np.where(map_and_dedupe(trigger, positions), 85.0, -20.0), ts)


class LondonSweepReject:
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
