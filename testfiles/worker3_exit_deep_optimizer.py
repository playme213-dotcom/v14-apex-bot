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

print("[WORKER3] Pre-filtering trigger candidate bars across 524,161 1m bars...")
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

print(f"[WORKER3] Candidate bars identified: {len(candidate_bars)}")
cand_by_bar = {c['t']: c for c in candidate_bars}

def simulate_worker3(
    base_lev=4.8, max_lev=5.0, tp1_r=2.0, tp2_r=11.0,
    risk_pct=0.046, runner_close_pct=0.25, time_stop=540,
    # Scale-in Pyramid parameters
    scale_in_add=1.35, scale_in_dist_r=1.2, max_scale_ins=1,
    scale_in_conf_min=20,
    # Breakeven Ratchet parameters
    be_dist_trigger=1.2, be_lock_offset_r=0.0, # 0.0 means lock exact entry; >0 means lock profit (e.g. 0.2R)
    # Volatility Trailing Stop parameters
    trail_atr_mult=2.5, trail_trigger_r=4.8,
    trail_step_tightening=False, # whether trail tightens (e.g. mult reduces at higher R)
    tp1_sl_offset=0.75,
    min_dist_sl=0.20, max_dist_sl=2.20,
    tier1_mult=1.55, tier2_mult=1.35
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
            curr_r = unrealized_dist / position['sl_dist']

            # Volatility acceleration early lock (at 1.0R move SL to entry - 0.25*sl_dist)
            if not position['tp1_hit'] and not position['vol_accel_locked']:
                if curr_r >= 1.0:
                    position['sl'] = position['entry'] - 0.25 * position['sl_dist']
                    position['vol_accel_locked'] = True

            # Breakeven ratchet trigger
            if not position['be_active'] and cur_l <= (position['entry'] - be_dist_trigger * position['sl_dist']):
                # Lock entry minus offset (offset > 0 locks profit)
                target_sl = position['entry'] - be_lock_offset_r * position['sl_dist']
                position['sl'] = min(position['sl'], target_sl)
                position['be_active'] = True

            # Scale-in Pyramid into winning trade
            if position['be_active'] and position['scale_in_count'] < max_scale_ins:
                if curr_r >= scale_in_dist_r:
                    for s_key, s_data in active_pool.items():
                        if s_key != position['origin_key'] and s_data['sig'][t] and s_data['weight'] >= scale_in_conf_min:
                            add_size = position['orig_size'] * scale_in_add
                            max_total = (equity * max_lev) / cur_c
                            if position['curr_size'] + add_size <= max_total:
                                new_size = position['curr_size'] + add_size
                                position['entry'] = ((position['entry'] * position['curr_size']) + (cur_c * add_size)) / new_size
                                position['curr_size'] = new_size
                                position['sl'] = min(position['sl'], position['entry'])
                                position['scale_in_count'] += 1
                                break

            # Deep Trailing Stops
            if position['tp1_hit'] and curr_r >= trail_trigger_r:
                eff_mult = trail_atr_mult
                if trail_step_tightening and curr_r >= 7.0:
                    eff_mult = max(1.5, trail_atr_mult * 0.75) # tighten trail in late stage
                trail_sl = cur_c + eff_mult * cur_atr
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
                equity += pnl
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

# Build Sweep focusing exclusively on Worker 3 topics:
# 1. Exit Strategies (tp1_r, tp2_r, runner_close_pct, time_stop, tp1_sl_offset)
# 2. Deep Trailing Stops (trail_trigger_r, trail_atr_mult, trail_step_tightening)
# 3. Scale-In Pyramid Timing (scale_in_add, scale_in_dist_r, max_scale_ins, scale_in_conf_min)
# 4. Breakeven Ratchets (be_dist_trigger, be_lock_offset_r)

experiments = []

# Baseline #43 from previous run
base_params = {
    'risk_pct': 0.046, 'tp1_r': 2.0, 'tp2_r': 11.0, 'runner_close_pct': 0.25,
    'scale_in_add': 1.35, 'scale_in_dist_r': 1.2, 'max_scale_ins': 1, 'scale_in_conf_min': 20,
    'be_dist_trigger': 1.2, 'be_lock_offset_r': 0.0,
    'trail_atr_mult': 2.5, 'trail_trigger_r': 4.8, 'trail_step_tightening': False,
    'tp1_sl_offset': 0.75, 'time_stop': 540
}

# Dimension 1: Breakeven Ratchet Dynamics (trigger distance and profit lock offset)
for be_dist in [1.0, 1.1, 1.2, 1.3, 1.4, 1.5]:
    for be_offset in [0.0, 0.1, 0.2, 0.25]:
        p = dict(base_params)
        p['be_dist_trigger'] = be_dist
        p['be_lock_offset_r'] = be_offset
        p['experiment_group'] = 'BE_RATCHET'
        experiments.append(p)

# Dimension 2: Scale-In Pyramid Timing & Sizing
for sc_add in [0.0, 0.5, 0.75, 1.0, 1.2, 1.35, 1.5, 1.75]:
    for sc_dist in [0.8, 1.0, 1.2, 1.5, 2.0]:
        p = dict(base_params)
        p['scale_in_add'] = sc_add
        p['scale_in_dist_r'] = sc_dist
        p['experiment_group'] = 'PYRAMID_TIMING'
        experiments.append(p)

for max_sc in [1, 2]:
    for sc_conf in [10, 20, 30]:
        p = dict(base_params)
        p['max_scale_ins'] = max_sc
        p['scale_in_conf_min'] = sc_conf
        p['experiment_group'] = 'PYRAMID_SCALE_COUNT'
        experiments.append(p)

# Dimension 3: Deep Trailing Stops & Step Tightening
for tt_r in [3.5, 4.0, 4.5, 4.8, 5.0, 5.5, 6.0]:
    for tr_mult in [1.8, 2.0, 2.2, 2.5, 2.8, 3.0, 3.5]:
        for tighten in [False, True]:
            p = dict(base_params)
            p['trail_trigger_r'] = tt_r
            p['trail_atr_mult'] = tr_mult
            p['trail_step_tightening'] = tighten
            p['experiment_group'] = 'DEEP_TRAILING_STOP'
            experiments.append(p)

# Dimension 4: Exit Strategies (TP1, TP2, Runner Close %, SL offset after TP1, Time stop)
for tp1 in [1.5, 1.8, 2.0, 2.2, 2.5]:
    for rc in [0.15, 0.20, 0.25, 0.30, 0.35]:
        p = dict(base_params)
        p['tp1_r'] = tp1
        p['runner_close_pct'] = rc
        p['experiment_group'] = 'TP1_SCALE_OUT'
        experiments.append(p)

for tp2 in [9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 16.0]:
    for tp1_offset in [0.5, 0.75, 1.0, 1.25]:
        p = dict(base_params)
        p['tp2_r'] = tp2
        p['tp1_sl_offset'] = tp1_offset
        p['experiment_group'] = 'TP2_AND_OFFSET'
        experiments.append(p)

for ts in [360, 480, 540, 720, 1080]:
    p = dict(base_params)
    p['time_stop'] = ts
    p['experiment_group'] = 'TIME_STOP'
    experiments.append(p)

print(f"[WORKER3] Total experiments constructed: {len(experiments)}")

results = []
t_start = time.time()
best_calmar = 0.0
best_return = 0.0
best_p = None

for idx, p in enumerate(experiments, 1):
    grp = p.pop('experiment_group')
    res = simulate_worker3(**p)
    p['experiment_group'] = grp
    entry = {
        'idx': idx,
        'group': grp,
        'params': p,
        'metrics': res
    }
    results.append(entry)
    if res['calmar'] > best_calmar:
        best_calmar = res['calmar']
        best_return = res['return_pct']
        best_p = entry
        print(f"[*] NEW APEX CALMAR! Iter #{idx:03d} [{grp}] Return: +{res['return_pct']:.1f}% | WR: {res['win_rate']:.1f}% | PF: {res['pf']:.3f} | DD: {res['max_dd']:.2f}% | Calmar: {res['calmar']:.3f}")
    elif idx % 25 == 0:
        print(f"Iter #{idx:03d}/{len(experiments)} [{grp}] Return: +{res['return_pct']:.1f}% | Calmar: {res['calmar']:.2f} | PF: {res['pf']:.2f}")

tot_time = time.time() - t_start
print(f"\n[WORKER3] Complete! Executed {len(experiments)} full 1-year backtests in {tot_time:.2f}s")
print(f"Global Peak Calmar: {best_calmar:.3f} (Return: +{best_return:.1f}%)")

out_file = '/home/local-ai/v21/STRATEGY_RESULTS/WORKER3_EXITS_PYRAMID_RATCHET_RESULTS.json'
with open(out_file, 'w') as f:
    json.dump({
        'total_tested': len(experiments),
        'execution_seconds': tot_time,
        'apex': best_p,
        'all_results': results
    }, f, indent=2)

print(f"Saved results to {out_file}")
