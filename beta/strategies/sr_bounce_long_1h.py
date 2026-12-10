"""1h support/resistance bounce — two-way strategy on the 1h ladder.

A completed 1h candle defending support fires LONG; a completed 1h candle
rejecting resistance fires SHORT. Timeframe fixed at 1h; side set by level.
"""
from __future__ import annotations

import numpy as np

from beta.strategy_api import Signal, StrategyMeta, clip_proximity
from beta.strategies._sr_common import (done, sr_level, sr_levels, atr, rsi,
                                        near_level, ema)

META = StrategyMeta(
    key="SR_BOUNCE_LONG_1H",
    name="1h S/R Bounce",
    tier=3, weight=55, timeframe="1h",
    tp1_r=1.8, tp2_r=3.6, time_stop_min=600.0, default_enabled=True,
    description="1h bounce/defence at S/R levels — long or short by level",
)


def _vectors(df_1h):
    d = done(df_1h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    lower = np.minimum(o, c) - l
    upper = h - np.maximum(o, c)
    rng = h - l + 1e-9
    e20 = ema(d["close"], 20).to_numpy(float)
    r = rsi(d["close"]).to_numpy(float)
    return d, o, h, l, c, body, lower, upper, rng, e20, r


class SRBounceLong1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        if df_1h is None:
            return Signal(False, -100.0, "long", "", 0.0, entry_type="BOUNCE")
        d, o, h, l, c, body, lower, upper, rng, e20, r = _vectors(df_1h)
        label = sr_level(dict(ctx, _tf="1h"))
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="1h"))
        a = atr(d).to_numpy(float)
        atr_val = float(a[-1]) if len(a) and np.isfinite(a[-1]) else 0.0

        # LONG: defence at support (lower wick, bullish close), non-bearish trend.
        long_defend = (lower >= body * 1.05) & (c >= o)
        long_trend = c >= e20 * 0.985
        long_trigger = long_defend & long_trend
        near_s = min([near_level(price, lv, atr_val) for lv in support] or [99.0])

        # SHORT: rejection at resistance (upper wick, bearish close), flat-to-down trend.
        short_reject = (upper >= body * 1.2) & (c <= o)
        short_trend = c <= e20 * 1.01
        short_trigger = short_reject & short_trend
        near_r = min([near_level(price, lv, atr_val) for lv in resist] or [99.0])

        long_strength = float(np.clip((lower[-1] / rng[-1]) * 100.0 + (r[-1] - 40.0) * 0.6, 0.0, 120.0))
        short_strength = float(np.clip((upper[-1] / rng[-1]) * 100.0 + (60.0 - r[-1]) * 0.5, 0.0, 120.0))

        long_ok = bool(long_trigger[-1]) and near_s <= 0.8
        short_ok = bool(short_trigger[-1]) and near_r <= 0.9

        if long_ok and (not short_ok or long_strength >= short_strength):
            mult = 1.3 if near_s <= 0.8 else 1.0
            return Signal(True, clip_proximity(long_strength), "long", label, mult, entry_type="BOUNCE")
        if short_ok:
            mult = 1.2 if near_r <= 0.9 else 1.0
            return Signal(True, clip_proximity(short_strength), "short", label, mult, entry_type="BOUNCE")
        return Signal(False, -100.0, "long", "", 0.0, entry_type="BOUNCE")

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
