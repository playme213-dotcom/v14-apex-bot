"""Shared helpers for the v14.10 S/R strategy family.

Every strategy owns exactly one timeframe and reads that timeframe's support
and resistance ladder from the engine context (``ctx["tf_sr"]``). Each strategy
can fire both long and short entries; the side is decided by the S/R conditions
(which level is being tested, which wick/body forms) while the timeframe stays
fixed per strategy.
"""
from __future__ import annotations

import os
import numpy as np
import pandas as pd

SR_MAX_LOOKBACK_BARS = int(os.getenv("SR_MAX_LOOKBACK_BARS", "600"))

def done(df: pd.DataFrame) -> pd.DataFrame:
    """Return only completed candles (drop the still-forming last bar).

    Strategies only need a bounded lookback (Boll 20, Donchian 20, EMA 50,
    order-block 60, swing 30, S/R 180). Copying the growing cumulative frame
    on every 1m replay bar made later 90-day chunks quadratic in runtime, so
    we hand each strategy only the trailing window it can use. Indicators are
    local/short-window, so results match full-history after a short warmup.
    """
    if df is None or len(df) < 3:
        return df
    end = len(df) - 1          # drop the still-forming last bar
    start = max(0, end - SR_MAX_LOOKBACK_BARS)
    return df.iloc[start:end]


def ema(values: pd.Series, span: int) -> pd.Series:
    return values.ewm(span=span, adjust=False).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0).rolling(period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(period).mean()
    rs = gain / (loss + 1e-9)
    return 100.0 - 100.0 / (1.0 + rs)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def tf_sr(ctx) -> dict:
    """Return the S/R map for ``ctx['_tf']`` (the calling strategy's TF)."""
    table = (ctx or {}).get("tf_sr") or {}
    return table.get(ctx.get("_tf", ""), {}) if isinstance(ctx, dict) else {}


def sr_level(ctx) -> str:
    return str(tf_sr(ctx).get("sr_level") or "")


def sr_levels(ctx):
    data = tf_sr(ctx)
    return list(data.get("sr_resistances") or ()), list(data.get("sr_supports") or ())


def near_level(price: float, level: float, atr_value: float,
               tolerance: float = 0.5) -> float:
    """Distance from ``price`` to ``level`` in ATR units (0 = at the level)."""
    if not level or atr_value <= 0:
        return 99.0
    return abs(float(price) - float(level)) / float(atr_value)


def clamp_level_quality(label: str) -> float:
    """Desirability weight for a level label (R2/S2 carry the learned edge)."""
    return {"R2": 1.35, "S2": 1.2, "R1": 0.9, "S1": 1.0,
            "R3": 0.8, "S3": 0.8}.get(label, 1.0)
