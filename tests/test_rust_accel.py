"""Parity checks for the optional Rust market-feature kernel."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import live.slot_engine as slot_engine
from live.rust_accel import (
    RUST_KDJ_ACTIVE,
    RUST_ACTIVE,
    _python_kdj_peak_exhaustion,
    kdj_peak_exhaustion,
    _python_market_features,
    market_features,
)


def _frame(rows: int = 240) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    index = np.arange(rows, dtype=np.float64)
    close = 100.0 + 0.04 * index + np.sin(index / 9.0) * 3.0
    close += rng.normal(0.0, 0.35, rows)
    high = close + rng.uniform(0.15, 1.4, rows)
    low = close - rng.uniform(0.15, 1.4, rows)
    high = np.maximum(high, np.maximum(close, low))
    low = np.minimum(low, np.minimum(close, high))
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close})


def _legacy_features(frame: pd.DataFrame) -> tuple[float, float, float, float, float]:
    d = frame.iloc[:-1]
    c = d["close"].astype(float)
    h = d["high"].astype(float)
    l = d["low"].astype(float)
    n = len(c)
    delta = c.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.rolling(14, min_periods=14).mean()
    avg_loss = loss.rolling(14, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    rsi_val = float(rsi.iloc[-1]) if n >= 15 and pd.notna(rsi.iloc[-1]) else 50.0
    hl2 = (h + l) / 2.0
    tr = pd.Series(np.maximum(
        np.maximum(h - l, np.abs(h - np.r_[np.nan, c[:-1]])),
        np.abs(l - np.r_[np.nan, c[:-1]])), index=d.index)
    atr_s = tr.rolling(14, min_periods=14).mean()
    basic_upper = hl2 + 3.0 * atr_s
    basic_lower = hl2 - 3.0 * atr_s
    final_upper = pd.Series(np.nan, index=d.index)
    final_lower = pd.Series(np.nan, index=d.index)
    direction = pd.Series(1, index=d.index, dtype=float)
    for index in range(14, n):
        prev_upper = (final_upper.iloc[index - 1]
                      if pd.notna(final_upper.iloc[index - 1])
                      else basic_upper.iloc[index - 1])
        prev_lower = (final_lower.iloc[index - 1]
                      if pd.notna(final_lower.iloc[index - 1])
                      else basic_lower.iloc[index - 1])
        prev_close = c.iloc[index - 1]
        final_upper.iloc[index] = (
            basic_upper.iloc[index]
            if basic_upper.iloc[index] < prev_upper or prev_close > prev_upper
            else prev_upper)
        final_lower.iloc[index] = (
            basic_lower.iloc[index]
            if basic_lower.iloc[index] > prev_lower or prev_close < prev_lower
            else prev_lower)
        if direction.iloc[index - 1] == 1:
            direction.iloc[index] = (
                -1 if c.iloc[index] < final_lower.iloc[index] else 1)
        else:
            direction.iloc[index] = (
                1 if c.iloc[index] > final_upper.iloc[index] else -1)
    st_dir = float(direction.iloc[-1]) if n > 14 else 1.0
    ema = c.ewm(span=20, adjust=False).mean()
    ema_val = (float(ema.iloc[-1]) if n >= 20 and pd.notna(ema.iloc[-1])
               else float(c.iloc[-1]))
    up = h.diff()
    down = l.diff().abs()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=d.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=d.index)
    tr14 = tr.rolling(14, min_periods=14).sum()
    plus_di = 100 * (plus_dm.rolling(14, min_periods=14).sum()
                     / tr14.replace(0, np.nan))
    minus_di = 100 * (minus_dm.rolling(14, min_periods=14).sum()
                      / tr14.replace(0, np.nan))
    dx = 100 * ((plus_di - minus_di).abs()
                / (plus_di + minus_di).replace(0, np.nan))
    adx = dx.rolling(14, min_periods=14).mean()
    adx_val = (float(adx.iloc[-1]) if n >= 28 and pd.notna(adx.iloc[-1])
               else 0.0)
    atr_val = float(atr_s.iloc[-1])
    return rsi_val, st_dir, ema_val, adx_val, atr_val


def _assert_features_close(actual, expected) -> None:
    assert actual == pytest.approx(expected, rel=1e-12, abs=1e-12)


def test_python_fallback_matches_legacy_pandas_features() -> None:
    frame = _frame()
    d = frame.iloc[:-1]
    actual = _python_market_features(
        d["high"].to_numpy(), d["low"].to_numpy(), d["close"].to_numpy())
    _assert_features_close(actual, _legacy_features(frame))


@pytest.mark.skipif(not RUST_ACTIVE, reason="v14_core extension is not installed")
def test_rust_kernel_matches_legacy_pandas_features() -> None:
    frame = _frame()
    d = frame.iloc[:-1]
    actual = market_features(
        d["high"].to_numpy(), d["low"].to_numpy(), d["close"].to_numpy())
    _assert_features_close(actual, _legacy_features(frame))


def test_bearish_score_keeps_legacy_score_semantics() -> None:
    frame = _frame()
    score, breakdown = slot_engine.PluginSlotEngine._bearish_score(frame)
    rsi_val, st_dir, ema_val, adx_val, _atr_val = _legacy_features(frame)
    d = frame.iloc[:-1]
    c = d["close"].astype(float)
    o = d["open"].astype(float)
    h = d["high"].astype(float)
    rsi_score = (50.0 - rsi_val) / 50.0 * 30.0 if rsi_val < 50.0 else 0.0
    st_score = 25.0 if st_dir < 0 else 0.0
    ema_bearish = 1 if float(c.iloc[-1]) < ema_val else 0
    ema_score = 15.0 if ema_bearish else 0.0
    adx_score = min(adx_val, 30.0) if adx_val >= 20.0 else 0.0
    drop_pct = ((float(c.iloc[-11]) - float(c.iloc[-1]))
                / float(c.iloc[-11]) * 100.0)
    drop_score = min(max(drop_pct, 0.0), 10.0)
    recent_high = float(h.tail(20).max())
    bars_since_high = len(h) - 1 - int(h.tail(20).idxmax())
    dist_from_high = (recent_high - float(c.iloc[-1])) / recent_high * 100.0
    peak_score = (15.0 if (0.0 <= dist_from_high <= 5.0
                          and bars_since_high <= 5
                          and float(c.iloc[-1]) < float(o.iloc[-1])) else 0.0)
    expected = round(min(rsi_score + st_score + ema_score + adx_score
                         + drop_score + peak_score, 100.0), 2)
    assert score == expected
    assert breakdown["rsi"] == round(rsi_val, 2)
    assert breakdown["st"] == int(st_dir)
    assert breakdown["ema"] == ema_bearish
    assert breakdown["adx"] == round(adx_val, 2)
    assert breakdown["drop"] == round(drop_pct, 3)


def test_market_features_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError):
        _python_market_features([1.0], [1.0, 2.0], [1.0])
    if RUST_ACTIVE:
        with pytest.raises(ValueError):
            market_features([1.0], [1.0, 2.0], [1.0])


@pytest.mark.skipif(not RUST_KDJ_ACTIVE, reason="Rust KDJ kernel is not installed")
def test_rust_kdj_peak_exhaustion_matches_python_fallback() -> None:
    frame = _frame(360)
    high = frame["high"].to_numpy()
    low = frame["low"].to_numpy()
    close = frame["close"].to_numpy()

    expected_j, expected_triggers, expected_proximity = _python_kdj_peak_exhaustion(
        high, low, close)
    actual_j, actual_triggers, actual_proximity = kdj_peak_exhaustion(
        high, low, close)

    np.testing.assert_allclose(actual_j, expected_j, rtol=1e-12, atol=1e-12,
                               equal_nan=True)
    np.testing.assert_array_equal(actual_triggers, expected_triggers)
    np.testing.assert_allclose(actual_proximity, expected_proximity,
                               rtol=1e-12, atol=1e-12, equal_nan=True)


@pytest.mark.skipif(not RUST_KDJ_ACTIVE, reason="Rust KDJ kernel is not installed")
def test_rust_kdj_peak_exhaustion_keeps_one_trigger_per_episode() -> None:
    close = np.concatenate([
        np.linspace(100.0, 130.0, 24),
        np.linspace(129.8, 118.0, 24),
        np.linspace(118.0, 127.0, 24),
        np.linspace(126.8, 108.0, 24),
    ])
    high = close + 0.25
    low = close - 0.25

    j_values, triggers, proximity = kdj_peak_exhaustion(high, low, close)
    assert np.isfinite(j_values).any()
    assert np.all(np.isfinite(proximity))
    assert np.all((proximity >= -100.0) & (proximity <= 120.0))
    assert triggers.sum() >= 1.0
    fired = np.flatnonzero(triggers > 0.5)
    for index in fired:
        assert j_values[index] >= 80.0
        assert 0.95 * np.nanmax(j_values[: index + 1]) <= j_values[index] + 1e-9
    reset_positions = np.flatnonzero(j_values < 70.0)
    assert len(reset_positions) >= 1
