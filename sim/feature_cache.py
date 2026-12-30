#!/usr/bin/env python3
"""Vectorized one-year feature cache for the V14 short-only replay engine.

The cache computes the same rolling inputs the live engine asks for on every
poll, but only once. The replay runner then routes the cached signals through
the engine's real ``allocate_and_enter``, ``scale_in_slot``, and exit methods.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np
import pandas as pd

try:
    from replay_market import SynchronizedMarket, TF_SECONDS
except ImportError:  # pragma: no cover
    from .replay_market import SynchronizedMarket, TF_SECONDS

MARKET_STATES = ("RANGE", "BULL_TRANSITION", "BEAR_TRANSITION", "BULL_TREND", "BEAR_TREND")
# Bump this whenever a cached column's alignment or formula changes. Replay
# entry points reject older files instead of silently mixing cache schemas.
CACHE_SCHEMA = 4


@dataclass
class BucketCache:
    starts: np.ndarray
    opens: np.ndarray
    highs: np.ndarray
    lows: np.ndarray
    closes: np.ndarray
    volumes: np.ndarray


def _safe_div(a, b):
    return a / (b + 1e-9)


def _calibrate_proximity(values, ceiling: float = 120.0) -> np.ndarray:
    """Clamp finite proximity scores while reserving -100 for missing data."""
    arr = np.asarray(values, dtype=float)
    return np.where(np.isfinite(arr), np.clip(arr, -99.0, ceiling), -100.0)


def _windowed_ewm(values, span: int, window: int) -> np.ndarray:
    """Exact pandas ``ewm(adjust=False)`` recomputed per trailing window.

    The live engine fetches a fixed number of candles on every poll, so its EMA
    at the newest bar is seeded by the first candle in that fetch. For stacked
    historical bars we mimic that by recomputing each window independently.
    """
    x = np.asarray(values, dtype=float)
    n = len(x)
    window = max(1, min(int(window), n))
    if n == 0:
        return x.copy()
    if window <= 1 or window >= n:
        return pd.Series(x).ewm(span=span, adjust=False).mean().to_numpy(float).copy()
    alpha = 2.0 / (span + 1.0)
    b = 1.0 - alpha
    out = pd.Series(x).ewm(span=span, adjust=False).mean().to_numpy(float).copy()
    y = x[0]
    for pos in range(1, n):
        if pos >= window:
            y = x[pos - window]
            for val in x[pos - window + 1:pos + 1]:
                y = alpha * val + b * y
        else:
            y = alpha * x[pos] + b * y
        out[pos] = y
    return out


def _completed_buckets(df: pd.DataFrame, seconds: int) -> BucketCache:
    b = (df["timestamp"].to_numpy(dtype=np.int64) // seconds) * seconds
    g = df.assign(_bucket=b).groupby("_bucket", sort=True)
    agg = g.agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                close=("close", "last"), volume=("volume", "sum"))
    return BucketCache(agg.index.to_numpy(dtype=np.int64), agg["open"].to_numpy(float),
                       agg["high"].to_numpy(float), agg["low"].to_numpy(float),
                       agg["close"].to_numpy(float), agg["volume"].to_numpy(float))


def _bucket_maps(df: pd.DataFrame, seconds: int) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    b = (df["timestamp"].to_numpy(dtype=np.int64) // seconds) * seconds
    g = df.assign(_bucket=b).groupby("_bucket", sort=False)
    first_open = g["open"].transform("first").to_numpy(float)
    hi = g["high"].cummax().to_numpy(float)
    lo = g["low"].cummin().to_numpy(float)
    vol = g["volume"].cumsum().to_numpy(float)
    return b, {"open": first_open, "high": hi, "low": lo, "volume": vol}


def _ema_partial(cache: BucketCache, bucket: np.ndarray, close: np.ndarray, span: int):
    alpha = 2.0 / (span + 1.0)
    s = pd.Series(cache.closes).ewm(span=span, adjust=False).mean().to_numpy(float)
    pos = np.searchsorted(cache.starts, bucket, side="right") - 1
    prev_pos = pos - 1
    good = prev_pos >= 0
    safe = np.maximum(prev_pos, 0)
    prev = np.where(good, s[safe], np.nan)
    now = np.where(good, alpha * close + (1.0 - alpha) * prev, s[safe])
    return now, prev


def _rolling_at(arr: np.ndarray, pos: np.ndarray, window: int) -> np.ndarray:
    s = pd.Series(arr).rolling(window, min_periods=window).sum().to_numpy(float)
    safe = np.clip(pos, 0, len(s) - 1)
    out = s[safe].copy()
    out[pos < window - 1] = np.nan
    return out


def _tr_completed(cache: BucketCache) -> np.ndarray:
    prev_close = np.r_[np.nan, cache.closes[:-1]]
    return np.nanmax(np.vstack([cache.highs - cache.lows,
                                np.abs(cache.highs - prev_close),
                                np.abs(cache.lows - prev_close)]), axis=0)


def _macro_state(df: pd.DataFrame, market: SynchronizedMarket | None = None) -> Dict[str, np.ndarray]:
    """Macro inputs aligned to each 1m decision boundary.

    Live macro gates consume the newest exchange candle, which is still
    forming. Strategy signals consume the last completed candle. This routine
    reproduces both from the synchronized market runtime.
    """
    market = market or SynchronizedMarket(df)
    n = len(market.ts)
    idx = np.arange(n)
    close = market.close
    out: Dict[str, np.ndarray] = {}

    def cpos(tf_name: str) -> np.ndarray:
        tf = market.frame(tf_name)
        deadline = market.decision_ts - tf.seconds
        return np.maximum(np.searchsorted(tf.starts, deadline, side="right") - 1, 0)

    def ema_visible(tf, pos, span, window):
        series = _windowed_ewm(tf.closes, span, window)
        alpha = 2.0 / (span + 1.0)
        completed = series[pos]
        return alpha * close + (1.0 - alpha) * completed, completed

    # ---- 1D / 4H / 1H visible candle structure ----
    for label, tf_name in (("d1", "1d"), ("h4", "4h"), ("h1", "1h")):
        tf = market.frame(tf_name)
        pos = cpos(tf_name)
        part = market.partial(tf_name)
        hist = 40 if label == "d1" else 50
        e20, e20_prev = ema_visible(tf, pos, 20, hist)
        e50, _ = ema_visible(tf, pos, 50, hist)
        out[f"{label}_e20"] = e20
        out[f"{label}_e50"] = e50
        out[f"{label}_e20_prev"] = e20_prev
        out[f"{label}_close"] = close
        out[f"{label}_high"] = part["high"]
        out[f"{label}_low"] = part["low"]
        out[f"{label}_vol"] = part["volume"]
        out[f"{label}_bucket"] = part["start"]
        out[f"{label}_cache"] = tf

    # ---- daily ATR breaker (partial day included) ----
    dc = market.frame("1d")
    dc_pos = cpos("1d")
    dc_part = market.partial("1d")
    tr_c = _tr_completed(dc)
    prev_close_d = dc.closes[dc_pos]
    tr_now = np.nanmax(np.vstack([
        dc_part["high"] - dc_part["low"],
        np.abs(dc_part["high"] - prev_close_d),
        np.abs(dc_part["low"] - prev_close_d),
    ]), axis=0)
    sum13 = _rolling_at(tr_c, dc_pos, 13)
    atr_vis = (sum13 + tr_now) / 14.0
    atr_c = pd.Series(tr_c).rolling(14, min_periods=14).mean().to_numpy(float)
    sum29 = _rolling_at(atr_c, dc_pos, 29)
    atr_ma30 = (sum29 + atr_vis) / 30.0
    breaker = np.isfinite(atr_ma30)
    out["d1_breaker_ok"] = np.where(breaker, atr_vis <= 1.25 * atr_ma30, True)
    out["d1_atr"] = atr_vis

    # ---- 4H ATR with partial candle ----
    h4 = market.frame("4h")
    h4_pos = cpos("4h")
    h4_part = market.partial("4h")
    h4_tr_c = _tr_completed(h4)
    prev_close_h4 = h4.closes[h4_pos]
    tr_now = np.nanmax(np.vstack([
        h4_part["high"] - h4_part["low"],
        np.abs(h4_part["high"] - prev_close_h4),
        np.abs(h4_part["low"] - prev_close_h4),
    ]), axis=0)
    sum13 = _rolling_at(h4_tr_c, h4_pos, 13)
    out["h4_atr"] = (sum13 + tr_now) / 14.0
    h4_low_20 = pd.Series(h4.lows).rolling(20, min_periods=2).min().to_numpy(float)
    out["h4_low_20"] = h4_low_20[h4_pos]

    # ---- 4H slope from newest visible candle ----
    out["h4_slope"] = out["h4_e20"] - out["h4_e20_prev"]

    # ---- 1H ATR / ADX / RSI with partial candle ----
    h1 = market.frame("1h")
    h1_pos = cpos("1h")
    h1_part = market.partial("1h")
    h1_tr_c = _tr_completed(h1)
    prev_close_h = h1.closes[h1_pos]
    tr_now = np.nanmax(np.vstack([
        h1_part["high"] - h1_part["low"],
        np.abs(h1_part["high"] - prev_close_h),
        np.abs(h1_part["low"] - prev_close_h),
    ]), axis=0)
    sum13 = _rolling_at(h1_tr_c, h1_pos, 13)
    atr_now = (sum13 + tr_now) / 14.0
    out["atr"] = atr_now

    up_c = np.r_[np.nan, np.diff(h1.highs)]
    dn_c = np.r_[np.nan, -np.diff(h1.lows)]
    pdm_c = np.where((up_c > dn_c) & (up_c > 0), up_c, 0.0)
    ndm_c = np.where((dn_c > up_c) & (dn_c > 0), dn_c, 0.0)
    up_now = h1_part["high"] - h1.highs[h1_pos]
    dn_now = h1.lows[h1_pos] - h1_part["low"]
    pdm_now = np.where((up_now > dn_now) & (up_now > 0), up_now, 0.0)
    ndm_now = np.where((dn_now > up_now) & (dn_now > 0), dn_now, 0.0)
    psum13 = _rolling_at(pdm_c, h1_pos, 13)
    nsum13 = _rolling_at(ndm_c, h1_pos, 13)
    plus_di = 100.0 * (psum13 + pdm_now) / (sum13 + tr_now + 1e-9)
    minus_di = 100.0 * (nsum13 + ndm_now) / (sum13 + tr_now + 1e-9)
    dx_now = 100.0 * np.abs(plus_di - minus_di) / (plus_di + minus_di + 1e-9)
    tr_sum14 = pd.Series(h1_tr_c).rolling(14, min_periods=14).sum().to_numpy(float)
    pdi_c = 100.0 * pd.Series(pdm_c).rolling(14, min_periods=14).sum().to_numpy(float) / (tr_sum14 + 1e-9)
    ndi_c = 100.0 * pd.Series(ndm_c).rolling(14, min_periods=14).sum().to_numpy(float) / (tr_sum14 + 1e-9)
    dx_c = 100.0 * np.abs(pdi_c - ndi_c) / (pdi_c + ndi_c + 1e-9)
    dxsum13 = _rolling_at(dx_c, h1_pos, 13)
    out["adx"] = (dxsum13 + dx_now) / 14.0

    delta_c = np.r_[np.nan, np.diff(h1.closes)]
    gain_c = np.where(delta_c > 0, delta_c, 0.0)
    loss_c = np.where(delta_c < 0, -delta_c, 0.0)
    curr_delta = close - h1.closes[h1_pos]
    curr_gain = np.where(curr_delta > 0, curr_delta, 0.0)
    curr_loss = np.where(curr_delta < 0, -curr_delta, 0.0)
    gsum13 = _rolling_at(gain_c, h1_pos, 13)
    lsum13 = _rolling_at(loss_c, h1_pos, 13)
    rs = (gsum13 + curr_gain) / (lsum13 + curr_loss + 1e-9)
    out["rsi"] = 100.0 - (100.0 / (1.0 + rs))

    # ---- 24H rolling VWAP: last 287 completed 5m candles + partial ----
    c5 = market.frame("5m")
    p5 = cpos("5m")
    part5 = market.partial("5m")
    tp5 = (c5.highs + c5.lows + c5.closes) / 3.0
    vp5 = tp5 * c5.volumes
    vp_done = pd.Series(vp5).rolling(287, min_periods=1).sum().to_numpy(float)
    v_done = pd.Series(c5.volumes).rolling(287, min_periods=1).sum().to_numpy(float)
    tp_now = (part5["high"] + part5["low"] + close) / 3.0
    vp_now = tp_now * part5["volume"]
    out["vwap24"] = (vp_done[p5] + vp_now) / (v_done[p5] + part5["volume"] + 1e-9)

    # ---- deterministic market-state classifier ----
    # Each side gets eight causal structural votes (multi-timeframe EMA
    # alignment + VWAP position).  A trend label additionally requires
    # directional-movement strength and a non-exhausted momentum reading.
    # The same rules are mirrored by the live engine's market_state().
    def side_votes(close_col, e20_col, e20_prev_col, e50_col,
                   h4_e20_col, h4_e50_col, h4_slope_col,
                   h1_close_col, h1_e20_col, h1_e50_col, vwap_col):
        bull = np.column_stack([
            close_col >= e20_col,
            e20_col > e20_prev_col,
            e20_col >= e50_col,
            h4_e20_col >= h4_e50_col,
            h4_slope_col > 0.0,
            h1_close_col >= h1_e20_col,
            h1_e20_col >= h1_e50_col,
            close_col >= vwap_col,
        ])
        bear = np.column_stack([
            close_col <= e20_col,
            e20_col < e20_prev_col,
            e20_col <= e50_col,
            h4_e20_col <= h4_e50_col,
            h4_slope_col <= 0.0,
            h1_close_col <= h1_e20_col,
            h1_e20_col <= h1_e50_col,
            close_col <= vwap_col,
        ])
        return bull.sum(axis=1), bear.sum(axis=1)

    bull_votes, bear_votes = side_votes(
        out["d1_close"], out["d1_e20"], out["d1_e20_prev"], out["d1_e50"],
        out["h4_e20"], out["h4_e50"], out["h4_slope"],
        out["h1_close"], out["h1_e20"], out["h1_e50"], out["vwap24"],
    )
    out["bull_votes"] = bull_votes.astype(np.int8)
    out["bear_votes"] = bear_votes.astype(np.int8)

    # ATR expansion is measured against its own trailing median, so the
    # threshold adapts to the volatility regime instead of the price level.
    atr_series = pd.Series(out["atr"], dtype=float)
    atr_ratio = (atr_series / atr_series.rolling(240, min_periods=30).median()).to_numpy(float)
    out["atr_ratio"] = atr_ratio

    vol_ma = pd.Series(market.volume, dtype=float).rolling(60, min_periods=20).mean().to_numpy(float)
    out["volume_ratio"] = market.volume / (vol_ma + 1e-9)

    rsi = out["rsi"]
    adx = out["adx"]

    import os as _os
    # The state labels describe the market; admission gates remain separate
    # so the proven signal timing is preserved and only low-quality states are
    # filtered out.
    ema_max = float(_os.getenv("MACRO_EMA_MAX", "1.015"))
    baseline_bear = (
        (out["d1_close"] <= out["d1_e20"] * ema_max)
        & ((out["d1_e20"] - out["d1_e20_prev"]) <= 0.05)
        & out["d1_breaker_ok"]
        & (out["h4_e20"] <= out["h4_e50"] * ema_max)
        & (out["h4_slope"] <= 0.02)
        & (out["h1_close"] <= out["h1_e20"] * ema_max)
        & (out["h1_e20"] <= out["h1_e50"] * ema_max)
        & (close <= out["vwap24"] * float(_os.getenv("MACRO_VWAP_MAX", "1.000")))
        & (out["rsi"] >= 32.0)
        & (out["adx"] >= 18.0)
        & (out["atr"] >= 0.20)
    )
    baseline_bull = (
        (out["d1_close"] >= out["d1_e20"])
        & ((out["d1_e20"] - out["d1_e20_prev"]) > 0.0)
        & (out["h4_e20"] >= out["h4_e50"])
        & (out["h4_slope"] > 0.0)
        & (out["h1_close"] >= out["h1_e20"])
        & (out["h1_e20"] >= out["h1_e50"])
        & (close >= out["vwap24"])
        & (out["adx"] >= 18.0)
        & (out["atr"] >= 0.20)
        & (out["rsi"] <= 72.0)
    )
    out["macro_pass"] = baseline_bear
    out["bull_regime"] = baseline_bull
    # Entry-admission filters learned from the discretionary review:
    # shorts only in a fully aligned, non-exhausted bear trend; longs only in
    # an early-stage bull trend (7/8 votes) that is not overextended.
    short_state_mode = _os.getenv("SHORT_STATE_MODE", "baseline")
    long_state_mode = _os.getenv("LONG_STATE_MODE", "baseline")
    short_state = (
        baseline_bear
        & (bear_votes == 8)
        & (out["adx"] >= 20.0) & (out["adx"] <= 45.0)
        & (out["rsi"] >= 32.0) & (out["rsi"] <= 60.0)
    )
    long_state = (
        baseline_bull
        & (bull_votes == 7)
        & (out["rsi"] <= 65.0)
        & (out["adx"] <= 45.0)
    )
    out["short_entry_ok"] = short_state if short_state_mode == "strict" else baseline_bear
    out["long_entry_ok"] = long_state if long_state_mode == "strict" else baseline_bull
    out["vwap_distance_pct"] = (close / out["vwap24"] - 1.0) * 100.0
    out["adx_band_ok"] = (out["adx"] >= 20.0) & (out["adx"] <= 45.0)
    out["rsi_short_ok"] = (out["rsi"] >= 32.0) & (out["rsi"] <= 60.0)
    out["rsi_long_ok"] = out["rsi"] <= 65.0
    out["mtf_bull_stack"] = (out["d1_e20"] >= out["d1_e50"]) & (out["h4_e20"] >= out["h4_e50"]) & (out["h1_e20"] >= out["h1_e50"])
    out["mtf_bear_stack"] = (out["d1_e20"] <= out["d1_e50"]) & (out["h4_e20"] <= out["h4_e50"]) & (out["h1_e20"] <= out["h1_e50"])
    bull_confirmed = baseline_bull & (bull_votes >= 7) & (out["adx"] <= 45.0) & (out["rsi"] <= 65.0)
    bear_confirmed = baseline_bear & (bear_votes == 8) & (out["adx"] <= 45.0) & (out["rsi"] <= 60.0)
    bull_developing = baseline_bull & (bull_votes >= 5) & (bull_votes < 7)
    bear_developing = baseline_bear & (bear_votes >= 5) & (bear_votes < 8)
    state_code = np.zeros(n, dtype=np.int8)
    state_code[bull_developing] = 1
    state_code[bear_developing] = 2
    state_code[bull_confirmed] = 3
    state_code[bear_confirmed] = 4
    out["market_state_code"] = state_code
    out["market_state"] = np.array(MARKET_STATES, dtype=object)[state_code]
    # Diagnostic components retained for journaling and audit.
    out["d1_ok"] = (out["d1_close"] <= out["d1_e20"] * 1.015) & (out["d1_e20"] <= out["d1_e50"] * 1.015)
    out["h4_ok"] = (out["h4_e20"] <= out["h4_e50"] * 1.015) & (out["h4_slope"] <= 0.02)
    out["h1_ok"] = (out["h1_close"] <= out["h1_e20"] * 1.015) & (out["h1_e20"] <= out["h1_e50"] * 1.015)
    return out


def _aligned_completed(df: pd.DataFrame, seconds: int) -> Tuple[dict, np.ndarray]:
    c = _completed_buckets(df, seconds)
    ts = df["timestamp"].to_numpy(np.int64)
    deadline = ts + 60 - seconds
    pos = np.searchsorted(c.starts, deadline, side="right") - 1
    pos = np.maximum(pos, 0)
    return {"cache": c, "pos": pos}, pos


def _align(cache: dict, arr: np.ndarray, pos: np.ndarray, shift: int = 0) -> np.ndarray:
    p = np.maximum(pos - shift, 0)
    out = arr[p].astype(float if arr.dtype.kind == "f" else arr.dtype)
    out[(pos - shift) < 0] = np.nan if arr.dtype.kind == "f" else False
    return out


def resample_aligned(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Completed OHLCV rows on the chosen timeframe, aligned to each 1m bar.

    The returned frame is intended for a strategy that declares a locked TF but
    evaluates from the 1m replay stream. Each row is the last bucket completed
    at that 1m decision boundary, so it is causal and has no lookahead.
    """
    seconds = TF_SECONDS[str(timeframe)]
    c = _completed_buckets(df, seconds)
    market = SynchronizedMarket(df)
    pos = np.maximum(market.completed_positions(str(timeframe)), 0)
    return pd.DataFrame({
        "timestamp": c.starts[pos],
        "open": c.opens[pos],
        "high": c.highs[pos],
        "low": c.lows[pos],
        "close": c.closes[pos],
        "volume": c.volumes[pos],
    })


