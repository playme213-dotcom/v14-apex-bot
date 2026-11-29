#!/usr/bin/env python3
"""
Worker 2: Volatility & Liquidity Band Rejection Specialist
High-Precision Indicator Formulation & Strategy Calibration
"""

import sys, os, time, json
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'

print(f"[CALIBRATOR] Loading 1-Year SOL dataset...")
t0 = time.time()
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
n = len(df)
print(f"[CALIBRATOR] Loaded {n:,} candles in {time.time()-t0:.2f}s.")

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
s_1d = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0) & (df_1d['rvol'] >= 0.65)).shift(1).fillna(False)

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
s_4h = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.01) & ((df_4h['adx'].isna()) | ((df_4h['adx'] >= 18) & (m_di_4h > p_di_4h)))).shift(1).fillna(False)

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
s_1h = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & ((df_1h['rsi'].isna()) | (df_1h['rsi'] >= 35))).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

df['pass_1d'] = df['dt_1d'].map(s_1d).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)
df['htf_ok'] = (df['pass_1d'] & df['pass_4h'] & df['pass_1h']).astype(bool)

hl_1m = df['high'] - df['low'] + 1e-9
df['buy_vol_1m'] = df['volume'] * np.clip((df['close'] - df['low']) / hl_1m, 0.05, 0.95)
df['sell_vol_1m'] = df['volume'] - df['buy_vol_1m']
df['net_delta_1m'] = df['buy_vol_1m'] - df['sell_vol_1m']

# 15m Frame Indicators
df_15m = df.groupby('dt_15m').agg({
    'open':'first','high':'max','low':'min','close':'last','volume':'sum',
    'net_delta_1m':'sum'
}).dropna()

# 15m BB & CMF
mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_up'] = mid_15m + 2.0 * std_15m
df_15m['bb_dn'] = mid_15m - 2.0 * std_15m
df_15m['bb_mid'] = mid_15m
df_15m['bb_pct_b'] = (df_15m['close'] - df_15m['bb_dn']) / (df_15m['bb_up'] - df_15m['bb_dn'] + 1e-9)

