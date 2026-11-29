import time
import pandas as pd
import numpy as np

# Let's see how fast a pre-aligned numpy simulation runs
df = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv')
df['datetime'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
df = df.sort_values('datetime').reset_index(drop=True)

# Precalculate 1D, 4H, 1H, 15m, 5m shifted and reindexed to 1m
# Using merge_asof or reindex
print(f"Candles: {len(df)}")