def _five_minute_features(df: pd.DataFrame):
    c = _completed_buckets(df, 300)
    o, h, l, cl, v = c.opens, c.highs, c.lows, c.closes, c.volumes
    f = {}
    f["dpo"] = cl - pd.Series(cl).rolling(20).mean().shift(11).to_numpy(float)
    ema12 = _windowed_ewm(cl, 12, 80)
    ema26 = _windowed_ewm(cl, 26, 80)
    f["ppo"] = (ema12 - ema26) / (ema26 + 1e-8) * 100.0
    roc1 = pd.Series(cl).diff(10) / (pd.Series(cl).shift(10) + 1e-8)
    roc2 = pd.Series(cl).diff(15) / (pd.Series(cl).shift(15) + 1e-8)
    roc3 = pd.Series(cl).diff(20) / (pd.Series(cl).shift(20) + 1e-8)
    roc4 = pd.Series(cl).diff(30) / (pd.Series(cl).shift(30) + 1e-8)
    f["kst"] = (roc1.rolling(10).mean() * 1.0 + roc2.rolling(10).mean() * 2.0 +
                roc3.rolling(10).mean() * 3.0 + roc4.rolling(15).mean() * 4.0).to_numpy(float)
    med = (h + l) / 2.0
    min_l10 = pd.Series(l).rolling(10, min_periods=10).min().to_numpy(float)
    max_h10 = pd.Series(h).rolling(10, min_periods=10).max().to_numpy(float)
    raw = np.clip(2.0 * ((med - min_l10) / (max_h10 - min_l10 + 1e-9) - 0.5), -0.999, 0.999)
    f["ft"] = 0.5 * np.log((1.0 + raw) / (1.0 - raw))
    min_l9 = pd.Series(l).rolling(9).min().to_numpy(float)
    max_h9 = pd.Series(h).rolling(9).max().to_numpy(float)
    k = 100.0 * (cl - min_l9) / (max_h9 - min_l9 + 1e-9)
    f["stoch_k"] = k
    f["stoch_d"] = pd.Series(k).rolling(3).mean().to_numpy(float)
    delta = np.r_[np.nan, np.diff(cl)]
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    rsi = 100.0 - 100.0 / (1.0 + pd.Series(gain).rolling(14).mean().to_numpy(float) / (pd.Series(loss).rolling(14).mean().to_numpy(float) + 1e-9))
    rmin = pd.Series(rsi).rolling(14).min().to_numpy(float)
    rmax = pd.Series(rsi).rolling(14).max().to_numpy(float)
    srsi = 100.0 * (rsi - rmin) / (rmax - rmin + 1e-9)
    f["stochrsi_k"] = pd.Series(srsi).rolling(3).mean().to_numpy(float)
    f["stochrsi_d"] = pd.Series(f["stochrsi_k"]).rolling(3).mean().to_numpy(float)
    g = pd.Series(delta).clip(lower=0).rolling(14).sum().to_numpy(float)
    lo = (-pd.Series(delta).clip(upper=0)).rolling(14).sum().to_numpy(float)
    f["cmo"] = 100.0 * (g - lo) / (g + lo + 1e-9)
    f["diff_down"] = delta < 0
    mid = pd.Series(cl).rolling(20).mean().to_numpy(float)
    std = pd.Series(cl).rolling(20).std(ddof=0).to_numpy(float)
    kc = pd.Series(h - l).rolling(20).mean().to_numpy(float)
    f["is_squeezed"] = (mid + 2.0 * std) <= (mid + 1.5 * kc)
    f["below_mid"] = cl < mid
    f["e8"] = _windowed_ewm(cl, 8, 80)
    f["e13"] = _windowed_ewm(cl, 13, 80)
    f["e21"] = _windowed_ewm(cl, 21, 80)
    det = cl - pd.Series(cl).rolling(20).mean().bfill().fillna(cl[0]).to_numpy(float)
    q = (det - np.roll(det, 6)) * 0.25 + (np.roll(det, 2) - np.roll(det, 4)) * 0.75
    i_h = np.roll(det, 3)
    phase = np.arctan2(q, i_h + 1e-9)
    f["sine"] = np.sin(phase)
    f["lead"] = np.sin(phase + np.pi / 4.0)
    sh = pd.Series(h); sl = pd.Series(l)
    ftop = (sh.shift(2) > sh.shift(4)) & (sh.shift(2) > sh.shift(3)) & (sh.shift(2) > sh.shift(1)) & (sh.shift(2) > sh)
    fbot = (sl.shift(2) < sl.shift(4)) & (sl.shift(2) < sl.shift(3)) & (sl.shift(2) < sl.shift(1)) & (sl.shift(2) < sl)
    upper = sh.shift(2).where(ftop).ffill(limit=78).fillna(sh).to_numpy(float)
    lower = sl.shift(2).where(fbot).ffill(limit=78).fillna(sl).to_numpy(float)
    f["fcb_upper"], f["fcb_lower"] = upper, lower
    f["fcb_mid"], f["fcb_width"] = (upper + lower) / 2.0, upper - lower
    f["roll_high_10"] = sh.rolling(10).max().to_numpy(float)
    e4 = _windowed_ewm(cl, 4, 80)
    e16 = _windowed_ewm(cl, 16, 80)
    e64 = _windowed_ewm(cl, 64, 80)
    f["d2"] = e4 - e16; f["d3"] = e16 - e64; f["e4"] = e4
    f["closes"] = cl; f["highs"] = h; f["lows"] = l
    return c, f


