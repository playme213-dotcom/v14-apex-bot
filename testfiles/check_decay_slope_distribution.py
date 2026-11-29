import pandas as pd
import numpy as np

csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(csv_path)

typical_price = (df['high'] + df['low'] + df['close']) / 3.0
volumes = df['volume'].values
tp_arr = typical_price.values
n_bars = len(df)

hl_4h = 240
lambda_4h = np.exp(-np.log(2) / hl_4h)

cur_pv = 0.0
cur_v = 0.0
decay_vwap = np.zeros(n_bars, dtype=np.float64)

for i in range(n_bars):
    cur_pv = cur_pv * lambda_4h + tp_arr[i] * volumes[i]
    cur_v = cur_v * lambda_4h + volumes[i]
    if cur_v > 0:
        decay_vwap[i] = cur_pv / cur_v
    else:
        decay_vwap[i] = tp_arr[i]

s = pd.Series(decay_vwap)
slope_1m = (s - s.shift(1)) / (s.shift(1) + 1e-9) * 100.0
slope_15m = (s - s.shift(15)) / (s.shift(15) + 1e-9) * 100.0

print("1m slope percentiles:")
print(slope_1m.describe(percentiles=[0.01, 0.05, 0.10, 0.25, 0.50]))

print("\n15m slope percentiles:")
print(slope_15m.describe(percentiles=[0.01, 0.05, 0.10, 0.25, 0.50]))
