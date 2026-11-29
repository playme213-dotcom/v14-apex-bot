import json
import pandas as pd
import numpy as np

# Load simulation from test_positive_presets_sweep
from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG, MODES
)

# Run detailed trade logging on TOP4_POSITIVE_LOW_DD_ONLY
strat_keys = MODES['TOP4_POSITIVE_LOW_DD_ONLY']
active_pool = {k: CATALOG[k] for k in strat_keys}

starting_balance = 10000.0
equity = starting_balance
trades = []
position = None
last_exit_idx = -999999
detailed_trades = []

for t in range(15000, n):
    cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

    if position is not None:
        mins_in = t - position['entry_bar']

        if not position['be_active']:
            if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.05 * position['sl_dist']

        if not position['vol_accel_locked']:
            if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                position['vol_accel_locked'] = True
                position['sl'] = position['entry'] - 2.50 * position['sl_dist']

        if cur_h >= position['sl']:
            exit_price = max(position['sl'], cur_o)
            pnl = (position['entry'] - exit_price) * position['curr_size']
            equity += pnl
            trades.append(pnl)
            detailed_trades.append({
                'strat': position['strat'], 'type': 'SL_EXIT',
                'pnl': pnl, 'mins': mins_in, 'r_mult': pnl / position['risk_dollars'],
                'tp1_hit': position['tp1_hit']
            })
            last_exit_idx = t
            position = None
            continue

        elif not position['tp1_hit'] and cur_l <= position['tp1']:
            close_size = position['curr_size'] * 0.5
            pnl = (position['entry'] - position['tp1']) * close_size
            equity += pnl
            position['curr_size'] -= close_size
            position['tp1_hit'] = True
            position['be_active'] = True
            position['sl'] = position['entry'] - 0.75 * position['sl_dist']

        elif cur_l <= position['tp2']:
            pnl = (position['entry'] - position['tp2']) * position['curr_size']
            equity += pnl
            trades.append(pnl)
            detailed_trades.append({
                'strat': position['strat'], 'type': 'TP2_RUNNER',
                'pnl': pnl, 'mins': mins_in, 'r_mult': pnl / position['risk_dollars'],
                'tp1_hit': True
            })
            last_exit_idx = t
            position = None
            continue

        elif mins_in >= 180 and not position['tp1_hit']:
            pnl = (position['entry'] - cur_c) * position['curr_size']
            equity += pnl
            trades.append(pnl)
            detailed_trades.append({
                'strat': position['strat'], 'type': 'TIME_STOP_180M',
                'pnl': pnl, 'mins': mins_in, 'r_mult': pnl / position['risk_dollars'],
                'tp1_hit': False
            })
            last_exit_idx = t
            position = None
            continue

    if position is None and (t - last_exit_idx < 45):
        continue

    if not htf_mask[t]: continue
    lookback_h = rolling_high_60[t]
    if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
    if cur_c > vwap_24h_arr[t] * 1.001: continue
    if not setup_pass[t]: continue

    triggered = []
    total_conf = 0
    for s_key, s_data in active_pool.items():
        if s_data['sig'][t]:
            triggered.append((s_key, s_data['name'], s_data['weight'], s_data))
            total_conf += s_data['weight']

    if len(triggered) == 0: continue
    if total_conf < 35: continue

    triggered.sort(key=lambda x: x[2], reverse=True)
    chosen_key, chosen_name, chosen_conf, chosen_data = triggered[0]

    v_rat = vol_ratios_1m[t]
    if np.isnan(v_rat) or v_rat < 1.30: continue
    if not valid_triggers[t]: continue

    entry_price = cur_c
    atr_val = atr_1h_arr[t]
    sl_price = round(lookback_h + 0.25 * atr_val, 2)
    sl_dist = sl_price - entry_price
    if sl_dist < 0.20 or sl_dist > 2.00: continue

    if total_conf >= 70: lev = 4.0; r_pct = 0.040
    elif total_conf >= 45: lev = 3.0; r_pct = 0.035
    elif total_conf >= 25: lev = 2.0; r_pct = 0.025
    else: lev = 1.0; r_pct = 0.015

    risk_dollars = starting_balance * r_pct
    pos_size = (risk_dollars / sl_dist) * lev
    max_size = (equity * lev) / entry_price
    if pos_size > max_size: pos_size = max_size

    if position is not None:
        if chosen_conf > position['chosen_conf']:
            realized_pnl = (position['entry'] - cur_c) * position['curr_size']
            equity += realized_pnl
            trades.append(realized_pnl)
            position = None
        else:
            continue

    if position is None:
        position = {
            'entry_bar': t,
            'entry': entry_price,
            'sl': sl_price,
            'sl_dist': sl_dist,
            'tp1': round(entry_price - chosen_data['tp1'] * sl_dist, 2),
            'tp2': round(entry_price - chosen_data['tp2'] * sl_dist, 2),
            'be_mult': chosen_data['be'],
            'curr_size': pos_size,
            'risk_dollars': risk_dollars,
            'tp1_hit': False,
            'be_active': False,
            'vol_accel_locked': False,
            'chosen_conf': chosen_conf,
            'total_conf': total_conf,
            'strat': chosen_name
        }

df_trades = pd.DataFrame(detailed_trades)
print("=== TRADE EXIT BREAKDOWN ===")
print(df_trades['type'].value_counts())
print("\n=== PNL BY EXIT TYPE ===")
print(df_trades.groupby('type')['pnl'].agg(['count', 'sum', 'mean']))

print("\n=== TIME STOP STATS ===")
ts_trades = df_trades[df_trades['type'] == 'TIME_STOP_180M']
print(f"Total Time Stops: {len(ts_trades)} | Total Lost in Time Stops: ${ts_trades['pnl'].sum():.2f}")

print("\n=== AVERAGE WIN VS AVERAGE LOSS ===")
wins = df_trades[df_trades['pnl'] > 0]['pnl']
losses = df_trades[df_trades['pnl'] < 0]['pnl']
print(f"Avg Win: ${wins.mean():.2f} (n={len(wins)}) | Avg Loss: ${losses.mean():.2f} (n={len(losses)}) | Win/Loss Ratio: {abs(wins.mean()/losses.mean()):.2f}")
