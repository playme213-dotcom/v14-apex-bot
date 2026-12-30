"""Taker delta burst short: delta, velocity, and acceleration all negative."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity, shared_vectors

META = StrategyMeta(
    key="TAKER_DELTA_BURST",
    name="Taker Delta Impulsion",
    tier=1,
    weight=92,
    timeframe="15m",
    tp1_r=1.5,
    tp2_r=2.8,
    time_stop_min=360.0,
    default_enabled=True,
    description="15m delta, velocity, and acceleration all <= 0",
)


def _features(df_15m: pd.DataFrame):
    done = df_15m.iloc[:-1]
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    open_ = done["open"].to_numpy(float)
    close = done["close"].to_numpy(float)
    volume = done["volume"].to_numpy(float)
    rng = np.where(high - low == 0, 1e-8, high - low)
    delta = volume * ((close - open_) / rng)
    velocity = np.full(len(delta), np.nan)
    velocity[2:] = delta[2:] - delta[1:-1]
    accel = np.full(len(delta), np.nan)
    accel[2:] = delta[2:] - 2.0 * delta[1:-1] + delta[:-2]
    vol_ma = pd.Series(volume).rolling(10, min_periods=3).mean().to_numpy(float)
    norm_velocity = velocity / (vol_ma + 1e-9)
    norm_accel = accel / (vol_ma + 1e-9)
    trigger = (delta <= 0) & (velocity <= 0) & (accel <= 0)
    proximity = (-norm_velocity - norm_accel) * 60.0
    proximity = np.where(np.isfinite(proximity),
                         np.clip(proximity, -99.0, 120.0), -100.0)
    return trigger, proximity


class TakerDeltaBurst:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_15m)
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m: pd.DataFrame, shared_cache=None):
        return shared_vectors(META.key, df_1m, shared_cache)
