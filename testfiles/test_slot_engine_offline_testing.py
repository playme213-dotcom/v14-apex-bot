"""Offline CSV replay runner: isolation, strategy-folder selection, smoke replay."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import slot_engine_offline_testing as runner


def _ohlcv(bars: int = 180) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    start = 1_700_000_000
    close = 100.0 + np.cumsum(rng.normal(0, 0.15, bars))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0.01, 0.20, bars)
    low = np.minimum(open_, close) - rng.uniform(0.01, 0.20, bars)
    volume = rng.uniform(50, 500, bars)
    return pd.DataFrame({"timestamp": start + np.arange(bars) * 60,
                         "open": open_, "high": high, "low": low,
                         "close": close, "volume": volume})


def test_runner_does_not_import_slot_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "modules", dict(sys.modules))
    sys.modules.pop("slot_engine", None)
    sys.modules.pop("live.slot_engine", None)
    import importlib
    importlib.reload(runner)
    assert "slot_engine" not in sys.modules
    assert "live.slot_engine" not in sys.modules


def test_for_improvement_has_only_slot_engine() -> None:
    files = sorted(p.name for p in (ROOT / "for_improvement").glob("*.py"))
    assert files == ["slot_engine.py"]


def test_occupied_short_slots_counts_only_open_slots() -> None:
    engine = SimpleNamespace(short_slots=lambda: [
        SimpleNamespace(occupied=False),
        SimpleNamespace(occupied=True),
        SimpleNamespace(occupied=False),
    ])
    assert runner._occupied_short_slots(engine) == 1


def test_plugin_vectors_are_normalized_and_validated() -> None:
    vectors = runner.normalise_plugin_vectors(
        "TEST", {"trigger": [0, 1], "proximity": [10, 80]}, 2)
    assert vectors["trigger"].dtype == np.bool_
    assert vectors["proximity"].tolist() == [10.0, 80.0]
    with pytest.raises(ValueError, match="not aligned"):
        runner.normalise_plugin_vectors(
            "TEST", {"trigger": [True], "proximity": [80.0]}, 2)
    with pytest.raises(ValueError, match="lengths differ"):
        runner.normalise_plugin_vectors(
            "TEST", {"trigger": [True, False], "proximity": [80.0]}, None)
    with pytest.raises(ValueError, match="NaN/Inf"):
        runner.normalise_plugin_vectors(
            "TEST", {"trigger": [False, True], "proximity": [0.0, np.nan]}, 2)
    warmup = runner.normalise_plugin_vectors(
        "TEST", {"trigger": [True, True, False], "proximity": [np.nan, 80.0, 70.0]}, 3)
    assert warmup["trigger"].tolist() == [False, True, False]
    assert warmup["proximity"].tolist() == [-100.0, 80.0, 70.0]
    with pytest.raises(ValueError, match="mapping"):
        runner.normalise_plugin_vectors("TEST", [False, True], 2)


def test_stale_feature_cache_is_rejected(tmp_path: Path) -> None:
    df = _ohlcv(100)
    cache = {
        "close": np.ones(99),
        "vwap24": np.ones(99),
        "atr": np.ones(99),
        "macro_pass": np.ones(99, dtype=bool),
        "lookback_high": np.ones(99),
        "funnel_strict": np.ones(99, dtype=bool),
        "funnel_relaxed": np.ones(99, dtype=bool),
        "ts": np.arange(99),
        "cache_schema": np.full(99, 2, dtype=np.int16),
        "volume_profile_poc": np.ones(99),
        "volume_profile_vah": np.ones(99),
        "volume_profile_poc_prev": np.ones(99),
    }
    with pytest.raises(SystemExit, match="does not match"):
        runner.validate_cache(cache, df, tmp_path / "bars.csv")


def test_direction_trade_stats_separate_long_and_short() -> None:
    exits = pd.DataFrame([
        {"strategy": "LONG_BULL", "trade_id": "l1", "pnl": 20.0},
        {"strategy": "TEST_SHORT", "trade_id": "s1", "pnl": 5.0},
        {"strategy": "TEST_SHORT", "trade_id": "s2", "pnl": -5.0},
    ])
    long_stats = runner._direction_trade_stats(exits, "long", 100.0)
    short_stats = runner._direction_trade_stats(exits, "short", 100.0)
    assert long_stats["return_pct"] == 20.0
    assert long_stats["unique_trades"] == 1
    assert short_stats["return_pct"] == 0.0
    assert short_stats["win_rate_pct"] == 50.0


def test_volume_profile_cache_uses_only_completed_bars() -> None:
    from sim.feature_cache import build_feature_cache
    df = _ohlcv(180)
    full = build_feature_cache(df)
    cut = build_feature_cache(df.iloc[:-1])
    # The profile at the last fully known bar must be identical when the
    # following bar exists or not; otherwise the replay would leak lookahead.
    assert full["volume_profile_poc"][-2] == pytest.approx(
        cut["volume_profile_poc"][-1])
    assert full["volume_profile_vah"][-2] == pytest.approx(
        cut["volume_profile_vah"][-1])


def test_stale_cache_schema_is_rejected(tmp_path: Path) -> None:
    df = _ohlcv(100)
    cache = {
        "close": np.ones(100),
        "vwap24": np.ones(100),
        "atr": np.ones(100),
        "macro_pass": np.ones(100, dtype=bool),
        "lookback_high": np.ones(100),
        "funnel_strict": np.ones(100, dtype=bool),
        "funnel_relaxed": np.ones(100, dtype=bool),
        "ts": df["timestamp"].to_numpy(),
        "cache_schema": np.full(100, 1, dtype=np.int16),
        "volume_profile_poc": np.ones(100),
        "volume_profile_vah": np.ones(100),
        "volume_profile_poc_prev": np.ones(100),
    }
    with pytest.raises(SystemExit, match="schema is stale"):
        runner.validate_cache(cache, df, tmp_path / "bars.csv")


def test_replay_market_supports_choice_of_timeframes() -> None:
    from sim.replay_market import SynchronizedMarket
    from sim.feature_cache import resample_aligned
    market = SynchronizedMarket(_ohlcv())
    for timeframe in ("15m", "30m", "1h", "2h", "4h", "6h", "12h"):
        assert market.frame(timeframe).seconds > 0
        assert not market.frame_df(timeframe, 100, 5).empty
        frame = resample_aligned(_ohlcv(), timeframe)
        assert list(frame.columns) == [
            "timestamp", "open", "high", "low", "close", "volume",
        ]
        assert len(frame) == len(market.ts)


def test_strategy_timeframe_matrix_is_explicit_and_ordered() -> None:
    assert runner.SWEEP_TIMEFRAMES == (
        "15m", "30m", "1h", "2h", "4h", "6h", "12h",
    )


def test_supertrend_filter_uses_completed_4h_candles_without_lookahead() -> None:
    df = _ohlcv(4 * 60 * 40)
    direction = runner.build_supertrend_filter(df, "4h", 20, 3.0)
    assert len(direction) == len(df)
    assert direction.dtype == np.bool_
    # A 4H bucket cannot change direction before that bucket closes. At every
    # 1m row, the value must be identical across the whole bucket.
    buckets = df["timestamp"].to_numpy(np.int64) // 14400
    for bucket in np.unique(buckets)[25:30]:
        rows = np.flatnonzero(buckets == bucket)
        assert len(np.unique(direction[rows])) == 1


def test_supertrend_filter_detects_bearish_regimes() -> None:
    bars = 4 * 60 * 80
    close = np.linspace(200.0, 100.0, bars)
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame({
        "timestamp": 1_700_000_000 + np.arange(bars) * 60,
        "open": open_,
        "high": np.maximum(open_, close) + 0.05,
        "low": np.minimum(open_, close) - 0.05,
        "close": close,
        "volume": np.full(bars, 100.0),
    })
    direction = runner.build_supertrend_filter(df, "4h", 20, 3.0)
    assert direction.any(), "downtrend should produce bearish Supertrend bars"
    assert not direction.all(), "warm-up should not be classified as bearish"


def test_supertrend_filter_supports_each_sweep_timeframe() -> None:
    df = _ohlcv(4 * 60 * 80)
    for timeframe in runner.SWEEP_TIMEFRAMES:
        direction = runner.build_supertrend_filter(df, timeframe, 20, 3.0)
        assert len(direction) == len(df)
        assert direction.dtype == np.bool_


def test_supertrend_filter_selects_bullish_and_bearish_regimes() -> None:
    bars = 4 * 60 * 80
    close = np.linspace(200.0, 100.0, bars)
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame({
        "timestamp": 1_700_000_000 + np.arange(bars) * 60,
        "open": open_, "high": np.maximum(open_, close) + 0.05,
        "low": np.minimum(open_, close) - 0.05, "close": close,
        "volume": np.full(bars, 100.0),
    })
    bearish = runner.build_supertrend_filter(df, "4h", 20, 3.0, "bearish")
    bullish = runner.build_supertrend_filter(df, "4h", 20, 3.0, "bullish")
    assert bearish.any() and not bullish.any()
    warmup_bars = 4 * 19 * 60  # first 19 buckets have no completed 20-bar ATR
    assert not bearish[:warmup_bars].any(), "warm-up must not arm a bearish signal"
    assert not bullish[:warmup_bars].any(), "warm-up must not arm a bullish signal"


def test_htf_atr_stop_configures_exact_4h_stop() -> None:
    engine = SimpleNamespace()
    atr = np.full(100, 1.25)
    runner.install_htf_atr_stop(engine, atr, 2.0)
    assert engine.sl_atr_source == "4h"
    assert engine.sl_atr_mult_override == 2.0
    assert engine.sl_atr_exact is True


def test_offline_vector_cache_reuses_loaded_feature_cache(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "alpha.py").write_text(
        "from live.strategy_api import StrategyMeta\n"
        "META = StrategyMeta(key='TEST_ALPHA', name='alpha', tier=1, weight=50)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return None\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        return {'trigger': [False, True], 'proximity': [-100.0, 80.0]}\n"
    )
    cache = {
        "triggers": {"TEST_ALPHA": np.array([False, True])},
        "prox": {"TEST_ALPHA": np.array([-100.0, 80.0])},
    }

    def fail_build(*_args, **_kwargs):
        raise AssertionError("loaded feature cache should be reused")

    monkeypatch.setattr("sim.feature_cache.build_feature_cache", fail_build)
    Base = type("Base", (), {"__init__": lambda self: setattr(
        self, "strategy_pool", {"BASE": SimpleNamespace(enabled=True)})})
    Engine = runner.OfflineSlotEngine.build(Base, tmp_path, ["TEST_ALPHA"])
    engine = Engine()
    engine.plugin_strategies = {"TEST_ALPHA": SimpleNamespace(
        vectorize=lambda df, shared_cache=None: __import__(
            "live.strategy_api", fromlist=["shared_vectors"]
        ).shared_vectors("TEST_ALPHA", df, shared_cache))}
    vectors = engine.vector_cache(None, shared_cache=cache)
    assert vectors["TEST_ALPHA"]["trigger"].tolist() == [False, True]
    assert vectors["TEST_ALPHA"]["proximity"].tolist() == [-100.0, 80.0]


def test_offline_engine_only_enables_selected_test_folder(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text(
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_ALPHA', name='alpha', tier=1, weight=50)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(False, -100.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        return {'trigger': [False] * len(a), 'proximity': [-100.0] * len(a)}\n"
    )
    (tmp_path / "beta.py").write_text(
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_BETA', name='beta', tier=1, weight=50)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(False, -100.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        return {'trigger': [False] * len(a), 'proximity': [-100.0] * len(a)}\n"
    )
    classes = [type("Base", (), {"__init__": lambda self: None})]
    base = classes[0]
    Engine = runner.OfflineSlotEngine.build(base, tmp_path, ["TEST_ALPHA"])
    engine = object.__new__(Engine)
    engine.plugin_strategies = runner.discover_strategies(tmp_path)
    engine.strategy_pool = {key: SimpleNamespace(enabled=False)
                            for key in engine.plugin_strategies}
    engine.strategy_pool["TEST_ALPHA"].enabled = True
    assert [key for key, _ in engine._enabled_plugins()] == ["TEST_ALPHA"]


def test_short_csv_replay_writes_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    df = _ohlcv()
    csv = tmp_path / "bars.csv"
    df.to_csv(csv, index=False)
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    (strategy_dir / "always.py").write_text(
        "import numpy as np\n"
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_ALWAYS', name='always', tier=1, weight=90)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(True, 80.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        n = len(a)\n"
        "        return {'trigger': np.ones(n, dtype=bool), 'proximity': np.full(n, 80.0)}\n"
    )
    cache = tmp_path / "features.npz"
    monkeypatch.setattr(runner, "OUT_DIR", tmp_path / "results")
    monkeypatch.setattr(runner, "TF_RESULTS_DIR", tmp_path / "results" / "TF_base_test")
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    args = SimpleNamespace(
        csv=str(csv), cache=str(cache), strategy_dir=str(strategy_dir),
        strategy=["TEST_ALWAYS"], start_index=80, end_index=140, max_bars=None,
        strategy_timeframe=None,
        build_cache=True, fee=0.0, maker_fee=0.0, slippage_bps=0.0, equity=1000.0,
        speed=0.0, enable_long_bull=False, block_relaxed=False,
        long_session_start=6, long_session_end=12, long_min_adx=25.0,
        run_id="unit", quiet=True)
    summary = asyncio.run(runner.replay(args))
    assert summary["bars_replayed"] == 61
    assert summary["strategies"] == ["TEST_ALWAYS"]
    assert Path(summary["summary_file"]).exists()
    payload = json.loads(Path(summary["summary_file"]).read_text())
    assert payload["runner"] == "slot_engine_offline_testing.py"
    assert payload["strategies"] == ["TEST_ALWAYS"]
    assert payload["entry_fills"] >= 0


def test_ineligible_consensus_cannot_bypass_failed_macro_gate(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An override that the normal path did not need grants no macro bypass."""
    df = _ohlcv()
    csv = tmp_path / "bars.csv"
    df.to_csv(csv, index=False)
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    (strategy_dir / "always.py").write_text(
        "import numpy as np\n"
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_ALWAYS', name='always', tier=1, weight=90)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(True, 80.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        n = len(a)\n"
        "        return {'trigger': np.ones(n, dtype=bool), 'proximity': np.full(n, 80.0)}\n"
    )
    original_build = runner.build_feature_cache

    def stale_macro_cache(frame, *args, **kwargs):
        result = original_build(frame, *args, **kwargs)
        result["macro_pass"] = np.zeros(len(frame), dtype=bool)
        result["short_entry_ok"] = np.zeros(len(frame), dtype=bool)
        return result

    monkeypatch.setattr(runner, "build_feature_cache", stale_macro_cache)
    monkeypatch.setattr(runner, "OUT_DIR", tmp_path / "results")
    monkeypatch.setattr(runner, "TF_RESULTS_DIR", tmp_path / "results" / "TF_base_test")
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    args = SimpleNamespace(
        csv=str(csv), cache=str(tmp_path / "features.npz"), strategy_dir=str(strategy_dir),
        strategy=["TEST_ALWAYS"], start_index=80, end_index=140, max_bars=None,
        strategy_timeframe=None, build_cache=True, fee=0.0, maker_fee=0.0,
        slippage_bps=0.0, equity=1000.0, speed=0.0, enable_long_bull=False,
        block_relaxed=False, consensus_override=True, consensus_min_votes=2,
        consensus_1x_pct=50.0, consensus_2x_pct=75.0,
        long_session_start=6, long_session_end=12, long_min_adx=25.0,
        run_id="macro_guard", quiet=True)
    summary = asyncio.run(runner.replay(args))
    assert summary["entry_fills"] == 0
    assert summary["blocked_checks"]["macro"] > 0


