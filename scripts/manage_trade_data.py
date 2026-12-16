#!/usr/bin/env python3
"""Audit and compact trade_data CSVs without touching live logic.

Usage:
    python3 scripts/manage_trade_data.py stats  beta/trade_data.csv live/trade_data.csv
    python3 scripts/manage_trade_data.py dedupe beta/trade_data.csv
    python3 scripts/manage_trade_data.py prune-low beta/trade_data.csv --min-r 0.10
    python3 scripts/manage_trade_data.py compact beta/trade_data.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import shutil
import time
from pathlib import Path

KEY = ("mode", "strategy", "entry_ts", "slot_no")


def load(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        return list(reader.fieldnames or []), list(reader)


def _rewrite(path: Path, header: list[str], rows: list[dict]) -> Path:
    bak = path.with_suffix(path.suffix + ".bak")
    if path.exists():
        shutil.copy2(path, bak)
    tmp = path.with_suffix(".csv.tmp")
    rows.sort(key=lambda r: float(r.get("exit_ts") or 0.0))
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in header})
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return bak


def stats(path: Path) -> None:
    header, rows = load(path)
    seen: set[tuple] = set()
    dupes = 0
    modes: dict[str, int] = {}
    for row in rows:
        sig = tuple(str(row.get(k) or "") for k in KEY)
        dupes += sig in seen
        seen.add(sig)
        mode = str(row.get("mode") or "?")
        modes[mode] = modes.get(mode, 0) + 1
    print(f"{path}: rows={len(rows)} dupes={dupes} cols={len(header)} modes={modes}")


def dedupe(path: Path) -> None:
    header, rows = load(path)
    seen: set[tuple] = set()
    kept = []
    for row in rows:
        sig = tuple(str(row.get(k) or "") for k in KEY)
        if sig in seen:
            continue
        seen.add(sig)
        kept.append(row)
    bak = _rewrite(path, header, kept)
    print(f"{path}: kept={len(kept)} dropped={len(rows)-len(kept)} backup={bak}")


def prune_low(path: Path, min_r: float) -> None:
    header, rows = load(path)
    kept = [r for r in rows
            if str(r.get("mode")) != "shadow"
            or abs(float(r.get("reward_r") or 0.0)) >= abs(min_r)]
    bak = _rewrite(path, header, kept)
    print(f"{path}: kept={len(kept)} pruned={len(rows)-len(kept)} backup={bak}")


def compact(path: Path) -> None:
    header, rows = load(path)
    bak = _rewrite(path, header, rows)
    print(f"{path}: compacted rows={len(rows)} backup={bak}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("stats", "dedupe", "prune-low", "compact"))
    ap.add_argument("files", nargs="+")
    ap.add_argument("--min-r", type=float, default=0.10)
    args = ap.parse_args()
    for name in args.files:
        path = Path(name)
        if not path.is_file():
            print(f"missing: {path}")
            continue
        if args.command == "stats":
            stats(path)
        elif args.command == "dedupe":
            dedupe(path)
        elif args.command == "prune-low":
            prune_low(path, args.min_r)
        else:
            compact(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
