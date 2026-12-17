"""Cache-backed plugin for Hilbert Cycle Turnaround.

The slot engine owns sizing, leverage, budgets, stops, targets, and dispatch.
This file only exposes the existing replay-aligned signal vectors.
"""
from __future__ import annotations

from live.strategy_api import StrategyMeta, Signal, shared_vectors

META = StrategyMeta(
    key="HILBERT_CREST",
    name="Hilbert Cycle Turnaround",
    tier=1,
    weight=82,
    timeframe="5m",
    tp1_r=1.8,
    tp2_r=3.2,
    time_stop_min=360.0,
    default_enabled=True,
    win_rate=63.6,
    max_dd=7.9,
    description='DSP Phase Crest (PF 2.42, DD -7.9%)',
)


class Plugin:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx):
        cache = ctx.get("feature_cache")
        if not cache:
            from sim.feature_cache import build_feature_cache
            cache = build_feature_cache(df_1m)
        idx = len(df_1m) - 1
        return Signal(bool(cache["triggers"][META.key][idx]),
                      float(cache["prox"][META.key][idx]))

    def vectorize(self, df_1m, shared_cache=None):
        return shared_vectors(META.key, df_1m, shared_cache)
