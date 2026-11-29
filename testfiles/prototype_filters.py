import sys
import os
import time
import json
import numpy as np
import pandas as pd
import scipy.signal as signal

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
print(f"Loading {CSV_PATH}...")
t0 = time.time()
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)
print(f"Loaded {n:,} rows in {time.time()-t0:.2f}s")

# HTF Filters
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)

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
df_4h['plus_di'] = p_di_4h
df_4h['minus_di'] = m_di_4h

df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
delta_1h = df_1h['close'].diff()
gain_1h = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h['rsi'] = 100 - (100 / (1 + rs_1h))

s_1d_strict = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0) & (df_1d['rvol'] >= 0.60)).shift(1).fillna(False)
s_4h_strict = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.01) & ((df_4h['adx'].isna()) | ((df_4h['adx'] >= 18) & (df_4h['minus_di'] > df_4h['plus_di'])))).shift(1).fillna(False)
s_1h_strict = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & ((df_1h['rsi'].isna()) | (df_1h['rsi'] >= 34))).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

df['pass_1d'] = df['dt_1d'].map(s_1d_strict).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h_strict).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h_strict).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)
htf_mask = (df['pass_1d'] & df['pass_4h'] & df['pass_1h']).values

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values
atr_1h_arr = df['atr_1h'].values

rolling_high_60 = pd.Series(highs).rolling(60).max().values
cum_tp_vol = (((pd.Series(highs) + pd.Series(lows) + pd.Series(closes)) / 3.0) * pd.Series(volumes)).rolling(1440).sum().values
cum_vol_1440 = pd.Series(volumes).rolling(1440).sum().values
vwap_24h_arr = cum_tp_vol / (cum_vol_1440 + 1e-9)

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.0) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.55) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

vol_ma20_1m = pd.Series(volumes).rolling(20).mean().values
vol_ratios_1m = volumes / (vol_ma20_1m + 1e-9)

tr_1m = pd.concat([pd.Series(highs) - pd.Series(lows), (pd.Series(highs) - pd.Series(closes).shift(1)).abs(), (pd.Series(lows) - pd.Series(closes).shift(1)).abs()], axis=1).max(axis=1)
atr_1m_14 = tr_1m.rolling(14).mean().values

print("Higher timeframe processing complete. Computing Adaptive Filter Indicators...")
t1 = time.time()

# -------------------------------------------------------------
# 1. EHLERS INSTANTANEOUS TRENDLINE + KALMAN FILTER CROSS
# -------------------------------------------------------------
alpha_itrend = 0.07
b_it = np.array([alpha_itrend - alpha_itrend**2 / 4.0, 0.5 * alpha_itrend**2, -(alpha_itrend - 0.75 * alpha_itrend**2)])
a_it = np.array([1.0, -2.0 * (1.0 - alpha_itrend), (1.0 - alpha_itrend)**2])
zi = signal.lfilter_zi(b_it, a_it) * closes[0]
itrend, _ = signal.lfilter(b_it, a_it, closes, zi=zi)
itrend_trigger = 2.0 * itrend - np.roll(itrend, 2)

# Adaptive Kalman Filter
x_kalman = np.zeros(n)
p_kalman = np.zeros(n)
x_kalman[0] = closes[0]
p_kalman[0] = 1.0
q_kalman = 1e-4
# Measurement noise adapts to 1m ATR
r_kalman = np.maximum((atr_1m_14 / (closes + 1e-9))**2 * 500.0, 1e-4)

for i in range(1, n):
    p_pred = p_kalman[i-1] + q_kalman
    k_gain = p_pred / (p_pred + r_kalman[i])
    x_kalman[i] = x_kalman[i-1] + k_gain * (closes[i] - x_kalman[i-1])
    p_kalman[i] = (1.0 - k_gain) * p_pred

kalman_velocity = x_kalman - np.roll(x_kalman, 1)

# Ehlers-Kalman Bearish Cross Signal:
# 1. Close crosses below Instantaneous Trendline OR Trigger crosses below ITrend
# 2. Kalman velocity is negative (estimated state decelerating)
# 3. Close is below Kalman state
ehlers_kalman_cross = (closes < itrend) & (itrend_trigger < itrend) & (kalman_velocity < 0) & (closes < x_kalman) & (prev_closes >= np.roll(itrend, 1))

