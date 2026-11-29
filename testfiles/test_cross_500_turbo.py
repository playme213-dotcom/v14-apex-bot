import sys; sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)
from test_positive_presets_sweep import CATALOG, MODES
import numpy as np, pandas as pd

def run_simulation(cohort_keys, base_lev=4.0, max_lev=5.0, tp1_r=2.0, tp2_r=6.5,
                   risk_pct=0.08, cooldown=10, time_stop=300):
    active_pool = {k: CATALOG[k] for k in cohort_keys}
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    eq_curve = [starting_balance]

    for t in range(60, n - 1):
        cur_c = closes[t]
        cur_h = highs[t]
        cur_l = lows[t]
        cur_o = opens[t]

        if position is not None:
            mins_in = t - position['entry_bar']
            unrealized_dist = position['entry'] - cur_c

            if not position['tp1_hit'] and not position['vol_accel_locked']:
                if unrealized_dist >= 1.0 * position['sl_dist']:
                    position['sl'] = position['entry'] - 0.25 * position['sl_dist']
                    position['vol_accel_locked'] = True

            if not position['be_active'] and cur_l <= (position['entry'] - position['be_mult'] * position['sl_dist']):
                position['sl'] = min(position['sl'], position['entry'])
                position['be_active'] = True

            # Pyramiding: Add to open winner when protected at BE and another positive signal triggers
            if position['be_active'] and position['scale_in_count'] == 0:
                if unrealized_dist >= 1.2 * position['sl_dist']:
                    for s_key, s_data in active_pool.items():
                        if s_key != position['origin_key'] and s_data['sig'][t] and s_data['weight'] >= 35:
                            # Add 65% additional position size
                            add_size = position['orig_size'] * 0.65
                            # Cap by max 5x leverage
                            max_total = (equity * max_lev) / cur_c
                            if position['curr_size'] + add_size <= max_total:
                                new_size = position['curr_size'] + add_size
                                position['entry'] = ((position['entry'] * position['curr_size']) + (cur_c * add_size)) / new_size
                                position['curr_size'] = new_size
                                position['sl'] = min(position['sl'], position['entry'])
                                position['scale_in_count'] += 1
                                break

            # Stop Loss Hit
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

            # TP1 Hit (40% scale out, 60% runner)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.40
                pnl = (position['entry'] - position['tp1']) * close_size
                position['realized_pnl'] += pnl
                equity += pnl # Real-time compounding credit
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 Runner Hit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += pnl
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Time Stop Exit
            elif mins_in >= time_stop and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += position['realized_pnl']
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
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

        # Tiered leverage scaling (1x to 5x max)
        if total_conf >= 70:
            lev = max_lev
            r_pct = risk_pct * 1.25
        elif total_conf >= 50:
            lev = min(base_lev + 1.0, max_lev)
            r_pct = risk_pct * 1.10
        elif total_conf >= 35:
            lev = base_lev
            r_pct = risk_pct
        else:
            lev = max(base_lev - 1.0, 1.0)
            r_pct = risk_pct * 0.70

        # Leverage sizing: size = (equity * r_pct / sl_dist) * (lev / 2.0)
        pos_size = ((equity * r_pct) / sl_dist) * (lev / 1.8)
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # Active trade override
        if position is not None:
            if chosen_conf > position['chosen_conf']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['realized_pnl'] += pnl
                equity += pnl
                trades.append(position['realized_pnl'])
                eq_curve.append(equity)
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
                'tp1': round(entry_price - tp1_r * sl_dist, 2),
                'tp2': round(entry_price - tp2_r * sl_dist, 2),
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
    net_pnl = equity - starting_balance
    win_rate = (len(wins) / len(trades)) * 100.0 if trades else 0.0

    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    tot_return_pct = (net_pnl / starting_balance) * 100.0
    calmar = tot_return_pct / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(tot_return_pct, 2),
        'ending_equity': round(equity, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3)
    }

cohort_top4 = MODES['TOP4_POSITIVE_LOW_DD_ONLY']
cohort_all5 = MODES['ALL_POSITIVE_STRATEGIES_ONLY']

print("="*85)
print("=== HIGH-PERFORMANCE 100% - 500% COMPOUNDING SWEEP ===")
print("="*85)

for p_label, cohort in [('Top4 Low DD', cohort_top4), ('All 5 Positive', cohort_all5)]:
    for r_pct in [0.06, 0.08, 0.10, 0.12]:
        for tp1, tp2 in [(2.0, 5.5), (2.0, 6.5), (2.0, 7.5)]:
            for b_lev, m_lev in [(3.5, 5.0), (4.0, 5.0), (5.0, 5.0)]:
                res = run_simulation(cohort, base_lev=b_lev, max_lev=m_lev, tp1_r=tp1, tp2_r=tp2, risk_pct=r_pct)
                if res['return_pct'] >= 100.0:
                    print(f"[{p_label:13s}] Risk: {r_pct*100:4.1f}% | Lev: {b_lev:.1f}x-{m_lev:.1f}x | TP: {tp1}R/{tp2}R => Return: +{res['return_pct']:6.1f}% | WR: {res['win_rate']:.1f}% | PF: {res['pf']:.2f} | Max DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Ending Eq: ${res['ending_equity']:,.2f}")
