#!/usr/bin/env python3
"""Fast data-driven Governor + exit-geometry optimizer.

Reads beta/trade_data.csv (9,722 completed live+shadow trades with MFE/MAE)
and sweeps:
  * Governor LEVEL_REQS (WR floors per leverage level)
  * Governor size-mult sensitivity to avg_r
  * BE arm R (lock to breakeven when MFE >= arm)
  * Trail distance R (trail at MFE - trail once armed)

For each config it re-gates every trade through the Governor rules, simulates
the exit geometry using MFE/MAE, and reports net return / WR / DD / PF.
No full-year replay — runs in seconds.
"""
from __future__ import annotations

import csv
import itertools
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRADE_CSV = ROOT / "beta" / "trade_data.csv"


def load_rows(path: Path):
    rows = []
    with path.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append(r)
    return rows


def f(v, d=0.0):
    try:
        x = float(v)
        return x if math.isfinite(x) else d
    except (TypeError, ValueError):
        return d


# ---- Governor cell model (mirrors beta/governor.py) -----------------------
CELL_KEYS = {}  # (side, entry_type) -> {n, wins, reward_r_sum, atr_sum, rsi_sum, st_sum, vol_sum}


def cell_key(side: str, entry_type: str) -> str:
    return f"{(side or '?').upper()}|{(entry_type or '-').upper()}"


def build_cells(rows, min_abs_r: float):
    """Build cell statistics from rows that pass the 1R noise filter."""
    cells = {}
    for r in rows:
        reward_r = f(r.get("reward_r"))
        if abs(reward_r) < min_abs_r:
            continue
        key = cell_key(r.get("side"), r.get("entry_type"))
        c = cells.setdefault(key, {"n": 0, "wins": 0, "reward_r_sum": 0.0,
                                   "atr_sum": 0.0, "rsi_sum": 0.0, "st_sum": 0.0, "vol_sum": 0.0})
        c["n"] += 1
        if reward_r > 0:
            c["wins"] += 1
        c["reward_r_sum"] += reward_r
        c["atr_sum"] += f(r.get("atr"))
        c["rsi_sum"] += f(r.get("rsi"))
        c["st_sum"] += f(r.get("supertrend"))
        c["vol_sum"] += f(r.get("volume"))
    return cells


def cell_stats(cells, key):
    c = cells.get(key)
    if not c or c["n"] == 0:
        return {"n": 0, "wr": 0.0, "avg_r": 0.0}
    return {
        "n": c["n"],
        "wr": 100.0 * c["wins"] / c["n"],
        "avg_r": c["reward_r_sum"] / c["n"],
    }


# ---- Governor gating ------------------------------------------------------
LEVEL_REQS_DEFAULT = {
    1: (5, 50.0), 2: (5, 55.0), 3: (5, 60.0), 4: (5, 65.0), 5: (5, 70.0),
}


def governor_level(n: int, wr: float, level_reqs: dict, tol: float) -> int:
    best = 0
    for lev in range(5, 0, -1):
        req_trades, req_wr = level_reqs[lev]
        if n >= req_trades and wr >= req_wr - tol:
            best = lev
            break
    return best


def filter_level(atr_pct: float, rsi: float, st: float, vol: float,
                 side: str, entry_type: str,
                 atr_floor: float, vol_min: float) -> int:
    """Cumulative L1-L5 confirmation (mirrors beta/governor.py)."""
    values = (atr_pct, rsi, st, vol)
    if not any(v != 0.0 for v in values):
        return 1
    passed = ["evidence"]
    if atr_pct < atr_floor:
        return 1
    passed.append("atr")
    side = (side or "").upper()
    kind = (entry_type or "").upper()
    cur_rsi = rsi
    if kind in ("BOUNCE", "FAKEOUT", "SWEEP"):
        rsi_ok = (cur_rsi <= 30.0 if side == "LONG" else cur_rsi >= 70.0)
    elif kind == "BREAKOUT":
        rsi_ok = cur_rsi >= 50.0 if side == "LONG" else cur_rsi <= 50.0
    elif kind == "RETEST":
        rsi_ok = cur_rsi >= 45.0 if side == "LONG" else cur_rsi <= 55.0
    else:
        rsi_ok = 35.0 <= cur_rsi <= 65.0
    if not rsi_ok:
        return 2
    passed.append("rsi")
    st_ok = ((side == "LONG" and st > 0) or (side == "SHORT" and st < 0))
    if kind in ("BOUNCE", "FAKEOUT", "SWEEP"):
        st_ok = True
    if not st_ok:
        return 3
    passed.append("supertrend")
    if vol < vol_min:
        return 4
    passed.append("volume")
    return 5


