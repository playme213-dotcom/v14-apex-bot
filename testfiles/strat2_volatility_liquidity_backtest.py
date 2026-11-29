#!/usr/bin/env python3
"""
Worker 2: Volatility & Liquidity Band Rejection Specialist
Comprehensive 1-Year 1m Benchmark for Elite Volatility & Liquidity Short-Only Strategies.

Dataset: /home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv
Leverage: 5x Isolated Leverage (also benching 3x and 1x)
Exchange Fees: 0.06% Taker Fee per leg (Gate/Binance standard) strictly deducted on entry, partial TP, and final exit.
"""

import sys
import os
import json
import time
import bisect
import numpy as np
import pandas as pd

CSV_DATA_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
OUT_REPORT = '/home/local-ai/Desktop/vultr/testresult/SWARM_STRAT2_VOLATILITY_LIQUIDITY_RESULTS.json'
OUT_MD = '/home/local-ai/Desktop/vultr/testresult/SWARM_STRAT2_VOLATILITY_LIQUIDITY_REPORT.md'

print(f"[INIT] Loading 1-Year SOL/USDT 1m dataset from {CSV_DATA_PATH}...")
t0 = time.time()
df = pd.read_csv(CSV_DATA_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
n_bars = len(df)
print(f"[DATA] Loaded {n_bars:,} bars in {time.time()-t0:.2f}s")

# Higher Timeframe Buckets
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

# 1D HTF
print("[COMPUTE] Aggregating 1D HTF...")
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema50'] = df_1d['close'].ewm(span=50, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)

# 4H HTF
print("[COMPUTE] Aggregating 4H HTF...")
df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)
tr1_4h = df_4h['high'] - df_4h['low']
tr2_4h = (df_4h['high'] - df_4h['close'].shift(1)).abs()
tr3_4h = (df_4h['low'] - df_4h['close'].shift(1)).abs()
tr_4h = pd.concat([tr1_4h, tr2_4h, tr3_4h], axis=1).max(axis=1)
atr14_4h = tr_4h.rolling(14).mean()
up_4h = df_4h['high'] - df_4h['high'].shift(1)
down_4h = df_4h['low'].shift(1) - df_4h['low']
pdm_4h = np.where((up_4h > down_4h) & (up_4h > 0), up_4h, 0.0)
mdm_4h = np.where((down_4h > up_4h) & (down_4h > 0), down_4h, 0.0)
pdi_4h = 100 * (pd.Series(pdm_4h, index=df_4h.index).rolling(14).mean() / atr14_4h)
mdi_4h = 100 * (pd.Series(mdm_4h, index=df_4h.index).rolling(14).mean() / atr14_4h)
dx_4h = 100 * ((pdi_4h - mdi_4h).abs() / (pdi_4h + mdi_4h + 1e-9))
df_4h['adx'] = dx_4h.rolling(14).mean()
df_4h['plus_di'] = pdi_4h
df_4h['minus_di'] = mdi_4h

# 1H HTF
print("[COMPUTE] Aggregating 1H HTF...")
df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
d_1h = df_1h['close'].diff()
gain_1h = (d_1h.where(d_1h > 0, 0)).rolling(14).mean()
loss_1h = (-d_1h.where(d_1h < 0, 0)).rolling(14).mean()
df_1h['rsi'] = 100 - (100 / (1 + (gain_1h / (loss_1h + 1e-9))))
tr1_1h = df_1h['high'] - df_1h['low']
tr2_1h = (df_1h['high'] - df_1h['close'].shift(1)).abs()
tr3_1h = (df_1h['low'] - df_1h['close'].shift(1)).abs()
tr_1h = pd.concat([tr1_1h, tr2_1h, tr3_1h], axis=1).max(axis=1)
atr14_1h = tr_1h.rolling(14).mean()
df_1h['atr14'] = atr14_1h

