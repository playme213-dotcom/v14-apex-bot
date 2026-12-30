"""1h VWAP S/R — all five entry point types.

VWAP ± 1 ATR forms dynamic support/resistance. Any of the 5 entry types
can fire: BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta
from live.shadow_strategies._sr_common import done, atr
from live.shadow_strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_VWAP_1H", name="1h VWAP S/R",
    tier=2, weight=58, timeframe="1h",
    tp1_r=2.0, tp2_r=4.0, time_stop_min=540.0, default_enabled=True,
    description="VWAP ± 1 ATR as support/resistance; all 5 entry types",
)


def _vwap(df, window: int = 24):
    """Trailing 24h VWAP (24x1H bars or 6x4H bars), not a cache-lifetime anchor."""
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    vol = df["volume"].astype(float)
    pv = (tp * vol).rolling(window, min_periods=max(2, window // 2)).sum()
    vv = vol.rolling(window, min_periods=max(2, window // 2)).sum()
    return (pv / vv).ffill()


class SRVwap1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        d = done(df_1h)
        if d is None or len(d) < 30 or "volume" not in d.columns:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "VWAP"
        vwap = _vwap(d).to_numpy(float)[-1]
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0
        supports = [vwap - atr_val]
        resistances = [vwap + atr_val]
        res = classify(d, supports, resistances, atr_val)
        if res is None:
            prox = proximity_pct(float(d["close"].iloc[-1]), supports + resistances, atr_val)
            return Signal(False, prox, "short", "", 0.0, entry_type="")
        side, entry_type, strength = res
        return Signal(True, strength, side, label, 1.15, entry_type=entry_type)

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
