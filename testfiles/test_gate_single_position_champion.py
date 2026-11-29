import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# In Gate Runtime: ONLY 1 POSITION CAN BE OPEN AT A TIME ON SOL_USDT!
# Let's test the Top 4 Positive Low DD cohort with different Cooldowns and Target Scales
strat_keys = ['MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'PROP_SHIELD_VWAS']
active_pool = {k: CATALOG[k] for k in strat_keys}

def simulate_gate_runtime(cd=20, time_stop=120, be_r=0.85, tp1_scale=1.0, tp2_scale=1.0, leverage=3.0, risk_pct=0.035):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # Manage Gate 1-Position
        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - be_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # Stop loss exit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial scale out (50%)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 runner exit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # Time stop exit
            elif mins_in >= time_stop and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        # Gate Runtime: Must be completely flat + cooldown before any new entry!
        if position is not None:
            continue
        if t - last_exit_idx < cd:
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

        # Highest empirical weight first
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

        if total_conf >= 70: lev = min(leverage + 1.0, 5.0); r_pct = risk_pct * 1.20
        elif total_conf >= 50: lev = leverage; r_pct = risk_pct
        else: lev = max(leverage - 1.0, 2.0); r_pct = risk_pct * 0.75

        risk_dollars = equity * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        strat_counts[chosen_name] = strat_counts.get(chosen_name, 0) + 1
        position = {
            'entry_bar': t,
            'entry': entry_price,
            'sl': sl_price,
            'sl_dist': sl_dist,
            'tp1': round(entry_price - (chosen_data['tp1'] * tp1_scale) * sl_dist, 2),
            'tp2': round(entry_price - (chosen_data['tp2'] * tp2_scale) * sl_dist, 2),
            'be_mult': be_r,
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
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'strat_counts': strat_counts
    }

print("=== GATE RUNTIME SINGLE-POSITION PARAMETER SWEEP ===")
for cd in [15, 25, 45]:
    for ts in [90, 120, 180]:
        for be in [0.75, 0.85, 1.0]:
            r = simulate_gate_runtime(cd=cd, time_stop=ts, be_r=be)
            if r['net_pnl'] > 1500:
                print(f"CD: {cd}m | TimeStop: {ts}m | BE: {be}R -> Trades: {r['trades']} | WR: {r['win_rate']}% | Net PnL: +${r['net_pnl']:.2f} ({r['return_pct']:+6.2f}%) | PF: {r['pf']} | Max DD: {r['max_dd']}% | Calmar: {r['calmar']}")
