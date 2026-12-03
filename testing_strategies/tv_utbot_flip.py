"""UT Bot ATR trailing-stop flip, adapted as a short-only strategy.

TradingView research: UT Bot v2 by QuantNomad.
https://docs.quantnomad.com/free-indicators/ut-bot-v2/introduction

The plugin keeps the canonical causal stop recurrence and emits one short
signal when a completed entry-timeframe candle flips the UT Bot trend down.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import completed_buckets, map_and_dedupe

META = StrategyMeta(
    key="TV_UTBOT_FLIP",
    name="UT Bot ATR Flip",
    tier=2,
    weight=69,
    timeframe="30m",
    tp1_r=1.8,
    tp2_r=3.4,
    be_r=1.0,
    sl_atr_mult=1.5,
    win_rate=50.0,
    max_dd=20.0,
    description="Completed UT Bot ATR trend flips bearish",
)

ATR_PERIOD = 10
KEY_VALUE = 3.0


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    prev_close = np.r_[np.nan, close[:-1]]
    tr = np.nanmax(np.vstack([
        high - low,
        np.abs(high - prev_close),
        np.abs(low - prev_close),
    ]), axis=0)
    atr = pd.Series(tr).ewm(
        alpha=1.0 / ATR_PERIOD, adjust=False, min_periods=ATR_PERIOD
    ).mean().to_numpy(float)

    n = len(close)
    stop = np.full(n, np.nan)
    trend = np.zeros(n, dtype=np.int8)
    for i in range(1, n):
        if not np.isfinite(atr[i]):
            trend[i] = trend[i - 1]
            continue
        if not np.isfinite(stop[i - 1]):
            bullish = close[i] >= close[i - 1]
            stop[i] = close[i] - KEY_VALUE * atr[i] if bullish else close[i] + KEY_VALUE * atr[i]
            trend[i] = 1 if bullish else -1
            continue
        previous = stop[i - 1]
        if close[i] > previous and close[i - 1] > previous:
            stop[i] = max(previous, close[i] - KEY_VALUE * atr[i])
        elif close[i] < previous and close[i - 1] < previous:
            stop[i] = min(previous, close[i] + KEY_VALUE * atr[i])
        elif close[i] > previous:
            stop[i] = close[i] - KEY_VALUE * atr[i]
        else:
            stop[i] = close[i] + KEY_VALUE * atr[i]

        if close[i] > stop[i] and close[i - 1] > stop[i]:
            trend[i] = 1
        elif close[i] < stop[i] and close[i - 1] < stop[i]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]

    bear_flip = (trend == -1) & (np.r_[1, trend[:-1]] == 1)
    distance = (close - stop) / (atr + 1e-9)
    proximity = np.where(
        bear_flip, 90.0,
        np.where(trend == -1, np.clip(-distance * 20.0, -100.0, 80.0), -100.0),
    )
    trigger = map_and_dedupe(bear_flip, positions)
    return trigger, _map_values(proximity, positions), ts


def _map_values(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values, dtype=float)[safe]
    mapped[positions < 0] = -100.0
    return np.clip(np.nan_to_num(mapped, nan=-100.0, posinf=120.0, neginf=-100.0),
                   -100.0, 120.0)


class TvUtBotFlip:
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
