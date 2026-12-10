"""4h S/R swing — two-way strategy on the 4h ladder.

A completed 4h candle rejecting resistance fires SHORT; a completed 4h candle
defending support fires LONG. Timeframe fixed at 4h; side set by level.
"""
from __future__ import annotations

import numpy as np

from beta.strategy_api import Signal, StrategyMeta, clip_proximity
from beta.strategies._sr_common import (done, sr_level, sr_levels, atr, rsi,
                                        near_level, clamp_level_quality, ema)

META = StrategyMeta(
    key="SR_SWING_4H",
    name="4h S/R Swing",
    tier=2, weight=58, timeframe="4h",
    tp1_r=2.6, tp2_r=5.0, time_stop_min=1440.0, default_enabled=True,
    description="4h S/R rejection/defence — long or short by level",
)


def _vectors(df_4h):
    d = done(df_4h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    e20 = ema(d["close"], 20).to_numpy(float)
    e50 = ema(d["close"], 50).to_numpy(float)
    r = rsi(d["close"]).to_numpy(float)
    return d, o, h, l, c, body, upper, lower, rng, e20, e50, r


class SRSwing4h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_4h = frames.get("4h")
        if df_4h is None:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="BOUNCE")
        d, o, h, l, c, body, upper, lower, rng, e20, e50, r = _vectors(df_4h)
        label = sr_level(dict(ctx, _tf="4h"))
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="4h"))
        a = atr(d).to_numpy(float)
        atr_val = float(a[-1]) if len(a) and np.isfinite(a[-1]) else 0.0

        # SHORT: rejection at resistance, bearish structure (e20 near/below e50).
        short_reject = (upper >= body * 1.1) & (c < o)
        short_trend = (e20 <= e50 * 1.02)
        short_trigger = short_reject & short_trend
        near_r = min([near_level(price, lv, atr_val) for lv in resist] or [99.0])

        # LONG: defence at support, bullish-to-neutral structure.
        long_defend = (lower >= body * 1.1) & (c > o)
        long_trend = (e20 >= e50 * 0.98)
        long_trigger = long_defend & long_trend
        near_s = min([near_level(price, lv, atr_val) for lv in support] or [99.0])

        quality = clamp_level_quality(label)
        short_strength = float(np.clip((upper[-1] / rng[-1]) * 100.0 + (55.0 - r[-1]) * 0.6, 0.0, 120.0))
        long_strength = float(np.clip((lower[-1] / rng[-1]) * 100.0 + (r[-1] - 55.0) * 0.6, 0.0, 120.0))

        short_ok = bool(short_trigger[-1]) and near_r <= 1.0
        long_ok = bool(long_trigger[-1]) and near_s <= 1.0

        if long_ok and (not short_ok or long_strength >= short_strength):
            mult = quality * (1.3 if near_s <= 1.0 else 1.0)
            return Signal(True, clip_proximity(long_strength), "long", label, mult, entry_type="BOUNCE")
        if short_ok:
            mult = quality * (1.3 if near_r <= 1.0 else 1.0)
            return Signal(True, clip_proximity(short_strength), "short", label, mult, entry_type="BOUNCE")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="BOUNCE")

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
