"""The live package must run with root-level tester dependencies."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_live_bundle_is_complete() -> None:
    required = [
        "start_bot.py",
        "slot_engine.py",
        "strategy_api.py",
        "strategy_loader.py",
        "strategy_pool.py",
        "paths.py",
        "version.md",
        "strategies",
        "strategy_pool/selection.json",
        "pool/catalog.json",
    ]
    for name in required:
        assert (ROOT / "live" / name).exists(), name
    assert not (ROOT / "live" / "for_improvement").exists()
    assert not (ROOT / "live" / "sim").exists()


def test_copied_live_bundle_boots_with_root_tester_dependencies(tmp_path: Path) -> None:
    bundle = tmp_path / "live"
    shutil.copytree(ROOT / "live", bundle,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "for_improvement", tmp_path / "for_improvement",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "sim", tmp_path / "sim",
                    ignore=shutil.ignore_patterns(
                        "__pycache__", "*.pyc", "cache", "results", "logs", "state"))
    env = os.environ.copy()
    env["PYTHONPATH"] = str(tmp_path)
    env["LOG_DIR"] = str(tmp_path / "logs")
    code = f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(tmp_path)!r})
from live import strategy_pool as pool
from live.strategy_loader import discover_strategies
from live.paths import data_root, find_base_engine
from live.slot_engine import PluginSlotEngine

assert data_root() == Path({str(bundle)!r})
assert find_base_engine().is_file()
catalog = pool.load_catalog(pool.master_catalog_path())
assert len(catalog['strategies']) == 25
assert len(discover_strategies(pool.STRATEGY_DIR)) >= 11
engine = PluginSlotEngine()
import importlib.util as _u
_spec = _u.spec_from_file_location('_base_engine', find_base_engine())
_base = _u.module_from_spec(_spec)
_spec.loader.exec_module(_base)
assert engine.engine_version == _base.ENGINE_VERSION
assert engine.slots[1].budget_pct == 0.30
assert engine.long_only_slot().budget_pct == 0.20
entry = catalog['_by_key']['CVD_ACCEL_SNIPER']
from live import strategy_pool as _pool
expected_freq = _pool.catalog_metrics(entry)['annual_trades']
assert engine.strategy_pool['CVD_ACCEL_SNIPER'].annual_trades == expected_freq
assert len([key for key, p in engine.strategy_pool.items() if p.enabled]) >= 1
print('LIVE_BUNDLE_OK')
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "LIVE_BUNDLE_OK" in result.stdout
