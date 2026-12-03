"""15m MFI exhaustion with a short-term down cross."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="MFI_EXHAUST",
    name="MFI Exhaustion Cross",
    tier=1,
    weight=74,
    timeframe="15m",
    tp1_r=1.6,
    tp2_r=3.0,
    time_stop_min=360.0,
    win_rate=0.0,
    max_dd=0.0,
    description="15m MFI above 70 and turning down",
)


def _features(df_15m: pd.DataFrame):
    done = df_15m.iloc[:-1]
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    close = done["close"].to_numpy(float)
    volume = done["volume"].to_numpy(float)
    typical = (high + low + close) / 3.0
    raw = typical * volume
    diff = np.r_[0.0, np.diff(typical)]
    pos = pd.Series(np.where(diff > 0, raw, 0.0)).rolling(14, min_periods=3).sum().to_numpy(float)
    neg = pd.Series(np.where(diff < 0, raw, 0.0)).rolling(14, min_periods=3).sum().to_numpy(float)
    mfi = 100.0 - 100.0 / (1.0 + pos / (neg + 1e-9))
    falling = np.r_[False, mfi[1:] < mfi[:-1]]
    trigger = (mfi >= 70.0) & falling
    proximity = np.where(trigger, 85.0, np.clip((mfi - 50.0) * 2.0, -100.0, 80.0))
    return trigger, proximity


class MfiExhaustion:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_15m)
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        done = df_1m.iloc[:-1].reset_index(drop=True)
        bucket = (done["timestamp"].to_numpy(np.int64) // 900) * 900
        grouped = done.assign(_bucket=bucket).groupby("_bucket", sort=True)
        ohlcv = pd.DataFrame({
            "open": grouped["open"].first(), "high": grouped["high"].max(),
            "low": grouped["low"].min(), "close": grouped["close"].last(),
            "volume": grouped["volume"].sum(),
        })
        trig15, prox15 = _features(ohlcv.reset_index())
        deadline = done["timestamp"].to_numpy(np.int64) + 60 - 900
        pos = np.maximum(np.searchsorted(ohlcv.index.to_numpy(np.int64), deadline, side="right") - 2, 0)
        return {
            "trigger": np.r_[trig15[pos], False],
            "proximity": np.r_[prox15[pos], -100.0],
        }
