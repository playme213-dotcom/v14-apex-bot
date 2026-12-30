"""5m Bollinger upper-band rejection: close above the upper band then closes back inside."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="BB_UPPER_REJECT",
    name="Bollinger Upper Rejection",
    tier=2,
    weight=76,
    timeframe="5m",
    tp1_r=1.8,
    tp2_r=3.2,
    time_stop_min=360.0,
    win_rate=66.6667,
    max_dd=3.94,
    description="5m close rejects above the upper Bollinger band",
)


def _features(df_5m: pd.DataFrame):
    done = df_5m.iloc[:-1].reset_index(drop=True)
    close = done["close"].to_numpy(float)
    mid = pd.Series(close).rolling(20).mean().to_numpy(float)
    std = pd.Series(close).rolling(20).std(ddof=0).to_numpy(float)
    upper = mid + 2.0 * std
    prev_above = np.r_[False, close[:-1] > upper[:-1]]
    trigger = prev_above & (close < upper) & (close > mid)
    distance = np.clip((upper - close) / (std + 1e-9) * 100.0, -100.0, 120.0)
    proximity = np.where(trigger, 85.0, np.where(close > mid, -20.0, distance * 0.5))
    return trigger, np.clip(proximity, -100.0, 120.0)


class BollingerUpperReject:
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
