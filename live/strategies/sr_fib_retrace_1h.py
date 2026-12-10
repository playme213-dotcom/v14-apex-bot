"""1h Fibonacci retracement S/R — swing-based levels entry.

Draws the 0.618 / 0.786 retracement band of the most recent significant
swing as dynamic support/resistance. A completed 1h candle holding the
0.618-0.786 support zone fires LONG; a rejection of the same zone from
above fires SHORT. Timeframe fixed at 1h; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level, ema

META = StrategyMeta(
    key="SR_FIB_RETRACE_1H",
    name="1h Fib Retracement S/R",
    tier=2, weight=56, timeframe="1h",
    tp1_r=2.0, tp2_r=4.0, time_stop_min=600.0, default_enabled=True,
    description="0.618/0.786 fib retracement as support (long) / resistance (short)",
)


def _vectors(df_1h):
    d = done(df_1h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    return d, o, h, l, c, body, upper, lower, rng


class SRFibRetrace1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        if df_1h is None:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")
        d, o, h, l, c, body, upper, lower, rng = _vectors(df_1h)
        label = sr_level(dict(ctx, _tf="1h")) or "FIB"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        # Swing extremes over the last 50 completed candles.
        hi = float(h[-50:].max()); lo = float(l[-50:].min())
        swing = hi - lo
        fib_support = lo + 0.618 * swing      # deep retracement = support
        fib_resist = hi - 0.618 * swing       # deep retracement = resistance
        near_s = near_level(price, fib_support, atr_val, 0.9)
        near_r = near_level(price, fib_resist, atr_val, 0.9)

        e20 = ema(d["close"], 20).to_numpy(float)
        # LONG: price retraces into the fib support zone and holds.
        long_trigger = (c >= o) & (l <= fib_support * 1.002) & (c >= e20 * 0.99) & (near_s <= 0.9)
        # SHORT: price rallies into the fib resistance zone and fails.
        short_trigger = (c <= o) & (h >= fib_resist * 0.998) & (c <= e20 * 1.01) & (near_r <= 0.9)

        strength = float(np.clip((upper[-1] + lower[-1]) / rng[-1] * 60.0 + 30.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or near_s <= near_r):
            return Signal(True, clip_proximity(strength), "long", label, 1.15, entry_type="RETEST")
        if short_ok:
            return Signal(True, clip_proximity(strength), "short", label, 1.15, entry_type="RETEST")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
