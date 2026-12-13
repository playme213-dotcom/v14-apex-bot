"""Autonomous learning loop for the v14.10 beta engine.

Every completed trade -- live or shadow -- is appended to a CSV journal. A
periodic cleaner removes *noise and low-quality* rows before the Governor
learns from them. The filter is outcome-agnostic: a +0.02R winner and a -0.02R
loser are both dropped, because neither carried information. Wins and losses of
real quality are both kept.

Journal fields carry gross/net R, fees, MFE/MAE (in R) and a quality score so
the cleaner's decisions are auditable rather than a black box.

Everything is plain csv/json so the live box can append and re-read it without
extra dependencies.
"""
from __future__ import annotations

import csv
import json
import math
import os
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional

JOURNAL_FIELDS = [
    "trade_id", "mode", "strategy", "side", "timeframe", "sr_level",
    "atr", "rsi", "supertrend", "phase",
    "entry_ts", "exit_ts", "entry_price", "exit_price", "size", "notional",
    "volume",
    "fng", "liquidation", "entry_type",
    "sl_dist", "gross_r", "reward_r", "fees_usd", "mfe_r", "mae_r",
    "quality", "pnl_usd", "exit_reason", "hold_min",
]

# ---- cleaner thresholds -------------------------------------------------
NOISE_MIN_ABS_R = 1.0       # keep only trades at or beyond 1R (both directions)
NOISE_MAX_ABS_R = 12.0       # beyond this is a data error, not a trade
NOISE_TIME_STOP_R = 0.20     # a time stop that barely moved is noise
MIN_QUALITY = 0.30           # low-quality evidence, win or lose
MIN_MFE_R = 0.15             # never worked in our favour: no signal
MAX_FEE_SHARE = 0.60         # fees ate most of the gross move: noise
MIN_CELL_SAMPLES = 8

# ---- dynamic quality floor ----
# As trade_data.csv fills up, the minimum quality required to keep a row
MIN_QUALITY_START = 0.30   # floor when the CSV is empty
MIN_QUALITY_CAP = 0.85     # ceiling as the CSV nears its row cap

def min_quality_for_count(count: int, cap: int = 10000) -> float:
    """Rising quality floor: more stored data => stricter bar to stay."""
    if cap <= 0:
        return MIN_QUALITY_START
    ratio = min(1.0, count / max(cap, 1))
    return round(MIN_QUALITY_START + (MIN_QUALITY_CAP - MIN_QUALITY_START) * ratio, 4)


