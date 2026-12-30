#!/usr/bin/env python3
"""My bot: a small ensemble of independent SHORT signals on SOL_USDT.

Each signal is a different, simple market hypothesis (trend breakdown,
range-high rejection, momentum exhaustion). A tiny portfolio allocator caps
concurrent risk. Every position uses an ATR chandelier trail. This is the
"decision brain": many weak-but-independent shorts, risk-capped.
"""
from __future__ import annotations
import argparse, json
import numpy as np
import pandas as pd
from mybot.mybot import rsi, atr, load


def ema(x, span):
    return pd.Series(x).ewm(span=span, adjust=False).mean().to_numpy()


def signals(h, h4):
    c = h["close"].to_numpy(float); hi = h["high"].to_numpy(float)
    lo = h["low"].to_numpy(float)
    n = len(c)
    ema100 = ema(c, 100)
    r = rsi(c); a = atr(hi, lo, c)
    don20 = pd.Series(lo).rolling(20).min().shift(1).to_numpy()
    # Bollinger
    mid = pd.Series(c).rolling(20).mean().to_numpy()
    sd = pd.Series(c).rolling(20).std(ddof=0).to_numpy()
    upper = mid + 2*sd
    prev_c = np.r_[c[0], c[:-1]]
    # macro 4h trend
    h4c = h4["close"].to_numpy(float); h4e = ema(h4c, 50)
    macro = pd.Series((h4c < h4e).astype(float), index=h4.index).reindex(
        h.index, method="ffill").fillna(0.0).to_numpy()

    S = {}
    # 1) trend breakdown
    S["breakdown"] = (c < ema100) & (lo < don20) & (r < 55) & (macro > 0.5)
    # 2) upper-band rejection: was above upper BB last bar, closes back in
    S["bb_reject"] = (prev_c > upper) & (c < upper) & (r > 55) & (macro > 0.5)
    # 3) momentum exhaustion: RSI high while below long EMA (fade a bounce)
    S["rsi_fade"] = (r > 68) & (c > ema(c, 20)) & (c < ema100) & (macro > 0.5)
    # 4) range-high rejection in a downtrend
    hi20 = pd.Series(hi).rolling(20).max().shift(1).to_numpy()
    S["range_reject"] = (hi > hi20) & (c < hi20) & (macro > 0.5)
    # 5) failed recovery: closes back under the fast EMA while the macro
    #    trend is still down (bear-flag failure).
    ema20 = ema(c, 20)
    S["ema_fail"] = (prev_c > ema20) & (c < ema20) & (c < ema100) & (macro > 0.5)
    # 6) lower-high rejection: a new 20-bar high that fails to close there,
    #    inside a macro downtrend.
    S["lower_high"] = (hi >= hi20) & (c < hi20) & (c < ema100) & (macro > 0.5)
    return S


def backtest(csv, risk=0.0175, max_pos=5, atr_init=6.0, atr_trail=5.0,
             time_stop=480, fee=0.0005, signal_subset=None):
    h, h4 = load(csv)
    c = h["close"].to_numpy(float); hi = h["high"].to_numpy(float)
    lo = h["low"].to_numpy(float); a = atr(hi, lo, c)
    S = signals(h, h4)
    keys = signal_subset or list(S)
    n = len(c)
    eq = 10000.0; peak = eq; maxdd = 0.0
    pos = []   # dicts: entry,stop,notional,lowest,bars,src
    trades = []
    fees_total = 0.0
    risk_usd = eq * risk  # recompute at entry for compounding
    for i in range(120, n):
        # exits first
        for p in list(pos):
            p["bars"] += 1
            p["lowest"] = min(p["lowest"], lo[i])
            p["stop"] = min(p["stop"], p["lowest"] + atr_trail*a[i])
            hit = hi[i] >= p["stop"]
            if hit or p["bars"] >= time_stop:
                ex = p["stop"] if hit else c[i]
                pnl = (p["entry"]-ex)/p["entry"]*p["notional"]
                f = p["notional"]*fee*2
                fees_total += f
                eq += pnl - f
                trades.append({"pnl": pnl-f, "src": p["src"],
                               "bars": p["bars"],
                               "kind": "trail" if hit else "time"})
                pos.remove(p)
        # entries
        if len(pos) < max_pos and a[i] > 0:
            for k in keys:
                if S[k][i] and not any(p["src"] == k for p in pos):
                    entry = c[i]; stop = entry + atr_init*a[i]
                    dist = max((stop-entry)/entry, 1e-4)
                    budget = eq * risk
                    notional = min(budget/dist, eq*5.0/max_pos)
                    pos.append({"entry": entry, "stop": stop,
                                "notional": notional, "lowest": lo[i],
                                "bars": 0, "src": k})
        peak = max(peak, eq); maxdd = max(maxdd, (peak-eq)/peak)
    t = pd.DataFrame(trades)
    if len(t):
        w = t[t["pnl"] > 0]; l = t[t["pnl"] <= 0]
        pf = (w["pnl"].sum()/-l["pnl"].sum()) if len(l) and l["pnl"].sum() < 0 else 999.0
        wr = len(w)/len(t)*100
    else:
        pf, wr = 0.0, 0.0
    return {"return_pct": round((eq/10000-1)*100, 2), "trades": len(t),
            "win_rate_pct": round(wr, 1), "profit_factor": round(pf, 3),
            "max_drawdown_pct": round(maxdd*100, 2),
            "fees": round(fees_total, 2),
            "by_src": (t.groupby("src")["pnl"].agg(["count", "sum"]).round(2)
                       .to_dict() if len(t) else {})}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="SOL_USDT_1m_1year.csv")
    a = ap.parse_args()
    cfgs = {
        "ens_default": dict(atr_init=6, atr_trail=5, time_stop=480),
        "ens_trail7": dict(atr_init=8, atr_trail=7, time_stop=720),
        "ens_trail9": dict(atr_init=10, atr_trail=9, time_stop=720),
        "ens_trail9_tight": dict(atr_init=8, atr_trail=9, time_stop=720),
        "ens_3core": dict(atr_init=6, atr_trail=5, time_stop=480,
                          signal_subset=["breakdown","bb_reject","range_reject"]),
    }
    for name, kw in cfgs.items():
        print(name, json.dumps(backtest(a.csv, **kw)))
