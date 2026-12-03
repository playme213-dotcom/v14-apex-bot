"""Resolve the live package whether it is in-repo or deployed as a bundle.

The repository keeps strategies and catalogs at the root. A deployed ``live/``
bundle keeps the same layout underneath itself. Tester-only ``for_improvement``
and ``sim`` folders remain at the repository/deployment root.
"""
from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
BUNDLED_STRATEGIES = PACKAGE_DIR / "strategies"
BUNDLED_POOL = PACKAGE_DIR / "pool"
BUNDLED_STRATEGY_POOL = PACKAGE_DIR / "strategy_pool"


def data_root() -> Path:
    """Return the directory that owns strategies/, pool/, and strategy_pool/."""
    override = os.getenv("V14_DATA_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if os.getenv("V14_LIVE_BUNDLE", "").lower() in ("1", "true", "yes"):
        return PACKAGE_DIR
    # Keep the repository-root supervisor and menus on the root data set. A
    # copied/deployed bundle has no sibling strategies, so it falls back to the
    # bundle. ``live/start.py`` forces the bundle explicitly with V14_LIVE_BUNDLE.
    if (REPO_ROOT / "strategies").is_dir() or (REPO_ROOT / "pool").is_dir():
        return REPO_ROOT
    if BUNDLED_STRATEGIES.is_dir() or BUNDLED_POOL.is_dir():
        return PACKAGE_DIR
    return REPO_ROOT


def strategy_dir() -> Path:
    return data_root() / "strategies"


def pool_dir() -> Path:
    return data_root() / "strategy_pool"


def master_dir() -> Path:
    return data_root() / "pool"


def find_base_engine() -> Path:
    """Locate the tester base engine as a sibling of the live package."""
    candidates = [REPO_ROOT / "for_improvement" / "slot_engine.py"]
    if data_root() != REPO_ROOT:
        candidates.append(data_root() / "for_improvement" / "slot_engine.py")
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]
