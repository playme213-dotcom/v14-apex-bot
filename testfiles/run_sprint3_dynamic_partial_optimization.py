import pandas as pd
import numpy as np
import bisect
import time
import json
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

def run_sprint3_simulation(data, config):
    be_val = config.get('be_val', 1.0)
    be_offset = config.get('be_offset', 0.05)
    tp1_r = config.get('tp1_r', 2.0)
    tp2_r = config.get('tp2_r', 3.5)
    trail_trigger_r = config.get('trail_trigger_r', 2.5)
    trail_lock_r = config.get('trail_lock_r', 1.0)
    stag_minutes = config.get('stag_minutes', 180)

    # Dynamic Volatility TP1 Distribution Parameters
    # mode: 'static' vs 'dynamic_atr'
    scaling_mode = config.get('scaling_mode', 'static')
    static_tp1_pct = config.get('static_tp1_pct', 0.40)
    
    # Thresholds for dynamic ATR sizing
    atr_high_threshold = config.get('atr_high_threshold', 1.0)
    atr_low_threshold = config.get('atr_low_threshold', 0.6)
    tp1_pct_high_atr = config.get('tp1_pct_high_atr', 0.30)
    tp1_pct_mid_atr = config.get('tp1_pct_mid_atr', 0.40)
    tp1_pct_low_atr = config.get('tp1_pct_low_atr', 0.50)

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
    sl_dist = 0.0
    atr_val = 0.0
    entry_bar = 0
    entry_min = 0
    init_size = 0.0
    curr_size = 0.0
    assigned_tp1_pct = 0.40
    trade_pnl = 0.0
    be_active = False
    tp1_hit = False
    runner_trailed = False
    highest_favorable_r = 0.0
    last_exit_min = -999999

    for t in range(15000, n):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if in_pos:
            mins_in = cur_t_min - entry_min
            curr_r = (entry_price - cur_l) / sl_dist
            if curr_r > highest_favorable_r:
                highest_favorable_r = curr_r

            # 1. Stagnation cut
            if not tp1_hit and mins_in >= stag_minutes:
                exit_price = cur_c
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({
                    'pnl': trade_pnl,
                    'reason': 'TIME_EXIT',
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r,
                    'atr': atr_val,
                    'tp1_pct': assigned_tp1_pct
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 2. Breakeven Gate
            if not be_active:
                if cur_l <= entry_price - be_val * sl_dist:
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 3. Runner Trailing Lock
            if tp1_hit and not runner_trailed:
                if cur_l <= entry_price - trail_trigger_r * sl_dist:
                    runner_trailed = True
                    new_sl = entry_price - trail_lock_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

            # 4. Stop Loss / Trailing Stop Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'SL'
                elif runner_trailed:
                    reason = 'TRAIL_PROFIT'
                else:
                    reason = 'BE_STOP'

                trades.append({
                    'pnl': trade_pnl,
                    'reason': reason,
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r,
                    'atr': atr_val,
                    'tp1_pct': assigned_tp1_pct
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 5. TP1 Hit
            if not tp1_hit:
                tp1_target = entry_price - tp1_r * sl_dist
                if cur_l <= tp1_target:
                    tp1_hit = True
                    close_size = init_size * assigned_tp1_pct
                    pnl = (entry_price - tp1_target) * close_size
                    trade_pnl += pnl
                    curr_size -= close_size
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 6. TP2 Runner Hit
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    pnl = (entry_price - tp2_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl,
                        'reason': 'TP2_RUNNER',
                        'bars': t - entry_bar,
                        'highest_r': highest_favorable_r,
                        'atr': atr_val,
                        'tp1_pct': assigned_tp1_pct
                    })
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

        if not in_pos:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            if is_signal[t]:
                entry_price = signal_entry[t]
                sl_price = signal_sl[t]
                sl_dist = signal_sl_dist[t]
                atr_val = signal_atr[t]

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                max_allowable = (equity * leverage) / entry_price
                if position_size > max_allowable:
                    position_size = max_allowable

                # Determine TP1 partial percentage dynamically based on 1H ATR size
                if scaling_mode == 'static':
                    assigned_tp1_pct = static_tp1_pct
                elif scaling_mode == 'dynamic_atr':
                    if atr_val >= atr_high_threshold:
                        assigned_tp1_pct = tp1_pct_high_atr # e.g. 0.30 (let 70% run in volatile trending regimes)
                    elif atr_val <= atr_low_threshold:
                        assigned_tp1_pct = tp1_pct_low_atr  # e.g. 0.50 (bank 50% quick in low ATR compression)
                    else:
                        assigned_tp1_pct = tp1_pct_mid_atr  # e.g. 0.40 (standard balanced)

                in_pos = True
                entry_bar = t
                entry_min = cur_t_min
                init_size = position_size
                curr_size = position_size
                trade_pnl = 0.0
                be_active = False
                tp1_hit = False
                runner_trailed = False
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

    # Distribution of assigned TP1 sizes
    tp1_allocations = res_df['tp1_pct'].value_counts().to_dict()

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 2),
        'reasons': reasons,
        'tp1_allocations': tp1_allocations
    }

def run_sprint3_suite():
    data = load_data_and_precompute()
    print("\n" + "="*80)
    print("STARTING SPRINT 3: DYNAMIC PARTIAL TAKE-PROFIT SCALING BASED ON 1H ATR SIZE")
    print("="*80)

    results_sprint3 = []

    # 1. Baseline: Static allocations (30/70, 40/60, 50/50)
    print("\n>>> [BENCHMARK] Static Take-Profit Allocations...")
    for static_pct in [0.30, 0.40, 0.50]:
        cfg = {
            'scaling_mode': 'static',
            'static_tp1_pct': static_pct,
            'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp2_r': 3.5,
            'trail_trigger_r': 2.5, 'trail_lock_r': 1.0,
            'stag_minutes': 180, 'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_sprint3_simulation(data, cfg)
        res['name'] = f"Static TP1({int(static_pct*100)}%) / TP2({int((1-static_pct)*100)}%)"
        res['cfg'] = cfg
        results_sprint3.append(res)
        print(f"| {res['name']:<35} | Net: +${res['net_pnl']:8.2f} (+{res['return_pct']:5.2f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} |")

    # 2. Dynamic ATR Partial Scaling Grid
    # High ATR threshold: 0.8, 1.0, 1.2
    # Low ATR threshold: 0.5, 0.6, 0.7
    # Combinations of (high_pct, mid_pct, low_pct)
    # (0.30, 0.40, 0.50), (0.25, 0.40, 0.55), (0.35, 0.45, 0.55), (0.20, 0.40, 0.60)
    print("\n>>> [DYNAMIC ATR SCALING] Evaluating Volatility-Adaptive Partial Scaling...")
    pct_combos = [
        (0.30, 0.40, 0.50, "Standard 30/40/50"),
        (0.25, 0.40, 0.55, "Aggressive Runner 25/40/55"),
        (0.35, 0.40, 0.50, "Balanced 35/40/50"),
        (0.20, 0.40, 0.60, "Maximum Asymmetry 20/40/60"),
        (0.30, 0.35, 0.50, "Heavy Runner 30/35/50"),
    ]
    threshold_combos = [
        (1.0, 0.6),
        (1.2, 0.6),
        (0.8, 0.5),
        (1.0, 0.5),
        (1.2, 0.7)
    ]

    for p_hi, p_mid, p_lo, desc in pct_combos:
        for t_hi, t_lo in threshold_combos:
            cfg = {
                'scaling_mode': 'dynamic_atr',
                'atr_high_threshold': t_hi,
                'atr_low_threshold': t_lo,
                'tp1_pct_high_atr': p_hi,
                'tp1_pct_mid_atr': p_mid,
                'tp1_pct_low_atr': p_lo,
                'be_val': 1.0, 'be_offset': 0.05,
                'tp1_r': 2.0, 'tp2_r': 3.5,
                'trail_trigger_r': 2.5, 'trail_lock_r': 1.0,
                'stag_minutes': 180, 'leverage': 1.0, 'risk_pct': 0.015
            }
            res = run_sprint3_simulation(data, cfg)
            res['name'] = f"Dynamic ATR({desc}, Thresh={t_hi}/{t_lo})"
            res['cfg'] = cfg
            results_sprint3.append(res)
            print(f"| {res['name']:<48} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} | Alloc: {res['tp1_allocations']} |")

    results_sprint3.sort(key=lambda x: (x['calmar'], x['net_pnl']), reverse=True)

    print("\n" + "="*80)
    print("SPRINT 3 TOP 5 GLOBAL CHAMPIONS (1x Spot):")
    print("="*80)
    for i, r in enumerate(results_sprint3[:5], 1):
        print(f"#{i} {r['name']:<50} | Net: +${r['net_pnl']:8.2f} (+{r['return_pct']:5.2f}%) | PF: {r['pf']:5.3f} | WR: {r['win_rate']:5.2f}% | MaxDD: {r['max_dd']:5.2f}% | Calmar: {r['calmar']:5.2f}")

    # Leverage scaling on the #1 Sprint 3 Champion
    champ = results_sprint3[0]
    champ_cfg = champ['cfg']
    print(f"\n[LEVERAGE SCALING] Testing #1 Champion ({champ['name']}) across 1x-5x:")
    champ_scaling = {}
    for lev, risk, lbl in [(1.0, 0.015, "1.0x Spot (Safe)"), (2.0, 0.025, "2.0x Conservative"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (4.0, 0.045, "4.0x Aggressive"), (5.0, 0.050, "5.0x Max Strike")]:
        c = dict(champ_cfg)
        c['leverage'] = lev
        c['risk_pct'] = risk
        res = run_sprint3_simulation(data, c)
        champ_scaling[f"{int(lev)}x"] = {
            'tier': lbl, 'leverage': lev, 'risk_pct': risk, 'metrics': res
        }
        print(f"| {lbl:<22} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    # Save JSON audit
    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT3_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint3_results': results_sprint3,
            'top_champion': champ,
            'champion_scaling': champ_scaling
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 3 audit saved to {out_path}.")

if __name__ == '__main__':
    run_sprint3_suite()
