"""Fibonacci golden-pocket continuation, adapted as a short-only strategy.

TradingView research: Golden Ratio Fibonacci trend confirmation.
https://www.tradingview.com/script/buSJAz8o-Golden-Ratio-Fibonacci-Trend-Confirmation-Strategy/
https://www.tradingview.com/support/solutions/43000518158-fibonacci-retracement-drawing-tool/

The plugin waits for a confirmed pivot high followed by a confirmed pivot low,
then shorts a retracement into the 50-61.8% zone when RSI crosses back below 50
inside a bearish EMA structure. A move beyond the 78.6% invalidation does not
produce a signal.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import completed_buckets, ema, map_and_dedupe

META = StrategyMeta(
    key="TV_FIB_GOLDEN",
    name="Fibonacci Golden Pocket",
    tier=2,
    weight=68,
    timeframe="15m",
    tp1_r=2.0,
    tp2_r=3.8,
    be_r=1.0,
    sl_atr_mult=1.8,
    win_rate=50.0,
    max_dd=20.0,
    description="Bearish continuation rejects the 50-61.8% Fibonacci retracement",
)

PIVOT_WIDTH = 3
ZONE_LOW = 0.50
ZONE_HIGH = 0.65
INVALIDATION = 0.786


def _rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    delta = np.r_[np.nan, np.diff(close)]
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = pd.Series(gain).ewm(
        alpha=1.0 / period, adjust=False, min_periods=period).mean().to_numpy(float)
    avg_loss = pd.Series(loss).ewm(
        alpha=1.0 / period, adjust=False, min_periods=period).mean().to_numpy(float)
    rs = avg_gain / (avg_loss + 1e-9)
    return 100.0 - 100.0 / (1.0 + rs)


def _confirmed_pivots(high: np.ndarray, low: np.ndarray, width: int):
    n = len(high)
    pivot_high = np.full(n, -1, dtype=np.int64)
    pivot_low = np.full(n, -1, dtype=np.int64)
    last_high = -1
    last_low = -1
    for i in range(n):
        j = i - width
        if j >= width:
            window_high = high[j - width:j + width + 1]
            window_low = low[j - width:j + width + 1]
            if high[j] >= float(np.max(window_high)):
                last_high = j
            if low[j] <= float(np.min(window_low)):
                last_low = j
        pivot_high[i] = last_high
        pivot_low[i] = last_low
    return pivot_high, pivot_low


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    open_ = frame["open"].to_numpy(float)
    ema20 = ema(close, 20)
    ema50 = ema(close, 50)
    rsi = _rsi(close)
    prev_rsi = np.r_[np.nan, rsi[:-1]]

    pivot_high, pivot_low = _confirmed_pivots(high, low, PIVOT_WIDTH)
    n = len(close)
    retracement = np.full(n, np.nan)
    valid_leg = np.zeros(n, dtype=bool)
    for i in range(n):
        hi = int(pivot_high[i])
        lo = int(pivot_low[i])
        if hi < 0 or lo < 0 or hi >= lo:
            continue
        leg_range = high[hi] - low[lo]
        if leg_range <= 1e-9:
            continue
        valid_leg[i] = True
        retracement[i] = (close[i] - low[lo]) / leg_range

    warm = np.arange(n) >= max(PIVOT_WIDTH * 2 + 1, 50)
    bearish_trend = warm & (ema20 < ema50) & np.isfinite(ema50)
    in_zone = valid_leg & (retracement >= ZONE_LOW) & (retracement <= ZONE_HIGH)
    rsi_cross_down = (rsi < 50.0) & (prev_rsi >= 50.0)
    trigger = (in_zone & rsi_cross_down & bearish_trend & (close < open_)
               & (retracement <= INVALIDATION))
    proximity = np.where(
        trigger, 90.0,
        np.where(bearish_trend & in_zone,
                 np.clip(55.0 + (retracement - ZONE_LOW) * 100.0, -100.0, 80.0),
                 np.where(bearish_trend, -20.0, -100.0)),
    )
    trigger = map_and_dedupe(trigger, positions)
    return trigger, _map_values(proximity, positions), ts


def _map_values(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values, dtype=float)[safe]
    mapped[positions < 0] = -100.0
    return np.clip(np.nan_to_num(mapped, nan=-100.0, posinf=120.0, neginf=-100.0),
                   -100.0, 120.0)


class TvFibGolden:
    META = META

    def __init__(self):
        self._last_signal_ts = None

    def evaluate(self, df_1m, df_5m, df_15m, ctx):
        trigger, proximity, ts = _features(df_1m, self.META.timeframe)
        fired = bool(trigger[-1]) and int(ts[-1]) != self._last_signal_ts
        if fired:
            self._last_signal_ts = int(ts[-1])
        return Signal(fired, clip_proximity(float(proximity[-1])))

    def vectorize(self, df_1m, shared_cache=None):
        trigger, proximity, _ = _features(df_1m, self.META.timeframe)
        return {"trigger": trigger, "proximity": proximity}
