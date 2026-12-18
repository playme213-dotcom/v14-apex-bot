"""Focused tests for the 30m KDJ peak-exhaustion strategy plugin."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategies.kdj_peak_exhaustion import (
    KDJPeakExhaustion,
    META,
    _entry_ready,
    _ema,
    _episode_features,
    _features,
    _kdj,
    _rsi,
)


BASE_TS = 1_700_000_000 - (1_700_000_000 % 14_400)


def _bucket_frame(closes: np.ndarray) -> pd.DataFrame:
    close = np.asarray(closes, dtype=float)
    return pd.DataFrame({
        "timestamp": BASE_TS + np.arange(len(close)) * 1800,
        "open": close,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "volume": np.ones(len(close), dtype=float),
    })


def _minute_frame(bucket_frame: pd.DataFrame) -> pd.DataFrame:
    minute_offsets = np.arange(30, dtype=np.int64) * 60
    timestamps = (bucket_frame["timestamp"].to_numpy(np.int64)[:, None]
                  + minute_offsets[None, :]).reshape(-1)
    columns = {
        column: np.repeat(bucket_frame[column].to_numpy(float), 30)
        for column in ("open", "high", "low", "close", "volume")
    }
    return pd.DataFrame({"timestamp": timestamps, **columns})


def _exhaustion_closes() -> np.ndarray:
    return np.r_[np.linspace(200.0, 120.0, 80), np.linspace(121.0, 140.0, 8)]


def _four_hour_frame(frame_30m: pd.DataFrame) -> pd.DataFrame:
    closes = frame_30m["close"].to_numpy(float)
    count = int(np.ceil(len(closes) / 8.0))
    closes_4h = np.array([
        closes[min((index + 1) * 8, len(closes)) - 1]
        for index in range(count)
    ])
    return pd.DataFrame({
        "timestamp": BASE_TS + np.arange(count, dtype=np.int64) * 14_400,
        "close": closes_4h,
    })


def test_metadata_contract() -> None:
    assert META.key == "KDJ_PEAK_EXHAUSTION"
    assert META.name == "KDJ Peak Exhaustion"
    assert META.tier == 1
    assert META.weight == 78
    assert META.timeframe == "30m"
    assert META.confirm_timeframes == ("4h",)
    assert META.tp1_r == 1.8
    assert META.tp2_r == 3.2
    assert META.time_stop_min == 360.0
    assert META.default_enabled is False


def test_kdj_matches_exact_formula() -> None:
    frame = _bucket_frame(np.linspace(100.0, 130.0, 24))
    low9 = frame["low"].rolling(9).min()
    high9 = frame["high"].rolling(9).max()
    rsv = (frame["close"] - low9) / (high9 - low9 + 1e-9) * 100.0
    expected_k = rsv.ewm(alpha=1 / 3, adjust=False).mean()
    expected_d = expected_k.ewm(alpha=1 / 3, adjust=False).mean()
    expected_j = (3.0 * expected_k - 2.0 * expected_d).to_numpy(float)
    assert np.allclose(_kdj(frame), expected_j, equal_nan=True)


def test_exact_peak_band_acceptance_and_rejection() -> None:
    context = np.ones(3, dtype=bool)
    accepted, accepted_proximity = _episode_features(
        np.array([100.0, 95.0]), context[:2])
    rejected, _ = _episode_features(
        np.array([100.0, 94.999]), context[:2])
    new_high, _ = _episode_features(
        np.array([100.0, 105.0, 99.75]), context)

    assert accepted.tolist() == [False, True]
    assert rejected.tolist() == [False, False]
    assert new_high.tolist() == [False, False, True]
    assert 95.0 <= accepted_proximity[1] <= 100.0


def test_one_trigger_per_episode_until_reset_below_seventy() -> None:
    values = np.array([100.0, 96.0, 70.0, 100.0, 95.0,
                       69.0, 100.0, 95.0])
    triggered, proximity = _episode_features(values, np.ones(len(values), dtype=bool))

    assert np.flatnonzero(triggered).tolist() == [1, 7]
    assert np.all(np.isfinite(proximity))
    assert np.all((proximity >= -100.0) & (proximity <= 120.0))


def test_completed_four_hour_bearish_context_filter() -> None:
    frame_30m = _bucket_frame(_exhaustion_closes())
    frame_4h_bearish = _four_hour_frame(frame_30m)
    frame_4h_bullish = frame_4h_bearish.copy()
    frame_4h_bullish["close"] = np.linspace(
        100.0, 200.0, len(frame_4h_bullish))

    bearish_ema20 = _ema(frame_4h_bearish["close"].to_numpy(float), 20)
    bearish_ema50 = _ema(frame_4h_bearish["close"].to_numpy(float), 50)
    bullish_ema20 = _ema(frame_4h_bullish["close"].to_numpy(float), 20)
    bullish_ema50 = _ema(frame_4h_bullish["close"].to_numpy(float), 50)

    triggers_bearish, _ = _features(frame_30m, frame_4h_bearish)
    triggers_bullish, _ = _features(frame_30m, frame_4h_bullish)

    assert bearish_ema20[-1] < bearish_ema50[-1]
    assert bullish_ema20[-1] > bullish_ema50[-1]
    assert triggers_bearish.any()
    assert not triggers_bullish.any()


def test_vector_alignment_and_evaluate_parity() -> None:
    frame_30m = _bucket_frame(_exhaustion_closes())
    frame_1m = _minute_frame(frame_30m)
    plugin = KDJPeakExhaustion()

    vectors = plugin.vectorize(frame_1m)
    assert len(vectors["trigger"]) == len(frame_1m)
    assert len(vectors["proximity"]) == len(frame_1m)
    assert vectors["trigger"].dtype == bool
    assert np.all(np.isfinite(vectors["proximity"]))
    assert np.all((vectors["proximity"] >= -100.0)
                  & (vectors["proximity"] <= 120.0))
    assert np.all(vectors["proximity"][:29] == -100.0)

    trigger_rows = np.flatnonzero(vectors["trigger"])
    assert trigger_rows.tolist() == [86 * 30 + 29]
    trigger_row = int(trigger_rows[0])
    assert not vectors["trigger"][trigger_row - 1]
    assert not vectors["trigger"][trigger_row + 1]
    assert 95.0 <= vectors["proximity"][trigger_row] <= 100.0

    full_signal = plugin.evaluate(frame_1m, None, None, {})
    assert full_signal.trigger == bool(vectors["trigger"][-1])

    through_trigger = frame_1m.iloc[:trigger_row + 1].reset_index(drop=True)
    trigger_vectors = plugin.vectorize(through_trigger)
    trigger_signal = plugin.evaluate(through_trigger, None, None, {})
    assert bool(trigger_vectors["trigger"][-1]) is True
    assert trigger_signal.trigger == bool(trigger_vectors["trigger"][-1])
    assert np.isclose(
        trigger_signal.proximity_pct,
        trigger_vectors["proximity"][-1],
    )


def test_warmup_rows_are_disabled_and_negative_hundred() -> None:
    values = np.r_[np.full(8, np.nan), 90.0, 85.0]
    triggered, proximity = _episode_features(values, np.ones(len(values), dtype=bool))

    assert not triggered[:8].any()
    assert np.all(proximity[:8] == -100.0)
    assert np.all(np.isfinite(proximity))


def test_entry_guard_requires_rsi_above_sixty() -> None:
    close = np.array([100.0 if index % 2 == 0 else 98.0
                      for index in range(30)], dtype=float)
    frame = _bucket_frame(close)

    assert float(_rsi(close)[-1]) == 50.0
    assert not bool(_entry_ready(frame)[-1])


def test_entry_guard_blocks_chased_drop() -> None:
    rising = np.arange(1.0, 101.0)
    fresh_frame = _bucket_frame(rising)
    chased_close = np.r_[rising, 92.0]
    chased_frame = _bucket_frame(chased_close)

    assert bool(_entry_ready(fresh_frame)[-1])
    assert float(_rsi(chased_close)[-1]) > 60.0
    assert not bool(_entry_ready(chased_frame)[-1])


def test_vectorize_does_not_require_sim_gold_features(monkeypatch) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "sim.gold_features", None)
    frame_30m = _bucket_frame(_exhaustion_closes())
    frame_1m = _minute_frame(frame_30m)

    vectors = KDJPeakExhaustion().vectorize(frame_1m)

    assert vectors["trigger"].dtype == bool
    assert np.all(np.isfinite(vectors["proximity"]))
