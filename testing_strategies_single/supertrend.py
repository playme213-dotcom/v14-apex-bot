"""SuperTrend reversal short with a locked analysis timeframe."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="ST_REVERSAL",
    name="SuperTrend Reversal",
    tier=1,
    weight=80,
    timeframe="15m",
    tp1_r=1.8,
    tp2_r=3.4,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    description="4H SuperTrend flips bearish",
)


def _features(frame: pd.DataFrame):
    done = frame.iloc[:-1].reset_index(drop=True)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    close = done["close"].to_numpy(float)
    prev_close = np.r_[np.nan, close[:-1]]
    tr = np.nanmax(np.vstack([
        high - low,
        np.abs(high - prev_close),
        np.abs(low - prev_close),
    ]), axis=0)
    atr = pd.Series(tr).rolling(10).mean().to_numpy(float)
    mid = (high + low) / 2.0
    upper = mid + 3.0 * atr
    lower = mid - 3.0 * atr
    trend = np.ones(len(close), dtype=np.int8)
    for i in range(1, len(close)):
        if np.isnan(atr[i]):
            trend[i] = trend[i - 1]
        elif close[i] > upper[i - 1]:
            trend[i] = 1
        elif close[i] < lower[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    flip = (trend == -1) & (np.r_[1, trend[:-1]] == 1)
    trigger = np.r_[flip[1:], False]
    prox = np.where(trigger, 90.0, -20.0)
    return trigger, prox


class SuperTrendReversal:
    META = META
    TIMEFRAME = META.timeframe

    def evaluate(self, df_1m, df_5m, df_15m, ctx):
        from sim.feature_cache import resample_aligned
        frame = resample_aligned(df_1m, self.META.timeframe)
        trigger, prox = _features(frame)
        return Signal(bool(trigger[-1]), clip_proximity(float(prox[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        from sim.feature_cache import resample_aligned
        trigger, prox = _features(resample_aligned(df_1m, self.META.timeframe))
        return {"trigger": np.r_[trigger, False], "proximity": np.r_[prox, -100.0]}
