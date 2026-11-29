#!/usr/bin/env python3
"""
High-Speed 100-Iteration Optimization Loop for V14 Dynamic Router (1-Year 1m Bar Evaluation)
Tests, examines, improves, and optimizes hyperparameters across 100 cycles.
"""
import sys, os, time, json
import numpy as np
import pandas as pd

sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)
from test_positive_presets_sweep import CATALOG, MODES

# Pre-filter candidate trigger bars to optimize speed
print("[OPTIMIZER] Pre-filtering trigger candidates across 524,161 1m bars...")
active_pool = {k: CATALOG[k] for k in MODES['ALL_POSITIVE_STRATEGIES_ONLY']}

candidate_bars = []
for t in range(60, n - 1):
    if not htf_mask[t]: continue
    lookback_h = rolling_high_60[t]
    if np.isnan(lookback_h) or highs[t] < lookback_h * 0.992: continue
    if closes[t] > vwap_24h_arr[t] * 1.001: continue
    if not setup_pass[t]: continue
    v_rat = vol_ratios_1m[t]
    if np.isnan(v_rat) or v_rat < 1.30: continue
    if not valid_triggers[t]: continue

    triggered = []
    total_conf = 0
    for s_key, s_data in active_pool.items():
        if s_data['sig'][t]:
            triggered.append((s_key, s_data['name'], s_data['weight'], s_data))
            total_conf += s_data['weight']

    if len(triggered) == 0: continue
    triggered.sort(key=lambda x: x[2], reverse=True)
    chosen_key, chosen_name, chosen_conf, chosen_data = triggered[0]

    entry_price = closes[t]
    atr_val = atr_1h_arr[t]
    sl_price = round(lookback_h + 0.25 * atr_val, 2)
    sl_dist = sl_price - entry_price

    candidate_bars.append({
        't': t,
        'entry_price': entry_price,
        'sl_price': sl_price,
        'sl_dist': sl_dist,
        'chosen_key': chosen_key,
        'chosen_name': chosen_name,
        'chosen_conf': chosen_conf,
        'chosen_data': chosen_data,
        'total_conf': total_conf
    })

print(f"[OPTIMIZER] Candidate bars identified: {len(candidate_bars)}")

