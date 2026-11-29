import os
import sys
import time
import json
import bisect
import pandas as pd
import numpy as np

print("[VOLUME-SPECIALIST] Starting SPRINT 25: 15m CVD Acceleration Audit...")
print("Evaluating Second Derivative of 15m CVD (Delta[t] - 2*Delta[t-1] + Delta[t-2] <= 0) across 524,161 1m bars...")
csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
t0 = time.time()
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)
print(f"[DATA] Loaded {n:,} candles in {time.time()-t0:.2f}s")

# Higher Timeframes Gating
df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
df_1d_all['vol_ma20'] = df_1d_all['volume'].rolling(20).mean()
df_1d_all['rvol'] = df_1d_all['volume'] / (df_1d_all['vol_ma20'] + 1e-9)

df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

# 4H ADX and DMI
tr1_4h = df_4h_all['high'] - df_4h_all['low']
tr2_4h = (df_4h_all['high'] - df_4h_all['close'].shift(1)).abs()
tr3_4h = (df_4h_all['low'] - df_4h_all['close'].shift(1)).abs()
tr_4h = pd.concat([tr1_4h, tr2_4h, tr3_4h], axis=1).max(axis=1)
atr14_4h = tr_4h.rolling(14).mean()
up_move_4h = df_4h_all['high'] - df_4h_all['high'].shift(1)
down_move_4h = df_4h_all['low'].shift(1) - df_4h_all['low']
plus_dm_4h = np.where((up_move_4h > down_move_4h) & (up_move_4h > 0), up_move_4h, 0.0)
minus_dm_4h = np.where((down_move_4h > up_move_4h) & (down_move_4h > 0), down_move_4h, 0.0)
plus_di_4h = 100 * (pd.Series(plus_dm_4h, index=df_4h_all.index).rolling(14).mean() / atr14_4h)
minus_di_4h = 100 * (pd.Series(minus_dm_4h, index=df_4h_all.index).rolling(14).mean() / atr14_4h)
dx_4h = 100 * ((plus_di_4h - minus_di_4h).abs() / (plus_di_4h + minus_di_4h + 1e-9))
df_4h_all['adx'] = dx_4h.rolling(14).mean()
df_4h_all['plus_di'] = plus_di_4h
df_4h_all['minus_di'] = minus_di_4h

df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

delta = df_1h_all['close'].diff()
gain = (delta.where(delta > 0, 0)).rolling(14).mean()
loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
rs = gain / (loss + 1e-9)
df_1h_all['rsi'] = 100 - (100 / (1 + rs))

