import json
import pandas as pd
import numpy as np

# Let's inspect the exact margin used during peak concurrency in test_multislot_portfolio_engine
from test_multislot_portfolio_engine import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG, SLOT_KEYS
)

def audit_margin_concurrency():
    starting_balance = 10000.0
    equity = starting_balance
    leverage = 3.0
    risk_pct = 0.035

    slots = {
        k: {'name': CATALOG[k]['name'], 'data': CATALOG[k], 'pos': None, 'last_exit': -999999}
        for k in SLOT_KEYS
    }

    concurrency_stats = []
    max_margin_used = 0.0
    max_concurrent_trades = 0

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # Close checks
        for k, s in slots.items():
            pos = s['pos']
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
                    equity += (pos['entry'] - exit_price) * pos['curr_size']
                    s['last_exit'] = t
                    s['pos'] = None
                elif not pos['tp1_hit'] and cur_l <= pos['tp1']:
                    close_size = pos['curr_size'] * 0.5
                    equity += (pos['entry'] - pos['tp1']) * close_size
                    pos['curr_size'] -= close_size
                    pos['tp1_hit'] = True
                    pos['be_active'] = True
                    pos['sl'] = pos['entry'] - 0.75 * pos['sl_dist']
                elif cur_l <= pos['tp2']:
                    equity += (pos['entry'] - pos['tp2']) * pos['curr_size']
                    s['last_exit'] = t
                    s['pos'] = None
                elif mins_in >= 180 and not pos['tp1_hit']:
                    equity += (pos['entry'] - cur_c) * pos['curr_size']
                    s['last_exit'] = t
                    s['pos'] = None

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # Entry checks
        for k, s in slots.items():
            if s['pos'] is not None: continue
            if t - s['last_exit'] < 45: continue
            if not s['data']['sig'][t]: continue
            if vol_ratios_1m[t] < 1.30 or not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            # Calculate Margin Used for this trade
            risk_dollars = equity * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size: pos_size = max_size

            # Actual USDT margin locked = (Position Size * Entry Price) / Leverage
            margin_locked = (pos_size * entry_price) / leverage

            s['pos'] = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - s['data']['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - s['data']['tp2'] * sl_dist, 2),
                'be_m': s['data']['be'],
                'curr_size': pos_size,
                'margin_locked': margin_locked,
                'tp1_hit': False,
                'be_active': False,
                'vol_locked': False
            }

        # Measure concurrent active positions and total margin locked right now
        active_trades = [s['pos'] for s in slots.values() if s['pos'] is not None]
        num_active = len(active_trades)
        total_margin = sum([p['margin_locked'] for p in active_trades])
        margin_utilization = (total_margin / equity) * 100.0 if equity > 0 else 0

        if num_active > max_concurrent_trades:
            max_concurrent_trades = num_active
        if total_margin > max_margin_used:
            max_margin_used = total_margin

        if num_active > 0:
            concurrency_stats.append({
                'active': num_active,
                'total_margin': total_margin,
                'equity': equity,
                'margin_utilization': margin_utilization
            })

    df_con = pd.DataFrame(concurrency_stats)
    print("=== CONCURRENCY & MARGIN AUDIT ===")
    print(f"Max Concurrent Trades at any single minute: {max_concurrent_trades} of 4 slots")
    print(f"Distribution of Concurrent Trades across the year:")
    print(df_con['active'].value_counts(normalize=True).round(3) * 100)
    print(f"\nAverage Margin Utilization when in trade: {df_con['margin_utilization'].mean():.2f}% of account")
    print(f"Peak Margin Utilization across the entire year: {df_con['margin_utilization'].max():.2f}% of account")
    print(f"Remaining Free Available Margin at worst peak: {100.0 - df_con['margin_utilization'].max():.2f}%!")

audit_margin_concurrency()
