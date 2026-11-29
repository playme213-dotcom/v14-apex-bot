import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# Active Pool: The 4 Elite Positive Strategies
# Elder Ray (+ $2,172.90, PF 2.012, WR 67.4%)
# Ultra Vol Spike (+ $1,695.75, PF 1.337, WR 63.1%)
# Cycle DPO (+ $796.15, PF 1.291, WR 71.7%)
# MFI Money Flow (+ $329.19, PF 1.131, WR 71.4%)
STRAT_KEYS = ['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION']
active_pool = {k: CATALOG[k] for k in STRAT_KEYS}

# In Gate runtime: ONLY 1 POSITION CAN BE OPEN AT A TIME!
# If an open position is running, what causes the performance to drop from the Swarm single test?
# 1. Trailing Stop Loss is too loose (holding trades for 180 mins instead of exiting quickly when profit is captured)
# 2. Re-entry Cooldown is too long (45 mins)
# 3. Dynamic Override was locking in losses or missing high-conviction swaps.
# 4. Position Sizing on single position wasn't utilizing the full available buying power.

def simulate_optimized_single_position_runtime(
    tp1_ratio=0.5,
    tp1_scale=0.9,      # Faster TP1 capture
    tp2_scale=1.1,      # Runner target
    be_r=0.8,           # Fast breakeven ratchet
    max_hold_mins=90,   # Cut dead trades after 90m instead of 180m!
    cooldown_mins=10,   # Quick re-entry once flat
    leverage=3.0,
    risk_pct=0.035,
    allow_pyramiding=False
):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Manage the STRICTLY SINGLE Active Position
        if position is not None:
            mins_in = t - position['entry_bar']

            # Fast breakeven ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - be_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility runner acceleration
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 2.50 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 1.80 * position['sl_dist']

            # Stop loss exit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial take profit
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * tp1_ratio
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 runner exit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # Optimized Time Stop: exit stalled trades at max_hold_mins (e.g. 90m) to free up the position!
            elif mins_in >= max_hold_mins and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        # 2. Cooldown Gate (Quick 10-15 mins once position is flat)
        if position is None and (t - last_exit_idx < cooldown_mins):
            continue

        # 3. Macro Gates
        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # 4. Check Strategy Signals
        triggered = []
        total_conf = 0
        for s_key, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered.append((s_key, s_data['name'], s_data['weight'], s_data))
                total_conf += s_data['weight']

        if len(triggered) == 0: continue
        if total_conf < 35: continue

        # STRICT PRIORITY: Top 1 (50pt) > Top 2 (35pt)
        triggered.sort(key=lambda x: x[2], reverse=True)
        chosen_key, chosen_name, chosen_conf, chosen_data = triggered[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < 1.30: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        # Sizing and leverage
        if total_conf >= 70: lev = min(leverage + 1.0, 5.0); r_pct = risk_pct * 1.25
        elif total_conf >= 50: lev = leverage; r_pct = risk_pct
        else: lev = max(leverage - 1.0, 2.0); r_pct = risk_pct * 0.75

        risk_dollars = equity * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE POSITION SMART UPGRADE (OVERRIDE):
        # If in an open position, ONLY swap if:
        # a) The active trade has already been running for >= 15 mins
        # b) The incoming signal has strictly HIGHER individual confidence (+15 margin)
        # c) The active trade is in profit or near breakeven
        if position is not None:
            mins_in = t - position['entry_bar']
            unrealized_pnl = (position['entry'] - cur_c) * position['curr_size']
            can_upgrade = (mins_in >= 15) and (chosen_conf >= position['chosen_conf'] + 15) and (unrealized_pnl >= -50.0)
            if can_upgrade:
                equity += unrealized_pnl
                trades.append(unrealized_pnl)
                overrides_count += 1
                position = None
            else:
                continue

        # Open Position
        if position is None:
            strat_counts[chosen_name] = strat_counts.get(chosen_name, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - (chosen_data['tp1'] * tp1_scale) * sl_dist, 2),
                'tp2': round(entry_price - (chosen_data['tp2'] * tp2_scale) * sl_dist, 2),
                'be_mult': be_r,
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_name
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
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count,
        'breakdown': strat_counts
    }

print("=== OPTIMIZING SINGLE-POSITION FOR GATE RUNTIME CONSTRAINTS ===")
configs = [
    ("Default Router (180m hold, 45m CD, standard TP)", 0.5, 1.0, 1.0, 1.0, 180, 45, 3.0, 0.035),
    ("Fast Turnover (90m hold, 15m CD, 0.8R BE)", 0.5, 0.95, 1.05, 0.8, 90, 15, 3.0, 0.035),
    ("High Velocity (60m hold, 10m CD, 0.75R BE)", 0.55, 0.90, 1.10, 0.75, 60, 10, 3.0, 0.035),
    ("Velocity + 4x Leverage on Confluence", 0.55, 0.90, 1.10, 0.75, 60, 10, 4.0, 0.040),
    ("Velocity + 4x Leverage + Smart Upgrades", 0.60, 0.88, 1.15, 0.75, 75, 10, 4.0, 0.040)
]

for name, tp1_r, tp1_s, tp2_s, be, hold, cd, lev, rsk in configs:
    res = simulate_optimized_single_position_runtime(
        tp1_ratio=tp1_r, tp1_scale=tp1_s, tp2_scale=tp2_s, be_r=be,
        max_hold_mins=hold, cooldown_mins=cd, leverage=lev, risk_pct=rsk
    )
    print(f"\n[{name:45}]")
    print(f"  Trades: {res['trades']} ({res['trades_per_month']}/mo) | Overrides: {res['overrides']} | WR: {res['win_rate']}% | PnL: +${res['net_pnl']:.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']} | Max DD: {res['max_dd']}% | Calmar: {res['calmar']}")
    print(f"  Execution Breakdown: {res['breakdown']}")