# Fast backtester
def fast_simulate(
    base_lev=4.8, max_lev=5.0, tp1_r=2.0, tp2_r=11.0,
    risk_pct=0.046, runner_close_pct=0.25, time_stop=540,
    scale_in_add=1.35, min_conf=20, be_dist_trigger=1.2,
    trail_atr_mult=3.5, trail_trigger_r=4.5, tp1_sl_offset=0.75,
    min_dist_sl=0.20, max_dist_sl=2.20, tier1_mult=1.55, tier2_mult=1.35
):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    eq_curve = [starting_balance]

    # Map candidate bars for O(1) lookup
    cand_by_bar = {c['t']: c for c in candidate_bars}

    for t in range(60, n - 1):
        cur_c = closes[t]
        cur_h = highs[t]
        cur_l = lows[t]
        cur_o = opens[t]
        cur_atr = atr_1h_arr[t]

        if position is not None:
            mins_in = t - position['entry_bar']
            unrealized_dist = position['entry'] - cur_c

            if not position['tp1_hit'] and not position['vol_accel_locked']:
                if unrealized_dist >= 1.0 * position['sl_dist']:
                    position['sl'] = position['entry'] - 0.25 * position['sl_dist']
                    position['vol_accel_locked'] = True

            if not position['be_active'] and cur_l <= (position['entry'] - be_dist_trigger * position['sl_dist']):
                position['sl'] = min(position['sl'], position['entry'])
                position['be_active'] = True

            # Scale-in into winning trade
            if position['be_active'] and position['scale_in_count'] == 0:
                if unrealized_dist >= 1.2 * position['sl_dist']:
                    for s_key, s_data in active_pool.items():
                        if s_key != position['origin_key'] and s_data['sig'][t] and s_data['weight'] >= 20:
                            add_size = position['orig_size'] * scale_in_add
                            max_total = (equity * max_lev) / cur_c
                            if position['curr_size'] + add_size <= max_total:
                                new_size = position['curr_size'] + add_size
                                position['entry'] = ((position['entry'] * position['curr_size']) + (cur_c * add_size)) / new_size
                                position['curr_size'] = new_size
                                position['sl'] = min(position['sl'], position['entry'])
                                position['scale_in_count'] += 1
                                break

            # Dynamic Volatility Trailing Exit for Runner when in deep profit
            if position['tp1_hit'] and unrealized_dist >= trail_trigger_r * position['sl_dist']:
                trail_sl = cur_c + trail_atr_mult * cur_atr
                if trail_sl < position['sl']:
                    position['sl'] = trail_sl

            # Stop Loss Hit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # TP1 Hit
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * runner_close_pct
                pnl = (position['entry'] - position['tp1']) * close_size
                position['realized_pnl'] += pnl
                equity += pnl # compounding credit
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - tp1_sl_offset * position['sl_dist']

            # TP2 Runner Hit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += pnl
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Time Stop Exit
            elif mins_in >= time_stop and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

        # Gate Cooldown
        if position is None and (t - last_exit_idx < 1):
            continue

        if t in cand_by_bar:
            cand = cand_by_bar[t]
            if cand['total_conf'] < min_conf: continue
            if cand['sl_dist'] < min_dist_sl or cand['sl_dist'] > max_dist_sl: continue

            # Tiered leverage scaling
            if cand['total_conf'] >= 70:
                lev = max_lev
                r_pct = risk_pct * tier1_mult
            elif cand['total_conf'] >= 50:
                lev = max_lev
                r_pct = risk_pct * tier2_mult
            elif cand['total_conf'] >= 35:
                lev = base_lev
                r_pct = risk_pct
            else:
                lev = max(base_lev - 1.0, 1.0)
                r_pct = risk_pct * 0.70

            pos_size = ((equity * r_pct) / cand['sl_dist'])
            max_size = (equity * lev) / cand['entry_price']
            if pos_size > max_size: pos_size = max_size

            if position is not None:
                if cand['chosen_conf'] > position['chosen_conf']:
                    pnl = (position['entry'] - cur_c) * position['curr_size']
                    position['realized_pnl'] += pnl
                    equity += pnl
                    trades.append(position['realized_pnl'])
                    eq_curve.append(equity)
                    position = None
                else:
                    continue

            if position is None:
                position = {
                    'origin_key': cand['chosen_key'],
                    'entry_bar': t,
                    'entry': cand['entry_price'],
                    'sl': cand['sl_price'],
                    'sl_dist': cand['sl_dist'],
                    'tp1': round(cand['entry_price'] - tp1_r * cand['sl_dist'], 2),
                    'tp2': round(cand['entry_price'] - tp2_r * cand['sl_dist'], 2),
                    'curr_size': pos_size,
                    'orig_size': pos_size,
                    'realized_pnl': 0.0,
                    'tp1_hit': False,
                    'be_active': False,
                    'vol_accel_locked': False,
                    'chosen_conf': cand['chosen_conf'],
                    'total_conf': cand['total_conf'],
                    'strat': cand['chosen_name'],
                    'scale_in_count': 0
                }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = equity - starting_balance
    win_rate = (len(wins) / len(trades)) * 100.0 if trades else 0.0

    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    tot_return_pct = (net_pnl / starting_balance) * 100.0
    calmar = tot_return_pct / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(tot_return_pct, 2),
        'ending_equity': round(equity, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3)
    }

# Execute 100 Iteration Loop
print("="*95)
print("STARTING 100-ITERATION 1-YEAR OPTIMIZATION LOOP")
print("="*95)

# 100 systematic parameter variants covering key dimensions:
# - Risk percentage: 0.040 to 0.052
# - TP2 Runner: 8.0R to 14.0R
# - Trailing ATR: 2.0 to 4.5
# - Scale In Multiplier: 1.10 to 1.60
# - BE Dist Trigger: 1.0 to 1.5R
# - Deep Profit Trigger: 3.5 to 5.5R
# - TP1 Scale Out: 0.20 to 0.40
# - Leverage Multipliers

import itertools

