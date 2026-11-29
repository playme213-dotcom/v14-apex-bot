import pandas as pd
import numpy as np

# Let's test Mode A (with CMF and VW-MACD)
from test_mode_b_exact import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ma20_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    rngs, valid_triggers
)

df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_pct_b'] = (df_15m['close'] - (mid_15m - 2*std_15m)) / (4*std_15m + 1e-9)
mfv_15m = (((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)) * df_15m['volume']
df_15m['cmf'] = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m['low'].rolling(9).min()
high9 = df_5m['high'].rolling(9).max()
stoch_k = (100.0 * (df_5m['close'] - low9) / (high9 - low9 + 1e-9)).rolling(3).mean()
stoch_d = stoch_k.rolling(3).mean()
df_5m['stoch_bear_cross'] = stoch_k <= stoch_d

vp_5m = df_5m['close'] * df_5m['volume']
v_5m = df_5m['volume']
vw_12_26 = (vp_5m.ewm(span=12, adjust=False).mean() / (v_5m.ewm(span=12, adjust=False).mean() + 1e-9)) - (vp_5m.ewm(span=26, adjust=False).mean() / (v_5m.ewm(span=26, adjust=False).mean() + 1e-9))
hist_12_26 = vw_12_26 - vw_12_26.ewm(span=9, adjust=False).mean()
vw_8_17 = (vp_5m.ewm(span=8, adjust=False).mean() / (v_5m.ewm(span=8, adjust=False).mean() + 1e-9)) - (vp_5m.ewm(span=17, adjust=False).mean() / (v_5m.ewm(span=17, adjust=False).mean() + 1e-9))
hist_8_17 = vw_8_17 - vw_8_17.ewm(span=9, adjust=False).mean()
df_5m['vw_macd_hist_slope'] = (hist_12_26 - hist_12_26.shift(1)) + (hist_8_17 - hist_8_17.shift(1))

s_15m_bb = ((df_15m['bb_pct_b'] >= 0.50) & (df_15m['bb_pct_b'] <= 0.95)).shift(1).fillna(False)
s_15m_cmf = (df_15m['cmf'] <= 0.08).shift(1).fillna(False)
s_5m_stoch = df_5m['stoch_bear_cross'].shift(1).fillna(False)
s_5m_macd = (df_5m['vw_macd_hist_slope'] <= 0).shift(1).fillna(False)

pass_mode_a = (
    df['dt_15m'].map(s_15m_bb).fillna(False).values &
    df['dt_15m'].map(s_15m_cmf).fillna(False).values &
    df['dt_5m'].map(s_5m_stoch).fillna(False).values &
    df['dt_5m'].map(s_5m_macd).fillna(False).values
)

def simulate_mode_a(leverage=3.0, risk_pct=0.035, cooldown=90, stagnation_mins=150, min_vol=0.85):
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
            if not pass_mode_a[t]: continue

            lookback_high = rolling_high_60[t]
            atr_val = atr_1h_arr[t]
            if cur_h < lookback_high * 0.992: continue

            vol_ma = vol_ma20_1m[t]
            if not np.isnan(vol_ma) and volumes[t] < min_vol * vol_ma: continue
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

print("\n--- MODE A: INSTITUTIONAL PURITY (CMF + VW-MACD + %b [0.50, 0.95]) ---")
for mv in [0.85, 1.0, 1.2]:
    tr, wr, pnl, pf, dd = simulate_mode_a(min_vol=mv)
    print(f"Min Vol: {mv:.2f}x | Trades: {tr} ({tr/12:.1f}/mo) | WR: {wr:.2f}% | PnL: +${pnl:.2f} | PF: {pf:.3f} | Max DD: {dd:.2f}%")
