import json
import pandas as pd
import numpy as np
import run_sprint22_trade_imbalance as s22

# Let us get the 34 candidate trades from s22 simulate_engine('none')
# We will inspect each trade's 15m volume ratio, trades count, trades percentile, and trades_ratio
df = s22.df
dt_15m_arr = s22.dt_15m_arr
m15_dict = s22.m15_dict
m15_keys = s22.m15_keys

# Let's run baseline and log the entry bar t
trades_data = []

# Precalculate 15m metrics
df_15m = s22.df_15m_all
df_15m['vol_ma20'] = df_15m['volume'].rolling(20).mean()
df_15m['vol_ratio'] = df_15m['volume'] / (df_15m['vol_ma20'] + 1e-9)
df_15m['trades_q20_24h'] = df_15m['trades_count'].rolling(96).quantile(0.20)
df_15m['trades_q50_24h'] = df_15m['trades_count'].rolling(96).quantile(0.50)
df_15m['trades_ma20'] = df_15m['trades_count'].rolling(20).mean()
df_15m['trades_ratio'] = df_15m['trades_count'] / (df_15m['trades_ma20'] + 1e-9)
m15_updated = df_15m.to_dict('index')

import bisect
# Run simulate_engine logging trades
res = s22.simulate_engine(imbalance_mode='none', leverage=3.0)

# Let's inspect where trades occurred
# We modify simulate_engine to print the trades
