import sys; sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, STRATEGIES_TO_BENCHMARK
)
from test_positive_presets_sweep import CATALOG
import numpy as np, pandas as pd

def audit_mode_accounting_exact(mode_name, strat_keys):
    active_pool = {k: CATALOG[k] for k in strat_keys}
    min_cutoff = 35

    starting_balance = 10000.0
    equity = starting_balance
    trades_bugged = []
    trades_actual = []
    position = None
    last_exit_idx = -999999
    tp1_hits = 0
    strat_counts = {}
    overrides_count = 0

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

            # SL Exit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades_bugged.append(pnl)
                trades_actual.append(position['realized_pnl'])
                last_exit_idx = t
                position = None
                continue

            # TP1 Partial Hit (50% scale out)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['realized_pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']
                tp1_hits += 1

            # TP2 Runner Exit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades_bugged.append(pnl)
                trades_actual.append(position['realized_pnl'])
                last_exit_idx = t
                position = None
                continue

            # Time Stop Exit (180 mins)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades_bugged.append(pnl)
                trades_actual.append(position['realized_pnl'])
                last_exit_idx = t
                position = None
                continue

        # Cooldown Gate
        if position is None and (t - last_exit_idx < 45):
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
        if total_conf < min_cutoff: continue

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

        if total_conf >= 70: lev = 4.0; r_pct = 0.040
        elif total_conf >= 45: lev = 3.0; r_pct = 0.035
        elif total_conf >= 25: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE TRADE OVERRIDE (Same as test_positive_presets_sweep.py)
        if position is not None:
            if chosen_conf > position['chosen_conf']:
                realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += realized_pnl
                position['realized_pnl'] += realized_pnl
                trades_bugged.append(realized_pnl)
                trades_actual.append(position['realized_pnl'])
                overrides_count += 1
                position = None
            else:
                continue

        if position is None:
            strat_counts[chosen_name] = strat_counts.get(chosen_name, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_data['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_data['tp2'] * sl_dist, 2),
                'be_mult': chosen_data['be'],
                'curr_size': pos_size,
                'realized_pnl': 0.0,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_name
            }

    # Bugged metrics
    b_wins = [p for p in trades_bugged if p > 0]
    b_losses = [abs(p) for p in trades_bugged if p < 0]
    b_pf = sum(b_wins) / sum(b_losses) if sum(b_losses) > 0 else 999.0
    b_pnl = sum(trades_bugged)
    b_wr = (len(b_wins) / len(trades_bugged)) * 100.0

    # Actual metrics
    a_wins = [p for p in trades_actual if p > 0]
    a_losses = [abs(p) for p in trades_actual if p < 0]
    a_pf = sum(a_wins) / sum(a_losses) if sum(a_losses) > 0 else 999.0
    a_pnl = sum(trades_actual)
    a_wr = (len(a_wins) / len(trades_actual)) * 100.0

    eq_curve = [starting_balance]
    for p in trades_actual: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (a_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    print(f"\n=======================================================")
    print(f"MODE: {mode_name}")
    print(f"  Closed Positions: {len(trades_actual)} | TP1 Hits: {tp1_hits} | Overrides: {overrides_count}")
    print(f"  REPORTED BUGGED PnL (omitted TP1):  ${b_pnl:+8.2f} | PF: {b_pf:5.3f} | WR: {b_wr:5.2f}%")
    print(f"  TRUE REALIZED PnL (including TP1):  ${a_pnl:+8.2f} | PF: {a_pf:5.3f} | WR: {a_wr:5.2f}% | Max DD: {max_dd:5.2f}% | Calmar: {calmar:5.2f}")
    print(f"  Ending Account Equity:              ${equity:,.2f} (+{(equity-10000)/100:.2f}%)")
    print(f"  Executed Strategy Breakdown:        {strat_counts}")

audit_mode_accounting_exact("TOP4_POSITIVE_LOW_DD_ONLY", ['MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'PROP_SHIELD_VWAS'])
audit_mode_accounting_exact("TOP4_POSITIVE_PROFIT_RATIO_ONLY", ['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION'])
audit_mode_accounting_exact("ALL_POSITIVE_STRATEGIES_ONLY", ['ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ULTRA_VOLATILITY_SPIKE', 'PROP_SHIELD_VWAS'])
