import os
import sys
import time
import json
import itertools
import pandas as pd
import numpy as np

print("[VWAP-SPECIALIST: SPRINT 29] Testing 15m VWAP Rolling Volume Imbalance Skew Ratio across 524,161 1m Bars...")
csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
t0 = time.time()
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n_bars = len(df)
print(f"[DATA] Loaded {n_bars:,} candles in {time.time()-t0:.2f}s")

# HTFs
df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

# Daily ATR(14) and 30-day MA of Daily ATR for Volatility Circuit Breaker
tr1_d = df_1d_all['high'] - df_1d_all['low']
tr2_d = (df_1d_all['high'] - df_1d_all['close'].shift(1)).abs()
tr3_d = (df_1d_all['low'] - df_1d_all['close'].shift(1)).abs()
tr_d = pd.concat([tr1_d, tr2_d, tr3_d], axis=1).max(axis=1)
df_1d_all['atr14'] = tr_d.rolling(14).mean()
df_1d_all['atr14_ma30'] = df_1d_all['atr14'].rolling(30).mean()
df_1d_all['daily_atr_pass'] = df_1d_all['atr14'] <= (1.25 * df_1d_all['atr14_ma30'])

df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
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

# 15m Bollinger %b, BandWidth, CMF, and OBV
df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_low']) / (df_15m_all['bb_up'] - df_15m_all['bb_low'] + 1e-9)
df_15m_all['bb_width'] = (df_15m_all['bb_up'] - df_15m_all['bb_low']) / (df_15m_all['bb_mid'] + 1e-9)
df_15m_all['bb_width_ma'] = df_15m_all['bb_width'].rolling(20).mean()
df_15m_all['bb_width_ratio'] = df_15m_all['bb_width'] / (df_15m_all['bb_width_ma'] + 1e-9)

hl_range = df_15m_all['high'] - df_15m_all['low']
mfm = np.where(hl_range > 0, ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (hl_range + 1e-9), 0.0)
mfv = mfm * df_15m_all['volume']
df_15m_all['cmf_20'] = mfv.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

# 15m OBV
close_diff = df_15m_all['close'].diff()
obv_change = np.where(close_diff > 0, df_15m_all['volume'], np.where(close_diff < 0, -df_15m_all['volume'], 0.0))
df_15m_all['obv'] = obv_change.cumsum()
df_15m_all['obv_ema20'] = df_15m_all['obv'].ewm(span=20, adjust=False).mean()
df_15m_all['obv_bear_pass'] = df_15m_all['obv'] < df_15m_all['obv_ema20']

# 5m Fast Stoch (9,3) & Dual VW-MACD
df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m_all['low'].rolling(9).min()
high9 = df_5m_all['high'].rolling(9).max()
stoch_k_raw = 100.0 * (df_5m_all['close'] - low9) / (high9 - low9 + 1e-9)
df_5m_all['stoch_k'] = stoch_k_raw.rolling(3).mean()
df_5m_all['stoch_d'] = df_5m_all['stoch_k'].rolling(3).mean()
df_5m_all['stoch_bear_cross'] = df_5m_all['stoch_k'] <= df_5m_all['stoch_d']

vol_weight = df_5m_all['volume'] / (df_5m_all['volume'].rolling(20).mean() + 1e-9)
vw_price = df_5m_all['close'] * vol_weight
fast_vw8 = vw_price.ewm(span=8, adjust=False).mean()
slow_vw17 = vw_price.ewm(span=17, adjust=False).mean()
vw_macd8 = fast_vw8 - slow_vw17
vw_sig8 = vw_macd8.ewm(span=9, adjust=False).mean()
vw_hist8 = vw_macd8 - vw_sig8
df_5m_all['vw_macd8_slope_neg'] = (vw_hist8 - vw_hist8.shift(1)) <= 0.0

fast_vw12 = vw_price.ewm(span=12, adjust=False).mean()
slow_vw26 = vw_price.ewm(span=26, adjust=False).mean()
vw_macd12 = fast_vw12 - slow_vw26
vw_sig12 = vw_macd12.ewm(span=9, adjust=False).mean()
vw_hist12 = vw_macd12 - vw_sig12
df_5m_all['vw_macd12_slope_neg'] = (vw_hist12 - vw_hist12.shift(1)) <= 0.0

df['vol_ma20'] = df['volume'].rolling(20).mean()

# COMPUTE 15m ROLLING VOLUME IMBALANCE SKEW RATIO (THIRD OF RANGE)
print("[COMPUTE] Calculating 15m Third-of-Range Volume Imbalance Skew Ratio...")
# For each 15m bar, divide range [Low, High] into 3 equal zones:
# Bottom Third: Low to Low + 1/3 * Range
# Middle Third: Low + 1/3 * Range to Low + 2/3 * Range
# Top Third: Low + 2/3 * Range to High
# Map each 1m candle's typical_price to its 15m bar range.

