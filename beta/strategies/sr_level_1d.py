"""1d support/resistance fade — slow, highest-conviction two-way strategy.

Fades the daily S/R shelf after a rejection day. A rejection at resistance
fires SHORT; a defence at support fires LONG. Timeframe fixed at 1d.
"""
from __future__ import annotations

import numpy as np

from beta.strategy_api import Signal, StrategyMeta, clip_proximity
from beta.strategies._sr_common import (done, sr_level, sr_levels, atr, rsi,
                                        near_level, clamp_level_quality, ema)

META = StrategyMeta(
    key="SR_LEVEL_1D",
    name="1d S/R Fade",
    tier=1, weight=75, timeframe="1d",
    tp1_r=3.0, tp2_r=6.0, time_stop_min=2880.0, default_enabled=True,
    description="daily S/R rejection/defence — long or short by level",
)


def _vectors(df_1d):
    d = done(df_1d)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    e20 = ema(d["close"], 20).to_numpy(float)
    r = rsi(d["close"]).to_numpy(float)
    return d, o, h, l, c, body, upper, lower, rng, e20, r


class SRLevel1d:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1d = frames.get("1d")
        if df_1d is None:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="BOUNCE")
        d, o, h, l, c, body, upper, lower, rng, e20, r = _vectors(df_1d)
        label = sr_level(dict(ctx, _tf="1d"))
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="1d"))
        a = atr(d).to_numpy(float)
        atr_val = float(a[-1]) if len(a) and np.isfinite(a[-1]) else 0.0

        # SHORT: rejection at resistance, non-bullish trend.
        short_reject = (upper >= body * 1.0) & (c <= o)
        short_trend = c <= e20 * 1.03
        short_trigger = short_reject & short_trend
        near_r = min([near_level(price, lv, atr_val) for lv in resist] or [99.0])

        # LONG: defence at support, non-bearish trend.
        long_defend = (lower >= body * 1.0) & (c >= o)
        long_trend = c >= e20 * 0.97
        long_trigger = long_defend & long_trend
        near_s = min([near_level(price, lv, atr_val) for lv in support] or [99.0])

        quality = clamp_level_quality(label)
        short_strength = float(np.clip((upper[-1] / rng[-1]) * 100.0 + (55.0 - r[-1]) * 0.4, 0.0, 120.0))
        long_strength = float(np.clip((lower[-1] / rng[-1]) * 100.0 + (r[-1] - 55.0) * 0.4, 0.0, 120.0))

        short_ok = bool(short_trigger[-1]) and near_r <= 1.2
        long_ok = bool(long_trigger[-1]) and near_s <= 1.2

        if long_ok and (not short_ok or long_strength >= short_strength):
            mult = quality * (1.35 if near_s <= 1.2 else 1.0)
            return Signal(True, clip_proximity(long_strength), "long", label, mult, entry_type="BOUNCE")
        if short_ok:
            mult = quality * (1.35 if near_r <= 1.2 else 1.0)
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
