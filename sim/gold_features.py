"""Causal timeframe helpers for XAUUSD-inspired research strategies."""
from __future__ import annotations

from typing import Tuple

import numpy as np
import pandas as pd

try:
    from replay_market import TF_SECONDS
except ImportError:  # pragma: no cover
    from .replay_market import TF_SECONDS


def completed_buckets(df_1m: pd.DataFrame, timeframe: str
                      ) -> Tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """Return unique completed candles and their positions at each 1m decision.

    ``positions[i]`` identifies the newest bucket whose close is at or before
    the decision boundary after 1m bar ``i``. No bucket can become complete
    before its final 1m row, so this mapping is causal.
    """
    ts = df_1m["timestamp"].to_numpy(dtype=np.int64).copy()
    if len(ts) > 1 and ts[1] > 10_000_000_000:
        ts //= 1000
    seconds = int(TF_SECONDS[str(timeframe)])
    bucket = (ts // seconds) * seconds
    work = pd.DataFrame({
        "timestamp": bucket,
        "open": df_1m["open"].to_numpy(float),
        "high": df_1m["high"].to_numpy(float),
        "low": df_1m["low"].to_numpy(float),
        "close": df_1m["close"].to_numpy(float),
        "volume": df_1m["volume"].to_numpy(float),
    })
    grouped = work.groupby("timestamp", sort=True)
    frame = pd.DataFrame({
        "open": grouped["open"].first(),
        "high": grouped["high"].max(),
        "low": grouped["low"].min(),
        "close": grouped["close"].last(),
        "volume": grouped["volume"].sum(),
    }).reset_index()
    starts = frame["timestamp"].to_numpy(np.int64)
    ends = starts + seconds
    deadline = ts + 60
    positions = np.searchsorted(ends, deadline, side="right") - 1
    return frame, positions, ts


def atr(frame: pd.DataFrame, period: int = 14) -> np.ndarray:
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    prev_close = np.r_[np.nan, close[:-1]]
    tr = np.nanmax(np.vstack([
        high - low,
        np.abs(high - prev_close),
        np.abs(low - prev_close),
    ]), axis=0)
    return pd.Series(tr).rolling(period).mean().to_numpy(float)


def map_and_dedupe(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    """Map per-bucket values to 1m rows, arming only on a new completed bucket."""
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values)[safe]
    mapped[positions < 0] = False
    if len(mapped):
        new_bucket = np.r_[True, positions[1:] != positions[:-1]]
        mapped &= new_bucket
    return mapped.astype(bool)


def previous_day_high(frame: pd.DataFrame) -> np.ndarray:
    days = frame["timestamp"].to_numpy(np.int64) // 86400
    daily_high = frame.groupby(days)["high"].max()
    prior = daily_high.shift(1)
    return prior.reindex(days).to_numpy(float)


def ema(values: np.ndarray, span: int) -> np.ndarray:
    return pd.Series(values).ewm(span=span, adjust=False).mean().to_numpy(float)


def align_completed(frame: pd.DataFrame, timeframe: str,
                    source: pd.DataFrame, source_timeframe: str,
                    column: str) -> np.ndarray:
    """Align source completed values to each target candle's close time."""
    target_end = (frame["timestamp"].to_numpy(np.int64) +
                  int(TF_SECONDS[str(timeframe)]))
    source_end = (source["timestamp"].to_numpy(np.int64) +
                  int(TF_SECONDS[str(source_timeframe)]))
    positions = np.searchsorted(source_end, target_end, side="right") - 1
    if len(source) == 0:
        return np.full(len(frame), np.nan)
    safe = np.clip(positions, 0, len(source) - 1)
    values = source[column].to_numpy(float)[safe]
    values[positions < 0] = np.nan
    return values
