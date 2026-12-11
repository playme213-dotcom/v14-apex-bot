"""15m Bollinger Bands S/R — all five entry point types.

Bollinger Bands (20, ±2σ) act as dynamic support (lower band) and
resistance (upper band). Any of the 5 entry types can fire:
BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta
from live.strategies._sr_common import done, atr
from live.strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_BOLL_15M", name="15m Bollinger Bands S/R",
    tier=3, weight=50, timeframe="15m",
    tp1_r=1.6, tp2_r=3.2, time_stop_min=360.0, default_enabled=True,
    description="BB lower=support / upper=resistance; bounce/breakout/retest/fakeout/sweep",
)


def _bands(close: pd.Series, window: int = 20, std: float = 2.0):
    mean = close.rolling(window).mean()
    sd = close.rolling(window).std()
    return mean - std * sd, mean + std * sd


class SRBoll15m:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d = done(df_15m)
        if d is None or len(d) < 25:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "BOLL"
        lower_band, upper_band = _bands(d["close"])
        supports = [float(lower_band.iloc[-1])]
        resistances = [float(upper_band.iloc[-1])]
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
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
