import sys; sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, STRATEGIES_TO_BENCHMARK
)
import numpy as np, pandas as pd

def audit_accounting(name, s_cfg):
    sig_arr = s_cfg['sig']
    tp1_mult = s_cfg['tp1']
    tp2_mult = s_cfg['tp2']
    be_mult = s_cfg['be']

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    trade_objects = []
    position = None
    last_exit_idx = -999999
    cooldown = 45
    min_vol = 1.30
    leverage = 3.0
    risk_pct = 0.035

    tp1_hits = 0

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - be_mult * position['sl_dist']:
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
                position['realized_pnl'] += pnl
                trades.append(pnl) # bug in original
                trade_objects.append(position['realized_pnl']) # corrected true trade pnl
                last_exit_idx = t
                position = None
                continue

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

            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades.append(pnl) # bug in original
                trade_objects.append(position['realized_pnl']) # corrected true trade pnl
                last_exit_idx = t
                position = None
                continue

            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades.append(pnl) # bug in original
                trade_objects.append(position['realized_pnl']) # corrected true trade pnl
                last_exit_idx = t
                position = None
                continue

        if position is None:
            if t - last_exit_idx < cooldown: continue
            if not htf_mask[t]: continue
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
            if cur_c > vwap_24h_arr[t] * 1.001: continue
            if not setup_pass[t]: continue
            if not sig_arr[t]: continue

            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < min_vol: continue
            if not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            risk_dollars = starting_balance * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size: pos_size = max_size

            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_mult * sl_dist, 2),
                'tp2': round(entry_price - tp2_mult * sl_dist, 2),
                'curr_size': pos_size,
                'realized_pnl': 0.0,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False
            }

    print(f"\n[{name}]")
    print(f"  Total Closed Positions: {len(trade_objects)} | TP1 Hits: {tp1_hits}")
    print(f"  Original sum(trades) PnL: ${sum(trades):+8.2f} (WR: {len([p for p in trades if p>0])/len(trades)*100:.1f}%)")
    print(f"  Actual Full Realized PnL: ${sum(trade_objects):+8.2f} (WR: {len([p for p in trade_objects if p>0])/len(trade_objects)*100:.1f}%)")
    print(f"  Actual Ending Equity:     ${equity:.2f} (Diff: ${equity - starting_balance - sum(trade_objects):.2f})")

for name in ['Cycle DPO Runner', 'MFI Money Flow Exhaustion', 'Ultra Volatility Spike', 'Prop Shield VWAS']:
    audit_accounting(name, STRATEGIES_TO_BENCHMARK[name])
