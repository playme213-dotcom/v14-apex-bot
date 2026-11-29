import sys
sys.path.append('/home/local-ai/v21')
import pandas as pd
import numpy as np
import json
import time
from run_exit_specialist_optimization import load_data_and_precompute

def run_monte_carlo_drawdown_permutations():
    t0 = time.time()
    print("[MONTE CARLO ENGINE] Loading precomputed data and signals...")
    data = load_data_and_precompute()

    # The Champion v3.2 configuration from Sprint 3:
    # BE: 1.0R, BE offset: +0.05R, TP1: 2.0R, TP2: 3.5R, Trail: 2.5R (lock 1.0R), Stag: 180m, Cooldown: 90m
    # Dynamic ATR TP1: ATR >= 0.80 -> 20% TP1 / 80% TP2; ATR <= 0.50 -> 60% TP1 / 40% TP2; mid -> 40% TP1 / 60% TP2
    
    def simulate_trades_full(data, leverage=1.0, risk_pct=0.015):
        be_val = 1.0
        be_offset = 0.05
        tp1_r = 2.0
        tp2_r = 3.5
        trail_trigger_r = 2.5
        trail_lock_r = 1.0
        stag_minutes = 180
        cooldown_mins = 90

        timestamps_min = data['timestamps_min']
        opens = data['opens']
        highs = data['highs']
        lows = data['lows']
        closes = data['closes']
        is_signal = data['is_signal']
        signal_entry = data['signal_entry']
        signal_sl = data['signal_sl']
        signal_sl_dist = data['signal_sl_dist']
        signal_atr = data['signal_atr']
        n = data['n']

        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        
        in_pos = False
        entry_price = 0.0
        sl_price = 0.0
        sl_dist = 0.0
        atr_val = 0.0
        entry_bar = 0
        entry_min = 0
        init_size = 0.0
        curr_size = 0.0
        assigned_tp1_pct = 0.40
        trade_pnl = 0.0
        be_active = False
        tp1_hit = False
        runner_trailed = False
        highest_favorable_r = 0.0
        last_exit_min = -999999

        for t in range(15000, n):
            cur_t_min = timestamps_min[t]
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            if in_pos:
                mins_in = cur_t_min - entry_min
                curr_r = (entry_price - cur_l) / sl_dist
                if curr_r > highest_favorable_r:
                    highest_favorable_r = curr_r

                # 1. Stagnation cut
                if not tp1_hit and mins_in >= stag_minutes:
                    exit_price = cur_c
                    pnl = (entry_price - exit_price) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({'pnl': trade_pnl, 'reason': 'TIME_EXIT', 'atr': atr_val})
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

                # 2. Breakeven buffer gate
                if not be_active:
                    be_trigger_price = entry_price - be_val * sl_dist
                    if cur_l <= be_trigger_price:
                        be_active = True
                        sl_price = entry_price - be_offset * sl_dist

                # 3. Runner Trailing lock
                if tp1_hit and not runner_trailed:
                    trail_trigger_price = entry_price - trail_trigger_r * sl_dist
                    if cur_l <= trail_trigger_price:
                        runner_trailed = True
                        sl_price = entry_price - trail_lock_r * sl_dist

                # 4. Stop Loss
                if cur_h >= sl_price:
                    exit_price = max(sl_price, cur_o)
                    pnl = (entry_price - exit_price) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    reason = 'SL' if not be_active else ('TRAIL_LOCK' if runner_trailed else 'BE_BUFFER')
                    trades.append({'pnl': trade_pnl, 'reason': reason, 'atr': atr_val})
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

                # 5. TP1 partial hit
                elif not tp1_hit:
                    target_tp1 = entry_price - tp1_r * sl_dist
                    if cur_l <= target_tp1:
                        close_size = init_size * assigned_tp1_pct
                        pnl = (entry_price - target_tp1) * close_size
                        trade_pnl += pnl
                        curr_size -= close_size
                        tp1_hit = True
                        be_active = True
                        sl_price = entry_price - be_offset * sl_dist

                # 6. TP2 runner hit
                elif tp1_hit:
                    target_tp2 = entry_price - tp2_r * sl_dist
                    if cur_l <= target_tp2:
                        pnl = (entry_price - target_tp2) * curr_size
                        trade_pnl += pnl
                        equity += trade_pnl
                        trades.append({'pnl': trade_pnl, 'reason': 'TP2_RUNNER', 'atr': atr_val})
                        last_exit_min = cur_t_min
                        in_pos = False
                        continue

            if not in_pos:
                if cur_t_min - last_exit_min < cooldown_mins:
                    continue

                if is_signal[t]:
                    entry_price = signal_entry[t]
                    sl_price = signal_sl[t]
                    sl_dist = signal_sl_dist[t]
                    atr_val = signal_atr[t]

                    risk_dollars = equity * risk_pct
                    position_size = risk_dollars / sl_dist
                    max_allowable = (equity * leverage) / entry_price
                    if position_size > max_allowable:
                        position_size = max_allowable

                    # Dynamic ATR TP1 sizing
                    if atr_val >= 0.8:
                        assigned_tp1_pct = 0.20
                    elif atr_val <= 0.5:
                        assigned_tp1_pct = 0.60
                    else:
                        assigned_tp1_pct = 0.40

                    in_pos = True
                    entry_bar = t
                    entry_min = cur_t_min
                    init_size = position_size
                    curr_size = position_size
                    trade_pnl = 0.0
                    be_active = False
                    tp1_hit = False
                    runner_trailed = False
                    highest_favorable_r = 0.0

        return trades

    leverage_tiers = [
        ('1x', 1.0, 0.015, "1.0x Spot (Safe)"),
        ('3x', 3.0, 0.035, "3.0x Prop Sweet Spot"),
        ('5x', 5.0, 0.050, "5.0x Max Strike")
    ]

    mc_results = {}
    N_PATHS = 10000

    print(f"\n[MONTE CARLO ENGINE] Running {N_PATHS:,} Bootstrap Resampling Paths per Leverage Tier...")

    for tier_key, lev, risk, label in leverage_tiers:
        trades_list = simulate_trades_full(data, leverage=lev, risk_pct=risk)
        pnl_array = np.array([t['pnl'] for t in trades_list], dtype=np.float64)
        m = len(pnl_array)

        hist_net = float(np.sum(pnl_array))
        hist_wr = float(np.mean(pnl_array > 0) * 100.0)

        # Vectorized Monte Carlo Resampling: Sample N_PATHS sequences of length m with replacement
        np.random.seed(42)
        resampled_indices = np.random.randint(0, m, size=(N_PATHS, m))
        sampled_pnls = pnl_array[resampled_indices] # Shape: (10000, m)

        # Cumulative equity curves: initial equity $10,000
        equity_paths = 10000.0 + np.cumsum(sampled_pnls, axis=1) # Shape: (10000, m)
        starting_col = np.full((N_PATHS, 1), 10000.0)
        full_paths = np.hstack([starting_col, equity_paths]) # Shape: (10000, m+1)

        # Drawdown calculation along each path: (Equity - Peak) / Peak
        peaks = np.maximum.accumulate(full_paths, axis=1)
        drawdowns = (full_paths - peaks) / peaks
        max_drawdowns_pct = np.min(drawdowns, axis=1) * 100.0
        ending_equities = full_paths[:, -1]
        net_profits = ending_equities - 10000.0

        mean_dd = float(np.mean(max_drawdowns_pct))
        median_dd = float(np.median(max_drawdowns_pct))
        p95_dd = float(np.percentile(max_drawdowns_pct, 5))
        p99_dd = float(np.percentile(max_drawdowns_pct, 1))
        p99_9_dd = float(np.percentile(max_drawdowns_pct, 0.1))
        max_worst_dd = float(np.min(max_drawdowns_pct))

        prop_10pct_breach_rate = float(np.mean(max_drawdowns_pct <= -10.0) * 100.0)
        breach_20pct_rate = float(np.mean(max_drawdowns_pct <= -20.0) * 100.0)
        ruin_50pct_rate = float(np.mean(max_drawdowns_pct <= -50.0) * 100.0)

        mean_profit = float(np.mean(net_profits))
        median_profit = float(np.median(net_profits))
        p5_profit = float(np.percentile(net_profits, 5))
        p95_profit = float(np.percentile(net_profits, 95))
        prob_positive = float(np.mean(net_profits > 0) * 100.0)

        tier_summary = {
            'label': label,
            'leverage': lev,
            'risk_per_trade_pct': risk * 100.0,
            'historical_trades': m,
            'historical_net_pnl': round(hist_net, 2),
            'historical_win_rate_pct': round(hist_wr, 2),
            'monte_carlo_paths': N_PATHS,
            'drawdown_stats': {
                'median_max_dd_pct': round(median_dd, 2),
                'mean_max_dd_pct': round(mean_dd, 2),
                'p95_worst_dd_pct': round(p95_dd, 2),
                'p99_worst_dd_pct': round(p99_dd, 2),
                'p99_9_worst_dd_pct': round(p99_9_dd, 2),
                'extreme_worst_dd_pct': round(max_worst_dd, 2)
            },
            'risk_of_ruin_probabilities': {
                'prop_10pct_dd_breach_prob': f"{prop_10pct_breach_rate:.2f}%",
                'institutional_20pct_dd_breach_prob': f"{breach_20pct_rate:.2f}%",
                'account_impairment_50pct_prob': f"{ruin_50pct_rate:.4f}%"
            },
            'profit_expectancy': {
                'prob_profitable_path': f"{prob_positive:.2f}%",
                'mean_net_profit': round(mean_profit, 2),
                'median_net_profit': round(median_profit, 2),
                'p5_conservative_profit': round(p5_profit, 2),
                'p95_optimistic_profit': round(p95_profit, 2)
            }
        }
        mc_results[tier_key] = tier_summary

        print(f"\n--- Results for {label} ---")
        print(f"  * Median Max DD: {median_dd:.2f}% | 95% Worst DD: {p95_dd:.2f}% | 99% Worst DD: {p99_dd:.2f}%")
        print(f"  * Prop Firm 10% Breach Prob: {prop_10pct_breach_rate:.2f}%")
        print(f"  * 20% Breach Prob: {breach_20pct_rate:.2f}% | Account Ruin (50% DD) Prob: {ruin_50pct_rate:.4f}%")
        print(f"  * Expected Net Profit (Median): ${median_profit:,.2f} | Path Profitability: {prob_positive:.2f}%")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_SPRINT4_MONTE_CARLO_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(mc_results, f, indent=2)
    print(f"\n[MONTE CARLO AUDIT COMPLETE] 10,000 paths audited. Output committed to {out_file} in {time.time()-t0:.2f}s.")

if __name__ == '__main__':
    run_monte_carlo_drawdown_permutations()
