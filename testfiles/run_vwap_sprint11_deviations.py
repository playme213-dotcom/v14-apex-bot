import os
import sys
import time
import json
import itertools
import pandas as pd
import numpy as np

print("[VWAP-SPECIALIST: SPRINT 11] Testing Dynamic VWAP Standard Deviation Bands (+1.0, +1.5, +2.0 sigma) across 524,161 1m Bars...")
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

# Daily ATR(14) and 30-day MA of Daily ATR for Volatility Contraction Circuit Breaker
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

highs = df['high'].values
lows = df['low'].values
opens = df['open'].values
closes = df['close'].values
volumes = df['volume'].values
vol_mas = df['vol_ma20'].values
datetimes = df['datetime'].values
n = len(df)

# DYNAMIC VWAP STANDARD DEVIATION ENVELOPES (+1.0 sigma, +1.5 sigma, +2.0 sigma)
# Rolling 24h (1440 bars) VWAP & Standard Deviation
print("[COMPUTE] Calculating Rolling 24h VWAP and Standard Deviation Bands...")
typical_price = (highs + lows + closes) / 3.0
tp_vol = typical_price * volumes
rolling_tp_vol = pd.Series(tp_vol).rolling(1440).sum()
rolling_vol = pd.Series(volumes).rolling(1440).sum()
rolling_24h_vwap = (rolling_tp_vol / (rolling_vol + 1e-9)).bfill().values

# Rolling volume-weighted variance = sum(vol * (tp - vwap)^2) / sum(vol)
# Using algebraic expansion: sum(vol * tp^2)/sum(vol) - vwap^2
tp2_vol = (typical_price ** 2) * volumes
rolling_tp2_vol = pd.Series(tp2_vol).rolling(1440).sum()
rolling_var = np.maximum(0.0, (rolling_tp2_vol / (rolling_vol + 1e-9)).bfill().values - (rolling_24h_vwap ** 2))
rolling_std = np.sqrt(rolling_var)

# Dynamic Sigma Bands
vwap_band_10 = rolling_24h_vwap + 1.0 * rolling_std
vwap_band_15 = rolling_24h_vwap + 1.5 * rolling_std
vwap_band_20 = rolling_24h_vwap + 2.0 * rolling_std

# Precompute 4H Cycle Anchored VWAP
df['tp_vol'] = tp_vol
df['cycle_4h'] = (df['dt_4h'] != df['dt_4h'].shift(1)).cumsum()
cum_tp_vol_4h = df.groupby('cycle_4h')['tp_vol'].cumsum().values
cum_vol_4h = df.groupby('cycle_4h')['volume'].cumsum().values
vwap_4h_anchor_arr = cum_tp_vol_4h / (cum_vol_4h + 1e-9)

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
    # Daily ATR Circuit Breaker: Daily ATR <= 1.25x 30MA
    if 'daily_atr_pass' in b_1d and not b_1d['daily_atr_pass']:
        continue

    cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
    idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
    if idx_4h < 0: continue
    b_4h = h4_dict[h4_keys[idx_4h]]
    # Incorporating 4H EMA20 Slope <= -0.03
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

