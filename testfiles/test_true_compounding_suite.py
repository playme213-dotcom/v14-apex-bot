import sys; sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)
from test_positive_presets_sweep import CATALOG, MODES
import numpy as np, pandas as pd

def run_true_compounding_single_position(
    cohort_keys,
    compound=True,
    base_lev=3.0,
    max_lev=5.0,
    risk_per_trade_pct=0.035,
    cooldown=20,
    time_stop=180,
    allow_pyramid=False
):
    active_pool = {k: CATALOG[k] for k in cohort_keys}
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    tp1_hits = 0
    scale_in_events = 0

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Manage Active Position (Single Position on Gate!)
        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven Ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility Runner Protection
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # Scale-in check: If winning >= 1.0R, and secondary positive strategy fires, pyramid into position
            if allow_pyramid and position['scale_in_count'] < 1:
                cur_unrealized_r = (position['entry'] - cur_c) / position['sl_dist']
                if cur_unrealized_r >= 1.0 and position['be_active']:
                    for s_key, s_data in active_pool.items():
                        if s_key != position['origin_key'] and s_data['sig'][t] and s_data['weight'] >= 35:
                            add_size = position['orig_size'] * 0.50
                            new_size = position['curr_size'] + add_size
                            position['entry'] = ((position['entry'] * position['curr_size']) + (cur_c * add_size)) / new_size
                            position['curr_size'] = new_size
                            position['sl'] = min(position['sl'], position['entry'])
                            position['scale_in_count'] += 1
                            scale_in_events += 1
                            break

            # Stop Loss Hit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                last_exit_idx = t
                position = None
                continue

            # TP1 Hit (50% scale out)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['realized_pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']
                tp1_hits += 1

            # TP2 Runner Hit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                last_exit_idx = t
                position = None
                continue

            # Time Stop Exit
            elif mins_in >= time_stop and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                last_exit_idx = t
                position = None
                continue

        # Gate Cooldown
        if position is None and (t - last_exit_idx < cooldown):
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
        if total_conf < 35: continue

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

        # Confidence Leverage Scaling (1x to 5x max)
        if total_conf >= 70:
            lev = max_lev
            r_pct = risk_per_trade_pct * 1.25
        elif total_conf >= 50:
            lev = min(base_lev + 1.0, max_lev)
            r_pct = risk_per_trade_pct
        elif total_conf >= 35:
            lev = base_lev
            r_pct = risk_per_trade_pct * 0.85
        else:
            lev = max(base_lev - 1.0, 1.0)
            r_pct = risk_per_trade_pct * 0.60

        base_capital = equity if compound else starting_balance
        risk_dollars = base_capital * r_pct
        pos_size = risk_dollars / sl_dist
        max_size = (base_capital * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE TRADE OVERRIDE
        if position is not None:
            if chosen_conf > position['chosen_conf']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                position = None
            else:
                continue

        if position is None:
            position = {
                'origin_key': chosen_key,
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_data['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_data['tp2'] * sl_dist, 2),
                'be_mult': chosen_data['be'],
                'curr_size': pos_size,
                'orig_size': pos_size,
                'realized_pnl': 0.0,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_name,
                'scale_in_count': 0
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
        'scale_ins': scale_in_events,
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'ending_equity': round(equity, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3)
    }

print("=========================================================================================")
print("=== TRUE COMPOUNDING & 1-5x LEVERAGE OPTIMIZATION FOR 100% TO 500% RETURN ===")
print("=========================================================================================")

top_low_dd = MODES['TOP4_POSITIVE_LOW_DD_ONLY']
all_pos = MODES['ALL_POSITIVE_STRATEGIES_ONLY']

experiments = [
    # Baseline Fixed Capital (No Compounding)
    ('Top 4 Low DD: Fixed Capital (3.0x Lev, 3.5% Risk)', top_low_dd, False, 3.0, 3.0, 0.035, 45, False),
    
    # Compounding on 3x Sweet Spot
    ('Top 4 Low DD: Compound (3.0x Lev, 3.5% Risk)', top_low_dd, True, 3.0, 3.0, 0.035, 45, False),
    ('Top 4 Low DD: Compound (3.0x Lev, 4.5% Risk)', top_low_dd, True, 3.0, 3.0, 0.045, 45, False),
    ('Top 4 Low DD: Compound (3.0x Lev, 5.0% Risk)', top_low_dd, True, 3.0, 3.0, 0.050, 45, False),
    
    # 1-5x Tiered Confidence Leverage
    ('Top 4 Low DD: Tiered 2x-5x Lev (Compound, 3.5% Risk)', top_low_dd, True, 2.0, 5.0, 0.035, 25, False),
    ('Top 4 Low DD: Tiered 3x-5x Lev (Compound, 4.0% Risk)', top_low_dd, True, 3.0, 5.0, 0.040, 25, False),
    ('Top 4 Low DD: Tiered 3x-5x Lev (Compound, 5.0% Risk)', top_low_dd, True, 3.0, 5.0, 0.050, 20, False),
    
    # All 5 Positive Strategies with 1-5x Leverage
    ('All 5 Positive: Tiered 3x-5x Lev (Compound, 4.0% Risk)', all_pos, True, 3.0, 5.0, 0.040, 20, False),
    ('All 5 Positive: Tiered 3x-5x Lev (Compound, 5.0% Risk)', all_pos, True, 3.0, 5.0, 0.050, 20, False),
    
    # High Frequency Velocity (15m Cooldown, 3x-5x Lev, Pyramiding)
    ('High Velocity: Tiered 3x-5x + Pyramiding (Compound, 4.5% Risk)', top_low_dd, True, 3.0, 5.0, 0.045, 15, True),
    ('High Velocity: Tiered 3x-5x + Pyramiding (Compound, 5.5% Risk)', top_low_dd, True, 3.0, 5.0, 0.055, 15, True),
    ('MAX STRIKE: Tiered 4x-5x + Pyramiding (Compound, 6.0% Risk)', top_low_dd, True, 4.0, 5.0, 0.060, 15, True),
]

results = []
for label, cohort, cmp, base_l, max_l, r_pct, cd, pyr in experiments:
    r = run_true_compounding_single_position(
        cohort, compound=cmp, base_lev=base_l, max_lev=max_l,
        risk_per_trade_pct=r_pct, cooldown=cd, allow_pyramid=pyr
    )
    r['label'] = label
    results.append(r)
    print(f"\n{label}")
    print(f"  Trades: {r['trades']} | WR: {r['win_rate']}% | PF: {r['pf']} | Net PnL: +${r['net_pnl']:,.2f} (+{r['return_pct']:.1f}%) | Max DD: {r['max_dd']}% | Calmar: {r['calmar']}")
    print(f"  Ending Account Equity: ${r['ending_equity']:,.2f}")

import json
with open('/home/local-ai/v21/STRATEGY_RESULTS/TRUE_COMPOUNDING_1TO5X_RESULTS.json', 'w') as f:
    json.dump(results, f, indent=2)

print("\nSaved true compounding matrix to /home/local-ai/v21/STRATEGY_RESULTS/TRUE_COMPOUNDING_1TO5X_RESULTS.json")
