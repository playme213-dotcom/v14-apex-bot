import os
import sys
import time
import requests
import pandas as pd
from datetime import datetime, timezone

SYMBOL = "SOLUSDT"
OUTPUT_CSV = "/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv"

# Target: 1 Year (365 days) back from current date
# e.g., 2025-11-25 00:00:00 UTC to 2026-11-24 00:00:00 UTC (~525,600 bars)
end_time_ms = int(datetime(2026, 11, 24, 0, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
start_time_ms = int(datetime(2025, 11, 25, 0, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)

print(f"=== DOWNLOADING 1-YEAR (365 DAYS) 1M HISTORICAL CANDLES FOR {SYMBOL} ===")
print(f"Start: {datetime.fromtimestamp(start_time_ms/1000, tz=timezone.utc)} | End: {datetime.fromtimestamp(end_time_ms/1000, tz=timezone.utc)}")

BASE_URL = "https://api.binance.com/api/v3/klines"
LIMIT = 1000  # Max candles per call

all_candles = []
current_start = start_time_ms
total_expected_bars = int((end_time_ms - start_time_ms) / 60000)
print(f"Expected bars: ~{total_expected_bars:,}")

session = requests.Session()
retries = 0

while current_start < end_time_ms:
    params = {
        "symbol": SYMBOL,
        "interval": "1m",
        "startTime": current_start,
        "endTime": end_time_ms,
        "limit": LIMIT
    }
    
    try:
        resp = session.get(BASE_URL, params=params, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            if not data:
                print("No more data returned.")
                break
            
            for item in data:
                all_candles.append({
                    'timestamp': item[0] // 1000, # seconds
                    'datetime': datetime.fromtimestamp(item[0]/1000, tz=timezone.utc).isoformat(),
                    'open': float(item[1]),
                    'high': float(item[2]),
                    'low': float(item[3]),
                    'close': float(item[4]),
                    'volume': float(item[5]),
                    'quote_volume': float(item[7]),
                    'trades_count': int(item[8])
                })
            
            last_open_time = data[-1][0]
            current_start = last_open_time + 60000  # next minute
            
            if len(all_candles) % 25000 == 0 or current_start >= end_time_ms:
                pct = (len(all_candles) / total_expected_bars) * 100
                print(f"Downloaded {len(all_candles):,} / {total_expected_bars:,} bars ({pct:.1f}%)... Current: {all_candles[-1]['datetime']}")
            
            time.sleep(0.08)  # respectful rate limit (safe for 1,200 req/min)
            retries = 0
        elif resp.status_code == 429:
            print("Rate limit warning (429). Sleeping 10s...")
            time.sleep(10)
        else:
            print(f"HTTP {resp.status_code}: {resp.text}. Retrying...")
            time.sleep(2)
            retries += 1
            if retries > 5:
                print("Max retries exceeded.")
                break
    except Exception as e:
        print(f"Connection error: {e}. Retrying in 3s...")
        time.sleep(3)
        retries += 1
        if retries > 5:
            print("Max retries exceeded on exception.")
            break

print(f"\nDownload finished! Total rows gathered: {len(all_candles):,}")
df_out = pd.DataFrame(all_candles)
df_out = df_out.drop_duplicates(subset=['timestamp']).sort_values('timestamp').reset_index(drop=True)
print(f"Unique bars after deduplication: {len(df_out):,}")
print(f"Date range: {df_out['datetime'].iloc[0]} -> {df_out['datetime'].iloc[-1]}")
print(f"Price range: ${df_out['low'].min():.2f} -> ${df_out['high'].max():.2f}")

df_out.to_csv(OUTPUT_CSV, index=False)
print(f"Saved 1-Year continuous dataset to: {OUTPUT_CSV}")
