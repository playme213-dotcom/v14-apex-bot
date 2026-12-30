"""Backtest the live S/R detector against multi-year 1m history.

Walk-forwards ``live.live_sr_detector.LiveSRDetector`` over rolling completed
candle windows, aggregates the zones it finds, and exports a watchable zone
list with:

    center, bias, touches, reversal rate, next-lower reach probability

The next-lower reach probability is computed *empirically* from the same
1m history: after each zone detection, did price reach below the zone's lo
within the look-ahead horizon (reached / attempts)?

Run locally only. Writes `live/notes/price_reaction_zones.md`.
"""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

# Allow running from repo root as `python3 scripts/backtest_price_reaction.py`.
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from live.live_sr_detector import LiveSRDetector, LiveSRConfig  # noqa: E402

DEFAULT_CSV = REPO_ROOT / "SOL_USDT_1m_1year.csv"
DEFAULT_NOTES = REPO_ROOT / "live" / "notes" / "price_reaction_zones.md"


def _load_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    need = {"open", "high", "low", "close", "volume"}
    missing = need - set(df.columns)
    if missing:
        raise ValueError(f"CSV missing columns: {sorted(missing)}")
    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_numeric(df["timestamp"], errors="coerce")
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close", "volume"]).reset_index(drop=True)
    return df


def _aggregate(detections: List[dict]) -> List[dict]:
    """Aggregate per-zone: occurrences, touches, reversal rate, confidence."""
    by_center: Dict[float, dict] = {}
    for d in detections:
        c = round(float(d["zone_center"]), 6)
        item = by_center.setdefault(
            c,
            {
                "zone_center": c,
                "bias": d["bias"],
                "occurrences": 0,
                "touches": 0,
                "reversal_rate_sum": 0.0,
                "live_score_sum": 0.0,
                "zone_lo": d["zone_lo"],
                "zone_hi": d["zone_hi"],
                "approach_up": 0,
                "approach_down": 0,
                "sweeps": 0,
                "reversal_confidence_sum": 0.0,
                "tpo_count": 0,
                "delta_balance_sum": 0.0,
            },
        )
        item["occurrences"] += 1
        item["touches"] += int(d.get("touches", 0) or 0)
        item["reversal_rate_sum"] += float(d.get("reversal_rate", 0.0) or 0.0)
        item["live_score_sum"] += float(d.get("live_score", 0.0) or 0.0)
        item["reversal_confidence_sum"] += float(
            d.get("reversal_confidence", 0.0) or 0.0)
        item["delta_balance_sum"] += float(d.get("delta_balance", 0.0) or 0.0)
        item["tpo_count"] += int(d.get("tpo_count", 0) or 0)
        item["approach_up"] += int(d.get("approach_up", 0) or 0)
        item["approach_down"] += int(d.get("approach_down", 0) or 0)
        item["sweeps"] += int(d.get("sweeps", 0) or 0)
        # Track lo/hi as the running min/max across detections of this level.
        item["zone_lo"] = min(float(item["zone_lo"]), float(d["zone_lo"]))
        item["zone_hi"] = max(float(item["zone_hi"]), float(d["zone_hi"]))

    out = []
    for item in by_center.values():
        occ = max(item["occurrences"], 1)
        out.append({
            "zone_center": item["zone_center"],
            "zone_lo": round(item["zone_lo"], 6),
            "zone_hi": round(item["zone_hi"], 6),
            "bias": item["bias"],
            "occurrences": occ,
            "touches": item["touches"],
            "touches_per_occurrence": round(item["touches"] / occ, 2),
            "reversal_rate": round(item["reversal_rate_sum"] / occ, 4),
            "live_score": round(item["live_score_sum"] / occ, 4),
            "reversal_confidence": round(item["reversal_confidence_sum"] / occ, 4),
            "delta_balance": round(item["delta_balance_sum"] / occ, 4),
            "tpo_count": item["tpo_count"],
            "approach_up": item["approach_up"],
            "approach_down": item["approach_down"],
            "sweeps": item["sweeps"],
            "sweep_rate": round(item["sweeps"] / max(item["touches"], 1), 4),
        })
    out.sort(key=lambda z: z["zone_center"])
    return out


