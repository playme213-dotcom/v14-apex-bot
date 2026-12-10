"""15m support/resistance rejection — two-way strategy on the 15m ladder.

A rejection wick into support fires SHORT; a rejection wick into resistance
fires LONG. Timeframe fixed at 15m; side set by level. Optional 1h confirmation.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, sr_levels, atr, near_level, clamp_level_quality

META = StrategyMeta(
    key="SR_REJECT_15M",
    name="15m S/R Rejection",
    tier=2, weight=62, timeframe="15m",
    confirm_timeframes=("1h",),
    tp1_r=1.8, tp2_r=3.4, time_stop_min=420.0, default_enabled=True,
    description="15m rejection at S/R levels — long or short by level",
)


def _vectors(df_15m):
    d = done(df_15m)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    return d, o, h, l, c, body, upper, lower, rng


class SRReject15m:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d, o, h, l, c, body, upper, lower, rng = _vectors(df_15m)
        label = sr_level(dict(ctx, _tf="15m"))
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="15m"))
        a = atr(d).to_numpy(float)
        atr_val = float(a[-1]) if len(a) and np.isfinite(a[-1]) else 0.0

        # SHORT: rejection wick into support / bearish engulfing.
        short_rej = (upper >= body * 1.05) & (c <= o)
        short_engulf = (c < o) & ((body / rng) > 0.55)
        short_trigger = short_rej | short_engulf

        # LONG: rejection wick into resistance / bullish engulfing.
        long_rej = (lower >= body * 1.05) & (c >= o)
        long_engulf = (c > o) & ((body / rng) > 0.55)
        long_trigger = long_rej | long_engulf

        quality = clamp_level_quality(label)
        all_levels = list(resist) + list(support)
        near = 1.0
        for lvl in all_levels:
            near = min(near, near_level(price, lvl, atr_val, 0.75))

        strength = float(np.clip((upper[-1] + lower[-1]) / rng[-1] * 100.0, 0.0, 120.0))
        short_ok = bool(short_trigger[-1]) and near <= 0.6
        long_ok = bool(long_trigger[-1]) and near <= 0.6

        if long_ok and (not short_ok):  # long takes priority when only long fires
            mult = quality * (1.25 if near <= 0.6 else 1.0)
            return Signal(True, clip_proximity(strength - 15.0 * (1.0 - quality)), "long", label, mult, entry_type="FAKEOUT")
        if short_ok:
            mult = quality * (1.25 if near <= 0.6 else 1.0)
            return Signal(True, clip_proximity(strength - 15.0 * (1.0 - quality)), "short", label, mult, entry_type="FAKEOUT")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="FAKEOUT")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        cache = shared_cache.get("_plugin_cache") if shared_cache else None
        if cache and META.key in cache.get("triggers", {}):
            return {"trigger": cache["triggers"][META.key],
                    "proximity": cache["prox"][META.key]}
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
