"""4h order-block S/R — institutional unfilled-order zone entry.

The last opposite-coloured candle before a strong impulsive move marks the
order block (bullish OB = support, bearish OB = resistance). A completed 4h
candle defending a bullish OB fires LONG; a rejection of a bearish OB fires
SHORT. Timeframe fixed at 4h; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level

META = StrategyMeta(
    key="SR_ORDERBLOCK_4H",
    name="4h Order Block S/R",
    tier=2, weight=54, timeframe="4h",
    tp1_r=2.4, tp2_r=4.8, time_stop_min=960.0, default_enabled=True,
    description="bullish OB support (long) / bearish OB resistance (short)",
)


def _vectors(df_4h):
    d = done(df_4h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    rng = h - l + 1e-9
    return d, o, h, l, c, body, rng


class SROrderBlock4h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_4h = frames.get("4h")
        if df_4h is None or len(df_4h) < 60:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")
        d, o, h, l, c, body, rng = _vectors(df_4h)
        label = sr_level(dict(ctx, _tf="4h")) or "OB"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        # Strong move = candle with body > 0.6 * range; OB is the candle just before it.
        strong = body > 0.6 * rng
        idxs = np.flatnonzero(strong[-60:])
        if idxs.size == 0:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")
        ob_idx = int(idxs[-1])  # most recent strong candle
        base = len(d) - 60 + ob_idx
        ob_o, ob_h, ob_l, ob_c = o[base], h[base], l[base], c[base]
        ob_bullish = ob_c > ob_o  # bullish OB = support zone
        ob_top = max(ob_o, ob_c); ob_bot = min(ob_o, ob_c)

        near = near_level(price, ob_top if ob_bullish else ob_bot, atr_val, 1.0)

        # LONG: price returns to bullish OB support and holds.
        long_trigger = (c >= o) & (l <= ob_top * 1.002) & (c > ob_bot * 0.998) & (near <= 1.0)
        # SHORT: price returns to bearish OB resistance and fails.
        short_trigger = (c <= o) & (h >= ob_bot * 0.998) & (c < ob_top * 1.002) & (near <= 1.0)

        strength = float(np.clip((body[-1] / rng[-1]) * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or ob_bullish):
            return Signal(True, clip_proximity(strength), "long", label, 1.2, entry_type="RETEST")
        if short_ok:
            return Signal(True, clip_proximity(strength), "short", label, 1.2, entry_type="RETEST")
        return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
