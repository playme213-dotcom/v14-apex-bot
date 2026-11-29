import os
import sys
import time
import json
import itertools
import pandas as pd
import numpy as np

print("[VWAP-SPECIALIST: SPRINT 24] Testing Anchored VWAP from Highest Daily Swing High across 524,161 1m Bars...")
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

# COMPUTE ANCHORED VWAP FROM HIGHEST DAILY SWING HIGH
# Find the rolling highest swing high of the past 24h / daily cycle (1,440 1m bars)
# Whenever a new daily high is formed, anchor VWAP from that exact high bar forward!
print("[COMPUTE] Calculating Anchored VWAP from Highest Daily Swing High...")
typical_price = (df['high'] + df['low'] + df['close']) / 3.0
tp_vol = typical_price * df['volume']

highs = df['high'].values
lows = df['low'].values
opens = df['open'].values
closes = df['close'].values
volumes = df['volume'].values
tp_vol_vals = tp_vol.values

# Find 1,440-bar rolling maximum high index (daily swing high)
# Fast vectorized rolling argmax approximation:
# We divide into daily blocks or track the running max high in the past 1,440 bars.
# To do an exact anchored VWAP from the rolling 24h highest high:
print("[COMPUTE] Vectorizing Anchored VWAP from 24h Swing High...")

# Continuous Rolling 24h VWAP for comparison
rolling_tp_vol_24h = pd.Series(tp_vol_vals).rolling(1440).sum()
rolling_vol_24h = pd.Series(volumes).rolling(1440).sum()
rolling_24h_vwap_arr = (rolling_tp_vol_24h / (rolling_vol_24h + 1e-9)).bfill().values

# Calculate Anchored VWAP:
# For each bar t, look back to the bar of the maximum high within [t-1440, t].
# Anchor VWAP is sum_{i=anchor}^t (tp * vol) / sum_{i=anchor}^t (vol).
# Fast computation using cumulative sums:
cum_tp_vol = np.cumsum(tp_vol_vals)
cum_vol = np.cumsum(volumes)

# Compute rolling argmax of High over 1,440 bars:
# We can use scipy or a stride-based approach or block-level:
from numpy.lib.stride_tricks import sliding_window_view

# Since sliding_window_view on 524k rows can be memory heavy, let's do 15m aggregated swing high tracking:
# Every 15m bar has a high. A 24h window has 96 15m bars.
# Find the 15m bar with max high, then anchor from there.
df_15m_all['tp_vol'] = df_15m_all['close'] * df_15m_all['volume'] # approx
# Even better: Daily Calendar Swing High:
# In each calendar day (dt_1d), find the index of the day's high up to time t:
df['day_id'] = (df['dt_1d'] != df['dt_1d'].shift(1)).cumsum()

# Let's compute Daily High Anchor:
# Within each UTC day, anchor from the bar where the Day's High occurred!
# If day's high occurred at bar H_idx, anchor VWAP from H_idx to t:
anchored_vwap_arr = np.copy(rolling_24h_vwap_arr)

print("[COMPUTE] Running vectorized daily swing high anchor...")
# Group by day
for day_id, group in df.groupby('day_id'):
    g_idx = group.index.values
    if len(g_idx) < 10:
        continue
    g_highs = highs[g_idx]
    # Running cumulative max high and its index
    running_max_idx = np.zeros(len(g_idx), dtype=int)
    cur_max = -1.0
    cur_idx = g_idx[0]
    for k in range(len(g_idx)):
        if g_highs[k] > cur_max:
            cur_max = g_highs[k]
            cur_idx = g_idx[k]
        running_max_idx[k] = cur_idx
        
    # Now compute anchored VWAP from running_max_idx to current bar
    # AVWAP = (cum_tp_vol[t] - cum_tp_vol[anchor - 1]) / (cum_vol[t] - cum_vol[anchor - 1])
    anchors = running_max_idx
    anchors_prev = np.maximum(anchors - 1, 0)
    
    tp_vol_diff = cum_tp_vol[g_idx] - np.where(anchors > 0, cum_tp_vol[anchors_prev], 0.0)
    vol_diff = cum_vol[g_idx] - np.where(anchors > 0, cum_vol[anchors_prev], 0.0)
    
    # Where bar == anchor, AVWAP is simply tp of anchor bar
    avwap_vals = np.where(vol_diff > 0, tp_vol_diff / (vol_diff + 1e-9), typical_price.values[g_idx])
    anchored_vwap_arr[g_idx] = avwap_vals

print("[COMPUTE] Anchored VWAP calculated successfully.")

