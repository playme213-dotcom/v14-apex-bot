import sys
import os
import time
import json
import numpy as np
import pandas as pd
import scipy.signal as signal

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
print(f"Loading {CSV_PATH}...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')

n = len(df)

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

# 15m Indicators for confluence
df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_pct_b'] = (df_15m['close'] - (mid_15m - 2*std_15m)) / (4*std_15m + 1e-9)
mfv_15m = (((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)) * df_15m['volume']
df_15m['cmf'] = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)
s_15m_bb = ((df_15m['bb_pct_b'] >= 0.35) & (df_15m['bb_pct_b'] <= 0.95)).shift(1).fillna(False)
s_15m_cmf = (df_15m['cmf'] <= 0.08).shift(1).fillna(False)
df['pass_15m_bb'] = df['dt_15m'].map(s_15m_bb).fillna(False).astype(bool)
df['pass_15m_cmf'] = df['dt_15m'].map(s_15m_cmf).fillna(False).astype(bool)
confluence_15m = (df['pass_15m_bb'] & df['pass_15m_cmf']).values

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
atr_1m_14 = tr_1m.rolling(14).mean().bfill().fillna(0.50).values

# 1. EHLERS INSTANTANEOUS TRENDLINE + KALMAN FILTER
alpha_itrend = 0.07
b_it = np.array([alpha_itrend - alpha_itrend**2 / 4.0, 0.5 * alpha_itrend**2, -(alpha_itrend - 0.75 * alpha_itrend**2)])
a_it = np.array([1.0, -2.0 * (1.0 - alpha_itrend), (1.0 - alpha_itrend)**2])
zi = signal.lfilter_zi(b_it, a_it) * closes[0]
itrend, _ = signal.lfilter(b_it, a_it, closes, zi=zi)
itrend_trigger = 2.0 * itrend - np.roll(itrend, 2)

x_kalman = np.zeros(n)
p_kalman = np.zeros(n)
x_kalman[0] = closes[0]
p_kalman[0] = 1.0
q_kalman = 1e-4
r_kalman = np.nan_to_num(np.maximum((atr_1m_14 / (closes + 1e-9))**2 * 500.0, 1e-4), nan=0.01)

for i in range(1, n):
    p_pred = p_kalman[i-1] + q_kalman
    k_gain = p_pred / (p_pred + r_kalman[i])
    x_kalman[i] = x_kalman[i-1] + k_gain * (closes[i] - x_kalman[i-1])
    p_kalman[i] = (1.0 - k_gain) * p_pred

kalman_velocity = x_kalman - np.roll(x_kalman, 1)

# Ehlers-Kalman Cross Signal:
# Trigger crosses below ITrend OR price crosses below ITrend with Kalman velocity deceleration
tested_itrend = pd.Series(highs >= itrend * 0.999).rolling(3).max().values.astype(bool)
sig_kalman_itrend = (itrend_trigger < itrend) & (kalman_velocity < 0) & (closes < x_kalman) & tested_itrend & valid_triggers

# 2. MULTI-RESOLUTION WAVELET BREAKDOWN
ema4 = pd.Series(closes).ewm(span=4, adjust=False).mean().values
ema12 = pd.Series(closes).ewm(span=12, adjust=False).mean().values
ema36 = pd.Series(closes).ewm(span=36, adjust=False).mean().values
d1 = closes - ema4
d2 = ema4 - ema12
d3 = ema12 - ema36
d1_std = pd.Series(d1).rolling(20).std().bfill().fillna(0.1).values

# Denoised breakdown:
# D2 crosses below 0 or D2 < 0 while D3 < 0 (multiscale alignment)
# Tested upper band, then breakdown impulse D1 < -0.3*std
tested_upper_ema = pd.Series(highs >= ema12 * 0.999).rolling(3).max().values.astype(bool)
sig_wavelet = (d2 < 0) & (d3 < 0) & (d1 < -0.3 * d1_std) & tested_upper_ema & valid_triggers

# 3. FRACTAL CHAOS BANDS
s_high = pd.Series(highs)
s_low = pd.Series(lows)
f_top_cond = (s_high.shift(2) > s_high.shift(4)) & (s_high.shift(2) > s_high.shift(3)) & (s_high.shift(2) > s_high.shift(1)) & (s_high.shift(2) > s_high)
f_bot_cond = (s_low.shift(2) < s_low.shift(4)) & (s_low.shift(2) < s_low.shift(3)) & (s_low.shift(2) < s_low.shift(1)) & (s_low.shift(2) < s_low)

fcb_upper = s_high.shift(2).where(f_top_cond).ffill().fillna(s_high).values
fcb_lower = s_low.shift(2).where(f_bot_cond).ffill().fillna(s_low).values
fcb_mid = (fcb_upper + fcb_lower) / 2.0
fcb_width = fcb_upper - fcb_lower

rolling_high_10 = pd.Series(highs).rolling(10).max().values
sig_fcb = (rolling_high_10 >= fcb_upper * 0.998) & (closes < fcb_mid) & (fcb_width >= 0.35) & valid_triggers

# 4. HILBERT TRANSFORM SINE WAVE CYCLE CREST TURNAROUND
detrended = closes - pd.Series(closes).rolling(20).mean().bfill().fillna(closes[0]).values
q_hilbert = (detrended - np.roll(detrended, 6)) * 0.25 + (np.roll(detrended, 2) - np.roll(detrended, 4)) * 0.75
i_hilbert = np.roll(detrended, 3)
phase = np.arctan2(q_hilbert, i_hilbert + 1e-9)
sine_wave = np.sin(phase)
lead_sine = np.sin(phase + np.pi / 4.0)

crest_flip = (lead_sine < sine_wave) & (np.roll(lead_sine, 1) >= np.roll(sine_wave, 1)) & (sine_wave > 0.15)
sig_hilbert = crest_flip & valid_triggers

def backtest_engine(sig_arr, tp1_mult=2.2, tp2_mult=4.5, be_mult=1.0, leverage=5.0, min_vol=1.20, cooldown=45, risk_pct=0.035, use_15m_confluence=False):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    eq_curve = [starting_balance]

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - be_mult * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility lock / runner ratchet at 3.25R
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # Check Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                trade_total = position['realized_pnl'] + pnl
                equity += pnl
                trades.append(trade_total)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Check TP1 (50% partial close)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.50
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['realized_pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # Check TP2 (Final runner close)
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                trade_total = position['realized_pnl'] + pnl
                equity += pnl
                trades.append(trade_total)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Max hold time stop (180 mins if TP1 not reached)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                trade_total = position['realized_pnl'] + pnl
                equity += pnl
                trades.append(trade_total)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

        if position is None:
            if t - last_exit_idx < cooldown: continue
            if not htf_mask[t]: continue
            if use_15m_confluence and not confluence_15m[t]: continue
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
            if cur_c > vwap_24h_arr[t] * 1.001: continue
            if not sig_arr[t]: continue

            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < min_vol: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            risk_dollars = starting_balance * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            pos_size = min(pos_size, max_size)
            if pos_size <= 0: continue

            position = {
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_mult * sl_dist, 2),
                'tp2': round(entry_price - tp2_mult * sl_dist, 2),
                'curr_size': pos_size,
                'realized_pnl': 0.0,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'entry_bar': t
            }

    if not trades:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'return_pct': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'calmar': 0.0}

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p <= 0]
    wr = (len(wins) / len(trades)) * 100.0
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = equity - starting_balance
    ret_pct = (net_pnl / starting_balance) * 100.0

    s_eq = pd.Series(eq_curve)
    peaks = s_eq.cummax()
    dds = (s_eq - peaks) / peaks * 100.0
    max_dd = dds.min()
    calmar = ret_pct / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'trades': len(trades),
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(wr, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'ending_equity': round(equity, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3)
    }

