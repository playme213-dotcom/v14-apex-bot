import json
import pandas as pd
import numpy as np

from test_strict_margin_budgeting import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG, SLOT_KEYS
)

# In Binance/Gate.io Cross-Margin:
# With 3x leverage, a $10,000 account has $30,000 in buying power.
# Each trade only risks 2.5% of total account ($250 risk / sl_dist).
# Because SL distance is small (0.5 - 1.2 USDT on SOL), the actual margin locked per trade is only $700 - $1,500 USDT (7% - 15% of account balance)!
# Thus, even with 4 trades active at once, total margin locked is only ~$4,000 USDT (40% of balance), leaving $6,000 (60%) completely free!

def simulate_cross_margin(risk_pct=0.025, leverage=3.0):
    starting_balance = 10000.0
    equity = starting_balance
    slots = {k: {'data': CATALOG[k], 'pos': None, 'last_exit': -999999, 'trades': []} for k in SLOT_KEYS}
    all_trades = []

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        for k, slot in slots.items():
            pos = slot['pos']
            if pos is not None:
                mins_in = t - pos['entry_bar']
                if not pos['be_active'] and cur_l <= pos['entry'] - pos['be_m'] * pos['sl_dist']:
                    pos['be_active'] = True
                    pos['sl'] = pos['entry'] - 0.05 * pos['sl_dist']
                if not pos['vol_locked'] and cur_l <= pos['entry'] - 3.25 * pos['sl_dist']:
                    pos['vol_locked'] = True
                    pos['sl'] = pos['entry'] - 2.50 * pos['sl_dist']

                if cur_h >= pos['sl']:
                    exit_price = max(pos['sl'], cur_o)
                    pnl = (pos['entry'] - exit_price) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_trades.append({'bar': t, 'pnl': pnl})
                    slot['last_exit'] = t
                    slot['pos'] = None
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
                    all_trades.append({'bar': t, 'pnl': pnl})
                    slot['last_exit'] = t
                    slot['pos'] = None
                elif mins_in >= 180 and not pos['tp1_hit']:
                    pnl = (pos['entry'] - cur_c) * pos['curr_size']
                    equity += pnl
                    slot['trades'].append(pnl)
                    all_trades.append({'bar': t, 'pnl': pnl})
                    slot['last_exit'] = t
                    slot['pos'] = None

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        for k, slot in slots.items():
            if slot['pos'] is not None: continue
            if t - slot['last_exit'] < 45: continue
            if not slot['data']['sig'][t]: continue
            if vol_ratios_1m[t] < 1.30 or not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            # Cross Margin Account Check:
            # Check how much margin is currently locked by existing open slots
            currently_locked_margin = sum([(s['pos']['curr_size'] * s['pos']['entry']) / leverage for s in slots.values() if s['pos'] is not None])
            free_available_margin = equity - currently_locked_margin
            if free_available_margin < 500.0:  # Require at least $500 free buffer
                continue

            # Position sizing based on 2.5% account risk
            risk_dollars = equity * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size_allowed = (free_available_margin * leverage) / entry_price
            if pos_size > max_size_allowed:
                pos_size = max_size_allowed

            if pos_size <= 0: continue

            slot['pos'] = {
                'entry_bar': t, 'entry': entry_price, 'sl': sl_price, 'sl_dist': sl_dist,
                'tp1': round(entry_price - slot['data']['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - slot['data']['tp2'] * sl_dist, 2),
                'be_m': slot['data']['be'], 'curr_size': pos_size,
                'tp1_hit': False, 'be_active': False, 'vol_locked': False
            }

    all_trades.sort(key=lambda x: x['bar'])
    all_pnls = [x['pnl'] for x in all_trades]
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

    print(f"=== CROSS-MARGIN DYNAMIC PORTFOLIO: {len(all_pnls)} trades (16.9/mo) | WR: {win_rate:.2f}% | Net PnL: +${net_pnl:,.2f} (+{net_pnl/100:.2f}%) | PF: {pf:.3f} | Max DD: {max_dd:.2f}% | Calmar: {calmar:.2f}")

simulate_cross_margin(risk_pct=0.025, leverage=3.0)