def fair_sample_rows(rows: List[dict], cap: int = 10000,
                     protect_live: bool = True) -> List[dict]:
    """Cap a journal without selecting on outcome.

    Keeping the "best" rows biases the Governor: the quality score rewards
    favourable excursion, so a top-quality cap turns a 45% WR replay into a
    99% WR sample. Instead, protect live rows and take an evenly spaced,
    stratified sample of shadow rows across strategy/side/entry type. Both
    winners and losers survive in their original proportion.
    """
    def _ts_of(row):
        try:
            return float(row.get("entry_ts") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    rows = list(rows)
    if cap <= 0 or len(rows) <= cap:
        return sorted(rows, key=_ts_of)

    live = [r for r in rows if str(r.get("mode")) == "live"] if protect_live else []
    if len(live) >= cap:
        return sorted(live, key=_ts_of)[-cap:]
    shadow = [r for r in rows if not protect_live or str(r.get("mode")) != "live"]
    budget = cap - len(live)
    if budget >= len(shadow):
        return sorted(live + shadow, key=_ts_of)
    if budget <= 0:
        return sorted(live, key=_ts_of)

    buckets: Dict[tuple, List[dict]] = {}
    for row in shadow:
        key = (str(row.get("strategy") or ""), str(row.get("side") or ""),
               str(row.get("entry_type") or ""))
        buckets.setdefault(key, []).append(row)
    keys = sorted(buckets)
    quotas: Dict[tuple, int] = {key: 0 for key in keys}
    if budget < len(keys):
        for key in sorted(keys, key=lambda k: len(buckets[k]), reverse=True)[:budget]:
            quotas[key] = 1
    else:
        for key in keys:
            quotas[key] = 1
        remaining = budget - len(keys)
        weights = {key: len(buckets[key]) - quotas[key] for key in keys}
        total = sum(weights.values())
        used = 0
        fractions = []
        if total > 0:
            for key in keys:
                share = remaining * weights[key] / total
                extra = int(share)
                quotas[key] += extra
                used += extra
                fractions.append((share - extra, key))
        leftover = budget - sum(quotas.values())
        for _, key in sorted(fractions, reverse=True)[:max(0, leftover)]:
            quotas[key] += 1

    kept: List[dict] = []
    for key in keys:
        bucket = sorted(buckets[key], key=_ts_of)
        count = min(quotas.get(key, 0), len(bucket))
        if count <= 0:
            continue
        if count >= len(bucket):
            kept.extend(bucket)
            continue
        if count == 1:
            indices = [len(bucket) // 2]
        else:
            indices = sorted({round(j * (len(bucket) - 1) / (count - 1))
                              for j in range(count)})
        kept.extend(bucket[i] for i in indices)
    return sorted(live + kept, key=_ts_of)


def _f(value, default=float("nan")) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


@dataclass
class TradeRecord:
    trade_id: str
    mode: str
    strategy: str
    side: str
    timeframe: str
    sr_level: str
    atr: float
    rsi: float
    supertrend: float
    phase: str
    entry_ts: float
    exit_ts: float
    entry_price: float
    exit_price: float
    size: float
    notional: float
    volume: float
    fng: int
    liquidation: str
    entry_type: str
    sl_dist: float
    gross_r: float
    reward_r: float
    fees_usd: float
    mfe_r: float
    mae_r: float
    quality: float
    pnl_usd: float
    exit_reason: str
    hold_min: float


def trade_quality(gross_r: float, net_r: float, fees_usd: float,
                  mfe_r: float, pnl_usd: float) -> float:
    """How much did this trade teach us? Symmetric in win/loss.

    Components (all 0..1):
      progress  -- did price ever move in our favour (MFE in R)
      capture   -- how much of the favourable move survived to the exit
      fee_clean -- fees as a share of the gross PnL
    """
    progress = max(0.0, min(1.0, float(mfe_r) / 1.0))
    gross_abs = max(abs(float(gross_r)), 1e-9)
    capture = max(0.0, min(1.0, abs(float(net_r)) / gross_abs))
    if fees_usd > 0:
        fee_clean = max(0.0, 1.0 - float(fees_usd) / (abs(float(pnl_usd)) + float(fees_usd) + 1e-9))
    else:
        fee_clean = 1.0
    return round(0.45 * progress + 0.35 * capture + 0.20 * fee_clean, 4)


class TradeJournal:
    def __init__(self, path: Optional[str | Path] = None):
        root = Path(__file__).resolve().parent
        self.path = Path(path or root / "data" / "trade_journal.csv")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            with self.path.open("w", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=JOURNAL_FIELDS).writeheader()

    def append(self, record: TradeRecord) -> None:
        with self.path.open("a", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=JOURNAL_FIELDS).writerow(asdict(record))

    def rows(self) -> List[dict]:
        if not self.path.exists():
            return []
        with self.path.open("r", newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))


def _noise_reason(row: dict, min_quality: float = MIN_QUALITY) -> Optional[str]:
    """Return a discard reason, or ``None`` when the row is usable evidence.

    The checks never look at the sign of the result. A tiny winner is exactly
    as uninformative as a tiny loser.
    """
    r = _f(row.get("reward_r"))
    if not math.isfinite(r):
        return "non_numeric_reward"
    if abs(r) < NOISE_MIN_ABS_R:
        return "flat_outcome"
    if abs(r) > NOISE_MAX_ABS_R:
        return "outlier_reward"
    if _f(row.get("entry_price"), 0.0) <= 0 or _f(row.get("exit_price"), 0.0) <= 0:
        return "missing_price"
    if _f(row.get("sl_dist"), 0.0) <= 0:
        return "missing_stop"
    if _f(row.get("size"), 0.0) <= 0:
        return "missing_size"
    # A real loss is evidence. Never let the MFE/quality filters hide a
    # >=1R losing trade; only corrupt rows are discarded above.
    if r <= -NOISE_MIN_ABS_R:
        return None
    q = _f(row.get("quality"), 0.0)
    if not math.isfinite(q):
        q = 0.0
    if q < min_quality:
        return "low_quality"
    mfe = _f(row.get("mfe_r"), 0.0)
    if not math.isfinite(mfe):
        mfe = 0.0
    if mfe < MIN_MFE_R:
        return "never_worked"
    gross = abs(_f(row.get("gross_r"), 0.0))
    fees = abs(_f(row.get("fees_usd"), 0.0))
    if gross > 0 and fees > 0:
        # Compare fees and gross in the same units. ``gross_r`` is already in
        # risk units, so one risk unit is size * stop distance in dollars.
        risk_usd = max(_f(row.get("size"), 1.0) * _f(row.get("sl_dist"), 0.0), 1e-9)
        gross_usd = gross * risk_usd
        fee_share = fees / (gross_usd + fees + 1e-9)
        if fee_share > MAX_FEE_SHARE:
            return "fee_dominated"
    reason = str(row.get("exit_reason") or "")
    if reason == "TIME_STOP" and abs(r) < NOISE_TIME_STOP_R:
        return "time_stop_no_progress"
    return None


def clean_rows(rows: List[dict], min_quality: float = MIN_QUALITY
               ) -> tuple[List[dict], Dict[str, int]]:
    """Return the quality rows and a drop histogram.

    Duplicates are resolved *before* the noise filter and keep the highest
    quality copy, so a noisy first occurrence can never hide a later good one.
    """
    dropped: Dict[str, int] = {}
    best: Dict[str, dict] = {}
    order: List[str] = []
    for row in rows:
        tid = str(row.get("trade_id") or "")
        if not tid:
            tid = f"anonymous-{len(order)}"
        if tid not in best:
            best[tid] = row
            order.append(tid)
            continue
        dropped["duplicate"] = dropped.get("duplicate", 0) + 1
        if _f(row.get("quality"), 0.0) > _f(best[tid].get("quality"), 0.0):
            best[tid] = row
    kept: List[dict] = []
    for tid in order:
        row = best[tid]
        why = _noise_reason(row, min_quality=min_quality)
        if why:
            dropped[why] = dropped.get(why, 0) + 1
            continue
        kept.append(row)
    return kept, dropped


def clean_journal(journal: TradeJournal,
                  out_path: Optional[str | Path] = None) -> dict:
    rows = journal.rows()
    kept, dropped = clean_rows(rows)
    target = Path(out_path or journal.path.with_name("trade_journal_clean.csv"))
    with target.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=JOURNAL_FIELDS)
        writer.writeheader()
        writer.writerows(kept)
    return {"kept": len(kept), "dropped": dropped, "total": len(rows),
            "path": str(target)}


