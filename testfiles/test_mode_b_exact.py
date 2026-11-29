import os, sys, time, json
import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(CSV_1YEAR)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)

# HTF
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)

df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)

df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
tr_1h = pd.concat([df_1h['high'] - df_1h['low'], (df_1h['high'] - df_1h['close'].shift(1)).abs(), (df_1h['low'] - df_1h['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_1h_tr = tr_1h.rolling(14).mean()
up_1h = df_1h['high'] - df_1h['high'].shift(1)
dn_1h = df_1h['low'].shift(1) - df_1h['low']
p_dm_1h = np.where((up_1h > dn_1h) & (up_1h > 0), up_1h, 0.0)
m_dm_1h = np.where((dn_1h > up_1h) & (dn_1h > 0), dn_1h, 0.0)
p_di_1h = 100 * (pd.Series(p_dm_1h, index=df_1h.index).rolling(14).mean() / (atr_1h_tr + 1e-9))
m_di_1h = 100 * (pd.Series(m_dm_1h, index=df_1h.index).rolling(14).mean() / (atr_1h_tr + 1e-9))
dx_1h = 100 * ((p_di_1h - m_di_1h).abs() / (p_di_1h + m_di_1h + 1e-9))
df_1h['adx'] = dx_1h.rolling(14).mean()

# 15m
df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_pct_b'] = (df_15m['close'] - (mid_15m - 2*std_15m)) / (4*std_15m + 1e-9)

# 5m
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m['low'].rolling(9).min()
high9 = df_5m['high'].rolling(9).max()
stoch_k = (100.0 * (df_5m['close'] - low9) / (high9 - low9 + 1e-9)).rolling(3).mean()
stoch_d = stoch_k.rolling(3).mean()
df_5m['stoch_bear_cross'] = stoch_k <= stoch_d

# Shift
s_1d = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0)).shift(1).fillna(False)
s_4h = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.02)).shift(1).fillna(False)
s_1h = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & (df_1h['adx'] >= 22)).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

s_15m_bb = (df_15m['bb_pct_b'] <= 0.95).shift(1).fillna(False)
s_5m_stoch = df_5m['stoch_bear_cross'].shift(1).fillna(False)

df['pass_1d'] = df['dt_1d'].map(s_1d).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)
df['pass_15m_bb'] = df['dt_15m'].map(s_15m_bb).fillna(False).astype(bool)
df['pass_5m_stoch'] = df['dt_5m'].map(s_5m_stoch).fillna(False).astype(bool)

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values

vol_ma20_1m = pd.Series(volumes).rolling(20).mean().values
rolling_high_60 = pd.Series(highs).rolling(60).max().values
cum_tp_vol = (((pd.Series(highs) + pd.Series(lows) + pd.Series(closes)) / 3.0) * pd.Series(volumes)).rolling(1440).sum().values
cum_vol_1440 = pd.Series(volumes).rolling(1440).sum().values
vwap_24h_arr = cum_tp_vol / (cum_vol_1440 + 1e-9)

htf_mask = (df['pass_1d'] & df['pass_4h'] & df['pass_1h']).values
setup_pass = (df['pass_15m_bb'] & df['pass_5m_stoch']).values
atr_1h_arr = df['atr_1h'].values

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.2) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.65) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

def simulate_mode_b(leverage=3.0, risk_pct=0.035, cooldown=90, stagnation_mins=180):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if cur_h >= position['sl']:
                exit_price = position['sl']
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            if not position['be_active'] and (position['entry'] - cur_l) >= (1.0 * position['sl_dist']):
                position['be_active'] = True
                position['sl'] = round(position['entry'] - (0.05 * position['sl_dist']), 2)

            if not position['runner_trailed'] and (position['entry'] - cur_l) >= (2.5 * position['sl_dist']):
                position['runner_trailed'] = True
                position['sl'] = round(position['entry'] - (1.0 * position['sl_dist']), 2)

            if not position['tp1_hit'] and (cur_l <= position['tp1']):
                position['tp1_hit'] = True
                close_size = position['init_size'] * position['tp1_ratio']
                realized_pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += realized_pnl
                position['curr_size'] -= close_size
                equity += realized_pnl
                position['be_active'] = True
                position['sl'] = round(position['entry'] - (0.05 * position['sl_dist']), 2)

            if position['tp1_hit'] and (cur_l <= position['tp2']):
                remaining_size = position['curr_size']
                realized_pnl = (position['entry'] - position['tp2']) * remaining_size
                position['pnl'] += realized_pnl
                equity += realized_pnl
                trades.append(position['pnl'])
                last_exit_idx = t
                position = None
                continue

            if mins_in >= stagnation_mins:
                exit_price = cur_c
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        if position is None:
            if t - last_exit_idx < cooldown: continue
            if not htf_mask[t]: continue

            cur_vwap = vwap_24h_arr[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001: continue
            if not setup_pass[t]: continue

            lookback_high = rolling_high_60[t]
            atr_val = atr_1h_arr[t]
            if cur_h < lookback_high * 0.992: continue

            vol_ma = vol_ma20_1m[t]
            if not np.isnan(vol_ma) and volumes[t] < 0.85 * vol_ma: continue
            if rngs[t] <= 0.05: continue
            if not valid_triggers[t]: continue

            entry_price = cur_c
            sl_price = round(lookback_high + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            risk_dollars = equity * risk_pct
            pos_size = risk_dollars / sl_dist
            max_allowable = (equity * leverage) / entry_price
            if pos_size > max_allowable: pos_size = max_allowable

            tp1_ratio = 0.20 if atr_val >= 0.80 else (0.60 if atr_val <= 0.50 else 0.40)

            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - 2.0 * sl_dist, 2),
                'tp2': round(entry_price - 3.5 * sl_dist, 2),
                'tp1_ratio': tp1_ratio,
                'init_size': pos_size,
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'runner_trailed': False,
                'pnl': 0.0
            }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    return len(trades), len(wins)/len(trades)*100, net_pnl, pf, max_dd

print("\n--- EXACT REPRODUCTION OF ANNUAL BENCHMARK (323 TRADES) ---")
tr, wr, pnl, pf, dd = simulate_mode_b(leverage=3.0, risk_pct=0.035, cooldown=90, stagnation_mins=180)
print(f"Mode B (3.0x Leverage): Trades: {tr} ({tr/12:.1f}/mo) | WR: {wr:.2f}% | PnL: +${pnl:.2f} | PF: {pf:.3f} | Max DD: {dd:.2f}%")

tr, wr, pnl, pf, dd = simulate_mode_b(leverage=5.0, risk_pct=0.050, cooldown=90, stagnation_mins=180)
print(f"Mode B (5.0x Max Strike): Trades: {tr} ({tr/12:.1f}/mo) | WR: {wr:.2f}% | PnL: +${pnl:.2f} | PF: {pf:.3f} | Max DD: {dd:.2f}%")
