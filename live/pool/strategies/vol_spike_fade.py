"""1m volume-spike fade: climactic volume with an upper rejection wick."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="VOL_SPIKE_FADE",
    name="Volume Spike Fade",
    tier=2,
    weight=70,
    timeframe="1m",
    tp1_r=1.6,
    tp2_r=3.0,
    be_r=0.8,
    sl_atr_mult=1.2,
    win_rate=80.0,
    max_dd=5.15,
    description="1m volume >= 3x its 20-bar mean with an upper rejection wick",
)


def _features(df_1m: pd.DataFrame):
    done = df_1m.iloc[:-1]
    open_ = done["open"].to_numpy(float)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    close = done["close"].to_numpy(float)
    volume = done["volume"].to_numpy(float)
    vol_ma = pd.Series(volume).rolling(20, min_periods=5).mean().shift(1).to_numpy(float)
    body = np.maximum(np.abs(close - open_), 1e-9)
    upper = high - np.maximum(open_, close)
    spike = volume >= 3.0 * vol_ma
    rejection = (upper >= 1.2 * body) & (close < open_)
    trigger = spike & rejection
    proximity = np.where(trigger, 85.0, np.clip((volume / (vol_ma + 1e-9) - 1.0) * 35.0 + (upper / body) * 15.0, -100.0, 80.0))
    return trigger, proximity


class VolumeSpikeFade:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_1m.iloc[:-1])
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        trigger, proximity = _features(df_1m)
        return {
            "trigger": np.r_[trigger, False],
            "proximity": np.r_[proximity, -100.0],
        }
