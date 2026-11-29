import os, sys, time, json
import pandas as pd
import numpy as np

from test_positive_presets_sweep import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG
)

# Benchmark Elder Ray Solo and Solo + DPO
def eval_portfolio(strat_list, name, leverage=3.0, risk_pct=0.035, tp1_r=2.0, tp2_r=3.5, be_r=1.0):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    pool = {k: CATALOG[k] for k in strat_list}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - be_r * position['sl_dist']:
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

        if position is None and (t - last_exit_idx < 45):
            continue

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        triggered = [s for s in pool.values() if s['sig'][t]]
        if not triggered: continue

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < 1.30: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        risk_dollars = equity * risk_pct
        pos_size = (risk_dollars / sl_dist) * leverage
        max_size = (equity * leverage) / entry_price
        if pos_size > max_size: pos_size = max_size

        position = {
            'entry_bar': t,
            'entry': entry_price,
            'sl': sl_price,
            'sl_dist': sl_dist,
            'tp1': round(entry_price - tp1_r * sl_dist, 2),
            'tp2': round(entry_price - tp2_r * sl_dist, 2),
            'curr_size': pos_size,
            'tp1_hit': False,
            'be_active': False,
            'vol_accel_locked': False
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

    print(f"[{name:45}] Trades: {len(trades):3} | WR: {win_rate:5.2f}% | PnL: +${net_pnl:8.2f} ({net_pnl/100:+6.2f}%) | PF: {pf:5.3f} | DD: {max_dd:6.2f}% | Calmar: {calmar:5.2f}")

print("\n=== COMPARING TARGETED ENSEMBLES WITH ELDER RAY & ULTRA VOLATILITY ===")
eval_portfolio(['ELDER_RAY_BEAR_THRUST'], "Solo Elder Ray (3x Lev, 3.5% Risk)")
eval_portfolio(['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE'], "Elder Ray + Ultra Vol Spike (3x Lev)")
eval_portfolio(['ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER'], "Elder Ray + Cycle DPO (3x Lev)")
eval_portfolio(['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER'], "Elder Ray + Vol Spike + DPO (3x Lev)")
eval_portfolio(['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER'], "Elite 3 with 4x Lev & 4.5% Risk", leverage=4.0, risk_pct=0.045)
