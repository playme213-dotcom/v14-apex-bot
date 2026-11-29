#!/usr/bin/env python3
"""
Worker 2: Volatility & Liquidity Band Rejection Specialist
Comprehensive 1-Year 1m Benchmark for 4 New Elite Short-Only Strategies.

Strategies:
1. Donchian Channel Upper Liquidity Sweep & Mean Reversion Flush
2. Chaikin Volatility Spike + Order Flow Imbalance (Delta CVD divergence)
3. Bollinger Bandwidth Compression & Downside Expansion Breakout
4. Keltner Upper Band Exhaustion Fade

Dataset: /home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv
Leverage: 5x Isolated Leverage
Fee: 0.05% Taker Fee per side (0.10% round-trip) included in all Net PnL calculations.
"""

import sys, os, time, json
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
OUT_REPORT = '/home/local-ai/v21/STRATEGY_RESULTS/WORKER2_VOLATILITY_LIQUIDITY_REPORT.json'

print(f"[WORKER-2] Loading 1-Year continuous dataset ({CSV_PATH})...")
t0 = time.time()
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
n = len(df)
print(f"[WORKER-2] Loaded {n:,} 1m candles in {time.time()-t0:.2f}s.")

# Timeframe grouping
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

# 1D HTF
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)
s_1d_strict = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0) & (df_1d['rvol'] >= 0.65)).shift(1).fillna(False)

# 4H HTF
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
s_4h_strict = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.01) & ((df_4h['adx'].isna()) | ((df_4h['adx'] >= 18) & (df_4h['minus_di'] > df_4h['plus_di'])))).shift(1).fillna(False)

# 1H HTF
df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
delta_1h = df_1h['close'].diff()
gain_1h = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h['rsi'] = 100 - (100 / (1 + rs_1h))
s_1h_strict = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & ((df_1h['rsi'].isna()) | (df_1h['rsi'] >= 35))).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

# 1m Order flow CVD proxy
hl_1m = df['high'] - df['low'] + 1e-9
df['buy_vol_1m'] = df['volume'] * np.clip((df['close'] - df['low']) / hl_1m, 0.05, 0.95)
df['sell_vol_1m'] = df['volume'] - df['buy_vol_1m']
df['net_delta_1m'] = df['buy_vol_1m'] - df['sell_vol_1m']
df['range_x_vol'] = (df['high'] - df['low']) * df['volume']

# 15m Indicators
df_15m = df.groupby('dt_15m').agg({
    'open':'first','high':'max','low':'min','close':'last','volume':'sum',
    'net_delta_1m':'sum','range_x_vol':'sum'
}).dropna()

# Standard BB & Confluence filters
mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_up'] = mid_15m + 2.0 * std_15m
df_15m['bb_dn'] = mid_15m - 2.0 * std_15m
df_15m['bb_mid'] = mid_15m
df_15m['bb_pct_b'] = (df_15m['close'] - df_15m['bb_dn']) / (df_15m['bb_up'] - df_15m['bb_dn'] + 1e-9)

# Bollinger Bandwidth
df_15m['bb_bandwidth'] = (df_15m['bb_up'] - df_15m['bb_dn']) / (mid_15m + 1e-9)
bw_min20 = df_15m['bb_bandwidth'].rolling(20).min()
df_15m['bb_squeeze'] = df_15m['bb_bandwidth'] <= (bw_min20.shift(1) * 1.15)
df_15m['bb_expanding'] = df_15m['bb_bandwidth'] > df_15m['bb_bandwidth'].shift(1)

