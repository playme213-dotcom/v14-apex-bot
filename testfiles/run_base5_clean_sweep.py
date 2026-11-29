import os, sys, time, json
from concurrent.futures import ProcessPoolExecutor, as_completed
import pandas as pd
import numpy as np

# Load precomputed setup
from run_base5_plus_expansion_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

BASE_5 = ['S_APEX', 'S_VWAS', 'S_CVD', 'S_DPO', 'S_PPO']

def run_clean_sim(cfg):
    w_name = cfg['name']
    active_keys = cfg['strategies']
    cooldown = cfg.get('cooldown', 60)
    min_vol = cfg.get('min_vol', 1.40)
    min_conf = cfg.get('min_conf', 25)

    active_pool = {k: CATALOG[k] for k in active_keys}

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_thresh'] * position['sl_dist']:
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

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        triggered_candidates = []
        total_conf = 0
        for s_key, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered_candidates.append((s_data['name'], s_data['weight'], s_data['profile']))
                total_conf += s_data['weight']

        if len(triggered_candidates) == 0: continue
        if total_conf < min_conf: continue

        triggered_candidates.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf, chosen_prof = triggered_candidates[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < min_vol: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        if total_conf >= 75: lev = 5.0; r_pct = 0.045
        elif total_conf >= 50: lev = 3.0; r_pct = 0.035
        elif total_conf >= 35: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        if position is not None:
            is_higher_individual = chosen_conf > position['chosen_conf']
            is_higher_total = total_conf > position['total_conf']
            if is_higher_individual or is_higher_total:
                realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += realized_pnl
                trades.append(realized_pnl)
                overrides_count += 1
                position = None
            else:
                continue

        if position is None:
            strat_counts[chosen_strat] = strat_counts.get(chosen_strat, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_prof['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_prof['tp2'] * sl_dist, 2),
                'be_thresh': chosen_prof['be'],
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_strat
            }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0 if len(trades) > 0 else 0
    trades_per_month = round(len(trades) / 12.0, 1)

    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'worker': w_name,
        'strat_count': len(active_keys),
        'strategies_active': [CATALOG[k]['name'] for k in active_keys],
        'trades': len(trades),
        'trades_per_month': trades_per_month,
        'win_rate': round(win_rate, 2),
        'wins': len(wins),
        'losses': len(losses),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count,
        'strat_distribution': strat_counts
    }

# 8 Workers Starting from Base 5 and Adding Exactly +1 Strategy per Worker
roster = [
    # Worker 7: Baseline Control (Base 5 Strategies)
    {'name': 'Worker-0 (Control: Base 5 Strategies Alone)', 'strategies': BASE_5},

    # Worker 1: 6 Strategies (Base 5 + Trend KST Surge)
    {'name': 'Worker-1 (6 Strats: Base 5 + KST Surge)', 'strategies': BASE_5 + ['S_KST']},
    
    # Worker 2: 7 Strategies (Base 5 + KST + Williams %R)
    {'name': 'Worker-2 (7 Strats: Base 5 + KST + Williams %R)', 'strategies': BASE_5 + ['S_KST', 'S_WR']},
    
    # Worker 3: 8 Strategies (Base 5 + KST + WR + MFI)
    {'name': 'Worker-3 (8 Strats: Base 5 + KST + WR + MFI)', 'strategies': BASE_5 + ['S_KST', 'S_WR', 'S_MFI']},
    
    # Worker 4: 9 Strategies (Base 5 + KST + WR + MFI + CCI)
    {'name': 'Worker-4 (9 Strats: Base 5 + KST + WR + MFI + CCI)', 'strategies': BASE_5 + ['S_KST', 'S_WR', 'S_MFI', 'S_CCI']},
    
    # Worker 5: 10 Strategies (Base 5 + KST + WR + MFI + CCI + Vortex)
    {'name': 'Worker-5 (10 Strats: Base 5 + Above + Vortex)', 'strategies': BASE_5 + ['S_KST', 'S_WR', 'S_MFI', 'S_CCI', 'S_VORTEX']},
    
    # Worker 6: 11 Strategies (Base 5 + KST + WR + MFI + CCI + Vortex + Vol Burst)
    {'name': 'Worker-6 (11 Strats: Base 5 + Above + Vol Burst)', 'strategies': BASE_5 + ['S_KST', 'S_WR', 'S_MFI', 'S_CCI', 'S_VORTEX', 'S_VOL_BURST']},
    
    # Worker 7: Elite 7 (Base 5 + Vortex + Vol Burst)
    {'name': 'Worker-7 (7 Strats Selective: Base 5 + Vortex + Vol Burst)', 'strategies': BASE_5 + ['S_VORTEX', 'S_VOL_BURST']},
]

print(f"\n[SWARM LAUNCH] Dispatching 8 workers across Base 5 + N strategy additions (Standard Mode)...")
t_sim_start = time.time()
results = []
with ProcessPoolExecutor(max_workers=8) as executor:
    futures = {executor.submit(run_clean_sim, cfg): cfg['name'] for cfg in roster}
    for fut in as_completed(futures):
        res = fut.result()
        results.append(res)
        print(f"[{res['worker']:60}] Strats: {res['strat_count']:2} | Trades: {res['trades']:3} ({res['trades_per_month']:4.1f}/mo) | Overrides: {res['overrides']:2} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")

results.sort(key=lambda x: x['strat_count'])

OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/BASE5_PLUS_EXPANSION_STANDARD_1YEAR_RESULTS.json'
with open(OUT_JSON, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[SWARM COMPLETE] Finished Base 5 + N expansion audit in {time.time()-t_sim_start:.2f}s!")
