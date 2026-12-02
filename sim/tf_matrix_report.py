#!/usr/bin/env python3
"""Build a ranked strategy/timeframe report from offline replay summaries."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RESULTS = ROOT / "sim" / "results" / "TF_base_test"


def _infer_from_run_id(run_id: str) -> tuple[str, str]:
    """Recover strategy/TF from legacy single-strategy run IDs."""
    if not run_id.startswith("single_"):
        return "?", "?"
    body = run_id.removeprefix("single_")
    for tf in ("15m", "30m", "12h", "6h", "4h", "2h", "1h"):
        suffix = f"_{tf}"
        if body.endswith(suffix):
            strategy = body[:-len(suffix)].replace("support_resistance", "SR_REJECTION")
            strategy = strategy.replace("bollinger", "BB_REVERSION")
            strategy = strategy.replace("supertrend", "ST_REVERSAL")
            strategy = strategy.replace("lpvr", "LPVR_PROXY")
            strategy = strategy.replace("td", "TD_EXHAUSTION")
            strategy = strategy.replace("kdj", "KDJ_EXHAUSTION")
            return strategy, tf
    return "?", "?"


def _strategy_key(summary: dict) -> str:
    enabled = summary.get("enabled_strategies") or []
    if len(enabled) == 1:
        return str(enabled[0])
    strategies = summary.get("strategies") or []
    if len(strategies) == 1:
        return str(strategies[0])
    return _infer_from_run_id(str(summary.get("run_id") or ""))[0]


def _timeframe(summary: dict) -> str:
    frames = summary.get("strategy_timeframes") or {}
    if len(frames) == 1:
        return str(next(iter(frames.values())))
    return _infer_from_run_id(str(summary.get("run_id") or ""))[1]


def _signal_entries(summary: dict) -> int:
    return sum(int(v) for v in (summary.get("entries_by_strategy") or {}).values())


def load_runs(result_dir: Path) -> list[dict]:
    runs = []
    for path in sorted(result_dir.glob("offline_summary_*.json")):
        summary = json.loads(path.read_text(encoding="utf-8"))
        if summary.get("runner") != "slot_engine_offline_testing.py":
            continue
        max_dd = float(summary.get("max_drawdown_pct") or 0.0)
        return_pct = float(summary.get("return_pct") or 0.0)
        runs.append({
            "strategy": _strategy_key(summary),
            "timeframe": _timeframe(summary),
            "return_pct": return_pct,
            "closed_trades": int(summary.get("closed_trades") or 0),
            "win_rate_pct": float(summary.get("win_rate_pct") or 0.0),
            "profit_factor": summary.get("profit_factor"),
            "max_drawdown_pct": max_dd,
            "signal_entries": _signal_entries(summary),
            "return_to_dd": round(return_pct / max(max_dd, 0.01), 3),
            "run_id": summary.get("run_id"),
            "summary_file": str(path),
        })
    return runs


def best_by_strategy(runs: Iterable[dict]) -> dict[str, dict]:
    best: dict[str, dict] = {}
    for run in runs:
        current = best.get(run["strategy"])
        if current is None or run["return_to_dd"] > current["return_to_dd"]:
            best[run["strategy"]] = run
    return best


def _fmt(value, suffix: str = "") -> str:
    if value is None:
        return "-"
    return f"{value}{suffix}"


def render_markdown(runs: list[dict]) -> str:
    tfs = sorted({r["timeframe"] for r in runs}, key=_tf_sort_key)
    ordered = sorted(runs, key=lambda r: (r["strategy"], _tf_sort_key(r["timeframe"])))
    lines = [
        "# TF Base Test Matrix",
        "",
        "Single-strategy, single-timeframe runs over the 1-year SOL CSV. Each run "
        "uses the same long overlay; `signal_entries` isolates native strategy entries.",
        "",
        "| Strategy | TF | 1y-Return% | Trades | WR | PF | Max DD | Signal entries | Return/DD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in ordered:
        lines.append(
            f"| {r['strategy']} | {r['timeframe']} | {_fmt(r['return_pct'], '%')} | "
            f"{r['closed_trades']} | {_fmt(r['win_rate_pct'], '%')} | "
            f"{_fmt(r['profit_factor'])} | {_fmt(r['max_drawdown_pct'], '%')} | "
            f"{r['signal_entries']} | {r['return_to_dd']} |"
        )

    best = best_by_strategy(runs)
    lines += [
        "",
        "## Best risk-adjusted timeframe per strategy",
        "",
        "| Strategy | TF | 1y-Return% | PF | Max DD | Signal entries |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key in sorted(best):
        r = best[key]
        lines.append(
            f"| {key} | {r['timeframe']} | {_fmt(r['return_pct'], '%')} | "
            f"{_fmt(r['profit_factor'])} | {_fmt(r['max_drawdown_pct'], '%')} | "
            f"{r['signal_entries']} |"
        )
    lines += ["", f"Timeframes present: {', '.join(tfs)}", ""]
    return "\n".join(lines)


def _tf_sort_key(tf: str) -> tuple[int, str]:
    order = {"15m": 15, "30m": 30, "1h": 60, "2h": 120,
             "4h": 240, "6h": 360, "12h": 720}
    return order.get(tf, 10_000), tf


def write_report(result_dir: Path, output_stem: str = "TF_base_test_summary") -> tuple[Path, Path]:
    runs = load_runs(result_dir)
    if not runs:
        raise SystemExit(f"no offline summaries found in {result_dir}")
    report = {
        "schema": "tf_base_test_v1",
        "result_dir": str(result_dir),
        "runs": runs,
        "best_by_return_to_drawdown": best_by_strategy(runs),
    }
    json_path = result_dir / f"{output_stem}.json"
    md_path = result_dir / f"{output_stem}.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(runs), encoding="utf-8")
    return json_path, md_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result-dir", default=str(DEFAULT_RESULTS))
    parser.add_argument("--output-stem", default="TF_base_test_summary")
    args = parser.parse_args()
    json_path, md_path = write_report(Path(args.result_dir), args.output_stem)
    print(json_path)
    print(md_path)


if __name__ == "__main__":
    main()
