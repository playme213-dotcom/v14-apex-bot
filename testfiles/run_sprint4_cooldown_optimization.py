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

def run_sprint4_simulation(data, config):
    be_val = config.get('be_val', 1.0)
    be_offset = config.get('be_offset', 0.05)
    tp1_r = config.get('tp1_r', 2.0)
    tp2_r = config.get('tp2_r', 3.5)
    trail_trigger_r = config.get('trail_trigger_r', 2.5)
    trail_lock_r = config.get('trail_lock_r', 1.0)
    stag_minutes = config.get('stag_minutes', 180)

    # Dynamic Volatility TP1 Distribution
    atr_high_threshold = config.get('atr_high_threshold', 0.8)
    atr_low_threshold = config.get('atr_low_threshold', 0.5)
    tp1_pct_high_atr = config.get('tp1_pct_high_atr', 0.20)
    tp1_pct_mid_atr = config.get('tp1_pct_mid_atr', 0.40)
    tp1_pct_low_atr = config.get('tp1_pct_low_atr', 0.60)

    # SPRINT 4: Cooldown parameter testing (5m, 10m, 15m, 30m, 45m, 60m, 90m, 120m)
    cooldown_mins = config.get('cooldown_mins', 90)
    # Optional asymmetric cooldown: win cooldown vs loss cooldown
    cooldown_mode = config.get('cooldown_mode', 'fixed')
    win_cooldown_mins = config.get('win_cooldown_mins', cooldown_mins)
    loss_cooldown_mins = config.get('loss_cooldown_mins', cooldown_mins)

    leverage = config.get('leverage', 1.0)
    risk_pct = config.get('risk_pct', 0.015)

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
    last_exit_was_win = False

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
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                last_exit_was_win = trade_pnl > 0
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
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                last_exit_was_win = trade_pnl > 0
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
                        'highest_r': highest_favorable_r
                    })
                    last_exit_min = cur_t_min
                    last_exit_was_win = True
                    in_pos = False
                    continue

        if not in_pos:
            # Check cooldown condition
            if cooldown_mode == 'fixed':
                if cur_t_min - last_exit_min < cooldown_mins:
                    continue
            elif cooldown_mode == 'asymmetric':
                needed_cooldown = win_cooldown_mins if last_exit_was_win else loss_cooldown_mins
                if cur_t_min - last_exit_min < needed_cooldown:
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

                if atr_val >= atr_high_threshold:
                    assigned_tp1_pct = tp1_pct_high_atr
                elif atr_val <= atr_low_threshold:
                    assigned_tp1_pct = tp1_pct_low_atr
                else:
                    assigned_tp1_pct = tp1_pct_mid_atr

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

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 2),
        'reasons': reasons
    }

def run_sprint4_suite():
    data = load_data_and_precompute()
    print("\n" + "="*80)
    print("STARTING SPRINT 4: MICRO-COOLDOWN OPTIMIZATION (5m, 10m, 15m, 30m, 45m, 60m, 90m, 120m)")
    print("="*80)

    results_sprint4 = []

    # 1. Sweep Fixed Micro-Cooldowns
    cooldown_periods = [0, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180]
    print("\n>>> [FIXED COOLDOWN SWEEP] Testing Reentry Spacing...")
    for cd in cooldown_periods:
        cfg = {
            'cooldown_mode': 'fixed',
            'cooldown_mins': cd,
            'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp2_r': 3.5,
            'trail_trigger_r': 2.5, 'trail_lock_r': 1.0,
            'stag_minutes': 180,
            'atr_high_threshold': 0.8, 'atr_low_threshold': 0.5,
            'tp1_pct_high_atr': 0.20, 'tp1_pct_mid_atr': 0.40, 'tp1_pct_low_atr': 0.60,
            'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_sprint4_simulation(data, cfg)
        res['name'] = f"Fixed Cooldown {cd}m"
        res['cooldown_mins'] = cd
        res['cfg'] = cfg
        results_sprint4.append(res)
        print(f"| {res['name']:<24} | Trades: {res['trades']:3d} | Net: +${res['net_pnl']:8.2f} (+{res['return_pct']:5.2f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} |")

    # 2. Asymmetric Cooldown Sweep (Quick re-entry after WIN runner vs Longer spacing after LOSS)
    print("\n>>> [ASYMMETRIC COOLDOWN SWEEP] Fast Reentry on Trend Winners vs Patient Reset on Loss...")
    asym_configs = [
        # (win_cd, loss_cd)
        (5, 60),
        (10, 60),
        (15, 60),
        (15, 90),
        (30, 90),
        (10, 90),
        (5, 90),
        (15, 120),
        (30, 120)
    ]
    for w_cd, l_cd in asym_configs:
        cfg = {
            'cooldown_mode': 'asymmetric',
            'win_cooldown_mins': w_cd,
            'loss_cooldown_mins': l_cd,
            'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp2_r': 3.5,
            'trail_trigger_r': 2.5, 'trail_lock_r': 1.0,
            'stag_minutes': 180,
            'atr_high_threshold': 0.8, 'atr_low_threshold': 0.5,
            'tp1_pct_high_atr': 0.20, 'tp1_pct_mid_atr': 0.40, 'tp1_pct_low_atr': 0.60,
            'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_sprint4_simulation(data, cfg)
        res['name'] = f"Asymmetric (Win={w_cd}m, Loss={l_cd}m)"
        res['cfg'] = cfg
        results_sprint4.append(res)
        print(f"| {res['name']:<36} | Trades: {res['trades']:3d} | Net: +${res['net_pnl']:8.2f} (+{res['return_pct']:5.2f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:5.2f}% | Calmar: {res['calmar']:5.2f} |")

    results_sprint4.sort(key=lambda x: (x['calmar'], x['net_pnl']), reverse=True)

    print("\n" + "="*80)
    print("SPRINT 4 TOP 5 COOLDOWN ARCHITECTURES (1x Spot):")
    print("="*80)
    for i, r in enumerate(results_sprint4[:5], 1):
        print(f"#{i} {r['name']:<40} | Trades: {r['trades']:3d} | Net: +${r['net_pnl']:8.2f} (+{r['return_pct']:5.2f}%) | PF: {r['pf']:5.3f} | WR: {r['win_rate']:5.2f}% | MaxDD: {r['max_dd']:5.2f}% | Calmar: {r['calmar']:5.2f}")

    champ = results_sprint4[0]
    champ_cfg = champ['cfg']
    print(f"\n[LEVERAGE SCALING] Testing #1 Champion ({champ['name']}) across 1x-5x:")
    champ_scaling = {}
    for lev, risk, lbl in [(1.0, 0.015, "1.0x Spot (Safe)"), (2.0, 0.025, "2.0x Conservative"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (4.0, 0.045, "4.0x Aggressive"), (5.0, 0.050, "5.0x Max Strike")]:
        c = dict(champ_cfg)
        c['leverage'] = lev
        c['risk_pct'] = risk
        res = run_sprint4_simulation(data, c)
        champ_scaling[f"{int(lev)}x"] = {
            'tier': lbl, 'leverage': lev, 'risk_pct': risk, 'metrics': res
        }
        print(f"| {lbl:<22} | Trades: {res['trades']:3d} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT4_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint4_results': results_sprint4,
            'top_champion': champ,
            'champion_scaling': champ_scaling
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 4 audit saved to {out_path}.")

if __name__ == '__main__':
    run_sprint4_suite()
