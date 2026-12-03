"""TD Sequential-style exhaustion short with a locked timeframe."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="TD_EXHAUSTION",
    name="TD Sequential Exhaustion",
    tier=1,
    weight=76,
    timeframe="15m",
    tp1_r=2.0,
    tp2_r=4.0,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    description="15m TD-style nine-count exhaustion from a prior bullish run",
)


def _features(frame: pd.DataFrame):
    done = frame.iloc[:-1].reset_index(drop=True)
    close = done["close"].to_numpy(float)
    n = len(close)
    count = np.zeros(n, dtype=np.int16)
    for i in range(4, n):
        if close[i] > close[i - 4]:
            count[i] = count[i - 1] + 1 if count[i - 1] < 9 else 9
        else:
            count[i] = 0
    exhausted = count >= 9
    roll_down = np.r_[False, close[1:] < close[:-1]]
    trigger = np.r_[exhausted[1:] & roll_down[1:], False]
    prox = np.where(exhausted, 85.0, np.clip(count / 9.0 * 80.0, -100.0, 80.0))
    return trigger, prox


class TdExhaustion:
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
