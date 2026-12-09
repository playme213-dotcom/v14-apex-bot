"""Discover and validate strategy plugins from a directory.

Only files in the configured plugin directory are imported. The repository
root is deliberately not scanned because it contains standalone backtest
scripts that execute work at import time.
"""
from __future__ import annotations

import importlib.util
import inspect
import os
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Dict, Optional

from live.strategy_api import Signal, Strategy, StrategyMeta
from live.paths import REPO_ROOT, strategy_dir

ROOT = REPO_ROOT
DEFAULT_PLUGIN_DIR = strategy_dir()
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,40}$")
ALLOWED_TIMEFRAMES = {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"}


def _load_module(path: Path) -> ModuleType:
    module_name = f"slot_strategy_{path.stem.lower()}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _coerce_meta(module: ModuleType, path: Path) -> StrategyMeta:
    raw = getattr(module, "META", None)
    if raw is None:
        raise ValueError(f"{path.name}: missing META")
    if isinstance(raw, StrategyMeta):
        meta = raw
    elif hasattr(raw, "__dataclass_fields__"):
        # A dataclass from another copy of strategy_api (e.g. beta/ vs live/)
        # is duck-typed instead of dict()-ed; ``dict()`` is not iterable.
        meta = StrategyMeta(**{
            name: getattr(raw, name)
            for name in StrategyMeta.__dataclass_fields__
            if hasattr(raw, name)
        })
    else:
        meta = StrategyMeta(**dict(raw))
    if not KEY_RE.match(meta.key):
        raise ValueError(f"{path.name}: invalid strategy key {meta.key!r}")
    if meta.timeframe not in ALLOWED_TIMEFRAMES:
        raise ValueError(
            f"{path.name}: invalid timeframe {meta.timeframe!r}; "
            f"choose one of {', '.join(sorted(ALLOWED_TIMEFRAMES))}")
    if meta.tier not in (1, 2, 3, 4, 5):
        raise ValueError(f"{path.name}: tier must be 1, 2, 3, 4, or 5")
    if meta.tp1_r <= 0 or meta.tp2_r <= 0:
        raise ValueError(f"{path.name}: tp1_r and tp2_r must be positive")
    if meta.tp1_r > meta.tp2_r:
        raise ValueError(f"{path.name}: tp1_r must not exceed tp2_r")
    if meta.time_stop_min <= 0:
        raise ValueError(f"{path.name}: time_stop_min must be positive")
    for tf in meta.confirm_timeframes or ():
        if tf not in ALLOWED_TIMEFRAMES:
            raise ValueError(
                f"{path.name}: invalid confirm timeframe {tf!r}; "
                f"choose one of {', '.join(sorted(ALLOWED_TIMEFRAMES))}")
    if not 0 <= meta.win_rate <= 100 or meta.max_dd < 0:
        raise ValueError(f"{path.name}: invalid benchmark win_rate/max_dd")
    return meta


def _coerce_strategy(module: ModuleType, path: Path) -> Strategy:
    candidates = []
    for name, obj in vars(module).items():
        if name.startswith("_"):
            continue
        if inspect.isclass(obj) and obj.__module__ == module.__name__:
            if hasattr(obj, "evaluate") and hasattr(obj, "META"):
                candidates.append(obj)
    if candidates:
        return candidates[0]()
    if hasattr(module, "evaluate"):
        return module  # type: ignore[return-value]
    raise ValueError(f"{path.name}: missing strategy class or evaluate()")


def discover_strategies(plugin_dir: Optional[Path | str] = None) -> Dict[str, Strategy]:
    directory = Path(plugin_dir or os.getenv("STRATEGY_PLUGIN_DIRS", DEFAULT_PLUGIN_DIR))
    if not directory.is_absolute():
        directory = ROOT / directory
    strategies: Dict[str, Strategy] = {}
    if not directory.exists():
        return strategies
    for path in sorted(directory.glob("*.py")):
        if path.name.startswith("_") or path.name == "__init__.py":
            continue
        module = _load_module(path)
        meta = _coerce_meta(module, path)
        if meta.key in strategies:
            raise ValueError(f"duplicate strategy key {meta.key!r} in {path}")
        strategy = _coerce_strategy(module, path)
        strategy._source_file = str(path)  # type: ignore[attr-defined]
        if not isinstance(getattr(strategy, "META", None), StrategyMeta):
            strategy.META = meta  # type: ignore[attr-defined]
        params = list(inspect.signature(strategy.evaluate).parameters)
        if not params or params[-1] != "ctx":
            raise ValueError(f"{path.name}: evaluate() must accept ctx")
        if not hasattr(strategy, "vectorize"):
            raise ValueError(f"{path.name}: missing vectorize() for replay parity")
        strategies[meta.key] = strategy
    return strategies


def strategy_files(plugin_dir: Optional[Path | str] = None) -> Dict[str, Path]:
    """Return the loadable strategy key -> file map without executing signals."""
    directory = Path(plugin_dir or os.getenv("STRATEGY_PLUGIN_DIRS", DEFAULT_PLUGIN_DIR))
    if not directory.is_absolute():
        directory = ROOT / directory
    if not directory.exists():
        return {}
    return {key: Path(strategy._source_file)  # type: ignore[attr-defined]
            for key, strategy in discover_strategies(directory).items()}