def simulate_vwap_deviations(
    vwap_deviation_mode='base_below_vwap',  # 'base_below_vwap', 'upper_band_10', 'upper_band_15', 'upper_band_20', 'pinch_band_10', 'pinch_band_15'
    use_obv_filter=True,
    volume_ratio_min=1.5,
    leverage=3.0,
    risk_pct=0.035,
    ratchet_trigger_r=1.5,
    ratchet_lock_r=0.75,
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

            # Dynamic BE at +1.0R with +0.05R positive buffer
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Dynamic Ratchet: At +1.5R, lock in +0.75R profit
            if not position['ratchet_locked']:
                if cur_l <= position['entry'] - ratchet_trigger_r * position['sl_dist']:
                    position['ratchet_locked'] = True
                    position['sl'] = position['entry'] - ratchet_lock_r * position['sl_dist']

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

            # Stagnation Exit
            elif mins_in >= stagnation_bars:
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
            if np.isnan(vol_ratio) or vol_ratio < volume_ratio_min:
                continue

            # 1. VWAP Band Deviation Logic
            r_vwap = rolling_24h_vwap[t]
            if vwap_deviation_mode == 'base_below_vwap':
                # Price below Rolling 24h VWAP
                if cur_c > r_vwap * 1.001:
                    continue
            elif vwap_deviation_mode == 'upper_band_10':
                # High reached +1.0 sigma upper band (counter-trend exhaustion) and closed back below
                if cur_h < vwap_band_10[t] or cur_c > vwap_band_10[t]:
                    continue
            elif vwap_deviation_mode == 'upper_band_15':
                # High reached +1.5 sigma upper band
                if cur_h < vwap_band_15[t] or cur_c > vwap_band_15[t]:
                    continue
            elif vwap_deviation_mode == 'upper_band_20':
                # High reached +2.0 sigma extreme exhaustion
                if cur_h < vwap_band_20[t] or cur_c > vwap_band_20[t]:
                    continue
            elif vwap_deviation_mode == 'pinch_band_10':
                # Entry strictly between VWAP and +1.0 sigma (Premium Short Zone)
                if cur_c < r_vwap or cur_c > vwap_band_10[t]:
                    continue
            elif vwap_deviation_mode == 'pinch_band_15':
                # Entry strictly between VWAP and +1.5 sigma
                if cur_c < r_vwap or cur_c > vwap_band_15[t]:
                    continue

            # 2. 15m Bollinger %b Window [0.40, 0.95]
            pct_b = bb_pct_b_arr[t]
            if pct_b < 0.40 or pct_b > 0.95:
                continue

            # 3. 15m BandWidth Expansion Cap <= 1.3x
            if bb_width_ratio_arr[t] > 1.3:
                continue

            # 4. 15m CMF <= 0.05
            if cmf_15m_arr[t] > 0.05:
                continue

            # 5. 15m OBV < OBV EMA20
            if use_obv_filter and not obv_pass_arr[t]:
                continue

            # 6. 5m Stoch (9,3) Confluence
            if not stoch_bear_cross_arr[t]:
                continue

            # 7. 5m Dual-Frequency VW-MACD Slope Confluence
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
                if sl_dist < 0.20 or sl_dist > 2.00:
                    continue

                tp1_ratio = 0.20 if atr_val >= 0.80 else (0.60 if atr_val <= 0.50 else 0.40)
                risk_dollars = equity * risk_pct
                position_size = min(risk_dollars / sl_dist, (equity * leverage) / entry_price)

                position = {
                    'entry_bar': t,
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': round(entry_price - 2.0 * sl_dist, 2),
                    'tp2': round(entry_price - 3.5 * sl_dist, 2),
                    'tp1_ratio': tp1_ratio,
                    'init_size': position_size,
                    'curr_size': position_size,
                    'tp1_hit': False,
                    'be_active': False,
                    'ratchet_locked': False,
                    'pnl': 0.0,
                }

    if len(trades) == 0: return None
    pnls = [tr['pnl'] for tr in trades]
    wins = [p for p in pnls if p > 0]
    losses = [abs(p) for p in pnls if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    eq_curve = [starting_balance]
    for p in pnls: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0

    return {
        'trades': len(trades),
        'win_rate': round((len(wins) / len(trades)) * 100.0, 2),
        'net_pnl': round(sum(pnls), 2),
        'return_pct': round((sum(pnls) / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2)
    }

print("\n[SPRINT 11 MATRIX] Testing Dynamic VWAP Standard Deviation Envelopes...")
deviation_modes = [
    ('Baseline (Price <= Rolling 24h VWAP)', 'base_below_vwap'),
    ('Pinch Premium Zone (VWAP to +1.0 Sigma)', 'pinch_band_10'),
    ('Pinch Premium Zone (VWAP to +1.5 Sigma)', 'pinch_band_15'),
    ('Upper Envelope Exhaustion (+1.0 Sigma Rejection)', 'upper_band_10'),
    ('Upper Envelope Exhaustion (+1.5 Sigma Rejection)', 'upper_band_15'),
    ('Upper Envelope Exhaustion (+2.0 Sigma Extreme)', 'upper_band_20'),
]

sprint11_results = []
for label, mode in deviation_modes:
    res = simulate_vwap_deviations(vwap_deviation_mode=mode)
    if res:
        rec = {'mode_label': label, 'mode': mode, **res}
        sprint11_results.append(rec)
        print(f"{label:50} -> Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} | PF: {res['pf']:.3f} | DD: {res['max_dd']:5.2f}%")

out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_DEVIATIONS_1YEAR_RESULTS.json'
with open(out_file, 'w') as f:
    json.dump(sprint11_results, f, indent=2)

print(f"\n[DONE] Sprint 11 VWAP deviations written to {out_file}")
