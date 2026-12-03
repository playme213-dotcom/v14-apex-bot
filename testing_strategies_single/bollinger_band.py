"""Bollinger upper-band reversal short with a locked analysis timeframe."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="BB_REVERSION",
    name="Bollinger Band Reversion",
    tier=2,
    weight=72,
    timeframe="30m",
    tp1_r=1.8,
    tp2_r=3.2,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    description="2H close rejects above the upper Bollinger band",
)


def _features(frame: pd.DataFrame):
    done = frame.iloc[:-1].reset_index(drop=True)
    close = done["close"].to_numpy(float)
    mid = pd.Series(close).rolling(20).mean().to_numpy(float)
    std = pd.Series(close).rolling(20).std(ddof=0).to_numpy(float)
    upper = mid + 2.0 * std
    prev_above = np.r_[False, close[:-1] > upper[:-1]]
    trigger = prev_above & (close < upper) & (close > mid)
    prox = np.where(trigger, 85.0, np.where(close < mid, 20.0, -20.0))
    return trigger, prox


class BollingerBandReversion:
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
