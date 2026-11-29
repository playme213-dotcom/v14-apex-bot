import os
import sys
import time
import json
import pandas as pd
import numpy as np

print("[VWAP-SPECIALIST] Preparing 365-day Rolling 24h VWAP & 15m BB %b buffer engine...")

def process_vwap_1year_dataset(csv_path='/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'):
    if not os.path.exists(csv_path):
        print(f"[STATUS] Waiting for dataset download: {csv_path} not found yet.")
        return False

    t0 = time.time()
    print(f"[LOAD] Loading 1-year dataset from {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    df = df.sort_values('datetime').reset_index(drop=True)
    n = len(df)
    print(f"[LOAD] Loaded {n:,} 1m candles across 365 days in {time.time()-t0:.2f}s.")

    # Memory-optimized rolling 24h VWAP buffer calculation
    print("[COMPUTE] Calculating 365-day Rolling 24h VWAP buffer...")
    typical_price = (df['high'] + df['low'] + df['close']) / 3.0
    tp_vol = typical_price * df['volume']
    rolling_tp_vol = tp_vol.rolling(1440, min_periods=60).sum()
    rolling_vol = df['volume'].rolling(1440, min_periods=60).sum()
    rolling_24h_vwap = rolling_tp_vol / (rolling_vol + 1e-9)

    # 15m Bollinger %b buffer
    print("[COMPUTE] Calculating 15m Bollinger %b buffer...")
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    df_15m['bb_mid'] = df_15m['close'].rolling(20).mean()
    df_15m['bb_std'] = df_15m['close'].rolling(20).std()
    df_15m['bb_up'] = df_15m['bb_mid'] + 2.0 * df_15m['bb_std']
    df_15m['bb_low'] = df_15m['bb_mid'] - 2.0 * df_15m['bb_std']
    df_15m['bb_pct_b'] = (df_15m['close'] - df_15m['bb_low']) / (df_15m['bb_up'] - df_15m['bb_low'] + 1e-9)

    print(f"[READY] 1-Year VWAP & %b buffers pre-calculated successfully in {time.time()-t0:.2f}s!")
    return True

if __name__ == '__main__':
    csv_1y = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    process_vwap_1year_dataset(csv_1y)
