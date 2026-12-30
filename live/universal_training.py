"""Build a universal S/R training scenario from several SR strategy journals.

The universal scenario transfers only entry-type *behaviour*
(``SIDE|ENTRY_TYPE`` win rate / average R), never price levels, so any picked
strategy can start from the pooled S/R evidence before it has local samples.
"""
from __future__ import annotations

import csv
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

from live.sub_market_training import build_prior_cells

SCHEMA = "vultr.sub-market-priors.v1"
CAP_N = 120
MIN_ABS_R = 0.10  # drop scratch / time-stop noise from the training pool


def is_sr_strategy(key: str) -> bool:
    return str(key or "").strip().upper().startswith("SR_")


def _rows(path: Path) -> list[dict[str, str]]:
    try:
        with Path(path).open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))
    except (OSError, ValueError, TypeError):
        return []


def best_journal_per_strategy(paths: Iterable[str | Path]) -> dict[str, dict]:
    """Pick the journal with the most closed rows for each SR strategy."""
    best: dict[str, dict] = {}
    for path in paths or ():
        grouped: dict[str, list[dict[str, str]]] = {}
        for row in _rows(Path(path)):
            key = str(row.get("strategy") or "").strip()
            if not is_sr_strategy(key) or not row.get("exit_ts"):
                continue
            grouped.setdefault(key, []).append(row)
        for key, rows in grouped.items():
            if key not in best or len(rows) > len(best[key]["rows"]):
                best[key] = {"path": str(path), "rows": rows}
    return best


def _records(rows: Iterable[Mapping[str, Any]],
             min_abs_r: float = MIN_ABS_R) -> list[dict[str, Any]]:
    out = []
    for row in rows or ():
        try:
            reward = float(row.get("reward_r") or 0.0)
        except (TypeError, ValueError):
            reward = 0.0
        if abs(reward) < abs(float(min_abs_r or 0.0)):
            continue
        out.append({
            "side": str(row.get("side") or "short").lower(),
            "entry_type": str(row.get("entry_type") or "").upper(),
            "reward_r": reward,
        })
    return out


def side_fallback_cells(records: Iterable[Mapping[str, Any]],
                         cap_n: int = CAP_N) -> dict[str, dict]:
    """Pooled per-side cell (``SIDE|-``) for strategies without entry types."""
    out: dict[str, dict] = {}
    for side in ("SHORT", "LONG"):
        rows = [r for r in records if str(r.get("side", "")).upper() == side]
        if not rows:
            continue
        wins = sum(1 for r in rows if float(r.get("reward_r", 0.0)) > 0)
        out[f"{side}|-"] = {
            "n": min(int(cap_n), len(rows)),
            "raw_n": len(rows),
            "wr": round(100.0 * wins / len(rows), 3),
            "avg_r": round(sum(float(r.get("reward_r", 0.0))
                               for r in rows) / len(rows), 4),
        }
    return out


def build_universal_scenario(paths: Iterable[str | Path],
                             cap_n: int = CAP_N,
                             min_abs_r: float = MIN_ABS_R) -> dict:
    """Aggregate several SR journals into one universal prior payload.

    Trades whose realised ``|reward_r|`` is below ``min_abs_r`` are discarded:
    they are scratch / time-stop noise and should not teach the shared cells.
    """
    best = best_journal_per_strategy(paths)
    total_rows = sum(len(entry["rows"]) for entry in best.values())
    records: list[dict[str, Any]] = []
    strategies: dict[str, dict] = {}
    stamps: list[float] = []
    for key, entry in best.items():
        recs = _records(entry["rows"], min_abs_r=min_abs_r)
        records.extend(recs)
        strategies[key] = {"trades": len(recs),
                           "journal": Path(entry["path"]).name}
        for row in entry["rows"]:
            try:
                stamps.append(float(row.get("entry_ts") or 0.0))
            except (TypeError, ValueError):
                pass
    cells = build_prior_cells(records, cap_n=cap_n)
    for cell, payload in side_fallback_cells(records, cap_n=cap_n).items():
        cells.setdefault(cell, payload)
    stamps = [s for s in stamps if s > 0]
    payload = {
        "schema": SCHEMA,
        "source": "multi-SR",
        "note": ("Universal S/R entry-type priors pooled from multiple SR "
                 "strategy journals. Price levels stay market-local; only "
                 "side|entry_type behaviour transfers."),
        "strategies": strategies,
        "trades": len(records),
        "min_abs_r": float(min_abs_r),
        "dropped_low_r": int(total_rows - len(records)),
        "window": {
            "start_ts": int(min(stamps)) if stamps else 0,
            "end_ts": int(max(stamps)) if stamps else 0,
            "coverage_days": (round((max(stamps) - min(stamps)) / 86400.0, 2)
                              if stamps else 0.0),
        },
        "cells": cells,
        "generated_at": time.time(),
    }
    return payload


def default_journal_paths(root: str | Path) -> list[Path]:
    return sorted((Path(root) / "sim" / "state").glob(
        "trade_journal_offline_stats_*.csv"))


def write_scenario(path: str | Path, payload: Mapping[str, Any]) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        __import__("json").dumps(dict(payload), indent=2) + "\n",
        encoding="utf-8")
