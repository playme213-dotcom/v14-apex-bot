import os, sys, time, json
import pandas as pd
import numpy as np

from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers
)

df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
ema13_15m = df_15m['close'].ewm(span=13, adjust=False).mean()
bear_p_15m = df_15m['low'] - ema13_15m
elder_thrust = (bear_p_15m < bear_p_15m.shift(1)).shift(1)
df['sig_elder'] = df['dt_15m'].map(elder_thrust).fillna(False).values

# ALL STRICTLY POSITIVE RETURN STRATEGIES AUDITED OVER 1-YEAR (5 Strategies)
POSITIVE_CATALOG = {
    'Elder Ray Bear Thrust': {
        'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_elder'].values,
        'wr': 67.44, 'pf': 2.012, 'dd': -8.04, 'pnl': 2172.90
    },
    'Cycle DPO Runner': {
        'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 0.8, 'sig': df['sig_dpo'].values,
        'wr': 71.70, 'pf': 1.291, 'dd': -10.31, 'pnl': 796.15
    },
    'MFI Money Flow Exhaustion': {
        'weight': 50, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_mfi'].values,
        'wr': 71.43, 'pf': 1.131, 'dd': -5.78, 'pnl': 329.19
    },
    'Ultra Volatility Spike': {
        'weight': 35, 'tp1': 2.2, 'tp2': 3.8, 'be': 1.0, 'sig': (vol_ratios_1m >= 1.60) & valid_triggers,
        'wr': 63.08, 'pf': 1.337, 'dd': -13.53, 'pnl': 1695.75
    },
    'Prop Shield VWAS': {
        'weight': 25, 'tp1': 2.0, 'tp2': 3.0, 'be': 1.0, 'sig': df['sig_vwas'].values,
        'wr': 60.38, 'pf': 1.026, 'dd': -12.62, 'pnl': 100.70
    }
}

# The Top 4 for each category among strictly positive return strategies:
# Top 4 WR: Cycle DPO (71.7%), MFI (71.4%), Elder Ray (67.4%), Ultra Vol Spike (63.1%)
# Top 4 PR: Elder Ray (2.012), Ultra Vol Spike (1.337), Cycle DPO (1.291), MFI (1.131)
# Top 4 DD: MFI (-5.78%), Elder Ray (-8.04%), Cycle DPO (-10.31%), Prop Shield VWAS (-12.62%)

def run_positive_sim(active_keys, name):
    active_pool = {k: POSITIVE_CATALOG[k] for k in active_keys}

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    strat_counts = {}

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

        triggered = []
        total_conf = 0
        for s_name, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered.append((s_name, s_data['weight'], s_data))
                total_conf += s_data['weight']

        if len(triggered) == 0: continue
        if total_conf < 35: continue

        triggered.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf, chosen_data = triggered[0]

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

        if position is not None:
            if chosen_conf > position['chosen_conf']:
                realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += realized_pnl
                trades.append(realized_pnl)
                overrides_count += 1
                position = None
            else:
                continue

        if position is None:
            strat_counts[chosen_strat] = strat_counts.get(chosen_strat, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_data['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_data['tp2'] * sl_dist, 2),
                'be_mult': chosen_data['be'],
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_strat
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

    return {
        'name': name,
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count,
        'strat_counts': strat_counts
    }

positive_suites = [
    {
        'name': 'Top 4 Positive WR (Cycle DPO, MFI, Elder Ray, Vol Spike)',
        'keys': ['Cycle DPO Runner', 'MFI Money Flow Exhaustion', 'Elder Ray Bear Thrust', 'Ultra Volatility Spike']
    },
    {
        'name': 'Top 4 Positive PR (Elder Ray, Vol Spike, Cycle DPO, MFI)',
        'keys': ['Elder Ray Bear Thrust', 'Ultra Volatility Spike', 'Cycle DPO Runner', 'MFI Money Flow Exhaustion']
    },
    {
        'name': 'Top 4 Positive Lowest DD (MFI, Elder Ray, Cycle DPO, VWAS)',
        'keys': ['MFI Money Flow Exhaustion', 'Elder Ray Bear Thrust', 'Cycle DPO Runner', 'Prop Shield VWAS']
    },
    {
        'name': 'All 5 Positive Return Strategies Combined',
        'keys': ['Elder Ray Bear Thrust', 'Cycle DPO Runner', 'MFI Money Flow Exhaustion', 'Ultra Volatility Spike', 'Prop Shield VWAS']
    }
]

print("=== RUNNING STRICTLY POSITIVE-RETURN CATEGORY BENCHMARK ===")
res_list = []
for p in positive_suites:
    r = run_positive_sim(p['keys'], p['name'])
    res_list.append(r)
    print(f"[{r['name']:65}] Trades: {r['trades']:3} ({r['trades_per_month']:4.1f}/mo) | WR: {r['win_rate']:5.2f}% | PnL: +${r['net_pnl']:8.2f} ({r['return_pct']:+6.2f}%) | PF: {r['pf']:5.3f} | DD: {r['max_dd']:6.2f}% | Calmar: {r['calmar']:5.2f}")
    print(f"    Strategy Breakdown: {r['strat_counts']}")

OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/POSITIVE_RETURN_TOP4_1YEAR_RESULTS.json'
with open(OUT_JSON, 'w') as f:
    json.dump(res_list, f, indent=2)

print(f"\nSaved results to {OUT_JSON}!")
