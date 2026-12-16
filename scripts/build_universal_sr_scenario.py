#!/usr/bin/env python3
"""Rebuild the universal SR scenario from multiple SR strategy journals.

Usage:
    python3 scripts/build_universal_sr_scenario.py
    python3 scripts/build_universal_sr_scenario.py a.csv b.csv
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live.universal_training import (build_universal_scenario,  # noqa: E402
                                    default_journal_paths, write_scenario)

OUT = ROOT / "live" / "strategy_pool" / "sub_market_priors.json"


def main(paths: list[str]) -> int:
    journals = paths or default_journal_paths(ROOT)
    payload = build_universal_scenario(journals)
    if not payload.get("cells"):
        raise SystemExit("no SR journals with closed trades found")
    write_scenario(OUT, payload)
    print(json.dumps(payload["strategies"], indent=2))
    print(json.dumps(payload["cells"], indent=2))
    print(f"wrote {OUT} ({payload['trades']} trades)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
