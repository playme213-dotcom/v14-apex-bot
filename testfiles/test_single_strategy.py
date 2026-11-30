#!/usr/bin/env python3
"""Run one strategy through the real V14 slot engine.

Every run keeps the standard 10-slot book, disables the fixed-1x long overlay,
and enables exactly one short strategy. The strategy's tier is forced with
STRATEGY_TIER_OVERRIDES so the same strategy can be evaluated on its own 5x,
4x, and 3x book. This file is both a CLI and a small importable test module.

Examples:
  python3 testfiles/test_single_strategy.py --strategy PROP_VWAS --tier 3
  python3 testfiles/test_single_strategy.py --strategy PROP_VWAS --all-tiers
  python3 testfiles/test_single_strategy.py --all-strategies --all-tiers --workers 6
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "sim" / "results"
CACHE = ROOT / "sim" / "cache" / "sol_1y_ai_base_v2.npz"
OUT_DIR = ROOT / "sim" / "isolated_sweep"

STRATEGIES = [
    "CVD_ACCEL_SNIPER", "TAKER_DELTA_BURST", "MFI_STOCH", "FT_SNIPER",
    "CMO_SNIPER", "FT_STOCH", "HILBERT_CREST", "OBI_ROUND_25",
    "HYBRID_CMO_RIBBON", "HYBRID_WAV_RIBBON", "ELDER_RAY", "GLOBAL_CVD",
    "CARTER_SQZ", "MOM_PPO", "OBI_ROUND_1", "FRACTAL_WAV", "CYCLE_DPO",
    "CMO_VOLBAND", "WAVELET_OSC", "TREND_KST", "APEX_CONF", "PROP_VWAS",
]
TIER_LABEL = {1: "5x", 2: "4x", 3: "3x"}


def isolation_env(strategy: str, tier: int) -> dict[str, str]:
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy!r}; choose from {', '.join(STRATEGIES)}")
    if tier not in TIER_LABEL:
        raise ValueError(f"tier must be 1, 2, or 3 (got {tier})")
    disabled = ",".join(k for k in STRATEGIES if k != strategy)
    return {
        "DISABLED_STRATEGIES": disabled,
        "STRATEGY_TIER_OVERRIDES": f"{strategy}:{tier}",
        "SLOT_LAYOUT": "10",
        "CONVICTION_ROUTING": "false",
        "ENABLE_LONG_BULL": "false",
        "LONG_ONLY_1X_SLOT": "false",
        "MAX_TRADE_RISK_PCT": "2.25",
        "MAX_COMBINED_RISK_PCT": "6.5",
        "STAGE2_PROX_MIN": "25",
        "STAGE2_PROX_MAX": "90",
        "SHORT_MIN_VWAP_DIST_PCT": "1.0",
        "SHORT_ADX_MIN": "22",
        "SHORT_ADX_MAX": "40",
    }


def replay_command(strategy: str, tier: int, run_id: str) -> list[str]:
    disabled = isolation_env(strategy, tier)["DISABLED_STRATEGIES"]
    return [
        sys.executable, str(ROOT / "bot.py"),
        "--equity", "1100",
        "--run-id", run_id,
        "--cache", str(CACHE),
        "--quiet",
        "--disable-strats", disabled,
        "--slot-layout", "10",
        "--short-min-vwap-dist-pct", "1.0",
        "--short-adx-min", "22",
        "--short-adx-max", "40",
        "--long-tp-r", "3.0",
        "--long-sl-atr", "1.5",
        "--strategy-tier-overrides", f"{strategy}:{tier}",
        "--no-enable-long-bull",
    ]


def _cache_counts(strategy: str, tier: int) -> dict[str, int]:
    """Explain how many raw signals survive each cached gate."""
    data = np.load(CACHE, allow_pickle=True)
    macro = data["macro_pass"].astype(bool)
    strict = data["funnel_strict"].astype(bool)
    relaxed = data["funnel_relaxed"].astype(bool)
    trigger = data[f"trig__{strategy}"].astype(bool)
    prox = data[f"prox__{strategy}"].astype(float)
    short_ok = data["short_entry_ok"].astype(bool) if "short_entry_ok" in data.files else macro
    in_zone = (prox >= 0.0) & (prox <= 90.0)
    live = trigger & macro & short_ok & (strict | relaxed) & in_zone
    return {
        "raw_triggers": int(trigger.sum()),
        "after_macro_and_short_filter": int((trigger & macro & short_ok).sum()),
        "after_funnel": int((trigger & macro & short_ok & (strict | relaxed)).sum()),
        "after_proximity": int(live.sum()),
    }


def run(strategy: str, tier: int, force: bool = False) -> dict:
    run_id = f"iso_{strategy}_T{tier}"
    summary_path = RESULTS / f"fast_replay_summary_{run_id}.json"
    diagnostics = _cache_counts(strategy, tier)
    if summary_path.exists() and not force:
        summary = json.loads(summary_path.read_text())
        return {"run_id": run_id, "strategy": strategy, "tier": tier,
                "summary": summary, "diagnostics": diagnostics, "cached": True}

    env = os.environ.copy()
    env.update(isolation_env(strategy, tier))
    started = time.time()
    proc = subprocess.run(replay_command(strategy, tier, run_id), cwd=ROOT, env=env,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    elapsed = time.time() - started
    if proc.returncode != 0 or not summary_path.exists():
        return {"run_id": run_id, "strategy": strategy, "tier": tier,
                "diagnostics": diagnostics,
                "error": (proc.stderr or proc.stdout)[-3000:], "elapsed": elapsed}
    summary = json.loads(summary_path.read_text())
    entries = {k: v for k, v in summary.get("entries_by_strategy", {}).items() if v}
    if set(entries) - {strategy}:
        return {"run_id": run_id, "strategy": strategy, "tier": tier,
                "diagnostics": diagnostics, "summary": summary,
                "error": f"isolation violation: {sorted(entries)}"}
    if any(x.get("strategy") == "LONG_BULL" and x.get("trades")
           for x in summary.get("by_strategy_exits", [])):
        return {"run_id": run_id, "strategy": strategy, "tier": tier,
                "diagnostics": diagnostics, "summary": summary,
                "error": "isolation violation: LONG_BULL traded"}
    return {"run_id": run_id, "strategy": strategy, "tier": tier,
            "summary": summary, "diagnostics": diagnostics,
            "cached": False, "elapsed": elapsed}


def result_row(result: dict) -> dict:
    summary = result.get("summary") or {}
    attribution = next(
        (x for x in summary.get("by_strategy_exits", [])
         if x.get("strategy") == result["strategy"]),
        {},
    )
    return {
        "strategy": result["strategy"],
        "tier": result["tier"],
        "tier_label": TIER_LABEL[result["tier"]],
        "run_id": result["run_id"],
        "error": result.get("error"),
        "return_pct": summary.get("return_pct"),
        "end_equity": summary.get("end_equity"),
        "closed_trades": summary.get("closed_trades"),
        "wins": summary.get("wins"),
        "win_rate_pct": summary.get("win_rate_pct"),
        "profit_factor": summary.get("profit_factor"),
        "max_drawdown_pct": summary.get("max_drawdown_pct"),
        "fees_paid": summary.get("fees_paid"),
        "gross_pnl": summary.get("gross_pnl"),
        "peak_notional_utilization_pct": summary.get("notional_monitor", {}).get("peak_notional_utilization_pct"),
        "strategy_trades": attribution.get("trades"),
        "strategy_win_rate_pct": attribution.get("wr"),
        "strategy_pnl": attribution.get("pnl"),
        "diagnostics": result.get("diagnostics", {}),
    }


def print_result(row: dict) -> None:
    if row["error"]:
        print(f"ERROR {row['run_id']}: {row['error']}", flush=True)
        return
    pf = f"{row['profit_factor']:.3f}" if row["profit_factor"] is not None else "n/a"
    print(
        f"{row['strategy']:20s} {row['tier_label']:>2s}  "
        f"return={row['return_pct']:8.2f}%  WR={row['win_rate_pct']:6.2f}%  "
        f"PF={pf:>6s}  DD={row['max_drawdown_pct']:6.2f}%  "
        f"trades={row['closed_trades']:3d}  fees=${row['fees_paid']:,.2f}  "
        f"signals={row['diagnostics'].get('after_proximity', '?')}",
        flush=True,
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", help="single strategy key")
    ap.add_argument("--tier", type=int, choices=(1, 2, 3), default=1)
    ap.add_argument("--all-tiers", action="store_true")
    ap.add_argument("--all-strategies", action="store_true")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if args.all_strategies:
        strategies = STRATEGIES
    elif args.strategy:
        strategies = [args.strategy]
    else:
        ap.error("provide --strategy or --all-strategies")
    tiers = [1, 2, 3] if args.all_tiers else [args.tier]
    jobs = [(s, t) for s in strategies for t in tiers]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    results = []
    if args.workers <= 1:
        for strategy, tier in jobs:
            result = run(strategy, tier, args.force)
            row = result_row(result)
            results.append(row)
            print_result(row)
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(run, s, t, args.force): (s, t) for s, t in jobs}
            for future in as_completed(futures):
                row = result_row(future.result())
                results.append(row)
                print_result(row)

    results.sort(key=lambda r: (r["strategy"], r["tier"]))
    (OUT_DIR / "isolated_results.json").write_text(
        json.dumps(results, indent=2), encoding="utf-8")
    if len(results) == 1:
        print(json.dumps(results[0], indent=2), flush=True)


def test_isolation_env_contains_exactly_one_strategy() -> None:
    env = isolation_env("PROP_VWAS", 3)
    disabled = set(env["DISABLED_STRATEGIES"].split(","))
    assert "PROP_VWAS" not in disabled
    assert len(disabled) == len(STRATEGIES) - 1
    assert env["STRATEGY_TIER_OVERRIDES"] == "PROP_VWAS:3"
    assert env["ENABLE_LONG_BULL"] == "false"
    assert env["LONG_ONLY_1X_SLOT"] == "false"
    assert "PROP_VWAS:3" in replay_command("PROP_VWAS", 3, "x")
    assert "--no-enable-long-bull" in replay_command("PROP_VWAS", 3, "x")


if __name__ == "__main__":
    main()