tr1 = df_1h_all['high'] - df_1h_all['low']
tr2 = (df_1h_all['high'] - df_1h_all['close'].shift(1)).abs()
tr3 = (df_1h_all['low'] - df_1h_all['close'].shift(1)).abs()
tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
atr14 = tr.rolling(14).mean()
up_move = df_1h_all['high'] - df_1h_all['high'].shift(1)
down_move = df_1h_all['low'].shift(1) - df_1h_all['low']
plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
plus_di = 100 * (pd.Series(plus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
minus_di = 100 * (pd.Series(minus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
df_1h_all['adx'] = dx.rolling(14).mean()

# 1m Intrabar Taker Volume Decomposition
hl = df['high'] - df['low'] + 1e-9
df['buy_vol_1m'] = df['volume'] * np.clip((df['close'] - df['low']) / hl, 0.05, 0.95)
df['sell_vol_1m'] = df['volume'] - df['buy_vol_1m']
df['net_delta_1m'] = df['buy_vol_1m'] - df['sell_vol_1m']

df['tp_x_vol'] = ((df['high'] + df['low'] + df['close']) / 3.0) * df['volume']
df['bar_range_1m'] = df['high'] - df['low']
df['range_x_vol'] = df['bar_range_1m'] * df['volume']

# 15m Aggregation
df_15m_all = df.groupby('dt_15m').agg({
    'open': 'first',
    'high': 'max',
    'low': 'min',
    'close': 'last',
    'volume': 'sum',
    'net_delta_1m': 'sum',
    'range_x_vol': 'sum',
    'tp_x_vol': 'sum'
}).dropna()

# 15m CVD Metrics:
# 15m Net Delta = Buy Volume - Sell Volume
df_15m_all['delta'] = df_15m_all['net_delta_1m']

# 15m CVD = Cumulative Volume Delta
df_15m_all['cvd'] = df_15m_all['delta'].cumsum()

# First derivative of CVD = Delta[t]
# Second derivative of CVD = Delta[t] - Delta[t-1]
# Second derivative acceleration = (Delta[t] - Delta[t-1]) - (Delta[t-1] - Delta[t-2])
# = Delta[t] - 2*Delta[t-1] + Delta[t-2]
df_15m_all['cvd_accel'] = df_15m_all['delta'] - 2.0 * df_15m_all['delta'].shift(1) + df_15m_all['delta'].shift(2)

# Normalized CVD Acceleration (divided by 20-period Volume MA)
df_15m_all['vol_ma20'] = df_15m_all['volume'].rolling(20).mean()
df_15m_all['norm_cvd_accel'] = df_15m_all['cvd_accel'] / (df_15m_all['vol_ma20'] + 1e-9)

# Conditions:
# A: cvd_accel <= 0 (Downward acceleration in selling pressure)
df_15m_all['accel_neg'] = df_15m_all['cvd_accel'] <= 0.0
# B: Strong downward acceleration (Normalized <= -0.10)
df_15m_all['accel_strong'] = df_15m_all['norm_cvd_accel'] <= -0.10
# C: Extreme downward acceleration (Normalized <= -0.25)
df_15m_all['accel_extreme'] = df_15m_all['norm_cvd_accel'] <= -0.25
# D: Negative test: Upward CVD acceleration (Selling pressure easing / decelerating: cvd_accel > 0)
df_15m_all['accel_pos_neg'] = df_15m_all['cvd_accel'] > 0.0

# Discrete 3-bar Delta Velocity (from SPRINT 24 PR-154)
df_15m_all['delta_vel_3bar'] = df_15m_all['delta'] - df_15m_all['delta'].shift(3)
df_15m_all['vel_3bar_neg'] = (df_15m_all['delta_vel_3bar'] <= 0.0) & (df_15m_all['delta'] <= 0.0)

# Dual Acceleration + Velocity Confluence
df_15m_all['accel_and_vel_neg'] = (df_15m_all['cvd_accel'] <= 0.0) & (df_15m_all['vel_3bar_neg'] == True)

# 15m VWAS (PR-124)
df_15m_all['vwas'] = df_15m_all['range_x_vol'] / (df_15m_all['volume'] + 1e-9)
df_15m_all['vwas_ma20'] = df_15m_all['vwas'].rolling(20).mean()
df_15m_all['vwas_contracting'] = df_15m_all['vwas'] < df_15m_all['vwas_ma20']

# Bollinger & CMF
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_low']) / (df_15m_all['bb_up'] - df_15m_all['bb_low'] + 1e-9)

hl_range = df_15m_all['high'] - df_15m_all['low']
mfm = np.where(hl_range > 0, ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (hl_range + 1e-9), 0.0)
mfv = mfm * df_15m_all['volume']
df_15m_all['cmf_20'] = mfv.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

# 15m OBV and OBV EMA20
obv_change = df_15m_all['close'].diff()
obv_direction = np.where(obv_change > 0, 1.0, np.where(obv_change < 0, -1.0, 0.0))
df_15m_all['obv'] = (obv_direction * df_15m_all['volume']).cumsum()
df_15m_all['obv_ema20'] = df_15m_all['obv'].ewm(span=20, adjust=False).mean()
df_15m_all['obv_below_ema'] = df_15m_all['obv'] < df_15m_all['obv_ema20']
df_15m_all['obv_raw_slope_1'] = df_15m_all['obv'] - df_15m_all['obv'].shift(1)

# 5m Fast Stoch (9,3)
df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m_all['low'].rolling(9).min()
high9 = df_5m_all['high'].rolling(9).max()
stoch_k_raw = 100.0 * (df_5m_all['close'] - low9) / (high9 - low9 + 1e-9)
df_5m_all['stoch_k'] = stoch_k_raw.rolling(3).mean()
df_5m_all['stoch_d'] = df_5m_all['stoch_k'].rolling(3).mean()
df_5m_all['stoch_bear_cross'] = df_5m_all['stoch_k'] <= df_5m_all['stoch_d']

# 5m Dual VW-MACD
vp = df_5m_all['close'] * df_5m_all['volume']
vol = df_5m_all['volume']
fast_vp_12 = vp.ewm(span=12, adjust=False).mean()
fast_v_12 = vol.ewm(span=12, adjust=False).mean()
slow_vp_26 = vp.ewm(span=26, adjust=False).mean()
slow_v_26 = vol.ewm(span=26, adjust=False).mean()
vw_macd_12_26 = (fast_vp_12 / (fast_v_12 + 1e-9)) - (slow_vp_26 / (slow_v_26 + 1e-9))
vw_sig_12_26 = vw_macd_12_26.ewm(span=9, adjust=False).mean()
vw_hist_12_26 = vw_macd_12_26 - vw_sig_12_26
df_5m_all['vw_slope_std_12_26'] = vw_hist_12_26 - vw_hist_12_26.shift(1)

fast_vp_8 = vp.ewm(span=8, adjust=False).mean()
fast_v_8 = vol.ewm(span=8, adjust=False).mean()
slow_vp_17 = vp.ewm(span=17, adjust=False).mean()
slow_v_17 = vol.ewm(span=17, adjust=False).mean()
vw_macd_8_17 = (fast_vp_8 / (fast_v_8 + 1e-9)) - (slow_vp_17 / (slow_v_17 + 1e-9))
vw_sig_8_17 = vw_macd_8_17.ewm(span=9, adjust=False).mean()
vw_hist_8_17 = vw_macd_8_17 - vw_sig_8_17
df_5m_all['vw_slope_fast_8_17'] = vw_hist_8_17 - vw_hist_8_17.shift(1)

# 1m Volume metrics
df['vol_ma20'] = df['volume'].rolling(20).mean()
df['vol_ratio'] = df['volume'] / (df['vol_ma20'] + 1e-9)

# Rolling 24h VWAP buffer
tp_vol = df['tp_x_vol']
rolling_tp_vol = tp_vol.rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
rolling_24h_vwap = rolling_tp_vol / (rolling_vol + 1e-9)
rolling_24h_vwap_arr = rolling_24h_vwap.bfill().values

d1_dict = df_1d_all.to_dict('index')
h4_dict = df_4h_all.to_dict('index')
h1_dict = df_1h_all.to_dict('index')
m15_dict = df_15m_all.to_dict('index')
m5_dict = df_5m_all.to_dict('index')

d1_keys = sorted(list(d1_dict.keys()))
h4_keys = sorted(list(h4_dict.keys()))
h1_keys = sorted(list(h1_dict.keys()))
m15_keys = sorted(list(m15_dict.keys()))
m5_keys = sorted(list(m5_dict.keys()))

dt_1d_arr = df['dt_1d'].values
dt_4h_arr = df['dt_4h'].values
dt_1h_arr = df['dt_1h'].values
dt_15m_arr = df['dt_15m'].values
dt_5m_arr = df['dt_5m'].values

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values
vol_ratios = df['vol_ratio'].values

high_s = pd.Series(highs)
rolling_high_60 = high_s.shift(1).rolling(60).max().values

print("[PRECOMPUTE] Precomputing candidate flags across 524,161 1m candles...")
htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
bb_pct_b_arr = np.full(n, 0.50, dtype=np.float64)
cmf_15m_arr = np.full(n, 0.0, dtype=np.float64)
obv_below_ema_arr = np.zeros(n, dtype=bool)
obv_raw_slope_neg_arr = np.zeros(n, dtype=bool)
vwas_contracting_arr = np.zeros(n, dtype=bool)

# CVD Acceleration Arrays
accel_neg_arr = np.zeros(n, dtype=bool)
accel_strong_arr = np.zeros(n, dtype=bool)
accel_extreme_arr = np.zeros(n, dtype=bool)
accel_pos_neg_arr = np.zeros(n, dtype=bool)
vel_3bar_neg_arr = np.zeros(n, dtype=bool)
accel_and_vel_neg_arr = np.zeros(n, dtype=bool)

stoch_bear_cross_arr = np.zeros(n, dtype=bool)
dual_vw_macd_arr = np.zeros(n, dtype=bool)

for t in range(15000, n):
    cur_1d = pd.Timestamp(dt_1d_arr[t], tz='UTC')
    idx_1d = bisect.bisect_left(d1_keys, cur_1d) - 1
    if idx_1d < 0: continue
    b_1d = d1_dict[d1_keys[idx_1d]]
    if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
        continue
    if not np.isnan(b_1d['rvol']) and b_1d['rvol'] < 0.70:
        continue

    cur_4h = pd.Timestamp(dt_4h_arr[t], tz='UTC')
    idx_4h = bisect.bisect_left(h4_keys, cur_4h) - 1
    if idx_4h < 0: continue
    b_4h = h4_dict[h4_keys[idx_4h]]
    if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.02:
        continue
    if np.isnan(b_4h['adx']) or b_4h['adx'] < 20 or b_4h['minus_di'] <= b_4h['plus_di']:
        continue

    cur_1h = pd.Timestamp(dt_1h_arr[t], tz='UTC')
    idx_1h = bisect.bisect_left(h1_keys, cur_1h) - 1
    if idx_1h < 0: continue
    b_1h = h1_dict[h1_keys[idx_1h]]
    if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']:
        continue
    if np.isnan(b_1h['adx']) or b_1h['adx'] < 22:
        continue
    if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < 36:
        continue

    htf_pass[t] = True
    if not np.isnan(b_1h['atr']):
        atr_1h_arr[t] = b_1h['atr']

    cur_15m = pd.Timestamp(dt_15m_arr[t], tz='UTC')
    idx_15m = bisect.bisect_left(m15_keys, cur_15m) - 1
    if idx_15m >= 0:
        b_15m = m15_dict[m15_keys[idx_15m]]
        if not np.isnan(b_15m['bb_pct_b']):
            bb_pct_b_arr[t] = b_15m['bb_pct_b']
        if not np.isnan(b_15m['cmf_20']):
            cmf_15m_arr[t] = b_15m['cmf_20']
        if not np.isnan(b_15m['obv']) and not np.isnan(b_15m['obv_ema20']):
            obv_below_ema_arr[t] = b_15m['obv'] < b_15m['obv_ema20']
        if not np.isnan(b_15m['obv_raw_slope_1']):
            obv_raw_slope_neg_arr[t] = b_15m['obv_raw_slope_1'] <= 0
            
        vwas_contracting_arr[t] = bool(b_15m['vwas_contracting'])
        accel_neg_arr[t] = bool(b_15m['accel_neg'])
        accel_strong_arr[t] = bool(b_15m['accel_strong'])
        accel_extreme_arr[t] = bool(b_15m['accel_extreme'])
        accel_pos_neg_arr[t] = bool(b_15m['accel_pos_neg'])
        vel_3bar_neg_arr[t] = bool(b_15m['vel_3bar_neg'])
        accel_and_vel_neg_arr[t] = bool(b_15m['accel_and_vel_neg'])

    cur_5m = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        stoch_bear_cross_arr[t] = bool(b_5m['stoch_bear_cross'])
        dual_vw_macd_arr[t] = (b_5m['vw_slope_std_12_26'] <= 0) and (b_5m['vw_slope_fast_8_17'] <= 0)

print("[PRECOMPUTE] Done. Running simulate_engine across CVD Acceleration configurations...")

def simulate_engine(
    accel_mode='none',            # 'none', 'accel_neg', 'accel_strong', 'accel_extreme', 'accel_pos_neg', 'accel_and_vel_neg', 'pr104_accel_neg', 'pr124_accel_neg'
    pct_b_min=0.40,
    pct_b_max=0.95,
    min_vol_ratio=1.5,
    cmf_threshold=0.05,
    leverage=3.0,
    risk_pct=0.035,
    be_offset_r=0.05,
    tp1_r=2.0,
    tp2_r=3.5,
    trail_trigger_r=2.5,
    trail_lock_r=1.0,
    stagnation_bars=180
):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 90

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            # Dynamic BE at +1.0R with buffer
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # Dynamic Profit Lock
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_BUFFER_STOP')
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # TP1: +2.0R
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * position['tp1_ratio']
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # TP2: +3.5R (Runner)
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'TP2_RUNNER'
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # Stagnation Exit
            elif mins_in >= stagnation_bars:
                exit_price = cur_c
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'STAGNATION'
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

        # Entry logic
        if position is None:
            if t - last_exit_idx < cooldown:
                continue

            if not htf_pass[t]:
                continue

            lookback_high = rolling_high_60[t]
            if np.isnan(lookback_high) or cur_h < lookback_high * 0.992:
                continue

            # Rolling 24h VWAP check
            if cur_c > rolling_24h_vwap_arr[t] * 1.001:
                continue

            # 15m Bollinger %b Window
            pct_b = bb_pct_b_arr[t]
            if pct_b < pct_b_min or pct_b > pct_b_max:
                continue

            # CMF Threshold (<= 0.05)
            if cmf_threshold is not None:
                if cmf_15m_arr[t] > cmf_threshold:
                    continue

            # 5m Stoch (9,3) Confluence
            if not stoch_bear_cross_arr[t]:
                continue

            # Dual VW-MACD Slope <= 0
            if not dual_vw_macd_arr[t]:
                continue

            # 1m Volume Ratio threshold (>= 1.5x)
            v_rat = vol_ratios[t]
            if np.isnan(v_rat) or v_rat < min_vol_ratio:
                continue

            # 15m OBV < EMA20 check (PR-019 Baseline)
            if not obv_below_ema_arr[t]:
                continue

            # SPRINT 25: CVD Acceleration Modes
            if accel_mode == 'none':
                pass
            elif accel_mode == 'accel_neg':
                # Mathematical Second Derivative of CVD <= 0
                if not accel_neg_arr[t]: continue
            elif accel_mode == 'accel_strong':
                # Strong downward acceleration (Normalized <= -0.10)
                if not accel_strong_arr[t]: continue
            elif accel_mode == 'accel_extreme':
                # Extreme downward acceleration (Normalized <= -0.25)
                if not accel_extreme_arr[t]: continue
            elif accel_mode == 'accel_pos_neg':
                # Negative test: Upward acceleration / selling deceleration (> 0)
                if not accel_pos_neg_arr[t]: continue
            elif accel_mode == 'accel_and_vel_neg':
                # Confluence: Acceleration <= 0 AND 3-Bar Velocity <= 0
                if not accel_and_vel_neg_arr[t]: continue
            elif accel_mode == 'pr104_accel_neg':
                # PR-104 (OBV Slope <= 0) + CVD Accel <= 0
                if not (obv_raw_slope_neg_arr[t] and accel_neg_arr[t]): continue
            elif accel_mode == 'pr124_accel_neg':
                # PR-124 (VWAS Contracting) + CVD Accel <= 0
                if not (obv_raw_slope_neg_arr[t] and vwas_contracting_arr[t] and accel_neg_arr[t]): continue

            # Rejection / Bearish Engulfing Bar Trigger
            candle_range = cur_h - cur_l
            if candle_range <= 0.05: continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                atr_val = atr_1h_arr[t]
                sl_price = round(lookback_high + 0.25 * atr_val, 2)
                sl_dist = sl_price - entry_price
                if sl_dist < 0.20 or sl_dist > 2.00:
                    continue

                if atr_val >= 0.80:
                    tp1_ratio = 0.20
                elif atr_val <= 0.50:
                    tp1_ratio = 0.60
                else:
                    tp1_ratio = 0.40

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                max_size = (equity * leverage) / entry_price
                if position_size > max_size: position_size = max_size

                position = {
                    'entry_bar': t,
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': round(entry_price - tp1_r * sl_dist, 2),
                    'tp2': round(entry_price - tp2_r * sl_dist, 2),
                    'tp1_ratio': tp1_ratio,
                    'init_size': position_size,
                    'curr_size': position_size,
                    'tp1_hit': False,
                    'be_active': False,
                    'runner_trailed': False,
                    'pnl': 0.0,
                }

    if len(trades) == 0:
        return None

    pnls = [tr['pnl'] for tr in trades]
    wins = [p for p in pnls if p > 0]
    losses = [abs(p) for p in pnls if p < 0]
    sum_wins = sum(wins)
    sum_losses = sum(losses)
    pf = sum_wins / sum_losses if sum_losses > 0 else 999.0
    net_pnl = sum(pnls)
    win_count = len(wins)
    loss_count = len(losses)
    win_rate = (win_count / len(trades)) * 100.0

    eq_curve = [starting_balance]
    for p in pnls: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'avg_win': round(sum_wins / win_count, 2) if win_count > 0 else 0.0,
        'avg_loss': round(sum_losses / loss_count, 2) if loss_count > 0 else 0.0
    }

print("\n--- SPRINT 25: 15M CVD ACCELERATION MATRIX ---")
accel_configs = [
    ('none', 'Baseline PR-019 (Aggregate Volume Spike Alone)'),
    ('accel_neg', 'Second Derivative CVD Accel <= 0 (Downward Acceleration)'),
    ('accel_strong', 'Strong CVD Accel (Norm <= -0.10x Vol MA20)'),
    ('accel_extreme', 'Extreme CVD Accel (Norm <= -0.25x Vol MA20)'),
    ('accel_pos_neg', 'NEGATIVE TEST: Positive CVD Accel (Selling Easing / Decel)'),
    ('accel_and_vel_neg', 'Confluence: CVD Accel <= 0 AND 3-Bar Delta Velocity <= 0'),
    ('pr104_accel_neg', 'PR-104 (OBV Slope <=0) + CVD Accel <= 0'),
    ('pr124_accel_neg', 'PR-124 (VWAS Contracting) + CVD Accel <= 0')
]

results_sprint25 = []
for a_mode, a_label in accel_configs:
    for lev, risk in [(1.0, 0.015), (2.5, 0.030), (3.0, 0.035), (5.0, 0.050)]:
        res = simulate_engine(accel_mode=a_mode, leverage=lev, risk_pct=risk)
        if res:
            rec = {
                'mode': a_mode,
                'label': a_label,
                'leverage': lev,
                **res
            }
            results_sprint25.append(rec)
            if lev == 3.0:
                print(f"{a_label:64} [3x] -> Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} | PF: {res['pf']:.3f} | DD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:.3f}")

out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CVD_ACCELERATION_RESULTS.json'
with open(out_json, 'w') as f:
    json.dump(results_sprint25, f, indent=2)

print(f"\n[COMPLETE] SPRINT 25 CVD Acceleration Results saved to {out_json}")