param_grid = [
    # Baseline & High Confluence Tweaks (1-20)
    {'risk_pct': r, 'tp2_r': tp2, 'trail_atr_mult': tr, 'scale_in_add': sc, 'be_dist_trigger': be, 'trail_trigger_r': tt, 'runner_close_pct': rc}
    for r in [0.044, 0.046, 0.048, 0.050]
    for tp2 in [10.5, 11.0, 11.5, 12.0, 12.5]
    for tr in [3.0, 3.5]
    for sc in [1.35]
    for be in [1.2]
    for tt in [4.5]
    for rc in [0.25]
][:40]

# Add Next Set: Trailing Stop & Deep Profit Exploration (41-70)
for tr in [2.5, 2.8, 3.2, 3.8, 4.0, 4.5]:
    for tt in [3.8, 4.2, 4.8, 5.0, 5.5]:
        param_grid.append({'risk_pct': 0.046, 'tp2_r': 11.0, 'trail_atr_mult': tr, 'scale_in_add': 1.35, 'be_dist_trigger': 1.2, 'trail_trigger_r': tt, 'runner_close_pct': 0.25})

# Add Next Set: Scale-in, Runner Close & BE Variations (71-100)
for sc in [1.15, 1.25, 1.40, 1.45, 1.50, 1.60]:
    for rc in [0.20, 0.30, 0.33, 0.35]:
        param_grid.append({'risk_pct': 0.046, 'tp2_r': 11.0, 'trail_atr_mult': 3.5, 'scale_in_add': sc, 'be_dist_trigger': 1.2, 'trail_trigger_r': 4.5, 'runner_close_pct': rc})

for be in [1.0, 1.1, 1.3, 1.4, 1.5]:
    for tp2 in [11.0, 11.5]:
        param_grid.append({'risk_pct': 0.046, 'tp2_r': tp2, 'trail_atr_mult': 3.5, 'scale_in_add': 1.35, 'be_dist_trigger': be, 'trail_trigger_r': 4.5, 'runner_close_pct': 0.25})

# Truncate / select exact 100 iterations
param_grid = param_grid[:100]

results = []
t_start = time.time()

for idx, p in enumerate(param_grid, 1):
    t0 = time.time()
    res = fast_simulate(**p)
    duration = time.time() - t0
    res['iteration'] = idx
    res['params'] = p
    results.append(res)
    if idx % 10 == 0 or res['return_pct'] >= 500.0:
        print(f"Iter #{idx:03d} | Return: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:4.1f}% | PF: {res['pf']:5.2f} | Max DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | End Eq: ${res['ending_equity']:,.2f} | {duration:.2f}s")

# Sort by best Calmar & Net Return
results_by_return = sorted(results, key=lambda x: x['return_pct'], reverse=True)
results_by_calmar = sorted(results, key=lambda x: x['calmar'], reverse=True)

print("="*95)
print(f"COMPLETED 100 ITERATIONS IN {time.time()-t_start:.1f}s")
print("="*95)

best_return = results_by_return[0]
best_calmar = results_by_calmar[0]

print("\n--- TOP ITERATION BY NET RETURN ---")
print(f"Iteration #{best_return['iteration']}: Return: +{best_return['return_pct']}% | Calmar: {best_return['calmar']} | WR: {best_return['win_rate']}% | PF: {best_return['pf']} | DD: {best_return['max_dd']}%")
print("Parameters:", json.dumps(best_return['params'], indent=2))

print("\n--- TOP ITERATION BY CALMAR RATIO (RISK-ADJUSTED) ---")
print(f"Iteration #{best_calmar['iteration']}: Return: +{best_calmar['return_pct']}% | Calmar: {best_calmar['calmar']} | WR: {best_calmar['win_rate']}% | PF: {best_calmar['pf']} | DD: {best_calmar['max_dd']}%")
print("Parameters:", json.dumps(best_calmar['params'], indent=2))

# Save summary
out_file = '/home/local-ai/v21/v14 strategy/deploy/OPTIMIZATION_100_CYCLES_RESULTS.json'
with open(out_file, 'w') as f:
    json.dump({
        'total_iterations': len(results),
        'top_by_return': best_return,
        'top_by_calmar': best_calmar,
        'all_iterations': results
    }, f, indent=2)

print(f"\nSaved full results to {out_file}")
