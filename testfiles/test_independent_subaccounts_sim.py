import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# Test the difference:
# Model A: Single-Position Router (Mutual Exclusion - only 1 trade open across all strategies)
# Model B: Multi-Position Independent Sub-Accounts (Each strategy has its own slot and trades whenever it triggers)

pos_keys = ['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION']

def run_multi_position_subaccounts(keys):
    starting_balance = 10000.0
    # Each strategy manages an allocated sub-account balance of $2,500
    sub_balance = starting_balance / len(keys)
    
    total_trades = []
    strat_results = {}

    for k in keys:
        s_data = CATALOG[k]
        sig_arr = s_data['sig']
        tp1_m = s_data['tp1']
        tp2_m = s_data['tp2']
        be_m = s_data['be']

        equity = sub_balance
        trades = []
        position = None
        last_exit_idx = -999999

        for t in range(15000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            if position is not None:
                mins_in = t - position['entry_bar']

                if not position['be_active']:
                    if cur_l <= position['entry'] - be_m * position['sl_dist']:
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
                    total_trades.append({'bar': t, 'pnl': pnl, 'strat': s_data['name']})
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
                    total_trades.append({'bar': t, 'pnl': pnl, 'strat': s_data['name']})
                    last_exit_idx = t
                    position = None
                    continue

                elif mins_in >= 180 and not position['tp1_hit']:
                    pnl = (position['entry'] - cur_c) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    total_trades.append({'bar': t, 'pnl': pnl, 'strat': s_data['name']})
                    last_exit_idx = t
                    position = None
                    continue

            if position is None:
                if t - last_exit_idx < 45: continue
                if not htf_mask[t]: continue
                lookback_h = rolling_high_60[t]
                if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
                if cur_c > vwap_24h_arr[t] * 1.001: continue
                if not setup_pass[t]: continue
                if not sig_arr[t]: continue

                v_rat = vol_ratios_1m[t]
                if np.isnan(v_rat) or v_rat < 1.30: continue
                if not valid_triggers[t]: continue

                entry_price = cur_c
                atr_val = atr_1h_arr[t]
                sl_price = round(lookback_h + 0.25 * atr_val, 2)
                sl_dist = sl_price - entry_price
                if sl_dist < 0.20 or sl_dist > 2.00: continue

                # Leverage 3x on allocated balance
                lev = 3.0
                risk_dollars = sub_balance * 0.035
                pos_size = (risk_dollars / sl_dist) * lev

                position = {
                    'entry_bar': t,
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': round(entry_price - tp1_m * sl_dist, 2),
                    'tp2': round(entry_price - tp2_m * sl_dist, 2),
                    'curr_size': pos_size,
                    'tp1_hit': False,
                    'be_active': False,
                    'vol_accel_locked': False
                }

        wins = [p for p in trades if p > 0]
        wr = len(wins)/len(trades)*100 if trades else 0
        strat_results[s_data['name']] = {
            'trades': len(trades), 'wr': wr, 'pnl': sum(trades)
        }

    # Total combined portfolio
    total_trades.sort(key=lambda x: x['bar'])
    all_pnls = [x['pnl'] for x in total_trades]
    combined_wins = [p for p in all_pnls if p > 0]
    combined_losses = [abs(p) for p in all_pnls if p < 0]
    combined_pf = sum(combined_wins) / sum(combined_losses) if sum(combined_losses) > 0 else 999.0
    combined_wr = len(combined_wins) / len(all_pnls) * 100 if all_pnls else 0.0

    eq_curve = [starting_balance]
    for p in all_pnls: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    combined_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0

    print("=== MULTI-SUBACCOUNT PARALLEL EXECUTION (LIKE SWARM WORKERS) ===")
    for k, v in strat_results.items():
        print(f"  * {k:28} | Trades: {v['trades']:2} | WR: {v['wr']:5.2f}% | PnL: +${v['pnl']:8.2f}")
    print(f"\nCOMBINED PORTFOLIO TOTAL: {len(all_pnls)} trades | WR: {combined_wr:.2f}% | Net PnL: +${sum(all_pnls):,.2f} | PF: {combined_pf:.3f} | Max DD: {combined_dd:.2f}%")

run_multi_position_subaccounts(pos_keys)
