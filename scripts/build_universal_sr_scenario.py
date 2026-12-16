#!/usr/bin/env python3
"""Rebuild the universal SR scenario from multiple SR strategy journals.

Usage:
    python3 scripts/build_universal_sr_scenario.py
    python3 scripts/build_universal_sr_scenario.py a.csv b.csv
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live.universal_training import (build_universal_scenario,  # noqa: E402
                                    default_journal_paths, write_scenario)

OUT = ROOT / "live" / "strategy_pool" / "sub_market_priors.json"


def main(paths: list[str], min_abs_r: float = 0.10) -> int:
    journals = paths or default_journal_paths(ROOT)
    payload = build_universal_scenario(journals, min_abs_r=min_abs_r)
    if not payload.get("cells"):
        raise SystemExit("no SR journals with closed trades found")
    write_scenario(OUT, payload)
    print(json.dumps(payload["strategies"], indent=2))
    print(json.dumps(payload["cells"], indent=2))
    print(f"wrote {OUT} ({payload['trades']} trades)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("journals", nargs="*")
    ap.add_argument("--min-abs-r", type=float, default=0.10,
                    help="drop trades with |reward_r| below this (default 0.10R)")
    args = ap.parse_args()
    raise SystemExit(main(args.journals, args.min_abs_r))
