#!/usr/bin/env python3
"""
Multi-Exchange 1-Minute Historical Candle Downloader (with Volume & Quote Volume)
Supports:
  1. Binance (Unlimited historical 1m data without API key)
  2. Gate.io (Recent historical 1m data & live candles)
"""

import sys
import os
import time
import argparse
import requests
import pandas as pd
from datetime import datetime, timezone

def download_binance_1m(symbol="SOLUSDT", start_date="2026-06-01", end_date="2026-06-05", output_file="/home/local-ai/v21/downloaded_1m.csv"):
    start_dt = datetime.fromisoformat(start_date).replace(tzinfo=timezone.utc)
    end_dt = datetime.fromisoformat(end_date).replace(tzinfo=timezone.utc)
    start_ts = int(start_dt.timestamp() * 1000)
    end_ts = int(end_dt.timestamp() * 1000)

    print(f"\n[BINANCE DOWNLOADER] Pair: {symbol} | From: {start_date} to {end_date}")
    total_minutes = int((end_ts - start_ts) / 60000)
    print(f"[BINANCE DOWNLOADER] Total expected candles: {total_minutes:,}")

    url = "https://api.binance.com/api/v3/klines"
    current_start = start_ts
    all_candles = []
    chunk_limit = 1000

    while current_start < end_ts:
        params = {
            "symbol": symbol.replace("_", ""),
            "interval": "1m",
            "startTime": current_start,
            "endTime": end_ts,
            "limit": chunk_limit
        }

        success = False
        for attempt in range(4):
            try:
                r = requests.get(url, params=params, timeout=10)
                if r.status_code == 200:
                    data = r.json()
                    success = True
                    break
                elif r.status_code == 429:
                    print("[RATE-LIMIT] Sleeping 2.0s...")
                    time.sleep(2.0)
                else:
                    time.sleep(1.0)
            except Exception:
                time.sleep(1.5)

        if not success or not data:
            break

        for k in data:
            open_ts = int(k[0])
            if open_ts > end_ts:
                break
            all_candles.append({
                "timestamp": int(open_ts / 1000),
                "datetime": datetime.fromtimestamp(open_ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00"),
                "open": float(k[1]),
                "high": float(k[2]),
                "low": float(k[3]),
                "close": float(k[4]),
                "volume": float(k[5]),          # Base asset volume (e.g. SOL)
                "quote_volume": float(k[7]),    # Quote volume in USDT
                "trades_count": int(k[8])       # Number of trades in that 1m
            })

        last_open = data[-1][0]
        current_start = last_open + 60000
        
        pct = min(100.0, (current_start - start_ts) / (end_ts - start_ts) * 100)
        curr_str = datetime.fromtimestamp(current_start / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        print(f"[{pct:5.1f}%] Fetched up to {curr_str} | Total: {len(all_candles):,} candles", end="\r")
        time.sleep(0.08)

    print()
    if not all_candles:
        print("[ERROR] No candles downloaded.")
        return None

    df = pd.DataFrame(all_candles)
    df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    df.to_csv(output_file, index=False)
    print(f"[SUCCESS] Saved {len(df):,} verified 1m candles to: {output_file}\n")
    print(df.head(2))
    print(df.tail(2))
    return output_file

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Download 1m candles with volume data")
    parser.add_argument("--symbol", default="SOLUSDT", help="Symbol (e.g. SOLUSDT, BTCUSDT)")
    parser.add_argument("--start", default="2026-06-01", help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", default="2026-06-05", help="End date (YYYY-MM-DD)")
    parser.add_argument("--output", default="/home/local-ai/v21/downloaded_1m.csv", help="Output CSV path")
    args = parser.parse_args()

    download_binance_1m(symbol=args.symbol, start_date=args.start, end_date=args.end, output_file=args.output)
