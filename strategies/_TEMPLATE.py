"""Strategy plugin template.

Copy this file into ``strategies/`` and rename it. A plugin only returns a
signal and optional preferred exit geometry. It never sizes positions, changes
leverage, places orders, or manages live state; ``slot_engine.py`` owns all of
that.

The optional exit fields below are preferences, not execution instructions:
``tp1_r``/``tp2_r`` are reward multiples of the slot stop distance,
``be_r`` is the breakeven trigger, ``sl_atr_mult`` caps stop distance in ATR,
``trailing_start_r``/``trailing_distance_r`` enable a slot-owned trail, and
``time_stop_min`` is the maximum hold time.
"""
from __future__ import annotations

from live.strategy_api import (Signal, StrategyMeta, completed,
                               shared_vectors)

META = StrategyMeta(
    key="MY_STRATEGY",
    name="My Strategy",
    tier=3,
    weight=45,
    tp1_r=2.0,
    tp2_r=4.0,
    be_r=1.0,
    sl_atr_mult=3.0,
    trailing_start_r=0.0,
    trailing_distance_r=0.0,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    default_enabled=False,
    description="One-line description of the edge",
)


class MyStrategy:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        bars = completed(df_15m)
        close = bars["close"].to_numpy(float)
        # Replace with real signal logic.
        trigger = bool(close[-1] < close[-2])
        proximity = 50.0 if trigger else -25.0
        return Signal(trigger=trigger, proximity_pct=proximity)

    def vectorize(self, df_1m, shared_cache=None):
        # Replay hook. A real plugin should compute its own arrays here using
        # the same math as evaluate(). The template intentionally has none.
        raise NotImplementedError("implement vectorize() with replay-aligned arrays")
