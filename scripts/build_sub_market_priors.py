#!/usr/bin/env python3
"""Build universal SOL S/R priors for SUB-market Governors.

Usage:
    python3 scripts/build_sub_market_priors.py SOL_USDT_1m_1year.csv
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live.sub_market_training import (build_prior_cells,  # noqa: E402
                                      simulate_short_training,
                                      training_coverage)
from live.strategy_loader import discover_strategies  # noqa: E402
from sim.feature_cache import build_feature_cache  # noqa: E402

OUT = ROOT / "live" / "strategy_pool" / "sub_market_priors.json"


def main(csv_path: str) -> int:
    df = pd.read_csv(csv_path)
    cols = ["timestamp", "open", "high", "low", "close", "volume"]
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise SystemExit(f"missing columns: {missing}")
    df = (df[cols].drop_duplicates("timestamp").sort_values("timestamp")
          .reset_index(drop=True))
    days = max(20, min(120, int(len(df) / 1440)))
    coverage = training_coverage(df, days)
    plugins = {key: {"timeframe": getattr(plugin.META, "timeframe", "1h")}
               for key, plugin in discover_strategies().items()}
    cfg = {
        "entry_timing": True, "bounce_reject": True,
        "sl_pct": 2.0, "tp_pct": 4.0, "atr_sl_mult": 1.5,
        "max_sl_pct": 6.0, "max_atr_pct": 2.5,
        "volatility_guard": True, "cooldown_sec": 300,
        "max_chase_atr": 1.8,
    }
    started = time.time()
    cache = build_feature_cache(df)
    records = simulate_short_training(df, cfg, plugins, cache,
                                      max_hold_min=1440)
    start_ts = int(coverage.get("start_ts", 0) or 0)
    end_ts = int(coverage.get("end_ts", 0) or 0)
    span_days = (round((end_ts - start_ts) / 86_400_000 + 1 / 1440, 2)
                 if end_ts > start_ts else float(days))
    payload = {
        "schema": "vultr.sub-market-priors.v1",
        "source": "SOL/USDT:USDT",
        "note": ("Universal S/R entry-type priors from a causal SOL backtest. "
                 "Price levels stay market-local; only side|entry_type "
                 "behavior transfers."),
        "window": {
            "bars": int(len(df)),
            "days": span_days,
            "coverage_days": int(days),
            "coverage_pct": float(coverage.get("coverage_pct", 0.0)),
            "start_ts": start_ts,
            "end_ts": end_ts,
        },
        "trades": len(records),
        "cells": build_prior_cells(records, cap_n=120),
        "generated_at": time.time(),
    }
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} in {time.time() - started:.1f}s")
    print(json.dumps(payload["cells"], indent=2))
    return 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "SOL_USDT_1m_1year.csv"
    raise SystemExit(main(target))
