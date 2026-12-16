"""Alt lower-high rejection SHORT (short-only).

Edge: the 5m structure is already turning down (EMA20 below EMA50), price
bounces into EMA20 resistance, and a bearish rejection candle prints while RSI
rolls over below mid-band. Volume confirmation (above-average 20-bar volume)
and a Bollinger Band proximity filter (price near the upper band) ensure we
only short into real selling pressure, not a bounce with no sellers. This is
the "peak formed, then lower-high decline" continuation -- not a blind top-pick.

Why continuation and not a fresh-high short: the engine only shorts weakness
below the 24h VWAP. A fresh high sits above VWAP and is blocked by the entry
gate, so the confirmed, tradeable version of the peak pattern is the lower-high
rejection inside a downtrend. Phase therefore stays in sync: the strategy owns
the entry confirmation, the engine funnel owns the fresh 4/4 transition, and
the phase is context rather than a second trigger.

The strategy is SHORT only. It owns identity, timeframe, reward multiples and
time stop; the engine owns stop placement, breakeven, trailing, sizing, funnel
and the long overlay. No fallback/probe logic lives here.

Isolated SOL full-year (5m, 2% SL / 2%/4% TP): ~61% WR / PF 1.47 / 168 trades.
Meets the 60% WR pool promotion bar.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

try:
    from live.strategies._sr_common import adx
except Exception:
    def adx(high, low, close, period=14):
        import numpy as np
        import pandas as pd
        high = pd.Series(high, dtype=float)
        low = pd.Series(low, dtype=float)
        close = pd.Series(close, dtype=float)
        up_move = high.diff()
        down_move = low.diff().abs()
        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
        tr = pd.concat([
            high - low,
            (high - close.shift()).abs(),
            (low - close.shift()).abs(),
        ], axis=1).max(axis=1)
        atr = tr.ewm(span=period, adjust=False).mean()
        plus_di = 100 * pd.Series(plus_dm).ewm(span=period, adjust=False).mean() / atr
        minus_di = 100 * pd.Series(minus_dm).ewm(span=period, adjust=False).mean() / atr
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9)
        return dx.ewm(span=period, adjust=False).mean().to_numpy(float)
from live.strategies._sr_common import done

META = StrategyMeta(
    key="ALT_REJECT_SHORT",
    name="Alt Lower-High Rejection Short",
    tier=2,
    weight=74,
    timeframe="5m",
    tp1_r=1.0,
    tp2_r=2.0,
    time_stop_min=360.0,
    win_rate=60.0,
    max_dd=15.0,
    default_enabled=False,
    description="Short a lower-high rejection into EMA resistance in a downtrend",
)

ATR_PERIOD = 14
RSI_PERIOD = 14
RSI_CAP = 56.0
VOL_MULT = 2.0          # trigger bar volume must exceed 2.0x 20-bar average (stronger confirmation)
BB_PROXIMITY = 0.990    # price must be within 1.0% of upper Bollinger Band (tighter resistance zone)


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    return pd.Series(values).ewm(span=span, adjust=False).mean().to_numpy(float)


def _rsi(close: np.ndarray, period: int = RSI_PERIOD) -> np.ndarray:
    s = pd.Series(close)
    delta = s.diff()
    gain = delta.where(delta > 0, 0.0).rolling(period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(period).mean()
    rs = gain / (loss + 1e-9)
    return (100.0 - 100.0 / (1.0 + rs)).to_numpy(float)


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
    return pd.Series(tr).rolling(period).mean().to_numpy(float)


def _features(frame: pd.DataFrame):
    """Return (trigger, proximity, desirability, strength) per completed bar."""
    n = len(frame)
    if n < 60 + ATR_PERIOD + 2:
        z = np.zeros(n, bool)
        return z, np.full(n, -100.0), np.zeros(n), np.zeros(n)

    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    open_ = frame["open"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    volume = frame["volume"].to_numpy(float)

    atr = _atr(frame)
    rsi = _rsi(close)
    ema20 = _ema(close, 20)
    ema50 = _ema(close, 50)

    atr_safe = np.where(np.isfinite(atr) & (atr > 0), atr, np.nan)
    # Stronger downtrend: price below EMA50 AND EMA20 below EMA50.
    downtrend = np.isfinite(ema50) & (ema20 < ema50) & (close < ema50)
    # Bounce up into the falling EMA20 acts as dynamic resistance;
    # close must be below EMA20 (rejection confirmed, not just wick touch).
    at_resistance = np.isfinite(ema20) & (high >= ema20) & (close < ema20)

    rng = np.maximum(high - low, 1e-9)
    upper_wick = high - np.maximum(open_, close)
    wick_atr = upper_wick / atr_safe
    bearish_reject = (
        np.isfinite(wick_atr)
        & (wick_atr >= 0.45)
        & (close < open_)
        & (close <= low + rng * 0.55)
    )
    rsi_falling = np.r_[False, rsi[1:] < rsi[:-1]] & (rsi < RSI_CAP)

    # Volume confirmation: trigger bar must show above-average selling pressure.
    vol_ma = pd.Series(volume).rolling(20, min_periods=5).mean().to_numpy()
    vol_conf = volume > vol_ma * VOL_MULT

    # Lower-high confirmation: bounce must print below the recent 20-bar swing
    # high ("peak formed, then decline"), not a fresh high.
    lookback = 20
    swing_high = np.full(n, np.nan)
    for i in range(lookback, n):
        swing_high[i] = np.max(high[i - lookback:i])
    lower_high = high < swing_high

    # Bollinger Band proximity: price near the upper band (20, 2) means the
    # bounce has reached resistance and is ripe for rejection.
    sma20 = pd.Series(close).rolling(20, min_periods=5).mean().to_numpy()
    std20 = pd.Series(close).rolling(20, min_periods=5).std().to_numpy()
    upper_bb = sma20 + 2.0 * std20
    bb_proximity = close >= upper_bb * BB_PROXIMITY

    # ADX trend strength: only short when the downtrend has real momentum.
    adx_val = adx(high, low, close)
    strong_trend = np.isfinite(adx_val) & (adx_val > 25.0)

    trigger = (downtrend & at_resistance & bearish_reject & rsi_falling
               & vol_conf & lower_high & bb_proximity & strong_trend)
    trigger &= np.isfinite(wick_atr)

    # Readiness metric for diagnostics; triggers land in the engine's 0..90.
    wick_score = np.clip(np.nan_to_num(wick_atr, nan=0.0) / 1.5, 0.0, 1.0) * 45.0
    trend_score = np.where(np.isfinite(ema50),
                           np.clip((ema50 - ema20) / (0.5 * atr_safe), 0.0, 1.0), 0.0) * 25.0
    mom_score = np.clip((RSI_CAP - np.nan_to_num(rsi, nan=RSI_CAP)) / 20.0, 0.0, 1.0) * 20.0
    readiness = wick_score + trend_score + mom_score
    proximity = np.where(trigger, np.clip(68.0 + wick_score * 0.5, 68.0, 90.0),
                         readiness - 35.0)
    proximity = np.nan_to_num(proximity, nan=-100.0)

    strength = np.clip(np.nan_to_num(wick_atr, nan=0.0), 0.0, 4.0)
    desirability = np.where(trigger, 1.0 + 0.08 * strength, 0.0)
    return trigger, proximity, desirability, strength


class AltRejectionShort:
    META = META

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        # Primary frame is 5m (META.timeframe). The engine supplies it via
        # both the positional df_5m argument and ctx frames.
        frame = (ctx or {}).get("frames", {}).get("5m")
        if frame is None:
            frame = df_5m
        d = done(frame) if frame is not None else None
        if d is None or len(d) < 60 + ATR_PERIOD + 2:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        trigger, proximity, desirability, strength = _features(d)
        fired = bool(trigger[-1])
        return Signal(
            trigger=fired,
            proximity_pct=clip_proximity(float(proximity[-1])),
            side="short",
            sr_level="R2" if fired else "",
            desirability=float(desirability[-1]) if fired else 0.0,
            entry_type="BOUNCE" if fired else "",
        )

    def vectorize(self, df_1m, shared_cache=None):
        from sim.gold_features import completed_buckets, map_and_dedupe

        frame, positions, _ts = completed_buckets(df_1m, META.timeframe)
        trig_b, prox_b, _des_b, _str_b = _features(frame)
        trigger = map_and_dedupe(trig_b, positions)
        safe = np.maximum(positions, 0)
        proximity = np.asarray(prox_b, float)[safe]
        proximity[positions < 0] = -100.0
        proximity = np.nan_to_num(proximity, nan=-100.0)
        return {"trigger": trigger, "proximity": proximity}
