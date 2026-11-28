import json
import bisect
import time
import os
import pandas as pd
import numpy as np

CSV_DATA_PATH = '/home/local-ai/Desktop/vultr/testresult/SOL_USDT_1m_1year.csv'
OUT_REPORT = '/home/local-ai/Desktop/vultr/testresult/SWARM_VOLUME_FLOW_RESULTS.json'
OUT_MD = '/home/local-ai/Desktop/vultr/testresult/SWARM_VOLUME_FLOW_REPORT.md'

print(f"[INIT] Loading 524,161 1m bars from {CSV_DATA_PATH}...")
t0 = time.time()
df = pd.read_csv(CSV_DATA_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
n_bars = len(df)
print(f"[DATA] Loaded {n_bars:,} bars in {time.time()-t0:.2f}s")

# Higher Timeframes
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

# 1D HTF
df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
df_1d_all['vol_ma20'] = df_1d_all['volume'].rolling(20).mean()
df_1d_all['rvol'] = df_1d_all['volume'] / (df_1d_all['vol_ma20'] + 1e-9)

# 4H HTF
df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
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

# 1H HTF
df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()
delta_1h = df_1h_all['close'].diff()
gain_1h = (delta_1h.where(delta_1h > 0, 0)).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h_all['rsi'] = 100 - (100 / (1 + rs_1h))
tr1_1h = df_1h_all['high'] - df_1h_all['low']
tr2_1h = (df_1h_all['high'] - df_1h_all['close'].shift(1)).abs()
tr3_1h = (df_1h_all['low'] - df_1h_all['close'].shift(1)).abs()
tr_1h = pd.concat([tr1_1h, tr2_1h, tr3_1h], axis=1).max(axis=1)
atr14_1h = tr_1h.rolling(14).mean()
up_move_1h = df_1h_all['high'] - df_1h_all['high'].shift(1)
down_move_1h = df_1h_all['low'].shift(1) - df_1h_all['low']
plus_dm_1h = np.where((up_move_1h > down_move_1h) & (up_move_1h > 0), up_move_1h, 0.0)
minus_dm_1h = np.where((down_move_1h > up_move_1h) & (down_move_1h > 0), down_move_1h, 0.0)
plus_di_1h = 100 * (pd.Series(plus_dm_1h, index=df_1h_all.index).rolling(14).mean() / atr14_1h)
minus_di_1h = 100 * (pd.Series(minus_dm_1h, index=df_1h_all.index).rolling(14).mean() / atr14_1h)
dx_1h = 100 * ((plus_di_1h - minus_di_1h).abs() / (plus_di_1h + minus_di_1h + 1e-9))
df_1h_all['adx'] = dx_1h.rolling(14).mean()

# 15m Indicators: CVD, MFI, CMF, VWAS, OBV
hl_1m = df['high'] - df['low'] + 1e-9
df['buy_vol_1m'] = df['volume'] * np.clip((df['close'] - df['low']) / hl_1m, 0.05, 0.95)
df['sell_vol_1m'] = df['volume'] - df['buy_vol_1m']
df['net_delta_1m'] = df['buy_vol_1m'] - df['sell_vol_1m']
df['range_x_vol'] = (df['high'] - df['low']) * df['volume']
df['tp_x_vol'] = ((df['high'] + df['low'] + df['close']) / 3.0) * df['volume']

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

# 1. Cumulative Volume Delta (CVD) Acceleration & Absorption
df_15m_all['delta'] = df_15m_all['net_delta_1m']
df_15m_all['cvd'] = df_15m_all['delta'].cumsum()
df_15m_all['cvd_accel'] = df_15m_all['delta'] - 2.0 * df_15m_all['delta'].shift(1) + df_15m_all['delta'].shift(2)
df_15m_all['vol_ma20'] = df_15m_all['volume'].rolling(20).mean()
df_15m_all['norm_cvd_accel'] = df_15m_all['cvd_accel'] / (df_15m_all['vol_ma20'] + 1e-9)
df_15m_all['cvd_accel_neg'] = (df_15m_all['cvd_accel'] <= 0.0) & (df_15m_all['delta'] <= 0.0)
# CVD Absorption: High volume sell delta absorbed or acceleration turning sharply negative
df_15m_all['cvd_absorption'] = (df_15m_all['cvd_accel'] <= 0.0) & (df_15m_all['delta'] <= 0.0) & (df_15m_all['volume'] > df_15m_all['vol_ma20'])

# 2. Money Flow Index (MFI 14)
tp_15m = (df_15m_all['high'] + df_15m_all['low'] + df_15m_all['close']) / 3.0
raw_mf_15m = tp_15m * df_15m_all['volume']
tp_diff_15m = tp_15m.diff()
pos_flow_15m = raw_mf_15m.where(tp_diff_15m > 0, 0.0)
neg_flow_15m = raw_mf_15m.where(tp_diff_15m < 0, 0.0)
pos_mf_15m = pos_flow_15m.rolling(14).sum()
neg_mf_15m = neg_flow_15m.rolling(14).sum()
df_15m_all['mfi'] = 100.0 - (100.0 / (1.0 + (pos_mf_15m / (neg_mf_15m + 1e-9))))

# 3. Chaikin Money Flow (CMF 20)
hl_15m = df_15m_all['high'] - df_15m_all['low']
mfm_15m = np.where(hl_15m > 0, ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (hl_15m + 1e-9), 0.0)
mfv_15m = mfm_15m * df_15m_all['volume']
df_15m_all['cmf_20'] = mfv_15m.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

# 4. VWAS Spread (Volume-Weighted Average Spread)
df_15m_all['vwas'] = df_15m_all['range_x_vol'] / (df_15m_all['volume'] + 1e-9)
df_15m_all['vwas_ma20'] = df_15m_all['vwas'].rolling(20).mean()
df_15m_all['vwas_contracting'] = df_15m_all['vwas'] < df_15m_all['vwas_ma20']

# 5. On-Balance Volume (OBV) & EMA20
obv_change = df_15m_all['close'].diff()
obv_direction = np.where(obv_change > 0, 1.0, np.where(obv_change < 0, -1.0, 0.0))
df_15m_all['obv'] = (obv_direction * df_15m_all['volume']).cumsum()
df_15m_all['obv_ema20'] = df_15m_all['obv'].ewm(span=20, adjust=False).mean()
df_15m_all['obv_below_ema'] = df_15m_all['obv'] < df_15m_all['obv_ema20']
df_15m_all['obv_slope_neg'] = (df_15m_all['obv'] - df_15m_all['obv'].shift(1)) <= 0

# 15m Bollinger %b
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_low']) / (df_15m_all['bb_up'] - df_15m_all['bb_low'] + 1e-9)

# 5m HTF Indicators
df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m_all['low'].rolling(9).min()
high9 = df_5m_all['high'].rolling(9).max()
stoch_k_raw = 100.0 * (df_5m_all['close'] - low9) / (high9 - low9 + 1e-9)
df_5m_all['stoch_k'] = stoch_k_raw.rolling(3).mean()
df_5m_all['stoch_d'] = df_5m_all['stoch_k'].rolling(3).mean()
df_5m_all['stoch_bear_cross'] = df_5m_all['stoch_k'] <= df_5m_all['stoch_d']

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

# 1m Rolling VWAP and Volume MA
df['vol_ma20'] = df['volume'].rolling(20).mean()
df['vol_ratio'] = df['volume'] / (df['vol_ma20'] + 1e-9)

tp_vol = df['tp_x_vol']
rolling_tp_vol = tp_vol.rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
rolling_24h_vwap = rolling_tp_vol / (rolling_vol + 1e-9)
rolling_24h_vwap_arr = rolling_24h_vwap.bfill().values

# Dictionaries for O(log N) lookup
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

print("[PRECOMPUTE] Calculating macro pass and indicator arrays...")
htf_pass = np.zeros(n_bars, dtype=bool)
atr_1h_arr = np.full(n_bars, 0.50, dtype=np.float64)

# 15m arrays
cvd_accel_neg_arr = np.zeros(n_bars, dtype=bool)
cvd_absorption_arr = np.zeros(n_bars, dtype=bool)
mfi_arr = np.full(n_bars, 50.0, dtype=np.float64)
cmf_arr = np.full(n_bars, 0.0, dtype=np.float64)
vwas_contracting_arr = np.zeros(n_bars, dtype=bool)
obv_below_ema_arr = np.zeros(n_bars, dtype=bool)
obv_slope_neg_arr = np.zeros(n_bars, dtype=bool)
bb_pct_b_arr = np.full(n_bars, 0.50, dtype=np.float64)

# 5m arrays
stoch_bear_cross_arr = np.zeros(n_bars, dtype=bool)
dual_vw_macd_arr = np.zeros(n_bars, dtype=bool)

for t in range(15000, n_bars):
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
        cvd_accel_neg_arr[t] = bool(b_15m['cvd_accel_neg'])
        cvd_absorption_arr[t] = bool(b_15m['cvd_absorption'])
        if not np.isnan(b_15m['mfi']):
            mfi_arr[t] = b_15m['mfi']
        if not np.isnan(b_15m['cmf_20']):
            cmf_arr[t] = b_15m['cmf_20']
        vwas_contracting_arr[t] = bool(b_15m['vwas_contracting'])
        obv_below_ema_arr[t] = bool(b_15m['obv_below_ema'])
        obv_slope_neg_arr[t] = bool(b_15m['obv_slope_neg'])
        if not np.isnan(b_15m['bb_pct_b']):
            bb_pct_b_arr[t] = b_15m['bb_pct_b']

    cur_5m = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        stoch_bear_cross_arr[t] = bool(b_5m['stoch_bear_cross'])
        dual_vw_macd_arr[t] = (b_5m['vw_slope_std_12_26'] <= 0) and (b_5m['vw_slope_fast_8_17'] <= 0)

print("[PRECOMPUTE] Arrays constructed.")

def run_simulation(strategy_name, strategy_type, leverage=3.0, risk_pct=0.035, tp1_r=2.0, tp2_r=3.5, be_offset_r=0.05, trail_trigger_r=2.5, trail_lock_r=1.0, cooldown=90, stagnation_bars=180):
    starting_balance = 10000.0
    equity = starting_balance
    peak_equity = starting_balance
    max_dd_pct = 0.0
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n_bars):
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        # Manage active trade
        if position is not None:
            mins_in = t - position['entry_bar']

            # Dynamic BE at +1.0R
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # Dynamic Profit Lock: Trail runner to +1.0R once +2.5R reached
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                equity += position['pnl']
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
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_dd_pct: max_dd_pct = dd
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
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100.0
                if dd > max_dd_pct: max_dd_pct = dd
                continue

        # Check entries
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

            # Volume ratio check (1m >= 1.5x)
            v_rat = vol_ratios[t]
            if np.isnan(v_rat) or v_rat < 1.5:
                continue

            # 5m Stoch cross
            if not stoch_bear_cross_arr[t]:
                continue

            # Strategy-specific condition logic:
            if strategy_type == 'CVD_ABSORPTION':
                # Cumulative Volume Delta (CVD) Absorption
                if not cvd_accel_neg_arr[t]:
                    continue
                if cmf_arr[t] > 0.05:
                    continue

            elif strategy_type == 'MFI_EXHAUSTION':
                # Money Flow Index (MFI) Overbought Exhaustion (MFI >= 65 entering short)
                if mfi_arr[t] < 65.0:
                    continue
                if not dual_vw_macd_arr[t]:
                    continue

            elif strategy_type == 'CMF_OUTFLOW':
                # Chaikin Money Flow (CMF) Institutional Outflow Cap (CMF <= 0.08 with %b band)
                if cmf_arr[t] > 0.08:
                    continue
                if bb_pct_b_arr[t] < 0.40 or bb_pct_b_arr[t] > 0.95:
                    continue
                if not dual_vw_macd_arr[t]:
                    continue

            elif strategy_type == 'VWAS_SPREAD':
                # VWAS Spread Contraction & Liquidity Thinness (VWAS < 20MA)
                if not vwas_contracting_arr[t]:
                    continue
                if not obv_below_ema_arr[t]:
                    continue
                if cmf_arr[t] > 0.05:
                    continue

            elif strategy_type == 'OBV_DISTRIBUTION':
                # On-Balance Volume (OBV) Institutional Distribution (OBV < EMA20 & falling slope)
                if not obv_below_ema_arr[t] or not obv_slope_neg_arr[t]:
                    continue
                if cmf_arr[t] > 0.05:
                    continue
                if not dual_vw_macd_arr[t]:
                    continue

            elif strategy_type == 'APEX_VOLUME_CONFLUENCE':
                # Grand Confluence: CVD accel negative + VWAS contracting + CMF <= 0.05
                if not cvd_accel_neg_arr[t]:
                    continue
                if not vwas_contracting_arr[t]:
                    continue
                if cmf_arr[t] > 0.05:
                    continue

            # Valid Entry Signal
            atr_1h = atr_1h_arr[t]
            entry_price = cur_c
            sl_price = round(entry_price + (1.5 * atr_1h), 2)
            sl_dist = sl_price - entry_price
            if sl_dist <= 0.05:
                continue

            dollar_risk = equity * risk_pct
            init_size = (dollar_risk / sl_dist) * leverage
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
                'pnl': 0.0,
                'reason': 'OPEN'
            }

    wins = [tr for tr in trades if tr['pnl'] > 0]
    losses = [tr for tr in trades if tr['pnl'] <= 0]
    total_trades = len(trades)
    win_rate = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0
    net_pnl = equity - starting_balance
    return_pct = (net_pnl / starting_balance) * 100.0
    gross_profit = sum(tr['pnl'] for tr in wins) if wins else 0.0
    gross_loss = abs(sum(tr['pnl'] for tr in losses)) if losses else 1e-9
    pf = gross_profit / gross_loss if gross_loss > 0 else 999.0
    calmar = (return_pct / max_dd_pct) if max_dd_pct > 0 else 99.0

    return {
        'strategy_name': strategy_name,
        'strategy_type': strategy_type,
        'trades': total_trades,
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(return_pct, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown': round(-max_dd_pct, 2),
        'calmar_ratio': round(calmar, 2),
        'leverage': leverage
    }

STRATEGIES = [
    ("Cumulative Volume Delta (CVD) Absorption", "CVD_ABSORPTION"),
    ("Money Flow Index (MFI) Overbought Exhaustion", "MFI_EXHAUSTION"),
    ("Chaikin Money Flow (CMF) Institutional Outflow", "CMF_OUTFLOW"),
    ("VWAS Spread Contraction & Liquidity Thinness", "VWAS_SPREAD"),
    ("On-Balance Volume (OBV) Institutional Distribution", "OBV_DISTRIBUTION"),
    ("Apex Volume Flow Grand Confluence", "APEX_VOLUME_CONFLUENCE")
]

all_results = []
print(f"\n[EXEC] Running 1-Year Backtest for {len(STRATEGIES)} Volume Flow Strategies...")

for name, stype in STRATEGIES:
    for lev in [1.0, 3.0]:
        t_start = time.time()
        res = run_simulation(f"{name} ({lev}x)", stype, leverage=lev)
        dur = time.time() - t_start
        all_results.append(res)
        print(f"[{stype:24}] {res['strategy_name'][:50]:50} -> Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | Net PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.1f}%) | PF: {res['profit_factor']:5.3f} | Max DD: {res['max_drawdown']:6.2f}% | ({dur:.1f}s)")

out_payload = {
    'audit_metadata': {
        'timestamp': pd.Timestamp.now().isoformat(),
        'dataset': CSV_DATA_PATH,
        'bars_tested': n_bars,
        'timeframe_span': '1 Year Continuous (524,161 1m bars)',
        'benchmark_target': 'Gate.io SOL/USDT Perpetual'
    },
    'results': all_results
}

with open(OUT_REPORT, 'w') as f:
    json.dump(out_payload, f, indent=2)

print(f"\n[DONE] Successfully saved backtest results to {OUT_REPORT}")
