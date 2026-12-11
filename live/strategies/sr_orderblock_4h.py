"""4h Order Block S/R — all five entry point types.

The last opposite-coloured candle before a strong impulsive move marks the
order block: a bullish OB (down candle before a big up move) is support; a
bearish OB (up candle before a big down move) is resistance. Any of the 5
entry types can fire.
"""
from __future__ import annotations

import numpy as np

from live.strategy_api import Signal, StrategyMeta
from live.strategies._sr_common import done, atr
from live.strategies._sr_entries import classify, proximity_pct

META = StrategyMeta(
    key="SR_ORDERBLOCK_4H", name="4h Order Block S/R",
    tier=2, weight=54, timeframe="4h",
    tp1_r=2.4, tp2_r=4.8, time_stop_min=960.0, default_enabled=True,
    description="bullish OB support / bearish OB resistance; all 5 entry types",
)


class SROrderBlock4h:
    META = META

    def evaluate_sr(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frames = (ctx or {}).get("frames") or {}
        df_4h = frames.get("4h")
        d = done(df_4h)
        if d is None or len(d) < 60:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        label = "OB"
        o = d["open"].to_numpy(float)
        h = d["high"].to_numpy(float)
        l = d["low"].to_numpy(float)
        c = d["close"].to_numpy(float)
        body = np.abs(c - o)
        rng = h - l + 1e-9
        # Strong move = body > 0.6 * range; OB is the candle just before it.
        strong = body > 0.6 * rng
        idxs = np.flatnonzero(strong[-60:])
        if idxs.size == 0:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        bi = int(len(d) - 60 + idxs[-1])  # index of most recent strong candle
        ob_i = bi - 1  # order block is the candle before the strong move
        if ob_i < 0:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        ob_bullish = c[ob_i] < o[ob_i]  # down candle before up move = bullish OB
        ob_top = max(o[ob_i], c[ob_i])
        ob_bot = min(o[ob_i], c[ob_i])
        atr_val = float(atr(d).to_numpy(float)[-1])
        atr_val = atr_val if np.isfinite(atr_val) and atr_val > 0 else 0.0
        if ob_bullish:
            supports = [ob_bot, ob_top]
            resistances = []
        else:
            supports = []
            resistances = [ob_bot, ob_top]
        res = classify(d, supports, resistances, atr_val)
        if res is None:
            prox = proximity_pct(float(d["close"].iloc[-1]),
                                   supports, resistances, atr_val)
            return Signal(False, prox, "short", "", 0.0, entry_type="")
        side, entry_type, strength = res
        return Signal(True, strength, side, label, 1.2, entry_type=entry_type)

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        return self.evaluate_sr(df_1m, df_5m, df_15m, ctx)

    def vectorize(self, df_1m, shared_cache=None):
        import numpy as np
        return {"trigger": np.zeros(len(df_1m), bool),
                "proximity": np.full(len(df_1m), -100.0)}
