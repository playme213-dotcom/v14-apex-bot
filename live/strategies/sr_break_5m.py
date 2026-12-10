"""5m S/R break-and-retest — two-way strategy on the 5m ladder.

A completed 5m candle breaking below support fires SHORT; a completed 5m candle
breaking above resistance fires LONG. Timeframe fixed at 5m; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, sr_levels, atr, near_level, clamp_level_quality

META = StrategyMeta(
    key="SR_BREAK_5M",
    name="5m S/R Break-Retest",
    tier=3, weight=48, timeframe="5m",
    tp1_r=1.4, tp2_r=2.8, time_stop_min=240.0, default_enabled=True,
    description="5m break/retest at S/R levels — long or short by level",
)


def _vectors(df_5m):
    d = done(df_5m)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    prev_c = np.r_[np.nan, c[:-1]]
    body = np.abs(c - o)
    rng = h - l + 1e-9
    lower = np.minimum(o, c) - l
    upper = h - np.maximum(o, c)
    return d, o, h, l, c, prev_c, body, rng, lower, upper


class SRBreak5m:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d, o, h, l, c, prev_c, body, rng, lower, upper = _vectors(df_5m)
        label = sr_level(dict(ctx, _tf="5m"))
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="5m"))
        a = atr(d).to_numpy(float)
        atr_val = float(a[-1]) if len(a) and np.isfinite(a[-1]) else 0.0

        # SHORT: bearish candle closing back below support after failed retest.
        short_bear = (c < o) & (c < prev_c) & (body / rng > 0.45)
        short_trigger = short_bear & (lower <= body * 0.9)
        near_s = min([near_level(price, lv, atr_val) for lv in support] or [99.0])

        # LONG: bullish candle closing back above resistance after failed retest.
        long_bull = (c > o) & (c > prev_c) & (body / rng > 0.45)
        long_trigger = long_bull & (upper <= body * 0.9)
        near_r = min([near_level(price, lv, atr_val) for lv in resist] or [99.0])

        quality = clamp_level_quality(label)
        short_strength = float(np.clip((prev_c[-1] - c[-1]) / rng[-1] * 100.0 + 40.0, 0.0, 120.0))
        long_strength = float(np.clip((c[-1] - prev_c[-1]) / rng[-1] * 100.0 + 40.0, 0.0, 120.0))

        short_ok = bool(short_trigger[-1]) and near_s <= 0.75
        long_ok = bool(long_trigger[-1]) and near_r <= 0.75

        if long_ok and (not short_ok or long_strength >= short_strength):
            mult = quality * (1.25 if near_r <= 0.75 else 1.0)
            return Signal(True, clip_proximity(long_strength), "long", label, mult, entry_type="BREAKOUT")
        if short_ok:
            mult = quality * (1.2 if near_s <= 0.75 else 0.95)
            return Signal(True, clip_proximity(short_strength), "short", label, mult, entry_type="BREAKOUT")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="BREAKOUT")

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