def test_no_entry_filters_bypasses_failed_macro_gate(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    df = _ohlcv()
    csv = tmp_path / "bars.csv"
    df.to_csv(csv, index=False)
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    (strategy_dir / "always.py").write_text(
        "import numpy as np\n"
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_ALWAYS', name='always', tier=1, weight=90)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(True, 80.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        n = len(a)\n"
        "        return {'trigger': np.ones(n, dtype=bool), 'proximity': np.full(n, 80.0)}\n"
    )
    original_build = runner.build_feature_cache

    def stale_macro_cache(frame, *args, **kwargs):
        result = original_build(frame, *args, **kwargs)
        result["macro_pass"] = np.zeros(len(frame), dtype=bool)
        result["short_entry_ok"] = np.zeros(len(frame), dtype=bool)
        result["funnel_strict"] = np.zeros(len(frame), dtype=bool)
        result["funnel_relaxed"] = np.zeros(len(frame), dtype=bool)
        return result

    monkeypatch.setattr(runner, "build_feature_cache", stale_macro_cache)
    monkeypatch.setattr(runner, "OUT_DIR", tmp_path / "results")
    monkeypatch.setattr(runner, "TF_RESULTS_DIR", tmp_path / "results" / "TF_base_test")
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    args = SimpleNamespace(
        csv=str(csv), cache=str(tmp_path / "features.npz"), strategy_dir=str(strategy_dir),
        strategy=["TEST_ALWAYS"], start_index=80, end_index=140, max_bars=None,
        strategy_timeframe=None, build_cache=True, fee=0.0, maker_fee=0.0,
        slippage_bps=0.0, equity=1000.0, speed=0.0, enable_long_bull=False,
        block_relaxed=False, no_entry_filters=True,
        long_session_start=6, long_session_end=12, long_min_adx=25.0,
        run_id="no_filters", quiet=True)
    summary = asyncio.run(runner.replay(args))
    # With the locked tight preset, --no-entry-filters enables macro + vwap + funnel
    # gates by default. A failed macro gate therefore blocks all entries.
    assert summary["entry_fills"] == 0
    assert summary["entry_filters"]["disabled"] is True
    assert summary["entry_filters"]["macro_enabled"] is True
    assert summary["blocked_checks"]["macro"] > 0


def test_no_entry_filters_with_macro_disabled_bypasses_macro_gate(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Synthetic plugin emits no S/R level; v14.10 live signals require one.
    # The vote gate is the engine's hard direction gate and is orthogonal to
    # the entry filters this test exercises, so disable it here.
    monkeypatch.setenv("BETA_REQUIRE_SR", "false")
    monkeypatch.setenv("ENTRY_GATE_ENABLED", "false")
    df = _ohlcv()
    csv = tmp_path / "bars.csv"
    df.to_csv(csv, index=False)
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    (strategy_dir / "always.py").write_text(
        "import numpy as np\n"
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_ALWAYS', name='always', tier=1, weight=90)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(True, 80.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        n = len(a)\n"
        "        return {'trigger': np.ones(n, dtype=bool), 'proximity': np.full(n, 80.0)}\n"
    )
    original_build = runner.build_feature_cache

    def stale_macro_cache(frame, *args, **kwargs):
        result = original_build(frame, *args, **kwargs)
        result["macro_pass"] = np.zeros(len(frame), dtype=bool)
        result["short_entry_ok"] = np.zeros(len(frame), dtype=bool)
        result["funnel_strict"] = np.zeros(len(frame), dtype=bool)
        result["funnel_relaxed"] = np.zeros(len(frame), dtype=bool)
        return result

    monkeypatch.setattr(runner, "build_feature_cache", stale_macro_cache)
    monkeypatch.setattr(runner, "OUT_DIR", tmp_path / "results")
    monkeypatch.setattr(runner, "TF_RESULTS_DIR", tmp_path / "results" / "TF_base_test")
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    args = SimpleNamespace(
        csv=str(csv), cache=str(tmp_path / "features.npz"), strategy_dir=str(strategy_dir),
        strategy=["TEST_ALWAYS"], start_index=80, end_index=140, max_bars=None,
        strategy_timeframe=None, build_cache=True, fee=0.0, maker_fee=0.0,
        slippage_bps=0.0, equity=1000.0, speed=0.0, enable_long_bull=False,
        block_relaxed=False, no_entry_filters=True,
        enable_macro_filter=False,
        enable_funnel_filter=False,
        enable_vwap_filter=False,
        long_session_start=6, long_session_end=12, long_min_adx=25.0,
        run_id="no_filters_macro_off", quiet=True)
    summary = asyncio.run(runner.replay(args))
    assert summary["entry_fills"] > 0
    assert summary["entry_filters"]["macro_enabled"] is False
    assert summary["entry_filters"]["funnel_enabled"] is False


def test_timeframe_runs_are_written_to_tf_base_test(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    df = _ohlcv()
    csv = tmp_path / "bars.csv"
    df.to_csv(csv, index=False)
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    (strategy_dir / "always.py").write_text(
        "import numpy as np\n"
        "from live.strategy_api import StrategyMeta, Signal\n"
        "META = StrategyMeta(key='TEST_ALWAYS', name='always', tier=1, weight=90)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return Signal(True, 80.0)\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        n = len(a)\n"
        "        return {'trigger': np.ones(n, dtype=bool), 'proximity': np.full(n, 80.0)}\n"
    )
    monkeypatch.setattr(runner, "OUT_DIR", tmp_path / "results")
    monkeypatch.setattr(runner, "TF_RESULTS_DIR", tmp_path / "results" / "TF_base_test")
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    args = SimpleNamespace(
        csv=str(csv), cache=str(tmp_path / "features.npz"), strategy_dir=str(strategy_dir),
        strategy=["TEST_ALWAYS"], start_index=80, end_index=140, max_bars=None,
        strategy_timeframe="15m", build_cache=True, fee=0.0, maker_fee=0.0,
        slippage_bps=0.0, equity=1000.0, speed=0.0, enable_long_bull=False,
        block_relaxed=False, long_session_start=6, long_session_end=12,
        long_min_adx=25.0, run_id="tf_unit", quiet=True)
    summary = asyncio.run(runner.replay(args))
    assert Path(summary["summary_file"]).parent.name == "TF_base_test"


def test_single_strategy_report_has_required_fields_in_order() -> None:
    """The canonical report must expose PnL/WR/DD/Freq then per-slot counts."""
    summary = {
        "return_pct": 12.34,
        "win_rate_pct": 66.6,
        "max_drawdown_pct": 7.5,
        "annual_trade_freq": 123.4,
        "slot_usage_by_tier": {
            "5x": 1, "4x": 2, "3x": 3, "2x": 4, "1x": 5,
            "long_x1": 6, "long_x2": 7,
        },
    }
    line = runner.format_report(summary)
    assert line.index("PnL%") < line.index("WR=") < line.index("DD=")
    assert line.index("DD=") < line.index("Freq/yr=") < line.index("X5=")
    for token in ("X5=1", "X4=2", "X3=3", "X2=4", "X1=5",
                  "LongX1=6", "LongX2=7"):
        assert token in line


def test_tp1_profit_is_not_double_counted_on_full_close() -> None:
    """After TP1 books profit, a full close must add only the runner PnL."""
    import asyncio

    from live.slot_engine import PluginSlotEngine

    async def scenario():
        engine = PluginSlotEngine()
        engine.dry_run = True
        slot = engine.slots[1]
        strat = engine.strategy_pool["SR_FADE_1H"]
        slot.occupied = True
        slot.active_strat_key = strat.key
        slot.entry_price = 100.0
        slot.sl_dist = 1.0
        slot.size = 1.0
        slot.tp1_price = 98.0
        slot.tp2_price = 96.0
        # Pretend TP1 scaled out 0.5 at 98.0 and booked +1.0 USD.
        slot.tp1_realized_usd = 1.0
        slot.size = 0.5
        engine.current_price = 97.0  # runner in profit: (100-97)*0.5 = 1.5

        before = engine.total_realized_pnl
        await engine.close_slot(slot, reason="TP2")
        # New PnL must be the runner only (+1.5), not (tp1 + runner) again.
        assert round(engine.total_realized_pnl - before, 6) == 1.5

    asyncio.run(scenario())
