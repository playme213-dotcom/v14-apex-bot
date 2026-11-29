import os
import sys
import time
import json
import bisect
import pandas as pd
import numpy as np

print("[VOLUME-SPECIALIST] Starting SPRINT 21: 15m Volume-Weighted Average Spread (VWAS) Audit...")
print("Evaluating 15m VWAS (liquidity thinness vs expansion) during breakdown of 15m VWAP across 524,161 1m bars...")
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

# 15m Feature Engineering: Spread, VWAS, 15m VWAP, OBV
df['bar_range_1m'] = df['high'] - df['low']
df['range_x_vol'] = df['bar_range_1m'] * df['volume']
df['tp_x_vol'] = ((df['high'] + df['low'] + df['close']) / 3.0) * df['volume']

df_15m_all = df.groupby('dt_15m').agg({
    'open': 'first',
    'high': 'max',
    'low': 'min',
    'close': 'last',
    'volume': 'sum',
    'range_x_vol': 'sum',
    'tp_x_vol': 'sum'
}).dropna()

# 15m VWAS = sum(1m_range * 1m_vol) / sum(1m_vol)
df_15m_all['vwas'] = df_15m_all['range_x_vol'] / (df_15m_all['volume'] + 1e-9)
df_15m_all['vwas_bps'] = (df_15m_all['vwas'] / df_15m_all['close']) * 10000.0
df_15m_all['vwas_ma20'] = df_15m_all['vwas'].rolling(20).mean()
df_15m_all['vwas_ratio'] = df_15m_all['vwas'] / (df_15m_all['vwas_ma20'] + 1e-9)
df_15m_all['vwas_contracting'] = df_15m_all['vwas'] < df_15m_all['vwas_ma20']
df_15m_all['vwas_expanding'] = df_15m_all['vwas'] >= df_15m_all['vwas_ma20']

# 15m Rolling 20-period VWAP
df_15m_all['rolling_tp_vol_20'] = df_15m_all['tp_x_vol'].rolling(20).sum()
df_15m_all['rolling_vol_20'] = df_15m_all['volume'].rolling(20).sum()
df_15m_all['vwap_15m'] = df_15m_all['rolling_tp_vol_20'] / (df_15m_all['rolling_vol_20'] + 1e-9)
df_15m_all['price_below_vwap_15m'] = df_15m_all['close'] < df_15m_all['vwap_15m']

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
vol_ratios = df['vol_ratio'].values

print("[PRECOMPUTE] Precomputing candidate flags across 524,161 1m candles...")
htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
bb_pct_b_arr = np.full(n, 0.50, dtype=np.float64)
cmf_15m_arr = np.full(n, 0.0, dtype=np.float64)
obv_below_ema_arr = np.zeros(n, dtype=bool)
obv_raw_slope_neg_arr = np.zeros(n, dtype=bool)

# VWAS arrays
vwas_contracting_arr = np.zeros(n, dtype=bool)
vwas_expanding_arr = np.zeros(n, dtype=bool)
vwas_ratio_thin_arr = np.zeros(n, dtype=bool)
vwas_ratio_wide_arr = np.zeros(n, dtype=bool)
price_below_vwap15_arr = np.zeros(n, dtype=bool)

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
        vwas_expanding_arr[t] = bool(b_15m['vwas_expanding'])
        vwas_ratio_thin_arr[t] = bool(b_15m['vwas_ratio'] < 0.8)
        vwas_ratio_wide_arr[t] = bool(b_15m['vwas_ratio'] > 1.2)
        price_below_vwap15_arr[t] = bool(b_15m['price_below_vwap_15m'])

    cur_5m = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        stoch_bear_cross_arr[t] = bool(b_5m['stoch_bear_cross'])
        dual_vw_macd_arr[t] = (b_5m['vw_slope_std_12_26'] <= 0) and (b_5m['vw_slope_fast_8_17'] <= 0)

print("[PRECOMPUTE] Done. Running backtests across VWAS configurations...")

