"""XAUUSD-inspired volatility fade, allowed only with the 4H trend."""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import (align_completed, atr, completed_buckets, ema,
                               map_and_dedupe)

META = StrategyMeta(
    key="TREND_FADE_IMPULSE",
    name="Trend-Aligned Impulse Fade",
    tier=2,
    weight=70,
    timeframe="1h",
    tp1_r=1.5,
    tp2_r=3.0,
    be_r=1.0,
    sl_atr_mult=1.5,
    trailing_start_r=1.5,
    trailing_distance_r=0.75,
    win_rate=50.0,
    max_dd=20.0,
    description="Fades an overextended up impulse while price is below the 4H EMA200",
)


def _features(df_1m, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    close = frame["close"].to_numpy(float)
    vol_atr = atr(frame, 14)
    impulse = np.r_[np.zeros(1), close[1:] - close[:-1]]
    strong_up = impulse > 2.5 * vol_atr

    frame4, positions4, _ = completed_buckets(df_1m, "4h")
    close4 = frame4["close"].to_numpy(float)
    ema200 = ema(close4, 200)
    trend_4h = (close4 < ema200).astype(float)
    trend_down = align_completed(
        frame, timeframe, frame4.assign(trend=trend_4h), "4h", "trend")
    trend_down = np.nan_to_num(trend_down, nan=0.0) > 0.5

    trigger = strong_up & trend_down
    trigger = map_and_dedupe(trigger, positions)
    return trigger, np.where(trigger, 85.0, -20.0), ts


class TrendFadeImpulse:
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
