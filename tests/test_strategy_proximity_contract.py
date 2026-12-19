"""Focused proximity contract tests for calibrated floors and sentinels."""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategies.cvd_accel_sniper import CVDAccelSniper, _features as cvd_features
from live.strategies.donchian_fail import DonchianFailure, _features as donchian_features
from live.strategies.kdj_peak_exhaustion import (
    _episode_features as kdj_episode_features,
    _features as kdj_features,
)
from live.strategies.prop_vwas import PropVwas, _features as prop_vwas_features
from live.strategies.taker_delta_burst import TakerDeltaBurst, _features as taker_features
from live.strategy_api import clip_proximity, latest_short_proximity
from sim.feature_cache import CACHE_SCHEMA, build_feature_cache


def _ohlcv_frame(
    rows: int,
    *,
    open_: float = 100.0,
    high: float = 101.0,
    low: float = 99.0,
    close: float = 100.0,
    volume: float = 100.0,
) -> pd.DataFrame:
    return pd.DataFrame({
        "timestamp": 1_700_000_000 + np.arange(rows, dtype=np.int64) * 60,
        "open": np.full(rows, open_, dtype=float),
        "high": np.full(rows, high, dtype=float),
        "low": np.full(rows, low, dtype=float),
        "close": np.full(rows, close, dtype=float),
        "volume": np.full(rows, volume, dtype=float),
    })


def test_clip_proximity_preserves_sentinel_and_separates_calibrated_floor() -> None:
    assert clip_proximity(np.nan) == -100.0
    assert clip_proximity(np.inf) == -100.0
    assert clip_proximity(-100.0) == -100.0
    assert clip_proximity(-99.0) == -99.0
    assert clip_proximity(-1_000.0) == -99.0
    assert clip_proximity(250.0) == 120.0
    assert clip_proximity(95.0) == 95.0
    assert latest_short_proximity(np.array([np.nan])) == -100.0
    assert latest_short_proximity(np.array([-99.0])) == -99.0


def test_cvd_and_taker_saturation_hit_calibrated_floor() -> None:
    frame = _ohlcv_frame(20)
    frame.loc[18, ["open", "high", "low", "close"]] = [99.0, 101.0, 99.0, 101.0]

    cvd_trigger, cvd_proximity = cvd_features(frame)
    taker_trigger, taker_proximity = taker_features(frame)

    assert not bool(cvd_trigger[-1])
    assert not bool(taker_trigger[-1])
    assert float(cvd_proximity[-1]) == -99.0
    assert float(taker_proximity[-1]) == -99.0
    assert CVDAccelSniper().evaluate(None, None, frame, {}).proximity_pct == -99.0
    assert TakerDeltaBurst().evaluate(None, None, frame, {}).proximity_pct == -99.0


def test_donchian_and_prop_vwas_saturation_hit_calibrated_floor() -> None:
    donchian = _ohlcv_frame(25, open_=99.5, high=100.0, low=99.0,
                            close=99.5, volume=10.0)
    donchian.loc[23, ["open", "high", "low", "close"]] = [49.0, 50.0, 48.0, 49.0]

    donchian_trigger, donchian_proximity = donchian_features(donchian)
    assert not bool(donchian_trigger[-1])
    assert float(donchian_proximity[-1]) == -99.0
    assert DonchianFailure().evaluate(None, donchian, None, {}).proximity_pct == -99.0

    vwas = _ohlcv_frame(25, open_=100.0, high=100.5, low=99.5,
                        close=100.0, volume=1.0)
    vwas.loc[23, ["high", "low", "volume"]] = [200.0, 0.0, 1000.0]

    vwas_trigger, vwas_proximity = prop_vwas_features(vwas)
    assert not bool(vwas_trigger[-1])
    assert float(vwas_proximity[-1]) == -99.0
    assert PropVwas().evaluate(None, None, vwas, {}).proximity_pct == -99.0


def test_insufficient_or_missing_strategy_data_remains_sentinel() -> None:
    too_short_15m = _ohlcv_frame(2)
    too_short_5m = _ohlcv_frame(10)
    too_short_vwas = _ohlcv_frame(5)

    assert CVDAccelSniper().evaluate(None, None, too_short_15m, {}).proximity_pct == -100.0
    assert TakerDeltaBurst().evaluate(None, None, too_short_15m, {}).proximity_pct == -100.0
    assert DonchianFailure().evaluate(None, too_short_5m, None, {}).proximity_pct == -100.0
    assert PropVwas().evaluate(None, None, too_short_vwas, {}).proximity_pct == -100.0


def test_cache_obi_proxies_saturate_to_floor_and_keep_schema_bumped() -> None:
    rows = 80
    frame = _ohlcv_frame(rows, open_=100.0, high=100.5, low=99.5,
                         close=100.0, volume=100.0)
    frame.loc[40, ["open", "high", "low", "close"]] = [101.3, 103.0, 100.8, 101.5]

    cache = build_feature_cache(frame)

    assert CACHE_SCHEMA > 3
    assert np.all(cache["cache_schema"] == CACHE_SCHEMA)
    for key in ("OBI_ROUND_25", "OBI_ROUND_1"):
        proximity = np.asarray(cache["prox"][key], dtype=float)
        assert np.isfinite(proximity).all()
        assert proximity[40] == -99.0
        assert np.all(proximity != -100.0)


def test_cache_warmup_proximity_is_canonical_sentinel() -> None:
    cache = build_feature_cache(_ohlcv_frame(5))

    for key in ("CVD_ACCEL_SNIPER", "TAKER_DELTA_BURST", "PROP_VWAS"):
        proximity = np.asarray(cache["prox"][key], dtype=float)
        assert np.isfinite(proximity).all()
        assert np.all(proximity == -100.0)


def test_kdj_exposes_j_proximity_until_context_ready_but_blocks_trigger() -> None:
    base = 1_700_000_000 - (1_700_000_000 % 14_400)
    closes = np.r_[np.linspace(200.0, 120.0, 30), np.linspace(121.0, 140.0, 8)]
    frame_30m = pd.DataFrame({
        "timestamp": base + np.arange(len(closes), dtype=np.int64) * 1800,
        "open": closes,
        "high": closes + 0.5,
        "low": closes - 0.5,
        "close": closes,
        "volume": np.ones(len(closes), dtype=float),
    })
    future_4h = pd.DataFrame({
        "timestamp": [base + 1_000_000],
        "close": [100.0],
    })

    triggers, proximity = kdj_features(frame_30m, future_4h)

    assert not triggers.any()
    assert np.all(proximity[:8] == -100.0)
    assert np.all(np.isfinite(proximity))
    assert np.any((proximity[8:] > -100.0) & (proximity[8:] <= 120.0))

    empty_triggers, empty_proximity = kdj_features(frame_30m, frame_30m.iloc[:0])
    assert not empty_triggers.any()
    assert np.all(empty_proximity == -100.0)


def test_kdj_episode_finite_floor_stays_calibrated() -> None:
    triggers, proximity = kdj_episode_features(
        np.array([-100.0]), np.array([True]))

    assert not bool(triggers[0])
    assert float(proximity[0]) == -99.0
