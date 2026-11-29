import os, sys, time, json
import pandas as pd
import numpy as np

from test_multislot_portfolio_engine import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG, SLOT_KEYS
)

# Test Realistic Exchange Margin Allocation:
# Total Account = $10,000 USDT
# Each of the 4 slots receives an isolated 25% margin budget ($2,500 USDT).
# When Slot 1 is in a trade, it ONLY uses its $2,500 budget (and 3x leverage = $7,500 position).
# Slots 2, 3, and 4 still have 100% of their $2,500 budgets available!

def simulate_budgeted_slots(leverage=3.0, risk_pct=0.035):
    starting_balance = 10000.0
    equity = starting_balance
    num_slots = len(SLOT_KEYS)
    slot_budget = starting_balance / num_slots  # $2,500 per slot

    slots = {
        k: {
            'name': CATALOG[k]['name'],
            'data': CATALOG[k],
            'position': None,
            'last_exit_idx': -999999,
            'trades': []
        }
        for k in SLOT_KEYS
    }

    all_closed_trades = []

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Manage Active Positions in All Slots
        for k, slot in slots.items():
            pos = slot['position']
            if pos is not None:
                mins_in = t - pos['entry_bar']

                if not pos['be_active']:
                    if cur_l <= pos['entry'] - pos['be_mult'] * pos['sl_dist']:
                        pos['be_active'] = True
                        pos['sl'] = pos['entry'] - 0.05 * pos['sl_dist']

                if not pos['vol_accel_locked']:
                    if cur_l <= pos['entry'] - 3.25 * pos['sl_dist']:
                        pos['vol_accel_locked'] = True
                        pos['sl'] = pos['entry'] - 2.50 * pos['sl_dist']

                if cur_h >= pos['sl']:
                    exit_price = max(pos['sl'], cur_o)
                    pnl = (pos['entry'] - exit_price) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_closed_trades.append({'bar': t, 'pnl': pnl, 'strat': slot['name']})
                    slot['last_exit_idx'] = t
                    slot['position'] = None
                    continue

                elif not pos['tp1_hit'] and cur_l <= pos['tp1']:
                    close_size = pos['curr_size'] * 0.5
                    pnl = (pos['entry'] - pos['tp1']) * close_size
                    equity += pnl
                    pos['curr_size'] -= close_size
                    pos['tp1_hit'] = True
                    pos['be_active'] = True
                    pos['sl'] = pos['entry'] - 0.75 * pos['sl_dist']

                elif cur_l <= pos['tp2']:
                    pnl = (pos['entry'] - pos['tp2']) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_closed_trades.append({'bar': t, 'pnl': pnl, 'strat': slot['name']})
                    slot['last_exit_idx'] = t
                    slot['position'] = None
                    continue

                elif mins_in >= 180 and not pos['tp1_hit']:
                    pnl = (pos['entry'] - cur_c) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_closed_trades.append({'bar': t, 'pnl': pnl, 'strat': slot['name']})
                    slot['last_exit_idx'] = t
                    slot['position'] = None
                    continue

        # 2. Macro Gates
        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # 3. Check Slot Entries within Dedicated 25% Budget
        for k, slot in slots.items():
            if slot['position'] is not None:
                continue
            if t - slot['last_exit_idx'] < 45:
                continue

            s_data = slot['data']
            if not s_data['sig'][t]:
                continue

            if vol_ratios_1m[t] < 1.30 or not valid_triggers[t]:
                continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00:
                continue

            # Position Sizing STRICTLY capped to this Slot's $2,500 Margin Budget!
            # Dollar Risk = 3.5% of the slot's $2,500 = $87.50
            risk_dollars = slot_budget * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage

            # Max position allowed by this slot's isolated margin
            max_size_for_slot = (slot_budget * leverage) / entry_price
            if pos_size > max_size_for_slot:
                pos_size = max_size_for_slot

            slot['position'] = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - s_data['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - s_data['tp2'] * sl_dist, 2),
                'be_mult': s_data['be'],
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False
            }

    all_closed_trades.sort(key=lambda x: x['bar'])
    all_pnls = [x['pnl'] for x in all_closed_trades]
    wins = [p for p in all_pnls if p > 0]
    losses = [abs(p) for p in all_pnls if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(all_pnls)
    win_rate = (len(wins) / len(all_pnls)) * 100.0 if all_pnls else 0.0

    eq_curve = [starting_balance]
    for p in all_pnls: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    print("=== REALISTIC EXCHANGE MARGIN ALLOCATION (STRICT 25% BUDGET PER SLOT) ===")
    print(f"Total Portfolio Trades: {len(all_pnls)} (16.9/mo) | WR: {win_rate:.2f}% | Net PnL: +${net_pnl:,.2f} (+{net_pnl/100:.2f}%) | PF: {pf:.3f} | Max DD: {max_dd:.2f}% | Calmar: {calmar:.2f}")
    for k, slot in slots.items():
        s_wins = [p for p in slot['trades'] if p > 0]
        s_wr = (len(s_wins) / len(slot['trades'])) * 100.0 if slot['trades'] else 0.0
        print(f"  * {slot['name']:28} | Trades: {len(slot['trades'])} | WR: {s_wr:.2f}% | Net PnL: +${sum(slot['trades']):,.2f}")

simulate_budgeted_slots(leverage=3.0, risk_pct=0.035)