# Let's vectorize by merging 15m High & Low back to 1m df
df_15m_hl = df_15m_all[['high', 'low']].rename(columns={'high': 'h_15m', 'low': 'l_15m'})
df = df.merge(df_15m_hl, left_on='dt_15m', right_index=True, how='left')

typical_price = (df['high'] + df['low'] + df['close']) / 3.0
range_15m = np.maximum(df['h_15m'] - df['l_15m'], 0.01)

bottom_bound = df['l_15m'] + (1.0 / 3.0) * range_15m
top_bound = df['l_15m'] + (2.0 / 3.0) * range_15m

vol_bottom = np.where(typical_price <= bottom_bound, df['volume'], 0.0)
vol_top = np.where(typical_price >= top_bound, df['volume'], 0.0)

df['vol_bottom'] = vol_bottom
df['vol_top'] = vol_top

# Aggregate bottom and top volume per 15m bar
df_15m_vols = df.groupby('dt_15m').agg({'vol_bottom': 'sum', 'vol_top': 'sum'})
df_15m_vols['bottom_top_ratio'] = (df_15m_vols['vol_bottom'] + 1e-4) / (df_15m_vols['vol_top'] + 1e-4)
# Rolling 4-bar (1-Hour) and 12-bar (3-Hour) volume skew
df_15m_vols['vol_bottom_roll4'] = df_15m_vols['vol_bottom'].rolling(4).sum()
df_15m_vols['vol_top_roll4'] = df_15m_vols['vol_top'].rolling(4).sum()
df_15m_vols['skew_ratio_1h'] = (df_15m_vols['vol_bottom_roll4'] + 1e-4) / (df_15m_vols['vol_top_roll4'] + 1e-4)

# 4H Time-Decayed VWAP (PR-141 Champion)
hl_4h = 240
lambda_4h = np.exp(-np.log(2) / hl_4h)
n_bars = len(df)
decay_vwap_4h = np.zeros(n_bars, dtype=np.float64)
cur_pv = 0.0
cur_v = 0.0
tp_arr = typical_price.values
vol_arr = df['volume'].values

for i in range(n_bars):
    cur_pv = cur_pv * lambda_4h + tp_arr[i] * vol_arr[i]
    cur_v = cur_v * lambda_4h + vol_arr[i]
    decay_vwap_4h[i] = cur_pv / cur_v if cur_v > 0 else tp_arr[i]

# Continuous Rolling 24h VWAP for comparison
rolling_tp_vol_24h = pd.Series(tp_arr * vol_arr).rolling(1440).sum()
rolling_vol_24h = pd.Series(vol_arr).rolling(1440).sum()
rolling_24h_vwap_arr = (rolling_tp_vol_24h / (rolling_vol_24h + 1e-9)).bfill().values

# Map 15m imbalance metrics back to 1m
df_15m_all = df_15m_all.merge(df_15m_vols[['bottom_top_ratio', 'skew_ratio_1h']], left_index=True, right_index=True, how='left')

d1_dict = df_1d_all.to_dict('index')
h4_dict = df_4h_all.to_dict('index')
h1_dict = df_1h_all.to_dict('index')
m15_dict = df_15m_all.to_dict('index')
m5_dict = df_5m_all.to_dict('index')

import bisect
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

vol_mas = df['vol_ma20'].values
datetimes = df['datetime'].values
closes = df['close'].values
highs = df['high'].values
lows = df['low'].values
opens = df['open'].values
volumes = df['volume'].values
n = len(df)

print("[PRECOMPUTE] Calculating HTF gate filters...")
htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
bb_pct_b_arr = np.full(n, 0.50, dtype=np.float64)
bb_width_ratio_arr = np.full(n, 1.0, dtype=np.float64)
cmf_15m_arr = np.full(n, 0.0, dtype=np.float64)
obv_pass_arr = np.ones(n, dtype=bool)
stoch_bear_cross_arr = np.ones(n, dtype=bool)
vw_macd_dual_slope_neg_arr = np.ones(n, dtype=bool)
imbalance_15m_arr = np.full(n, 1.0, dtype=np.float64)
imbalance_1h_arr = np.full(n, 1.0, dtype=np.float64)