def size_mult(avg_r: float, size_min: float, size_max: float,
              sensitivity: float, known: bool, ind_score: int) -> float:
    if avg_r >= 0:
        m = 1.0 + min(size_max - 1.0, avg_r * sensitivity)
    else:
        m = max(size_min, 1.0 + avg_r * 0.25)
    if known:
        m *= max(0.80, min(1.20, 1.0 + 0.05 * ind_score))
    return max(size_min, min(size_max, m))


# ---- Exit geometry simulation ---------------------------------------------
def simulate_exit(reward_r: float, mfe_r: float, mae_r: float,
                  be_arm_r: float, trail_r: float, sl_mult: float) -> float:
    """
    Simulate exit given the trade's MFE/MAE in R units.
    
    BE arm: if MFE >= be_arm_r, the trade is locked to BE (worst case 0R loss).
    Trail: once MFE >= be_arm_r + trail_r, trail activates; exit at MFE - trail_r.
    SL: if MAE <= -sl_mult (in R), stopped out at -sl_mult.
    
    Returns final R multiple.
    """
    # Hard stop: if price went against us beyond SL, we're out at -sl_mult
    # (approximation: if MAE reached -sl_mult, we were stopped)
    if mae_r <= -sl_mult:
        return -sl_mult

    # Did we arm BE?
    armed = mfe_r >= be_arm_r

    if not armed:
        # Never reached BE arm; exit at the actual reward_r (original exit)
        return reward_r

    # Armed BE: worst case is 0R (breakeven)
    # Trail check: if MFE reached arm + trail, we trail
    trail_trigger = be_arm_r + trail_r
    if mfe_r >= trail_trigger:
        # Trail exit: MFE - trail distance, but not below 0 (BE lock)
        trail_exit = mfe_r - trail_r
        return max(0.0, trail_exit)
    else:
        # Armed but didn't reach trail trigger: locked at BE (0R worst case)
        # Exit at max(reward_r, 0) since BE protects downside
        return max(reward_r, 0.0)