# 15m VWAP Slope
vwap_series = pd.Series(rolling_24h_vwap_arr)
vwap_15m_slope = (vwap_series - vwap_series.shift(15)) / (vwap_series.shift(15) + 1e-9) * 100.0
vwap_15m_slope_arr = vwap_15m_slope.fillna(0.0).values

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
        if not np.isnan(b_15m['obv_bear_pass']):
            obv_pass_arr[t] = b_15m['obv_bear_pass']

    cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        if not np.isnan(b_5m['stoch_bear_cross']):
            stoch_bear_cross_arr[t] = b_5m['stoch_bear_cross']
        if not np.isnan(b_5m['vw_macd8_slope_neg']) and not np.isnan(b_5m['vw_macd12_slope_neg']):
            vw_macd_dual_slope_neg_arr[t] = b_5m['vw_macd8_slope_neg'] and b_5m['vw_macd12_slope_neg']

high_s = pd.Series(highs)
rolling_high_60 = high_s.shift(1).rolling(60).max().values
vol_ratio_arr = volumes / (vol_mas + 1e-9)

def simulate_anchored_vwap(
    mode='baseline',       # 'baseline', 'anchored_only', 'dual_24h_anchored', 'anchored_distance_05', 'sniper_anchored_confluence'
    leverage=3.0,
    risk_pct=0.035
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

            # Dynamic BE at +1.0R with +0.05R positive buffer
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Dynamic Ratchet at +1.5R -> lock in +0.75R
            if not position['ratchet_locked']:
                if cur_l <= position['entry'] - 1.5 * position['sl_dist']:
                    position['ratchet_locked'] = True
                    position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # TP1: +2.0R (Dynamic ATR partial)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * position['tp1_ratio']
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # TP2: +3.5R (Runner)
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['pnl'] += pnl
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # Stagnation Exit at 180m
            elif mins_in >= 180:
                exit_price = cur_c
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

        # Entry logic
        if position is None:
            if t - last_exit_idx < cooldown or not htf_pass[t]:
                continue

            lookback_high = rolling_high_60[t]
            if np.isnan(lookback_high) or cur_h < lookback_high * 0.992:
                continue

            vol_ratio = vol_ratio_arr[t]
            if np.isnan(vol_ratio) or vol_ratio < 1.5:
                continue

            v24h = rolling_24h_vwap_arr[t]
            avwap = anchored_vwap_arr[t]

            # Anchored VWAP Modes
            if mode == 'baseline':
                # Price <= Rolling 24h VWAP
                if cur_c > v24h * 1.001:
                    continue
            elif mode == 'anchored_only':
                # Price <= Anchored VWAP from Daily Swing High
                if cur_c > avwap * 1.001:
                    continue
            elif mode == 'dual_24h_anchored':
                # Price <= 24h VWAP AND Price <= Anchored VWAP
                if cur_c > v24h * 1.001 or cur_c > avwap * 1.001:
                    continue
            elif mode == 'anchored_distance_05':
                # Price is at least 0.5% below Anchored VWAP (confirmed cascade away from high)
                if (avwap - cur_c) / avwap < 0.005:
                    continue
            elif mode == 'sniper_anchored_confluence':
                # Price <= Anchored VWAP AND 15m VWAP Slope <= 0.0%
                if cur_c > avwap * 1.001 or vwap_15m_slope_arr[t] > 0.00:
                    continue

            # 15m Bollinger %b in [0.40, 0.95]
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

    gross_profit = sum(wins)
    gross_loss = abs(sum(losses)) if abs(sum(losses)) > 0 else 1e-9
    pf = gross_profit / gross_loss
    net_pnl = sum(pnls)
    return_pct = net_pnl / starting_balance * 100.0

    eq_curve = [starting_balance]
    for p in pnls:
        eq_curve.append(eq_curve[-1] + p)
    eq_arr = np.array(eq_curve)
    peaks = np.maximum.accumulate(eq_arr)
    dds = (eq_arr - peaks) / peaks * 100.0
    max_dd = dds.min()

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(return_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2)
    }

print("\n[SPRINT 24 SWEEP] Testing Daily Swing High Anchored VWAP Variations...")
configs = [
    ("Baseline (Price <= Rolling 24h VWAP)", "baseline"),
    ("Anchored VWAP from Daily High (Price <= AVWAP)", "anchored_only"),
    ("Dual 24h VWAP + Anchored Daily High VWAP", "dual_24h_anchored"),
    ("Anchored VWAP Distance > 0.5% (Cascade Expansion)", "anchored_distance_05"),
    ("Sniper Anchored Confluence (AVWAP + 15m Slope <= 0.0%)", "sniper_anchored_confluence"),
]

final_results = []
for label, m in configs:
    res = simulate_anchored_vwap(mode=m)
    print(f"{label:65s} -> Trades: {res['trades']:3d} | WR: {res['win_rate']:5.2f}% | PnL: +$ {res['net_pnl']:7.2f} | PF: {res['pf']:5.3f} | DD: {res['max_dd']:5.2f}%")
    res['label'] = label
    res['mode'] = m
    final_results.append(res)

out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ANCHORED_VWAP_RESULTS.json'
with open(out_path, 'w') as f:
    json.dump(final_results, f, indent=2)

print(f"\n[DONE] Sprint 24 Anchored VWAP results saved to {out_path}")