for t in range(15000, n):
    cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
    idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
    if idx_1d < 0: continue
    b_1d = d1_dict[d1_keys[idx_1d]]
    if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
        continue
    if 'daily_atr_pass' in b_1d and not b_1d['daily_atr_pass']:
        continue

    cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
    idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
    if idx_4h < 0: continue
    b_4h = h4_dict[h4_keys[idx_4h]]
    if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.03:
        continue

    cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
    idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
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

    cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
    idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
    if idx_15m >= 0:
        b_15m = m15_dict[m15_keys[idx_15m]]
        if not np.isnan(b_15m['bb_pct_b']):
            bb_pct_b_arr[t] = b_15m['bb_pct_b']
        if not np.isnan(b_15m['bb_width_ratio']):
            bb_width_ratio_arr[t] = b_15m['bb_width_ratio']
        if not np.isnan(b_15m['cmf_20']):
            cmf_15m_arr[t] = b_15m['cmf_20']
        if 'obv_bear_pass' in b_15m:
            obv_pass_arr[t] = b_15m['obv_bear_pass']
        if not np.isnan(b_15m['bottom_top_ratio']):
            imbalance_15m_arr[t] = b_15m['bottom_top_ratio']
        if not np.isnan(b_15m['skew_ratio_1h']):
            imbalance_1h_arr[t] = b_15m['skew_ratio_1h']

    cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        if 'stoch_bear_cross' in b_5m:
            stoch_bear_cross_arr[t] = b_5m['stoch_bear_cross']
        if 'vw_macd8_slope_neg' in b_5m and 'vw_macd12_slope_neg' in b_5m:
            vw_macd_dual_slope_neg_arr[t] = b_5m['vw_macd8_slope_neg'] and b_5m['vw_macd12_slope_neg']

