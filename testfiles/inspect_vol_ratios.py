import pandas as pd
import numpy as np

csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_15m'] = df['datetime'].dt.floor('15min')

# 15m volume ratio vs 1m volume ratio
df['vol_ma20_1m'] = df['volume'].rolling(20).mean()
df['vol_ratio_1m'] = df['volume'] / (df['vol_ma20_1m'] + 1e-9)

df_15m = df.groupby('dt_15m').agg({
    'volume': 'sum',
    'trades_count': 'sum'
}).dropna()

df_15m['vol_ma20_15m'] = df_15m['volume'].rolling(20).mean()
df_15m['vol_ratio_15m'] = df_15m['volume'] / (df_15m['vol_ma20_15m'] + 1e-9)

print("15m Volume Ratio stats:")
print(df_15m['vol_ratio_15m'].describe())

# At the 1m trigger candle:
# Does the 1m volume spike occur inside a 15m bar where trades are low?
# Or does the directive mean:
# 1m bar volume >= 1.5x MA20 AND 1m bar trades <= 20th percentile?
df['trades_q20_24h_1m'] = df['trades_count'].rolling(1440).quantile(0.20)
df['trades_ma20_1m'] = df['trades_count'].rolling(20).mean()
df['trades_ratio_1m'] = df['trades_count'] / (df['trades_ma20_1m'] + 1e-9)

print("\n1m Bar Liquidity Hole:")
print("1m Vol Ratio >= 1.5 AND 1m Trades <= Q20 (24h):", 
      ((df['vol_ratio_1m'] >= 1.5) & (df['trades_count'] <= df['trades_q20_24h_1m'])).sum())
print("1m Vol Ratio >= 1.5 AND 1m Trades Ratio <= 0.8x MA20:", 
      ((df['vol_ratio_1m'] >= 1.5) & (df['trades_ratio_1m'] <= 0.8)).sum())
