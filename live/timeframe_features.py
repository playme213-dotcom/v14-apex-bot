"""Causal multi-timeframe helpers shared by live strategy plugins."""
from __future__ import annotations

from typing import Tuple

import numpy as np
import pandas as pd

from live.rust_accel import kdj_peak_exhaustion


TF_SECONDS = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "12h": 43200,
    "1d": 86400,
}


def completed_buckets(df_1m: pd.DataFrame, timeframe: str
                      ) -> Tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """Return buckets and each 1m row's newest completed bucket position."""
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
    positions = np.searchsorted(ends, ts + 60, side="right") - 1
    return frame, positions, ts


def map_and_dedupe(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    """Map bucket values to 1m rows, arming only on a new completed bucket."""
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values)[safe]
    mapped[positions < 0] = False
    if len(mapped):
        new_bucket = np.r_[True, positions[1:] != positions[:-1]]
        mapped &= new_bucket
    return mapped.astype(bool)


def align_completed(frame: pd.DataFrame, timeframe: str,
                    source: pd.DataFrame, source_timeframe: str,
                    column: str) -> np.ndarray:
    """Align completed source values to each target candle's close time."""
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


def traffic_kdj_context(frame: pd.DataFrame | None,
                        *, completed_only: bool = True,
                        lookback: int = 9,
                        smooth: int = 3,
                        overbought: float = 80.0,
                        oversold: float = 20.0,
                        exhaustion_level: float = 30.0,
                        reset_level: float = 70.0,
                        peak_band: float = 0.05) -> dict:
    """Return a causal KDJ verdict for the traffic-light transition gate.

    The final OHLCV row is treated as the live/in-progress candle by default,
    so only closed candles can influence a light decision. KDJ is used only
    when a GREEN sequence degrades through WEAK BEAR: falling J in the upper
    half supports bearish continuation, while an oversold/rebounding J marks
    bear exhaustion and keeps the light RED.
    """
    empty = {
        "state": "NO_DATA",
        "has_data": False,
        "j": float("nan"),
        "prev_j": float("nan"),
        "slope": 0.0,
        "trigger": False,
        "proximity": -100.0,
        "continuation": False,
        "exhaustion": False,
        "bars": 0,
    }
    if frame is None or not isinstance(frame, pd.DataFrame):
        return empty
    required = {"high", "low", "close"}
    if not required.issubset(frame.columns):
        return empty
    work = frame
    if completed_only and len(work) > 1:
        work = work.iloc[:-1]
    if len(work) < max(int(lookback), 3):
        empty["bars"] = int(len(work))
        return empty

    high = work["high"].to_numpy(float)
    low = work["low"].to_numpy(float)
    close = work["close"].to_numpy(float)
    j_values, triggers, proximity = kdj_peak_exhaustion(
        high, low, close,
        lookback=int(lookback), smooth=int(smooth),
        overbought=float(overbought), reset_level=float(reset_level),
        peak_band=float(peak_band),
    )
    finite = np.flatnonzero(np.isfinite(j_values))
    if len(finite) == 0:
        empty["bars"] = int(len(work))
        return empty
    last_index = int(finite[-1])
    current = float(j_values[last_index])
    prev_index = int(finite[-2]) if len(finite) > 1 else -1
    previous = float(j_values[prev_index]) if prev_index >= 0 else current
    slope = current - previous
    trigger = bool(float(triggers[last_index]) > 0.5)
    prox = float(proximity[last_index])
    if not np.isfinite(prox):
        prox = -100.0

    oversold_now = current <= float(oversold)
    rolling_over = bool(
        trigger
        or (previous >= float(overbought) and current < previous
            and current >= float(overbought) * (1.0 - float(peak_band)))
    )
    low_rebound = bool(
        previous <= float(oversold) and current > previous
        or (current <= float(exhaustion_level) and slope > 0.5)
    )
    bear_exhaustion = bool(oversold_now or low_rebound)
    bear_continuation = bool(
        not bear_exhaustion
        and (rolling_over or (current >= 50.0 and slope < -0.25))
    )
    if bear_exhaustion:
        state = "BEAR_EXHAUSTION"
    elif rolling_over:
        state = "PEAK_ROLLOVER"
    elif bear_continuation:
        state = "BEAR_CONTINUATION"
    elif current >= float(overbought) and slope >= 0.0:
        state = "BULL_PRESSURE"
    else:
        state = "NEUTRAL"
    return {
        "state": state,
        "has_data": True,
        "j": current,
        "prev_j": previous,
        "slope": slope,
        "trigger": trigger,
        "proximity": prox,
        "continuation": bear_continuation,
        "exhaustion": bear_exhaustion,
        "bars": int(len(work)),
    }
