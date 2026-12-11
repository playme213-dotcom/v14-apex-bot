"""4h Swing High/Low S/R — all five entry point types.

Recent swing highs act as resistance, swing lows as support. Any of the 5
entry types can fire: BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta
from live.strategies._sr_common import done, atr
from live.strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_SWING_4H", name="4h Swing S/R",
    tier=2, weight=58, timeframe="4h",
    tp1_r=2.6, tp2_r=5.0, time_stop_min=1440.0, default_enabled=True,
    description="swing lows=support / swing highs=resistance; all 5 entry types",
)


class SRSwing4h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_4h = frames.get("4h")
        d = done(df_4h)
        if d is None or len(d) < 40:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "SWING"
        lookback = 20
        # Swing highs = resistance, swing lows = support
        highs = d["high"].to_numpy(float)
        lows = d["low"].to_numpy(float)
        resistances = []
        supports = []
        for i in range(2, len(highs) - 2):
            if highs[i] >= highs[i-2:i+3].max():
                resistances.append(float(highs[i]))
            if lows[i] <= lows[i-2:i+3].min():
                supports.append(float(lows[i]))
        # Keep the most recent few levels
        resistances = resistances[-6:]
        supports = supports[-6:]
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0
        res = classify(d, supports, resistances, atr_val)
        if res is None:
            prox = proximity_pct(float(d["close"].iloc[-1]),
                                   supports, resistances, atr_val)
            return Signal(False, prox, "short", "", 0.0, entry_type="")
        side, entry_type, strength = res
        return Signal(True, strength, side, label, 1.2, entry_type=entry_type)

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
