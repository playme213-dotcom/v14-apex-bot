import time
import pandas as pd
import numpy as np

# Load 1m
df = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv')
df['datetime'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
df = df.sort_values('datetime').reset_index(drop=True)

# Helper indicators
def calculate_ema(s, span): return s.ewm(span=span, adjust=False).mean()
def calculate_rsi(s, period=14):
    d = s.diff()
    g = d.clip(lower=0).ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    return 100 - (100 / (1 + g / (l + 1e-9)))
def calculate_atr(h, l, c, period=14):
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
def calculate_adx(h, l, c, period=14):
    up = h.diff()
    down = -l.diff()
    pdm = np.where((up > down) & (up > 0), up, 0.0)
    mdm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    pdi = 100 * pd.Series(pdm).ewm(alpha=1/period, min_periods=period, adjust=False).mean() / (atr + 1e-9)
    mdi = 100 * pd.Series(mdm).ewm(alpha=1/period, min_periods=period, adjust=False).mean() / (atr + 1e-9)
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi + 1e-9)
    return dx.ewm(alpha=1/period, min_periods=period, adjust=False).mean()

t0 = time.time()
print("Pre-aligning HTF...")

# 1D
df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1d['d1_ema20'] = calculate_ema(df_1d['close'], 20)
df_1d['d1_ema20_slope'] = (df_1d['d1_ema20'] - df_1d['d1_ema20'].shift(1)) / (df_1d['d1_ema20'].shift(1) + 1e-9) * 100
df_1d_shifted = df_1d[['datetime', 'close', 'd1_ema20', 'd1_ema20_slope']].rename(columns={'close':'d1_close'}).shift(1)
df_1d_shifted['datetime'] = df_1d['datetime']

# 4H
df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_4h['h4_ema20'] = calculate_ema(df_4h['close'], 20)
df_4h['h4_ema50'] = calculate_ema(df_4h['close'], 50)
df_4h['h4_ema20_slope'] = (df_4h['h4_ema20'] - df_4h['h4_ema20'].shift(1)) / (df_4h['h4_ema20'].shift(1) + 1e-9) * 100
df_4h_shifted = df_4h[['datetime', 'h4_ema20', 'h4_ema50', 'h4_ema20_slope']].shift(1)
df_4h_shifted['datetime'] = df_4h['datetime']

# 1H
df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1h['h1_ema20'] = calculate_ema(df_1h['close'], 20)
df_1h['h1_ema50'] = calculate_ema(df_1h['close'], 50)
df_1h['h1_rsi'] = calculate_rsi(df_1h['close'], 14)
df_1h['h1_atr'] = calculate_atr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
df_1h['h1_adx'] = calculate_adx(df_1h['high'], df_1h['low'], df_1h['close'], 14)
df_1h_shifted = df_1h[['datetime', 'close', 'h1_ema20', 'h1_ema50', 'h1_rsi', 'h1_atr', 'h1_adx']].rename(columns={'close':'h1_close'}).shift(1)
df_1h_shifted['datetime'] = df_1h['datetime']

# 15m
df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_15m['m15_rsi'] = calculate_rsi(df_15m['close'], 14)
mid = df_15m['close'].rolling(20).mean()
std = df_15m['close'].rolling(20).std()
df_15m['m15_bb_up'] = mid + 2.0 * std
df_15m_shifted = df_15m[['datetime', 'close', 'm15_rsi', 'm15_bb_up']].rename(columns={'close':'m15_close'}).shift(1)
df_15m_shifted['datetime'] = df_15m['datetime']

# 5m
df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
# Stoch
low14 = df_5m['low'].rolling(14).min()
high14 = df_5m['high'].rolling(14).max()
k = 100 * (df_5m['close'] - low14) / (high14 - low14 + 1e-9)
df_5m['m5_stoch_k'] = k.rolling(3).mean()
# MACD
ema12 = df_5m['close'].ewm(span=12, adjust=False).mean()
ema26 = df_5m['close'].ewm(span=26, adjust=False).mean()
macd = ema12 - ema26
sig = macd.ewm(span=9, adjust=False).mean()
df_5m['m5_macd_hist'] = macd - sig
df_5m_shifted = df_5m[['datetime', 'm5_stoch_k', 'm5_macd_hist']].shift(1)
df_5m_shifted['datetime'] = df_5m['datetime']

# Fast merge_asof onto df
df = pd.merge_asof(df, df_1d_shifted.dropna(), on='datetime', direction='backward')
df = pd.merge_asof(df, df_4h_shifted.dropna(), on='datetime', direction='backward')
df = pd.merge_asof(df, df_1h_shifted.dropna(), on='datetime', direction='backward')
df = pd.merge_asof(df, df_15m_shifted.dropna(), on='datetime', direction='backward')
df = pd.merge_asof(df, df_5m_shifted.dropna(), on='datetime', direction='backward')

# VWAP on 1m
typical = (df['high'] + df['low'] + df['close']) / 3.0
pv = typical * df['volume']
df['date'] = df['datetime'].dt.date
df['cum_pv'] = df.groupby('date')[pv.name].cumsum() if hasattr(pv, 'name') else df.groupby('date').apply(lambda g: (typical.iloc[g.index] * g['volume']).cumsum()).reset_index(level=0, drop=True)
# simple cumulative vwap by day
df['cum_v'] = df.groupby('date')['volume'].cumsum()
df['vwap'] = df['cum_pv'] / (df['cum_v'] + 1e-9)
df['vol_ma20'] = df['volume'].rolling(20).mean()

t1 = time.time()
print(f"HTF Pre-alignment complete in {t1 - t0:.2f}s! All columns mapped directly to 1m table.")
