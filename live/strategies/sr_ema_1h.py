"""1h EMA S/R — all five entry point types.

EMA20 acts as dynamic support in an uptrend (price above EMA50) and
dynamic resistance in a downtrend (price below EMA50). Any of the 5 entry
types can fire: BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta
from live.strategies._sr_common import done, atr, ema
from live.strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_EMA_1H", name="1h EMA S/R",
    tier=3, weight=51, timeframe="1h",
    tp1_r=1.7, tp2_r=3.4, time_stop_min=450.0, default_enabled=True,
    description="EMA20 support (uptrend) / resistance (downtrend); all 5 entry types",
)


class SREma1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        d = done(df_1h)
        if d is None or len(d) < 55:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "EMA"
        e20 = ema(d["close"], 20).to_numpy(float)
        e50 = ema(d["close"], 50).to_numpy(float)
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0
        # Dynamic S/R: EMA20 is the level; side bias from EMA50 relationship.
        if e20[-1] > e50[-1]:
            # uptrend: EMA20 = support
            supports = [float(e20[-1])]
            resistances = []
        else:
            # downtrend: EMA20 = resistance
            supports = []
            resistances = [float(e20[-1])]
        res = classify(d, supports, resistances, atr_val)
        if res is None:
            prox = proximity_pct(float(d["close"].iloc[-1]),
                                   supports, resistances, atr_val)
            return Signal(False, prox, "short", "", 0.0, entry_type="")
        side, entry_type, strength = res
        return Signal(True, strength, side, label, 1.1, entry_type=entry_type)

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
