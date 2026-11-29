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
    'open': 'first',
    'high': 'max',
    'low': 'min',
    'close': 'last'
}).dropna()

df_15m['vol_ma20'] = df_15m['volume'].rolling(20).mean()
df_15m['vol_ratio'] = df_15m['volume'] / (df_15m['vol_ma20'] + 1e-9)
df_15m['trades_q20_24h'] = df_15m['trades_count'].rolling(96).quantile(0.20)
df_15m['trades_ma20'] = df_15m['trades_count'].rolling(20).mean()
df_15m['trades_ratio'] = df_15m['trades_count'] / (df_15m['trades_ma20'] + 1e-9)

# Forward return on 15m bars
df_15m['fwd_ret_1bar'] = (df_15m['close'].shift(-1) - df_15m['close']) / df_15m['close']
df_15m['fwd_ret_4bar'] = (df_15m['close'].shift(-4) - df_15m['close']) / df_15m['close']

# When is there a breakdown? (close < open & close < close.shift(1))
df_15m['is_breakdown'] = (df_15m['close'] < df_15m['open']) & (df_15m['close'] < df_15m['close'].shift(1))

# Compare:
# Condition A: Breakdown + Volume >= 1.5x MA20 (Standard Volume Spike)
cond_a = df_15m['is_breakdown'] & (df_15m['vol_ratio'] >= 1.5)

# Condition B: Breakdown + Liquidity Hole (Volume >= 1.5x MA20 AND Trade Count <= 20th percentile 24h)
cond_b = cond_a & (df_15m['trades_count'] <= df_15m['trades_q20_24h'])

# Condition C: Breakdown + Relative Trade Starvation (Volume >= 1.5x MA20 AND Trade Ratio <= 1.0x MA20)
cond_c = cond_a & (df_15m['trades_ratio'] <= 1.0)

# Condition D: Breakdown + Dense Liquidity / Retail Absorption (Volume >= 1.5x MA20 AND Trade Count >= 80th percentile)
cond_d = cond_a & (df_15m['trades_count'] >= df_15m['trades_count'].rolling(96).quantile(0.80))

print(f"Condition A (Volume Spike Breakdown): Count = {cond_a.sum()}")
print(f"  Fwd 1-bar Return: {df_15m.loc[cond_a, 'fwd_ret_1bar'].mean()*100:.3f}% | Fwd 4-bar (1H) Return: {df_15m.loc[cond_a, 'fwd_ret_4bar'].mean()*100:.3f}% | Bearish %: {(df_15m.loc[cond_a, 'fwd_ret_4bar'] < 0).mean()*100:.2f}%")

print(f"\nCondition B (Liquidity Hole Q20 + Vol >= 1.5x): Count = {cond_b.sum()}")
print(f"  Fwd 1-bar Return: {df_15m.loc[cond_b, 'fwd_ret_1bar'].mean()*100:.3f}% | Fwd 4-bar (1H) Return: {df_15m.loc[cond_b, 'fwd_ret_4bar'].mean()*100:.3f}% | Bearish %: {(df_15m.loc[cond_b, 'fwd_ret_4bar'] < 0).mean()*100:.2f}%")

print(f"\nCondition C (Relative Trade Starvation: Trade Ratio <= 1.0 + Vol >= 1.5x): Count = {cond_c.sum()}")
print(f"  Fwd 1-bar Return: {df_15m.loc[cond_c, 'fwd_ret_1bar'].mean()*100:.3f}% | Fwd 4-bar (1H) Return: {df_15m.loc[cond_c, 'fwd_ret_4bar'].mean()*100:.3f}% | Bearish %: {(df_15m.loc[cond_c, 'fwd_ret_4bar'] < 0).mean()*100:.2f}%")

print(f"\nCondition D (Dense Liquidity / Retail Grid: Trades >= Q80 + Vol >= 1.5x): Count = {cond_d.sum()}")
print(f"  Fwd 1-bar Return: {df_15m.loc[cond_d, 'fwd_ret_1bar'].mean()*100:.3f}% | Fwd 4-bar (1H) Return: {df_15m.loc[cond_d, 'fwd_ret_4bar'].mean()*100:.3f}% | Bearish %: {(df_15m.loc[cond_d, 'fwd_ret_4bar'] < 0).mean()*100:.2f}%")
