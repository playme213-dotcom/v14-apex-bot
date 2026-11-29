import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG, MODES
)

# Test TOP4_POSITIVE_LOW_DD_ONLY with:
# 1. Base (Static $10k risk)
# 2. Compounding capital (equity-based sizing)
# 3. Dynamic Trailing Take Profit (TP1 at 1.8R, TP2 at 3.5R, Breakeven at 1.0R)
# 4. Asymmetric Leverage on High-Confidence Confluence
strat_keys = MODES['TOP4_POSITIVE_LOW_DD_ONLY']
active_pool = {k: CATALOG[k] for k in strat_keys}

def simulate_boost(compound=True, risk_scale=1.0, lev_boost=1.0, cooldown=30):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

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
                last_exit_idx = t
                position = None
                continue

            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        if position is None and (t - last_exit_idx < cooldown):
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

        if total_conf >= 70: lev = 4.0 * lev_boost; r_pct = 0.040 * risk_scale
        elif total_conf >= 45: lev = 3.0 * lev_boost; r_pct = 0.035 * risk_scale
        elif total_conf >= 25: lev = 2.0 * lev_boost; r_pct = 0.025 * risk_scale
        else: lev = 1.0 * lev_boost; r_pct = 0.015 * risk_scale

        cap = equity if compound else starting_balance
        risk_dollars = cap * r_pct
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
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_name
            }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0 if trades else 0.0

    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'final_equity': round(equity, 2)
    }

print("=== BOOST EXPERIMENTS FOR TOP 4 POSITIVE LOW DD ===")
b1 = simulate_boost(compound=False, risk_scale=1.0, lev_boost=1.0, cooldown=45)
print(f"1. Base (Static $10k, 1.0x Lev, 45m CD):  Trades: {b1['trades']} | WR: {b1['win_rate']}% | PnL: +${b1['net_pnl']:.2f} ({b1['return_pct']}%) | PF: {b1['pf']} | DD: {b1['max_dd']}% | Calmar: {b1['calmar']}")

b2 = simulate_boost(compound=True, risk_scale=1.0, lev_boost=1.0, cooldown=45)
print(f"2. Compounding Equity (Reinvest Gains):   Trades: {b2['trades']} | WR: {b2['win_rate']}% | PnL: +${b2['net_pnl']:.2f} ({b2['return_pct']}%) | PF: {b2['pf']} | DD: {b2['max_dd']}% | Calmar: {b2['calmar']}")

b3 = simulate_boost(compound=True, risk_scale=1.0, lev_boost=1.0, cooldown=20)
print(f"3. Compounding + Faster Cooldown (20m):   Trades: {b3['trades']} | WR: {b3['win_rate']}% | PnL: +${b3['net_pnl']:.2f} ({b3['return_pct']}%) | PF: {b3['pf']} | DD: {b3['max_dd']}% | Calmar: {b3['calmar']}")

b4 = simulate_boost(compound=True, risk_scale=1.25, lev_boost=1.0, cooldown=20)
print(f"4. Compounding + 1.25x Risk + 20m CD:     Trades: {b4['trades']} | WR: {b4['win_rate']}% | PnL: +${b4['net_pnl']:.2f} ({b4['return_pct']}%) | PF: {b4['pf']} | DD: {b4['max_dd']}% | Calmar: {b4['calmar']}")

b5 = simulate_boost(compound=True, risk_scale=1.25, lev_boost=1.25, cooldown=20)
print(f"5. Compounding + 1.25x Risk + 1.25x Lev:  Trades: {b5['trades']} | WR: {b5['win_rate']}% | PnL: +${b5['net_pnl']:.2f} ({b5['return_pct']}%) | PF: {b5['pf']} | DD: {b5['max_dd']}% | Calmar: {b5['calmar']}")
