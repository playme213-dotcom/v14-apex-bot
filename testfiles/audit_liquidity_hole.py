import pandas as pd
import numpy as np

csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_15m'] = df['datetime'].dt.floor('15min')

# 15m aggregation
df_15m = df.groupby('dt_15m').agg({
    'volume': 'sum',
    'trades_count': 'sum',
    'close': 'last'
}).dropna()

df_15m['vol_ma20'] = df_15m['volume'].rolling(20).mean()
df_15m['vol_ratio'] = df_15m['volume'] / (df_15m['vol_ma20'] + 1e-9)

# 1. 24h rolling percentile (96 bars) vs global percentile
df_15m['trade_q20_24h'] = df_15m['trades_count'].rolling(96).quantile(0.20)
df_15m['trade_q20_global'] = df_15m['trades_count'].quantile(0.20)

# Trade count ratio vs 20MA
df_15m['trades_ma20'] = df_15m['trades_count'].rolling(20).mean()
df_15m['trades_ratio'] = df_15m['trades_count'] / (df_15m['trades_ma20'] + 1e-9)

# Liquidity Hole / Trade Starvation:
# Low trades ratio (< 0.8x or < 1.0x MA20) while Volume Ratio >= 1.2x or >= 1.5x
print("Bars with trades_count <= trade_q20_24h AND vol_ratio >= 1.5:", 
      ((df_15m['trades_count'] <= df_15m['trade_q20_24h']) & (df_15m['vol_ratio'] >= 1.5)).sum())

print("Bars with trades_count <= trade_q20_global AND vol_ratio >= 1.5:", 
      ((df_15m['trades_count'] <= df_15m['trade_q20_global']) & (df_15m['vol_ratio'] >= 1.5)).sum())

print("Bars with trades_ratio <= 0.80 AND vol_ratio >= 1.5 (Local Trade Starvation):", 
      ((df_15m['trades_ratio'] <= 0.80) & (df_15m['vol_ratio'] >= 1.5)).sum())

print("Bars with trades_ratio <= 1.00 AND vol_ratio >= 1.20:", 
      ((df_15m['trades_ratio'] <= 1.00) & (df_15m['vol_ratio'] >= 1.20)).sum())

print("Bars with Trade Count <= 50th percentile AND Volume >= 1.5x:", 
      ((df_15m['trades_count'] <= df_15m['trades_count'].rolling(96).quantile(0.50)) & (df_15m['vol_ratio'] >= 1.5)).sum())