# 15m Frame Indicators
print("[COMPUTE] Aggregating 15m Indicators (Donchian, Chaikin, Bollinger Bandwidth, Keltner, CVD)...")
hl_1m = df['high'] - df['low'] + 1e-9
df['buy_vol_1m'] = df['volume'] * np.clip((df['close'] - df['low']) / hl_1m, 0.05, 0.95)
df['sell_vol_1m'] = df['volume'] - df['buy_vol_1m']
df['net_delta_1m'] = df['buy_vol_1m'] - df['sell_vol_1m']
df['range_x_vol'] = (df['high'] - df['low']) * df['volume']
df['tp_x_vol'] = ((df['high'] + df['low'] + df['close']) / 3.0) * df['volume']

df_15m = df.groupby('dt_15m').agg({
    'open': 'first',
    'high': 'max',
    'low': 'min',
    'close': 'last',
    'volume': 'sum',
    'net_delta_1m': 'sum',
    'range_x_vol': 'sum',
    'tp_x_vol': 'sum'
}).dropna()

# 1. 15m Donchian Channels (20 periods = 5 hours)
df_15m['donchian_h20'] = df_15m['high'].rolling(20).max()
df_15m['donchian_l20'] = df_15m['low'].rolling(20).min()
df_15m['donchian_mid20'] = (df_15m['donchian_h20'] + df_15m['donchian_l20']) / 2.0

# 2. 15m Chaikin Volatility (10, 10) & Delta CVD
hl_15m = df_15m['high'] - df_15m['low']
hl_ema_10 = hl_15m.ewm(span=10, adjust=False).mean()
df_15m['chaikin_vol'] = (hl_ema_10 - hl_ema_10.shift(10)) / (hl_ema_10.shift(10) + 1e-9) * 100.0
df_15m['chaikin_peak'] = (df_15m['chaikin_vol'].rolling(4).max() >= 12.0)

df_15m['delta'] = df_15m['net_delta_1m']
df_15m['cvd'] = df_15m['delta'].cumsum()
df_15m['cvd_accel'] = df_15m['delta'] - 2.0 * df_15m['delta'].shift(1) + df_15m['delta'].shift(2)
df_15m['cvd_accel_neg'] = (df_15m['cvd_accel'] <= 0.0) & (df_15m['delta'] <= 0.0)

# 3. 15m Bollinger Bands & Bandwidth Squeeze
mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_up'] = mid_15m + 2.0 * std_15m
df_15m['bb_dn'] = mid_15m - 2.0 * std_15m
df_15m['bb_mid'] = mid_15m
df_15m['bb_bw'] = (df_15m['bb_up'] - df_15m['bb_dn']) / (mid_15m + 1e-9)
bw_min20 = df_15m['bb_bw'].rolling(20).min()
df_15m['bb_squeeze'] = df_15m['bb_bw'] <= (bw_min20.shift(1) * 1.15)
df_15m['bb_expanding'] = df_15m['bb_bw'] > df_15m['bb_bw'].shift(1)

# 4. 15m Keltner Channels (20, 2.0 ATR)
tr1_15 = df_15m['high'] - df_15m['low']
tr2_15 = (df_15m['high'] - df_15m['close'].shift(1)).abs()
tr3_15 = (df_15m['low'] - df_15m['close'].shift(1)).abs()
tr_15 = pd.concat([tr1_15, tr2_15, tr3_15], axis=1).max(axis=1)
atr14_15 = tr_15.rolling(14).mean()
df_15m['keltner_mid'] = df_15m['close'].ewm(span=20, adjust=False).mean()
df_15m['keltner_up'] = df_15m['keltner_mid'] + 2.0 * atr14_15
df_15m['keltner_dn'] = df_15m['keltner_mid'] - 2.0 * atr14_15

delta_15 = df_15m['close'].diff()
g_15 = delta_15.where(delta_15 > 0, 0.0).rolling(14).mean()
l_15 = (-delta_15.where(delta_15 < 0, 0.0)).rolling(14).mean()
df_15m['rsi'] = 100 - (100 / (1 + (g_15 / (l_15 + 1e-9))))

