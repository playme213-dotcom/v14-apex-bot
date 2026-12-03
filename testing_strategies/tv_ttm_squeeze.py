"""TTM Squeeze release, adapted as a short-only strategy.

TradingView research: TTM Squeeze and LazyBear's squeeze-release formulation.
https://school.stockcharts.com/doku.php?id=technical_indicators:ttm_squeeze
https://toslc.thinkorswim.com/center/reference/Tech-Indicators/studies-library/T-U/TTM-Squeeze

Squeeze is on when Bollinger(20, 2) sits inside Keltner(20, 1.5 ATR). A short
fires on the first completed release candle when regression momentum is below
zero and price is below the 20-bar mean.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import completed_buckets, map_and_dedupe

META = StrategyMeta(
    key="TV_TTM_SQUEEZE",
    name="TTM Squeeze Release",
    tier=2,
    weight=71,
    timeframe="15m",
    tp1_r=1.9,
    tp2_r=3.5,
    be_r=1.0,
    sl_atr_mult=1.5,
    win_rate=50.0,
    max_dd=20.0,
    description="Completed squeeze release with negative regression momentum",
)

BB_PERIOD = 20
BB_MULT = 2.0
KC_MULT = 1.5
MOMENTUM_PERIOD = 20


def _rolling_slope(values: np.ndarray, window: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan)
    if n < window:
        return out
    x = np.arange(window, dtype=float) - (window - 1) / 2.0
    denominator = float(np.dot(x, x))
    for i in range(window - 1, n):
        y = values[i - window + 1:i + 1]
        out[i] = float(np.dot(x, y - y.mean()) / denominator)
    return out


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)

    basis = pd.Series(close).rolling(BB_PERIOD).mean().to_numpy(float)
    std = pd.Series(close).rolling(BB_PERIOD).std(ddof=0).to_numpy(float)
    bb_upper = basis + BB_MULT * std
    bb_lower = basis - BB_MULT * std
    prev_close = np.r_[np.nan, close[:-1]]
    tr = np.nanmax(np.vstack([
        high - low,
        np.abs(high - prev_close),
        np.abs(low - prev_close),
    ]), axis=0)
    atr = pd.Series(tr).rolling(BB_PERIOD).mean().to_numpy(float)
    kc_upper = basis + KC_MULT * atr
    kc_lower = basis - KC_MULT * atr
    squeezed = (bb_upper < kc_upper) & (bb_lower > kc_lower)
    release = np.r_[False, squeezed[:-1]] & ~squeezed

    donchian_mid = (
        pd.Series(high).rolling(BB_PERIOD).max().to_numpy(float)
        + pd.Series(low).rolling(BB_PERIOD).min().to_numpy(float)
    ) / 2.0
    momentum = close - (donchian_mid + basis) / 2.0
    histogram = _rolling_slope(momentum, MOMENTUM_PERIOD)
    trigger = release & (histogram < 0.0) & (close < basis)
    proximity = np.where(
        trigger, 90.0,
        np.where(histogram < 0.0,
                 np.clip(45.0 + 45.0 * -histogram / (atr + 1e-9), -100.0, 85.0),
                 np.clip(35.0 - 35.0 * histogram / (atr + 1e-9), -100.0, 80.0)),
    )
    trigger = map_and_dedupe(trigger, positions)
    return trigger, _map_values(proximity, positions), ts


def _map_values(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values, dtype=float)[safe]
    mapped[positions < 0] = -100.0
    return np.clip(np.nan_to_num(mapped, nan=-100.0, posinf=120.0, neginf=-100.0),
                   -100.0, 120.0)


class TvTtmSqueeze:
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
