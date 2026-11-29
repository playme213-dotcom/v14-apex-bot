import sys
import json
import time
import pandas as pd
import macro_optimizer_engine as moe

def run_grid():
    t_start = time.time()
    df = moe.load_data()
    df_1d_raw, df_4h_raw, h1_dict, h1_keys, arrays = moe.precompute_base(df)

    experiments = []

    # Precompute indicator variations
    # 1D variations
    # Fast: 10, 20, 30 | Slow: 50, 100
    d1_combos = {}
    for (f, s) in [(20, 50), (10, 50), (30, 50), (20, 100)]:
        d1_dict, d1_keys = moe.compute_1d_indicators(df_1d_raw, ema_fast=f, ema_slow=s, compute_adx=True)
        d1_combos[(f, s)] = (d1_dict, d1_keys)

    # 4H variations
    # Fast: 10, 20 | Slow: 40, 50
    # Channel: window 20, 40
    h4_combos = {}
    for (f, s, ch) in [(20, 50, False), (20, 50, True), (10, 50, False), (20, 40, False)]:
        h4_dict, h4_keys = moe.compute_4h_indicators(df_4h_raw, ema_fast=f, ema_slow=s, donchian_channel=ch, channel_window=20)
        h4_combos[(f, s, ch)] = (h4_dict, h4_keys)

    # Define test matrix
    tests = [
        # Baseline
        {
            "name": "BASELINE_PRO_DEFAULT",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        # Variation 1: 1D Strict Slope Thresholds (slopes < -0.05, -0.10, -0.20)
        {
            "name": "1D_SLOPE_MILD_NEG005",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": -0.05,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "1D_SLOPE_STRICT_NEG010",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": -0.10,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "1D_SLOPE_LENIENT_POS005",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.05,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        # Variation 2: 1D EMA20 vs EMA50 hierarchy
        {
            "name": "1D_EMA20_LT_EMA50_REGIME",
            "d1_ema": (20, 50),
            "d1_rule": "ema20_lt_ema50_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "1D_CLOSE_AND_EMA20_AND_EMA50_FULL_BEAR",
            "d1_ema": (20, 50),
            "d1_rule": "close_lt_ema20_and_ema50",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        # Variation 3: 1D Daily ADX Filters
        {
            "name": "1D_ADX_MIN_18",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 18.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "1D_ADX_MIN_22",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 22.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "1D_ADX_MIN_25",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 25.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        # Variation 4: 4H EMA slope thresholds
        {
            "name": "4H_SLOPE_MILD_NEG005",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": -0.05,
            "h4_channel_break": False
        },
        {
            "name": "4H_SLOPE_STRICT_NEG010",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": -0.10,
            "h4_channel_break": False
        },
        {
            "name": "4H_SLOPE_LENIENT_POS005",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.05,
            "h4_channel_break": False
        },
        # Variation 5: 4H Channel Breaks (Donchian mid breakdown)
        {
            "name": "4H_DONCHIAN_CHANNEL_MID_BREAK",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, True),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": True
        },
        {
            "name": "4H_CLOSE_LT_EMA20_DIRECT",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "close_lt_ema20_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "4H_FULL_BEAR_CLOSE_EMA20_EMA50",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "close_and_ema_alignment",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        # Variation 6: Alternative EMA Lengths on 1D/4H
        {
            "name": "FAST_MACRO_1D_EMA10_4H_EMA10",
            "d1_ema": (10, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (10, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "SMOOTH_MACRO_1D_EMA30_4H_EMA20",
            "d1_ema": (30, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": 0.0,
            "h4_channel_break": False
        },
        {
            "name": "ULTRA_STRICT_COMPOUND_1D_ADX_4H_SLOPE",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": -0.05,
            "d1_min_adx": 20.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": -0.05,
            "h4_channel_break": False
        },
        {
            "name": "BALANCED_ALPHA_1D_EMA20_4H_SLOPE_NEG005",
            "d1_ema": (20, 50),
            "d1_rule": "close_ema20_and_slope",
            "d1_slope_th": 0.0,
            "d1_min_adx": 0.0,
            "h4_ema": (20, 50, False),
            "h4_rule": "ema20_lt_ema50_and_slope",
            "h4_slope_th": -0.02,
            "h4_channel_break": False
        }
    ]

    print(f"[RUN] Executing {len(tests)} macro configuration tests...")

    for test in tests:
        t_t0 = time.time()
        d1_d, d1_k = d1_combos[test['d1_ema']]
        h4_d, h4_k = h4_combos[test['h4_ema']]

        cfg = {
            'd1_rule': test['d1_rule'],
            'd1_slope_threshold': test['d1_slope_th'],
            'd1_min_adx': test['d1_min_adx'],
            'h4_rule': test['h4_rule'],
            'h4_slope_threshold': test['h4_slope_th'],
            'h4_require_channel_break': test['h4_channel_break']
        }

        res = moe.run_simulation(arrays, d1_d, d1_k, h4_d, h4_k, h1_dict, h1_keys, cfg)
        t_el = time.time() - t_t0

        summary = {
            'name': test['name'],
            'trades_count': res['trades_count'],
            'winning_trades': res['winning_trades'],
            'losing_trades': res['losing_trades'],
            'be_count': res['be_count'],
            'win_rate': res['win_rate'],
            'profit_factor': res['profit_factor'],
            'net_pnl': res['net_pnl'],
            'ending_capital': res['ending_capital'],
            'max_drawdown': res['max_drawdown'],
            'return_pct': res['return_pct'],
            'config': test
        }
        experiments.append(summary)
        print(f"[{test['name']}] Trades: {res['trades_count']} | WinRate: {res['win_rate']}% | PF: {res['profit_factor']} | Net: ${res['net_pnl']} ({res['return_pct']}%) | MaxDD: {res['max_drawdown']}% ({t_el:.2f}s)")

    # Sort by profit factor and net return
    experiments_sorted = sorted(experiments, key=lambda x: (x['profit_factor'], x['net_pnl']), reverse=True)

    print("\n" + "="*80)
    print("TOP 5 PERFORMING MACRO CONFIGURATIONS:")
    for i, exp in enumerate(experiments_sorted[:5]):
        print(f"#{i+1}: {exp['name']} -> Return: {exp['return_pct']}% | PF: {exp['profit_factor']} | Trades: {exp['trades_count']} | MaxDD: {exp['max_drawdown']}%")
    print("="*80)

    # Output full json
    output_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_1_MACRO_RESULTS.json'
    best_config = experiments_sorted[0]

    output_payload = {
        'worker': 'Worker 1: Macro & Higher Timeframe Trend Filter Specialist',
        'dataset': '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv',
        'total_bars': 264926,
        'execution_timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total_configurations_tested': len(experiments),
        'best_macro_configuration': best_config,
        'baseline_comparison': [e for e in experiments if e['name'] == 'BASELINE_PRO_DEFAULT'][0],
        'all_experiments': experiments
    }

    with open(output_path, 'w') as f:
        json.dump(output_payload, f, indent=2)

    print(f"\n[OUTPUT] Logged results to {output_path}")

if __name__ == '__main__':
    run_grid()