def _next_lower_reach(
    df: pd.DataFrame,
    detections: List[dict],
    horizon_bars: int = 240,
) -> Dict[float, dict]:
    """Empirical next-lower reach probability from 1m history.

    For each zone detection at (timestamp i, zone_lo), scan forward up to
    ``horizon_bars`` completed candles. A "reach" is any low <= zone_lo.
    reach_probability = reached / attempts per aggregated zone center.
    """
    close = df["close"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    n = len(close)
    ts = None
    if "timestamp" in df.columns:
        ts = df["timestamp"].to_numpy(dtype=np.int64)

    per_center: Dict[float, dict] = {}
    for d in detections:
        idx = int(d.get("detect_idx", -1))
        if idx < 0 or idx + 1 >= n:
            continue
        lo = float(d["zone_lo"])
        center = round(float(d["zone_center"]), 6)
        item = per_center.setdefault(
            center,
            {"attempts": 0, "reached": 0, "zone_lo": lo},
        )
        item["attempts"] += 1
        end = min(n, idx + 1 + horizon_bars)
        reached = bool((low[idx + 1:end] <= lo).any())
        if reached:
            item["reached"] += 1

    out: Dict[float, dict] = {}
    for center, item in per_center.items():
        att = max(item["attempts"], 1)
        out[center] = {
            "next_lower_reach_attempts": att,
            "next_lower_reached": item["reached"],
            "next_lower_reach_probability": round(item["reached"] / att, 4),
            "next_lower_zone_lo": round(item["zone_lo"], 6),
            "next_lower_reach_horizon_bars": horizon_bars,
        }
    return out


def run_backtest(csv_path: Path, notes_path: Path,
                 lookback_bars: int = 240, step_bars: int = 60,
                 horizon_bars: int = 240, min_score: float = 0.45,
                 min_occurrences: int = 2) -> dict:
    df = _load_csv(csv_path)
    n = len(df)
    if n < lookback_bars + 2:
        raise ValueError(f"CSV too short: {n} bars")

    config = LiveSRConfig(
        lookback_bars=lookback_bars,
        min_score=min_score,
    )
    detector = LiveSRDetector(config)

    detections: List[dict] = []
    start = lookback_bars
    windows_scanned = 0
    while start < n:
        window = df.iloc[start - lookback_bars:start].reset_index(drop=True)
        # End-of-window price is the last completed candle close.
        current_price = float(window["close"].iloc[-1])
        zones = detector.detect(window, current_price)
        detect_idx = start - 1
        for z in zones:
            z = dict(z)
            z["detect_idx"] = detect_idx
            z["detect_price"] = current_price
            detections.append(z)
        start += step_bars
        windows_scanned += 1

    aggregated = _aggregate(detections)
    reach = _next_lower_reach(df, detections, horizon_bars=horizon_bars)

    for z in aggregated:
        c = z["zone_center"]
        if c in reach:
            z.update(reach[c])
        else:
            z.update({
                "next_lower_reach_attempts": 0,
                "next_lower_reached": 0,
                "next_lower_reach_probability": None,
                "next_lower_zone_lo": None,
                "next_lower_reach_horizon_bars": horizon_bars,
            })

    summary = {
        "csv": str(csv_path),
        "bars": int(n),
        "start": str(pd.to_datetime(df["timestamp"].iloc[0], unit="s", utc=True))
        if "timestamp" in df.columns else None,
        "end": str(pd.to_datetime(df["timestamp"].iloc[-1], unit="s", utc=True))
        if "timestamp" in df.columns else None,
        "lookback_bars": lookback_bars,
        "step_bars": step_bars,
        "horizon_bars": horizon_bars,
        "min_score": min_score,
        "min_occurrences": min_occurrences,
        "windows_scanned": windows_scanned,
        "total_zone_detections": len(detections),
        "distinct_levels": len(aggregated),
        "zones": aggregated,
    }
    _write_notes(summary, notes_path)
    return summary


def _write_notes(summary: dict, notes_path: Path) -> None:
    notes_path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    lines.append("# Price-Reaction Zone Watchlist (Backtest Export)")
    lines.append("")
    lines.append(f"Source CSV: `{summary['csv']}`")
    lines.append(f"Bars scanned: {summary['bars']:,}  "
                 f"1m range: {summary['start']} -> {summary['end']}")
    lines.append(
        f"Method: walk-forward `LiveSRDetector` over rolling "
        f"{summary['lookback_bars']}-bar completed-candle windows "
        f"(step {summary['step_bars']} bars), min_score={summary['min_score']}.")
    lines.append(
        "Next-lower reach probability is empirical: after each zone detection, "
        f"did price reach below the zone lo within {summary['horizon_bars']} "
        "bars (reached / attempts)?")
    lines.append("")
    lines.append(f"Windows scanned: {summary['windows_scanned']}")
    lines.append(f"Total zone detections: {summary['total_zone_detections']}")
    lines.append(f"Distinct levels: {summary['distinct_levels']}")
    lines.append("")
    watchable = [z for z in summary["zones"] if z["occurrences"] >= summary["min_occurrences"]]
    lines.append(f"## Watchable zones (recurred >= {summary['min_occurrences']} times, sorted by price)")
    lines.append(f"({len(watchable)} of {summary['distinct_levels']} distinct levels recurred)")
    lines.append("")
    lines.append(
        "| center | bias | occurrences | touches | touches/occ | reversal_rate | "
        "live_score | next_lower_reach_prob | reach_attempts | reach_horizon_bars |")
    lines.append(
        "|---|---|---|---|---|---|---|---|---|---|")
    for z in watchable:
        p = z["next_lower_reach_probability"]
        p_txt = "n/a" if p is None else f"{p:.4f}"
        lines.append(
            f"| {z['zone_center']} | {z['bias']} | {z['occurrences']} | "
            f"{z['touches']} | {z['touches_per_occurrence']} | "
            f"{z['reversal_rate']:.4f} | {z['live_score']:.4f} | "
            f"{p_txt} | {z['next_lower_reach_attempts']} | "
            f"{z['next_lower_reach_horizon_bars']} |")
    lines.append("")
    lines.append("## Top zones by reversal confidence")
    lines.append("")
    ranked = sorted(
        watchable,
        key=lambda z: (z["reversal_rate"], z["touches"], z["occurrences"]),
        reverse=True,
    )[:10]
    lines.append("| center | bias | reversal_rate | touches | occurrences | live_score |")
    lines.append("|---|---|---|---|---|---|")
    for z in ranked:
        lines.append(
            f"| {z['zone_center']} | {z['bias']} | {z['reversal_rate']:.4f} | "
            f"{z['touches']} | {z['occurrences']} | {z['live_score']:.4f} |")
    lines.append("")
    lines.append("## Methodology notes")
    lines.append("- Only completed candles are used; the forming candle is excluded.")
    lines.append("- Zone centers are volatility-scaled price bins from the detector.")
    lines.append("- `reversal_rate` is the detector's four-factor reversal score per zone.")
    lines.append("- Next-lower reach probability is *not* a forward-looking guarantee;")
    lines.append("  it is the historical empirical hit rate in this backtest window.")
    lines.append("")
    notes_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return notes_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Backtest price-reaction S/R zones.")
    ap.add_argument("--csv", default=str(DEFAULT_CSV), help="Path to 1m OHLCV CSV.")
    ap.add_argument("--notes", default=str(DEFAULT_NOTES), help="Output notes path.")
    ap.add_argument("--lookback-bars", type=int, default=240)
    ap.add_argument("--step-bars", type=int, default=60)
    ap.add_argument("--horizon-bars", type=int, default=240)
    ap.add_argument("--min-score", type=float, default=0.45)
    ap.add_argument("--min-occurrences", type=int, default=2,
                      help="min recurring detections for a level to appear in the watchable list")
    args = ap.parse_args()

    summary = run_backtest(
        Path(args.csv), Path(args.notes),
        lookback_bars=args.lookback_bars,
        step_bars=args.step_bars,
        horizon_bars=args.horizon_bars,
        min_score=args.min_score,
        min_occurrences=args.min_occurrences,
    )
    print(f"Backtest complete: {summary['distinct_levels']} distinct levels "
          f"from {summary['total_zone_detections']} detections.")
    print(f"Notes written to: {summary.get('notes_path', args.notes)}")
    watchable = [z for z in summary["zones"] if z["occurrences"] >= summary["min_occurrences"]]
    top = sorted(watchable, key=lambda z: (z["reversal_rate"], z["touches"]), reverse=True)[:5]
    for z in top:
        print(f"  {z['zone_center']} {z['bias']} rev={z['reversal_rate']:.3f} "
              f"touches={z['touches']} occ={z['occurrences']} "
              f"reach_p={z['next_lower_reach_probability']}")


if __name__ == "__main__":
    main()
