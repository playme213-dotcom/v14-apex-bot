"""Support/resistance rejection short with a locked analysis timeframe."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="SR_REJECTION",
    name="Support Resistance Rejection",
    tier=2,
    weight=70,
    timeframe="1h",
    tp1_r=2.0,
    tp2_r=3.6,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    description="1H rejects a prior swing-high resistance level",
)


def _features(frame: pd.DataFrame):
    done = frame.iloc[:-1].reset_index(drop=True)
    high = done["high"].to_numpy(float)
    close = done["close"].to_numpy(float)
    open_ = done["open"].to_numpy(float)
    prior_high = pd.Series(high).rolling(20).max().shift(1).to_numpy(float)
    touched = high >= prior_high * 0.995
    trigger = touched & (close < prior_high) & (close < open_)
    prox = np.where(trigger, 90.0, np.clip((high / (prior_high + 1e-9) - 1.0) * 2000.0, -100.0, 80.0))
    return trigger, prox


class SupportResistanceRejection:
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
