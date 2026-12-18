"""KDJ peak-exhaustion SHORT strategy plugin."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from live.rust_accel import RUST_KDJ_ACTIVE, kdj_peak_exhaustion
from live.timeframe_features import (
    align_completed,
    completed_buckets,
    map_and_dedupe,
)


META = StrategyMeta(
    key="KDJ_PEAK_EXHAUSTION",
    name="KDJ Peak Exhaustion",
    tier=1,
    weight=78,
    timeframe="30m",
    confirm_timeframes=("4h",),
    tp1_r=1.8,
    tp2_r=3.2,
    time_stop_min=360.0,
    default_enabled=False,
    description="Short a 30m KDJ overbought roll-over inside a bearish 4h trend",
)

KDJ_PERIOD = 9
KDJ_ALPHA = 1.0 / 3.0
OVERBOUGHT = 80.0
RESET_LEVEL = 70.0
PEAK_BAND = 0.95
EMA_FAST = 20
EMA_SLOW = 50
RSI_PERIOD = 14
RSI_FLOOR = 60.0
ATR_PERIOD = 14
CHASE_LOOKBACK = 20
MAX_CHASE_ATR = 1.8


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    return pd.Series(values, dtype=float).ewm(span=span, adjust=False).mean().to_numpy(float)


def _kdj(frame: pd.DataFrame) -> np.ndarray:
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    low9 = pd.Series(low).rolling(KDJ_PERIOD).min().to_numpy(float)
    high9 = pd.Series(high).rolling(KDJ_PERIOD).max().to_numpy(float)
    rsv = (close - low9) / (high9 - low9 + 1e-9) * 100.0
    k = pd.Series(rsv).ewm(alpha=KDJ_ALPHA, adjust=False).mean().to_numpy(float)
    d = pd.Series(k).ewm(alpha=KDJ_ALPHA, adjust=False).mean().to_numpy(float)
    return 3.0 * k - 2.0 * d


def _rsi(close: np.ndarray, period: int = RSI_PERIOD) -> np.ndarray:
    delta = pd.Series(close, dtype=float).diff()
    gain = delta.clip(lower=0.0).rolling(period, min_periods=period).mean()
    loss = (-delta).clip(lower=0.0).rolling(period, min_periods=period).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi = rsi.mask((loss == 0.0) & (gain > 0.0), 100.0)
    rsi = rsi.mask((loss == 0.0) & (gain == 0.0), 50.0)
    return rsi.to_numpy(float)


def _atr(frame: pd.DataFrame, period: int = ATR_PERIOD) -> np.ndarray:
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    prev_close = np.r_[np.nan, close[:-1]]
    tr = np.nanmax(np.vstack([
        high - low,
        np.abs(high - prev_close),
        np.abs(low - prev_close),
    ]), axis=0)
    return pd.Series(tr).rolling(period, min_periods=period).mean().to_numpy(float)


def _entry_ready(frame: pd.DataFrame) -> np.ndarray:
    """Require RSI above 60 and reject entries that already chased the drop."""
    close = frame["close"].to_numpy(float)
    high = frame["high"].to_numpy(float)
    rsi = _rsi(close)
    atr = _atr(frame)
    recent_high = (pd.Series(high)
                   .rolling(CHASE_LOOKBACK, min_periods=CHASE_LOOKBACK)
                   .max().to_numpy(float))
    with np.errstate(divide="ignore", invalid="ignore"):
        chase_atr = (recent_high - close) / atr
    return (np.isfinite(rsi) & (rsi > RSI_FLOOR)
            & np.isfinite(atr) & (atr > 0.0)
            & np.isfinite(chase_atr) & (chase_atr <= MAX_CHASE_ATR))


def _episode_features(j_values: np.ndarray,
                      bearish_context: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    values = np.asarray(j_values, dtype=float)
    bearish = np.asarray(bearish_context, dtype=bool)
    n = len(values)
    triggers = np.zeros(n, dtype=bool)
    proximity = np.full(n, -100.0, dtype=float)

    armed = True
    episode = False
    peak = np.nan

    for index in range(n):
        current = values[index]
        if not np.isfinite(current):
            continue

        if current < RESET_LEVEL:
            episode = False
            peak = np.nan
            armed = True
        else:
            if current >= OVERBOUGHT:
                if episode:
                    peak = max(peak, current)
                else:
                    episode = True
                    peak = current
            elif episode:
                peak = max(peak, current)

            previous = values[index - 1] if index > 0 else np.nan
            turns_down = np.isfinite(previous) and current < previous
            within_peak_band = episode and current >= peak * PEAK_BAND
            below_peak = episode and current < peak
            if (armed and turns_down and below_peak and within_peak_band
                    and bearish[index]):
                triggers[index] = True
                armed = False

        if episode and np.isfinite(peak) and peak > 0.0:
            peak_ratio = np.clip(current / peak, 0.0, 1.0)
            if triggers[index]:
                score = np.clip(100.0 * peak_ratio, 95.0, 100.0)
            else:
                score = 60.0 + 34.0 * peak_ratio
        else:
            score = 60.0 - (OVERBOUGHT - current) * 1.25
        proximity[index] = np.clip(score, -100.0, 120.0)

    return triggers, proximity


def _features(frame_30m: pd.DataFrame,
              frame_4h: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    if len(frame_4h) == 0:
        return np.zeros(len(frame_30m), dtype=bool), np.full(len(frame_30m), -100.0)

    close_4h = frame_4h["close"].to_numpy(float)
    ema20_4h = _ema(close_4h, EMA_FAST)
    ema50_4h = _ema(close_4h, EMA_SLOW)
    context_frame = frame_4h[["timestamp"]].copy()
    context_frame["_ema20"] = ema20_4h
    context_frame["_ema50"] = ema50_4h

    aligned_ema20 = align_completed(
        frame_30m, META.timeframe, context_frame, "4h", "_ema20")
    aligned_ema50 = align_completed(
        frame_30m, META.timeframe, context_frame, "4h", "_ema50")
    context_ready = np.isfinite(aligned_ema20) & np.isfinite(aligned_ema50)
    bearish_context = context_ready & (aligned_ema20 < aligned_ema50)

    if RUST_KDJ_ACTIVE:
        kdj_j, _raw_triggers, _rust_proximity = kdj_peak_exhaustion(
            frame_30m["high"].to_numpy(float),
            frame_30m["low"].to_numpy(float),
            frame_30m["close"].to_numpy(float),
            lookback=KDJ_PERIOD,
            smooth=3,
            overbought=OVERBOUGHT,
            reset_level=RESET_LEVEL,
            peak_band=1.0 - PEAK_BAND,
        )
        kdj_j = np.asarray(kdj_j, dtype=float)
    else:
        kdj_j = _kdj(frame_30m)
    raw_triggers, proximity = _episode_features(kdj_j, bearish_context)
    entry_ready = _entry_ready(frame_30m) if len(frame_30m) else np.zeros(0, dtype=bool)
    triggers = raw_triggers & entry_ready
    proximity = np.asarray(proximity, dtype=float).copy()
    proximity[raw_triggers & ~entry_ready] = np.minimum(
        proximity[raw_triggers & ~entry_ready], 55.0)
    triggers &= context_ready
    proximity[~context_ready] = -100.0
    proximity = np.nan_to_num(proximity, nan=-100.0, posinf=120.0, neginf=-100.0)
    proximity = np.clip(proximity, -100.0, 120.0)
    return triggers, proximity


class KDJPeakExhaustion:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        vectors = self.vectorize(df_1m)
        triggered = bool(vectors["trigger"][-1]) if len(df_1m) else False
        value = float(vectors["proximity"][-1]) if len(df_1m) else -100.0
        return Signal(trigger=triggered, proximity_pct=clip_proximity(value))

    def vectorize(self, df_1m, shared_cache=None):
        row_count = len(df_1m)
        if row_count == 0:
            return {
                "trigger": np.zeros(0, dtype=bool),
                "proximity": np.full(0, -100.0, dtype=float),
            }

        frame_30m, positions, _timestamps = completed_buckets(df_1m, META.timeframe)
        frame_4h, _context_positions, _context_timestamps = completed_buckets(df_1m, "4h")
        trigger_buckets, proximity_buckets = _features(frame_30m, frame_4h)
        trigger = map_and_dedupe(trigger_buckets, positions)

        safe_positions = np.maximum(positions, 0)
        proximity = np.asarray(proximity_buckets, dtype=float)[safe_positions]
        proximity[positions < 0] = -100.0
        proximity = np.nan_to_num(proximity, nan=-100.0, posinf=120.0, neginf=-100.0)
        proximity = np.clip(proximity, -100.0, 120.0)
        return {"trigger": trigger, "proximity": proximity}
