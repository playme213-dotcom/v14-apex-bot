import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(CSV_1YEAR)
n = len(df)
vol_ma = pd.Series(df['volume'].values).rolling(20).mean().values

pass_085 = (df['volume'].values >= 0.85 * vol_ma).sum()
pass_150 = (df['volume'].values >= 1.50 * vol_ma).sum()

print(f"Candles passing Volume >= 0.85x: {pass_085:,} ({pass_085/n*100:.1f}%)")
print(f"Candles passing Volume >= 1.50x: {pass_150:,} ({pass_150/n*100:.1f}%)")
print(f"Ratio: {pass_085 / pass_150:.1f}x more candles allowed by 0.85x threshold!")
