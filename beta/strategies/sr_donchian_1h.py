"""1h Donchian breakout S/R — dynamic channel entry.

The 20-period highest high / lowest low form dynamic resistance/support.
A completed 1h candle closing above the upper Donchian band fires LONG
(breakout of resistance); a close below the lower band fires SHORT
(breakdown of support). Timeframe fixed at 1h; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level

META = StrategyMeta(
    key="SR_DONCHIAN_1H",
    name="1h Donchian Breakout S/R",
    tier=3, weight=50, timeframe="1h",
    tp1_r=1.8, tp2_r=3.6, time_stop_min=480.0, default_enabled=True,
    description="20-period upper band breakout (long) / lower band breakdown (short)",
)


def _vectors(df_1h):
    d = done(df_1h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    rng = h - l + 1e-9
    return d, o, h, l, c, body, rng


class SRDonchian1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        if df_1h is None or len(df_1h) < 25:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="BREAKOUT")
        d, o, h, l, c, body, rng = _vectors(df_1h)
        label = sr_level(dict(ctx, _tf="1h")) or "DON"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        upper = float(h[-21:-1].max())   # 20-period high, exclude forming candle
        lower = float(l[-21:-1].min())   # 20-period low
        near_r = near_level(price, upper, atr_val, 0.9)
        near_s = near_level(price, lower, atr_val, 0.9)

        # LONG: close above upper Donchian band = resistance breakout.
        long_trigger = (c > upper) & (c >= o) & (near_r <= 0.9)
        # SHORT: close below lower Donchian band = support breakdown.
        short_trigger = (c < lower) & (c <= o) & (near_s <= 0.9)

        strength = float(np.clip((body[-1] / rng[-1]) * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or near_r <= near_s):
            return Signal(True, clip_proximity(strength), "long", label, 1.1, entry_type="BREAKOUT")
        if short_ok:
            return Signal(True, clip_proximity(strength), "short", label, 1.1, entry_type="BREAKOUT")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="BREAKOUT")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