configs = [
    {"name": "0_Baseline_PR019", "desc": "15m OBV < EMA20 Baseline (PR-019)", "mode": "baseline"},
    {"name": "1_PR104_Apex", "desc": "PR-019 + Raw 15m OBV Slope <= 0 (PR-104)", "mode": "pr104"},
    {"name": "2_VWAS_Contracting", "desc": "PR-019 + 15m VWAS Contracting (< MA20: Thin Liquidity)", "mode": "vwas_contracting"},
    {"name": "3_VWAS_Expanding", "desc": "PR-019 + 15m VWAS Expanding (>= MA20: Wide Volatility)", "mode": "vwas_expanding"},
    {"name": "4_VWAS_Ratio_Thin", "desc": "PR-019 + VWAS Ratio < 0.8x (Extreme Liquidity Thinness)", "mode": "vwas_ratio_thin"},
    {"name": "5_VWAS_Ratio_Wide", "desc": "PR-019 + VWAS Ratio > 1.2x (Severe Spread Expansion)", "mode": "vwas_ratio_wide"},
    {"name": "6_Price_Below_15mVWAP", "desc": "PR-019 + Price < 15m VWAP Breakdown", "mode": "vwap15_break"},
    {"name": "7_VWAP15_Break_VWAS_Contracting", "desc": "Price < 15m VWAP + VWAS Contracting (Thin Liquidity Break)", "mode": "vwap15_vwas_contracting"},
    {"name": "8_VWAP15_Break_VWAS_Expanding", "desc": "Price < 15m VWAP + VWAS Expanding (Volatile Spread Break)", "mode": "vwap15_vwas_expanding"},
    {"name": "9_PR104_VWAS_Contracting", "desc": "PR-104 (OBV Slope <=0) + VWAS Contracting", "mode": "pr104_vwas_contracting"},
    {"name": "10_PR104_VWAS_Expanding", "desc": "PR-104 (OBV Slope <=0) + VWAS Expanding", "mode": "pr104_vwas_expanding"}
]

all_results = {}