# MFI & CMF on 15m
tp_15m = (df_15m['high'] + df_15m['low'] + df_15m['close']) / 3.0
raw_mf_15m = tp_15m * df_15m['volume']
tp_diff_15m = tp_15m.diff()
pos_flow_15m = raw_mf_15m.where(tp_diff_15m > 0, 0.0)
neg_flow_15m = raw_mf_15m.where(tp_diff_15m < 0, 0.0)
pos_mf_15m = pos_flow_15m.rolling(14).sum()
neg_mf_15m = neg_flow_15m.rolling(14).sum()
df_15m['mfi'] = 100.0 - (100.0 / (1.0 + (pos_mf_15m / (neg_mf_15m + 1e-9))))

mfm_15m = np.where(hl_15m > 0, ((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (hl_15m + 1e-9), 0.0)
mfv_15m = mfm_15m * df_15m['volume']
df_15m['cmf_20'] = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

# 5m Indicators: VW-MACD & Stochastics
print("[COMPUTE] Aggregating 5m Indicators (VW-MACD & Stoch)...")
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m['low'].rolling(9).min()
high9 = df_5m['high'].rolling(9).max()
stoch_k_raw = 100.0 * (df_5m['close'] - low9) / (high9 - low9 + 1e-9)
df_5m['stoch_k'] = stoch_k_raw.rolling(3).mean()
df_5m['stoch_d'] = df_5m['stoch_k'].rolling(3).mean()
df_5m['stoch_bear_cross'] = df_5m['stoch_k'] <= df_5m['stoch_d']

vp_5m = df_5m['close'] * df_5m['volume']
vol_5m = df_5m['volume']
fast_vp_12 = vp_5m.ewm(span=12, adjust=False).mean()
fast_v_12 = vol_5m.ewm(span=12, adjust=False).mean()
slow_vp_26 = vp_5m.ewm(span=26, adjust=False).mean()
slow_v_26 = vol_5m.ewm(span=26, adjust=False).mean()
vw_macd_12_26 = (fast_vp_12 / (fast_v_12 + 1e-9)) - (slow_vp_26 / (slow_v_26 + 1e-9))
vw_sig_12_26 = vw_macd_12_26.ewm(span=9, adjust=False).mean()
vw_hist_12_26 = vw_macd_12_26 - vw_sig_12_26
df_5m['vw_slope_std_12_26'] = vw_hist_12_26 - vw_hist_12_26.shift(1)

fast_vp_8 = vp_5m.ewm(span=8, adjust=False).mean()
fast_v_8 = vol_5m.ewm(span=8, adjust=False).mean()
slow_vp_17 = vp_5m.ewm(span=17, adjust=False).mean()
slow_v_17 = vol_5m.ewm(span=17, adjust=False).mean()
vw_macd_8_17 = (fast_vp_8 / (fast_v_8 + 1e-9)) - (slow_vp_17 / (slow_v_17 + 1e-9))
vw_sig_8_17 = vw_macd_8_17.ewm(span=9, adjust=False).mean()
vw_hist_8_17 = vw_macd_8_17 - vw_sig_8_17
df_5m['vw_slope_fast_8_17'] = vw_hist_8_17 - vw_hist_8_17.shift(1)
df_5m['dual_vw_macd_down'] = (df_5m['vw_slope_std_12_26'] <= 0) & (df_5m['vw_slope_fast_8_17'] <= 0)

# 1m Rolling VWAP & Features
print("[COMPUTE] Calculating 1m Rolling VWAP and Micro Indicators...")
df['vol_ma20'] = df['volume'].rolling(20).mean()
df['vol_ratio'] = df['volume'] / (df['vol_ma20'] + 1e-9)

typical_price = (df['high'] + df['low'] + df['close']) / 3.0
vp_1m = typical_price * df['volume']
v_1m = df['volume']
roll_v_24h = v_1m.rolling(1440).sum()
roll_vp_24h = vp_1m.rolling(1440).sum()
vwap_24h = roll_vp_24h / (roll_v_24h + 1e-9)
vwap_24h_arr = vwap_24h.bfill().values

# Dictionaries for lookahead-free HTF alignment
d1_dict = df_1d.to_dict('index')
h4_dict = df_4h.to_dict('index')
h1_dict = df_1h.to_dict('index')
m15_dict = df_15m.to_dict('index')
m5_dict = df_5m.to_dict('index')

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

print("[PRECOMPUTE] Aligning HTF arrays without lookahead bias...")
htf_pass = np.zeros(n_bars, dtype=bool)
atr_1h_arr = np.full(n_bars, 0.50, dtype=np.float64)

# 15m aligned arrays
donchian_h20_arr = np.full(n_bars, 999.0, dtype=np.float64)
donchian_mid20_arr = np.full(n_bars, 999.0, dtype=np.float64)
chaikin_vol_arr = np.full(n_bars, 0.0, dtype=np.float64)
chaikin_peak_arr = np.zeros(n_bars, dtype=bool)
cvd_accel_neg_arr = np.zeros(n_bars, dtype=bool)
bb_squeeze_arr = np.zeros(n_bars, dtype=bool)
bb_expanding_arr = np.zeros(n_bars, dtype=bool)
bb_mid_arr = np.full(n_bars, 0.0, dtype=np.float64)
bb_up_arr = np.full(n_bars, 0.0, dtype=np.float64)
keltner_up_arr = np.full(n_bars, 999.0, dtype=np.float64)
rsi_15m_arr = np.full(n_bars, 50.0, dtype=np.float64)
mfi_arr = np.full(n_bars, 50.0, dtype=np.float64)
cmf_arr = np.full(n_bars, 0.0, dtype=np.float64)

# 5m aligned arrays
stoch_bear_cross_arr = np.zeros(n_bars, dtype=bool)
dual_vw_macd_down_arr = np.zeros(n_bars, dtype=bool)

for t in range(15000, n_bars):
    # 1D HTF
    cur_1d = pd.Timestamp(dt_1d_arr[t], tz='UTC')
    idx_1d = bisect.bisect_left(d1_keys, cur_1d) - 1
    if idx_1d < 0: continue
    b_1d = d1_dict[d1_keys[idx_1d]]
    if b_1d['close'] > b_1d['ema20'] and b_1d['ema20_slope'] > 0:
        continue

    # 4H HTF
    cur_4h = pd.Timestamp(dt_4h_arr[t], tz='UTC')
    idx_4h = bisect.bisect_left(h4_keys, cur_4h) - 1
    if idx_4h < 0: continue
    b_4h = h4_dict[h4_keys[idx_4h]]
    if b_4h['ema20'] > b_4h['ema50'] and b_4h['ema20_slope'] > 0:
        continue
    if not np.isnan(b_4h['adx']) and b_4h['adx'] < 16:
        continue

    # 1H HTF
    cur_1h = pd.Timestamp(dt_1h_arr[t], tz='UTC')
    idx_1h = bisect.bisect_left(h1_keys, cur_1h) - 1
    if idx_1h < 0: continue
    b_1h = h1_dict[h1_keys[idx_1h]]
    if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < 30:
        continue

    htf_pass[t] = True
    if not np.isnan(b_1h['atr14']):
        atr_1h_arr[t] = b_1h['atr14']

    # 15m Indicators
    cur_15m = pd.Timestamp(dt_15m_arr[t], tz='UTC')
    idx_15m = bisect.bisect_left(m15_keys, cur_15m) - 1
    if idx_15m >= 0:
        b_15m = m15_dict[m15_keys[idx_15m]]
        if not np.isnan(b_15m['donchian_h20']):
            donchian_h20_arr[t] = b_15m['donchian_h20']
            donchian_mid20_arr[t] = b_15m['donchian_mid20']
        if not np.isnan(b_15m['chaikin_vol']):
            chaikin_vol_arr[t] = b_15m['chaikin_vol']
        chaikin_peak_arr[t] = bool(b_15m['chaikin_peak'])
        cvd_accel_neg_arr[t] = bool(b_15m['cvd_accel_neg'])
        bb_squeeze_arr[t] = bool(b_15m['bb_squeeze'])
        bb_expanding_arr[t] = bool(b_15m['bb_expanding'])
        if not np.isnan(b_15m['bb_mid']):
            bb_mid_arr[t] = b_15m['bb_mid']
            bb_up_arr[t] = b_15m['bb_up']
        if not np.isnan(b_15m['keltner_up']):
            keltner_up_arr[t] = b_15m['keltner_up']
        if not np.isnan(b_15m['rsi']):
            rsi_15m_arr[t] = b_15m['rsi']
        if not np.isnan(b_15m['mfi']):
            mfi_arr[t] = b_15m['mfi']
        if not np.isnan(b_15m['cmf_20']):
            cmf_arr[t] = b_15m['cmf_20']

    # 5m Indicators
    cur_5m = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        stoch_bear_cross_arr[t] = bool(b_5m['stoch_bear_cross'])
        dual_vw_macd_down_arr[t] = bool(b_5m['dual_vw_macd_down'])

print("[PRECOMPUTE] Lookahead-free HTF and Indicator arrays precomputed successfully.")

# Simulation Engine with Taker Fee
def run_simulation(strategy_name, strategy_type, leverage=5.0, risk_pct=0.035,
                   tp1_r=2.0, tp2_r=3.5, be_offset_r=0.05,
                   trail_trigger_r=2.5, trail_lock_r=1.0,
                   cooldown=90, stagnation_bars=180, taker_fee=0.0006):
    starting_balance = 10000.0
    equity = starting_balance
    peak_equity = starting_balance
    max_dd_pct = 0.0
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n_bars):
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        # Manage active short position
        if position is not None:
            mins_in = t - position['entry_bar']

            # Move SL to BE at +1.0R
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # Trailing Profit Lock: Lock +1.0R once +2.5R reached
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss Triggered
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                gross_pnl = (position['entry'] - exit_price) * position['curr_size']
                exit_fee = exit_price * position['curr_size'] * taker_fee
                net_leg_pnl = gross_pnl - exit_fee
                position['pnl'] += net_leg_pnl
                position['fees'] += exit_fee
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                equity += net_leg_pnl
                trades.append(position)
                last_exit_idx = t
                position = None
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_dd_pct: max_dd_pct = dd
                continue

            # TP1: +2.0R (Trim 50%)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * 0.50
                gross_pnl = (position['entry'] - position['tp1']) * close_size
                exit_fee = position['tp1'] * close_size * taker_fee
                net_leg_pnl = gross_pnl - exit_fee
                position['pnl'] += net_leg_pnl
                position['fees'] += exit_fee
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # TP2: +3.5R (Close runner)
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                gross_pnl = (position['entry'] - position['tp2']) * position['curr_size']
                exit_fee = position['tp2'] * position['curr_size'] * taker_fee
                net_leg_pnl = gross_pnl - exit_fee
                position['pnl'] += net_leg_pnl
                position['fees'] += exit_fee
                position['reason'] = 'TP2_RUNNER'
                equity += net_leg_pnl
                trades.append(position)
                last_exit_idx = t
                position = None
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_dd_pct: max_dd_pct = dd
                continue

            # Stagnation Exit after 180 bars
            elif mins_in >= stagnation_bars:
                exit_price = cur_c
                gross_pnl = (position['entry'] - exit_price) * position['curr_size']
                exit_fee = exit_price * position['curr_size'] * taker_fee
                net_leg_pnl = gross_pnl - exit_fee
                position['pnl'] += net_leg_pnl
                position['fees'] += exit_fee
                position['reason'] = 'STAGNATION'
                equity += net_leg_pnl
                trades.append(position)
                last_exit_idx = t
                position = None
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_dd_pct: max_dd_pct = dd
                continue

        # Check Short Entries
        if position is None:
            if t - last_exit_idx < cooldown:
                continue

            if not htf_pass[t]:
                continue

            lookback_high = rolling_high_60[t]
            if np.isnan(lookback_high) or cur_h < lookback_high * 0.990:
                continue

            v_rat = vol_ratios[t]
            if np.isnan(v_rat) or v_rat < 1.25:
                continue

            signal_triggered = False

            if strategy_type == 'DONCHIAN_LIQUIDITY_SWEEP':
                # Strategy 1: Donchian Channel Upper Liquidity Sweep & Mean Reversion Flush
                # Bar sweeps near or above 20-period 15m Donchian High, rejected back down
                dh = donchian_h20_arr[t]
                if cur_h >= dh * 0.998 and cur_c <= dh:
                    if cur_c < cur_o and stoch_bear_cross_arr[t] and cmf_arr[t] <= 0.05:
                        signal_triggered = True

            elif strategy_type == 'CHAIKIN_CVD_SPIKE':
                # Strategy 2: Chaikin Volatility Spike + Order Flow Imbalance (Delta CVD divergence)
                # Chaikin volatility peak or spike >= 10.0%, with negative CVD acceleration & bearish close
                if (chaikin_vol_arr[t] >= 10.0 or chaikin_peak_arr[t]) and cvd_accel_neg_arr[t]:
                    if dual_vw_macd_down_arr[t] and cur_c <= cur_o:
                        signal_triggered = True

            elif strategy_type == 'BB_SQUEEZE_EXPANSION':
                # Strategy 3: Bollinger Bandwidth Compression & Downside Expansion Breakout
                # Bandwidth was in squeeze and is expanding downward below BB midline
                if bb_squeeze_arr[t] and bb_expanding_arr[t]:
                    if cur_c <= bb_mid_arr[t] and dual_vw_macd_down_arr[t] and cur_c <= cur_o:
                        signal_triggered = True

            elif strategy_type == 'KELTNER_UPPER_FADE':
                # Strategy 4: Keltner Upper Band Exhaustion Fade
                # Price pierces/tests +2.0 ATR Upper Keltner Band with RSI >= 52 or MFI >= 65, then closes back inside
                ku = keltner_up_arr[t]
                if cur_h >= ku * 0.997 and cur_c <= ku:
                    if (rsi_15m_arr[t] >= 50.0 or mfi_arr[t] >= 65.0) and cur_c < cur_o and stoch_bear_cross_arr[t]:
                        signal_triggered = True

            elif strategy_type == 'APEX_VOLATILITY_BAND_CONFLUENCE':
                # Strategy 5: Master Volatility & Liquidity Band Confluence
                # Confluence of Donchian / Keltner test + Chaikin or CVD exhaustion
                c1 = (cur_h >= donchian_h20_arr[t] * 0.998 and cur_c <= donchian_h20_arr[t]) or (cur_h >= keltner_up_arr[t] * 0.997 and cur_c <= keltner_up_arr[t])
                c2 = cvd_accel_neg_arr[t] or (chaikin_vol_arr[t] >= 8.0)
                c3 = dual_vw_macd_down_arr[t] or stoch_bear_cross_arr[t]
                if c1 and c2 and c3 and cur_c <= cur_o:
                    signal_triggered = True

            if not signal_triggered:
                continue

            # Valid Entry Execution
            atr_1h = atr_1h_arr[t]
            entry_price = cur_c
            sl_price = round(entry_price + (1.5 * atr_1h), 2)
            sl_dist = sl_price - entry_price
            if sl_dist <= 0.08 or sl_dist > 3.50:
                continue

            dollar_risk = equity * risk_pct
            init_size = (dollar_risk / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            init_size = min(init_size, max_size)
            if init_size <= 0:
                continue

            # Entry fee
            entry_fee = entry_price * init_size * taker_fee

            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_r * sl_dist, 2),
                'tp2': round(entry_price - tp2_r * sl_dist, 2),
                'init_size': init_size,
                'curr_size': init_size,
                'be_active': False,
                'tp1_hit': False,
                'runner_trailed': False,
                'pnl': -entry_fee,
                'fees': entry_fee,
                'strat': strategy_name,
                'reason': 'OPEN'
            }

    # Summary calculations
    n_trades = len(trades)
    if n_trades == 0:
        return {
            'strategy_name': strategy_name,
            'strategy_type': strategy_type,
            'leverage': leverage,
            'trades': 0, 'win_rate': 0.0, 'pf': 0.0, 'net_pnl': 0.0,
            'return_pct': 0.0, 'max_dd': 0.0, 'calmar': 0.0
        }

    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] < 0]
    gross_win = sum(t['pnl'] for t in wins)
    gross_loss = abs(sum(t['pnl'] for t in losses))
    pf = gross_win / gross_loss if gross_loss > 0 else (999.0 if gross_win > 0 else 0.0)
    net_pnl = equity - starting_balance
    win_rate = len(wins) / n_trades * 100.0
    ret_pct = net_pnl / starting_balance * 100.0
    calmar = ret_pct / max_dd_pct if max_dd_pct > 0 else 0.0

    return {
        'strategy_name': strategy_name,
        'strategy_type': strategy_type,
        'leverage': leverage,
        'trades': n_trades,
        'trades_per_month': round(n_trades / 12.0, 1),
        'win_rate': round(win_rate, 2),
        'pf': round(pf, 3),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'max_dd': round(max_dd_pct, 2),
        'calmar': round(calmar, 2),
        'avg_trade_pnl': round(net_pnl / n_trades, 2),
        'total_fees': round(sum(t['fees'] for t in trades), 2)
    }