def _fifteen_features(df: pd.DataFrame):
    c = _completed_buckets(df, 900)
    o, h, l, cl, v = c.opens, c.highs, c.lows, c.closes, c.volumes
    mid = pd.Series(cl).rolling(20).mean()
    std = pd.Series(cl).rolling(20).std()
    f = {"pctb": ((cl - (mid - 2 * std)) / (4 * std + 1e-9)).to_numpy(float)}
    mfv = (((cl - l) - (h - cl)) / (h - l + 1e-9)) * v
    f["cmf"] = (pd.Series(mfv).rolling(20).sum() / (pd.Series(v).rolling(20).sum() + 1e-9)).to_numpy(float)
    tp = (h + l + cl) / 3.0
    raw_mf = tp * v
    tdiff = np.r_[0.0, np.diff(tp)]
    pos = np.where(tdiff > 0, raw_mf, 0.0)
    neg = np.where(tdiff < 0, raw_mf, 0.0)
    f["mfi"] = 100.0 - 100.0 / (1.0 + pd.Series(pos).rolling(14).sum().to_numpy(float) / (pd.Series(neg).rolling(14).sum().to_numpy(float) + 1e-9))
    rng = h - l
    rng[rng == 0] = 1e-8
    delta = v * ((cl - o) / rng)
    f["delta"] = delta
    f["accel"] = delta - 2.0 * np.roll(delta, 1) + np.roll(delta, 2)
    f["velocity"] = delta - np.roll(delta, 1)
    spread = (h - l) * v
    f["vwas_contract"] = spread < pd.Series(spread).rolling(20).mean().to_numpy(float)
    direction = np.r_[0.0, np.where(np.diff(cl) > 0, 1.0, np.where(np.diff(cl) < 0, -1.0, 0.0))]
    obv = np.cumsum(direction * v)
    f["obv_falling"] = np.r_[False, obv[1:] <= obv[:-1]]
    f["spread"], f["vwas20"], f["vols"] = spread, pd.Series(spread).rolling(20).mean().to_numpy(float), v
    ema13 = _windowed_ewm(cl, 13, 50)
    f["bear_power"] = l - ema13
    return c, f


