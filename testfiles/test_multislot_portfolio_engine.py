import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# The 4 Elite Positive Strategies:
# 1. Elder Ray Bear Thrust (+ $2,172.90, 43 trades)
# 2. Ultra Volatility Spike (+ $1,695.75, 65 trades)
# 3. Cycle DPO Runner (+ $796.15, 53 trades)
# 4. MFI Money Flow Exhaustion (+ $329.19, 42 trades)
# Total Swarm Target = 203 trades, + $4,993.99 Net PnL!

SLOT_KEYS = [
    'ELDER_RAY_BEAR_THRUST',
    'ULTRA_VOLATILITY_SPIKE',
    'CYCLE_DPO_RUNNER',
    'MFI_MONEY_FLOW_EXHAUSTION'
]

def simulate_multislot_engine(leverage=3.0, risk_pct_per_slot=0.035, cooldown_per_slot=45, compound=False):
    starting_balance = 10000.0
    equity = starting_balance

    # Each slot maintains its own state independently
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

        # 1. Manage Active Positions in All Slots Independently
        for k, slot in slots.items():
            pos = slot['position']
            if pos is not None:
                mins_in = t - pos['entry_bar']

                # Breakeven ratchet
                if not pos['be_active']:
                    if cur_l <= pos['entry'] - pos['be_mult'] * pos['sl_dist']:
                        pos['be_active'] = True
                        pos['sl'] = pos['entry'] - 0.05 * pos['sl_dist']

                # Volatility runner protection
                if not pos['vol_accel_locked']:
                    if cur_l <= pos['entry'] - 3.25 * pos['sl_dist']:
                        pos['vol_accel_locked'] = True
                        pos['sl'] = pos['entry'] - 2.50 * pos['sl_dist']

                # Stop loss hit
                if cur_h >= pos['sl']:
                    exit_price = max(pos['sl'], cur_o)
                    pnl = (pos['entry'] - exit_price) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_closed_trades.append({'bar': t, 'pnl': pnl, 'strat': slot['name']})
                    slot['last_exit_idx'] = t
                    slot['position'] = None
                    continue

                # TP1 partial scale out (50%)
                elif not pos['tp1_hit'] and cur_l <= pos['tp1']:
                    close_size = pos['curr_size'] * 0.5
                    pnl = (pos['entry'] - pos['tp1']) * close_size
                    equity += pnl
                    pos['curr_size'] -= close_size
                    pos['tp1_hit'] = True
                    pos['be_active'] = True
                    pos['sl'] = pos['entry'] - 0.75 * pos['sl_dist']

                # TP2 runner hit
                elif cur_l <= pos['tp2']:
                    pnl = (pos['entry'] - pos['tp2']) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_closed_trades.append({'bar': t, 'pnl': pnl, 'strat': slot['name']})
                    slot['last_exit_idx'] = t
                    slot['position'] = None
                    continue

                # Time stop exit (180 mins)
                elif mins_in >= 180 and not pos['tp1_hit']:
                    pnl = (pos['entry'] - cur_c) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_closed_trades.append({'bar': t, 'pnl': pnl, 'strat': slot['name']})
                    slot['last_exit_idx'] = t
                    slot['position'] = None
                    continue

        # 2. Global Macro Gates
        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # 3. Check Triggers for Every Slot Independently
        for k, slot in slots.items():
            # If this slot already holds an active trade, it continues running
            if slot['position'] is not None:
                continue

            # Check cooldown specific to this slot
            if t - slot['last_exit_idx'] < cooldown_per_slot:
                continue

            s_data = slot['data']
            if not s_data['sig'][t]:
                continue

            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < 1.30: continue
            if not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            # Dedicated risk allocation per slot
            cap_base = equity if compound else starting_balance
            risk_dollars = cap_base * risk_pct_per_slot
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size: pos_size = max_size

            # Enter Position in this dedicated slot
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

    # Analyze combined portfolio metrics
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

    slot_summary = {}
    for k, slot in slots.items():
        s_wins = [p for p in slot['trades'] if p > 0]
        s_wr = (len(s_wins) / len(slot['trades'])) * 100.0 if slot['trades'] else 0.0
        slot_summary[slot['name']] = {
            'trades': len(slot['trades']),
            'wr': round(s_wr, 2),
            'net_pnl': round(sum(slot['trades']), 2)
        }

    return {
        'trades': len(all_pnls),
        'trades_per_month': round(len(all_pnls)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'slot_summary': slot_summary
    }

print("=== TESTING MULTI-SLOT ARCHITECTURE (MATCHING SWARM DATA) ===")
# 1. Exact Swarm Parameters (3x Leverage, 3.5% Risk per slot, Static $10k base)
res1 = simulate_multislot_engine(leverage=3.0, risk_pct_per_slot=0.035, cooldown_per_slot=45, compound=False)
print(f"1. Static Sizing (3x Lev, 3.5% Risk): Trades: {res1['trades']} ({res1['trades_per_month']}/mo) | WR: {res1['win_rate']}% | Net PnL: +${res1['net_pnl']:,.2f} ({res1['return_pct']:+6.2f}%) | PF: {res1['pf']} | Max DD: {res1['max_dd']}% | Calmar: {res1['calmar']}")
for name, data in res1['slot_summary'].items():
    print(f"    - {name:28} | Trades: {data['trades']} | WR: {data['wr']}% | PnL: +${data['net_pnl']:,.2f}")

# 2. Compounding Growth (Reinvesting Profits across slots)
res2 = simulate_multislot_engine(leverage=3.0, risk_pct_per_slot=0.035, cooldown_per_slot=45, compound=True)
print(f"\n2. Compounding Sizing (Reinvesting): Trades: {res2['trades']} ({res2['trades_per_month']}/mo) | WR: {res2['win_rate']}% | Net PnL: +${res2['net_pnl']:,.2f} ({res2['return_pct']:+6.2f}%) | PF: {res2['pf']} | Max DD: {res2['max_dd']}% | Calmar: {res2['calmar']}")
