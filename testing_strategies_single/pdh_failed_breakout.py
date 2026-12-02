"""XAUUSD-inspired prior-day-high failed breakout, short side only."""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import atr, completed_buckets, map_and_dedupe, previous_day_high

META = StrategyMeta(
    key="PDH_FAILED_BREAKOUT",
    name="Prior-Day High Failed Breakout",
    tier=2,
    weight=71,
    timeframe="1h",
    tp1_r=2.0,
    tp2_r=3.8,
    be_r=1.0,
    sl_atr_mult=1.5,
    trailing_start_r=1.5,
    trailing_distance_r=0.75,
    win_rate=50.0,
    max_dd=20.0,
    description="Price sweeps the previous-day high and closes back below it",
)


def _features(df_1m, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    high = frame["high"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    open_ = frame["open"].to_numpy(float)
    upper_wick = high - np.maximum(open_, close)
    body = np.abs(close - open_)
    vol_atr = atr(frame, 14)
    pdh = previous_day_high(frame)
    hour = ((frame["timestamp"].to_numpy(np.int64) // 3600) % 24).astype(int)
    buffer = 0.05 * np.nan_to_num(vol_atr, nan=0.0)
    swept = high > pdh + buffer
    rejected = close < pdh
    bearish = close < open_
    wick_ok = upper_wick >= 0.5 * body
    session_ok = (hour >= 7) & (hour < 21)
    trigger = swept & rejected & bearish & wick_ok & session_ok
    trigger = map_and_dedupe(trigger, positions)
    return trigger, np.where(trigger, 85.0, -20.0), ts


class PdhFailedBreakout:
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
