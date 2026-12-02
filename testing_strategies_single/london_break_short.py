"""XAUUSD-inspired London Asian-range downside breakout, short-only."""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import atr, completed_buckets, map_and_dedupe

META = StrategyMeta(
    key="LONDON_BREAK_SHORT",
    name="London Asian-Low Breakdown",
    tier=2,
    weight=73,
    timeframe="30m",
    tp1_r=1.8,
    tp2_r=3.4,
    be_r=1.0,
    sl_atr_mult=1.5,
    trailing_start_r=1.5,
    trailing_distance_r=0.75,
    win_rate=50.0,
    max_dd=20.0,
    description=("London closes below the Asian range low with bearish "
                 "displacement; session-clock strategy uses 15m candles"),
)

SESSION_TIME_FRAME = "15m"
ASIA_START_HOUR = 0
ASIA_END_HOUR = 7
LONDON_END_HOUR = 12


def _features(df_1m, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    start_ts = frame["timestamp"].to_numpy(np.int64)
    hour = ((start_ts // 3600) % 24).astype(int)
    day = start_ts // 86400
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    open_ = frame["open"].to_numpy(float)
    vol_atr = atr(frame, 14)
    trigger = np.zeros(len(frame), dtype=bool)
    asian_low: dict[int, float] = {}
    for i in range(len(frame)):
        current_day = int(day[i])
        if ASIA_START_HOUR <= hour[i] < ASIA_END_HOUR:
            asian_low[current_day] = min(asian_low.get(current_day, np.inf), low[i])
            continue
        level = asian_low.get(current_day)
        if level is None or not (ASIA_END_HOUR <= hour[i] < LONDON_END_HOUR):
            continue
        buffer = 0.05 * (vol_atr[i] if np.isfinite(vol_atr[i]) else 0.0)
        displaced = (close[i] < level - buffer and close[i] < open_[i]
                     and (open_[i] - close[i]) >= 0.35 * vol_atr[i])
        trigger[i] = bool(displaced)
    armed = map_and_dedupe(trigger, positions)
    return armed, np.where(armed, 85.0, -20.0), ts


class LondonBreakShort:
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
