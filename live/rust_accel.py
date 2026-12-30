"""Optional Rust acceleration for pure numeric market-feature kernels."""
from __future__ import annotations

from typing import Any

import numpy as np

try:
    import v14_core as _v14_core
except ImportError:
    _v14_core = None

_rust_market_features = getattr(_v14_core, "market_features", None)
_rust_kdj_peak_exhaustion = getattr(_v14_core, "kdj_peak_exhaustion", None)

RUST_ACTIVE = _rust_market_features is not None
RUST_KDJ_ACTIVE = _rust_kdj_peak_exhaustion is not None


def _contiguous(values: Any) -> np.ndarray:
    return np.ascontiguousarray(values, dtype=np.float64)


def _rolling_mean(values: np.ndarray, period: int) -> np.ndarray:
    output = np.full(values.shape[0], np.nan, dtype=np.float64)
    if period <= 0 or values.shape[0] < period:
        return output
    windows = np.lib.stride_tricks.sliding_window_view(values, period)
    valid = np.isfinite(windows).all(axis=1)
    means = windows.mean(axis=1)
    output[period - 1 :][valid] = means[valid]
    return output


def _python_market_features(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 14,
    multiplier: float = 3.0,
    ema_span: int = 20,
) -> tuple[float, float, float, float, float]:
    high = _contiguous(high)
    low = _contiguous(low)
    close = _contiguous(close)
    if high.shape != low.shape or high.shape != close.shape:
        raise ValueError("high, low, and close must have the same length")
    if close.size == 0:
        return 50.0, 1.0, 0.0, 0.0, 0.0

    tr = np.full(close.shape, np.nan, dtype=np.float64)
    if close.size >= 2:
        previous_close = close[:-1]
        tr[1:] = np.maximum(
            high[1:] - low[1:],
            np.maximum(np.abs(high[1:] - previous_close),
                       np.abs(low[1:] - previous_close)))
    atr = _rolling_mean(tr, period)

    delta = np.full(close.shape, np.nan, dtype=np.float64)
    delta[1:] = close[1:] - close[:-1]
    gains = np.where(np.isfinite(delta), np.maximum(delta, 0.0), np.nan)
    losses = np.where(np.isfinite(delta), np.maximum(-delta, 0.0), np.nan)
    average_gain = _rolling_mean(gains, period)
    average_loss = _rolling_mean(losses, period)
    rsi = np.full(close.shape, np.nan, dtype=np.float64)
    valid = (np.isfinite(average_gain) & np.isfinite(average_loss)
             & (average_loss != 0.0))
    rsi[valid] = 100.0 - 100.0 / (1.0 + average_gain[valid] / average_loss[valid])
    rsi_value = (float(rsi[-1]) if close.size > period and np.isfinite(rsi[-1])
                 else 50.0)

    basic_upper = (high + low) / 2.0 + multiplier * atr
    basic_lower = (high + low) / 2.0 - multiplier * atr
    final_upper = np.full(close.shape, np.nan, dtype=np.float64)
    final_lower = np.full(close.shape, np.nan, dtype=np.float64)
    direction = np.ones(close.shape, dtype=np.float64)
    for index in range(period, close.size):
        previous_upper = (final_upper[index - 1]
                          if np.isfinite(final_upper[index - 1])
                          else basic_upper[index - 1])
        previous_lower = (final_lower[index - 1]
                          if np.isfinite(final_lower[index - 1])
                          else basic_lower[index - 1])
        previous_close = close[index - 1]
        final_upper[index] = (basic_upper[index]
                              if basic_upper[index] < previous_upper
                              or previous_close > previous_upper
                              else previous_upper)
        final_lower[index] = (basic_lower[index]
                              if basic_lower[index] > previous_lower
                              or previous_close < previous_lower
                              else previous_lower)
        if direction[index - 1] == 1.0:
            direction[index] = -1.0 if close[index] < final_lower[index] else 1.0
        else:
            direction[index] = 1.0 if close[index] > final_upper[index] else -1.0
    st_direction = float(direction[-1]) if close.size > period else 1.0

    alpha = 2.0 / (ema_span + 1.0)
    ema = np.full(close.shape, np.nan, dtype=np.float64)
    ema[0] = close[0]
    for index in range(1, close.size):
        ema[index] = ema[index - 1] + alpha * (close[index] - ema[index - 1])
    ema_value = float(ema[-1]) if close.size >= ema_span else float(close[-1])

    plus_dm = np.zeros(close.shape, dtype=np.float64)
    minus_dm = np.zeros(close.shape, dtype=np.float64)
    if close.size >= 2:
        up = high[1:] - high[:-1]
        down = np.abs(low[1:] - low[:-1])
        plus_dm[1:] = np.where((up > down) & (up > 0.0), up, 0.0)
        minus_dm[1:] = np.where((down > up) & (down > 0.0), down, 0.0)
    tr_sum = _rolling_mean(tr, period) * period
    plus_sum = _rolling_mean(plus_dm, period) * period
    minus_sum = _rolling_mean(minus_dm, period) * period
    dx = np.full(close.shape, np.nan, dtype=np.float64)
    valid = (np.isfinite(tr_sum) & np.isfinite(plus_sum)
             & np.isfinite(minus_sum) & (tr_sum != 0.0))
    plus_di = np.full(close.shape, np.nan, dtype=np.float64)
    minus_di = np.full(close.shape, np.nan, dtype=np.float64)
    plus_di[valid] = 100.0 * plus_sum[valid] / tr_sum[valid]
    minus_di[valid] = 100.0 * minus_sum[valid] / tr_sum[valid]
    denominator = plus_di + minus_di
    dx_valid = np.isfinite(denominator) & (denominator != 0.0)
    dx[dx_valid] = 100.0 * np.abs(plus_di[dx_valid] - minus_di[dx_valid]) / denominator[dx_valid]
    adx = _rolling_mean(dx, period)
    adx_value = (float(adx[-1]) if close.size > period * 2
                 and np.isfinite(adx[-1]) else 0.0)
    atr_value = float(atr[-1]) if np.isfinite(atr[-1]) else 0.0
    return rsi_value, st_direction, ema_value, adx_value, atr_value


