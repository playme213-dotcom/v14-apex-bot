#!/usr/bin/env python3
"""
BETA LONG TESTER — 1-year 1m backtest of the v14.8.1-beta BULL_LONG logic.

Copies the engine's long rules as closely as 1m bars allow:
  * Bullish gate (1D / 4H / 1H trend, 24H VWAP floor, RSI <= 68, ADX >= 18, ATR >= 0.20,
    1D ATR breaker) and the bearish gate must be CLOSED (bull_pass requires not macro_pass)
  * Long entry checks >= 2/4 (bullish wick/engulf, 60m-low sweep, 1m volume, 15m inflow)
  * Always 1x: notional = slot budget (T3 slot, 8.2% of equity), capped at 1.5% equity stop risk
  * SL = clip(max(0.60, 1.2*ATR, price - anchor_low + 0.25*ATR), <= 3*ATR)
  * BE at +0.8R, TP1 +1.5R (50% off, runner SL -> +0.75R), TP2 +2.5R,
    time stop (90m and <= -0.30R, or 180m without TP1)
  * 15m cooldown after exit, 3-loss -> 24h pause, -4% daily loss limit, one long at a time

No lookahead: higher-timeframe indicators only use CLOSED bars; the signal uses the closed 1m bar and
fills at its close. Intrabar: the stop is checked BEFORE targets (worst case).

Usage:
  python3 beta_long_tester.py [--csv PATH] [--equity 220] [--fee 0.0007] [--budget 0.082] [--min-score 2]
"""
import argparse, json, os, time
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("--csv", default=os.path.join(os.path.dirname(HERE), "SOL_USDT_1m_1year.csv"))
ap.add_argument("--equity", type=float, default=220.0)
ap.add_argument("--fee", type=float, default=0.0007, help="per side (taker 0.05%% + 0.02%% slip) -> 0.14%% round trip")
ap.add_argument("--budget", type=float, default=0.082, help="slot budget share (T3 slot = 8.2%%)")
ap.add_argument("--min-score", type=int, default=2)
ap.add_argument("--out", default=os.path.join(HERE, "results"))
A = ap.parse_args()
t0 = time.time()

