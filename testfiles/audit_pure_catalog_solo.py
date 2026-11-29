import sys; sys.path.insert(0, '/home/local-ai/v21')
from test_gate_single_position_champion import CATALOG
from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)
import numpy as np, pandas as pd

def test_pure_solo(key, s_data):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 45
    leverage = 3.0
    risk_pct = 0.035

    tp1_mult = s_data['tp1']
    tp2_mult = s_data['tp2']
    be_mult = s_data['be']
    sig = s_data['sig']

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - be_mult * position['sl_dist']:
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
        if not sig[t]: continue

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < 1.30: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        risk_dollars = starting_balance * risk_pct
        pos_size = (risk_dollars / sl_dist) * leverage
        max_size = (equity * leverage) / entry_price
        if pos_size > max_size: pos_size = max_size

        position = {
            'entry_bar': t,
            'entry': entry_price,
            'sl': sl_price,
            'sl_dist': sl_dist,
            'tp1': round(entry_price - tp1_mult * sl_dist, 2),
            'tp2': round(entry_price - tp2_mult * sl_dist, 2),
            'curr_size': pos_size,
            'tp1_hit': False,
            'be_active': False,
            'vol_accel_locked': False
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

    return {
        'name': s_data['name'],
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2)
    }

print("=== EXACT PURE SOLO AUDIT OF CATALOG STRATEGIES (1-YEAR) ===")
for k, v in CATALOG.items():
    res = test_pure_solo(k, v)
    print(f"{res['name']:30}: Trades: {res['trades']:2} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}%")