# CMF
mfv_15m = (((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)) * df_15m['volume']
df_15m['cmf'] = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

# OBV
c_arr_15m = df_15m['close'].values
v_arr_15m = df_15m['volume'].values
obv_list = [0.0]
for i in range(1, len(c_arr_15m)):
    if c_arr_15m[i] > c_arr_15m[i-1]: obv_list.append(obv_list[-1] + v_arr_15m[i])
    elif c_arr_15m[i] < c_arr_15m[i-1]: obv_list.append(obv_list[-1] - v_arr_15m[i])
    else: obv_list.append(obv_list[-1])
s_obv = pd.Series(obv_list, index=df_15m.index)
df_15m['obv_below_ema'] = s_obv < s_obv.ewm(span=20, adjust=False).mean()
df_15m['obv_falling'] = s_obv <= s_obv.shift(1)

# 1. Donchian Upper & Lower (20 periods on 15m = 5 hours)
df_15m['donchian_high'] = df_15m['high'].rolling(20).max()
df_15m['donchian_low'] = df_15m['low'].rolling(20).min()
df_15m['donchian_mid'] = (df_15m['donchian_high'] + df_15m['donchian_low']) / 2.0

# 2. Chaikin Volatility (10, 10) & Delta CVD Imbalance
hl_15m = df_15m['high'] - df_15m['low']
hl_ema_10 = hl_15m.ewm(span=10, adjust=False).mean()
df_15m['chaikin_vol'] = (hl_ema_10 - hl_ema_10.shift(10)) / (hl_ema_10.shift(10) + 1e-9) * 100.0
df_15m['delta'] = df_15m['net_delta_1m']
df_15m['cvd_accel'] = df_15m['delta'] - 2.0 * df_15m['delta'].shift(1) + df_15m['delta'].shift(2)

# 4. Keltner Channels on 15m
tr_15 = pd.concat([df_15m['high'] - df_15m['low'], (df_15m['high'] - df_15m['close'].shift(1)).abs(), (df_15m['low'] - df_15m['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_15 = tr_15.rolling(14).mean()
df_15m['keltner_mid'] = df_15m['close'].ewm(span=20, adjust=False).mean()
df_15m['keltner_up'] = df_15m['keltner_mid'] + 2.0 * atr_15
df_15m['keltner_dn'] = df_15m['keltner_mid'] - 2.0 * atr_15

delta_15 = df_15m['close'].diff()
g_15 = delta_15.where(delta_15 > 0, 0.0).rolling(14).mean()
l_15 = (-delta_15.where(delta_15 < 0, 0.0)).rolling(14).mean()
df_15m['rsi'] = 100 - (100 / (1 + (g_15 / (l_15 + 1e-9))))

# 5m Confluence Indicators
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m['low'].rolling(9).min()
high9 = df_5m['high'].rolling(9).max()
stoch_k = (100.0 * (df_5m['close'] - low9) / (high9 - low9 + 1e-9)).rolling(3).mean()
stoch_d = stoch_k.rolling(3).mean()
df_5m['stoch_bear_trend'] = stoch_k <= stoch_d

vp_5m = df_5m['close'] * df_5m['volume']
v_5m = df_5m['volume']
vw_12_26 = (vp_5m.ewm(span=12, adjust=False).mean() / (v_5m.ewm(span=12, adjust=False).mean() + 1e-9)) - (vp_5m.ewm(span=26, adjust=False).mean() / (v_5m.ewm(span=26, adjust=False).mean() + 1e-9))
hist_12_26 = vw_12_26 - vw_12_26.ewm(span=9, adjust=False).mean()
vw_8_17 = (vp_5m.ewm(span=8, adjust=False).mean() / (v_5m.ewm(span=8, adjust=False).mean() + 1e-9)) - (vp_5m.ewm(span=17, adjust=False).mean() / (v_5m.ewm(span=17, adjust=False).mean() + 1e-9))
hist_8_17 = vw_8_17 - vw_8_17.ewm(span=9, adjust=False).mean()
df_5m['dual_vw_macd_neg'] = (hist_12_26 - hist_12_26.shift(1) <= 0) & (hist_8_17 - hist_8_17.shift(1) <= 0)

# Shifted masks (Zero Lookahead)
s_15m_bb = ((df_15m['bb_pct_b'] >= 0.40) & (df_15m['bb_pct_b'] <= 0.95)).shift(1).fillna(False)
s_15m_cmf = (df_15m['cmf'] <= 0.05).shift(1).fillna(False)
s_15m_obv = df_15m['obv_below_ema'].shift(1).fillna(False)
s_5m_stoch = df_5m['stoch_bear_trend'].shift(1).fillna(False)
s_5m_macd = df_5m['dual_vw_macd_neg'].shift(1).fillna(False)

# Mappings to 1m
df['pass_1d'] = df['dt_1d'].map(s_1d_strict).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h_strict).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h_strict).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)
df['htf_ok'] = (df['pass_1d'] & df['pass_4h'] & df['pass_1h']).astype(bool)

df['pass_15m_bb'] = df['dt_15m'].map(s_15m_bb).fillna(False).astype(bool)
df['pass_15m_cmf'] = df['dt_15m'].map(s_15m_cmf).fillna(False).astype(bool)
df['pass_15m_obv'] = df['dt_15m'].map(s_15m_obv).fillna(False).astype(bool)
df['pass_5m_stoch'] = df['dt_5m'].map(s_5m_stoch).fillna(False).astype(bool)
df['pass_5m_macd'] = df['dt_5m'].map(s_5m_macd).fillna(False).astype(bool)

# Setup pass matrix
setup_pass = (df['pass_15m_bb'] & df['pass_15m_cmf'] & df['pass_15m_obv'] & df['pass_5m_stoch'] & df['pass_5m_macd']).values

# Strategy Signals (Zero Lookahead)
# 1. Donchian Upper Liquidity Sweep & Mean Reversion Flush:
# Price reached near or swept above the 20-period Donchian High, rejected and closed inside/below
s_donchian_sweep = ((df_15m['high'] >= df_15m['donchian_high'].shift(1) * 0.998) & 
                    (df_15m['close'] < df_15m['donchian_high'].shift(1))).shift(1).fillna(False)

# 2. Chaikin Volatility Spike + Order Flow Imbalance (Delta CVD divergence):
# High volatility spike on 15m (range expansion) with negative CVD acceleration (taker exhaustion)
s_chaikin_cvd = ((df_15m['chaikin_vol'] >= 5.0) & 
                 (df_15m['cvd_accel'] <= 0.0)).shift(1).fillna(False)

# 3. Bollinger Bandwidth Compression & Downside Expansion Breakout:
# Bandwidth was in squeeze and is now expanding downwards below midline
s_bb_squeeze_breakout = (df_15m['bb_squeeze'].shift(1) & 
                         df_15m['bb_expanding'] & 
                         (df_15m['close'] <= df_15m['bb_mid'])).shift(1).fillna(False)

# 4. Keltner Upper Band Exhaustion Fade:
# Price pierced or tested upper Keltner band with RSI > 50 and closed below
s_keltner_fade = ((df_15m['high'] >= df_15m['keltner_up'] * 0.997) & 
                  (df_15m['close'] < df_15m['keltner_up']) & 
                  (df_15m['rsi'] >= 48.0)).shift(1).fillna(False)

df['sig_donchian'] = df['dt_15m'].map(s_donchian_sweep).fillna(False).astype(bool)
df['sig_chaikin'] = df['dt_15m'].map(s_chaikin_cvd).fillna(False).astype(bool)
df['sig_bb_squeeze'] = df['dt_15m'].map(s_bb_squeeze_breakout).fillna(False).astype(bool)
df['sig_keltner'] = df['dt_15m'].map(s_keltner_fade).fillna(False).astype(bool)

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values

vol_ma20_1m = pd.Series(volumes).rolling(20).mean().values
vol_ratios_1m = volumes / (vol_ma20_1m + 1e-9)
rolling_high_60 = pd.Series(highs).rolling(60).max().values
cum_tp_vol = (((pd.Series(highs) + pd.Series(lows) + pd.Series(closes)) / 3.0) * pd.Series(volumes)).rolling(1440).sum().values
cum_vol_1440 = pd.Series(volumes).rolling(1440).sum().values
vwap_24h_arr = cum_tp_vol / (cum_vol_1440 + 1e-9)

htf_mask = df['htf_ok'].values
atr_1h_arr = df['atr_1h'].values

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.1) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.60) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

