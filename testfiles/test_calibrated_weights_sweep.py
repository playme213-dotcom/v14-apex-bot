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

# Calibrate Strategy Weights Strictly by Empirical Performance Score:
# Elder Ray: 50 pt (Top 1 PF 2.012, Top 3 WR 67.4%, Top 3 DD -8.0%)
# Cycle DPO: 40 pt (Top 1 WR 71.7%, Top 2 PF 1.291)
# MFI Exhaustion: 40 pt (Top 2 WR 71.4%, Top 1 DD -5.78%)
# Ultra Vol Spike: 35 pt (Top 1 PF 1.337, Top 3 WR 63.1%)
# Apex Confluence: 30 pt (Top 2 DD -8.0%)
# Prop Shield VWAS: 25 pt (Top 4 PF 1.026)
# Vortex Flusher: 20 pt (Top 4 DD -11.0%)
# Calmar CVD: 20 pt (Top 4 WR 61.1%)
# CCI: 10 pt
# Momentum PPO: 10 pt
# Trend KST: 10 pt
# Williams %R: 10 pt

CALIBRATED_CATALOG = {
    'Elder Ray Bear Thrust': {'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_elder'].values},
    'Cycle DPO Runner': {'weight': 40, 'tp1': 2.0, 'tp2': 3.5, 'be': 0.8, 'sig': df['sig_dpo'].values},
    'MFI Money Flow Exhaustion': {'weight': 40, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_mfi'].values},
    'Ultra Volatility Spike': {'weight': 35, 'tp1': 2.2, 'tp2': 3.8, 'be': 1.0, 'sig': (vol_ratios_1m >= 1.60) & valid_triggers},
    'Apex Power Confluence': {'weight': 30, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_vwas'].values & df['sig_cvd'].values},
    'Prop Shield VWAS': {'weight': 25, 'tp1': 2.0, 'tp2': 3.0, 'be': 1.0, 'sig': df['sig_vwas'].values},
    'Vortex Trend Flusher': {'weight': 20, 'tp1': 1.9, 'tp2': 2.8, 'be': 0.8, 'sig': df['sig_vortex'].values},
    'Global Calmar CVD': {'weight': 20, 'tp1': 1.8, 'tp2': 2.5, 'be': 0.8, 'sig': df['sig_cvd'].values},
    'Commodity Channel (CCI)': {'weight': 10, 'tp1': 1.8, 'tp2': 2.7, 'be': 0.8, 'sig': df['sig_cci'].values},
    'Momentum PPO Pulse': {'weight': 10, 'tp1': 1.8, 'tp2': 2.8, 'be': 0.8, 'sig': df['sig_ppo'].values},
    'Trend KST Surge': {'weight': 10, 'tp1': 1.6, 'tp2': 2.4, 'be': 0.7, 'sig': df['sig_kst'].values},
    'Williams %R Exhaustion': {'weight': 10, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_wr'].values}
}

def simulate_portfolio(active_keys, name="Portfolio", override_margin=10):
    active_pool = {k: CALIBRATED_CATALOG[k] for k in active_keys}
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
                if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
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

        if position is None and (t - last_exit_idx < 45):
            continue

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        triggered_candidates = []
        total_conf = 0
        for s_name, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered_candidates.append((s_name, s_data['weight'], s_data))
                total_conf += s_data['weight']

        if len(triggered_candidates) == 0: continue

        # ALWAYS PICK THE BEST STRATEGY: Highest individual empirical weight
        triggered_candidates.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf, chosen_data = triggered_candidates[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < 1.30: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        # Dynamic leverage based on total confidence
        if total_conf >= 70: lev = 4.0; r_pct = 0.040
        elif total_conf >= 45: lev = 3.0; r_pct = 0.035
        elif total_conf >= 25: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE OVERRIDE: Override only if incoming signal has strictly higher conviction + margin
        if position is not None:
            is_superior = chosen_conf >= position['chosen_conf'] + override_margin
            if is_superior:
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

    print(f"[{name:45}] Trades: {len(trades):3} | WR: {win_rate:5.2f}% | PnL: +${net_pnl:8.2f} | PF: {pf:5.3f} | DD: {max_dd:6.2f}% | Calmar: {calmar:5.2f} | Overrides: {overrides_count:2}")
    print("  Strat breakdown:", strat_counts)

print("\n--- Testing 'Always Pick the Best Strategy' Routing ---")
# 1. All 12 Strategies Active with Calibrated Preference
simulate_portfolio(list(CALIBRATED_CATALOG.keys()), "Full 12 Strategies (Ranked Priority)", override_margin=10)

# 2. Elite Top 4 Intersection Active (Elder Ray, DPO, MFI, Ultra Volatility Spike)
top4_elite = ['Elder Ray Bear Thrust', 'Cycle DPO Runner', 'MFI Money Flow Exhaustion', 'Ultra Volatility Spike']
simulate_portfolio(top4_elite, "Elite Core 4 (Top WR, PR, DD)", override_margin=10)

# 3. Elite 5 (+ Apex Confluence)
simulate_portfolio(top4_elite + ['Apex Power Confluence'], "Elite 5 (+ Apex Confluence)", override_margin=10)
