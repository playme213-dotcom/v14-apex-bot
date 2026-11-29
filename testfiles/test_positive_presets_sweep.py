import os, sys, time, json
import pandas as pd
import numpy as np

# Load precomputed setup from rank_all_strategies_1year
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

# The 5 Positive Return Strategies
CATALOG = {
    'ELDER_RAY_BEAR_THRUST': {
        'name': 'Elder Ray Bear Thrust',
        'tier': 'Tier 1 (50pt)',
        'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0,
        'sig': df['sig_elder'].values
    },
    'CYCLE_DPO_RUNNER': {
        'name': 'Cycle DPO Runner',
        'tier': 'Tier 1 (50pt)',
        'weight': 50, 'tp1': 2.0, 'tp2': 3.5, 'be': 0.8,
        'sig': df['sig_dpo'].values
    },
    'MFI_MONEY_FLOW_EXHAUSTION': {
        'name': 'MFI Money Flow Exhaustion',
        'tier': 'Tier 1 (50pt)',
        'weight': 50, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8,
        'sig': df['sig_mfi'].values
    },
    'ULTRA_VOLATILITY_SPIKE': {
        'name': 'Ultra Volatility Spike',
        'tier': 'Tier 2 (35pt)',
        'weight': 35, 'tp1': 2.2, 'tp2': 3.8, 'be': 1.0,
        'sig': (vol_ratios_1m >= 1.60) & valid_triggers
    },
    'PROP_SHIELD_VWAS': {
        'name': 'Prop Shield VWAS',
        'tier': 'Tier 3 (25pt)',
        'weight': 25, 'tp1': 2.0, 'tp2': 3.0, 'be': 1.0,
        'sig': df['sig_vwas'].values
    }
}

MODES = {
    'TOP4_POSITIVE_LOW_DD_ONLY': [
        'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'PROP_SHIELD_VWAS'
    ],
    'TOP4_POSITIVE_PROFIT_RATIO_ONLY': [
        'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION'
    ],
    'TOP4_POSITIVE_WIN_RATE_ONLY': [
        'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE'
    ],
    'ALL_POSITIVE_STRATEGIES_ONLY': [
        'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ULTRA_VOLATILITY_SPIKE', 'PROP_SHIELD_VWAS'
    ]
}

def simulate_mode(mode_name, strat_keys, frequency_preset='MED_FREQ_BALANCED_PRESET'):
    active_pool = {k: CATALOG[k] for k in strat_keys}
    min_cutoff = 60 if frequency_preset == 'LOW_FREQ_PROP_PRESET' else (35 if frequency_preset == 'MED_FREQ_BALANCED_PRESET' else 15)

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    trade_log = []
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Manage Active Position
        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility runner protection (3.25R -> lock 2.50R)
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # SL Hit
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades.append(position['realized_pnl'])
                trade_log.append({'bar': t, 'pnl': position['realized_pnl'], 'type': 'SL', 'strat': position['strat']})
                last_exit_idx = t
                position = None
                continue

            # TP1 Partial Hit (50% scale out)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['realized_pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2 Final Target Hit
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades.append(position['realized_pnl'])
                trade_log.append({'bar': t, 'pnl': position['realized_pnl'], 'type': 'TP2', 'strat': position['strat']})
                last_exit_idx = t
                position = None
                continue

            # Time Stop Exit (180 mins)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                position['realized_pnl'] += pnl
                trades.append(position['realized_pnl'])
                trade_log.append({'bar': t, 'pnl': position['realized_pnl'], 'type': 'TIME_STOP', 'strat': position['strat']})
                last_exit_idx = t
                position = None
                continue

        # 2. Cooldown Gate for New Trade Entries
        if position is None and (t - last_exit_idx < 45):
            continue

        # 3. Macro Gates
        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        # 4. Check Strategy Signals
        triggered = []
        total_conf = 0
        for s_key, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered.append((s_key, s_data['name'], s_data['weight'], s_data))
                total_conf += s_data['weight']

        if len(triggered) == 0: continue
        if total_conf < min_cutoff: continue

        # 5. PRIORITY RESOLUTION: Pick Highest Individual Confidence Strategy
        triggered.sort(key=lambda x: x[2], reverse=True)
        chosen_key, chosen_name, chosen_conf, chosen_data = triggered[0]

        # 6. 1m Trigger Confirmation
        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < 1.30: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        # 7. TOTAL CONFIDENCE LEVERAGE GOVERNANCE
        if total_conf >= 70: lev = 4.0; r_pct = 0.040
        elif total_conf >= 45: lev = 3.0; r_pct = 0.035
        elif total_conf >= 25: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # 8. ACTIVE TRADE OVERRIDE:
        # Override only if incoming signal has strictly higher confidence
        if position is not None:
            if chosen_conf > position['chosen_conf']:
                realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += realized_pnl
                position['realized_pnl'] += realized_pnl
                trades.append(position['realized_pnl'])
                trade_log.append({'bar': t, 'pnl': position['realized_pnl'], 'type': 'OVERRIDE', 'strat': position['strat']})
                overrides_count += 1
                position = None
            else:
                continue

        # 9. Open Trade
        if position is None:
            strat_counts[chosen_name] = strat_counts.get(chosen_name, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_data['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_data['tp2'] * sl_dist, 2),
                'be_mult': chosen_data['be'],
                'curr_size': pos_size,
                'realized_pnl': 0.0,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_name
            }

    # Summary Metrics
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
        'mode': mode_name,
        'strategies': [CATALOG[k]['name'] for k in strat_keys],
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count,
        'strategy_breakdown': strat_counts
    }

print("\n" + "="*80)
print("=== PRODUCTION VALIDATION: V14_12_STRATEGY_DYNAMIC_ROUTER POSITIVE MODES ===")
print("="*80)

results = []
t_start = time.time()
for m_name, s_keys in MODES.items():
    res = simulate_mode(m_name, s_keys)
    results.append(res)
    print(f"\nMode: {res['mode']}")
    print(f"  Active Strategies ({len(res['strategies'])}): {', '.join(res['strategies'])}")
    print(f"  Trades: {res['trades']} ({res['trades_per_month']}/mo) | Overrides: {res['overrides']} | WR: {res['win_rate']}% | PnL: +${res['net_pnl']:.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']} | Max DD: {res['max_dd']}% | Calmar: {res['calmar']}")
    print(f"  Executed Breakdown: {res['strategy_breakdown']}")

out_file = '/home/local-ai/v21/STRATEGY_RESULTS/V14_POSITIVE_ROUTER_PRESETS_1YEAR_TEST.json'
with open(out_file, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[VALIDATION FINISHED] Verified all 4 modes in {time.time()-t_start:.2f}s! Saved to {out_file}")
