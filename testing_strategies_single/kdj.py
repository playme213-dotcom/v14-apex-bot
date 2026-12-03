"""KDJ oscillator exhaustion short with a locked timeframe."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="KDJ_EXHAUSTION",
    name="KDJ Exhaustion",
    tier=1,
    weight=74,
    timeframe="30m",
    tp1_r=1.8,
    tp2_r=3.2,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    description="1H KDJ overbought J-hook rejection",
)


def _features(frame: pd.DataFrame):
    done = frame.iloc[:-1].reset_index(drop=True)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    close = done["close"].to_numpy(float)
    low9 = pd.Series(low).rolling(9).min().to_numpy(float)
    high9 = pd.Series(high).rolling(9).max().to_numpy(float)
    rsv = (close - low9) / (high9 - low9 + 1e-9) * 100.0
    k = pd.Series(rsv).ewm(alpha=1 / 3.0, adjust=False).mean().to_numpy(float)
    d = pd.Series(k).ewm(alpha=1 / 3.0, adjust=False).mean().to_numpy(float)
    j = 3.0 * k - 2.0 * d
    turn_down = np.r_[False, (j[1:] < j[:-1]) & (j[:-1] >= 80.0)]
    trigger = turn_down
    prox = np.clip(j, -100.0, 100.0)
    return trigger, prox


class KdjExhaustion:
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
