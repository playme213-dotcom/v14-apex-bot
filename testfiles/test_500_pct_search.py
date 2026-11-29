import sys; sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)
from test_positive_presets_sweep import CATALOG, MODES
import numpy as np, pandas as pd

def simulate_engine(
    cohort_keys,
    compound=True,
    base_lev=3.0,
    max_lev=5.0,
    risk_pct=0.035,
    cooldown=25,
    time_stop=180,
    tp1_r_custom=None,
    tp2_r_custom=None
):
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

            # TP1 Hit (50% scale out)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['realized_pnl'] += pnl
                equity += pnl # Credit equity immediately for compounding!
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

        # Confidence Leverage Scaling (1x to 5x max)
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

        base_capital = equity if compound else starting_balance
        # Fixed fraction sizing: pos_size = (base_capital * r_pct) / sl_dist
        # Max pos allowed by Gate leverage = (base_capital * lev) / entry_price
        # Notice: When sl_dist is e.g. $1.00 on $140 SOL, sl_dist/entry is ~0.71%.
        # Risking 3.5% capital requires ~5x position size: pos_size = risk_dollars / sl_dist
        pos_size = (base_capital * r_pct) / sl_dist
        max_size = (base_capital * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE TRADE OVERRIDE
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

        tp1_val = tp1_r_custom if tp1_r_custom else chosen_data['tp1']
        tp2_val = tp2_r_custom if tp2_r_custom else chosen_data['tp2']

        if position is None:
            position = {
                'origin_key': chosen_key,
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_val * sl_dist, 2),
                'tp2': round(entry_price - tp2_val * sl_dist, 2),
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

cohort_top4 = [m["strategies"] for m in MODES if m["mode"] == "TOP4_POSITIVE_LOW_DD_ONLY"][0]
cohort_all5 = [m["strategies"] for m in MODES if m["mode"] == "ALL_POSITIVE_STRATEGIES_ONLY"][0]
cohort_all5 = MODES['ALL_POSITIVE_STRATEGIES_ONLY']['strategies']

print("="*85)
print("=== HIGH YIELD EXPLORATION: SEARCHING >100% UP TO 500% RETURN ===")
print("="*85)

risk_grid = [0.035, 0.05, 0.07, 0.09, 0.12]
lev_grid = [(3.0, 5.0), (4.0, 5.0), (5.0, 5.0)]
tp_grid = [(None, None), (1.5, 4.0), (1.5, 5.0), (1.8, 5.5)]

results = []
for label, cohort in [('Top4 Low DD', cohort_top4), ('All 5 Positive', cohort_all5)]:
    for r_pct in risk_grid:
        for b_lev, m_lev in lev_grid:
            for tp1, tp2 in tp_grid:
                res = simulate_engine(cohort, compound=True, base_lev=b_lev, max_lev=m_lev,
                                      risk_pct=r_pct, tp1_r_custom=tp1, tp2_r_custom=tp2)
                res['label'] = label
                res['risk_pct'] = r_pct
                res['base_lev'] = b_lev
                res['max_lev'] = m_lev
                res['tp1'] = tp1
                res['tp2'] = tp2
                results.append(res)
                if res['return_pct'] >= 100.0:
                    print(f"[{label:13s}] Risk: {r_pct*100:4.1f}% | Lev: {b_lev:.0f}x-{m_lev:.0f}x | TP: {str(tp1):>4}R/{str(tp2):>4}R => Return: +{res['return_pct']:6.1f}% | PnL: +${res['net_pnl']:9.2f} | PF: {res['pf']:.2f} | Max DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Eq: ${res['ending_equity']:,.2f}")

results.sort(key=lambda x: x['return_pct'], reverse=True)
print("\n" + "="*85)
print("=== TOP 10 HIGHEST YIELD CONFIGURATIONS ===")
print("="*85)
for r in results[:10]:
    print(f"[{r['label']:13s}] Risk: {r['risk_pct']*100:4.1f}% | Lev: {r['base_lev']:.0f}x-{r['max_lev']:.0f}x | TP: {str(r['tp1']):>4}/{str(r['tp2']):>4} | Ret: +{r['return_pct']:6.1f}% | WR: {r['win_rate']:.1f}% | PF: {r['pf']:.2f} | Max DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f} | Ending Eq: ${r['ending_equity']:,.2f}")
