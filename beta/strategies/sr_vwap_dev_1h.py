"""1h VWAP-deviation S/R — mean reversion off the VWAP anchor.

VWAP ± 1 ATR forms dynamic support/resistance. A completed 1h candle that
extends below VWAP by more than 1 ATR then reclaims above the lower band
fires LONG; a rally above VWAP + 1 ATR that rejects back below fires SHORT.
Timeframe fixed at 1h; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level

META = StrategyMeta(
    key="SR_VWAP_DEV_1H",
    name="1h VWAP Deviation S/R",
    tier=2, weight=58, timeframe="1h",
    tp1_r=2.0, tp2_r=4.0, time_stop_min=540.0, default_enabled=True,
    description="VWAP - 1 ATR support reclaim (long) / VWAP + 1 ATR resistance reject (short)",
)


def _vwap(df):
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    return (tp * df["volume"]).cumsum() / df["volume"].cumsum()


class SRVwapDev1h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_1h = frames.get("1h")
        if df_1h is None or "volume" not in df_1h.columns or len(df_1h) < 30:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="RETEST")
        d = done(df_1h)
        o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
        body = np.abs(c - o)
        rng = h - l + 1e-9
        label = sr_level(dict(ctx, _tf="1h")) or "VWAP"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        vwap = _vwap(d).to_numpy(float)
        lower = vwap[-1] - atr_val
        upper = vwap[-1] + atr_val
        near_s = near_level(price, lower, atr_val, 0.9)
        near_r = near_level(price, upper, atr_val, 0.9)

        # LONG: extended below VWAP-1ATR then reclaims above it.
        long_trigger = (c[-2] < lower) if len(c) > 1 else False
        long_trigger = long_trigger and (c >= o)[-1] and (c > lower)[-1] and (near_s <= 0.9)
        # SHORT: extended above VWAP+1ATR then rejects back below it.
        short_trigger = (c[-2] > upper) if len(c) > 1 else False
        short_trigger = short_trigger and (c <= o)[-1] and (c < upper)[-1] and (near_r <= 0.9)

        strength = float(np.clip((body[-1] / rng[-1]) * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger)
        short_ok = bool(short_trigger)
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