def build_feature_cache(df: pd.DataFrame) -> dict:
    df = df.reset_index(drop=True)
    market = SynchronizedMarket(df)
    ts = market.ts
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float); c = df["close"].to_numpy(float); v = df["volume"].to_numpy(float)
    n = len(df)
    out = _macro_state(df, market=market)

    out["open"], out["high"], out["low"], out["close"], out["volume"] = o, h, l, c, v
    out["_market"] = market
    # ---- causal 1H volume-profile proxy (POC / VAH) ----
    # Match the engine's helper: 60-bar typical-price VWAP is the POC centroid,
    # VAH = POC + 1.04 * volume-weighted std. At the close of bar ``i`` that
    # bar is completed, so the profile includes bar ``i`` exactly as live's
    # ``df_1m.iloc[:-1]`` does when the fetch also contains a forming bar.
    tp1h = (h + l + c) / 3.0
    sum_v_1h = pd.Series(v).rolling(60, min_periods=2).sum()
    sum_tpv_1h = pd.Series(tp1h * v).rolling(60, min_periods=2).sum()
    sum_tp2v_1h = pd.Series((tp1h ** 2) * v).rolling(60, min_periods=2).sum()
    poc_1h = sum_tpv_1h / (sum_v_1h + 1e-9)
    var_1h = sum_tp2v_1h / (sum_v_1h + 1e-9) - poc_1h ** 2
    out["volume_profile_poc"] = poc_1h.to_numpy(float)
    out["volume_profile_vah"] = (
        poc_1h + 1.04 * np.sqrt(np.maximum(var_1h, 0.0))).to_numpy(float)
    out["volume_profile_poc_prev"] = poc_1h.shift(1).to_numpy(float)
    out["cache_schema"] = np.full(n, CACHE_SCHEMA, dtype=np.int16)
    out["lookback_high"] = pd.Series(h).rolling(60).max().shift(1).to_numpy(float)
    out["vol_ma20"] = pd.Series(v).rolling(20).mean().shift(1).to_numpy(float)
    body = np.abs(c - o); rng = h - l
    upper = h - np.maximum(o, c)
    lower_wick = np.minimum(o, c) - l
    out["bar_body"], out["bar_range"], out["upper_wick"] = body, rng, upper
    out["is_rejection"] = (upper >= body * 1.05) & (c < o)
    prev_c = np.r_[np.nan, c[:-1]]
    out["is_bear_engulf"] = (c < o) & ((body / (rng + 1e-9)) > 0.55) & (c < prev_c)
    out["candle_ok"] = out["is_rejection"] | out["is_bear_engulf"]
    out["sweep_ok"] = (h >= out["lookback_high"] * 0.992) | (c >= out["lookback_high"] * 0.990)
    out["volume_ok"] = v >= 0.85 * out["vol_ma20"]
    # Bull entries require trend continuation, not merely any green 1m bar.
    # Live uses the same EMA(60) confirmation on its 1m poll frame.
    ema60_1m = pd.Series(c).ewm(span=60, adjust=False).mean().to_numpy(float)
    out["long_trigger"] = (c > o) & (c > ema60_1m)

    # 1m CVD divergence and 4h rolling VWAP
    delta_1m = v * ((c - o) / np.where(rng == 0, 1e-8, rng))
    cvd30 = pd.Series(delta_1m).rolling(30, min_periods=5).sum().to_numpy(float)
    out["cvd30"] = cvd30
    prev_h30 = pd.Series(h).rolling(25).max().shift(6).to_numpy(float)
    prev_cvd30 = pd.Series(cvd30).rolling(25).max().shift(6).to_numpy(float)
    out["sig_global_cvd"] = (h > prev_h30) & (cvd30 < prev_cvd30 * 0.70) & (c < o) & (upper >= 0.20)
    tp1 = (h + l + c) / 3.0
    out["vwap4h"] = (pd.Series(tp1 * v).rolling(240, min_periods=25).sum() /
                     (pd.Series(v).rolling(240, min_periods=25).sum() + 1e-9)).to_numpy(float)

    # 5m completed features aligned to the decision boundary after each 1m bar.
    c5, f5 = _five_minute_features(df)
    pos5 = np.maximum(market.completed_positions("5m"), 0)
    a5 = {k: _align({"cache": c5}, arr, pos5) for k, arr in f5.items()}
    prev = lambda x: _align({"cache": c5}, x, pos5, 1)

    # 15m completed features aligned the same way.
    c15, f15 = _fifteen_features(df)
    pos15 = np.maximum(market.completed_positions("15m"), 0)
    a15 = {k: _align({"cache": c15}, arr, pos15) for k, arr in f15.items()}
    p15 = lambda x: _align({"cache": c15}, x, pos15, 1)

    # MFI(14) on completed 15m candles. The engine's slice
    # pos_mf[-15:-1] is 14 completed flow values ending at .iloc[-2].
    tp15 = (c15.highs + c15.lows + c15.closes) / 3.0
    raw15 = tp15 * c15.volumes
    tdiff15 = np.r_[np.nan, np.diff(tp15)]
    pos_flow = np.where(tdiff15 > 0, raw15, 0.0)
    neg_flow = np.where(tdiff15 < 0, raw15, 0.0)
    pos14 = pd.Series(pos_flow).rolling(14, min_periods=1).sum().to_numpy(float)
    neg14 = pd.Series(neg_flow).rolling(14, min_periods=1).sum().to_numpy(float)
    a15["mfi"] = 100.0 - 100.0 / (1.0 + pos14[pos15] / (neg14[pos15] + 1e-9))

    out["m15_ok"] = (a15["pctb"] <= 0.95) & (a15["cmf"] <= 0.08)
    out["funnel_score"] = (out["candle_ok"].astype(int) + out["sweep_ok"].astype(int) +
                           out["volume_ok"].astype(int) + out["m15_ok"].astype(int))
    out["funnel_strict"] = out["funnel_score"] == 4
    out["funnel_relaxed"] = out["funnel_score"] >= 2

    # Signal booleans
    out["sig_dpo"] = (a5["dpo"] < prev(f5["dpo"])) & (prev(f5["dpo"]) > 0)
    out["sig_ppo"] = (a5["ppo"] <= 0) & (a5["ppo"] <= prev(f5["ppo"]))
    out["sig_kst"] = (a5["kst"] <= 0) & (a5["kst"] <= prev(f5["kst"]))
    out["sig_ft"] = (a5["ft"] >= 1.40) & (a5["closes"] < prev(f5["closes"]))
    out["sig_ft_stoch"] = (((a5["ft"] >= 1.20) & (a5["ft"] <= prev(f5["ft"]))) |
                           ((a5["ft"] <= 0.0) & (prev(f5["ft"]) > 0.0))) & (a5["stochrsi_k"] <= a5["stochrsi_d"])
    out["sig_mfi_stoch"] = (a15["mfi"] >= 65.0) & (a5["stoch_k"] <= a5["stoch_d"]) & (a5["stoch_k"] >= 50.0)
    out["sig_cmo"] = (a5["cmo"] >= 45.0) & a5["diff_down"]
    out["sig_cmo_vol"] = (a5["cmo"] >= 35.0) & a5["diff_down"]
    out["sig_sqz"] = a5["is_squeezed"] & a5["below_mid"]
    out["sig_ribbon"] = (a5["e8"] < a5["e13"]) & (a5["e13"] < a5["e21"]) & (a5["closes"] < a5["e8"])
    out["sig_hilbert"] = (a5["lead"] < a5["sine"]) & (prev(f5["lead"]) >= prev(f5["sine"])) & (a5["sine"] > 0.15)
    out["sig_fcb"] = ((a5["roll_high_10"] >= a5["fcb_upper"] * 0.998) &
                      (a5["closes"] < a5["fcb_mid"]) & (a5["fcb_width"] >= 0.30))
    d2_recent_max = pd.Series(f5["d2"]).rolling(3).max().to_numpy(float)
    d2_lag2 = np.clip(pos5 - 1, 0, len(d2_recent_max) - 1)
    d2_turn = (a5["d2"] < prev(f5["d2"])) & (d2_recent_max[d2_lag2] > 0)
    out["sig_wavelet_turn"] = d2_turn & (a5["d3"] <= 0) & (a5["closes"] < a5["e4"])
    out["sig_fractal_wav"] = out["sig_fcb"] & out["sig_wavelet_turn"]
    out["sig_wavelet"] = ((out["sig_dpo"] & out["sig_cmo_vol"]) |
                          (out["sig_ft"] & out["sig_dpo"]) |
                          (out["sig_ft"] & out["sig_cmo_vol"]))
    out["sig_vwas"] = a15["vwas_contract"] & a15["obv_falling"]
    out["sig_elder"] = a15["bear_power"] < p15(f15["bear_power"])
    out["sig_cvd_accel"] = (a15["accel"] <= 0) & (a15["delta"] <= 0)
    out["sig_taker_delta"] = (a15["delta"] <= 0) & (a15["velocity"] <= 0) & (a15["accel"] <= 0)
    high_tested = h >= out["vwap4h"] * 0.999
    out["sig_apex_conf"] = out["sig_cvd_accel"] & a15["vwas_contract"] & high_tested

    dist25 = np.abs(c - np.round(c / 2.5) * 2.5)
    dist10 = np.abs(c - np.round(c / 1.0) * 1.0)
    out["sig_obi25"] = (dist25 <= 0.20) & (upper >= body * 1.2) & (c < o)
    out["sig_obi1"] = (dist10 <= 0.15) & (upper >= body * 1.1) & (c < o)

    # Proximity arrays (same branches as live engine)
    ft_prox = np.clip(a5["ft"] / 1.50 * 100.0, -99.0, 120.0)
    out["prox"] = {
        "FT_SNIPER": ft_prox,
        "FT_STOCH": np.clip(np.where(a5["stochrsi_k"] <= a5["stochrsi_d"], ft_prox * 0.9, ft_prox * 0.5), -99.0, 120.0),
        # MFI >= 65 is the entry threshold. Keep the scale so that threshold
        # maps to 90, the engine's maximum eligible proximity, not 120.
        "MFI_STOCH": np.clip((a15["mfi"] - 50.0) / 15.0 * 90.0, -99.0, 90.0),
        "CMO_SNIPER": np.clip(a5["cmo"] / 50.0 * 100.0, -99.0, 120.0),
        "CMO_VOLBAND": np.clip(a5["cmo"] / 35.0 * 100.0, -99.0, 120.0),
        "CYCLE_DPO": -a5["dpo"] * 60.0,
        "CARTER_SQZ": np.where(a5["is_squeezed"], 85.0, -30.0),
        "MOM_PPO": np.clip(-a5["ppo"] * 150.0, -99.0, 120.0),
        "TREND_KST": np.clip(-a5["kst"] * 100.0, -99.0, 120.0),
        "WAVELET_OSC": np.where(out["sig_wavelet"], 100.0, -25.0),
        "HYBRID_CMO_RIBBON": (np.clip(a5["cmo"] / 50 * 100, -99.0, 120.0) + np.where(out["sig_ribbon"], 100.0, -15.0)) / 2.0,
        "HYBRID_WAV_RIBBON": np.where(out["sig_wavelet"] & out["sig_ribbon"], 100.0, -20.0),
        "ELDER_RAY": -((a15["bear_power"] - p15(f15["bear_power"])) /
                        (np.abs(p15(f15["bear_power"])) + 1e-6) * 100.0),
        "PROP_VWAS": np.clip((a15["vwas20"] - a15["spread"]) / (a15["vwas20"] + 1e-9) * 100.0, -99.0, 120.0),
    }
    sine, lead = a5["sine"], a5["lead"]
    hil = np.where(out["sig_hilbert"], 100.0 + sine * 20.0,
                   np.where(sine > 0.15, np.clip((1.0 - (lead - sine) / 0.60) * 100.0, -50.0, 95.0), np.clip(sine * 100.0, -99.0, 120.0)))
    out["prox"]["HILBERT_CREST"] = hil
    fcb_prox = (a5["roll_high_10"] / (a5["fcb_upper"] + 1e-9) - 0.990) / 0.010 * 50.0
    wav_prox = np.where(d2_turn, 50.0, -20.0)
    out["prox"]["FRACTAL_WAV"] = np.where(out["sig_fractal_wav"], 100.0, np.clip(fcb_prox + wav_prox, -99.0, 95.0))
    # Mean volume over the same trailing window the live engine uses:
    # np.mean(vols_15[-11:-1]) at the aligned completed 15m candle.
    mean_vol15 = pd.Series(f15["vols"]).rolling(10).mean().to_numpy(float)[pos15]
    norm_accel = a15["accel"] / (mean_vol15 + 1e-9)
    norm_vel = a15["velocity"] / (mean_vol15 + 1e-9)
    out["prox"]["CVD_ACCEL_SNIPER"] = np.clip(-norm_accel * 120.0, -99.0, 120.0)
    out["prox"]["TAKER_DELTA_BURST"] = np.clip((-norm_vel - norm_accel) * 60.0, -99.0, 120.0)
    vwas_diff = (a15["vwas20"] - a15["spread"]) / (a15["vwas20"] + 1e-9) * 100.0
    prox_avwap = np.clip((1.0 - np.abs((h / (out["vwap4h"] + 1e-9) - 1.0) * 100.0) / 0.50) * 100.0, 0, 100)
    out["prox"]["APEX_CONF"] = np.where(out["sig_apex_conf"], 100.0, np.minimum(prox_avwap, np.maximum(-50.0, vwas_diff)))
    cvd_ratio = np.where(prev_cvd30 > 0, cvd30 / (prev_cvd30 + 1e-9), 1.0)
    out["prox"]["GLOBAL_CVD"] = np.where(
        h > prev_h30,
        np.where(cvd_ratio < 0.70, 100.0 + (0.70 - cvd_ratio) * 100.0, (1.0 - cvd_ratio) * 100.0),
        np.clip((h / (prev_h30 + 1e-9) - 1.0) * 100.0 * 20.0, -99.0, 90.0),
    )
    obi25 = np.where(upper > body, (0.25 - dist25) / 0.25 * 100.0, -20.0)
    obi1 = np.where(upper > body, (0.20 - dist10) / 0.20 * 100.0, -20.0)
    out["prox"]["OBI_ROUND_25"] = np.clip(obi25, -99.0, 120.0)
    out["prox"]["OBI_ROUND_1"] = np.clip(obi1, -99.0, 120.0)
    for prox_key, prox_values in out["prox"].items():
        out["prox"][prox_key] = _calibrate_proximity(prox_values)

    # Trigger table
    out["triggers"] = {
        "OBI_ROUND_25": out["sig_obi25"], "OBI_ROUND_1": out["sig_obi1"],
        "CVD_ACCEL_SNIPER": out["sig_cvd_accel"], "TAKER_DELTA_BURST": out["sig_taker_delta"],
        "MFI_STOCH": out["sig_mfi_stoch"], "FT_SNIPER": out["sig_ft"],
        "CMO_SNIPER": out["sig_cmo"], "FT_STOCH": out["sig_ft_stoch"],
        "HILBERT_CREST": out["sig_hilbert"],
        "HYBRID_CMO_RIBBON": out["sig_cmo_vol"] & out["sig_ribbon"],
        "HYBRID_WAV_RIBBON": out["sig_wavelet"] & out["sig_ribbon"],
        "CARTER_SQZ": out["sig_sqz"], "ELDER_RAY": out["sig_elder"],
        "MOM_PPO": out["sig_ppo"], "GLOBAL_CVD": out["sig_global_cvd"],
        "FRACTAL_WAV": out["sig_fractal_wav"],
        "CYCLE_DPO": out["sig_dpo"], "CMO_VOLBAND": out["sig_cmo_vol"],
        "WAVELET_OSC": out["sig_wavelet"], "TREND_KST": out["sig_kst"],
        "PROP_VWAS": out["sig_vwas"], "APEX_CONF": out["sig_apex_conf"],
    }
    # ---- v14.10 per-timeframe support/resistance (causal, vectorized) ----
    # For every completed timeframe candle we expose the rolling extreme of the
    # preceding window. R1/S1 are the nearest extrema above/below price; R2/S2
    # come from a longer window so the ladder still has a second rung. All
    # values use candles completed at or before the decision bar.
    sr_arrays = {}
    try:
        win_short = int(__import__("os").getenv("SR_WIN_SHORT", "20"))
        win_long = int(__import__("os").getenv("SR_WIN_LONG", "80"))
        for tf in ("5m", "15m", "1h", "4h", "1d"):
            frame = market.frames.get(tf)
            if frame is None:
                continue
            highs = pd.Series(frame.highs)
            lows = pd.Series(frame.lows)
            r1f = highs.rolling(win_short).max().shift(1)
            r2f = highs.rolling(win_long).max().shift(1)
            s1f = lows.rolling(win_short).min().shift(1)
            s2f = lows.rolling(win_long).min().shift(1)
            pos = np.maximum(market.completed_positions(tf), 0)
            r1 = r1f.to_numpy(float)[pos]
            r2 = r2f.to_numpy(float)[pos]
            s1 = s1f.to_numpy(float)[pos]
            s2 = s2f.to_numpy(float)[pos]
            price = c
            # R1/S1: nearest extreme on each side of price.
            above = np.where(np.isfinite(r1) & (r1 > price), r1, np.inf)
            below = np.where(np.isfinite(s1) & (s1 < price), s1, -np.inf)
            near_r = np.where(np.isfinite(above), above, r2)
            near_s = np.where(np.isfinite(below), below, s2)
            band = 0.0035
            dist_r = np.abs(near_r - price) / np.maximum(price, 1e-9)
            dist_s = np.abs(price - near_s) / np.maximum(price, 1e-9)
            label = np.where((dist_r <= band) & (dist_r <= dist_s), "R1",
                             np.where(dist_s <= band, "S1", ""))
            sr_arrays[tf] = {"label": label, "r1": near_r, "r2": r2,
                             "s1": near_s, "s2": s2}
    except Exception:
        sr_arrays = {}
    out["sr"] = sr_arrays

    out["ts"] = ts
    # ---- v14.10 beta S/R trigger/proximity tables (causal) ----
    _beta_sr_vectors(out)
    return out



