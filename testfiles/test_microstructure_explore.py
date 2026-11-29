import time
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
t0 = time.time()
print("Loading data...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
print(f"Loaded {len(df):,} rows in {time.time()-t0:.2f}s")
print(df.head())
print("Volume stats:")
print(df[['volume', 'quote_volume', 'trades_count']].describe())

# Check intrabar vwap
df['intra_vwap'] = df['quote_volume'] / (df['volume'] + 1e-9)
df['vwap_pos'] = (df['intra_vwap'] - df['low']) / (df['high'] - df['low'] + 1e-9)
print("VWAP pos stats:")
print(df['vwap_pos'].describe())

