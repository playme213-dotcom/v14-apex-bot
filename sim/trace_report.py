#!/usr/bin/env python3
"""Summarise a decision-trace JSONL (see trace() in for_improvement/slot_engine.py).

Usage:
  python3 sim/trace_report.py sim/results/decision_trace_<run>.jsonl
  python3 sim/trace_report.py                 # latest decision_trace_*.jsonl in sim/results
"""
from __future__ import annotations

import glob
import json
import sys
from collections import Counter, defaultdict


def summarise(path: str) -> None:
    counts: Counter = Counter()
    per_strat: dict[str, Counter] = defaultdict(Counter)
    nums: dict[tuple, list] = defaultdict(list)
    n = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            ev = rec.get("event")
            if not ev:
                continue
            n += 1
            counts[ev] += 1
            if rec.get("strat"):
                per_strat[rec["strat"]][ev] += 1
            for k, v in rec.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    nums[(ev, k)].append(float(v))
    print(f"trace: {path}  records={n}")
    print("\nevents:")
    for ev, c in counts.most_common():
        print(f"  {ev:22} {c}")
    print("\nper strategy:")
    for strat, c in sorted(per_strat.items(), key=lambda x: -sum(x[1].values())):
        print(f"  {strat:20} " + " ".join(f"{k}={v}" for k, v in c.most_common(4)))
    print("\nmeans:")
    for (ev, k), vals in sorted(nums.items()):
        if k == "ts":
            continue
        print(f"  {ev}.{k:18} mean={sum(vals)/len(vals):.4g}  n={len(vals)}")


def main() -> None:
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        files = sorted(glob.glob("sim/results/decision_trace_*.jsonl"),
                       key=lambda p: __import__("os").path.getmtime(p))
        if not files:
            print("no decision_trace_*.jsonl in sim/results/")
            return
        path = files[-1]
    summarise(path)


if __name__ == "__main__":
    main()
