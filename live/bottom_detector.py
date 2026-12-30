"""4h bottom-exhaustion scoring for the short-first book.

A bottom is a *cluster*: oversold RSI, the lower Bollinger band, proximity to
the 20-bar range low, a turning MACD histogram, a 4h high reclaim, a
Supertrend flip, and (live only) bid-side order-book absorption.

The score is advisory: it describes how much bottom evidence is on the tape,
not a promise that price cannot keep falling. The replay evidence for SOL 1y:
entries with score 40-64 were mildly better shorts than score <40; confirmed
clusters >=65 were not better than average, so the engine uses >=65 only to
hold new shorts.
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

SCORE_LIKELY = 65
SCORE_WATCH = 40


def rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    out = np.full(len(closes), np.nan)
    if len(closes) <= period:
        return out
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = gains[:period].mean()
    avg_loss = losses[:period].mean()
    for i in range(period, len(closes)):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        rs = avg_gain / avg_loss if avg_loss > 0 else np.inf
        out[i] = 100.0 - 100.0 / (1.0 + rs)
    return out


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray,
        period: int = 14) -> np.ndarray:
    prev = np.roll(close, 1)
    prev[0] = close[0]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))
    out = np.full(len(close), np.nan)
    if len(close) <= period:
        return out
    value = tr[:period].mean()
    out[period] = value
    for i in range(period + 1, len(close)):
        value = (value * (period - 1) + tr[i]) / period
        out[i] = value
    return out


def bollinger_pctb(closes: np.ndarray, period: int = 20,
                   mult: float = 2.0) -> np.ndarray:
    out = np.full(len(closes), np.nan)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1:i + 1]
        mid = window.mean()
        std = window.std(ddof=0)
        if std <= 0:
            continue
        lower = mid - mult * std
        upper = mid + mult * std
        out[i] = (closes[i] - lower) / max(upper - lower, 1e-9)
    return out


def macd_hist(closes: np.ndarray) -> np.ndarray:
    fast = pd.Series(closes).ewm(span=12, adjust=False).mean()
    slow = pd.Series(closes).ewm(span=26, adjust=False).mean()
    macd = fast - slow
    signal = macd.ewm(span=9, adjust=False).mean()
    return (macd - signal).to_numpy()


def supertrend_direction(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                          period: int = 10, mult: float = 3.0) -> np.ndarray:
    """1 = bullish, -1 = bearish; NaN during warmup."""
    atr_vals = atr(high, low, close, period)
    hl2 = (high + low) / 2.0
    n = len(close)
    direction = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    lower = np.full(n, np.nan)
    for i in range(period, n):
        if np.isnan(atr_vals[i]):
            continue
        basic_upper = hl2[i] + mult * atr_vals[i]
        basic_lower = hl2[i] - mult * atr_vals[i]
        if i == period:
            upper[i], lower[i] = basic_upper, basic_lower
            direction[i] = 1 if close[i] >= hl2[i] else -1
        else:
            upper[i] = (basic_upper if (basic_upper < upper[i - 1]
                                      or close[i - 1] > upper[i - 1])
                        else upper[i - 1])
            lower[i] = (basic_lower if (basic_lower > lower[i - 1]
                                      or close[i - 1] < lower[i - 1])
                        else lower[i - 1])
            if direction[i - 1] == 1:
                direction[i] = -1 if close[i] < lower[i] else 1
            else:
                direction[i] = 1 if close[i] > upper[i] else -1
    return direction


def score_frame(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                volume: np.ndarray, rsi_vals: np.ndarray,
                pctb: np.ndarray, hist: np.ndarray, st_dir: np.ndarray,
                book: Optional[Dict] = None) -> pd.DataFrame:
    n = len(close)
    df = pd.DataFrame({"close": close, "high": high, "low": low,
                       "volume": volume, "rsi": rsi_vals, "pctb": pctb,
                       "hist": hist, "st": st_dir})
    df["low20"] = df["low"].rolling(20).min()
    df["atr"] = atr(high, low, close)
    score = np.zeros(n)
    reasons = [[] for _ in range(n)]
    for i in range(25, n):
        s = 0.0
        rsi_v = df["rsi"].iloc[i]
        pb = df["pctb"].iloc[i]
        a = df["atr"].iloc[i]
        low20 = df["low20"].iloc[i]
        if not np.isnan(rsi_v):
            if rsi_v <= 30:
                s += 20
                reasons[i].append("RSI<=30")
            elif rsi_v <= 40:
                s += 12
                reasons[i].append("RSI<=40")
        if not np.isnan(pb):
            if pb <= 0.10:
                s += 20
                reasons[i].append("below lower BB")
            elif pb <= 0.25:
                s += 10
                reasons[i].append("lower BB zone")
        if not np.isnan(a) and not np.isnan(low20) and a > 0:
            dist = (close[i] - low20) / a
            if dist <= 0.5:
                s += 20
                reasons[i].append("<=0.5 ATR off 20-bar low")
            elif dist <= 1.5:
                s += 12
                reasons[i].append("<=1.5 ATR off 20-bar low")
        if i >= 2 and not np.isnan(hist[i]) and not np.isnan(hist[i - 1]):
            if hist[i] > hist[i - 1] > hist[i - 2]:
                s += 15
                reasons[i].append("MACD hist rising 2 bars")
        if i >= 1 and close[i] > high[i - 1]:
            s += 10
            reasons[i].append("4h high reclaim")
        if i >= 3 and not np.isnan(st_dir[i]):
            if st_dir[i] == 1 and st_dir[i - 1] == -1:
                s += 10
                reasons[i].append("Supertrend flip up")
        if book:
            if book.get("imbalance", 0.0) >= 0.10:
                s += 10
                reasons[i].append("bid imbalance >= +0.10")
            bid_wall = float(book.get("bid_wall_usd", 0.0) or 0.0)
            ask_wall = float(book.get("ask_wall_usd", 0.0) or 0.0)
            if bid_wall >= 2_000_000 and bid_wall >= ask_wall * 1.15:
                s += 10
                reasons[i].append("bid wall dominates asks >= 15%")
            if book.get("ask_usd", 0.0) > 0 and (
                    book.get("bid_usd", 0.0) / book.get("ask_usd", 1.0) >= 1.15):
                s += 5
                reasons[i].append("bids > asks by 15%")
        score[i] = min(100.0, s)
    df["score"] = score
    df["reasons"] = [", ".join(r) for r in reasons]
    return df


def evaluate_frame(frame: pd.DataFrame, book: Optional[Dict] = None,
                   drop_incomplete: bool = True) -> Dict:
    """Score the last completed 4h bar of an OHLCV frame."""
    if frame is None or len(frame) < 30:
        return {"ok": False, "reason": "insufficient 4h history",
                "score": 0.0, "label": "NO DATA", "evidence": ""}
    bars = frame.iloc[:-1] if drop_incomplete and len(frame) > 1 else frame
    close = bars["close"].to_numpy(float)
    high = bars["high"].to_numpy(float)
    low = bars["low"].to_numpy(float)
    volume = bars["volume"].to_numpy(float)
    scored = score_frame(high, low, close, volume, rsi(close),
                         bollinger_pctb(close), macd_hist(close),
                         supertrend_direction(high, low, close), book=book)
    last = scored.iloc[-1]
    score = float(last["score"])
    evidence = str(last["reasons"] or "")
    # A raw oversold cluster can be a falling knife: a monotonic decline
    # scores high on RSI/BB/range-low alone. Only call it confirmed when the
    # tape also reclaims the prior 4h high or flips Supertrend up.
    recovered = ("4h high reclaim" in evidence
                 or "Supertrend flip up" in evidence)
    if score >= SCORE_LIKELY and recovered:
        label = "BOTTOM LIKELY"
    elif score >= SCORE_WATCH:
        label = "BOTTOM WATCH"
    else:
        label = "NO BOTTOM"
    return {"ok": True, "score": score, "label": label,
            "rsi": float(last["rsi"]), "pctb": float(last["pctb"]),
            "supertrend": int(last["st"]) if not np.isnan(last["st"]) else 0,
            "close": float(last["close"]),
            "recovered": recovered, "evidence": evidence}