def cell_key(side: str, timeframe: str, entry_type: str) -> str:
    """Signal-type key shared by every strategy: ``SIDE|ENTRY_TYPE``.

    Dropping the strategy name *and* the timeframe means SR_BOLL_5M and
    SR_VWAP_1H both teach the same ``LONG|BREAKOUT`` cell. ``timeframe`` is
    kept in the signature for compatibility.
    """
    return f"{(side or '?').upper()}|{(entry_type or '-').upper()}"


def rebuild_governor(journal: TradeJournal,
                     out_path: Optional[str | Path] = None,
                     min_samples: int = MIN_CELL_SAMPLES) -> dict:
    """Fold cleaned evidence into per-cell stats. Live rows weigh double."""
    rows = journal.rows()
    total_rows = len(rows)
    dyn_min_q = min_quality_for_count(total_rows)
    cleaned_rows, dropped = clean_rows(rows, min_quality=dyn_min_q)
    cells: Dict[str, dict] = {}
    for row in cleaned_rows:
        weight = 2.0 if str(row.get("mode", "")).lower() == "live" else 1.0
        key = cell_key(row.get("side", ""), row.get("timeframe", ""),
                       row.get("entry_type", ""))
        cell = cells.setdefault(key, {"n": 0.0, "wins": 0.0, "reward_r": 0.0,
                                      "atr_sum": 0.0, "rsi_sum": 0.0,
                                      "st_sum": 0.0, "vol_sum": 0.0})
        r = _f(row.get("reward_r"), 0.0)
        entry = _f(row.get("entry_price"), 0.0)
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
            "advisory_only": bool(cell["n"] < min_samples),
        }
    target = Path(out_path or journal.path.with_name("governor_state.json"))
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"cells": len(payload["cells"]),
            "cleaned": {"kept": len(cleaned_rows), "total": total_rows,
                        "dropped": dropped},
            "path": str(target)}


def expected_cell_r(journal: TradeJournal, side: str, timeframe: str,
                    entry_type: str, fallback: float = 0.0) -> float:
    rows = [r for r in journal.rows() if not _noise_reason(r)]
    # Pool every timeframe: the Governor learns the signal type, not the TF.
    sel = [r for r in rows
           if str(r.get("side", "")).lower().startswith(side[:1].lower())
           and str(r.get("entry_type", "")).upper() == entry_type.upper()]
    if sel:
        return sum(_f(r.get("reward_r"), 0.0) for r in sel) / len(sel)
    return fallback


def journal_path_for(stats_file: Optional[str | Path],
                     mode: str = "live") -> Path:
    """Pick a journal beside the stats file so each replay stays isolated."""
    root = Path(__file__).resolve().parent / "data"
    if stats_file:
        p = Path(stats_file)
        suffix = "" if mode == "live" else f"_{mode}"
        return p.with_name(f"trade_journal_{p.stem}{suffix}.csv")
    if mode == "live":
        return root / "trade_journal.csv"
    if mode == "paper":
        return root / "trade_journal_paper.csv"
    return root / "trade_journal_shadow.csv"
