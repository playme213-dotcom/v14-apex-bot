import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# Benchmark TOP4_POSITIVE_LOW_DD_ONLY with:
# 1. Base 45m cooldown vs 25m cooldown
# 2. Compounding account growth (sizing based on current equity)
# 3. Dynamic Leverage tier boost (+1x on multi-model confluence)
strat_keys = ['MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'PROP_SHIELD_VWAS']
active_pool = {k: CATALOG[k] for k in strat_keys}

def run_tuned_sim(compound=True, lev_boost=1.0, risk_mult=1.0, cooldown=30):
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

        # Tiered leverage scaling
        if total_conf >= 70: lev = 4.0 * lev_boost; r_pct = 0.040 * risk_mult
        elif total_conf >= 45: lev = 3.0 * lev_boost; r_pct = 0.035 * risk_mult
        elif total_conf >= 25: lev = 2.0 * lev_boost; r_pct = 0.025 * risk_mult
        else: lev = 1.0 * lev_boost; r_pct = 0.015 * risk_mult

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

print("=== OPTIMIZATION MATRIX COMPARISON ===")
configs = [
    ("Default (Static Sizing, 1.0x Lev, 45m CD)", False, 1.0, 1.0, 45),
    ("Optimized Tier 1 (Compounding Growth, 30m CD)", True, 1.0, 1.0, 30),
    ("Optimized Tier 2 (Compounding Growth, 1.25x Lev, 30m CD)", True, 1.25, 1.0, 30),
    ("Optimized Tier 3 (Compounding Growth, 1.35x Lev, 1.1x Risk, 25m CD)", True, 1.35, 1.1, 25),
    ("Optimized Tier 4 (High Octane: 1.5x Lev, 1.15x Risk, 20m CD)", True, 1.50, 1.15, 20)
]

for label, comp, lev, rsk, cd in configs:
    res = run_tuned_sim(compound=comp, lev_boost=lev, risk_mult=rsk, cooldown=cd)
    print(f"[{label:55}] Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")