# -------------------------------------------------------------
# 2. MULTI-RESOLUTION WAVELET DENOISED BREAKDOWN
# -------------------------------------------------------------
# Multiscale filter bank approximating discrete wavelet transform (DWT):
# Scale 1 (Micro Detail D1): Close - EMA(4)
# Scale 2 (Swing Detail D2): EMA(4) - EMA(16)
# Scale 3 (Macro Detail D3): EMA(16) - EMA(64)
# Approximation A3 (Denoised Baseline): EMA(64)
ema4 = pd.Series(closes).ewm(span=4, adjust=False).mean().values
ema16 = pd.Series(closes).ewm(span=16, adjust=False).mean().values
ema64 = pd.Series(closes).ewm(span=64, adjust=False).mean().values

d1 = closes - ema4
d2 = ema4 - ema16
d3 = ema16 - ema64
a3 = ema64

d1_std = pd.Series(d1).rolling(30).std().values
denoised_price = closes - d1  # High frequency noise removed

# Wavelet breakdown condition:
# Denoised price crosses below macro baseline A3
# Medium swing wavelet D2 < 0 and macro wavelet D3 < 0 (multiscale alignment)
# D1 downward impulse (< -1.0 * std)
wavelet_breakdown = (denoised_price < a3) & (d2 < 0) & (d3 < 0) & (d1 < -1.0 * (d1_std + 1e-9)) & (np.roll(denoised_price, 1) >= np.roll(a3, 1))

# -------------------------------------------------------------
# 3. FRACTAL CHAOS BANDS (FCB) TOP REJECTION & DOWNWARD BREAKOUT
# -------------------------------------------------------------
# 5-bar Williams Fractal
# Peak at t-2 confirmed at t: High[t-2] is strictly higher than t-4, t-3, t-1, t
s_high = pd.Series(highs)
s_low = pd.Series(lows)
f_top_cond = (s_high.shift(2) > s_high.shift(4)) & (s_high.shift(2) > s_high.shift(3)) & (s_high.shift(2) > s_high.shift(1)) & (s_high.shift(2) > s_high)
f_bot_cond = (s_low.shift(2) < s_low.shift(4)) & (s_low.shift(2) < s_low.shift(3)) & (s_low.shift(2) < s_low.shift(1)) & (s_low.shift(2) < s_low)

fcb_upper = s_high.shift(2).where(f_top_cond).ffill().fillna(s_high).values
fcb_lower = s_low.shift(2).where(f_bot_cond).ffill().fillna(s_low).values
fcb_mid = (fcb_upper + fcb_lower) / 2.0

# FCB Top Rejection & Downward Breakout:
# Price tested upper band within recent 15 bars (max high >= 0.997 * fcb_upper)
# Rejection wick or bear engulfing
# Price drops below fractal midpoint fcb_mid
rolling_high_15 = pd.Series(highs).rolling(15).max().values
fcb_rejection_breakout = (rolling_high_15 >= fcb_upper * 0.997) & (closes < fcb_mid) & (prev_closes >= np.roll(fcb_mid, 1)) & valid_triggers

# -------------------------------------------------------------
# 4. KAUFMAN ADAPTIVE REGIME BREAKDOWN (KAMA Dynamic Efficiency Short)
# -------------------------------------------------------------
# KAMA with Efficiency Ratio
n_kama = 10
change = np.abs(closes - np.roll(closes, n_kama))
volatility = pd.Series(np.abs(closes - prev_closes)).rolling(n_kama).sum().values
er = np.nan_to_num(change / (volatility + 1e-9), nan=0.0)
fast_sc = 2.0 / (2.0 + 1.0)
slow_sc = 2.0 / (30.0 + 1.0)
sc = (er * (fast_sc - slow_sc) + slow_sc) ** 2

kama = np.zeros(n)
kama[0] = closes[0]
for i in range(1, n):
    kama[i] = kama[i-1] + sc[i] * (closes[i] - kama[i-1])

kama_slope = kama - np.roll(kama, 3)
kama_breakdown = (closes < kama) & (prev_closes >= np.roll(kama, 1)) & (er > 0.45) & (kama_slope < 0)

print(f"Indicators computed in {time.time()-t1:.2f}s")
print(f"Raw signal counts:")
print(f"  Ehlers-Kalman Cross: {np.sum(ehlers_kalman_cross):,}")
print(f"  Wavelet Breakdown: {np.sum(wavelet_breakdown):,}")
print(f"  Fractal Chaos Bands: {np.sum(fcb_rejection_breakout):,}")
print(f"  KAMA Efficiency Breakdown: {np.sum(kama_breakdown):,}")
