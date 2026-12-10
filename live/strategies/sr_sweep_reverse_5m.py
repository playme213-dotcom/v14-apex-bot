"""5m liquidity sweep reversal S/R — stop-hunt fade entry.

Price sweeps below a support level (taking stops) then reclaims above it
=> bullish reversal LONG. Price sweeps above resistance then reclaims
below it => bearish reversal SHORT. Timeframe fixed at 5m; side set by
level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, sr_levels, atr, near_level

META = StrategyMeta(
    key="SR_SWEEP_REVERSE_5M",
    name="5m Liquidity Sweep Reversal",
    tier=3, weight=53, timeframe="5m",
    tp1_r=1.7, tp2_r=3.4, time_stop_min=330.0, default_enabled=True,
    description="support sweep then reclaim (long) / resistance sweep then reclaim (short)",
)


def _vectors(df_5m):
    d = done(df_5m)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    return d, o, h, l, c, body, upper, lower, rng


class SRSweepReverse5m:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d, o, h, l, c, body, upper_wick, lower_wick, rng = _vectors(df_5m)
        label = sr_level(dict(ctx, _tf="5m")) or "SWEEP"
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="5m"))
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        prev_l = float(l[-2]) if len(l) > 1 else l[-1]
        prev_h = float(h[-2]) if len(h) > 1 else h[-1]

        near_s = min([near_level(price, lv, atr_val, 0.8) for lv in support] or [99.0])
        near_r = min([near_level(price, lv, atr_val, 0.8) for lv in resist] or [99.0])

        # LONG: wick below support then close back above (sweep reversal).
        long_trigger = (lower_wick[-1] >= body[-1] * 1.1) & (l[-1] < prev_l) & (c >= o)[-1] & (near_s <= 0.9)
        # SHORT: wick above resistance then close back below (sweep reversal).
        short_trigger = (upper_wick[-1] >= body[-1] * 1.1) & (h[-1] > prev_h) & (c <= o)[-1] & (near_r <= 0.9)

        strength = float(np.clip((lower_wick[-1] + upper_wick[-1]) / rng[-1] * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or near_s <= near_r):
            return Signal(True, clip_proximity(strength), "long", label, 1.15, entry_type="SWEEP")
        if short_ok:
            return Signal(True, clip_proximity(strength), "short", label, 1.15, entry_type="SWEEP")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="SWEEP")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
