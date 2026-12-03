#!/usr/bin/env python3
"""Run the complete live bundle from any working directory."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT_DIR = PACKAGE_DIR.parent

os.environ.setdefault("V14_LIVE_BUNDLE", "1")

for path in (ROOT_DIR, PACKAGE_DIR):
    value = str(path)
    if value not in sys.path:
        sys.path.insert(0, value)

# Bootstrap a fresh copied bundle from the repository selection. Once the
# bundle has its own selection, updates must never overwrite the operator's
# live choices with a stale checkout default.
root_selection = ROOT_DIR / "strategy_pool" / "selection.json"
bundle_selection = PACKAGE_DIR / "strategy_pool" / "selection.json"
if root_selection.is_file() and not bundle_selection.exists():
    bundle_selection.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root_selection, bundle_selection)

os.execv(sys.executable, [sys.executable, str(PACKAGE_DIR / "start_bot.py"), *sys.argv[1:]])