def _sr_quality(label: str) -> float:
    return {"R2": 1.35, "S2": 1.2, "R1": 0.9, "S1": 1.0,
            "R3": 0.8, "S3": 0.8}.get(str(label), 1.0)


def _supertrend_dir(high, low, close, period: int = 10, mult: float = 3.0):
    """Classic Supertrend direction (+1 bullish, -1 bearish)."""
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    close = np.asarray(close, dtype=float)
    n = len(close)
    if n == 0:
        return np.zeros(0)
    prev_close = np.r_[np.nan, close[:-1]]
    tr = np.nanmax(np.vstack([high - low,
                              np.abs(high - prev_close),
                              np.abs(low - prev_close)]), axis=0)
    atr = pd.Series(tr).rolling(period).mean().to_numpy(float)
    hl2 = (high + low) / 2.0
    upper = hl2 + mult * atr
    lower = hl2 - mult * atr
    final_u = upper.copy()
    final_l = lower.copy()
    direction = np.ones(n, dtype=np.int8)
    for i in range(1, n):
        if not np.isfinite(atr[i]):
            direction[i] = direction[i - 1]
            continue
        if close[i] > final_u[i - 1]:
            direction[i] = 1
        elif close[i] < final_l[i - 1]:
            direction[i] = -1
        else:
            direction[i] = direction[i - 1]
        final_u[i] = upper[i] if (upper[i] < final_u[i - 1] or direction[i - 1] < 0) else final_u[i - 1]
        final_l[i] = lower[i] if (lower[i] > final_l[i - 1] or direction[i - 1] > 0) else final_l[i - 1]
    return direction