mfv_15m = (((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)) * df_15m['volume']
df_15m['cmf'] = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

c_arr_15m = df_15m['close'].values
v_arr_15m = df_15m['volume'].values
obv_list = [0.0]
for i in range(1, len(c_arr_15m)):
    if c_arr_15m[i] > c_arr_15m[i-1]: obv_list.append(obv_list[-1] + v_arr_15m[i])
    elif c_arr_15m[i] < c_arr_15m[i-1]: obv_list.append(obv_list[-1] - v_arr_15m[i])
    else: obv_list.append(obv_list[-1])
s_obv = pd.Series(obv_list, index=df_15m.index)
df_15m['obv_below_ema'] = s_obv < s_obv.ewm(span=20, adjust=False).mean()

# 5m Frame Indicators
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

s_15m_bb = ((df_15m['bb_pct_b'] >= 0.40) & (df_15m['bb_pct_b'] <= 0.95)).shift(1).fillna(False)
s_15m_cmf = (df_15m['cmf'] <= 0.05).shift(1).fillna(False)
s_15m_obv = df_15m['obv_below_ema'].shift(1).fillna(False)
s_5m_stoch = df_5m['stoch_bear_trend'].shift(1).fillna(False)
s_5m_macd = df_5m['dual_vw_macd_neg'].shift(1).fillna(False)

df['pass_15m_bb'] = df['dt_15m'].map(s_15m_bb).fillna(False).astype(bool)
df['pass_15m_cmf'] = df['dt_15m'].map(s_15m_cmf).fillna(False).astype(bool)
df['pass_15m_obv'] = df['dt_15m'].map(s_15m_obv).fillna(False).astype(bool)
df['pass_5m_stoch'] = df['dt_5m'].map(s_5m_stoch).fillna(False).astype(bool)
df['pass_5m_macd'] = df['dt_5m'].map(s_5m_macd).fillna(False).astype(bool)

setup_pass = (df['pass_15m_bb'] & df['pass_15m_cmf'] & df['pass_15m_obv'] & df['pass_5m_stoch'] & df['pass_5m_macd']).values

# ==============================================================================
# STRATEGY 1: DONCHIAN LIQUIDITY SWEEP & MEAN REVERSION FLUSH
# ==============================================================================
# Sweep: In the last 15m or 5m, price pierced above 20-bar Donchian High, then closed below it
df_15m['donchian_h20'] = df_15m['high'].rolling(20).max()
df_15m['donchian_l20'] = df_15m['low'].rolling(20).min()
df_15m['donchian_sweep'] = (
    (df_15m['high'] >= df_15m['donchian_h20'].shift(1) * 0.999) & 
    (df_15m['close'] < df_15m['donchian_h20'].shift(1)) &
    (df_15m['close'] < df_15m['open'])
)
s_donchian_sweep_15m = df_15m['donchian_sweep'].shift(1).fillna(False)
df['sig_donchian_sweep'] = df['dt_15m'].map(s_donchian_sweep_15m).fillna(False).astype(bool)

# ==============================================================================
# STRATEGY 2: CHAIKIN VOLATILITY SPIKE + ORDER FLOW IMBALANCE (CVD DIVERGENCE)
# ==============================================================================
# Chaikin Volatility: 10-period EMA of HL range compared to 10 periods ago
hl_15m = df_15m['high'] - df_15m['low']
hl_ema_10 = hl_15m.ewm(span=10, adjust=False).mean()
df_15m['chaikin_vol'] = (hl_ema_10 - hl_ema_10.shift(10)) / (hl_ema_10.shift(10) + 1e-9) * 100.0
# Delta CVD acceleration: net seller aggression expanding
df_15m['delta_cvd'] = df_15m['net_delta_1m']
df_15m['cvd_accel'] = df_15m['delta_cvd'] - 2.0 * df_15m['delta_cvd'].shift(1) + df_15m['delta_cvd'].shift(2)
df_15m['chaikin_cvd_spike'] = (
    (df_15m['chaikin_vol'] >= 10.0) & 
    (df_15m['cvd_accel'] <= 0.0) & 
    (df_15m['close'] < df_15m['open'])
)
s_chaikin_cvd_15m = df_15m['chaikin_cvd_spike'].shift(1).fillna(False)
df['sig_chaikin_cvd'] = df['dt_15m'].map(s_chaikin_cvd_15m).fillna(False).astype(bool)

# ==============================================================================
# STRATEGY 3: BOLLINGER BANDWIDTH COMPRESSION & DOWNSIDE EXPANSION BREAKOUT
# ==============================================================================
# Bandwidth = (Upper - Lower) / Mid
df_15m['bb_bw'] = (df_15m['bb_up'] - df_15m['bb_dn']) / (df_15m['bb_mid'] + 1e-9)
df_15m['bw_squeeze'] = df_15m['bb_bw'] <= df_15m['bb_bw'].rolling(30).min().shift(1) * 1.15
df_15m['bw_expanding'] = df_15m['bb_bw'] > df_15m['bb_bw'].shift(1)
df_15m['bb_squeeze_breakout'] = (
    df_15m['bw_squeeze'].shift(1) & 
    df_15m['bw_expanding'] & 
    (df_15m['close'] < df_15m['bb_mid']) &
    (df_15m['close'] < df_15m['open'])
)
s_bb_squeeze_15m = df_15m['bb_squeeze_breakout'].shift(1).fillna(False)
df['sig_bb_squeeze'] = df['dt_15m'].map(s_bb_squeeze_15m).fillna(False).astype(bool)

# ==============================================================================
# STRATEGY 4: KELTNER UPPER BAND EXHAUSTION FADE
# ==============================================================================
tr_15 = pd.concat([df_15m['high'] - df_15m['low'], (df_15m['high'] - df_15m['close'].shift(1)).abs(), (df_15m['low'] - df_15m['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_15 = tr_15.rolling(14).mean()
df_15m['keltner_mid'] = df_15m['close'].ewm(span=20, adjust=False).mean()
df_15m['keltner_up'] = df_15m['keltner_mid'] + 2.0 * atr_15
delta_15 = df_15m['close'].diff()
g_15 = delta_15.where(delta_15 > 0, 0.0).rolling(14).mean()
l_15 = (-delta_15.where(delta_15 < 0, 0.0)).rolling(14).mean()
df_15m['rsi'] = 100 - (100 / (1 + (g_15 / (l_15 + 1e-9))))
df_15m['keltner_fade'] = (
    (df_15m['high'] >= df_15m['keltner_up'] * 0.998) & 
    (df_15m['close'] < df_15m['keltner_up']) & 
    (df_15m['rsi'] >= 50.0) &
    (df_15m['close'] < df_15m['open'])
)
s_keltner_fade_15m = df_15m['keltner_fade'].shift(1).fillna(False)
df['sig_keltner_fade'] = df['dt_15m'].map(s_keltner_fade_15m).fillna(False).astype(bool)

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
is_rejections = (upper_wicks >= bodies * 1.0) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.55) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

print(f"[COUNTS] Filtered signals across 1-year:")
print(f"  Donchian Sweep:      {df['sig_donchian_sweep'].sum():,}")
print(f"  Chaikin CVD Spike:   {df['sig_chaikin_cvd'].sum():,}")
print(f"  BB Squeeze Breakout: {df['sig_bb_squeeze'].sum():,}")
print(f"  Keltner Fade:        {df['sig_keltner_fade'].sum():,}")

# Test individual strategies with various exit geometries
def test_exit_geometry(sig_arr, name, tp1, tp2, be, r_close, t_stop, min_vol=1.35, risk_pct=0.035, leverage=5.0):
    fee_rate = 0.0005
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 30
    eq_curve = [starting_balance]

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']
            unrealized_dist = position['entry'] - cur_c

            # 1.0R hit -> ratchet lock 0.25R
            if not position['tp1_hit'] and not position['vol_accel_locked']:
                if unrealized_dist >= 1.0 * position['sl_dist']:
                    position['sl'] = position['entry'] - 0.25 * position['sl_dist']
                    position['vol_accel_locked'] = True

            # Breakeven move
            if not position['be_active'] and cur_l <= position['entry'] - be * position['sl_dist']:
                position['be_active'] = True
                position['sl'] = min(position['sl'], position['entry'] - 0.05 * position['sl_dist'])

            # Volatility runner protection (3.0R -> lock 2.25R)
            if cur_l <= position['entry'] - 3.0 * position['sl_dist']:
                position['sl'] = min(position['sl'], position['entry'] - 2.25 * position['sl_dist'])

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

            # TP1 partial scale out
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * r_close
                gross_pnl = (position['entry'] - position['tp1']) * close_size
                tp1_fee = position['tp1'] * close_size * fee_rate
                net_pnl = gross_pnl - tp1_fee
                position['accum_pnl'] += net_pnl
                equity += net_pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 runner hit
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
            elif mins_in >= t_stop and not position['tp1_hit']:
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
                'tp1': round(entry_price - tp1 * sl_dist, 2),
                'tp2': round(entry_price - tp2 * sl_dist, 2),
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
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown_pct': round(abs(max_dd), 2),
        'calmar_ratio': round(calmar, 3)
    }

print("\nTesting Strategy Formulations...")
for tp1 in [1.8, 2.0, 2.2]:
    for tp2 in [4.5, 6.0, 8.0]:
        for r_close in [0.25, 0.40]:
            r_d = test_exit_geometry(df['sig_donchian_sweep'].values, 'Donchian Sweep', tp1, tp2, 0.8, r_close, 360)
            if r_d['net_pnl'] > 0 or r_d['win_rate'] >= 45:
                print(f"[Donchian TP1:{tp1} TP2:{tp2} Close:{r_close}] Trades:{r_d['trades']} | WR:{r_d['win_rate']}% | PnL:${r_d['net_pnl']:+.2f} | PF:{r_d['profit_factor']} | MDD:{r_d['max_drawdown_pct']}%")

            r_c = test_exit_geometry(df['sig_chaikin_cvd'].values, 'Chaikin CVD', tp1, tp2, 0.8, r_close, 360)
            if r_c['net_pnl'] > 0 or r_c['win_rate'] >= 45:
                print(f"[Chaikin  TP1:{tp1} TP2:{tp2} Close:{r_close}] Trades:{r_c['trades']} | WR:{r_c['win_rate']}% | PnL:${r_c['net_pnl']:+.2f} | PF:{r_c['profit_factor']} | MDD:{r_c['max_drawdown_pct']}%")
