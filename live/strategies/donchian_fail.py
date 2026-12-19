"""5m failed Donchian breakout: new 20-bar high then close back below the prior high."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="DONCHIAN_FAIL",
    name="Donchian Breakout Failure",
    tier=1,
    weight=72,
    timeframe="5m",
    tp1_r=1.8,
    tp2_r=3.4,
    time_stop_min=360.0,
    win_rate=70.0,
    max_dd=7.98,
    description="5m failed 20-bar high breakout",
)


def _features(df_5m: pd.DataFrame):
    done = df_5m.iloc[:-1].reset_index(drop=True)
    high = done["high"].to_numpy(float)
    close = done["close"].to_numpy(float)
    prior_high = pd.Series(high).rolling(20).max().shift(1).to_numpy(float)
    trigger = (high > prior_high) & (close < prior_high)
    penetration = (high - prior_high) / (prior_high + 1e-9) * 100.0
    proximity = np.where(trigger, 85.0, np.clip(-10.0 + penetration * 80.0, -99.0, 80.0))
    proximity = np.where(np.isfinite(proximity), proximity, -100.0)
    return trigger, proximity


class DonchianFailure:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_5m)
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        done = df_1m.iloc[:-1].reset_index(drop=True)
        bucket = (done["timestamp"].to_numpy(np.int64) // 300) * 300
        grouped = done.assign(_bucket=bucket).groupby("_bucket", sort=True)
        ohlcv = pd.DataFrame({
            "open": grouped["open"].first(), "high": grouped["high"].max(),
            "low": grouped["low"].min(), "close": grouped["close"].last(),
            "volume": grouped["volume"].sum(),
        })
        trig5, prox5 = _features(ohlcv.reset_index())
        deadline = done["timestamp"].to_numpy(np.int64) + 60 - 300
        pos = np.maximum(np.searchsorted(ohlcv.index.to_numpy(np.int64), deadline, side="right") - 2, 0)
        return {
            "trigger": np.r_[trig5[pos], False],
            "proximity": np.r_[prox5[pos], -100.0],
        }
