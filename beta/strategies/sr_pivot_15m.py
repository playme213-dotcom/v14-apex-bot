"""15m classic Pivot Points bounce — formula-based S/R entry.

Computes the floor-trader pivot (P) and S1/S2 / R1/R2 from the prior
completed session's high/low/close. A close reclaiming above S1/S2 fires
LONG (support bounce); a close rejecting below R1/R2 fires SHORT
(resistance rejection). Timeframe fixed at 15m; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level

META = StrategyMeta(
    key="SR_PIVOT_15M",
    name="15m Pivot Points Bounce",
    tier=3, weight=52, timeframe="15m",
    tp1_r=1.6, tp2_r=3.2, time_stop_min=360.0, default_enabled=True,
    description="pivot S1/S2 support bounce (long) / R1/R2 resistance rejection (short)",
)


def _pivot(df):
    d = done(df)
    h = float(d["high"].iloc[-2]); l = float(d["low"].iloc[-2]); c = float(d["close"].iloc[-2])
    p = (h + l + c) / 3.0
    r1 = 2 * p - l; s1 = 2 * p - h
    r2 = p + (h - l); s2 = p - (h - l)
    return p, r1, r2, s1, s2


class SRPivot15m:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d = done(df_15m)
        o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        body = np.abs(c - o)
        rng = h - l + 1e-9
        label = sr_level(dict(ctx, _tf="15m")) or "P"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        p, r1, r2, s1, s2 = _pivot(df_15m)
        near_r = min(near_level(price, r1, atr_val), near_level(price, r2, atr_val))
        near_s = min(near_level(price, s1, atr_val), near_level(price, s2, atr_val))

        # LONG: price tests S1/S2 support and holds (bullish close off the level).
        long_defend = (c >= o) & (l <= s1 * 1.001) & (c > s1 * 0.999)
        long_trigger = long_defend & (near_s <= 0.9)

        # SHORT: price tests R1/R2 resistance and fails (bearish close off the level).
        short_reject = (c <= o) & (h >= r1 * 0.999) & (c < r1 * 1.001)
        short_trigger = short_reject & (near_r <= 0.9)

        long_strength = float(np.clip(100.0 * (1.0 - near_s) + 20.0, 0.0, 120.0))
        short_strength = float(np.clip(100.0 * (1.0 - near_r) + 20.0, 0.0, 120.0))

        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or long_strength >= short_strength):
            return Signal(True, clip_proximity(long_strength), "long", label, 1.1, entry_type="RETEST")
        if short_ok:
            return Signal(True, clip_proximity(short_strength), "short", label, 1.1, entry_type="RETEST")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
