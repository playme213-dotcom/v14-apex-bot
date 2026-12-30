"""Carter squeeze short: 5m Bollinger Band inside Keltner, close below midpoint."""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity, shared_vectors

META = StrategyMeta(
    key="CARTER_SQZ",
    name="Carter Squeeze Breakout",
    tier=2,
    weight=64,
    timeframe="5m",
    tp1_r=1.8,
    tp2_r=3.2,
    time_stop_min=360.0,
    default_enabled=True,
    description="5m BB inside KC, close below BB midpoint",
)


def _features(df_5m):
    done = df_5m.iloc[:-1]
    close = done["close"].to_numpy(float)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    n = len(close)
    trigger = np.zeros(n, dtype=bool)
    proximity = np.full(n, -30.0)
    for i in range(20, n):
        window = close[i - 20:i + 1]
        mid = float(np.mean(window))
        std = float(np.std(window))
        kc = float(np.mean(high[i - 20:i] - low[i - 20:i]))
        squeezed = (mid + 2.0 * std) <= (mid + 1.5 * kc)
        proximity[i] = 85.0 if squeezed else -30.0
        trigger[i] = bool(squeezed and close[i] < mid)
    return trigger, proximity


class CarterSqueeze:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        trigger, proximity = _features(df_5m)
        return Signal(bool(trigger[-1]), clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        return shared_vectors(META.key, df_1m, shared_cache)
