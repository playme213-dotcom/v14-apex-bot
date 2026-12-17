#!/usr/bin/env python3
"""Bottom-exhaustion detector for the V14 short-first book.

Uses completed 4h candles for the structural read and the live order book for
the absorption read. There is no single truth signal: a bottom is a *cluster*
of oversold, range-low, momentum-turn and bid-absorption evidence.

Historical mode scores the 4h resample of the 1m CSV and reports forward
returns after each score bucket. Live mode adds Gate's visible book.

Usage:
    python3 scripts/bottom_detector.py --csv SOL_USDT_1m_1year.csv
    python3 scripts/bottom_detector.py --live --contract SOL_USDT
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Dict

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from live.bottom_detector import (  # noqa: E402
    SCORE_LIKELY, SCORE_WATCH, bollinger_pctb, macd_hist, rsi,
    score_frame as score_rows, supertrend_direction,
)


def resample_4h(df: pd.DataFrame) -> pd.DataFrame:
    ts = pd.to_datetime(df["datetime"], utc=True)
    frame = df.set_index(ts)[["open", "high", "low", "close", "volume"]]
    out = frame.resample("4h").agg({"open": "first", "high": "max",
                                  "low": "min", "close": "last",
                                  "volume": "sum"}).dropna()
    return out


def historical(args) -> None:
    df = pd.read_csv(args.csv)
    bars = resample_4h(df)
    close = bars["close"].to_numpy(float)
    high = bars["high"].to_numpy(float)
    low = bars["low"].to_numpy(float)
    volume = bars["volume"].to_numpy(float)
    scored = score_rows(high, low, close, volume, rsi(close), bollinger_pctb(close),
                        macd_hist(close), supertrend_direction(high, low, close))
    print(f"4h bars: {len(bars)}  {bars.index[0]} -> {bars.index[-1]}")
    for label, mask in (
            ("LIKELY >=65", scored["score"] >= SCORE_LIKELY),
            ("WATCH 40-64", (scored["score"] >= SCORE_WATCH) & (scored["score"] < SCORE_LIKELY)),
            ("ALL", scored["score"] >= 0)):
        idx = np.where(mask.to_numpy())[0]
        idx = [i for i in idx if i + 19 < len(close)]
        if not idx:
            print(f"{label}: no samples")
            continue
        fwd = {}
        for horizon in (1, 6, 18):
            rets = np.array([(close[i + horizon] / close[i] - 1.0) * 100.0 for i in idx])
            fwd[f"+{horizon*4}h"] = (round(float(rets.mean()), 2),
                                      round(float((rets > 0).mean() * 100.0), 1))
        print(f"{label}: n={len(idx)} forward mean% / win%:", fwd)
    top = scored[scored["score"] >= SCORE_WATCH].tail(8)
    print("\nlast watch/likely clusters:")
    for ts, row in top.iterrows():
        print(f"  {ts}  close {row['close']:.2f} score {row['score']:.0f}  {row['reasons']}")


def fetch_4h(contract: str, limit: int = 120) -> pd.DataFrame:
    url = (f"https://api.gateio.ws/api/v4/futures/usdt/candlesticks"
           f"?contract={contract}&interval=4h&limit={limit}")
    req = urllib.request.Request(url, headers={"User-Agent": "v14-bottom"})
    rows = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
    return pd.DataFrame([{ "ts": int(r["t"]), "open": float(r["o"]), "high": float(r["h"]),
                           "low": float(r["l"]), "close": float(r["c"]),
                           "volume": float(r["v"]) } for r in rows]).sort_values("ts")


def fetch_book(contract: str) -> Dict:
    ticker_url = (f"https://api.gateio.ws/api/v4/futures/usdt/tickers"
                  f"?contract={contract}")
    ticker_req = urllib.request.Request(
        ticker_url, headers={"User-Agent": "v14-bottom"})
    ticker_rows = json.loads(
        urllib.request.urlopen(ticker_req, timeout=8).read().decode("utf-8"))
    ticker = ticker_rows[0] if isinstance(ticker_rows, list) else ticker_rows
    url = (f"https://api.gateio.ws/api/v4/futures/usdt/order_book"
           f"?contract={contract}&limit=100&interval=1")
    req = urllib.request.Request(url, headers={"User-Agent": "v14-bottom"})
    payload = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
    bids = {int(round(float(r["p"]))): float(r["s"]) for r in payload.get("bids") or []}
    asks = {int(round(float(r["p"]))): float(r["s"]) for r in payload.get("asks") or []}
    if not bids or not asks:
        raise ValueError("empty book")
    best_bid, best_ask = max(bids), min(asks)
    true_bid = float(ticker.get("highest_bid") or 0.0)
    true_ask = float(ticker.get("lowest_ask") or 0.0)
    mid = ((true_bid + true_ask) / 2.0
           if true_bid > 0 and true_ask > 0 else (best_bid + best_ask) / 2.0)
    low, high = mid * 0.8, mid * 1.2
    bid_usd = sum(p * s for p, s in bids.items() if low <= p <= mid)
    ask_usd = sum(p * s for p, s in asks.items() if mid <= p <= high)
    total = bid_usd + ask_usd
    return {"imbalance": (bid_usd - ask_usd) / total if total else 0.0,
            "bid_usd": bid_usd, "ask_usd": ask_usd,
            "bid_wall_usd": max((p * s for p, s in bids.items() if low <= p <= mid), default=0.0),
            "ask_wall_usd": max((p * s for p, s in asks.items() if mid <= p <= high), default=0.0),
            "spread_pct": (((true_ask - true_bid) / mid * 100.0)
                           if true_bid > 0 and true_ask > 0
                           else (best_ask - best_bid) / mid * 100.0)}


def live(args) -> None:
    bars = fetch_4h(args.contract)
    # Score the same completed bar the engine uses. The exchange's final
    # candle is still forming and can swing the score between scans.
    completed = bars.iloc[:-1] if len(bars) > 1 else bars
    close = completed["close"].to_numpy(float)
    high = completed["high"].to_numpy(float)
    low = completed["low"].to_numpy(float)
    volume = completed["volume"].to_numpy(float)
    book = fetch_book(args.contract)
    st_dir = supertrend_direction(high, low, close)
    scored = score_rows(high, low, close, volume, rsi(close), bollinger_pctb(close),
                        macd_hist(close), st_dir, book=book)
    last = scored.iloc[-1]
    stamp = pd.to_datetime(int(completed["ts"].iloc[-1]), unit="s", utc=True)
    print(f"{args.contract} 4h bar {stamp:%Y-%m-%d %H:%M} close ${last['close']:.2f}  "
          f"RSI {last['rsi']:.1f}  %B {last['pctb']:.3f}  "
          f"ST {int(last['st']) if not np.isnan(last['st']) else 0}  "
          f"book imb {book['imbalance']:+.3f}  spread {book['spread_pct']:.3f}%")
    print(f"SCORE {last['score']:.0f}/100  "
          + ("BOTTOM LIKELY" if last["score"] >= SCORE_LIKELY else
             "BOTTOM WATCH" if last["score"] >= SCORE_WATCH else "NO BOTTOM"))
    print(f"evidence: {last['reasons'] or '-'}")
    print(f"book: bids ${book['bid_usd']/1e6:.1f}M asks ${book['ask_usd']/1e6:.1f}M "
          f"walls ${book['bid_wall_usd']/1e6:.1f}M/${book['ask_wall_usd']/1e6:.1f}M")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", default="SOL_USDT_1m_1year.csv")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--contract", default="SOL_USDT")
    args = ap.parse_args()
    if args.live:
        live(args)
    else:
        historical(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
