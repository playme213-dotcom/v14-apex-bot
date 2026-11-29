import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# Active Pool: The Top Positive Strategies
strat_keys = ['MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'ULTRA_VOLATILITY_SPIKE']
active_pool = {k: CATALOG[k] for k in strat_keys}

def run_opt_sim(tp1_ratio=0.5, sl_trail_tp1=0.75, compound=True, dynamic_be=0.9, tp1_mult_scale=1.0, tp2_mult_scale=1.1, base_risk_mult=1.0):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven ratchet (activated earlier, e.g. at dynamic_be * R)
            if not position['be_active']:
                if cur_l <= position['entry'] - dynamic_be * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility runner protection (at 2.5R -> lock 1.8R)
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 2.50 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 1.80 * position['sl_dist']

            # Stop loss exit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial take profit
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * tp1_ratio
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                # Lock SL into profit after TP1
                position['sl'] = position['entry'] - sl_trail_tp1 * position['sl_dist']

            # TP2 runner exit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # Time stop exit (180 mins)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        if position is None and (t - last_exit_idx < 30):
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

        # Tiered leverage and sizing
        if total_conf >= 70: lev = 4.0; r_pct = 0.040 * base_risk_mult
        elif total_conf >= 45: lev = 3.0; r_pct = 0.035 * base_risk_mult
        elif total_conf >= 25: lev = 2.0; r_pct = 0.025 * base_risk_mult
        else: lev = 1.0; r_pct = 0.015 * base_risk_mult

        # Compounding vs static capital
        capital_base = equity if compound else starting_balance
        risk_dollars = capital_base * r_pct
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
            target_tp1 = chosen_data['tp1'] * tp1_mult_scale
            target_tp2 = chosen_data['tp2'] * tp2_mult_scale
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - target_tp1 * sl_dist, 2),
                'tp2': round(entry_price - target_tp2 * sl_dist, 2),
                'be_mult': dynamic_be,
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

print("=== OPTIMIZATION PARAMETER EXPERIMENTS ===")
# Baseline
base = run_opt_sim(tp1_ratio=0.5, sl_trail_tp1=0.75, compound=False, dynamic_be=1.0, tp1_mult_scale=1.0, tp2_mult_scale=1.0, base_risk_mult=1.0)
print(f"1. Baseline (Static $10k, 50% TP1, 1.0 BE): Trades: {base['trades']} | WR: {base['win_rate']}% | PnL: +${base['net_pnl']:.2f} ({base['return_pct']}%) | PF: {base['pf']} | DD: {base['max_dd']}% | Calmar: {base['calmar']}")

# Exp 2: Faster Breakeven Ratchet (0.75R)
exp2 = run_opt_sim(tp1_ratio=0.5, sl_trail_tp1=0.75, compound=False, dynamic_be=0.75, tp1_mult_scale=1.0, tp2_mult_scale=1.0, base_risk_mult=1.0)
print(f"2. Early Breakeven (0.75R):                 Trades: {exp2['trades']} | WR: {exp2['win_rate']}% | PnL: +${exp2['net_pnl']:.2f} ({exp2['return_pct']}%) | PF: {exp2['pf']} | DD: {exp2['max_dd']}% | Calmar: {exp2['calmar']}")

# Exp 3: Aggressive TP1 Harvest (60% close at TP1, lock +1.0R on remaining)
exp3 = run_opt_sim(tp1_ratio=0.6, sl_trail_tp1=1.0, compound=False, dynamic_be=0.8, tp1_mult_scale=0.9, tp2_mult_scale=1.1, base_risk_mult=1.0)
print(f"3. High-Harvest TP1 (60% out, lock +1.0R):  Trades: {exp3['trades']} | WR: {exp3['win_rate']}% | PnL: +${exp3['net_pnl']:.2f} ({exp3['return_pct']}%) | PF: {exp3['pf']} | DD: {exp3['max_dd']}% | Calmar: {exp3['calmar']}")

# Exp 4: Equity Compounding (Dynamic Account Growth)
exp4 = run_opt_sim(tp1_ratio=0.6, sl_trail_tp1=1.0, compound=True, dynamic_be=0.8, tp1_mult_scale=0.9, tp2_mult_scale=1.1, base_risk_mult=1.0)
print(f"4. Compounding Equity + High Harvest:       Trades: {exp4['trades']} | WR: {exp4['win_rate']}% | PnL: +${exp4['net_pnl']:.2f} ({exp4['return_pct']}%) | PF: {exp4['pf']} | DD: {exp4['max_dd']}% | Calmar: {exp4['calmar']}")

# Exp 5: Optimized Risk & Conviction Scaling (1.25x Risk Multiplier + Compounding)
exp5 = run_opt_sim(tp1_ratio=0.6, sl_trail_tp1=1.0, compound=True, dynamic_be=0.8, tp1_mult_scale=0.9, tp2_mult_scale=1.1, base_risk_mult=1.25)
print(f"5. Optimized 1.25x Risk + Compounding:      Trades: {exp5['trades']} | WR: {exp5['win_rate']}% | PnL: +${exp5['net_pnl']:.2f} ({exp5['return_pct']}%) | PF: {exp5['pf']} | DD: {exp5['max_dd']}% | Calmar: {exp5['calmar']}")

# Exp 6: Aggressive Conviction (1.5x Risk Multiplier + Compounding)
exp6 = run_opt_sim(tp1_ratio=0.6, sl_trail_tp1=1.0, compound=True, dynamic_be=0.8, tp1_mult_scale=0.9, tp2_mult_scale=1.1, base_risk_mult=1.5)
print(f"6. Aggressive 1.50x Risk + Compounding:     Trades: {exp6['trades']} | WR: {exp6['win_rate']}% | PnL: +${exp6['net_pnl']:.2f} ({exp6['return_pct']}%) | PF: {exp6['pf']} | DD: {exp6['max_dd']}% | Calmar: {exp6['calmar']}")
