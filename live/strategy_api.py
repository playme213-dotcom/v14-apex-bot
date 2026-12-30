"""Narrow contract between signal plugins and the slot engine.

Ownership is strict and non-overlapping:

Strategies own
    * ``key`` / ``name`` / ``tier`` / ``weight`` (identity and routing),
    * ``timeframe`` (the candle the signal arms on) and ``confirm_timeframes``
      (extra completed-candle confirmations read inside the plugin),
    * ``tp1_r`` and ``tp2_r`` (the only reward geometry a strategy dictates),
    * ``time_stop_min`` (how long the setup may stay open without reaching TP1),
    * signal generation (``evaluate`` / ``vectorize``).

The slot engine owns everything else: stop-loss placement, breakeven, trailing
stops, entry filters, slot budgets, leverage and the long overlay. Strategies
therefore have no ``be_r`` / ``trailing_*`` / ``sl_atr_mult`` fields.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class StrategyMeta:
    key: str
    name: str
    tier: int
    weight: int
    timeframe: str = "5m"
    confirm_timeframes: tuple[str, ...] = field(default_factory=tuple)
    tp1_r: float = 1.6
    tp2_r: float = 3.2
    time_stop_min: float = 360.0
    win_rate: float = 50.0
    max_dd: float = 20.0
    default_enabled: bool = False
    description: str = ""


@dataclass(frozen=True)
class Signal:
    trigger: bool
    proximity_pct: float
    side: str = "short"
    # Optional metadata used by the v14.10 Governor. ``sr_level`` names the
    # support/resistance cell (R2, S1, ...) the setup fired into; ``desirability``
    # scales conviction (0.0 drops the signal, 1.0 is neutral, >1 favours it).
    sr_level: str = ""
    desirability: float = 1.0
    # Entry classification used by the Governor to isolate same-signal-type
    # data per timeframe. One of: BOUNCE | BREAKOUT | RETEST | FAKEOUT | SWEEP
    entry_type: str = ""


class Strategy(Protocol):
    META: StrategyMeta

    def evaluate(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame,
                 df_15m: pd.DataFrame, ctx: Mapping[str, Any]) -> Signal:
        ...

    def vectorize(self, df_1m: pd.DataFrame,
                  shared_cache: Mapping[str, Any] | None = None) -> Mapping[str, np.ndarray]:
        ...


def completed(df: pd.DataFrame) -> pd.DataFrame:
    """Drop the still-forming last candle before strategy calculations."""
    if len(df) < 2:
        raise ValueError("at least two candles are required")
    return df.iloc[:-1]


def require_columns(df: pd.DataFrame, names: Sequence[str]) -> None:
    missing = [n for n in names if n not in df.columns]
    if missing:
        raise ValueError(f"missing OHLCV columns: {missing}")


def clip_proximity(value: float) -> float:
    if value is None:
        return -100.0
    value = float(value)
    if not np.isfinite(value) or value == -100.0:
        return -100.0
    return float(np.clip(value, -99.0, 120.0))


def latest_short_proximity(values: np.ndarray) -> float:
    if len(values) == 0 or not np.isfinite(values[-1]):
        return -100.0
    return clip_proximity(float(values[-1]))


def shared_vectors(key: str, df_1m: pd.DataFrame,
                   shared_cache: Mapping[str, Any] | None):
    """Return cached trigger/proximity arrays, building the cache at most once.

    The replay passes a full feature cache through ``shared_cache``. Live or
    ad-hoc callers can omit it; in that case a local cache is built for this
    plugin only.
    """
    cache = shared_cache.get("_plugin_cache") if shared_cache else None
    if not cache or "triggers" not in cache or "prox" not in cache:
        from sim.feature_cache import build_feature_cache
        cache = build_feature_cache(df_1m)
    if key not in cache["triggers"] or key not in cache["prox"]:
        raise KeyError(f"shared cache has no vectors for {key}")
    return {"trigger": cache["triggers"][key], "proximity": cache["prox"][key]}
