"""Copy this file, rename it to the strategy key, and implement the signals.

Do not place orders here. Return a trigger and a strike proximity from 0-100.
The slot engine owns sizing, leverage, budgets, stop losses, and exits.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, completed

META = StrategyMeta(
    key="MY_STRATEGY",
    name="My Strategy",
    tier=3,
    weight=45,
    tp1_r=2.0,
    tp2_r=4.0,
    be_r=1.0,
    default_enabled=False,
    description="One-line description of the edge",
)


class MyStrategy:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        bars = completed(df_15m)
        close = bars["close"].to_numpy(float)
        # Replace with real signal logic.
        trigger = bool(close[-1] < close[-2])
        proximity = 50.0 if trigger else -25.0
        return Signal(trigger=trigger, proximity_pct=proximity)

    def vectorize(self, df_1m):
        from sim.feature_cache import build_feature_cache
        cache = build_feature_cache(df_1m)
        return {
            "trigger": cache["triggers"][META.key],
            "proximity": cache["prox"][META.key],
        }