print(f"[WORKER-2] Signals ready. Setup Pass count: {setup_pass.sum():,}")
print(f"  Donchian Sweep:      {df['sig_donchian'].sum():,}")
print(f"  Chaikin Vol + CVD:   {df['sig_chaikin'].sum():,}")
print(f"  BB Squeeze Breakout: {df['sig_bb_squeeze'].sum():,}")
print(f"  Keltner Fade:        {df['sig_keltner'].sum():,}")

CANDIDATES = {
    'Donchian Liquidity Sweep': {
        'sig': df['sig_donchian'].values,
        'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 0.8, 'time_stop': 180, 'min_vol': 1.30,
        'desc': '15m Donchian Upper Liquidity Sweep & Mean Reversion Flush'
    },
    'Chaikin Vol Spike + CVD Imbalance': {
        'sig': df['sig_chaikin'].values,
        'weight': 40, 'tp1': 1.8, 'tp2': 3.0, 'be': 0.8, 'time_stop': 180, 'min_vol': 1.30,
        'desc': 'Chaikin Volatility Spike with Negative Order Flow CVD Imbalance'
    },
    'BB Bandwidth Compression Breakout': {
        'sig': df['sig_bb_squeeze'].values,
        'weight': 35, 'tp1': 2.2, 'tp2': 3.8, 'be': 1.0, 'time_stop': 240, 'min_vol': 1.30,
        'desc': 'Bollinger Bandwidth Compression followed by Downside Expansion'
    },
    'Keltner Upper Band Exhaustion Fade': {
        'sig': df['sig_keltner'].values,
        'weight': 45, 'tp1': 1.9, 'tp2': 3.2, 'be': 0.8, 'time_stop': 180, 'min_vol': 1.30,
        'desc': 'Keltner Channel Upper Overextension Fade with Overbought RSI'
    }
}