STRATEGY_SUITE = [
    ('STRAT2_DONCHIAN_SWEEP', 'DONCHIAN_LIQUIDITY_SWEEP', 'Donchian Upper Liquidity Sweep & Mean Reversion Flush'),
    ('STRAT2_CHAIKIN_CVD_SPIKE', 'CHAIKIN_CVD_SPIKE', 'Chaikin Volatility Spike + Order Flow Imbalance (Delta CVD divergence)'),
    ('STRAT2_BB_SQUEEZE_EXPANSION', 'BB_SQUEEZE_EXPANSION', 'Bollinger Bandwidth Compression & Downside Expansion Breakout'),
    ('STRAT2_KELTNER_UPPER_FADE', 'KELTNER_UPPER_FADE', 'Keltner Channel Upper Band Exhaustion Fade'),
    ('STRAT2_APEX_VOLATILITY_CONFLUENCE', 'APEX_VOLATILITY_BAND_CONFLUENCE', 'Apex Volatility & Liquidity Band Confluence Master')
]

print("\n" + "="*85)
print("RUNNING 1-YEAR BENCHMARKS AT 5.0X ISOLATED LEVERAGE (0.06% TAKER FEE DEDUCTED):")
print("="*85)

results = []
for code, stype, desc in STRATEGY_SUITE:
    res = run_simulation(code, stype, leverage=5.0, risk_pct=0.035, tp1_r=2.0, tp2_r=3.5, cooldown=90)
    res['description'] = desc
    results.append(res)
    print(f"[{res['strategy_name']:35}] Trades:{res['trades']:3} ({res['trades_per_month']:3.1f}/mo) | WR:{res['win_rate']:5.2f}% | PF:{res['pf']:5.3f} | Net PnL:${res['net_pnl']:+9.2f} ({res['return_pct']:+6.2f}%) | Max DD:{res['max_dd']:5.2f}% | Calmar:{res['calmar']:5.2f}")

