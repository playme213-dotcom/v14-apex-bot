import pandas as pd
import numpy as np
import bisect
import time
import json
import math
from run_exit_specialist_optimization import load_data_and_precompute

def convert_types(obj):
    if isinstance(obj, dict):
        return {k: convert_types(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [convert_types(v) for v in obj]
    elif isinstance(obj, (np.floating, float)):
        return round(float(obj), 4)
    elif isinstance(obj, (np.integer, int)):
        return int(obj)
    return obj

def run_sprint2_simulation(data, config):
    # Base Exit Architecture Settings
    be_mode = config.get('be_mode', 'R')
    be_val = config.get('be_val', 1.0)
    be_offset = config.get('be_offset', 0.05)
    tp1_r = config.get('tp1_r', 2.0)
    tp1_pct = config.get('tp1_pct', 0.40)
    
    # SPRINT 2: Runner Exit Mode
    # 'fixed_ladder': TP2 at fixed tp2_r (e.g. 3.5R closing remaining 60%)
    # 'exp_decay_trail': Ratchet SL behind peak price with exponentially tightening distance as R increases
    # 'half_life_time_decay': SL tightens toward market price based on time decay half-life after TP1
    # 'atr_exp_chase': Exponentially tightening ATR distance as runner reaches deeper into profit
    runner_mode = config.get('runner_mode', 'fixed_ladder')
    tp2_r = config.get('tp2_r', 3.5)
    
    # Exponential parameters
    # trail_dist_R(curr_R) = base_dist_R * exp(-decay_rate * (curr_R - tp1_r))
    exp_base_dist_r = config.get('exp_base_dist_r', 1.5)
    exp_decay_rate = config.get('exp_decay_rate', 0.20)
    exp_min_dist_r = config.get('exp_min_dist_r', 0.40) # floor so price doesn't get choked
    
    # Time half-life decay parameters
    time_decay_half_life_m = config.get('time_decay_half_life_m', 60) # minutes
    
    # Stagnation time exit
    stag_minutes = config.get('stag_minutes', 180)

    # Capital & Sizing
    leverage = config.get('leverage', 1.0)
    risk_pct = config.get('risk_pct', 0.015)
    cooldown_mins = config.get('cooldown_mins', 90)

    timestamps_min = data['timestamps_min']
    opens = data['opens']
    highs = data['highs']
    lows = data['lows']
    closes = data['closes']
    is_signal = data['is_signal']
    signal_entry = data['signal_entry']
    signal_sl = data['signal_sl']
    signal_sl_dist = data['signal_sl_dist']
    signal_atr = data['signal_atr']
    n = data['n']

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    
    in_pos = False
    entry_price = 0.0
    sl_price = 0.0
    init_sl = 0.0
    sl_dist = 0.0
    atr_val = 0.0
    entry_bar = 0
    entry_min = 0
    init_size = 0.0
    curr_size = 0.0
    trade_pnl = 0.0
    be_active = False
    tp1_hit = False
    tp1_min = 0
    highest_favorable_r = 0.0
    last_exit_min = -999999

    for t in range(15000, n):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # Manage open position
        if in_pos:
            mins_in = cur_t_min - entry_min
            curr_r = (entry_price - cur_l) / sl_dist
            if curr_r > highest_favorable_r:
                highest_favorable_r = curr_r

            # 1. Stagnation Exit (Flat cutoff before TP1)
            if not tp1_hit and mins_in >= stag_minutes:
                exit_price = cur_c
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({
                    'pnl': trade_pnl,
                    'reason': 'TIME_EXIT',
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 2. Breakeven Gate
            if not be_active:
                if cur_l <= entry_price - be_val * sl_dist:
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 3. Dynamic Runner Trailing Logic (Active After TP1)
            if tp1_hit:
                if runner_mode == 'exp_decay_trail':
                    # Exponential decay: as peak R grows beyond TP1, trailing stop distance compresses exponentially
                    r_above_tp1 = max(0.0, highest_favorable_r - tp1_r)
                    current_trail_dist_r = max(exp_min_dist_r, exp_base_dist_r * math.exp(-exp_decay_rate * r_above_tp1))
                    
                    # Trailing SL price pegged behind lowest price seen (for short)
                    lowest_seen = entry_price - highest_favorable_r * sl_dist
                    new_sl = lowest_seen + current_trail_dist_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

                elif runner_mode == 'half_life_time_decay':
                    # Decays trailing stop towards market price as time lingers post-TP1
                    mins_since_tp1 = cur_t_min - tp1_min
                    decay_factor = 1.0 - math.exp(-math.log(2) * mins_since_tp1 / time_decay_half_life_m)
                    # Starts locking +1.0R, then gradually tightens up to highest_favorable_r - 0.5R
                    base_lock_price = entry_price - 1.0 * sl_dist
                    peak_price = entry_price - highest_favorable_r * sl_dist
                    target_tight_price = peak_price + 0.5 * sl_dist
                    decayed_sl = base_lock_price - decay_factor * (base_lock_price - target_tight_price)
                    if decayed_sl < sl_price:
                        sl_price = decayed_sl

                elif runner_mode == 'atr_exp_chase':
                    # Tightens ATR multiple exponentially as price drops
                    r_above_tp1 = max(0.0, highest_favorable_r - tp1_r)
                    atr_mult = max(0.75, 2.0 * math.exp(-0.25 * r_above_tp1))
                    ratchet_sl = cur_c + atr_mult * atr_val
                    if ratchet_sl < sl_price:
                        sl_price = ratchet_sl

            # 4. Stop Loss / Trailing Hit Check
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'SL'
                elif tp1_hit:
                    reason = 'EXP_RUNNER_TRAIL' if 'exp' in runner_mode or 'half' in runner_mode else 'TRAIL_STOP'
                else:
                    reason = 'BE_STOP'

                trades.append({
                    'pnl': trade_pnl,
                    'reason': reason,
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 5. Take Profit Exits
            # TP1
            if not tp1_hit:
                tp1_target = entry_price - tp1_r * sl_dist
                if cur_l <= tp1_target:
                    tp1_hit = True
                    tp1_min = cur_t_min
                    close_size = init_size * tp1_pct
                    pnl = (entry_price - tp1_target) * close_size
                    trade_pnl += pnl
                    curr_size -= close_size
                    be_active = True
                    # Immediate lock to breakeven + buffer
                    sl_price = entry_price - be_offset * sl_dist

            # Fixed ladder TP2 (only active if runner_mode == 'fixed_ladder')
            if runner_mode == 'fixed_ladder' and tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    pnl = (entry_price - tp2_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl,
                        'reason': 'TP2_RUNNER',
                        'bars': t - entry_bar,
                        'highest_r': highest_favorable_r
                    })
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

        # Check for new entry
        if not in_pos:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            if is_signal[t]:
                entry_price = signal_entry[t]
                sl_price = signal_sl[t]
                init_sl = sl_price
                sl_dist = signal_sl_dist[t]
                atr_val = signal_atr[t]

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                max_allowable = (equity * leverage) / entry_price
                if position_size > max_allowable:
                    position_size = max_allowable

                in_pos = True
                entry_bar = t
                entry_min = cur_t_min
                init_size = position_size
                curr_size = position_size
                trade_pnl = 0.0
                be_active = False
                tp1_hit = False
                tp1_min = 0
                highest_favorable_r = 0.0

    if len(trades) == 0:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'calmar': 0.0}

    res_df = pd.DataFrame(trades)
    wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
    losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
    pf = wins / losses if losses > 0 else 999.0
    net_pnl = res_df['pnl'].sum()
    win_count = len(res_df[res_df['pnl'] > 0])
    win_rate = (win_count / len(res_df)) * 100

    eq_curve = [starting_balance]
    for p in res_df['pnl']:
        eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    dd_series = ((s_eq - s_eq.cummax()) / s_eq.cummax()) * 100
    max_dd = dd_series.min()
    reasons = res_df['reason'].value_counts().to_dict()
    ret_pct = (net_pnl / starting_balance) * 100
    calmar = ret_pct / abs(max_dd) if abs(max_dd) > 0.001 else ret_pct

    # Calculate average runner R-multiple for wins
    avg_highest_r = res_df['highest_r'].mean()
    runner_exits = res_df[res_df['reason'].isin(['TP2_RUNNER', 'EXP_RUNNER_TRAIL', 'TRAIL_STOP'])]
    avg_runner_pnl = runner_exits['pnl'].mean() if len(runner_exits) > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 2),
        'avg_highest_r': round(float(avg_highest_r), 2),
        'avg_runner_pnl': round(float(avg_runner_pnl), 2),
        'reasons': reasons
    }

def run_sprint2_suite():
    data = load_data_and_precompute()
    print("\n" + "="*80)
    print("STARTING SPRINT 2: EXPONENTIAL DECAYING TRAILING STOPS VS FIXED LADDER EXITS")
    print("="*80)

    sprint2_results = []

    # 1. Benchmark: Fixed Ladder Exits (TP2 @ 3.5R, 4.0R, 4.5R, 5.0R)
    print("\n>>> [BENCHMARK] Fixed Ladder Exits (TP2 at fixed targets)...")
    for tp2_target in [3.0, 3.5, 4.0, 4.5, 5.0]:
        cfg = {
            'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp1_pct': 0.40,
            'runner_mode': 'fixed_ladder', 'tp2_r': tp2_target,
            'stag_minutes': 180, 'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_sprint2_simulation(data, cfg)
        res['name'] = f"Fixed Ladder TP2 @ {tp2_target}R"
        res['cfg'] = cfg
        sprint2_results.append(res)
        print(f"| {res['name']:<28} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} | Runner Avg: ${res['avg_runner_pnl']:6.2f} |")

    # 2. Exponential Decaying Trailing Stops (compresses trail distance as peak R grows)
    print("\n>>> [EXPONENTIAL DECAY] Dynamic Trailing Stop Distance Compressing with Profit...")
    # Base dist: 1.2R, 1.5R, 1.8R, 2.0R
    # Decay rate: 0.10, 0.15, 0.20, 0.30
    # Min dist floor: 0.3R, 0.4R, 0.5R
    exp_configs = [
        (1.2, 0.15, 0.3),
        (1.2, 0.20, 0.4),
        (1.5, 0.10, 0.4),
        (1.5, 0.15, 0.4),
        (1.5, 0.20, 0.5),
        (1.8, 0.15, 0.4),
        (1.8, 0.20, 0.5),
        (2.0, 0.15, 0.5),
        (2.0, 0.25, 0.4)
    ]
    for b_dist, d_rate, m_dist in exp_configs:
        cfg = {
            'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp1_pct': 0.40,
            'runner_mode': 'exp_decay_trail',
            'exp_base_dist_r': b_dist, 'exp_decay_rate': d_rate, 'exp_min_dist_r': m_dist,
            'stag_minutes': 180, 'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_sprint2_simulation(data, cfg)
        res['name'] = f"ExpDecay(base={b_dist}R, rate={d_rate}, floor={m_dist}R)"
        res['cfg'] = cfg
        sprint2_results.append(res)
        print(f"| {res['name']:<38} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} | Runner Avg: ${res['avg_runner_pnl']:6.2f} |")

    # 3. Post-TP1 Time Decay Half-Life Exits
    print("\n>>> [TIME HALF-LIFE] Post-TP1 Half-Life Ratchet...")
    for half_life in [30, 45, 60, 90, 120]:
        cfg = {
            'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp1_pct': 0.40,
            'runner_mode': 'half_life_time_decay',
            'time_decay_half_life_m': half_life,
            'stag_minutes': 180, 'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_sprint2_simulation(data, cfg)
        res['name'] = f"TimeHalfLife({half_life}m)"
        res['cfg'] = cfg
        sprint2_results.append(res)
        print(f"| {res['name']:<38} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} | Runner Avg: ${res['avg_runner_pnl']:6.2f} |")

    # 4. Exponential ATR Dynamic Chase
    print("\n>>> [ATR EXP CHASE] Exponential ATR Chase...")
    cfg = {
        'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.05,
        'tp1_r': 2.0, 'tp1_pct': 0.40,
        'runner_mode': 'atr_exp_chase',
        'stag_minutes': 180, 'leverage': 1.0, 'risk_pct': 0.015
    }
    res = run_sprint2_simulation(data, cfg)
    res['name'] = "Exp ATR Dynamic Chase"
    res['cfg'] = cfg
    sprint2_results.append(res)
    print(f"| {res['name']:<38} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} | Runner Avg: ${res['avg_runner_pnl']:6.2f} |")

    sprint2_results.sort(key=lambda x: (x['calmar'], x['net_pnl']), reverse=True)

    print("\n" + "="*80)
    print("SPRINT 2 TOP 5 PERFORMING EXIT PROTOCOLS (1x Spot):")
    print("="*80)
    for i, r in enumerate(sprint2_results[:5], 1):
        print(f"#{i} {r['name']:<40} | Net: +${r['net_pnl']:8.2f} (+{r['return_pct']:5.2f}%) | PF: {r['pf']:5.3f} | WR: {r['win_rate']:5.2f}% | MaxDD: {r['max_dd']:5.2f}% | Calmar: {r['calmar']:5.2f} | Exits: {r['reasons']}")

    # Leverage scaling on the #1 Sprint 2 champion
    champ = sprint2_results[0]
    champ_cfg = champ['cfg']
    print(f"\n[LEVERAGE SCALING] Testing #1 Champion ({champ['name']}) across 1x-5x:")
    champ_scaling = {}
    for lev, risk, lbl in [(1.0, 0.015, "1.0x Spot (Safe)"), (2.0, 0.025, "2.0x Conservative"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (4.0, 0.045, "4.0x Aggressive"), (5.0, 0.050, "5.0x Max Strike")]:
        c = dict(champ_cfg)
        c['leverage'] = lev
        c['risk_pct'] = risk
        res = run_sprint2_simulation(data, c)
        champ_scaling[f"{int(lev)}x"] = {
            'tier': lbl, 'leverage': lev, 'risk_pct': risk, 'metrics': res
        }
        print(f"| {lbl:<22} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    # Save to JSON audit
    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT2_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint2_results': sprint2_results,
            'top_champion': champ,
            'champion_scaling': champ_scaling
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 2 audit saved to {out_path}.")

if __name__ == '__main__':
    run_sprint2_suite()
