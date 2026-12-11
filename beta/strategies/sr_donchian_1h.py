"""1h Donchian Channels S/R — all five entry point types.

20-period highest high / lowest low form dynamic resistance/support.
Any of the 5 entry types can fire: BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP.
"""
from __future__ import annotations

import numpy as np

from beta.strategy_api import Signal, StrategyMeta
from beta.strategies._sr_common import done, atr
from beta.strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_DONCHIAN_1H", name="1h Donchian S/R",
    tier=3, weight=50, timeframe="1h",
    tp1_r=1.8, tp2_r=3.6, time_stop_min=480.0, default_enabled=True,
    description="20-period high=resistance / low=support; all 5 entry types",
)


class SRDonchian1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        d = done(df_1h)
        if d is None or len(d) < 25:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "DON"
        upper = float(d["high"].iloc[-21:-1].max()) if len(d) >= 22 else float(d["high"].max())
        lower = float(d["low"].iloc[-21:-1].min()) if len(d) >= 22 else float(d["low"].min())
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0
        supports = [lower]
        resistances = [upper]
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
