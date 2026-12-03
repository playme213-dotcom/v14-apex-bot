"""Strategy plugin template.

Copy this file into the strategy folder and rename it.

Ownership contract (non-overlapping):

* The strategy owns its identity, ``tier``/``weight``, the ``timeframe`` its
  signal arms on, optional ``confirm_timeframes`` it reads for verification,
  the reward multiples ``tp1_r`` / ``tp2_r``, and ``time_stop_min`` (how long the
  setup may stay open before TP1).
* The slot engine owns everything else: stop-loss placement, breakeven,
  trailing stops, entry filters, slot budgets, leverage, and the long overlay.

So a plugin never sets ``be_r``, trailing fields, ``sl_atr_mult``, position
size, or orders. Just return the short signal.
"""
from __future__ import annotations

from live.strategy_api import (Signal, StrategyMeta, completed,
                               shared_vectors)

META = StrategyMeta(
    key="MY_STRATEGY",
    name="My Strategy",
    tier=3,
    weight=45,
    timeframe="5m",             # candle that arms the signal
    confirm_timeframes=("4h",),  # optional extra completed-TF confirmations
    tp1_r=2.0,
    tp2_r=4.0,
    time_stop_min=360.0,
    win_rate=50.0,
    max_dd=20.0,
    default_enabled=False,
    description="One-line description of the edge",
)


class MyStrategy:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        bars = completed(df_5m)
        close = bars["close"].to_numpy(float)
        # Replace with real signal logic evaluated on the completed TF candle.
        trigger = bool(close[-1] < close[-2])
        proximity = 50.0 if trigger else -25.0
        return Signal(trigger=trigger, proximity_pct=proximity)

    def vectorize(self, df_1m, shared_cache=None):
        # Replay hook. A real plugin computes its own arrays here with the same
        # math as evaluate(). The template intentionally has none.
        raise NotImplementedError("implement vectorize() with replay-aligned arrays")
