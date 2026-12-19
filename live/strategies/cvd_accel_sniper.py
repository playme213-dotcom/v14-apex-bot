"""CVD acceleration short: 15m delta acceleration and net delta turn negative."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity, shared_vectors

META = StrategyMeta(
    key="CVD_ACCEL_SNIPER",
    name="CVD Acceleration Sniper",
    tier=1,
    weight=95,
    timeframe="15m",
    tp1_r=1.5,
    tp2_r=2.8,
    time_stop_min=360.0,
    default_enabled=True,
    description="15m cumulative delta acceleration <= 0 with net delta <= 0",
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
    accel = np.full(len(delta), np.nan)
    accel[2:] = delta[2:] - 2.0 * delta[1:-1] + delta[:-2]
    vol_ma = pd.Series(volume).rolling(10, min_periods=3).mean().to_numpy(float)
    norm_accel = accel / (vol_ma + 1e-9)
    trigger = (accel <= 0) & (delta <= 0)
    proximity = -norm_accel * 120.0
    proximity = np.where(np.isfinite(proximity),
                         np.clip(proximity, -99.0, 120.0), -100.0)
    return trigger, proximity


class CVDAccelSniper:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_15m)
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m: pd.DataFrame, shared_cache=None):
        return shared_vectors(META.key, df_1m, shared_cache)
