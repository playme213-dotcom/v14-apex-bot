import os, sys, time, json
import pandas as pd
import numpy as np

# Load precomputed setup from rank_all_strategies_1year
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)

# 15m Elder Ray
df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
ema13_15m = df_15m['close'].ewm(span=13, adjust=False).mean()
bear_p_15m = df_15m['low'] - ema13_15m
elder_thrust = (bear_p_15m < bear_p_15m.shift(1)).shift(1)
df['sig_elder'] = df['dt_15m'].map(elder_thrust).fillna(False).values

# Complete Catalog of 12 Strategies with exact stepped tier weights
CATALOG_12_STEPPED = {
    # Tier 1 (All Top 1s across WR, PR, DD) -> 50 pts
    'Elder Ray Bear Thrust': {'tier': 'Tier 1 (Top 1 PR)', 'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_elder'].values},
    'Cycle DPO Runner': {'tier': 'Tier 1 (Top 1 WR)', 'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 0.8, 'sig': df['sig_dpo'].values},
    'MFI Money Flow Exhaustion': {'tier': 'Tier 1 (Top 1 DD)', 'weight': 50, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_mfi'].values},

    # Tier 2 (Top 2s) -> 35 pts
    'Ultra Volatility Spike': {'tier': 'Tier 2 (Top 2 PR)', 'weight': 35, 'tp1': 2.2, 'tp2': 3.8, 'be': 1.0, 'sig': (vol_ratios_1m >= 1.60) & valid_triggers},
    'Apex Power Confluence': {'tier': 'Tier 2 (Top 2 DD)', 'weight': 35, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_vwas'].values & df['sig_cvd'].values},

    # Tier 3 (Remaining Top 3/4 Core & Runner-ups) -> 25 pts
    'Prop Shield VWAS': {'tier': 'Tier 3 (Core)', 'weight': 25, 'tp1': 2.0, 'tp2': 3.0, 'be': 1.0, 'sig': df['sig_vwas'].values},
    'Global Calmar CVD': {'tier': 'Tier 3 (Core)', 'weight': 25, 'tp1': 1.8, 'tp2': 2.5, 'be': 0.8, 'sig': df['sig_cvd'].values},
    'Vortex Trend Flusher': {'tier': 'Tier 3 (Core)', 'weight': 25, 'tp1': 1.9, 'tp2': 2.8, 'be': 0.8, 'sig': df['sig_vortex'].values},

    # Tier 4 (Lesser Confidence Tail) -> 10 pts
    'Commodity Channel (CCI)': {'tier': 'Tier 4 (Lesser)', 'weight': 10, 'tp1': 1.8, 'tp2': 2.7, 'be': 0.8, 'sig': df['sig_cci'].values},
    'Momentum PPO Pulse': {'tier': 'Tier 4 (Lesser)', 'weight': 10, 'tp1': 1.8, 'tp2': 2.8, 'be': 0.8, 'sig': df['sig_ppo'].values},
    'Trend KST Surge': {'tier': 'Tier 4 (Lesser)', 'weight': 10, 'tp1': 1.6, 'tp2': 2.4, 'be': 0.7, 'sig': df['sig_kst'].values},
    'Williams %R Exhaustion': {'tier': 'Tier 4 (Lesser)', 'weight': 10, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_wr'].values}
}

def simulate_stepped_router(active_keys, config_name, min_cutoff=35):
    active_pool = {k: CATALOG_12_STEPPED[k] for k in active_keys}

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    tier_executed = {'Tier 1': 0, 'Tier 2': 0, 'Tier 3': 0, 'Tier 4': 0}
    strat_executed = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # Manage active trade
        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Runner protection (3.25R -> lock 2.50R)
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # SL exit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial scale out (50%)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 runner hit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # Time stop exit (180 mins)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        # Cooldown between new trade setups
        if position is None and (t - last_exit_idx < 45):
            continue

        # Macro filters
        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # Evaluate signals
        triggered = []
        total_conf = 0
        for s_name, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered.append((s_name, s_data['weight'], s_data))
                total_conf += s_data['weight']

        if len(triggered) == 0: continue
        if total_conf < min_cutoff: continue

        # STEPPED HIERARCHY PICKER: Top 1 (50pt) > Top 2 (35pt) > Top 3 (25pt) > Tier 4 (10pt)
        triggered.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf, chosen_data = triggered[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < 1.30: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        # Sizing and leverage based on total confidence
        if total_conf >= 70: lev = 4.0; r_pct = 0.040
        elif total_conf >= 45: lev = 3.0; r_pct = 0.035
        elif total_conf >= 25: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE OVERRIDE: Can only override if new trigger has strictly HIGHER confidence tier
        if position is not None:
            if chosen_conf > position['chosen_conf']:
                realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += realized_pnl
                trades.append(realized_pnl)
                overrides_count += 1
                position = None
            else:
                continue

        # Open trade
        if position is None:
            strat_executed[chosen_strat] = strat_executed.get(chosen_strat, 0) + 1
            t_key = 'Tier 1' if chosen_conf == 50 else ('Tier 2' if chosen_conf == 35 else ('Tier 3' if chosen_conf == 25 else 'Tier 4'))
            tier_executed[t_key] += 1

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

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0 if trades else 0.0

    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'name': config_name,
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count,
        'tier_executed': tier_executed,
        'strat_executed': strat_executed
    }

# Benchmark configurations:
# 1. Full 12 Strategies (Dynamic Router with Stepped Hierarchy)
# 2. Tier 1 Only (Top 1 Champions: DPO, Elder Ray, MFI)
# 3. Tier 1 + Tier 2 (Top 1s + Top 2s: + Vol Spike, Apex)
# 4. Pure Category Models (Top 4 WR, Top 4 PR, Top 4 DD)

test_suite = [
    {
        'name': '12-Strategy Stepped Router (All 12 Active)',
        'keys': list(CATALOG_12_STEPPED.keys()),
        'cutoff': 35
    },
    {
        'name': 'Tier 1 Champions Only (50pt: DPO + Elder Ray + MFI)',
        'keys': ['Elder Ray Bear Thrust', 'Cycle DPO Runner', 'MFI Money Flow Exhaustion'],
        'cutoff': 50
    },
    {
        'name': 'Tier 1 + Tier 2 Elite Confluence (Top 1s & Top 2s)',
        'keys': ['Elder Ray Bear Thrust', 'Cycle DPO Runner', 'MFI Money Flow Exhaustion', 'Ultra Volatility Spike', 'Apex Power Confluence'],
        'cutoff': 35
    },
    {
        'name': 'Top 4 Win Rate Pure (DPO, MFI, Elder Ray, Vol Spike)',
        'keys': ['Cycle DPO Runner', 'MFI Money Flow Exhaustion', 'Elder Ray Bear Thrust', 'Ultra Volatility Spike'],
        'cutoff': 35
    },
    {
        'name': 'Top 4 Profit Ratio Pure (Elder Ray, Vol Spike, DPO, MFI)',
        'keys': ['Elder Ray Bear Thrust', 'Ultra Volatility Spike', 'Cycle DPO Runner', 'MFI Money Flow Exhaustion'],
        'cutoff': 35
    },
    {
        'name': 'Top 4 Lowest DD Pure (MFI, Apex, Elder Ray, DPO)',
        'keys': ['MFI Money Flow Exhaustion', 'Apex Power Confluence', 'Elder Ray Bear Thrust', 'Cycle DPO Runner'],
        'cutoff': 35
    }
]

print("\n[STEPPED TIER BENCHMARK] Running full 1-Year verification suite...")
t0 = time.time()
results = []
for test in test_suite:
    t_sub = time.time()
    res = simulate_stepped_router(test['keys'], test['name'], test['cutoff'])
    results.append(res)
    print(f"[{res['name']:55}] Trades: {res['trades']:3} ({res['trades_per_month']:4.1f}/mo) | Overrides: {res['overrides']:2} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} ({time.time()-t_sub:.2f}s)")
    print(f"    Tier Execution Distribution: {res['tier_executed']}")

OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/STEPPED_TIER_CONFIDENCE_1YEAR_RESULTS.json'
with open(OUT_JSON, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[BENCHMARK COMPLETE] Saved all results to {OUT_JSON} in {time.time()-t0:.2f}s!")
