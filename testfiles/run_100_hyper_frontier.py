#!/usr/bin/env python3
"""
Pinnacle 100-Iteration Exploration Script for V14 Dynamic Router (524,161 1m Bars).
Explores the +1,300% hyper-frontier:
- TP1 ratio: 2.1R to 2.5R
- TP2 target: 10.5R to 14.0R
- Runner scale-out: 10% to 20% (80% to 90% runner retention)
- Deep profit trailing stop: 2.0 to 3.0 ATR at 4.2R to 5.2R
- Min conviction filter: 40pt to 55pt
- Volume ratio gate: 1.20 to 1.35
- Pyramid expansion: +120% to +160%
- Risk per trade: 4.2% to 5.2%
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

# Pre-filter candidate bars with generous threshold (vol >= 1.15) for fast in-memory indexing
print("[PRE-COMPUTE] Indexing trigger bars across 524,161 candles...")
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

print(f"[PRE-COMPUTE] Indexed {len(cand_by_bar)} high-probability candidate bars.")

def fast_sim(
    tp1_r=2.2, tp2_r=11.0, runner_close_pct=0.15,
    trail_atr_mult=2.5, trail_trigger_r=4.8, min_conf=45,
    min_vol_filter=1.25, scale_in_add=1.35, risk_pct=0.046,
    base_lev=4.8, max_lev=5.0, be_dist_trigger=1.2,
    tp1_sl_offset=0.75, time_stop=540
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

            # Deep profit dynamic ATR trailing stop
            if position['tp1_hit'] and unrealized_dist >= trail_trigger_r * position['sl_dist']:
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

# Generate 100 distinct parameter combinations covering the target frontier
param_grid = []

# Block 1 (Iter 1-25): Fine-grain TP1 / TP2 & Runner Retention
for tp1 in [2.1, 2.2, 2.3, 2.4, 2.5]:
    for tp2 in [10.5, 11.0, 11.5, 12.0, 12.5]:
        param_grid.append({
            'tp1_r': tp1, 'tp2_r': tp2, 'runner_close_pct': 0.15,
            'trail_atr_mult': 2.5, 'trail_trigger_r': 4.8, 'min_conf': 45,
            'min_vol_filter': 1.25, 'scale_in_add': 1.35, 'risk_pct': 0.046
        })

# Block 2 (Iter 26-50): Runner Retention Ratios (10% to 22%) & Trailing ATR
for rc in [0.10, 0.12, 0.14, 0.16, 0.18]:
    for tr in [2.0, 2.2, 2.4, 2.5, 2.8]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': 11.0, 'runner_close_pct': rc,
            'trail_atr_mult': tr, 'trail_trigger_r': 4.8, 'min_conf': 45,
            'min_vol_filter': 1.25, 'scale_in_add': 1.35, 'risk_pct': 0.046
        })

# Block 3 (Iter 51-75): Risk % and Pyramid Scale-In Add
for r in [0.042, 0.044, 0.046, 0.048, 0.050]:
    for sc in [1.20, 1.30, 1.35, 1.40, 1.50]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': 11.0, 'runner_close_pct': 0.15,
            'trail_atr_mult': 2.5, 'trail_trigger_r': 4.8, 'min_conf': 45,
            'min_vol_filter': 1.25, 'scale_in_add': sc, 'risk_pct': r
        })

# Block 4 (Iter 76-100): Volume Gates & Trail Activation Trigger
for vg in [1.20, 1.22, 1.25, 1.28, 1.30]:
    for tt in [4.2, 4.5, 4.8, 5.0, 5.2]:
        param_grid.append({
            'tp1_r': 2.2, 'tp2_r': 11.0, 'runner_close_pct': 0.15,
            'trail_atr_mult': 2.5, 'trail_trigger_r': tt, 'min_conf': 45,
            'min_vol_filter': vg, 'scale_in_add': 1.35, 'risk_pct': 0.046
        })

param_grid = param_grid[:100]

print("="*95)
print("EXECUTING 100-ITERATION 1-YEAR HYPER-FRONTIER BACKTEST RUN")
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
    if idx % 10 == 0 or res['return_pct'] >= 1300.0:
        print(f"Iter #{idx:03d} | Return: +{res['return_pct']:7.1f}% | WR: {res['win_rate']:4.1f}% | PF: {res['pf']:5.2f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | EndEq: ${res['ending_equity']:,.2f} | {dt:.2f}s")

by_ret = sorted(results, key=lambda x: x['return_pct'], reverse=True)
by_calmar = sorted(results, key=lambda x: x['calmar'], reverse=True)

print("="*95)
print(f"COMPLETED 100 HYPER-FRONTIER RUNS IN {time.time()-t_start:.1f}s")
print(f"PEAK RETURN: Iter #{by_ret[0]['iteration']} -> +{by_ret[0]['return_pct']}% (PF: {by_ret[0]['pf']}, Calmar: {by_ret[0]['calmar']}, DD: {by_ret[0]['max_dd']}%)")
print(f"PEAK CALMAR: Iter #{by_calmar[0]['iteration']} -> Calmar {by_calmar[0]['calmar']} (Return: +{by_calmar[0]['return_pct']}%, DD: {by_calmar[0]['max_dd']}%)")
print("="*95)

out_file = '/home/local-ai/v21/v14 strategy/deploy/HYPER_FRONTIER_100_CYCLES_RESULTS.json'
with open(out_file, 'w') as f:
    json.dump({
        'total': len(results),
        'top_by_return': by_ret[0],
        'top_by_calmar': by_calmar[0],
        'top_10': by_ret[:10],
        'all': results
    }, f, indent=2)

print(f"Saved results to {out_file}")