def market_features(
    high: Any,
    low: Any,
    close: Any,
    period: int = 14,
    multiplier: float = 3.0,
    ema_span: int = 20,
) -> tuple[float, float, float, float, float]:
    high_array = _contiguous(high)
    low_array = _contiguous(low)
    close_array = _contiguous(close)
    if _rust_market_features is not None:
        return _rust_market_features(
            high_array, low_array, close_array, period, multiplier, ema_span)
    return _python_market_features(
        high_array, low_array, close_array, period, multiplier, ema_span)


def _python_kdj_peak_exhaustion(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    lookback: int = 9,
    smooth: int = 3,
    overbought: float = 80.0,
    reset_level: float = 70.0,
    peak_band: float = 0.05,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    high = _contiguous(high)
    low = _contiguous(low)
    close = _contiguous(close)
    if high.shape != low.shape or high.shape != close.shape:
        raise ValueError("high, low, and close must have the same length")
    length = close.shape[0]
    j_values = np.full(length, np.nan, dtype=np.float64)
    triggers = np.zeros(length, dtype=np.float64)
    proximity = np.full(length, -100.0, dtype=np.float64)
    if length == 0 or lookback <= 0 or smooth <= 0:
        return j_values, triggers, proximity

    alpha = 1.0 / float(smooth)
    previous_k = np.nan
    previous_d = np.nan
    for index in range(length):
        if index + 1 < lookback:
            continue
        start = index + 1 - lookback
        window_high = high[start : index + 1]
        window_low = low[start : index + 1]
        if not (np.isfinite(window_high).all() and np.isfinite(window_low).all()
                and np.isfinite(close[index])):
            previous_k = np.nan
            previous_d = np.nan
            continue
        high_max = float(window_high.max())
        low_min = float(window_low.min())
        rsv = (float(close[index]) - low_min) / (high_max - low_min + 1.0e-9) * 100.0
        k_value = (previous_k + alpha * (rsv - previous_k)
                   if np.isfinite(previous_k) else rsv)
        d_value = (previous_d + alpha * (k_value - previous_d)
                   if np.isfinite(previous_d) else k_value)
        j_values[index] = 3.0 * k_value - 2.0 * d_value
        previous_k = k_value
        previous_d = d_value

    tolerance = max(0.0, float(peak_band))
    armed = True
    episode = False
    peak = np.nan
    for index in range(length):
        j_value = float(j_values[index])
        if not np.isfinite(j_value):
            continue
        if j_value < reset_level:
            episode = False
            peak = np.nan
            armed = True
        else:
            if j_value >= overbought:
                if episode:
                    peak = max(peak, j_value)
                else:
                    episode = True
                    peak = j_value
            elif episode:
                peak = max(peak, j_value)
            previous_j = float(j_values[index - 1]) if index > 0 else np.nan
            within_peak = episode and j_value >= peak * (1.0 - tolerance)
            below_peak = episode and j_value < peak
            if (armed and np.isfinite(previous_j)
                    and j_value < previous_j
                    and within_peak and below_peak):
                triggers[index] = 1.0
                armed = False
        if episode and np.isfinite(peak) and peak > 0.0:
            peak_ratio = np.clip(j_value / peak, 0.0, 1.0)
            if triggers[index] > 0.5:
                score = np.clip(100.0 * peak_ratio, 95.0, 100.0)
            else:
                score = 60.0 + 34.0 * peak_ratio
        else:
            score = 60.0 - (overbought - j_value) * 1.25
        proximity[index] = np.clip(score, -100.0, 120.0)
    return j_values, triggers, proximity


def kdj_peak_exhaustion(
    high: Any,
    low: Any,
    close: Any,
    lookback: int = 9,
    smooth: int = 3,
    overbought: float = 80.0,
    reset_level: float = 70.0,
    peak_band: float = 0.05,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    high_array = _contiguous(high)
    low_array = _contiguous(low)
    close_array = _contiguous(close)
    if _rust_kdj_peak_exhaustion is not None:
        j_values, triggers, proximity = _rust_kdj_peak_exhaustion(
            high_array,
            low_array,
            close_array,
            int(lookback),
            int(smooth),
            float(overbought),
            float(reset_level),
            float(peak_band),
        )
        return (
            np.asarray(j_values, dtype=np.float64),
            np.asarray(triggers, dtype=np.float64),
            np.asarray(proximity, dtype=np.float64),
        )
    return _python_kdj_peak_exhaustion(
        high_array,
        low_array,
        close_array,
        lookback=int(lookback),
        smooth=int(smooth),
        overbought=float(overbought),
        reset_level=float(reset_level),
        peak_band=float(peak_band),
    )
