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
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path / "state")
    args = SimpleNamespace(
        csv=str(csv), cache=str(cache), strategy_dir=str(strategy_dir),
        strategy=["TEST_ALWAYS"], start_index=80, end_index=140, max_bars=None,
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
