#!/usr/bin/env python3
"""Full-year optimization loop, all beta S/R strategies ON.

Each cycle: replay the entire 1-year SOL CSV, record every closed trade to the
beside-slot_engine trade_data.csv, then hill-climb the four engine-owned exit
knobs (BE arm, trail distance, SL ATR multiple, VWAP gate) toward the best
profit-factor / drawdown balance. The winner is kept and the next cycle starts
from it; every candidate's trade rows accumulate so learning compounds.

Usage: python3 sim/optimize_1y.py --cycles 8
"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "sim" / "state"
RESULTS = ROOT / "sim" / "results"
REPORT = STATE / "optimize_1y_report.json"
LOG = STATE / "optimize_1y.log"

# Engine knobs that are safe to tune offline (exit geometry + entry gate).
GRID = {
    "BE_AUTO_ARM_R": [0.4, 0.6, 0.8],
    "TRAIL_DISTANCE_START_R": [0.8, 1.0, 1.2],
    "SL_ATR_MULT": [1.1, 1.35, 1.6],
    "VWAP_GATE_PCT": [0.5, 1.0],
}


def score(summary: dict) -> float:
    ret = float(summary.get("return_pct") or 0.0)
    dd = max(0.1, float(summary.get("max_drawdown_pct") or 0.1))
    pf = float(summary.get("profit_factor") or 0.0)
    wr = float(summary.get("win_rate_pct") or 0.0)
    trades = int(summary.get("closed_trades") or 0)
    if trades < 30:
        return -1e9 + ret
    # Reward return and profit factor, penalize drawdown and reward WR.
    return ret * 1.0 + (pf - 1.0) * 20.0 + (wr - 50.0) * 0.3 - dd * 0.8


def run_once(params: dict, tag: str) -> dict:
    env = dict(os.environ)
    env["BE_AUTO_ARM_R"] = str(params["BE_AUTO_ARM_R"])
    env["TRAIL_DISTANCE_START_R"] = str(params["TRAIL_DISTANCE_START_R"])
    env["SL_ATR_MULT_OVERRIDE"] = str(params["SL_ATR_MULT"])
    env["SL_ATR_SOURCE"] = "1h"
    # The VWAP gate is a module-level constant read at import time, so both
    # sides must be set before the replay subprocess starts.
    env["SHORT_MIN_VWAP_DIST_PCT"] = str(params["VWAP_GATE_PCT"])
    env["LONG_MIN_VWAP_DIST_PCT"] = str(params["VWAP_GATE_PCT"])
    run_id = f"opt1y_{tag}_{int(time.time())}"
    cmd = [sys.executable, "slot_engine_offline_testing.py",
           "--strategy-dir", "beta/strategies",
           "--csv", "SOL_USDT_1m_1year.csv",
           "--cache", "sim/cache/sol_1y_v14_features.npz",
           "--start-index", "0", "--max-bars", "524081",
           "--equity", "220", "--run-id", run_id, "--quiet"]
    started = time.time()
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    path = RESULTS / f"offline_summary_{run_id}.json"
    summary = {}
    if path.exists():
        try:
            summary = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            summary = {}
    return {"run_id": run_id, "rc": proc.returncode, "params": params,
            "score": round(score(summary), 3) if summary else None,
            "summary": {k: summary.get(k) for k in
                        ("return_pct", "win_rate_pct", "closed_trades",
                         "profit_factor", "max_drawdown_pct")},
            "secs": round(time.time() - started, 1),
            "stderr": (proc.stderr or "")[-300:]}


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=8)
    args = ap.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)

    best = {"BE_AUTO_ARM_R": 0.8, "TRAIL_DISTANCE_START_R": 1.0,
            "SL_ATR_MULT": 1.35, "VWAP_GATE_PCT": 1.0}
    history = []
    keys = list(GRID)
    with LOG.open("w", encoding="utf-8") as log:
        for cycle in range(1, args.cycles + 1):
            # One-at-a-time coordinate search around the current best.
            improved = False
            for key in keys:
                candidates = [v for v in GRID[key] if v != best[key]] or [best[key]]
                for value in candidates:
                    trial = dict(best)
                    trial[key] = value
                    tag = f"c{cycle}_{key}_{value}"
                    result = run_once(trial, tag)
                    log.write(json.dumps(result) + "\n")
                    log.flush()
                    base = run_once.__dict__.get("_best_score")
                    if result["score"] is None:
                        print(f"  [{tag}] FAILED rc={result['rc']} {result['stderr']}")
                        continue
                    s = result["summary"]
                    print(f"  [{tag}] score={result['score']} "
                          f"ret={s['return_pct']} wr={s['win_rate_pct']} "
                          f"dd={s['max_drawdown_pct']} pf={s['profit_factor']} "
                          f"n={s['closed_trades']} ({result['secs']}s)")
                    if base is None or result["score"] > base:
                        run_once.__dict__["_best_score"] = result["score"]
                        best = trial
                        improved = True
                        print(f"     -> new best {best}")
            current = run_once(best, f"c{cycle}_confirm")
            REPORT.write_text(json.dumps({
                "cycle": cycle, "best": best,
                "best_result": current["summary"],
                "best_score": current["score"],
                "history_len": len(history) + 1,
            }, indent=2), encoding="utf-8")
            history.append({"cycle": cycle, "best": dict(best),
                            "result": current["summary"],
                            "score": current["score"]})
            print(f"[cycle {cycle}] best={best} "
                  f"score={current['score']} {current['summary']}")
            if not improved:
                print("[cycle] no improvement; converged")
                break

    print("\n=== best ===")
    print(json.dumps(history[-1] if history else {}, indent=2))


if __name__ == "__main__":
    main()
