from run_top4_category_swarm_fast import (
    df, opens, highs, lows, closes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)
import numpy as np

# Check how DPO behaves in rank_all_strategies_1year
def eval_solo(s_key):
    s = CATALOG[s_key]
    sig_arr = s['sig']
    prof = s['profile']
    tp1_m = prof['tp1']
    tp2_m = prof['tp2']

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']
            if not position['be_active']:
                if cur_l <= position['entry'] - prof['be'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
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
                last_exit_idx = t
                position = None
                continue
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        if position is None:
            if t - last_exit_idx < 60: continue
            if not htf_mask[t]: continue
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
            if cur_c > vwap_24h_arr[t] * 1.001: continue
            if not setup_pass[t]: continue
            if not sig_arr[t]: continue

            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < 1.40: continue
            if not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            pos_size = (10000 * 0.02 / sl_dist) * 2.0
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_m * sl_dist, 2),
                'tp2': round(entry_price - tp2_m * sl_dist, 2),
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False
            }

    wins = [p for p in trades if p > 0]
    wr = len(wins)/len(trades)*100 if trades else 0
    print(f"Solo {s['name']}: {len(trades)} trades, WR: {wr:.2f}%, PnL: ${sum(trades):.2f}")

eval_solo('S_DPO')
eval_solo('S_MFI')
eval_solo('S_VOL_BURST')
