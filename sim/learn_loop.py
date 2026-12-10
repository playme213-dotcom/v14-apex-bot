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
          "sr_level", "atr", "rsi", "supertrend", "volume", "fng",
          "liquidation", "entry_type", "phase", "entry_ts", "exit_ts",
          "entry", "exit", "size",
          "notional", "pnl_usd", "fees_usd", "hold_min", "reward_r",
          "mfe_r", "mae_r", "quality", "exit_reason", "ret_pct"]

# Cleaner thresholds (mirror beta/learning.py so the loop and live agree).
MIN_ABS_R = 1.0         # keep only >=1R / <=-1R evidence (matches beta cleaner)
MAX_ABS_R = 12.0        # beyond this is a data error, not a trade
MIN_QUALITY = 0.30
MAX_FEE_SHARE = 0.60
MIN_MFE_R = 0.15        # never worked in our favour: no signal
MAX_ROWS = 10000        # hard cap on the cumulative learning journal

CSV_FIELDS = ["timestamp", "mode", "strategy", "side", "timeframe", "sr_level",
              "atr", "rsi", "supertrend", "volume", "fng", "liquidation",
              "entry_type", "phase", "entry_ts", "exit_ts", "entry_price",
              "exit_price", "size", "notional", "sl_dist", "gross_r",
              "reward_r", "fees_usd", "mfe_r", "mae_r", "quality", "pnl_usd",
              "exit_reason", "hold_min", "slot_no", "run_id"]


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
                "atr": round(_f(r.get("atr"), 0.0), 6),
                "rsi": round(_f(r.get("rsi"), 0.0), 4),
                "supertrend": round(_f(r.get("supertrend"), 0.0), 4),
                "volume": round(_f(r.get("volume"), 0.0), 4),
                "fng": int(_f(r.get("fng"), 0.0)),
                "liquidation": str(r.get("liquidation") or ""),
                "entry_type": str(r.get("entry_type") or ""),
                "phase": str(r.get("phase") or ""),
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
    # The journal is the Governor's evidence base, so persist only rows that
    # survive the same noise/quality cleaner the live book uses.
    rows = [row for row in rows if noise_reason(row) is None]
    rows = cap_rows(rows)
    STATE.mkdir(parents=True, exist_ok=True)
    with JOURNAL.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in FIELDS})


def cap_rows(rows: list[dict], cap: int = MAX_ROWS) -> list[dict]:
    """Keep the best ``cap`` rows: live protected, then quality/reward."""
    if len(rows) <= cap:
        return rows
    def score(row):
        live = 1_000_000.0 if str(row.get("mode")) == "live" else 0.0
        return live + _f(row.get("quality"), 0.0) + 0.5 * _f(row.get("reward_r"), 0.0)
    ranked = sorted(rows, key=score, reverse=True)[:cap]
    keys = {(str(r.get("run_id")), str(r.get("trade_id"))) for r in ranked}
    return [r for r in rows if (str(r.get("run_id")), str(r.get("trade_id"))) in keys]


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
        # Signal-type pooling: every strategy and timeframe that fires the same
        # side + entry type contributes to one shared cell.
        key = (f"{str(row['side']).upper()}|"
               f"{(row.get('entry_type') or '-').upper()}")
        cell = cells.setdefault(key, {"n": 0.0, "wins": 0.0, "reward_r": 0.0,
                                      "atr_sum": 0.0, "rsi_sum": 0.0,
                                      "st_sum": 0.0, "vol_sum": 0.0})
        r = _f(row.get("reward_r"), 0.0)
        entry = _f(row.get("entry"), 0.0)
        atr = _f(row.get("atr"), 0.0)
        atr_pct = (atr / entry) if (atr > 0 and entry > 0) else 0.0
        cell["n"] += weight
        cell["reward_r"] += r * weight
        cell["atr_sum"] += atr_pct * weight
        cell["rsi_sum"] += _f(row.get("rsi"), 0.0) * weight
        cell["st_sum"] += _f(row.get("supertrend"), 0.0) * weight
        cell["vol_sum"] += _f(row.get("volume"), 0.0) * weight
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
            "avg_atr": round(cell["atr_sum"] / cell["n"], 6),
            "avg_rsi": round(cell["rsi_sum"] / cell["n"], 4),
            "avg_st": round(cell["st_sum"] / cell["n"], 4),
            "avg_vol": round(cell["vol_sum"] / cell["n"], 4),
            "advisory_only": bool(cell["n"] < 5),
        }
    target = ROOT / "beta" / "strategy_pool" / "governor_state.json"
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"cells": len(payload["cells"]), "path": str(target)}


