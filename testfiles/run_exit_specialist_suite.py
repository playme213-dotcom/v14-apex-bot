import pandas as pd
import numpy as np
import bisect
import time
import json
import itertools
from concurrent.futures import ProcessPoolExecutor
from run_exit_specialist_optimization import load_data_and_precompute, run_simulation

def convert_types(obj):
    if isinstance(obj, dict):
        return {k: convert_types(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [convert_types(v) for v in obj]
    elif isinstance(obj, (np.floating, float)):
        return round(float(obj), 4)
    elif isinstance(obj, (np.integer, int)):
        return int(obj)
    return obj

def run_experiment_suite():
    data = load_data_and_precompute()
    print("\n" + "="*80)
    print("STARTING ADVANCED EXIT & STAGNATION ARCHITECTURE OPTIMIZATION SUITE")
    print("="*80)

    results_master = {}

    # -------------------------------------------------------------
    # SUITE 1: Time-Decay Stagnation Thresholds & Decay Modes
    # Testing 60m, 90m, 120m, 150m, 180m, 210m, 240m, 270m, 300m
    # Modes: 'fixed' vs 'decay_sl' (tightens SL after 50% time elapsed)
    # -------------------------------------------------------------
    print("\n>>> [EXP 1] Testing Time-Decay Stagnation Protocols (60m to 300m)...")
    stagnation_results = []
    durations = [60, 90, 120, 150, 180, 210, 240, 270, 300]
    modes = [
        ('fixed', 0, "Flat Cutoff"),
        ('decay_sl', 0.5, "Dynamic SL Decay (starts @ 50% duration)"),
        ('decay_sl', 0.33, "Dynamic SL Decay (starts @ 33% duration)"),
    ]

    for d in durations:
        for mode, frac, desc in modes:
            decay_start = int(d * frac)
            cfg = {
                'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.0,
                'tp1_r': 2.0, 'tp1_pct': 0.5,
                'tp2_r': 3.5, 'tp2_pct': 0.5,
                'trail_type': 'single', 'trail_stage1_trigger_r': 2.5, 'trail_stage1_lock_r': 1.0,
                'stag_minutes': d, 'stag_mode': mode, 'stag_decay_start_m': decay_start,
                'leverage': 1.0, 'risk_pct': 0.015
            }
            res = run_simulation(data, cfg)
            res['stag_minutes'] = d
            res['stag_mode'] = mode
            res['decay_start_m'] = decay_start
            res['description'] = f"{d}m {desc}"
            stagnation_results.append(res)
            print(f"| Stag: {d:3d}m | Mode: {mode:<8} (start {decay_start:3d}m) | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Exits: {res['reasons']} |")

    stagnation_results.sort(key=lambda x: x['calmar'], reverse=True)
    results_master['stagnation_suite'] = stagnation_results

    # -------------------------------------------------------------
    # SUITE 2: Dynamic Breakeven Architecture (R-based vs ATR-based Gates)
    # Testing R-multiples (0.7R, 0.8R, 0.9R, 1.0R, 1.1R, 1.2R, 1.4R)
    # Testing ATR-multiples (0.8x, 1.0x, 1.2x, 1.5x, 1.8x, 2.0x ATR)
    # Offsets: 0.0 (exact breakeven) vs +0.05R / +0.10R (covering maker/taker fees)
    # -------------------------------------------------------------
    print("\n>>> [EXP 2] Testing Dynamic Breakeven Gates (ATR vs R-multiple)...")
    be_results = []
    
    # R-based
    for be_r in [0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.4]:
        for offset in [0.0, 0.05, 0.1]:
            cfg = {
                'be_mode': 'R', 'be_val': be_r, 'be_offset': offset,
                'tp1_r': 2.0, 'tp1_pct': 0.5,
                'tp2_r': 3.5, 'tp2_pct': 0.5,
                'trail_type': 'single', 'trail_stage1_trigger_r': 2.5, 'trail_stage1_lock_r': 1.0,
                'stag_minutes': 180, 'stag_mode': 'fixed',
                'leverage': 1.0, 'risk_pct': 0.015
            }
            res = run_simulation(data, cfg)
            res['be_mode'] = 'R'
            res['be_val'] = be_r
            res['be_offset'] = offset
            be_results.append(res)
            print(f"| BE Gate: {be_r:4.2f}R (offset +{offset:4.2f}R) | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    # ATR-based
    for be_atr in [0.8, 1.0, 1.2, 1.5, 1.8, 2.0, 2.5]:
        for offset in [0.0, 0.05, 0.1]:
            cfg = {
                'be_mode': 'ATR', 'be_val': be_atr, 'be_offset': offset,
                'tp1_r': 2.0, 'tp1_pct': 0.5,
                'tp2_r': 3.5, 'tp2_pct': 0.5,
                'trail_type': 'single', 'trail_stage1_trigger_r': 2.5, 'trail_stage1_lock_r': 1.0,
                'stag_minutes': 180, 'stag_mode': 'fixed',
                'leverage': 1.0, 'risk_pct': 0.015
            }
            res = run_simulation(data, cfg)
            res['be_mode'] = 'ATR'
            res['be_val'] = be_atr
            res['be_offset'] = offset
            be_results.append(res)
            print(f"| BE Gate: {be_atr:4.2f}x ATR (offset +{offset:4.2f}R) | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    be_results.sort(key=lambda x: x['calmar'], reverse=True)
    results_master['breakeven_suite'] = be_results

    # -------------------------------------------------------------
    # SUITE 3: Asymmetric Partial Take-Profit Distributions
    # Testing 2-stage (30/70, 40/60, 50/50, 60/40, 70/30)
    # Testing 3-stage distributions (e.g., 33/33/34, 40/40/20, 50/30/20, 25/50/25)
    # Targets: TP1 (1.5R to 2.2R), TP2 (3.0R to 4.5R), TP3 (5.0R to 7.0R)
    # -------------------------------------------------------------
    print("\n>>> [EXP 3] Testing Asymmetric Partial Take-Profit Distributions...")
    tp_results = []
    
    # 2-Stage Distributions
    tp_dist_2stage = [
        (0.30, 0.70),
        (0.40, 0.60),
        (0.50, 0.50),
        (0.60, 0.40),
        (0.70, 0.30),
        (0.80, 0.20)
    ]
    tp_targets_2stage = [
        (1.8, 3.5),
        (2.0, 3.5),
        (2.0, 4.0),
        (2.2, 4.0),
        (1.8, 4.5),
        (2.0, 4.5)
    ]

    for (p1, p2) in tp_dist_2stage:
        for (r1, r2) in tp_targets_2stage:
            cfg = {
                'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.0,
                'tp1_r': r1, 'tp1_pct': p1,
                'tp2_r': r2, 'tp2_pct': p2,
                'trail_type': 'single', 'trail_stage1_trigger_r': 2.5, 'trail_stage1_lock_r': 1.0,
                'stag_minutes': 180, 'stag_mode': 'fixed',
                'leverage': 1.0, 'risk_pct': 0.015
            }
            res = run_simulation(data, cfg)
            res['type'] = '2-stage'
            res['tp1_r'] = r1; res['tp1_pct'] = p1
            res['tp2_r'] = r2; res['tp2_pct'] = p2
            tp_results.append(res)

    # 3-Stage Distributions (TP1, TP2, TP3)
    tp_configs_3stage = [
        # (p1, p2, p3, r1, r2, r3)
        (0.33, 0.33, 0.34, 1.8, 3.5, 5.0),
        (0.40, 0.40, 0.20, 1.8, 3.5, 5.0),
        (0.50, 0.30, 0.20, 2.0, 3.5, 5.0),
        (0.40, 0.30, 0.30, 2.0, 3.5, 5.5),
        (0.30, 0.40, 0.30, 2.0, 3.5, 6.0),
        (0.50, 0.25, 0.25, 2.0, 4.0, 6.0),
        (0.35, 0.35, 0.30, 1.8, 3.5, 6.0),
    ]
    for (p1, p2, p3, r1, r2, r3) in tp_configs_3stage:
        cfg = {
            'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.0,
            'tp1_r': r1, 'tp1_pct': p1,
            'tp2_r': r2, 'tp2_pct': p2,
            'tp3_r': r3, 'tp3_pct': p3,
            'trail_type': 'single', 'trail_stage1_trigger_r': 2.5, 'trail_stage1_lock_r': 1.0,
            'stag_minutes': 180, 'stag_mode': 'fixed',
            'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_simulation(data, cfg)
        res['type'] = '3-stage'
        res['tp1_r'] = r1; res['tp1_pct'] = p1
        res['tp2_r'] = r2; res['tp2_pct'] = p2
        res['tp3_r'] = r3; res['tp3_pct'] = p3
        tp_results.append(res)
        print(f"| TP 3-Stage: {p1*100:.0f}/{p2*100:.0f}/{p3*100:.0f}% @ {r1}/{r2}/{r3}R | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    tp_results.sort(key=lambda x: x['calmar'], reverse=True)
    results_master['take_profit_suite'] = tp_results

    # -------------------------------------------------------------
    # SUITE 4: Multi-Stage Trailing Stop Protocols
    # Single-stage: Trail 2.5R -> lock 1.0R
    # Multi-stage:
    #   Stage 1: trigger @ 2.0R / 2.2R / 2.5R -> lock 1.0R
    #   Stage 2: trigger @ 3.0R / 3.2R / 3.5R -> lock 1.8R / 2.0R / 2.5R
    # Continuous ATR Trailing: Ratchet SL by 1.0x, 1.5x, 2.0x, 2.5x ATR after TP1
    # -------------------------------------------------------------
    print("\n>>> [EXP 4] Testing Multi-Stage & Dynamic Trailing Stop Protocols...")
    trail_results = []

    # Multi-stage configurations
    multistage_configs = [
        # (s1_trig, s1_lock, s2_trig, s2_lock)
        (2.2, 1.0, 3.2, 2.0),
        (2.5, 1.0, 3.2, 2.0),
        (2.5, 1.0, 3.5, 2.2),
        (2.2, 0.8, 3.0, 1.8),
        (2.5, 1.2, 3.5, 2.2),
        (2.0, 0.8, 3.0, 1.8),
        (2.8, 1.2, 3.8, 2.5)
    ]

    for (s1_t, s1_l, s2_t, s2_l) in multistage_configs:
        cfg = {
            'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.0,
            'tp1_r': 2.0, 'tp1_pct': 0.5,
            'tp2_r': 4.0, 'tp2_pct': 0.5, # give runner room to test stage 2
            'trail_type': 'multi_stage',
            'trail_stage1_trigger_r': s1_t, 'trail_stage1_lock_r': s1_l,
            'trail_stage2_trigger_r': s2_t, 'trail_stage2_lock_r': s2_l,
            'stag_minutes': 180, 'stag_mode': 'fixed',
            'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_simulation(data, cfg)
        res['trail_type'] = 'multi_stage'
        res['params'] = f"S1({s1_t}R->lock {s1_l}R), S2({s2_t}R->lock {s2_l}R)"
        trail_results.append(res)
        print(f"| Trail Multi-Stage: {res['params']} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    # Continuous ATR Trailing
    for atr_step in [1.0, 1.2, 1.5, 1.8, 2.0, 2.5]:
        cfg = {
            'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.0,
            'tp1_r': 2.0, 'tp1_pct': 0.5,
            'tp2_r': 4.5, 'tp2_pct': 0.5,
            'trail_type': 'continuous_atr',
            'trail_step_atr': atr_step,
            'stag_minutes': 180, 'stag_mode': 'fixed',
            'leverage': 1.0, 'risk_pct': 0.015
        }
        res = run_simulation(data, cfg)
        res['trail_type'] = 'continuous_atr'
        res['params'] = f"Ratchet SL @ {atr_step:4.2f}x ATR"
        trail_results.append(res)
        print(f"| Trail Continuous ATR: {res['params']} | Net: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    trail_results.sort(key=lambda x: x['calmar'], reverse=True)
    results_master['trailing_suite'] = trail_results

    # -------------------------------------------------------------
    # SUITE 5: Comprehensive Cross-Grid Synthesis (Global Best Search)
    # Combining top components across all dimensions into candidate champions!
    # -------------------------------------------------------------
    print("\n>>> [EXP 5] Comprehensive Global Synthesis Search...")
    synthesis_grid = []

    # Top stagnation thresholds
    top_stag = [(150, 'fixed', 0), (180, 'fixed', 0), (210, 'fixed', 0), (180, 'decay_sl', 90)]
    # Top breakeven gates
    top_be = [
        ('R', 1.0, 0.0), ('R', 0.9, 0.0), ('R', 1.0, 0.05),
        ('ATR', 1.5, 0.0), ('ATR', 1.2, 0.0)
    ]
    # Top TP structures
    top_tps = [
        (2.0, 0.5, 3.5, 0.5, None, 0.0),
        (2.0, 0.6, 3.5, 0.4, None, 0.0),
        (2.0, 0.4, 3.5, 0.6, None, 0.0),
        (2.0, 0.5, 4.0, 0.5, None, 0.0),
        (1.8, 0.4, 3.5, 0.4, 5.0, 0.2), # 3-stage
        (2.0, 0.5, 3.5, 0.3, 5.0, 0.2), # 3-stage
    ]
    # Top trailing
    top_trails = [
        ('single', 2.5, 1.0, 0, 0),
        ('multi_stage', 2.2, 1.0, 3.2, 2.0),
        ('multi_stage', 2.5, 1.0, 3.5, 2.2),
        ('continuous_atr', 0, 0, 0, 1.8)
    ]

    count = 0
    for stag_min, stag_m, decay_s in top_stag:
        for be_m, be_v, be_off in top_be:
            for tp1r, tp1p, tp2r, tp2p, tp3r, tp3p in top_tps:
                for tr_type, s1t, s1l, s2t, s2l in top_trails:
                    count += 1
                    cfg = {
                        'be_mode': be_m, 'be_val': be_v, 'be_offset': be_off,
                        'tp1_r': tp1r, 'tp1_pct': tp1p,
                        'tp2_r': tp2r, 'tp2_pct': tp2p,
                        'tp3_r': tp3r, 'tp3_pct': tp3p,
                        'trail_type': tr_type,
                        'trail_stage1_trigger_r': s1t, 'trail_stage1_lock_r': s1l,
                        'trail_stage2_trigger_r': s2t, 'trail_stage2_lock_r': s2l,
                        'trail_step_atr': s2l if tr_type == 'continuous_atr' else 1.5,
                        'stag_minutes': stag_min, 'stag_mode': stag_m, 'stag_decay_start_m': decay_s,
                        'leverage': 1.0, 'risk_pct': 0.015
                    }
                    res = run_simulation(data, cfg)
                    res['cfg'] = cfg
                    synthesis_grid.append(res)

    print(f"Tested {count} synthesis combinations.")
    synthesis_grid.sort(key=lambda x: (x['calmar'], x['net_pnl']), reverse=True)
    results_master['synthesis_champions'] = synthesis_grid[:25] # top 25

    print("\n" + "="*80)
    print("TOP 5 GLOBAL CHAMPION ARCHITECTURES (1x Leverage):")
    print("="*80)
    for i, champ in enumerate(synthesis_grid[:5], 1):
        c = champ['cfg']
        tp_str = f"TP1({c['tp1_pct']*100:.0f}%@{c['tp1_r']}R), TP2({c['tp2_pct']*100:.0f}%@{c['tp2_r']}R)"
        if c['tp3_r']: tp_str += f", TP3({c['tp3_pct']*100:.0f}%@{c['tp3_r']}R)"
        print(f"#{i} Net: +${champ['net_pnl']:8.2f} (+{champ['return_pct']:5.2f}%) | PF: {champ['pf']:5.3f} | WR: {champ['win_rate']:5.2f}% | MaxDD: {champ['max_dd']:5.2f}% | Calmar: {champ['calmar']:5.2f}")
        print(f"   Config: BE({c['be_mode']}={c['be_val']}, off={c['be_offset']}) | Stag({c['stag_minutes']}m, {c['stag_mode']}) | Trail({c['trail_type']}) | {tp_str}")

    # Now run leverage scaling (1x, 2x, 3x, 5x) on the #1 Champion
    best_champ_cfg = synthesis_grid[0]['cfg']
    print("\n" + "="*80)
    print("EVALUATING #1 CHAMPION ARCHITECTURE ACROSS LEVERAGE TIERS (1x, 2x, 3x, 5x):")
    print("="*80)
    leverage_tiers = [
        (1.0, 0.015, "1.0x Spot (Safe)"),
        (2.0, 0.025, "2.0x Conservative"),
        (3.0, 0.035, "3.0x Prop Sweet Spot"),
        (4.0, 0.045, "4.0x Aggressive"),
        (5.0, 0.050, "5.0x Max Strike")
    ]
    champ_leverage_results = {}
    for lev, risk, label in leverage_tiers:
        lev_cfg = dict(best_champ_cfg)
        lev_cfg['leverage'] = lev
        lev_cfg['risk_pct'] = risk
        res = run_simulation(data, lev_cfg)
        champ_leverage_results[f"{int(lev)}x"] = {
            'tier': label,
            'leverage': lev,
            'risk_pct': risk,
            'metrics': res
        }
        print(f"| {label:<22} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    results_master['champion_leverage_scaling'] = champ_leverage_results
    results_master['champion_config'] = best_champ_cfg

    # Save to JSON
    out_json_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_RESULTS.json'
    print(f"\n[SAVE] Saving complete audit to {out_json_path}...")
    with open(out_json_path, 'w') as f:
        json.dump(convert_types(results_master), f, indent=2)
    print("[COMPLETE] All optimization suites executed and logged.")

if __name__ == '__main__':
    run_experiment_suite()
