"""VCP contraction breakdown and failed breakout, adapted as a short strategy.

TradingView research: Qullamaggie breakout structure, Volatility Contraction
Pattern scanner, and Minervini VCP.
https://www.tradingview.com/script/BsdmGtMB-Quallamaggie-Breakout-with-Structural-Trend/
https://www.tradingview.com/script/tLLz0piZ-Volatility-Contraction-Pattern-AGPro-Series/
https://www.tradingview.com/script/XKX8RJNc-VCP-Scanner-Minervini-Method/

The short-side adaptation accepts either a breakdown below the contraction low
or a failed breakout above the prior 20-bar high. Volume expansion and a
bearish short-term structure are required.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity
from sim.gold_features import completed_buckets, ema, map_and_dedupe

META = StrategyMeta(
    key="TV_VCP_BREAK",
    name="VCP Breakout Failure",
    tier=2,
    weight=67,
    timeframe="4h",
    tp1_r=1.9,
    tp2_r=3.6,
    be_r=1.0,
    sl_atr_mult=1.6,
    win_rate=50.0,
    max_dd=20.0,
    description="Volatility contraction fails at the range high or breaks the contraction low",
)

SHORT_RANGE = 10
LONG_RANGE = 30
BREAKOUT_RANGE = 20
CONTRACTION_RATIO = 0.60
VOLUME_MULT = 1.20


def _features(df_1m: pd.DataFrame, timeframe: str):
    frame, positions, ts = completed_buckets(df_1m, timeframe)
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    volume = frame["volume"].to_numpy(float)

    range_short = (
        pd.Series(high).rolling(SHORT_RANGE).max().to_numpy(float)
        - pd.Series(low).rolling(SHORT_RANGE).min().to_numpy(float)
    )
    range_long = (
        pd.Series(high).rolling(LONG_RANGE).max().to_numpy(float)
        - pd.Series(low).rolling(LONG_RANGE).min().to_numpy(float)
    )
    contracted = range_short < CONTRACTION_RATIO * range_long
    prior_high = pd.Series(high).rolling(BREAKOUT_RANGE).max().shift(1).to_numpy(float)
    prior_low = pd.Series(low).rolling(SHORT_RANGE).min().shift(1).to_numpy(float)
    failed_breakout = (high > prior_high) & (close < prior_high)
    breakdown = close < prior_low
    volume_mean = pd.Series(volume).rolling(20).mean().shift(1).to_numpy(float)
    volume_ok = volume >= VOLUME_MULT * volume_mean
    bearish_structure = (close < ema(close, 20)) & (ema(close, 20) < ema(close, 50))

    trigger = (contracted & volume_ok & bearish_structure
               & (failed_breakout | breakdown))
    contraction_progress = np.where(
        np.isfinite(range_long) & (range_long > 1e-9),
        np.clip((1.0 - range_short / range_long) * 100.0, -100.0, 80.0), -100.0)
    proximity = np.where(trigger, 88.0, contraction_progress)
    trigger = map_and_dedupe(trigger, positions)
    return trigger, _map_values(proximity, positions), ts


def _map_values(values: np.ndarray, positions: np.ndarray) -> np.ndarray:
    safe = np.maximum(positions, 0)
    mapped = np.asarray(values, dtype=float)[safe]
    mapped[positions < 0] = -100.0
    return np.clip(np.nan_to_num(mapped, nan=-100.0, posinf=120.0, neginf=-100.0),
                   -100.0, 120.0)


class TvVcpBreak:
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
