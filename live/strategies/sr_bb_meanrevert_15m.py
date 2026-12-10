"""15m Bollinger Band mean-reversion S/R — band touch entry.

The 20-period ±2 std Bollinger bands act as dynamic support (lower band)
and resistance (upper band). A completed 15m candle touching/reclaiming the
lower band fires LONG; a rejection of the upper band fires SHORT. RSI
confirms the side. Timeframe fixed at 15m; side set by level.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.strategies._sr_common import done, sr_level, atr, near_level, rsi

META = StrategyMeta(
    key="SR_BB_MEANREVERT_15M",
    name="15m BB Mean-Revert S/R",
    tier=3, weight=49, timeframe="15m",
    tp1_r=1.5, tp2_r=3.0, time_stop_min=300.0, default_enabled=True,
    description="lower band support long (long) / upper band resistance rejection (short)",
)


def _vectors(df_15m):
    d = done(df_15m)
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    rng = h - l + 1e-9
    return d, o, h, l, c, body, upper, lower, rng


class SRBBMeanRevert15m:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        d, o, h, l, c, body, upper_wick, lower_wick, rng = _vectors(df_15m)
        label = sr_level(dict(ctx, _tf="15m")) or "BB"
        price = float(d["close"].iloc[-1])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0

        close = d["close"].to_numpy(float)
        mean = close.rolling(20).mean()
        std = close.rolling(20).std()
        bb_lower = float(mean[-1] - 2.0 * std[-1])
        bb_upper = float(mean[-1] + 2.0 * std[-1])
        r = float(rsi(d["close"]).to_numpy(float)[-1])
        near_s = near_level(price, bb_lower, atr_val, 0.9)
        near_r = near_level(price, bb_upper, atr_val, 0.9)

        # LONG: price dips to lower BB support (oversold RSI) and holds.
        long_trigger = (l <= bb_lower * 1.002) & (c >= o) & (r < 40.0) & (near_s <= 0.9)
        # SHORT: price spikes to upper BB resistance (overbought RSI) and fails.
        short_trigger = (h >= bb_upper * 0.998) & (c <= o) & (r > 60.0) & (near_r <= 0.9)

        strength = float(np.clip((upper_wick[-1] + lower_wick[-1]) / rng[-1] * 100.0, 0.0, 120.0))
        long_ok = bool(long_trigger[-1])
        short_ok = bool(short_trigger[-1])
        if long_ok and (not short_ok or near_s <= near_r):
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
