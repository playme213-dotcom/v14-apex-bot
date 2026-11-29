import os, sys, time, json
import pandas as pd
import numpy as np

# Import exact signals and filters directly from rank_all_strategies_1year
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, STRATEGIES_TO_BENCHMARK
)

# Benchmark definitions:
# 'Prop Shield VWAS'
# 'Global Calmar CVD'
# 'Apex Power Confluence'
# 'Cycle DPO Runner'
# 'Momentum PPO Pulse'
# 'Trend KST Surge'
# 'Williams %R Exhaustion'
# 'MFI Money Flow Exhaustion'
# 'Commodity Channel (CCI)'
# 'Vortex Trend Flusher'
# 'Ultra Volatility Spike'

def run_worker_simulation(cfg):
    w_name = cfg['name']
    category = cfg['category']
    strat_names = cfg['strategies']
    cooldown = 45
    min_vol = 1.30

    # Build active pool with weights and profiles from STRATEGIES_TO_BENCHMARK
    active_pool = {name: STRATEGIES_TO_BENCHMARK[name] for name in strat_names}

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Manage active position
        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility runner protection (3.25R -> lock 2.50R)
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # Stop loss hit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial take profit (50% scale out)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 runner hit (full close)
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # Time stop (180 mins if TP1 never hit)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        # 2. Check if eligible for entry / override
        # Cooldown applies to brand new trade entries
        if position is None and (t - last_exit_idx < cooldown):
            continue

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # Check signals across active strategies
        triggered_candidates = []
        total_conf = 0
        for s_name, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered_candidates.append((s_name, s_data['weight'], s_data))
                total_conf += s_data['weight']

        if len(triggered_candidates) == 0: continue

        # Strategy selection rule: pick highest confidence
        triggered_candidates.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf, chosen_data = triggered_candidates[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < min_vol: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        # Leverage & sizing using total confidence
        if total_conf >= 60: lev = 4.0; r_pct = 0.040
        elif total_conf >= 40: lev = 3.0; r_pct = 0.035
        elif total_conf >= 25: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # 3. Active Trade Override Rule:
        # If there is currently an open trade, and new signal triggers with HIGHER confidence, override old trade!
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

        # 4. Open position
        if position is None:
            strat_counts[chosen_strat] = strat_counts.get(chosen_strat, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_data['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_data['tp2'] * sl_dist, 2),
                'be_mult': chosen_data['be'],
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_strat
            }

    # Summary performance metrics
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
        'category': category,
        'strat_count': len(strat_names),
        'strategies_active': strat_names,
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

# 8 Worker Roster based on User instructions:
# Worker 1: Elite Top 4 Union (Top 4 WR + Top 4 PF + Top 4 DD)
# Workers 2-4: Pure Top 4 for each category
# Workers 5-7: Outside Top 4 within each category
# Worker 8: Tail cohort (outer remainder)
roster = [
    # Worker 1: Combined Top 4 Core (Union of Top 4 WR, Top 4 PF, Top 4 Less DD)
    {
        'name': 'Worker-1 (Combined Elite: Top 4 WR + PF + Less DD)',
        'category': 'Combined Top 4 Core (7 Strats)',
        'strategies': [
            'Cycle DPO Runner',
            'MFI Money Flow Exhaustion',
            'Ultra Volatility Spike',
            'Prop Shield VWAS',
            'Apex Power Confluence',
            'Vortex Trend Flusher',
            'Global Calmar CVD'
        ]
    },
    # Worker 2: Top 4 Win Rate Pure
    {
        'name': 'Worker-2 (Top 4 Win Rate Pure)',
        'category': 'Top 4 WR',
        'strategies': [
            'Cycle DPO Runner',
            'MFI Money Flow Exhaustion',
            'Ultra Volatility Spike',
            'Global Calmar CVD'
        ]
    },
    # Worker 3: Top 4 Profit Ratio Pure
    {
        'name': 'Worker-3 (Top 4 Profit Ratio Pure)',
        'category': 'Top 4 PF',
        'strategies': [
            'Ultra Volatility Spike',
            'Cycle DPO Runner',
            'MFI Money Flow Exhaustion',
            'Prop Shield VWAS'
        ]
    },
    # Worker 4: Top 4 Lowest Drawdown Pure
    {
        'name': 'Worker-4 (Top 4 Lowest Drawdown Pure)',
        'category': 'Top 4 Less DD',
        'strategies': [
            'MFI Money Flow Exhaustion',
            'Apex Power Confluence',
            'Cycle DPO Runner',
            'Vortex Trend Flusher'
        ]
    },
    # Worker 5: Outside Top 4 Win Rate (Same Category)
    {
        'name': 'Worker-5 (Outside Top 4 WR: VWAS, KST, APEX, Vortex)',
        'category': 'Outside Top 4 WR',
        'strategies': [
            'Prop Shield VWAS',
            'Trend KST Surge',
            'Apex Power Confluence',
            'Vortex Trend Flusher'
        ]
    },
    # Worker 6: Outside Top 4 Profit Ratio (Same Category)
    {
        'name': 'Worker-6 (Outside Top 4 PF: APEX, Vortex, CVD, CCI)',
        'category': 'Outside Top 4 PF',
        'strategies': [
            'Apex Power Confluence',
            'Vortex Trend Flusher',
            'Global Calmar CVD',
            'Commodity Channel (CCI)'
        ]
    },
    # Worker 7: Outside Top 4 Lowest Drawdown (Same Category)
    {
        'name': 'Worker-7 (Outside Top 4 Less DD: VWAS, Vol Burst, CVD, CCI)',
        'category': 'Outside Top 4 Less DD',
        'strategies': [
            'Prop Shield VWAS',
            'Ultra Volatility Spike',
            'Global Calmar CVD',
            'Commodity Channel (CCI)'
        ]
    },
    # Worker 8: Full Tail Remainder outside the Elite Core
    {
        'name': 'Worker-8 (Tail Cohort: KST, WR, CCI, PPO)',
        'category': 'Tail Remainder',
        'strategies': [
            'Trend KST Surge',
            'Williams %R Exhaustion',
            'Commodity Channel (CCI)',
            'Momentum PPO Pulse'
        ]
    }
]

print(f"\n[SWARM LAUNCH] Executing aligned Top 4 category simulation across all 8 workers...")
t_start = time.time()
results = []
for cfg in roster:
    t_w = time.time()
    res = run_worker_simulation(cfg)
    results.append(res)
    print(f"[{res['worker']:60}] Strats: {res['strat_count']} | Trades: {res['trades']:3} ({res['trades_per_month']:4.1f}/mo) | Overrides: {res['overrides']:2} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} (in {time.time()-t_w:.2f}s)")

OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/TOP4_CATEGORY_SWARM_ALIGNED_1YEAR_RESULTS.json'
with open(OUT_JSON, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[SWARM COMPLETE] All 8 workers executed in {time.time()-t_start:.2f}s! Saved to {OUT_JSON}")
