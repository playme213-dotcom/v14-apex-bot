"""LPVR-style liquidity rejection proxy with a locked timeframe.

The CSV feed has no liquidation-print data, so this plugin cannot be a true
Liquidation Profile Visible Range model. It uses a volume-spike plus upper-wick
rejection as an explicit OHLCV proxy for a liquidation cascade into resistance.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="LPVR_PROXY",
    name="LPVR Liquidity Proxy",
    tier=2,
    weight=68,
    timeframe="6h",
    tp1_r=2.0,
    tp2_r=3.8,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    description="6H OHLCV proxy for liquidation-profile rejection (not true liquidation data)",
)


def _features(frame: pd.DataFrame):
    done = frame.iloc[:-1].reset_index(drop=True)
    open_ = done["open"].to_numpy(float)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    close = done["close"].to_numpy(float)
    volume = done["volume"].to_numpy(float)
    vol_ma = pd.Series(volume).rolling(20).mean().shift(1).to_numpy(float)
    body = np.maximum(np.abs(close - open_), 1e-9)
    upper = high - np.maximum(open_, close)
    spike = volume >= 2.0 * vol_ma
    rejection = (upper >= 1.0 * body) & (close < open_)
    trigger = spike & rejection
    prox = np.where(trigger, 85.0, np.clip((volume / (vol_ma + 1e-9) - 1.0) * 25.0, -100.0, 80.0))
    return trigger, prox


class LpvrProxy:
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
