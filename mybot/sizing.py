#!/usr/bin/env python3
"""My bot sizing study: risk-scaled vs fixed vs compounding, and cumulative
(increasing) entries / pyramiding.

Signals are the two that survived: Donchian breakdown + range-high rejection,
SHORT only, ATR chandelier trail. Sizing is the only thing that changes.
"""
from __future__ import annotations
import argparse, json
import numpy as np
import pandas as pd
from mybot.mybot import atr, load
from mybot.ensemble import signals


def mtm(pos, price):
    return sum(t["notional"] * (t["px"] - price) / t["px"] for t in pos["tranches"])


def backtest(csv, sizing="risk", risk=0.012, fixed_frac=0.10,
             fixed_usd=1000.0, max_pos=3, atr_init=5.0, atr_trail=6.0,
             time_stop=480, fee=0.0005, pyramid=False, pyr_step=1.0,
             pyr_add=0.5, max_adds=2, signal_subset=None):
    h, h4 = load(csv)
    c = h["close"].to_numpy(float); hi = h["high"].to_numpy(float)
    lo = h["low"].to_numpy(float); a = atr(hi, lo, c)
    S = signals(h, h4)
    keys = signal_subset or ["breakdown", "range_reject"]
    n = len(c)
    eq = 10000.0; peak = eq; maxdd = 0.0
    pos = []; trades = []; fees_total = 0.0

    def size_notional(i, entry, stop):
        dist = max((stop - entry) / entry, 1e-4)
        if sizing == "risk":
            base = min(eq * risk / dist, eq * 5.0 / max_pos)
        elif sizing == "fixed":
            base = fixed_usd
        elif sizing == "compound":
            base = eq * fixed_frac
        else:
            raise ValueError(sizing)
        return base

    for i in range(120, n):
        for p in list(pos):
            p["bars"] += 1
            p["lowest"] = min(p["lowest"], lo[i])
            p["stop"] = min(p["stop"], p["lowest"] + atr_trail * a[i])
            # cumulative / increasing entry: add tranches as the short pays
            if pyramid and p["adds"] < max_adds and a[i] > 0:
                trig = p["entry0"] - (p["adds"] + 1) * pyr_step * a[i]
                if c[i] <= trig:
                    add_n = p["base"] * pyr_add
                    p["tranches"].append({"px": c[i], "notional": add_n})
                    p["adds"] += 1
            hit = hi[i] >= p["stop"]
            if hit or p["bars"] >= time_stop:
                ex = p["stop"] if hit else c[i]
                pnl = sum(t["notional"]*(t["px"]-ex)/t["px"] for t in p["tranches"])
                f = sum(t["notional"]*fee*2 for t in p["tranches"])
                fees_total += f
                eq += pnl - f
                trades.append({"pnl": pnl-f, "src": p["src"], "bars": p["bars"],
                               "kind": "trail" if hit else "time",
                               "tranches": len(p["tranches"])})
                pos.remove(p)
        if len(pos) < max_pos and a[i] > 0:
            for k in keys:
                if S[k][i] and not any(p["src"] == k for p in pos):
                    entry = c[i]; stop = entry + atr_init*a[i]
                    base = size_notional(i, entry, stop)
                    pos.append({"src": k, "entry0": entry, "stop": stop,
                                "lowest": lo[i], "bars": 0, "adds": 0,
                                "base": base,
                                "tranches": [{"px": entry, "notional": base}]})
        mt = eq + sum(mtm(p, c[i]) for p in pos)
        peak = max(peak, mt); maxdd = max(maxdd, (peak-mt)/peak)

    t = pd.DataFrame(trades)
    if len(t):
        w = t[t["pnl"] > 0]; l = t[t["pnl"] <= 0]
        pf = (w["pnl"].sum()/-l["pnl"].sum()) if len(l) and l["pnl"].sum() < 0 else 999.0
        wr = len(w)/len(t)*100
    else:
        pf, wr = 0.0, 0.0
    return {"return_pct": round((eq/10000-1)*100, 2), "trades": len(t),
            "win_rate_pct": round(wr, 1), "profit_factor": round(pf, 3),
            "max_drawdown_pct": round(maxdd*100, 2), "fees": round(fees_total, 2),
            "avg_tranches": round(float(t["tranches"].mean()), 2) if len(t) else 0}


CFG = [
    ("risk_only",          dict(sizing="risk", risk=0.012)),
    ("risk_aggressive",    dict(sizing="risk", risk=0.018)),
    ("fixed_$1000",        dict(sizing="fixed", fixed_usd=1000.0)),
    ("fixed_$2000",        dict(sizing="fixed", fixed_usd=2000.0)),
    ("compound_10pct",     dict(sizing="compound", fixed_frac=0.10)),
    ("compound_15pct",     dict(sizing="compound", fixed_frac=0.15)),
    ("cumulative_risk",    dict(sizing="risk", risk=0.012, pyramid=True,
                                pyr_step=1.0, pyr_add=0.5, max_adds=2)),
    ("cumulative_compound",dict(sizing="compound", fixed_frac=0.10, pyramid=True,
                                pyr_step=1.0, pyr_add=0.5, max_adds=2)),
    ("cumulative_3adds",   dict(sizing="risk", risk=0.010, pyramid=True,
                                pyr_step=1.0, pyr_add=0.4, max_adds=3)),
]

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="SOL_USDT_1m_1year.csv")
    a = ap.parse_args()
    for name, kw in CFG:
        r = backtest(a.csv, **kw)
        print(f"{name:22} {json.dumps(r)}")