# Simulation Engine
def run_simulation(mode="base_decay_4h"):
    initial_equity = 10000.0
    equity = initial_equity
    peak_equity = initial_equity
    max_drawdown = 0.0

    position = None
    trades = []
    taker_fee = 0.0005
    leverage = 3.0
    risk_pct = 0.02
    min_volume_ratio = 1.0

    for t in range(15000, n):
        cur_c = closes[t]
        cur_h = highs[t]
        cur_l = lows[t]
        cur_o = opens[t]
        cur_v = volumes[t]

        # Manage open position
        if position is not None:
            entry_p = position['entry']
            orig_sl = position['orig_sl']
            curr_sl = position['sl']
            tp1 = position['tp1']
            tp2 = position['tp2']
            pos_size = position['curr_size']
            sl_dist = position['sl_dist']

            # Check SL
            if cur_h >= curr_sl:
                exit_price = curr_sl
                loss = (exit_price - entry_p) * pos_size
                fee = exit_price * pos_size * taker_fee
                net_pnl = -loss - fee
                equity += net_pnl
                position['pnl'] += net_pnl
                trades.append(position)
                position = None

                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_drawdown: max_drawdown = dd
                continue

            # Check TP1
            if not position['tp1_hit'] and cur_l <= tp1:
                position['tp1_hit'] = True
                close_size = position['init_size'] * position['tp1_ratio']
                gain = (entry_p - tp1) * close_size
                fee = tp1 * close_size * taker_fee
                net_pnl = gain - fee
                equity += net_pnl
                position['pnl'] += net_pnl
                position['curr_size'] -= close_size
                position['sl'] = entry_p # Move to Breakeven
                position['be_active'] = True

            # Check TP2
            if cur_l <= tp2:
                exit_price = tp2
                gain = (entry_p - exit_price) * position['curr_size']
                fee = exit_price * position['curr_size'] * taker_fee
                net_pnl = gain - fee
                equity += net_pnl
                position['pnl'] += net_pnl
                trades.append(position)
                position = None

                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_drawdown: max_drawdown = dd
                continue

            # Ratchet Lock
            if position['be_active'] and not position['ratchet_locked']:
                if cur_l <= (entry_p - 1.5 * sl_dist):
                    position['sl'] = round(entry_p - 0.5 * sl_dist, 2)
                    position['ratchet_locked'] = True

            # Timeout
            if position is not None and (t - position['entry_bar']) >= 2880:
                exit_price = cur_c
                diff = entry_p - exit_price
                gain = diff * position['curr_size']
                fee = exit_price * position['curr_size'] * taker_fee
                net_pnl = gain - fee
                equity += net_pnl
                position['pnl'] += net_pnl
                trades.append(position)
                position = None

                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_drawdown: max_drawdown = dd
                continue

            if equity > peak_equity: peak_equity = equity
            dd = (peak_equity - equity) / peak_equity * 100.0
            if dd > max_drawdown: max_drawdown = dd

        # If flat, evaluate entry
        if position is None:
            if not htf_pass[t]:
                continue

            vwap_4h_val = decay_vwap_4h[t]
            vwap_24h_val = rolling_24h_vwap_arr[t]
            imb_15m = imbalance_15m_arr[t]
            imb_1h = imbalance_1h_arr[t]

            # Price must be below 4H Decayed VWAP
            if cur_c > vwap_4h_val:
                continue

            # Mode variations
            if mode == "base_decay_4h":
                vwap_cond = True
            elif mode == "imb_15m_ge_2":
                # Bottom third volume >= 2.0x top third volume on prior 15m bar
                vwap_cond = imb_15m >= 2.0
            elif mode == "imb_15m_ge_1_5":
                # Bottom third volume >= 1.5x top third volume
                vwap_cond = imb_15m >= 1.5
            elif mode == "imb_1h_ge_1_5":
                # 1-Hour rolling bottom third >= 1.5x top third
                vwap_cond = imb_1h >= 1.5
            elif mode == "imb_1h_ge_2":
                # 1-Hour rolling bottom third >= 2.0x top third
                vwap_cond = imb_1h >= 2.0
            elif mode == "confluence_dual_imb":
                # Confluence: Both 15m >= 1.5x AND 1-Hour >= 1.5x
                vwap_cond = (imb_15m >= 1.5) and (imb_1h >= 1.5)
            else:
                vwap_cond = False

            if not vwap_cond:
                continue

            # Vol Ratio
            vol_ma = vol_mas[t]
            if cur_v < min_volume_ratio * vol_ma:
                continue

            # 15m Bollinger Band Rejection
            pct_b = bb_pct_b_arr[t]
            if pct_b < 0.40 or pct_b > 0.95:
                continue

            # 15m BandWidth Expansion Cap <= 1.3x
            if bb_width_ratio_arr[t] > 1.3:
                continue

            # 15m CMF <= 0.05
            if cmf_15m_arr[t] > 0.05:
                continue

            # 15m OBV < OBV EMA20
            if not obv_pass_arr[t]:
                continue

            # 5m Stoch (9,3) Confluence
            if not stoch_bear_cross_arr[t]:
                continue

            # 5m Dual-Frequency VW-MACD Slope Confluence
            if not vw_macd_dual_slope_neg_arr[t]:
                continue

            # Structure Candle Pattern (Lookback 15m)
            lookback_high = max(highs[t-15:t+1])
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
                if sl_dist <= 0.10:
                    sl_dist = 0.50
                    sl_price = entry_price + sl_dist

                tp1_price = round(entry_price - 2.0 * sl_dist, 2)
                tp2_price = round(entry_price - 3.5 * sl_dist, 2)

                pos_risk_val = equity * risk_pct
                pos_units = (pos_risk_val / sl_dist) * leverage

                position = {
                    'entry': entry_price,
                    'sl': sl_price,
                    'orig_sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': tp1_price,
                    'tp2': tp2_price,
                    'init_size': pos_units,
                    'curr_size': pos_units,
                    'tp1_ratio': 0.40,
                    'tp1_hit': False,
                    'be_active': False,
                    'ratchet_locked': False,
                    'entry_bar': t,
                    'pnl': 0.0
                }

    # Summary
    if len(trades) == 0:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'return_pct': 0.0, 'pf': 0.0, 'max_dd': 0.0}

    pnls = [t['pnl'] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    win_rate = len(wins) / len(trades) * 100.0
    net_pnl = sum(pnls)
    return_pct = (net_pnl / initial_equity) * 100.0

    gross_profit = sum(wins) if len(wins) > 0 else 0.0
    gross_loss = abs(sum(losses)) if len(losses) > 0 else 1.0
    pf = gross_profit / gross_loss if gross_loss > 0 else 999.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(return_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(-max_drawdown, 2)
    }

print("\n[SPRINT 29 SWEEP] Testing Volume Imbalance Skew Ratio Variations...")
modes = [
    ("base_decay_4h", "Base 4H Time-Decayed VWAP (PR-141)"),
    ("imb_15m_ge_2", "15m Bottom-Third Imbalance >= 2.0x"),
    ("imb_15m_ge_1_5", "15m Bottom-Third Imbalance >= 1.5x"),
    ("imb_1h_ge_1_5", "1-Hour Rolling Imbalance >= 1.5x"),
    ("imb_1h_ge_2", "1-Hour Rolling Imbalance >= 2.0x"),
    ("confluence_dual_imb", "Confluence (15m >= 1.5x & 1-Hour >= 1.5x)")
]

results = []
for mode_key, label in modes:
    res = run_simulation(mode=mode_key)
    res['label'] = label
    res['mode'] = mode_key
    results.append(res)
    print(f"{label:<55} -> Trades: {res['trades']:3d} | WR: {res['win_rate']:5.2f}% | PnL: +$ {res['net_pnl']:9.2f} | PF: {res['pf']:5.3f} | DD: {res['max_dd']:5.2f}%")

out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_THIRD_IMBALANCE_RESULTS.json'
with open(out_file, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[DONE] Sprint 29 Volume Imbalance results saved to {out_file}")