def _order_block_levels(o, h, l, c):
    """Nearest bullish-OB support / bearish-OB resistance per TF candle."""
    m = len(c)
    sup = np.full(m, np.nan)
    res = np.full(m, np.nan)
    if m < 3:
        return sup, res
    body = np.abs(c - o)
    rng = h - l + 1e-9
    strong = body > 0.6 * rng
    bull = None
    bear = None
    for i in range(2, m):
        # The strong candle is i-1; the order block is the candle before it.
        if strong[i - 1] and c[i - 1] > o[i - 1] and c[i - 2] < o[i - 2]:
            bull = (float(min(o[i - 2], c[i - 2])), float(max(o[i - 2], c[i - 2])))
        if strong[i - 1] and c[i - 1] < o[i - 1] and c[i - 2] > o[i - 2]:
            bear = (float(min(o[i - 2], c[i - 2])), float(max(o[i - 2], c[i - 2])))
        if bull is not None:
            sup[i] = bull[0]
        if bear is not None:
            res[i] = bear[1]
    return sup, res


def _tf_completed_arrays(market, tf: str) -> dict:
    """Project completed TF candles and their indicators onto every 1m bar."""
    frame = market.frames.get(tf)
    if frame is None:
        return {}
    pos = np.maximum(market.completed_positions(tf), 0)
    prev_pos = np.maximum(pos - 1, 0)
    o = frame.opens[pos]
    h = frame.highs[pos]
    l = frame.lows[pos]
    c = frame.closes[pos]
    prev_c = frame.closes[prev_pos]
    s_close = pd.Series(frame.closes)
    cand = pd.DataFrame({"open": frame.opens, "high": frame.highs,
                         "low": frame.lows, "close": frame.closes})
    e20 = s_close.ewm(span=20, adjust=False).mean().to_numpy(float)[pos]
    e50 = s_close.ewm(span=50, adjust=False).mean().to_numpy(float)[pos]
    delta = s_close.diff()
    gain = delta.where(delta > 0, 0.0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(14).mean()
    rsi_tf = (100.0 - 100.0 / (1.0 + gain / (loss + 1e-9))).to_numpy(float)[pos]
    tr = pd.concat([cand["high"] - cand["low"],
                    (cand["high"] - cand["close"].shift(1)).abs(),
                    (cand["low"] - cand["close"].shift(1)).abs()], axis=1).max(axis=1)
    atr_series = tr.rolling(14).mean()
    atr_tf = atr_series.to_numpy(float)[pos]
    st_tf = _supertrend_dir(frame.highs, frame.lows, frame.closes)[pos]
    # Indicator-specific S/R ladders (all computed on the TF, then projected).
    boll_mean = s_close.rolling(20).mean()
    boll_sd = s_close.rolling(20).std()
    boll_s = (boll_mean - 2.0 * boll_sd).to_numpy(float)[pos]
    boll_r = (boll_mean + 2.0 * boll_sd).to_numpy(float)[pos]
    don_s = pd.Series(frame.lows).rolling(20).min().shift(1).to_numpy(float)[pos]
    don_r = pd.Series(frame.highs).rolling(20).max().shift(1).to_numpy(float)[pos]
    ema_s = np.where(e20 > e50, e20, np.nan)
    ema_r = np.where(e20 <= e50, e20, np.nan)
    prev_h = pd.Series(frame.highs).shift(1).to_numpy(float)
    prev_l = pd.Series(frame.lows).shift(1).to_numpy(float)
    prev_cl = pd.Series(frame.closes).shift(1).to_numpy(float)
    p = (prev_h + prev_l + prev_cl) / 3.0
    piv_s = (2.0 * p - prev_h)[pos]
    piv_r = (2.0 * p - prev_l)[pos]
    vol = pd.Series(frame.volumes)
    tp = (pd.Series(frame.highs) + pd.Series(frame.lows) + s_close) / 3.0
    vwap_full = (tp * vol).cumsum() / vol.cumsum()
    vwap = vwap_full.to_numpy(float)[pos]
    vwap_s = vwap - atr_tf
    vwap_r = vwap + atr_tf
    swing_s = pd.Series(frame.lows).rolling(20).min().to_numpy(float)[pos]
    swing_r = pd.Series(frame.highs).rolling(20).max().to_numpy(float)[pos]
    ob_s, ob_r = _order_block_levels(frame.opens, frame.highs,
                                     frame.lows, frame.closes)
    # Exclude the candle being evaluated: a liquidity sweep pierces a *prior*
    # swing extreme, then closes back inside. Including the current candle made
    # SWEEP mathematically impossible.
    swing_lo = (pd.Series(frame.lows).rolling(12).min().shift(1)
                .to_numpy(float)[pos])
    swing_hi = (pd.Series(frame.highs).rolling(12).max().shift(1)
                .to_numpy(float)[pos])
    return {
        "open": o, "high": h, "low": l, "close": c, "prev_close": prev_c,
        "e20": e20, "e50": e50, "rsi": rsi_tf, "atr": atr_tf,
        "supertrend": st_tf, "volume": frame.volumes[pos],
        "boll_s": boll_s, "boll_r": boll_r,
        "don_s": don_s, "don_r": don_r,
        "ema_s": ema_s, "ema_r": ema_r,
        "piv_s": piv_s, "piv_r": piv_r,
        "vwap_s": vwap_s, "vwap_r": vwap_r,
        "swing_s": swing_s, "swing_r": swing_r,
        "ob_s": ob_s[pos], "ob_r": ob_r[pos],
        "swing_lo": swing_lo, "swing_hi": swing_hi,
        "new_bar": np.r_[True, pos[1:] != pos[:-1]],
    }


_ENTRY_CODES = {"BOUNCE": 1, "BREAKOUT": 2, "RETEST": 3,
                "FAKEOUT": 4, "SWEEP": 5}


def _classify_vectors(a: dict) -> tuple:
    """Vectorised equivalent of ``_sr_entries.classify`` for one level set."""
    o, h, l, c = a["open"], a["high"], a["low"], a["close"]
    prev_c = a["prev_close"]
    support, resistance, atr_arr = a["support"], a["resistance"], a["atr"]
    n = len(c)
    body = np.abs(c - o)
    rng = h - l + 1e-9
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    safe_atr = np.where(np.isfinite(atr_arr) & (atr_arr > 0), atr_arr, np.nan)
    ds = np.abs(c - support) / safe_atr
    dr = np.abs(c - resistance) / safe_atr
    near = np.fmin(ds, dr)
    near = np.where(np.isfinite(near), near, 99.0)
    valid = near <= 1.2
    sup_ok = np.isfinite(support)
    res_ok = np.isfinite(resistance)
    swing_lo = a.get("swing_lo")
    swing_hi = a.get("swing_hi")

    side = np.zeros(n, dtype=np.int8)
    etype = np.zeros(n, dtype=np.int8)

    def paint(mask, s, code):
        if mask is None:
            return
        mask = np.asarray(mask, dtype=bool) & valid
        side[mask] = s
        etype[mask] = code

    # Lowest priority first; later paints overwrite.
    # FAKEOUT: pierce the level, then close back on the original side.
    paint(res_ok & (h > resistance * 1.001) & (c < o) & (near <= 1.0),
          -1, _ENTRY_CODES["FAKEOUT"])
    paint(sup_ok & (l < support * 0.999) & (c > o) & (near <= 1.0),
          1, _ENTRY_CODES["FAKEOUT"])
    paint(sup_ok & (lower >= body * 1.05) & (c >= o) & (near <= 0.9),
          1, _ENTRY_CODES["BOUNCE"])
    paint(res_ok & (upper >= body * 1.05) & (c <= o) & (near <= 0.9),
          -1, _ENTRY_CODES["BOUNCE"])
    paint(sup_ok & (l <= support * 1.002) & (c > o) & (near <= 1.0),
          1, _ENTRY_CODES["RETEST"])
    paint(res_ok & (h >= resistance * 0.998) & (c < o) & (near <= 1.0),
          -1, _ENTRY_CODES["RETEST"])
    paint((c > prev_c) & (body / rng > 0.5) & (near <= 0.8),
          1, _ENTRY_CODES["BREAKOUT"])
    paint((c < prev_c) & (body / rng > 0.5) & (near <= 0.8),
          -1, _ENTRY_CODES["BREAKOUT"])
    if swing_lo is not None:
        paint((l < swing_lo * 0.999) & (c > o) & (near <= 1.05),
              1, _ENTRY_CODES["SWEEP"])
    if swing_hi is not None:
        paint((h > swing_hi * 1.001) & (c < o) & (near <= 1.05),
              -1, _ENTRY_CODES["SWEEP"])

    trig = etype > 0
    prox = np.where(trig, np.clip(50.0 + (body / rng) * 40.0, -99.0, 120.0),
                    -100.0)
    # Only the first 1m bar after a new completed TF candle fires, so a stale
    # candle does not open the same shadow trade every minute.
    fresh = a.get("new_bar")
    if fresh is not None:
        trig &= fresh
        prox = np.where(trig, prox, -100.0)
        side = np.where(trig, side, 0)
        etype = np.where(trig, etype, 0)
    return trig, prox, side.astype(np.int8), etype.astype(np.int8)


# strategy key -> (timeframe, support field, resistance field)
_SR_STRATEGY_LEVELS = {
    "SR_BOLL_5M": ("5m", "boll_s", "boll_r"),
    "SR_BOLL_15M": ("15m", "boll_s", "boll_r"),
    "SR_BOLL_1H": ("1h", "boll_s", "boll_r"),
    "SR_BOLL_4H": ("4h", "boll_s", "boll_r"),
    "SR_DONCHIAN_5M": ("5m", "don_s", "don_r"),
    "SR_DONCHIAN_1H": ("1h", "don_s", "don_r"),
    "SR_EMA_15M": ("15m", "ema_s", "ema_r"),
    "SR_EMA_1H": ("1h", "ema_s", "ema_r"),
    "SR_EMA_4H": ("4h", "ema_s", "ema_r"),
    "SR_PIVOT_15M": ("15m", "piv_s", "piv_r"),
    "SR_PIVOT_1H": ("1h", "piv_s", "piv_r"),
    "SR_SWING_4H": ("4h", "swing_s", "swing_r"),
    "SR_ORDERBLOCK_4H": ("4h", "ob_s", "ob_r"),
    "SR_VWAP_1H": ("1h", "vwap_s", "vwap_r"),
    "SR_VWAP_4H": ("4h", "vwap_s", "vwap_r"),
}


def _beta_sr_vectors(out: dict) -> None:
    """Populate trigger/side/entry-type vectors for every SR_* strategy.

    Each strategy's own support/resistance indicator is evaluated on its locked
    timeframe using completed candles only. The resulting side is stored so the
    replay dispatches long and short setups exactly as the live plugin does.
    """
    market = out.get("_market")
    if market is None:
        return
    trig = out.setdefault("triggers", {})
    prox = out.setdefault("prox", {})
    sides = out.setdefault("sides", {})
    etypes = out.setdefault("entry_types", {})
    by_tf = {}
    for key, (tf, sup_field, res_field) in _SR_STRATEGY_LEVELS.items():
        a = by_tf.get(tf)
        if a is None:
            a = _tf_completed_arrays(market, tf)
            by_tf[tf] = a
            if a:
                out[f"tf_{tf}_atr"] = a["atr"]
                out[f"tf_{tf}_rsi"] = a["rsi"]
                out[f"tf_{tf}_st"] = a["supertrend"]
                out[f"tf_{tf}_vol"] = a["volume"]
        if not a:
            continue
        view = dict(a)
        view["support"] = a[sup_field]
        view["resistance"] = a[res_field]
        t, p, s, e = _classify_vectors(view)
        trig[key] = t
        prox[key] = p
        sides[key] = s
        etypes[key] = e


def _numeric_arrays(cache: dict) -> dict:
    out = {}
    for k, v in cache.items():
        if isinstance(v, dict):
            continue
        arr = np.asarray(v)
        if arr.dtype.kind in "biuf":
            out[k] = arr
    for k, v in cache["prox"].items():
        out[f"prox__{k}"] = np.asarray(v, dtype=float)
    for k, v in cache["triggers"].items():
        out[f"trig__{k}"] = np.asarray(v, dtype=np.int8)
    for k, v in (cache.get("sides") or {}).items():
        out[f"side__{k}"] = np.asarray(v, dtype=np.int8)
    for k, v in (cache.get("entry_types") or {}).items():
        out[f"etype__{k}"] = np.asarray(v, dtype=np.int8)
    for tf, table in (cache.get("sr") or {}).items():
        for field_name, arr in table.items():
            a = np.asarray(arr)
            if a.dtype.kind in "biufUO":
                out[f"sr__{tf}__{field_name}"] = a
    return out


def save_cache(cache: dict, path: str) -> None:
    np.savez_compressed(path, **_numeric_arrays(cache))


def load_cache(path: str, keys=None) -> dict:
    """Load the feature cache, optionally restricting it to runtime columns.

    ``keys`` may contain top-level names, ``prox__NAME`` and ``trig__NAME``.
    Restricting the load keeps the live-server replay footprint small; a
    one-year all-column cache is ~307 MB once decompressed.
    """
    z = np.load(path, allow_pickle=False)
    if keys is None:
        out = {k: z[k] for k in z.files if "__" not in k}
        out["sr"] = {}
        for k in z.files:
            if k.startswith("sr__"):
                _, tf, field_name = k.split("__", 2)
                out["sr"].setdefault(tf, {})[field_name] = z[k]
        out["prox"] = {k.split("__", 1)[1]: z[k] for k in z.files if k.startswith("prox__")}
        out["triggers"] = {k.split("__", 1)[1]: z[k].astype(bool) for k in z.files if k.startswith("trig__")}
        out["sides"] = {k.split("__", 1)[1]: z[k].astype(np.int8) for k in z.files if k.startswith("side__")}
        out["entry_types"] = {k.split("__", 1)[1]: z[k].astype(np.int8) for k in z.files if k.startswith("etype__")}
        return out

    wanted = set(keys)
    out = {}
    out["sr"] = {}
    for k in z.files:
        if k.startswith("sr__"):
            _, tf, field_name = k.split("__", 2)
            out["sr"].setdefault(tf, {})[field_name] = z[k]
    prox = {}
    triggers = {}
    sides = {}
    etypes = {}
    for k in z.files:
        if k.startswith("prox__"):
            name = k.split("__", 1)[1]
            if k in wanted or name in wanted:
                prox[name] = z[k]
        elif k.startswith("trig__"):
            name = k.split("__", 1)[1]
            if k in wanted or name in wanted:
                triggers[name] = z[k].astype(bool)
        elif k.startswith("side__"):
            name = k.split("__", 1)[1]
            if k in wanted or name in wanted:
                sides[name] = z[k].astype(np.int8)
        elif k.startswith("etype__"):
            name = k.split("__", 1)[1]
            if k in wanted or name in wanted:
                etypes[name] = z[k].astype(np.int8)
        elif k in wanted:
            out[k] = z[k]
    out["prox"] = prox
    out["triggers"] = triggers
    out["sides"] = sides
    out["entry_types"] = etypes
    return out
