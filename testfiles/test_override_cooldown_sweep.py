import os, sys, time, json
import pandas as pd
import numpy as np

# Load from run_top4_category_swarm_fast
from run_top4_category_swarm_fast import (
    df, opens, highs, lows, closes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

def run_portfolio_sim(cfg, min_override_gain=15, cooldown_bars=60):
    active_keys = cfg['strategies']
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

        # Cooldown check for NEW trades
        if position is None and (t - last_exit_idx < cooldown_bars):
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
            # Overriding an active trade requires SIGNIFICANT superior confidence and at least 15 bars in trade
            mins_in = t - position['entry_bar']
            higher_indiv = chosen_conf >= position['chosen_conf'] + min_override_gain
            higher_tot = total_conf >= position['total_conf'] + min_override_gain
            if mins_in >= 15 and (higher_indiv or higher_tot):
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
        'worker': cfg['name'],
        'category': cfg['category'],
        'strat_count': len(active_keys),
        'trades': len(trades),
        'trades_per_month': trades_per_month,
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count
    }

roster = [
    {
        'name': 'Worker-1 (Combined Elite: Top 4 WR + PF + Low DD)',
        'category': 'Combined Top 4 Core',
        'strategies': ['S_DPO', 'S_MFI', 'S_VOL_BURST', 'S_VWAS', 'S_APEX', 'S_VORTEX', 'S_CVD']
    },
    {
        'name': 'Worker-2 (Top 4 Win Rate Pure)',
        'category': 'Top 4 WR',
        'strategies': ['S_DPO', 'S_MFI', 'S_VOL_BURST', 'S_CVD']
    },
    {
        'name': 'Worker-3 (Top 4 Profit Ratio Pure)',
        'category': 'Top 4 PF',
        'strategies': ['S_VOL_BURST', 'S_DPO', 'S_MFI', 'S_VWAS']
    },
    {
        'name': 'Worker-4 (Top 4 Lowest Drawdown Pure)',
        'category': 'Top 4 Less DD',
        'strategies': ['S_MFI', 'S_APEX', 'S_DPO', 'S_VORTEX']
    },
    {
        'name': 'Worker-5 (Outside Top 4 WR: VWAS, KST, APEX, Vortex)',
        'category': 'Outside Top 4 WR',
        'strategies': ['S_VWAS', 'S_KST', 'S_APEX', 'S_VORTEX']
    },
    {
        'name': 'Worker-6 (Outside Top 4 PF: APEX, Vortex, CVD, CCI)',
        'category': 'Outside Top 4 PF',
        'strategies': ['S_APEX', 'S_VORTEX', 'S_CVD', 'S_CCI']
    },
    {
        'name': 'Worker-7 (Outside Top 4 Less DD: VWAS, Vol Burst, CVD, CCI)',
        'category': 'Outside Top 4 Less DD',
        'strategies': ['S_VWAS', 'S_VOL_BURST', 'S_CVD', 'S_CCI']
    },
    {
        'name': 'Worker-8 (Tail Cohort: KST, WR, CCI, PPO)',
        'category': 'Tail Remainder',
        'strategies': ['S_KST', 'S_WR', 'S_CCI', 'S_PPO']
    }
]

print("=== SWEEP OVER COOLDOWN AND MIN_OVERRIDE_GAIN ===")
for cd in [30, 60]:
    for og in [10, 20]:
        w1_res = run_portfolio_sim(roster[0], min_override_gain=og, cooldown_bars=cd)
        print(f"CD={cd}m, MinOverrideGain=+{og} | Worker-1 Trades: {w1_res['trades']:3} | Overrides: {w1_res['overrides']:2} | WR: {w1_res['win_rate']:5.2f}% | PnL: +${w1_res['net_pnl']:8.2f} | PF: {w1_res['pf']:5.3f} | DD: {w1_res['max_dd']:6.2f}% | Calmar: {w1_res['calmar']:5.2f}")
