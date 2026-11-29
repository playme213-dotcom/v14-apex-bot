import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(CSV_1YEAR)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)
print(f"Total 1m candles in 1 Year: {n:,}")

# 1D
df_1d = df.groupby('dt_1d').agg({'close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)
pass_1d = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0) & (df_1d['rvol'] >= 0.65)).shift(1).fillna(False)

# 4H
df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)
tr_4h = pd.concat([df_4h['high'] - df_4h['low'], (df_4h['high'] - df_4h['close'].shift(1)).abs(), (df_4h['low'] - df_4h['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_4h = tr_4h.rolling(14).mean()
up_4h = df_4h['high'] - df_4h['high'].shift(1)
dn_4h = df_4h['low'].shift(1) - df_4h['low']
p_dm_4h = np.where((up_4h > dn_4h) & (up_4h > 0), up_4h, 0.0)
m_dm_4h = np.where((dn_4h > up_4h) & (dn_4h > 0), dn_4h, 0.0)
p_di_4h = 100 * (pd.Series(p_dm_4h, index=df_4h.index).rolling(14).mean() / (atr_4h + 1e-9))
m_di_4h = 100 * (pd.Series(m_dm_4h, index=df_4h.index).rolling(14).mean() / (atr_4h + 1e-9))
dx_4h = 100 * ((p_di_4h - m_di_4h).abs() / (p_di_4h + m_di_4h + 1e-9))
df_4h['adx'] = dx_4h.rolling(14).mean()
pass_4h = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.01) & ((df_4h['adx'].isna()) | ((df_4h['adx'] >= 18) & (m_di_4h > p_di_4h)))).shift(1).fillna(False)

# 1H
df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
delta_1h = df_1h['close'].diff()
gain_1h = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h['rsi'] = 100 - (100 / (1 + rs_1h))
pass_1h = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & ((df_1h['rsi'].isna()) | (df_1h['rsi'] >= 35))).shift(1).fillna(False)

# Mapped to 1m
m_1d = df['dt_1d'].map(pass_1d).fillna(False).values
m_4h = df['dt_4h'].map(pass_4h).fillna(False).values
m_1h = df['dt_1h'].map(pass_1h).fillna(False).values

print(f"1. Pass 1D Gate alone: {m_1d.sum():,} bars ({m_1d.sum()/n*100:.1f}%)")
print(f"2. Pass 4H Gate alone: {m_4h.sum():,} bars ({m_4h.sum()/n*100:.1f}%)")
print(f"3. Pass 1H Gate alone: {m_1h.sum():,} bars ({m_1h.sum()/n*100:.1f}%)")

htf_all = m_1d & m_4h & m_1h
print(f"4. Pass ALL 3 HTF Gates (1D + 4H + 1H): {htf_all.sum():,} bars ({htf_all.sum()/n*100:.1f}%)")

# Short-Only regime constraint
sol_closes = df['close'].values
print(f"5. SOL Price Action: Start ${sol_closes[0]:.2f} -> End ${sol_closes[-1]:.2f} (Major Uptrend for large parts of year!)")

# 1H lookback and VWAP
rolling_high_60 = pd.Series(df['high'].values).rolling(60).max().values
cum_tp_vol = (((pd.Series(df['high'].values) + pd.Series(df['low'].values) + pd.Series(sol_closes)) / 3.0) * pd.Series(df['volume'].values)).rolling(1440).sum().values
cum_vol_1440 = pd.Series(df['volume'].values).rolling(1440).sum().values
vwap_24h_arr = cum_tp_vol / (cum_vol_1440 + 1e-9)

pass_pullback = (df['high'].values >= rolling_high_60 * 0.992)
pass_vwap = (sol_closes <= vwap_24h_arr * 1.001)

htf_plus_pullback = htf_all & pass_pullback & pass_vwap
print(f"6. Pass HTF + Pullback near High + Below 24h VWAP: {htf_plus_pullback.sum():,} bars ({htf_plus_pullback.sum()/n*100:.1f}%)")
