#!/usr/bin/env python3
"""30-cycle record -> clean -> learn loop over the beta S/R Governor engine.

Every cycle replays a window of the one-year SOL CSV with the Governor engine
(``--engine governor``). That engine appends *both* the live book and the
rule-free shadow book to ``beta/trade_data.csv`` (the canonical root file beside
``slot_engine.py``). After each replay we ingest the rows it produced, score and
noise-clean them, fold the quality rows into a cumulative journal, then rebuild
``beta/strategy_pool/governor_state.json`` from that journal so the *next* cycle
enters with the lessons of the previous ones (+/- data, no over-fitting worry).

Shadow rows are recorded with weight 1, live rows are promoted to weight 2 by
the Governor rebuild, so confirmed live behaviour dominates the cell ledger.

Usage:
    python3 sim/learn_loop.py --cycles 30 --bars 150000
    python3 sim/learn_loop.py --cycles 30 --bars 524081 --window full
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
STATE = ROOT / "sim" / "state"
RESULTS = ROOT / "sim" / "results"
TRADE_CSV = ROOT / "beta" / "trade_data.csv"
JOURNAL = STATE / "learn_trades.csv"
REPORT = STATE / "learn_report.json"

FIELDS = ["run_id", "mode", "trade_id", "strategy", "side", "tf",
          "sr_level", "entry_ts", "exit_ts", "entry", "exit", "size",
          "notional", "pnl_usd", "fees_usd", "hold_min", "reward_r",
          "mfe_r", "mae_r", "quality", "exit_reason", "ret_pct"]

# Cleaner thresholds (mirror beta/learning.py so the loop and live agree).
MIN_ABS_R = 0.05        # flatter than this teaches nothing
MAX_ABS_R = 12.0        # beyond this is a data error, not a trade
MIN_QUALITY = 0.30
MAX_FEE_SHARE = 0.60
MIN_MFE_R = 0.15        # never worked in our favour: no signal

CSV_FIELDS = ["timestamp", "mode", "strategy", "side", "timeframe", "sr_level",
              "phase", "entry_ts", "exit_ts", "entry_price", "exit_price",
              "size", "notional", "sl_dist", "gross_r", "reward_r",
              "fees_usd", "mfe_r", "mae_r", "quality", "pnl_usd",
              "exit_reason", "hold_min", "slot_no"]


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _ts(text) -> float:
    """Parse an ISO timestamp from the replay summary into epoch seconds."""
    import datetime as _dt
    try:
        return _dt.datetime.fromisoformat(str(text)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def read_root_csv(min_ts: float = 0.0) -> list[dict]:
    """Read completed live+shadow rows from the canonical root trade CSV."""
    rows = []
    if not TRADE_CSV.exists():
        return rows
    with TRADE_CSV.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames or "mode" not in reader.fieldnames:
            return rows
        for r in reader:
            exit_ts = _f(r.get("exit_ts"), 0.0)
            if exit_ts < min_ts:
                continue
            entry = _f(r.get("entry_price"), 0.0)
            exit_px = _f(r.get("exit_price"), 0.0)
            notional = _f(r.get("notional"), 0.0)
            pnl = _f(r.get("pnl_usd"), 0.0)
            ret_pct = (pnl / notional * 100.0) if notional > 0 else 0.0
            rows.append({
                "run_id": str(r.get("run_id") or ""),
                "mode": str(r.get("mode") or "live"),
                "trade_id": (f"{r.get('mode','')}-{r.get('strategy','')}-"
                             f"{int(_f(r.get('entry_ts'),0))}-"
                             f"{r.get('slot_no') or 0}"),
                "strategy": str(r.get("strategy") or ""),
                "side": str(r.get("side") or ""),
                "tf": str(r.get("timeframe") or "?"),
                "sr_level": str(r.get("sr_level") or ""),
                "entry_ts": _f(r.get("entry_ts"), 0.0),
                "exit_ts": exit_ts,
                "entry": entry, "exit": exit_px,
                "size": _f(r.get("size"), 0.0),
                "notional": round(notional, 2),
                "pnl_usd": round(pnl, 4),
                "fees_usd": round(_f(r.get("fees_usd"), 0.0), 4),
                "hold_min": _f(r.get("hold_min"), 0.0),
                "reward_r": round(_f(r.get("reward_r"), 0.0), 4),
                "mfe_r": round(_f(r.get("mfe_r"), 0.0), 4),
                "mae_r": round(_f(r.get("mae_r"), 0.0), 4),
                "quality": round(_f(r.get("quality"), 0.0), 4),
                "exit_reason": str(r.get("exit_reason") or ""),
                "ret_pct": round(ret_pct, 4),
            })
    return rows


def noise_reason(row: dict) -> str | None:
    r = abs(_f(row.get("reward_r"), 0.0))
    if r < MIN_ABS_R:
        return "flat"
    if r > MAX_ABS_R:
        return "outlier"
    if _f(row.get("quality"), 0.0) < MIN_QUALITY:
        return "low_quality"
    if _f(row.get("notional"), 0.0) <= 0 or _f(row.get("size"), 0.0) <= 0:
        return "missing_size"
    if _f(row.get("mfe_r"), 0.0) < MIN_MFE_R:
        return "no_favourable_move"
    gross = abs(_f(row.get("pnl_usd"), 0.0)) + _f(row.get("fees_usd"), 0.0)
    if gross > 0 and _f(row.get("fees_usd"), 0.0) / gross > MAX_FEE_SHARE:
        return "fee_dominated"
    return None


def load_existing() -> list[dict]:
    if not JOURNAL.exists():
        return []
    with JOURNAL.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def save(rows: list[dict]) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in FIELDS})


def aggregate(rows: list[dict]) -> dict:
    by_strat: dict[str, dict] = {}
    by_side: dict[str, dict] = {}
    by_mode: dict[str, dict] = {}
    for row in rows:
        keys = ((by_strat, row["strategy"]),
                (by_side, f'{row["strategy"]}|{row["side"]}'),
                (by_mode, row["mode"]))
        for bucket, key in keys:
            cell = bucket.setdefault(key, {"n": 0, "wins": 0, "pnl": 0.0})
            cell["n"] += 1
            cell["pnl"] += _f(row["pnl_usd"])
            if _f(row["pnl_usd"]) > 0:
                cell["wins"] += 1

    def finish(bucket):
        out = {}
        for key, cell in bucket.items():
            out[key] = {"n": cell["n"],
                        "wr": round(100.0 * cell["wins"] / cell["n"], 2),
                        "pnl": round(cell["pnl"], 2)}
        return dict(sorted(out.items()))
    return {"by_strategy": finish(by_strat), "by_side": finish(by_side),
            "by_mode": finish(by_mode)}


def rebuild_governor(rows: list[dict]) -> dict:
    """Fold cleaned journal rows into beta/strategy_pool/governor_state.json."""
    cells: dict[str, dict] = {}
    for row in rows:
        if noise_reason(row) is not None:
            continue
        weight = 2.0 if str(row.get("mode")) == "live" else 1.0
        key = f"{str(row['side']).upper()}|{row['tf']}|{row.get('sr_level') or '-'}"
        cell = cells.setdefault(key, {"n": 0.0, "wins": 0.0, "reward_r": 0.0})
        r = _f(row.get("reward_r"), 0.0)
        cell["n"] += weight
        cell["reward_r"] += r * weight
        if r > 0:
            cell["wins"] += weight
    payload = {"schema": "vultr.governor.v2", "cells": {}}
    for key, cell in sorted(cells.items()):
        if cell["n"] <= 0:
            continue
        payload["cells"][key] = {
            "n": int(round(cell["n"])),
            "wins": int(round(cell["wins"])),
            "wr": round(100.0 * cell["wins"] / cell["n"], 3),
            "avg_r": round(cell["reward_r"] / cell["n"], 4),
            "advisory_only": bool(cell["n"] < 8),
        }
    target = ROOT / "beta" / "strategy_pool" / "governor_state.json"
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"cells": len(payload["cells"]), "path": str(target)}


def run_once(index: int, bars: int, start: int) -> dict:
    run_id = f"loop{index:02d}_{int(time.time())}"
    cmd = [sys.executable, "slot_engine_offline_testing.py",
           "--engine", "governor",
           "--strategy-dir", "beta/strategies",
           "--csv", "SOL_USDT_1m_1year.csv",
           "--cache", "sim/cache/sol_1y_v14_features.npz",
           "--max-bars", str(bars), "--start-index", str(start),
           "--equity", "220", "--run-id", run_id, "--quiet"]
    started = time.time()
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    out = (proc.stdout or "").strip().splitlines()
    tail = out[-1] if out else ((proc.stderr or "").strip().splitlines() or [""])[-1]
    summary_path = RESULTS / f"offline_summary_{run_id}.json"
    summary = {}
    if summary_path.exists():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except ValueError:
            summary = {}
    return {"run_id": run_id, "rc": proc.returncode, "tail": tail or "",
            "secs": round(time.time() - started, 1), "summary": summary}


def purge_replay_rows() -> None:
    """Drop earlier loop replay rows from the root CSV before a new cycle.

    A deterministic replay re-emits tens of thousands of shadow rows every
    cycle; keeping them all would bloat the file to hundreds of MB. The
    journal already retains the cleaned rows, so the CSV only needs to hold
    the current cycle's output.
    """
    if not TRADE_CSV.exists():
        return
    import csv as _csv
    with TRADE_CSV.open(newline="", encoding="utf-8") as fh:
        reader = _csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        kept = [r for r in reader
                if not str(r.get("run_id") or "").startswith("loop")]
    with TRADE_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in kept:
            w.writerow({k: r.get(k, "") for k in fields})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=30)
    ap.add_argument("--bars", type=int, default=150000)
    ap.add_argument("--stride", type=int, default=120000)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--window", choices=["chunks", "full"], default="chunks",
                    help="chunks walk the year in --bars windows; full runs a "
                         "whole-year replay every cycle")
    args = ap.parse_args()

    STATE.mkdir(parents=True, exist_ok=True)
    rows = load_existing()
    seen = {(str(r.get("run_id") or ""), r["trade_id"]) for r in rows}
    print(f"existing journal rows={len(rows)}")

    total_bars = 524081
    for i in range(1, args.cycles + 1):
        if args.window == "full" or args.bars >= total_bars:
            start, bars = 0, total_bars
        else:
            bars = args.bars
            start = args.start + ((i - 1) * args.stride) % max(total_bars - bars, 1)
        purge_replay_rows()
        result = run_once(i, bars, start)
        summary = result["summary"] or {}
        # Ingest exactly the rows this cycle recorded. Deterministic replays
        # re-emit the same trade_ids every cycle, so a global trade_id dedup
        # would swallow cycle 2+ and the Governor would never accumulate
        # evidence. Scope strictly to this run's run_id instead.
        cycle_run = result["run_id"]
        new = [r for r in read_root_csv()
               if str(r.get("run_id") or "") == cycle_run]
        for r in new:
            r["run_id"] = result["run_id"]
        kept, dropped = [], defaultdict(int)
        for r in new:
            why = noise_reason(r)
            if why:
                dropped[why] += 1
            else:
                kept.append(r)
        # A full-window replay is deterministic: the same candle re-emits the
        # same trade. Fold duplicates by their natural signature so the journal
        # stays bounded across 30 cycles instead of growing by ~66k rows a
        # cycle. The newest cycle's row wins (its governor state is the most
        # informed), which is what we want for cumulative learning.
        merged: dict[tuple, dict] = {
            (r["mode"], r["strategy"], r["side"], r["tf"],
             r["sr_level"], int(_f(r["entry_ts"], 0.0)),
             str(r["trade_id"]).split("-")[-1]): r
            for r in rows
        }
        for r in kept:
            merged[(r["mode"], r["strategy"], r["side"], r["tf"],
                    r["sr_level"], int(_f(r["entry_ts"], 0.0)),
                    str(r["trade_id"]).split("-")[-1])] = r
        rows = list(merged.values())
        save(rows)
        gov = rebuild_governor(rows)
        agg = aggregate(rows)
        report = {
            "cycles_done": i, "cycles_target": args.cycles,
            "window": args.window, "start": start, "bars": bars,
            "last_run": {k: summary.get(k) for k in
                         ("return_pct", "win_rate_pct", "closed_trades",
                          "profit_factor", "max_drawdown_pct", "recorded")},
            "last_run_trades": len(new), "kept": len(kept),
            "dropped": dict(dropped), "journal_rows": len(rows),
            "governor_cells": gov["cells"],
            "by_strategy": agg["by_strategy"], "by_side": agg["by_side"],
            "by_mode": agg["by_mode"],
        }
        REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
        flag = "FAIL" if result["rc"] != 0 else "ok"
        print(f"[{i:02d}/{args.cycles}] {flag} rc={result['rc']} "
              f"start={start} bars={bars} secs={result['secs']} "
              f"ret={summary.get('return_pct')} wr={summary.get('win_rate_pct')} "
              f"trades={len(new)} kept={len(kept)} drop={dict(dropped)} "
              f"journal={len(rows)} gov_cells={gov['cells']}")
        print(f"     {result['tail']}")
        if result["rc"] != 0:
            print("     stderr:", (result["tail"] or "")[:400])

    final = aggregate(rows)
    print("\n=== cumulative per-mode ===")
    for key, cell in final["by_mode"].items():
        print(f"  {key:<8} n={cell['n']:<6} WR={cell['wr']:>6}% pnl=${cell['pnl']:>9}")
    print("\n=== cumulative per-strategy ===")
    for key, cell in final["by_strategy"].items():
        print(f"  {key:<20} n={cell['n']:<6} WR={cell['wr']:>6}% pnl=${cell['pnl']:>9}")
    print("\n=== cumulative per side ===")
    for key, cell in final["by_side"].items():
        print(f"  {key:<28} n={cell['n']:<6} WR={cell['wr']:>6}% pnl=${cell['pnl']:>9}")


if __name__ == "__main__":
    main()