def simulate_strategy_pure(name, cfg, leverage=5.0, risk_pct=0.035, fee_bps=5.0):
    sig_arr = cfg['sig']
    tp1_mult = cfg['tp1']
    tp2_mult = cfg['tp2']
    be_mult = cfg['be']
    time_stop = cfg['time_stop']
    min_vol = cfg['min_vol']
    fee_rate = fee_bps / 10000.0  # 0.05%

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 45
    eq_curve = [starting_balance]

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']
            unrealized_dist = position['entry'] - cur_c

            # Runner protection ratchet: at 1.0R lock +0.25R
            if not position['tp1_hit'] and not position['vol_accel_locked']:
                if unrealized_dist >= 1.0 * position['sl_dist']:
                    position['sl'] = position['entry'] - 0.25 * position['sl_dist']
                    position['vol_accel_locked'] = True

            # Breakeven ratchet
            if not position['be_active'] and cur_l <= position['entry'] - be_mult * position['sl_dist']:
                position['be_active'] = True
                position['sl'] = min(position['sl'], position['entry'] - 0.05 * position['sl_dist'])

            # Volatility runner protection (3.25R -> lock 2.50R)
            if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                position['sl'] = min(position['sl'], position['entry'] - 2.50 * position['sl_dist'])

            # SL hit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                gross_pnl = (position['entry'] - exit_price) * position['curr_size']
                exit_fee = exit_price * position['curr_size'] * fee_rate
                net_pnl = position['accum_pnl'] + gross_pnl - exit_fee
                equity += (gross_pnl - exit_fee)
                trades.append(net_pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial (50% scale out)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                gross_pnl = (position['entry'] - position['tp1']) * close_size
                tp1_fee = position['tp1'] * close_size * fee_rate
                net_pnl = gross_pnl - tp1_fee
                position['accum_pnl'] += net_pnl
                equity += net_pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 runner target
            elif cur_l <= position['tp2']:
                gross_pnl = (position['entry'] - position['tp2']) * position['curr_size']
                tp2_fee = position['tp2'] * position['curr_size'] * fee_rate
                net_pnl = position['accum_pnl'] + gross_pnl - tp2_fee
                equity += (gross_pnl - tp2_fee)
                trades.append(net_pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Time stop exit
            elif mins_in >= time_stop and not position['tp1_hit']:
                gross_pnl = (position['entry'] - cur_c) * position['curr_size']
                ts_fee = cur_c * position['curr_size'] * fee_rate
                net_pnl = position['accum_pnl'] + gross_pnl - ts_fee
                equity += (gross_pnl - ts_fee)
                trades.append(net_pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

        # Check Entry
        if position is None:
            if t - last_exit_idx < cooldown: continue
            if not htf_mask[t]: continue
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
            if cur_c > vwap_24h_arr[t] * 1.001: continue
            if not setup_pass[t]: continue
            if not sig_arr[t]: continue

            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < min_vol: continue
            if not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            # 5x Isolated Leverage Sizing
            risk_dollars = starting_balance * risk_pct
            pos_size = (risk_dollars / sl_dist) * (leverage / 3.0)
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size: pos_size = max_size

            entry_fee = entry_price * pos_size * fee_rate
            equity -= entry_fee

            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_mult * sl_dist, 2),
                'tp2': round(entry_price - tp2_mult * sl_dist, 2),
                'curr_size': pos_size,
                'accum_pnl': -entry_fee,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False
            }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else (999.0 if wins else 0.0)
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0 if trades else 0.0

    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'name': name,
        'desc': cfg['desc'],
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown_pct': round(abs(max_dd), 2),
        'calmar_ratio': round(calmar, 3),
        'avg_trade_pnl': round(np.mean(trades) if trades else 0.0, 2)
    }

print("\n" + "="*85)
print("INDIVIDUAL 1-YEAR BENCHMARK (5x Isolated Leverage, With 0.05% Taker Fees):")
print("="*85)

individual_results = []
for s_name, s_cfg in CANDIDATES.items():
    res = simulate_strategy_pure(s_name, s_cfg, leverage=5.0, risk_pct=0.035, fee_bps=5.0)
    individual_results.append(res)
    print(f"[{res['name']:36}] Trades: {res['trades']:2} ({res['trades_per_month']:3.1f}/mo) | WR: {res['win_rate']:5.2f}% | PnL: ${res['net_pnl']:+8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['profit_factor']:5.3f} | MDD: {res['max_drawdown_pct']:5.2f}% | Calmar: {res['calmar_ratio']:5.2f}")
