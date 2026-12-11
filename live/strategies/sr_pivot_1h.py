"""1h Pivot Points S/R — all five entry point types.

Floor-trader pivot (P) with S1/S2 support and R1/R2 resistance from the
prior completed session. Any of the 5 entry types can fire.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta
from live.strategies._sr_common import done, atr
from live.strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_PIVOT_1H", name="1h Pivot Points S/R",
    tier=3, weight=53, timeframe="1h",
    tp1_r=1.8, tp2_r=3.6, time_stop_min=480.0, default_enabled=True,
    description="P/S1/S2 support and R/R2 resistance; all 5 entry types",
)


def _pivot(d):
    h = float(d["high"].iloc[-2]); l = float(d["low"].iloc[-2]); c = float(d["close"].iloc[-2])
    p = (h + l + c) / 3.0
    return (p + (h - l), p - (h - l), 2 * p - l, 2 * p - h)  # r2, s2, r1, s1


class SRPivot1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d = done((ctx or {}).get("frames", {}).get("1h"))
        if d is None or len(d) < 3:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "PIVOT"
        r2, s2, r1, s1 = _pivot(d)
        supports = [s1, s2]
        resistances = [r1, r2]
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0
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
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