def run_once(index: int, bars: int, start: int, build_cache: bool = False) -> dict:
    run_id = f"loop{index:02d}_{int(time.time())}"
    cmd = [sys.executable, "slot_engine_offline_testing.py",
           "--engine", "governor",
           "--strategy-dir", "beta/strategies",
           "--csv", "SOL_USDT_1m_1year.csv",
           "--cache", "sim/cache/sol_1y_v14_features.npz",
           "--max-bars", str(bars), "--start-index", str(start),
           "--equity", "220", "--run-id", run_id, "--liq-enabled", "--quiet"]
    if build_cache:
        cmd.append("--build-cache")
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


ROOT_FIELDS = [
    "timestamp", "mode", "strategy", "side", "timeframe", "sr_level",
    "atr", "rsi", "supertrend", "volume", "fng", "liquidation",
    "entry_type", "phase", "entry_ts", "exit_ts", "entry_price",
    "exit_price", "size", "notional", "sl_dist", "gross_r", "reward_r",
    "fees_usd", "mfe_r", "mae_r", "quality", "pnl_usd", "exit_reason",
    "hold_min", "slot_no", "run_id",
]


def _root_signature(row: dict) -> tuple:
    """Stable identity for a trade across deterministic replay cycles."""
    return (
        str(row.get("mode") or ""), str(row.get("strategy") or ""),
        str(row.get("side") or ""), str(row.get("timeframe") or ""),
        str(row.get("sr_level") or ""), str(row.get("entry_type") or ""),
        int(_f(row.get("entry_ts"), 0.0)), int(_f(row.get("exit_ts"), 0.0)),
        str(row.get("slot_no") or ""), str(row.get("entry_price") or ""),
        str(row.get("exit_price") or ""),
    )


def _root_score(row: dict) -> float:
    live = 1_000_000.0 if str(row.get("mode") or "") == "live" else 0.0
    complete = 0.0 if str(row.get("exit_reason") or "").upper() == "REPLAY_END" else 100_000.0
    return live + complete + _f(row.get("quality"), 0.0) * 1000.0 + _f(
        row.get("reward_r"), 0.0)


def merge_root_rows(cap: int = MAX_ROWS) -> int:
    """Deduplicate and cap the canonical root CSV without resetting it.

    Replay cycles re-emit the same trades with new run IDs. We fold those by
    their natural trade signature, preserve the best copy, then keep at most
    ``cap`` rows with live/complete/high-quality evidence ranked first.
    """
    if not TRADE_CSV.exists():
        return 0
    import csv as _csv
    with TRADE_CSV.open(newline="", encoding="utf-8") as fh:
        reader = _csv.DictReader(fh)
        fields = list(reader.fieldnames or ROOT_FIELDS)
        best: dict[tuple, dict] = {}
        for row in reader:
            sig = _root_signature(row)
            old = best.get(sig)
            if old is None or _root_score(row) >= _root_score(old):
                best[sig] = row
    rows = list(best.values())
    if len(rows) > cap:
        keep = set(id(r) for r in sorted(rows, key=_root_score, reverse=True)[:cap])
        rows = [r for r in rows if id(r) in keep]
    with TRADE_CSV.open("w", newline="", encoding="utf-8") as fh:
        writer = _csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})
    return len(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycles", type=int, default=30)
    ap.add_argument("--bars", type=int, default=150000)
    ap.add_argument("--stride", type=int, default=120000)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--window", choices=["chunks", "full"], default="chunks",
                    help="chunks walk the year in --bars windows; full runs a "
                         "whole-year replay every cycle")
    ap.add_argument("--build-cache", action="store_true",
                    help="rebuild the feature cache on cycle 1")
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
        merge_root_rows()
        result = run_once(i, bars, start, build_cache=bool(args.build_cache and i == 1))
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
        rows = cap_rows(list(merged.values()))
        save(rows)
        gov = rebuild_governor(rows)
        root_rows = merge_root_rows()
        agg = aggregate(rows)
        report = {
            "cycles_done": i, "cycles_target": args.cycles,
            "window": args.window, "start": start, "bars": bars,
            "last_run": {k: summary.get(k) for k in
                         ("return_pct", "win_rate_pct", "closed_trades",
                          "profit_factor", "max_drawdown_pct", "recorded")},
            "last_run_trades": len(new), "kept": len(kept),
            "dropped": dict(dropped), "journal_rows": len(rows),
            "governor_cells": gov["cells"], "root_csv_rows": root_rows,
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
