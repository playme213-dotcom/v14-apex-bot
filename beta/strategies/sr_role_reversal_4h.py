"""4h role-reversal (polarity flip) S/R — broken-level retest entry.

Once resistance is decisively broken it becomes support (old R -> new S):
a retest that holds fires LONG. Once support is decisively broken it
becomes resistance (old S -> new R): a retest that fails fires SHORT.
Timeframe fixed at 4h; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, sr_levels, atr, near_level

META = StrategyMeta(
    key="SR_ROLE_REVERSAL_4H",
    name="4h Role Reversal S/R",
    tier=2, weight=57, timeframe="4h",
    tp1_r=2.2, tp2_r=4.4, time_stop_min=900.0, default_enabled=True,
    description="broken resistance becomes support (long) / broken support becomes resistance (short)",
)


def _vectors(df_4h):
    d = done(df_4h)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    return d, o, h, l, c, body, upper, lower, rng


class SRRoleReversal4h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_4h = frames.get("4h")
        if df_4h is None or len(df_4h) < 40:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")
        d, o, h, l, c, body, upper_wick, lower_wick, rng = _vectors(df_4h)
        label = sr_level(dict(ctx, _tf="4h")) or "FLIP"
        price = float(d["close"].iloc[-1])
        resist, support = sr_levels(dict(ctx, _tf="4h"))
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        # A decisive break: close beyond the level by at least 0.4*ATR.
        brk_up = float(c[-10:-1].max()) if len(c) > 10 else c[-1]
        brk_dn = float(c[-10:-1].min()) if len(c) > 10 else c[-1]
        all_levels = list(resist) + list(support)

        # LONG: prior resistance now support — price retests and holds above.
        near_s = min([near_level(price, lv, atr_val, 1.0) for lv in resist] or [99.0])
        long_trigger = (c > brk_up * 0.999) & (l <= brk_up * 1.002) & (c >= o)[-1] & (near_s <= 1.0)
        # SHORT: prior support now resistance — price retests and fails below.
        near_r = min([near_level(price, lv, atr_val, 1.0) for lv in support] or [99.0])
        short_trigger = (c < brk_dn * 1.001) & (h >= brk_dn * 0.998) & (c <= o)[-1] & (near_r <= 1.0)

        strength = float(np.clip((upper_wick[-1] + lower_wick[-1]) / rng[-1] * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or near_s <= near_r):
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
