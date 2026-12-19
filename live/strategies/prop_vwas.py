"""VWAS short: 15m spread contracts below its average while OBV falls."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity, shared_vectors

META = StrategyMeta(
    key="PROP_VWAS",
    name="Prop Shield VWAS Session",
    tier=3,
    weight=48,
    timeframe="15m",
    tp1_r=2.0,
    tp2_r=4.0,
    time_stop_min=360.0,
    default_enabled=True,
    description="15m VWAS contraction with falling OBV",
)


def _features(df_15m):
    done = df_15m.iloc[:-1]
    close = done["close"].to_numpy(float)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    volume = done["volume"].to_numpy(float)
    spread = (high - low) * volume
    vwas20 = pd.Series(spread).rolling(20).mean().to_numpy(float)
    direction = np.r_[0.0, np.where(np.diff(close) > 0, 1.0,
                                   np.where(np.diff(close) < 0, -1.0, 0.0))]
    obv = np.cumsum(direction * volume)
    obv_falling = np.r_[False, obv[1:] <= obv[:-1]]
    contracting = spread < vwas20
    trigger = contracting & obv_falling
    proximity = (vwas20 - spread) / (vwas20 + 1e-9) * 100.0
    proximity = np.where(np.isfinite(proximity),
                         np.clip(proximity, -99.0, 120.0), -100.0)
    return trigger, proximity


class PropVwas:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_15m)
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        return shared_vectors(META.key, df_1m, shared_cache)