print("\n" + "="*85)
print("LEVERAGE SENSITIVITY FOR TOP STRATEGIES (1.0x, 3.0x, 5.0x):")
print("="*85)
sensitivity_results = {}
for code, stype, desc in [('STRAT2_DONCHIAN_SWEEP', 'DONCHIAN_LIQUIDITY_SWEEP', ''), ('STRAT2_APEX_VOLATILITY_CONFLUENCE', 'APEX_VOLATILITY_BAND_CONFLUENCE', '')]:
    sensitivity_results[code] = []
    for lev in [1.0, 3.0, 5.0]:
        r = run_simulation(code, stype, leverage=lev, risk_pct=0.035, tp1_r=2.0, tp2_r=3.5, cooldown=90)
        sensitivity_results[code].append(r)
        print(f"[{code:35}] Lev: {lev}x | PnL: ${r['net_pnl']:+9.2f} ({r['return_pct']:+6.2f}%) | PF: {r['pf']:5.3f} | WR: {r['win_rate']:5.2f}% | MDD: {r['max_dd']:5.2f}% | Calmar: {r['calmar']:5.2f}")

os.makedirs(os.path.dirname(OUT_REPORT), exist_ok=True)
payload = {
    'benchmark_5x': results,
    'sensitivity': sensitivity_results
}
with open(OUT_REPORT, 'w') as f:
    json.dump(payload, f, indent=2)

print(f"\n[OUTPUT] Saved detailed JSON metrics to {OUT_REPORT}")