for cfg in configs:
    mode = cfg['mode']
    name = cfg['name']
    
    capital = 10000.0
    peak_capital = capital
    max_dd = 0.0
    
    trades = []
    in_trade = False
    entry_idx = 0
    entry_price = 0.0
    sl_price = 0.0
    pt_price = 0.0
    be_price = 0.0
    be_triggered = False
    unit_risk = 0.0
    
    for i in range(15000, n - 180):
        if in_trade:
            bars_held = i - entry_idx
            curr_high = highs[i]
            curr_low = lows[i]
            curr_close = closes[i]
            
            # Check BE trigger (+1.0R reached)
            if not be_triggered and curr_low <= (entry_price - unit_risk * 1.0):
                be_triggered = True
                sl_price = be_price
                
            # Check SL exit
            if curr_high >= sl_price:
                exit_price = sl_price
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - 0.0007 # 7 bps friction
                pnl = capital * net_pct * 3.0
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (capital - peak_capital) / peak_capital
                max_dd = min(max_dd, dd)
                trades.append({
                    'result': 'BE_SL' if be_triggered else 'SL',
                    'pct_return': net_pct,
                    'pnl': pnl,
                    'bars': bars_held
                })
                in_trade = False
                continue
                
            # Check PT exit
            if curr_low <= pt_price:
                exit_price = pt_price
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - 0.0007
                pnl = capital * net_pct * 3.0
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (capital - peak_capital) / peak_capital
                max_dd = min(max_dd, dd)
                trades.append({
                    'result': 'PT',
                    'pct_return': net_pct,
                    'pnl': pnl,
                    'bars': bars_held
                })
                in_trade = False
                continue
                
            # Time exit
            if bars_held >= 180:
                exit_price = curr_close
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - 0.0007
                pnl = capital * net_pct * 3.0
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (capital - peak_capital) / peak_capital
                max_dd = min(max_dd, dd)
                trades.append({
                    'result': 'TIME',
                    'pct_return': net_pct,
                    'pnl': pnl,
                    'bars': bars_held
                })
                in_trade = False
                continue
        else:
            # 1. Base Strategy Filters
            if not htf_pass[i]:
                continue
            if closes[i] >= opens[i]:
                continue
            if vol_ratios[i] < 1.5:
                continue
            if bb_pct_b_arr[i] > 0.80 or cmf_15m_arr[i] > 0.05:
                continue
            if not obv_below_ema_arr[i]:
                continue
            if not stoch_bear_cross_arr[i] or not dual_vw_macd_arr[i]:
                continue
            if closes[i] > rolling_24h_vwap_arr[i] * 1.001:
                continue
                
            # 2. SPRINT 21 Mode Checks
            if mode == 'baseline':
                pass
            elif mode == 'pr104':
                if not obv_raw_slope_neg_arr[i]:
                    continue
            elif mode == 'vwas_contracting':
                if not vwas_contracting_arr[i]:
                    continue
            elif mode == 'vwas_expanding':
                if not vwas_expanding_arr[i]:
                    continue
            elif mode == 'vwas_ratio_thin':
                if not vwas_ratio_thin_arr[i]:
                    continue
            elif mode == 'vwas_ratio_wide':
                if not vwas_ratio_wide_arr[i]:
                    continue
            elif mode == 'vwap15_break':
                if not price_below_vwap15_arr[i]:
                    continue
            elif mode == 'vwap15_vwas_contracting':
                if not (price_below_vwap15_arr[i] and vwas_contracting_arr[i]):
                    continue
            elif mode == 'vwap15_vwas_expanding':
                if not (price_below_vwap15_arr[i] and vwas_expanding_arr[i]):
                    continue
            elif mode == 'pr104_vwas_contracting':
                if not (obv_raw_slope_neg_arr[i] and vwas_contracting_arr[i]):
                    continue
            elif mode == 'pr104_vwas_expanding':
                if not (obv_raw_slope_neg_arr[i] and vwas_expanding_arr[i]):
                    continue

            # Enter
            entry_idx = i
            entry_price = closes[i]
            atr_sl = atr_1h_arr[i] * 1.5
            risk = max(atr_sl, entry_price * 0.008)
            sl_price = entry_price + risk
            pt_price = entry_price - (risk * 2.0)
            be_price = entry_price - (risk * 0.05)
            be_triggered = False
            unit_risk = risk
            in_trade = True

    n_t = len(trades)
    if n_t == 0:
        res = {
            'name': name, 'desc': cfg['desc'], 'trades': 0, 'win_rate': 0.0,
            'pf': 0.0, 'net_pnl': 0.0, 'max_dd_3x': 0.0, 'max_dd_1x': 0.0
        }
    else:
        wins = [t for t in trades if t['pnl'] > 0]
        losses = [t for t in trades if t['pnl'] <= 0]
        gross_win = sum([t['pnl'] for t in wins])
        gross_loss = abs(sum([t['pnl'] for t in losses]))
        pf = (gross_win / gross_loss) if gross_loss > 0 else 999.0
        wr = (len(wins) / n_t) * 100.0
        net_pnl = capital - 10000.0
        
        res = {
            'name': name,
            'desc': cfg['desc'],
            'trades': n_t,
            'win_rate': round(wr, 2),
            'pf': round(pf, 3),
            'net_pnl': round(net_pnl, 2),
            'max_dd_3x': round(max_dd * 100.0, 2),
            'max_dd_1x': round((max_dd / 3.0) * 100.0, 2),
            'pt_count': len([t for t in trades if t['result'] == 'PT']),
            'be_sl_count': len([t for t in trades if t['result'] == 'BE_SL']),
            'sl_count': len([t for t in trades if t['result'] == 'SL']),
            'time_count': len([t for t in trades if t['result'] == 'TIME'])
        }
        
    all_results[name] = res
    print(f"[{name:<32}] Trades: {res['trades']:<3} | WR: {res['win_rate']:<5}% | PF: {res['pf']:<6} | MaxDD 3x: {res['max_dd_3x']:<6}% | Net PnL: +${res['net_pnl']:<8}")

out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAS_RESULTS.json'
with open(out_path, 'w') as f:
    json.dump(all_results, f, indent=2)

print(f"\n[DONE] Full VWAS Audit saved to {out_path}")