# ---- Main optimization -----------------------------------------------------
def main():
    rows = load_rows(TRADE_CSV)
    print(f"Loaded {len(rows)} trades from {TRADE_CSV}")

    # Build cell stats using 1R noise filter
    cells = build_cells(rows, min_abs_r=1.0)

    # Parameter grids
    wr_floor_grids = [
        {"name": "current_50_55_60_65_70", "floors": {1: 50.0, 2: 55.0, 3: 60.0, 4: 65.0, 5: 70.0}},
        {"name": "low_35_40_45_50_55", "floors": {1: 35.0, 2: 40.0, 3: 45.0, 4: 50.0, 5: 55.0}},
        {"name": "lower_30_35_40_45_50", "floors": {1: 30.0, 2: 35.0, 3: 40.0, 4: 45.0, 5: 50.0}},
        {"name": "aggressive_25_30_35_40_45", "floors": {1: 25.0, 2: 30.0, 3: 35.0, 4: 40.0, 5: 45.0}},
    ]

    sensitivity_grids = [0.25, 0.5, 0.75, 1.0]
    be_arm_grids = [0.2, 0.4, 0.6, 0.8]
    trail_grids = [0.5, 1.0, 1.5]
    sl_mult_grids = [1.1, 1.35, 1.6]
    atr_floor_grids = [0.001, 0.002, 0.003]
    vol_min_grids = [0.8, 1.0, 1.2]

    results = []

    for wfg in wr_floor_grids:
        floors = wfg["floors"]
        level_reqs = {lev: (5, floors[lev]) for lev in range(1, 6)}
        for sens in sensitivity_grids:
            for be_arm in be_arm_grids:
                for trail in trail_grids:
                    if trail <= be_arm:
                        continue  # trail must exceed arm
                    for sl_mult in sl_mult_grids:
                        for atr_floor in atr_floor_grids:
                            for vol_min in vol_min_grids:
                                total_r = 0.0
                                wins = 0
                                losses = 0
                                gross_profit = 0.0
                                gross_loss = 0.0
                                equity = 1.0
                                peak = 1.0
                                max_dd = 0.0
                                n_trades = 0

                                for r in rows:
                                    reward_r = f(r.get("reward_r"))
                                    mfe_r = f(r.get("mfe_r"))
                                    mae_r = f(r.get("mae_r"))
                                    side = r.get("side", "")
                                    entry_type = r.get("entry_type", "")
                                    atr = f(r.get("atr"))
                                    rsi = f(r.get("rsi"))
                                    st = f(r.get("supertrend"))
                                    vol = f(r.get("volume"))
                                    price = f(r.get("entry_price"))

                                    # Noise filter
                                    if abs(reward_r) < 1.0:
                                        continue

                                    # Governor cell lookup
                                    key = cell_key(side, entry_type)
                                    stats = cell_stats(cells, key)
                                    n = stats["n"]
                                    wr = stats["wr"]
                                    avg_r = stats["avg_r"]

                                    # Evidence level
                                    ev_lev = governor_level(n, wr, level_reqs, tol=1.5)
                                    if ev_lev == 0:
                                        continue  # Governor blocks

                                    # ATR pct
                                    atr_pct = (atr / price) if price > 0 else 0.0

                                    # Filter level
                                    fil_lev = filter_level(atr_pct, rsi, st, vol, side,
                                                           entry_type, atr_floor, vol_min)

                                    # Final leverage = min(evidence, filter)
                                    lev = min(ev_lev, fil_lev)
                                    if lev == 0:
                                        continue

                                    # Size mult
                                    known = any(v != 0.0 for v in (atr_pct, rsi, st, vol))
                                    ind_score = max(0, 0)  # simplified
                                    sm = size_mult(avg_r, 0.55, 1.25, sens, known, ind_score)

                                    # Simulate exit
                                    final_r = simulate_exit(reward_r, mfe_r, mae_r,
                                                            be_arm, trail, sl_mult)

                                    # PnL in R units, scaled by leverage and size
                                    trade_r = final_r * lev * sm
                                    total_r += trade_r
                                    n_trades += 1

                                    if trade_r > 0:
                                        wins += 1
                                        gross_profit += trade_r
                                    else:
                                        losses += 1
                                        gross_loss += abs(trade_r)

                                    # Drawdown tracking (in R)
                                    equity += trade_r * 0.01  # approximate 1% per R
                                    if equity > peak:
                                        peak = equity
                                    dd = (peak - equity) / peak * 100.0
                                    if dd > max_dd:
                                        max_dd = dd

                                wr_pct = 100.0 * wins / max(n_trades, 1)
                                pf = gross_profit / max(gross_loss, 1e-9)

                                # Score: reward return and PF, penalize DD
                                score = total_r * 1.0 + (pf - 1.0) * 10.0 + (wr_pct - 50.0) * 0.1 - max_dd * 0.5

                                results.append({
                                    "config": {
                                        "wr_floors": wfg["name"],
                                        "floors": floors,
                                        "size_sens": sens,
                                        "be_arm_r": be_arm,
                                        "trail_r": trail,
                                        "sl_mult": sl_mult,
                                        "atr_floor": atr_floor,
                                        "vol_min": vol_min,
                                    },
                                    "n_trades": n_trades,
                                    "total_r": round(total_r, 3),
                                    "wr_pct": round(wr_pct, 2),
                                    "profit_factor": round(pf, 3),
                                    "max_dd_pct": round(max_dd, 2),
                                    "score": round(score, 3),
                                })

    # Sort by score desc
    results.sort(key=lambda x: x["score"], reverse=True)

    print("\n=== TOP 10 CONFIGS ===")
    for i, res in enumerate(results[:10]):
        c = res["config"]
        print(f"\n#{i+1} score={res['score']} | total_r={res['total_r']} | "
              f"n={res['n_trades']} | WR={res['wr_pct']}% | PF={res['profit_factor']} | DD={res['max_dd_pct']}%")
        print(f"   {c['wr_floors']} | sens={c['size_sens']} | BE_arm={c['be_arm_r']}R | "
              f"trail={c['trail_r']}R | SL={c['sl_mult']}R | atr_floor={c['atr_floor']} | vol_min={c['vol_min']}")

    # Save full results
    out = ROOT / "sim" / "state" / "governor_optimize_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"results": results[:50]}, indent=2), encoding="utf-8")
    print(f"\nFull report saved to {out}")


if __name__ == "__main__":
    main()