# ---------------- data ----------------
df = pd.read_csv(A.csv, usecols=["timestamp", "open", "high", "low", "close", "volume"])
df["dt"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
df = df.sort_values("dt").drop_duplicates("dt").reset_index(drop=True)
df["dec"] = df["dt"] + pd.Timedelta(minutes=1)          # decision time = close of 1m bar
print(f"Loaded {len(df):,} bars  {df.dt.iloc[0]} -> {df.dt.iloc[-1]}")

def resample(rule):
    r = df.set_index("dt")[["open", "high", "low", "close", "volume"]].resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    r["close_time"] = r.index + pd.Timedelta(rule)
    return r

def tr(x):
    return pd.concat([x.high - x.low, (x.high - x.close.shift()).abs(), (x.low - x.close.shift()).abs()], axis=1).max(axis=1)

def attach(feat):
    """Align CLOSED higher-timeframe features to each 1m decision time."""
    global df
    f = feat.sort_values("close_time")
    df = pd.merge_asof(df.sort_values("dec"), f, left_on="dec", right_on="close_time", direction="backward").drop(columns="close_time")

# 1D
d1 = resample("1D"); e = d1.close.ewm(span=20, adjust=False).mean(); a = tr(d1).rolling(14).mean()
attach(pd.DataFrame({"close_time": d1.close_time, "d1_close": d1.close, "d1_ema": e, "d1_slope": e.diff(),
                     "d1_brk": (a <= 1.25 * a.rolling(30).mean()) | a.rolling(30).mean().isna()}))
# 4H
h4 = resample("4h"); e20 = h4.close.ewm(span=20, adjust=False).mean(); e50 = h4.close.ewm(span=50, adjust=False).mean()
attach(pd.DataFrame({"close_time": h4.close_time, "h4_e20": e20, "h4_e50": e50, "h4_slope": e20.diff()}))
# 1H
h1 = resample("1h"); t1 = tr(h1)
e20 = h1.close.ewm(span=20, adjust=False).mean(); e50 = h1.close.ewm(span=50, adjust=False).mean()
up = h1.high.diff(); dn = -h1.low.diff()
pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
trs = t1.rolling(14).sum().values
pdi = 100 * pd.Series(pdm).rolling(14).sum().values / (trs + 1e-9)
ndi = 100 * pd.Series(ndm).rolling(14).sum().values / (trs + 1e-9)
adx = pd.Series(100 * np.abs(pdi - ndi) / (pdi + ndi + 1e-9)).rolling(14).mean().values
dl = h1.close.diff(); rsi = 100 - 100 / (1 + dl.clip(lower=0).rolling(14).mean() / ((-dl.clip(upper=0)).rolling(14).mean() + 1e-9))
attach(pd.DataFrame({"close_time": h1.close_time, "h1_close": h1.close, "h1_e20": e20, "h1_e50": e50,
                     "atr": t1.rolling(14).mean(), "adx": adx, "rsi": rsi.values}))
# 15m flow
m15 = resample("15min"); mid = m15.close.rolling(20).mean(); sd = m15.close.rolling(20).std()
pctb = (m15.close - (mid - 2 * sd)) / (4 * sd + 1e-9)
mfv = ((m15.close - m15.low) - (m15.high - m15.close)) / (m15.high - m15.low + 1e-9) * m15.volume
cmf = mfv.rolling(20).sum() / (m15.volume.rolling(20).sum() + 1e-9)
attach(pd.DataFrame({"close_time": m15.close_time, "pctb": pctb, "cmf": cmf}))
df = df.sort_values("dt").reset_index(drop=True)

# 24H rolling VWAP
tp = (df.high + df.low + df.close) / 3
df["vwap"] = (tp * df.volume).rolling(1440, min_periods=240).sum() / (df.volume.rolling(1440, min_periods=240).sum() + 1e-9)

# ---------------- gates ----------------
c = df.close
bull = ((df.d1_close >= df.d1_ema * 0.985) & (df.d1_slope >= -0.05) &
        (df.h4_e20 >= df.h4_e50 * 0.985) & (df.h4_slope >= -0.02) &
        (df.h1_close >= df.h1_e20 * 0.985) & (df.h1_e20 >= df.h1_e50 * 0.985) &
        (c >= df.vwap * 0.998) & (df.rsi <= 68) & (df.adx >= 18) & (df.atr >= 0.20) & df.d1_brk.astype(bool))
bear = ((df.d1_close <= df.d1_ema * 1.015) & (df.d1_slope <= 0.05) & df.d1_brk.astype(bool) &
        (df.h4_e20 <= df.h4_e50 * 1.015) & (df.h4_slope <= 0.02) &
        (df.h1_close <= df.h1_e20 * 1.015) & (df.h1_e20 <= df.h1_e50 * 1.015) &
        (c <= df.vwap * 1.002) & (df.rsi >= 32) & (df.adx >= 18) & (df.atr >= 0.20))
bull_gate = (bull & ~bear).fillna(False).values

o, h, l = df.open, df.high, df.low
body = (c - o).abs(); rng = h - l; lw = np.minimum(o, c) - l
ll60 = l.shift(1).rolling(60).min()
cand = ((lw >= body * 1.05) & (c > o)) | ((c > o) & (body / (rng + 1e-9) > 0.55) & (c > c.shift(1)))
sweep = (l <= ll60 * 1.008) | (c <= ll60 * 1.010)
volok = df.volume >= 0.85 * df.volume.shift(1).rolling(20).mean()
flow = (df.pctb >= 0.05) & (df.cmf >= -0.08)
score = (cand.astype(int) + sweep.fillna(False).astype(int) + volok.fillna(False).astype(int) + flow.fillna(False).astype(int)).values
anchor = np.minimum(ll60.values, l.values)
print(f"Features ready in {time.time()-t0:.1f}s | bull gate open {bull_gate.mean()*100:.1f}% of minutes")

# ---------------- simulation ----------------
TP1, TP2, BE = 1.5, 2.5, 0.8
O, H, L, C = o.values, h.values, l.values, c.values
ATR = df.atr.values; TS = df.timestamp.values; DT = df.dt.dt.strftime("%Y-%m-%d").values
equity = A.equity; peak = equity; maxdd = 0.0
trades = []; pos = None
last_exit = -1e18; consec = 0; paused_until = -1e18
day = None; day_pnl = 0.0; fees_total = 0.0
eq_curve = []

def fill(px, qty):
    global fees_total
    f = px * qty * A.fee; fees_total += f; return f

for i in range(100, len(df)):
    if DT[i] != day:
        day = DT[i]; day_pnl = 0.0
    if pos is not None:
        p = pos
        bars = i - p["i"]; exit_px = None; reason = None
        if L[i] <= p["sl"]:
            exit_px = min(O[i], p["sl"]); reason = "SL" if not p["tp1"] else "RUNNER_SL"
        else:
            if not p["be"] and H[i] >= p["entry"] + BE * p["dist"]:
                p["be"] = True; p["sl"] = max(p["sl"], p["entry"])
            if not p["tp1"] and H[i] >= p["tp1p"]:
                q = round(p["qty"] * 0.5, 1); rem = round(p["qty"] - q, 1)
                if q < 0.1 or rem < 0.1:
                    exit_px = p["tp1p"]; reason = "TP1_FULL"
                else:
                    pnl = (p["tp1p"] - p["entry"]) * q - fill(p["tp1p"], q)
                    p["realized"] += pnl; equity += pnl; day_pnl += pnl
                    p["qty"] = rem; p["tp1"] = True; p["be"] = True
                    p["sl"] = round(p["entry"] + 0.75 * p["dist"], 2)
            elif p["tp1"] and H[i] >= p["tp2p"]:
                exit_px = p["tp2p"]; reason = "TP2"
            elif not p["tp1"] and ((bars >= 90 and C[i] <= p["entry"] - 0.30 * p["dist"]) or bars >= 180):
                exit_px = C[i]; reason = "TIME_STOP"
        if exit_px is not None:
            pnl = (exit_px - p["entry"]) * p["qty"] - fill(exit_px, p["qty"])
            p["realized"] += pnl; equity += pnl; day_pnl += pnl
            total = p["realized"]
            consec = consec + 1 if total < 0 else (0 if total > 0 else consec)
            if consec >= 3:
                paused_until = TS[i] + 24 * 3600; consec = 0
            trades.append({"entry_time": str(df.dt.iloc[p["i"]]), "exit_time": str(df.dt.iloc[i]), "entry": p["entry"],
                           "exit": round(exit_px, 3), "qty": p["q0"], "sl_dist": p["dist"], "score": p["score"],
                           "pnl": round(total, 4), "r": round(total / (p["q0"] * p["dist"] + 1e-9), 3),
                           "reason": reason, "mins": bars, "equity": round(equity, 2)})
            pos = None; last_exit = TS[i]
        peak = max(peak, equity); maxdd = max(maxdd, (peak - equity) / peak)
    elif (bull_gate[i] and score[i] >= A.min_score and TS[i] - last_exit >= 900 and TS[i] >= paused_until
          and day_pnl > -equity * 0.04 and not np.isnan(ATR[i]) and not np.isnan(anchor[i])):
        px = C[i]; atr = ATR[i]
        dist = round(min(max(0.60, 1.2 * atr, px - anchor[i] + 0.25 * atr), 3.0 * atr), 2)
        qty = max(0.1, round(equity * A.budget / px, 1))                       # ALWAYS 1x
        if qty * dist > equity * 0.015:
            qty = max(0.1, round(equity * 0.015 / dist, 1))
        if qty * px / 5.0 > equity * 0.95:
            continue
        f = fill(px, qty); equity -= f; day_pnl -= f
        pos = {"i": i, "entry": px, "qty": qty, "q0": qty, "dist": dist, "sl": round(px - dist, 2),
               "tp1p": round(px + TP1 * dist, 2), "tp2p": round(px + TP2 * dist, 2), "tp1": False, "be": False,
               "realized": -f, "score": int(score[i])}
    if i % 1440 == 0:
        eq_curve.append((DT[i], round(equity, 2)))

# ---------------- report ----------------
os.makedirs(A.out, exist_ok=True)
tdf = pd.DataFrame(trades)
n = len(tdf)
if n:
    wins = tdf[tdf.pnl > 0]; losses = tdf[tdf.pnl <= 0]
    pf = wins.pnl.sum() / (abs(losses.pnl.sum()) + 1e-9)
    tdf["month"] = tdf.exit_time.str[:7]
    monthly = tdf.groupby("month").agg(trades=("pnl", "size"), pnl=("pnl", "sum"), wr=("pnl", lambda x: (x > 0).mean() * 100)).round(2)
    by_reason = tdf.groupby("reason").agg(n=("pnl", "size"), pnl=("pnl", "sum")).round(2)
    by_score = tdf.groupby("score").agg(n=("pnl", "size"), wr=("pnl", lambda x: (x > 0).mean() * 100), avg_r=("r", "mean"), pnl=("pnl", "sum")).round(3)
else:
    pf = 0; monthly = by_reason = by_score = pd.DataFrame()
summary = {
    "data": os.path.basename(A.csv), "bars": len(df), "start": str(df.dt.iloc[0]), "end": str(df.dt.iloc[-1]),
    "bull_gate_open_pct": round(bull_gate.mean() * 100, 2), "start_equity": A.equity, "end_equity": round(equity, 2),
    "return_pct": round((equity / A.equity - 1) * 100, 2), "trades": n,
    "win_rate_pct": round((tdf.pnl > 0).mean() * 100, 2) if n else 0, "profit_factor": round(pf, 3),
    "avg_r": round(tdf.r.mean(), 3) if n else 0, "expectancy_usd": round(tdf.pnl.mean(), 4) if n else 0,
    "max_drawdown_pct": round(maxdd * 100, 2), "fees_paid": round(fees_total, 2),
    "fee_per_side": A.fee, "slot_budget": A.budget, "min_score": A.min_score,
}
print("\n================ BETA LONG 1x — 1 YEAR BACKTEST ================")
for k, v in summary.items():
    print(f"  {k:<20} {v}")
if n:
    print("\n-- Exit reasons --\n" + by_reason.to_string())
    print("\n-- By entry score --\n" + by_score.to_string())
    print("\n-- Monthly --\n" + monthly.to_string())
tag = f"score{A.min_score}_fee{A.fee}"
tdf.to_csv(os.path.join(A.out, f"beta_long_trades_{tag}.csv"), index=False)
pd.DataFrame(eq_curve, columns=["date", "equity"]).to_csv(os.path.join(A.out, f"beta_long_equity_{tag}.csv"), index=False)
json.dump(summary, open(os.path.join(A.out, f"beta_long_summary_{tag}.json"), "w"), indent=2)
print(f"\nSaved results to {A.out}  ({time.time()-t0:.1f}s)")
