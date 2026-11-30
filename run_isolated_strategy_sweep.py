#!/usr/bin/env python3
"""Replay every strategy alone through the real V14 slot book.

This is intentionally not a portfolio test. Each run enables exactly one
strategy, disables the fixed-1x long overlay, and lets conviction override the
strategy's preferred tier at dispatch. A fixed tier can still be requested for
legacy comparisons. The engine's allocation, exits, and risk caps remain
active.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "sim" / "results"
CACHE = ROOT / "sim" / "cache" / "sol_1y_ai_base_v2.npz"
OUT_DIR = ROOT / "sim" / "isolated_sweep"

ALL_STRATS = [
    "CVD_ACCEL_SNIPER", "TAKER_DELTA_BURST", "MFI_STOCH", "FT_SNIPER",
    "CMO_SNIPER", "FT_STOCH", "HILBERT_CREST", "OBI_ROUND_25",
    "HYBRID_CMO_RIBBON", "HYBRID_WAV_RIBBON", "ELDER_RAY", "GLOBAL_CVD",
    "CARTER_SQZ", "MOM_PPO", "OBI_ROUND_1", "FRACTAL_WAV", "CYCLE_DPO",
    "CMO_VOLBAND", "WAVELET_OSC", "TREND_KST", "APEX_CONF", "PROP_VWAS",
]
INCUMBENT_STRATS = [
    "CVD_ACCEL_SNIPER", "TAKER_DELTA_BURST", "CARTER_SQZ", "PROP_VWAS",
]
TIERS = {0: "auto", 1: "5x", 2: "4x", 3: "3x"}

BASE_ENV = {
    "CONVICTION_ROUTING": "true",
    "SLOT_LAYOUT": "conviction",
    "STAGE2_PROX_MIN": "25",
    "STAGE2_PROX_MAX": "90",
    "LONG_REPLACE_SCORE_MARGIN": "8",
    "MAX_TRADE_RISK_PCT": "2.25",
    "MAX_COMBINED_RISK_PCT": "6.5",
    "SHORT_MIN_VWAP_DIST_PCT": "1.0",
    "SHORT_ADX_MIN": "22",
    "SHORT_ADX_MAX": "40",
    "ENABLE_LONG_BULL": "false",
}


def disable_arg(strategy: str) -> str:
    if strategy not in ALL_STRATS:
        raise ValueError(f"unknown strategy: {strategy}")
    return ",".join(k for k in ALL_STRATS if k != strategy)


def run_id(strategy: str, tier: int) -> str:
    return f"iso_{strategy}_T{tier}" if tier else f"iso_{strategy}_AUTO"


def run_one(job: dict, force: bool = False) -> dict:
    strategy = job["strategy"]
    tier = int(job["tier"])
    rid = run_id(strategy, tier)
    summary_path = RESULTS / f"fast_replay_summary_{rid}.json"
    if summary_path.exists() and not force:
        summary = json.loads(summary_path.read_text())
        return {"strategy": strategy, "tier": tier, "run_id": rid,
                "summary": summary, "cached": True}

    env = os.environ.copy()
    env.update(BASE_ENV)
    env["DISABLED_STRATEGIES"] = disable_arg(strategy)
    env["STRATEGY_TIER_OVERRIDES"] = f"{strategy}:{tier}" if tier else ""
    cmd = [
        sys.executable, str(ROOT / "bot.py"), "--equity", "1100",
        "--run-id", rid, "--cache", str(CACHE), "--quiet",
        "--disable-strats", disable_arg(strategy),
        "--slot-layout", "conviction" if not tier else "10",
        "--conviction-routing" if not tier else "--no-conviction-routing",
        "--short-min-vwap-dist-pct", "1.0",
        "--short-adx-min", "22",
        "--short-adx-max", "40",
        "--long-tp-r", "3.0",
        "--long-sl-atr", "1.5",
        "--strategy-tier-overrides", f"{strategy}:{tier}" if tier else "",
        "--no-enable-long-bull",
    ]
    started = time.time()
    proc = subprocess.run(cmd, cwd=ROOT, env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    elapsed = time.time() - started
    if proc.returncode != 0 or not summary_path.exists():
        return {"strategy": strategy, "tier": tier, "run_id": rid,
                "error": (proc.stderr or proc.stdout)[-3000:], "elapsed": elapsed}

    summary = json.loads(summary_path.read_text())
    entries = {k: v for k, v in summary.get("entries_by_strategy", {}).items() if v}
    invalid = sorted(set(entries) - {strategy})
    long_trades = [x for x in summary.get("by_strategy_exits", [])
                   if x.get("strategy") == "LONG_BULL" and x.get("trades", 0)]
    if invalid or long_trades:
        return {"strategy": strategy, "tier": tier, "run_id": rid,
                "error": f"isolation violation entries={invalid} long={bool(long_trades)}",
                "elapsed": elapsed, "summary": summary}
    return {"strategy": strategy, "tier": tier, "run_id": rid,
            "summary": summary, "cached": False, "elapsed": elapsed}


def row_for(result: dict) -> dict:
    s = result.get("summary") or {}
    entries = {k: v for k, v in s.get("entries_by_strategy", {}).items() if v}
    exits = {x.get("strategy"): x for x in s.get("by_strategy_exits", [])}
    attribution = exits.get(result["strategy"], {})
    entries_by_conviction = {k: v for k, v in
                             (s.get("entries_by_conviction") or {}).items() if v}
    return {
        "strategy": result["strategy"],
        "tier": result["tier"],
        "tier_label": TIERS[result["tier"]],
        "run_id": result["run_id"],
        "error": result.get("error"),
        "return_pct": s.get("return_pct"),
        "end_equity": s.get("end_equity"),
        "closed_trades": s.get("closed_trades"),
        "win_rate_pct": s.get("win_rate_pct"),
        "profit_factor": s.get("profit_factor"),
        "max_drawdown_pct": s.get("max_drawdown_pct"),
        "fees_paid": s.get("fees_paid"),
        "gross_pnl": s.get("gross_pnl"),
        "entries_by_strategy": entries,
        "strategy_trades": attribution.get("trades"),
        "entries_by_conviction": entries_by_conviction,
        "strategy_win_rate_pct": attribution.get("wr"),
        "strategy_pnl": attribution.get("pnl"),
        "peak_notional_utilization_pct": s.get("notional_monitor", {}).get("peak_notional_utilization_pct"),
        "elapsed_secs": round(result.get("elapsed", s.get("elapsed_secs", 0.0)), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategies", default="ALL",
                    help="ALL, INCUMBENT, or a comma-separated list")
    ap.add_argument("--tiers", default="0",
                    help="0=conviction auto, or comma list of fixed tiers 1,2,3")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if args.strategies == "ALL":
        strategies = ALL_STRATS
    elif args.strategies == "INCUMBENT":
        strategies = INCUMBENT_STRATS
    else:
        strategies = [x.strip() for x in args.strategies.split(",") if x.strip()]
    tiers = [int(x) for x in args.tiers.split(",") if x.strip()]
    jobs = [{"strategy": s, "tier": t} for s in strategies for t in tiers]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Running {len(jobs)} isolated full-year replays with {args.workers} workers...", flush=True)
    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run_one, job, args.force): job for job in jobs}
        for done, fut in enumerate(as_completed(futures), 1):
            result = fut.result()
            row = row_for(result)
            rows.append(row)
            if result.get("error"):
                print(f"[{done}/{len(jobs)}] ERROR {row['run_id']}: {row['error'][:400]}", flush=True)
            else:
                print(
                    f"[{done}/{len(jobs)}] {row['strategy']:20s} {row['tier_label']:>5s} "
                    f"ret={row['return_pct']:8.2f}% wr={row['win_rate_pct']:6.2f}% "
                    f"pf={str(row['profit_factor']):>6s} dd={row['max_drawdown_pct']:6.2f}% "
                    f"trades={row['closed_trades']:3d}",
                    flush=True,
                )
            ordered = sorted(rows, key=lambda r: (r["strategy"], r["tier"]))
            (OUT_DIR / "isolated_results.json").write_text(
                json.dumps(ordered, indent=2), encoding="utf-8")

    ordered = sorted(rows, key=lambda r: (r["strategy"], r["tier"]))
    ranked = sorted(
        (r for r in ordered if not r.get("error")),
        key=lambda r: (r.get("profit_factor") or 0.0, r.get("return_pct") or -1e9),
        reverse=True,
    )
    (OUT_DIR / "ranked_isolated_results.json").write_text(
        json.dumps(ranked, indent=2), encoding="utf-8")

    print("\nBest isolated runs by profit factor (min 5 trades)", flush=True)
    shown = 0
    for r in ranked:
        if (r.get("closed_trades") or 0) < 5:
            continue
        print(
            f"{r['strategy']:20s} {r['tier_label']:>5s} "
            f"ret={r['return_pct']:8.2f}% wr={r['win_rate_pct']:6.2f}% "
            f"pf={r['profit_factor']:6.3f} dd={r['max_drawdown_pct']:6.2f}% "
            f"trades={r['closed_trades']}",
            flush=True,
        )
        shown += 1
        if shown == 20:
            break


if __name__ == "__main__":
    main()