print("=== SWEEPING PARAMETERS AT 5X LEVERAGE ===")

print("\n--- 1. Fractal Chaos Bands Optimization ---")
for min_v in [1.20, 1.35, 1.50]:
    for cd in [35, 45, 60]:
        for conf in [False, True]:
            r = backtest_engine(sig_fcb, tp1_mult=2.2, tp2_mult=4.5, be_mult=1.0, leverage=5.0, min_vol=min_v, cooldown=cd, use_15m_confluence=conf)
            if r['trades'] >= 40:
                print(f"FCB | vol>={min_v:.2f} cd={cd:2d} conf={conf} | Trades: {r['trades']:3d} | WR: {r['win_rate']:5.2f}% | Net PnL: ${r['net_pnl']:+8.2f} | PF: {r['pf']:5.3f} | Max DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")

print("\n--- 2. Hilbert Cycle Crest Optimization ---")
for min_v in [1.10, 1.20, 1.30]:
    for cd in [25, 35, 45]:
        for conf in [False, True]:
            r = backtest_engine(sig_hilbert, tp1_mult=2.2, tp2_mult=4.5, be_mult=1.0, leverage=5.0, min_vol=min_v, cooldown=cd, use_15m_confluence=conf)
            if r['trades'] >= 20:
                print(f"Hilbert | vol>={min_v:.2f} cd={cd:2d} conf={conf} | Trades: {r['trades']:3d} | WR: {r['win_rate']:5.2f}% | Net PnL: ${r['net_pnl']:+8.2f} | PF: {r['pf']:5.3f} | Max DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")

print("\n--- 3. Kalman Ehlers ITrend Cross Optimization ---")
for min_v in [1.15, 1.30, 1.45]:
    for cd in [35, 45, 60]:
        for conf in [False, True]:
            r = backtest_engine(sig_kalman_itrend, tp1_mult=2.2, tp2_mult=4.5, be_mult=1.0, leverage=5.0, min_vol=min_v, cooldown=cd, use_15m_confluence=conf)
            if r['trades'] >= 40:
                print(f"Kalman-ITrend | vol>={min_v:.2f} cd={cd:2d} conf={conf} | Trades: {r['trades']:3d} | WR: {r['win_rate']:5.2f}% | Net PnL: ${r['net_pnl']:+8.2f} | PF: {r['pf']:5.3f} | Max DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")

print("\n--- 4. Wavelet Denoised Breakdown Optimization ---")
for min_v in [1.20, 1.35, 1.50]:
    for cd in [35, 45, 60]:
        for conf in [False, True]:
            r = backtest_engine(sig_wavelet, tp1_mult=2.2, tp2_mult=4.5, be_mult=1.0, leverage=5.0, min_vol=min_v, cooldown=cd, use_15m_confluence=conf)
            if r['trades'] >= 40:
                print(f"Wavelet | vol>={min_v:.2f} cd={cd:2d} conf={conf} | Trades: {r['trades']:3d} | WR: {r['win_rate']:5.2f}% | Net PnL: ${r['net_pnl']:+8.2f} | PF: {r['pf']:5.3f} | Max DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")
