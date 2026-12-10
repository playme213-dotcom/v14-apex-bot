"""1h dynamic EMA S/R — moving average as support/resistance.

EMA20 acts as dynamic support in an uptrend (price above EMA50) and
dynamic resistance in a downtrend (price below EMA50). A completed 1h
candle bouncing off EMA20 support fires LONG; a rejection of EMA20
resistance fires SHORT. Timeframe fixed at 1h; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level, ema

META = StrategyMeta(
    key="SR_EMA_DYNAMIC_1H",
    name="1h Dynamic EMA S/R",
    tier=3, weight=51, timeframe="1h",
    tp1_r=1.7, tp2_r=3.4, time_stop_min=450.0, default_enabled=True,
    description="EMA20 support bounce in uptrend (long) / EMA20 resistance reject in downtrend (short)",
)


def _vectors(df_1h):
    d = done(df_1h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    return d, o, h, l, c, body, upper, lower, rng


class SREmaDynamic1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        if df_1h is None:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="BOUNCE")
        d, o, h, l, c, body, upper_wick, lower_wick, rng = _vectors(df_1h)
        label = sr_level(dict(ctx, _tf="1h")) or "EMA"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        e20 = ema(d["close"], 20).to_numpy(float)
        e50 = ema(d["close"], 50).to_numpy(float)
        near = near_level(price, float(e20[-1]), atr_val, 0.9)

        uptrend = bool(e20[-1] > e50[-1] and c[-1] > e20[-1])
        downtrend = bool(e20[-1] < e50[-1] and c[-1] < e20[-1])

        # LONG: uptrend, price touches EMA20 support and bounces.
        long_trigger = uptrend & (lower_wick >= body * 0.9) & (c >= o) & (near <= 0.9)
        # SHORT: downtrend, price touches EMA20 resistance and rejects.
        short_trigger = downtrend & (upper_wick >= body * 0.9) & (c <= o) & (near <= 0.9)

        strength = float(np.clip((lower_wick[-1] + upper_wick[-1]) / rng[-1] * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or near <= 0.9):
            return Signal(True, clip_proximity(strength), "long", label, 1.1, entry_type="BOUNCE")
        if short_ok:
            return Signal(True, clip_proximity(strength), "short", label, 1.1, entry_type="BOUNCE")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="BOUNCE")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
