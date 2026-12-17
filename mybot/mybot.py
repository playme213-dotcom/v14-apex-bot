#!/usr/bin/env python3
"""Independent short-bear bot for SOL_USDT (clean, robust design)."""
from __future__ import annotations
import argparse, json
import numpy as np
import pandas as pd


def rsi(close, n=14):
    d = np.diff(close, prepend=close[0])
    up = np.where(d > 0, d, 0.0); dn = np.where(d < 0, -d, 0.0)
    au = pd.Series(up).ewm(alpha=1/n, adjust=False).mean().to_numpy()
    ad = pd.Series(dn).ewm(alpha=1/n, adjust=False).mean().to_numpy()
    rs = au / np.where(ad == 0, np.nan, ad)
    return np.nan_to_num(100 - 100/(1+rs), nan=50.0)


def atr(high, low, close, n=14):
    prev = np.r_[close[0], close[:-1]]
    tr = np.maximum(high-low, np.maximum(abs(high-prev), abs(low-prev)))
    return pd.Series(tr).ewm(alpha=1/n, adjust=False).mean().to_numpy()


def load(csv):
    df = pd.read_csv(csv)
    df["dt"] = pd.to_datetime(df["datetime"], utc=True)
    x = df.set_index("dt")
    h = x.resample("1h").agg({"open":"first","high":"max","low":"min",
                              "close":"last"}).dropna()
    h4 = x.resample("4h").agg({"close":"last"}).dropna()
    return h, h4


def run(csv, risk=0.0175, lev=5.0, ema_slow=100, don_n=20, rsi_max=55,
        atr_init=6.0, atr_trail=5.0, time_stop=336, fee=0.0005,
        macro_ema=100):
    h, h4 = load(csv)
    close = h["close"].to_numpy(float); high = h["high"].to_numpy(float)
    low = h["low"].to_numpy(float)
    ema_s = pd.Series(close).ewm(span=ema_slow, adjust=False).mean().to_numpy()
    r = rsi(close); a = atr(high, low, close)
    don_low = pd.Series(low).rolling(don_n).min().shift(1).to_numpy()
    # 4h macro trend mapped onto 1h index
    h4c = h4["close"].to_numpy(float)
    h4e = pd.Series(h4c).ewm(span=macro_ema, adjust=False).mean().to_numpy()
    macro = pd.Series((h4c < h4e).astype(float), index=h4.index).reindex(
        h.index, method="ffill").fillna(0.0).to_numpy()

    eq = 10000.0; peak = eq; maxdd = 0.0; trade = []; pos = False
    entry = stop = notional = 0.0; lowest = 0.0; bars = 0
    for i in range(ema_slow + 2, len(close)):
        if not pos:
            if (close[i] < ema_s[i] and macro[i] > 0.5
                    and low[i] < don_low[i] and r[i] < rsi_max and a[i] > 0):
                entry = close[i]; stop = entry + atr_init*a[i]
                dist = max((stop-entry)/entry, 1e-4)
                notional = min(eq*risk/dist, eq*lev)
                lowest = low[i]; bars = 0; pos = True
        else:
            bars += 1; lowest = min(lowest, low[i])
            stop = min(stop, lowest + atr_trail*a[i])
            if high[i] >= stop or bars >= time_stop:
                ex = stop if high[i] >= stop else close[i]
                pnl = (entry-ex)/entry*notional
                fees = notional*fee*2
                eq += pnl - fees
                trade.append({"pnl": pnl-fees, "bars": bars,
                              "kind": "trail" if high[i] >= stop else "time",
                              "gross": pnl, "fee": fees})
                pos = False
        peak = max(peak, eq); maxdd = max(maxdd, (peak-eq)/peak)

    t = pd.DataFrame(trade)
    if len(t):
        w = t[t["pnl"] > 0]; l = t[t["pnl"] <= 0]
        pf = (w["pnl"].sum()/-l["pnl"].sum()) if len(l) and l["pnl"].sum() < 0 else 999.0
        wr = len(w)/len(t)*100
    else:
        pf, wr = 0.0, 0.0
    return {"return_pct": (eq/10000-1)*100, "trades": len(t),
            "win_rate_pct": wr, "profit_factor": pf,
            "max_drawdown_pct": maxdd*100,
            "fees": float(t["fee"].sum()) if len(t) else 0.0,
            "exits": t["kind"].value_counts().to_dict() if len(t) else {}}


CONFIGS = {
    "A_trend100_trail5": dict(atr_init=6, atr_trail=5, time_stop=336),
    "B_trend100_trail4": dict(atr_init=6, atr_trail=4, time_stop=336),
    "C_trend100_trail7": dict(atr_init=8, atr_trail=7, time_stop=480),
    "D_trend50_trail4":  dict(ema_slow=50, atr_init=6, atr_trail=4, time_stop=336),
    "E_rsi45_trail5":    dict(rsi_max=45, atr_init=6, atr_trail=5, time_stop=336),
    "F_trend200_trail5": dict(ema_slow=200, atr_init=6, atr_trail=5, time_stop=336),
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="SOL_USDT_1m_1year.csv")
    ap.add_argument("--sweep", action="store_true")
    a = ap.parse_args()
    rows = []
    for name, kw in CONFIGS.items():
        res = run(a.csv, **kw)
        rows.append((name, res))
        print(name, json.dumps({k: round(v, 2) if isinstance(v, float) else v
                                 for k, v in res.items()}))
