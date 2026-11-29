#!/usr/bin/env python3
import sys
sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)
from test_positive_presets_sweep import CATALOG, MODES
import numpy as np, pandas as pd

cohort_all5 = MODES['ALL_POSITIVE_STRATEGIES_ONLY']

def sim(min_vol=1.30, min_conf=20, override_mode='indiv_only', min_mins_override=0, min_dist_sl=0.20, max_dist_sl=2.20, cooldown_bars=1):
    active_pool = {k: CATALOG[k] for k in cohort_all5}
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    eq_curve = [starting_balance]

    base_lev=4.8; max_lev=5.0; tp1_r=2.0; tp2_r=11.0; risk_pct=0.046
    runner_close_pct=0.25; time_stop=540; scale_in_add=1.35; be_dist_trigger=1.2
    trail_atr_mult=3.5

    for t in range(60, n - 1):
        cur_c = closes[t]; cur_h = highs[t]; cur_l = lows[t]; cur_o = opens[t]; cur_atr = atr_1h_arr[t]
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
            if position['tp1_hit'] and unrealized_dist >= 4.5 * position['sl_dist']:
                trail_sl = cur_c + trail_atr_mult * cur_atr
                if trail_sl < position['sl']: position['sl'] = trail_sl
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
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * runner_close_pct
                pnl = (position['entry'] - position['tp1']) * close_size
                position['realized_pnl'] += pnl
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += pnl
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue
            elif mins_in >= time_stop and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

        # Cooldown check for fresh entry
        if position is None and (t - last_exit_idx < cooldown_bars):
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
        if total_conf < min_conf: continue

        triggered.sort(key=lambda x: x[2], reverse=True)
        chosen_key, chosen_name, chosen_conf, chosen_data = triggered[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < min_vol: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < min_dist_sl or sl_dist > max_dist_sl: continue

        if total_conf >= 70: lev = max_lev; r_pct = risk_pct * 1.55
        elif total_conf >= 50: lev = max_lev; r_pct = risk_pct * 1.35
        elif total_conf >= 35: lev = base_lev; r_pct = risk_pct
        else: lev = max(base_lev - 1.0, 1.0); r_pct = risk_pct * 0.70

        pos_size = ((equity * r_pct) / sl_dist)
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        if position is not None:
            mins_in = t - position['entry_bar']
            override_eligible = False
            if override_mode == 'indiv_only':
                override_eligible = chosen_conf > position['chosen_conf']
            elif override_mode == 'total_only':
                override_eligible = total_conf > position['total_conf']
            elif override_mode == 'either':
                override_eligible = (chosen_conf > position['chosen_conf']) or (total_conf > position['total_conf'])
            elif override_mode == 'both':
                override_eligible = (chosen_conf > position['chosen_conf']) and (total_conf > position['total_conf'])
            elif override_mode == 'disabled':
                override_eligible = False

            if override_eligible and mins_in >= min_mins_override:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += pnl
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                overrides_count += 1
                position = None
            else:
                continue

        if position is None:
            position = {
                'origin_key': chosen_key, 'entry_bar': t, 'entry': entry_price, 'sl': sl_price,
                'sl_dist': sl_dist, 'tp1': round(entry_price - tp1_r * sl_dist, 2),
                'tp2': round(entry_price - tp2_r * sl_dist, 2), 'be_mult': chosen_data['be'],
                'curr_size': pos_size, 'orig_size': pos_size, 'realized_pnl': 0.0,
                'tp1_hit': False, 'be_active': False, 'vol_accel_locked': False,
                'chosen_conf': chosen_conf, 'total_conf': total_conf, 'strat': chosen_name,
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
        'trades': len(trades), 'overrides': overrides_count, 'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2), 'return_pct': round(tot_return_pct, 2),
        'ending_equity': round(equity, 2), 'pf': round(pf, 3), 'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3)
    }

print("=== SWEEPING OVERRIDE MODES ===")
for mode in ['indiv_only', 'total_only', 'either', 'both', 'disabled']:
    res = sim(override_mode=mode)
    print(f"Mode: {mode:12} | Trades: {res['trades']:3} | Overrides: {res['overrides']:2} | Ret: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")

print("\n=== SWEEPING OVERRIDE MIN MINS IN TRADE ===")
for mins in [0, 5, 10, 15, 30, 45, 60]:
    res = sim(override_mode='indiv_only', min_mins_override=mins)
    print(f"MinMins: {mins:2}m | Trades: {res['trades']:3} | Overrides: {res['overrides']:2} | Ret: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")

print("\n=== SWEEPING MIN VOL RATIO ===")
for vr in [1.10, 1.20, 1.25, 1.30, 1.35, 1.40, 1.50, 1.60]:
    res = sim(min_vol=vr, override_mode='indiv_only')
    print(f"VolRatio: {vr:4.2f} | Trades: {res['trades']:3} | Overrides: {res['overrides']:2} | Ret: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")

print("\n=== SWEEPING MIN CONFIDENCE CUTOFF ===")
for mc in [10, 15, 20, 25, 30, 35, 45, 50]:
    res = sim(min_conf=mc, override_mode='indiv_only')
    print(f"MinConf: {mc:2} | Trades: {res['trades']:3} | Overrides: {res['overrides']:2} | Ret: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")

print("\n=== SWEEPING TRADE COOLDOWN BARS ===")
for cd in [1, 5, 15, 25, 30, 45, 60]:
    res = sim(cooldown_bars=cd, override_mode='indiv_only')
    print(f"Cooldown: {cd:2}m | Trades: {res['trades']:3} | Overrides: {res['overrides']:2} | Ret: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")

print("\n=== SWEEPING SL DISTANCE BOUNDS ===")
for sl_min, sl_max in [(0.15, 2.0), (0.20, 2.0), (0.20, 2.2), (0.20, 2.5), (0.25, 2.2), (0.10, 3.0)]:
    res = sim(min_dist_sl=sl_min, max_dist_sl=sl_max, override_mode='indiv_only')
    print(f"SL Bounds: [{sl_min:.2f}, {sl_max:.2f}] | Trades: {res['trades']:3} | Overrides: {res['overrides']:2} | Ret: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")
