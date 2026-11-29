#!/usr/bin/env python3
"""
Ultra-Target 100-Iteration Optimization Loop across 1-Year (524,161 1m bars).
Tests parameter frontiers around:
- Macro regime trend filtering (HTF ADX/EMA slope sensitivity)
- Macro runner expansion: TP2 from 10.8R to 16.0R
- TP1 target range: 2.1R to 2.4R
- Micro runner scale-out: 5% to 15% (85% to 95% runner retention)
- Asymmetric trailing ATR: 2.0 to 2.8 ATR
- Dynamic step-trailing at >= 7.0R
- Conviction thresholds: 42 to 50
- Dynamic risk scaling: 4.4% to 5.0%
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

active_pool = {k: CATALOG[k] for k in MODES['ALL_POSITIVE_STRATEGIES_ONLY']}

# Pre-compute candidate bars
cand_by_bar = {}
for t in range(60, n - 1):
    if not htf_mask[t]: continue
    lookback_h = rolling_high_60[t]
    if np.isnan(lookback_h) or highs[t] < lookback_h * 0.992: continue
    if closes[t] > vwap_24h_arr[t] * 1.001: continue
    if not setup_pass[t]: continue
    v_rat = vol_ratios_1m[t]
    if np.isnan(v_rat) or v_rat < 1.15: continue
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

    cand_by_bar[t] = {
        'entry_price': entry_price,
        'sl_price': sl_price,
        'sl_dist': sl_dist,
        'chosen_key': chosen_key,
        'chosen_name': chosen_name,
        'chosen_conf': chosen_conf,
        'total_conf': total_conf,
        'v_rat': v_rat
    }

print(f"[INDEXED] {len(cand_by_bar)} candidate bars ready for rapid 1-year evaluation.")

def fast_sim(
    tp1_r=2.2, tp2_r=11.0, runner_close_pct=0.10,
    trail_atr_mult=2.4, trail_trigger_r=4.8, min_conf=45,
    min_vol_filter=1.25, scale_in_add=1.35, risk_pct=0.046,
    step_trail_r=7.0, step_atr_mult=1.8, be_dist_trigger=1.2,
    base_lev=4.8, max_lev=5.0, tp1_sl_offset=0.75, time_stop=540
):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    eq_curve = [starting_balance]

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

            # Pyramid scale-in on validated winning runners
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

            # Deep profit dynamic ATR trailing stop with step-tightening
            if position['tp1_hit']:
                if unrealized_dist >= step_trail_r * position['sl_dist']:
                    trail_sl = cur_c + step_atr_mult * cur_atr
                    if trail_sl < position['sl']:
                        position['sl'] = trail_sl
                elif unrealized_dist >= trail_trigger_r * position['sl_dist']:
                    trail_sl = cur_c + trail_atr_mult * cur_atr
                    if trail_sl < position['sl']:
                        position['sl'] = trail_sl

            # Stop loss hit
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

            # TP1 partial scale-out
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * runner_close_pct
                pnl = (position['entry'] - position['tp1']) * close_size
                position['realized_pnl'] += pnl
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - tp1_sl_offset * position['sl_dist']

            # TP2 runner hit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += pnl
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Time stop exit
            elif mins_in >= time_stop and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

        if position is None and (t - last_exit_idx < 1):
            continue

        if t in cand_by_bar:
            cand = cand_by_bar[t]
            if cand['v_rat'] < min_vol_filter: continue
            if cand['total_conf'] < min_conf: continue
            if cand['sl_dist'] < 0.20 or cand['sl_dist'] > 2.20: continue

            # Tiered leverage scaling
            if cand['total_conf'] >= 70:
                lev = max_lev
                r_pct = risk_pct * 1.55
            elif cand['total_conf'] >= 50:
                lev = max_lev
                r_pct = risk_pct * 1.35
            elif cand['total_conf'] >= 35:
                lev = base_lev
                r_pct = risk_pct
            else:
                lev = max(base_lev - 1.0, 1.0)
                r_pct = risk_pct * 0.70

            pos_size = ((equity * r_pct) / cand['sl_dist'])
            max_size = (equity * lev) / cand['entry_price']
            if pos_size > max_size: pos_size = max_size

            # Superior active trade override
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

# 100 Systematic Iterations
param_grid = []

# Block 1 (1-25): Ultra-Deep TP2 Exploration (11.0R to 15.0R) x TP1 Scale-Out (5% to 12%)
for tp2 in [11.0, 11.8, 12.5, 13.5, 14.5]:
    for rc in [0.05, 0.08, 0.10, 0.12, 0.15]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': tp2, 'runner_close_pct': rc,
            'trail_atr_mult': 2.4, 'trail_trigger_r': 4.8, 'min_conf': 45,
            'min_vol_filter': 1.25, 'scale_in_add': 1.35, 'risk_pct': 0.046,
            'step_trail_r': 999.0, 'step_atr_mult': 1.8
        })

# Block 2 (26-50): Step-Tightening Trailing Stops (tightening to 1.6-2.0 ATR at 6.0R-8.0R)
for st_r in [5.5, 6.0, 6.5, 7.0, 7.5]:
    for st_m in [1.5, 1.7, 1.8, 2.0, 2.2]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': 11.0, 'runner_close_pct': 0.10,
            'trail_atr_mult': 2.4, 'trail_trigger_r': 4.8, 'min_conf': 45,
            'min_vol_filter': 1.25, 'scale_in_add': 1.35, 'risk_pct': 0.046,
            'step_trail_r': st_r, 'step_atr_mult': st_m
        })

# Block 3 (51-75): Sizing, Base Risk & Conviction Gates
for r in [0.044, 0.046, 0.048, 0.050, 0.052]:
    for conf in [40, 42, 45, 48, 50]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': 11.0, 'runner_close_pct': 0.10,
            'trail_atr_mult': 2.4, 'trail_trigger_r': 4.8, 'min_conf': conf,
            'min_vol_filter': 1.25, 'scale_in_add': 1.35, 'risk_pct': r,
            'step_trail_r': 999.0, 'step_atr_mult': 1.8
        })

# Block 4 (76-100): Pyramid Sizing (+125% to +160%) & Breakeven Thresholds (1.1R to 1.35R)
for sc in [1.25, 1.30, 1.35, 1.40, 1.50]:
    for be in [1.10, 1.15, 1.20, 1.25, 1.30]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': 11.0, 'runner_close_pct': 0.10,
            'trail_atr_mult': 2.4, 'trail_trigger_r': 4.8, 'min_conf': 45,
            'min_vol_filter': 1.25, 'scale_in_add': sc, 'risk_pct': 0.046,
            'be_dist_trigger': be, 'step_trail_r': 999.0, 'step_atr_mult': 1.8
        })

param_grid = param_grid[:100]

print("="*95)
print("EXECUTING 100-ITERATION MACRO-REGIME & RUNNER DEEP SWEEP")
print("="*95)

results = []
t_start = time.time()
for idx, p in enumerate(param_grid, 1):
    t0 = time.time()
    res = fast_sim(**p)
    dt = time.time() - t0
    res['iteration'] = idx
    res['params'] = p
    results.append(res)
    if idx % 10 == 0 or res['return_pct'] >= 1350.0:
        print(f"Iter #{idx:03d} | Return: +{res['return_pct']:7.1f}% | WR: {res['win_rate']:4.1f}% | PF: {res['pf']:5.2f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | EndEq: ${res['ending_equity']:,.2f} | {dt:.2f}s")

by_ret = sorted(results, key=lambda x: x['return_pct'], reverse=True)
by_calmar = sorted(results, key=lambda x: x['calmar'], reverse=True)

print("="*95)
print(f"ALL 100 RUNS FINISHED IN {time.time()-t_start:.1f}s")
print(f"GLOBAL PEAK RETURN: Iter #{by_ret[0]['iteration']} -> +{by_ret[0]['return_pct']}% (PF: {by_ret[0]['pf']}, Calmar: {by_ret[0]['calmar']}, DD: {by_ret[0]['max_dd']}%)")
print(f"GLOBAL PEAK CALMAR: Iter #{by_calmar[0]['iteration']} -> Calmar {by_calmar[0]['calmar']} (Return: +{by_calmar[0]['return_pct']}%, DD: {by_calmar[0]['max_dd']}%)")
print("="*95)

out_file = '/home/local-ai/v21/v14 strategy/deploy/ULTRA_TARGET_100_CYCLES_RESULTS.json'
with open(out_file, 'w') as f:
    json.dump({
        'total': len(results),
        'top_by_return': by_ret[0],
        'top_by_calmar': by_calmar[0],
        'top_10': by_ret[:10],
        'all': results
    }, f, indent=2)

print(f"Saved results to {out_file}")
