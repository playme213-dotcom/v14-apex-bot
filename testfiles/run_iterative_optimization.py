"""
Iterative 1-Year Backtest & Optimization Engine
Test -> Examine -> Improve -> Optimize (repeat N cycles)
"""
import os, sys, json, time, copy
import pandas as pd
import numpy as np
from datetime import datetime

# Load precomputed setup from rank_all_strategies_1year
sys.path.insert(0, '/home/local-ai/v21')
from rank_all_strategies_1year import (
    df, opens, highs, lows, closes, volumes, n,
    vol_ratios_1m, rolling_high_60, vwap_24h_arr, htf_mask, atr_1h_arr,
    setup_pass, valid_triggers, CATALOG_12
)

RESULTS_DIR = '/home/local-ai/v21/STRATEGY_RESULTS'
os.makedirs(RESULTS_DIR, exist_ok=True)

ITERATIONS = 5  # Number of improve->optimize cycles per run

class StrategyBacktester:
    """Vectorized 1-year backtester matching the router logic."""
    
    def __init__(self, catalog, mode_whitelist, freq_preset='MED_FREQ_BALANCED_PRESET',
                 min_cutoff_med=35, min_cutoff_low=60, min_cutoff_high=15,
                 cooldown=45, time_stop_mins=180,
                 lev_70=4, risk_70=0.040,
                 lev_45=3, risk_45=0.035,
                 lev_25=2, risk_25=0.025,
                 lev_1=1, risk_1=0.015,
                 base_leverage=3, base_risk=0.035,
                 dynamic_leverage=True,
                 min_vol_ratio=1.30,
                 sl_lookback_mult=0.992, sl_lookback_bars=61,
                 sl_atr_mult=0.25, sl_min=0.20, sl_max=2.00,
                 be_mult_default=1.0, be_lock_offset=0.05,
                 vol_lock_trigger=3.25, vol_lock_offset=2.50,
                 tp1_after_be_offset=0.75):
        
        self.catalog = catalog
        self.mode_whitelist = mode_whitelist
        self.freq_preset = freq_preset
        self.min_cutoff_med = min_cutoff_med
        self.min_cutoff_low = min_cutoff_low
        self.min_cutoff_high = min_cutoff_high
        self.cooldown = cooldown
        self.time_stop_mins = time_stop_mins
        self.lev_tiers = [(70, lev_70, risk_70), (45, lev_45, risk_45), (25, lev_25, risk_25), (0, lev_1, risk_1)]
        self.base_leverage = base_leverage
        self.base_risk = base_risk
        self.dynamic_leverage = dynamic_leverage
        self.min_vol_ratio = min_vol_ratio
        self.sl_lookback_mult = sl_lookback_mult
        self.sl_lookback_bars = sl_lookback_bars
        self.sl_atr_mult = sl_atr_mult
        self.sl_min = sl_min
        self.sl_max = sl_max
        self.be_mult_default = be_mult_default
        self.be_lock_offset = be_lock_offset
        self.vol_lock_trigger = vol_lock_trigger
        self.vol_lock_offset = vol_lock_offset
        self.tp1_after_be_offset = tp1_after_be_offset
    
    def _get_min_cutoff(self):
        if self.freq_preset == 'LOW_FREQ_PROP_PRESET':
            return self.min_cutoff_low
        elif self.freq_preset == 'HIGH_FREQ_ACTIVE_PRESET':
            return self.min_cutoff_high
        return self.min_cutoff_med
    
    def _get_leverage_risk(self, total_conf):
        if not self.dynamic_leverage:
            return self.base_leverage, self.base_risk
        for threshold, lev, risk in self.lev_tiers:
            if total_conf >= threshold:
                return lev, risk
        return self.lev_tiers[-1][1], self.lev_tiers[-1][2]
    
    def run(self, starting_balance=10000.0, start_idx=15000):
        """Run full 1-year backtest. Returns results dict."""
        equity = starting_balance
        trades = []  # list of realized PnL per closed position
        position = None
        last_exit_idx = -999999
        overrides_count = 0
        tp1_hits = 0
        strat_counts = {}
        min_cutoff = self._get_min_cutoff()
        
        # Pre-extract arrays for speed
        O = opens; H = highs; L = lows; C = closes; V = volumes
        
        t = start_idx
        while t < n:
            cur_o, cur_h, cur_l, cur_c = O[t], H[t], L[t], C[t]
            
            # === Manage active position ===
            if position is not None:
                mins_in = t - position['entry_bar']
                
                # Breakeven ratchet
                if not position['be_active']:
                    if cur_l <= position['entry'] - position['be_mult'] * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry'] - self.be_lock_offset * position['sl_dist']
                
                # Vol lock
                if not position['vol_accel_locked']:
                    if cur_l <= position['entry'] - self.vol_lock_trigger * position['sl_dist']:
                        position['vol_accel_locked'] = True
                        position['sl'] = position['entry'] - self.vol_lock_offset * position['sl_dist']
                
                # SL hit
                if cur_h >= position['sl']:
                    exit_price = max(position['sl'], cur_o)
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    equity += pnl
                    position['realized_pnl'] += pnl
                    trades.append(position['realized_pnl'])
                    last_exit_idx = t
                    position = None
                    t += 1
                    continue
                
                # TP1 partial (50%)
                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    close_size = position['curr_size'] * 0.5
                    pnl = (position['entry'] - position['tp1']) * close_size
                    equity += pnl
                    position['realized_pnl'] += pnl
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry'] - self.tp1_after_be_offset * position['sl_dist']
                    tp1_hits += 1
                    t += 1
                    continue
                
                # TP2
                elif cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    equity += pnl
                    position['realized_pnl'] += pnl
                    trades.append(position['realized_pnl'])
                    last_exit_idx = t
                    position = None
                    t += 1
                    continue
                
                # Time stop
                elif mins_in >= self.time_stop_mins and not position['tp1_hit']:
                    pnl = (position['entry'] - cur_c) * position['curr_size']
                    equity += pnl
                    position['realized_pnl'] += pnl
                    trades.append(position['realized_pnl'])
                    last_exit_idx = t
                    position = None
                    t += 1
                    continue
            
            # === New entry checks ===
            if position is None and (t - last_exit_idx < self.cooldown):
                t += 1
                continue
            
            if not htf_mask[t]:
                t += 1
                continue
            
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * self.sl_lookback_mult:
                t += 1
                continue
            
            if cur_c > vwap_24h_arr[t] * 1.001:
                t += 1
                continue
            
            if not setup_pass[t]:
                t += 1
                continue
            
            # Check signals
            triggered = []
            total_conf = 0
            for s_key, s_data in self.catalog.items():
                if s_data['sig'][t]:
                    triggered.append((s_key, s_data['name'], s_data['weight'], s_data))
                    total_conf += s_data['weight']
            
            # Apply whitelist filter
            if self.mode_whitelist:
                triggered = [x for x in triggered if x[0] in self.mode_whitelist]
                total_conf = sum(x[2] for x in triggered)
            
            if len(triggered) == 0:
                t += 1
                continue
            if total_conf < min_cutoff:
                t += 1
                continue
            
            # Pick highest confidence
            triggered.sort(key=lambda x: x[2], reverse=True)
            chosen_key, chosen_name, chosen_conf, chosen_data = triggered[0]
            
            # 1m trigger confirmation
            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < self.min_vol_ratio:
                t += 1
                continue
            if not valid_triggers[t]:
                t += 1
                continue
            
            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + self.sl_atr_mult * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < self.sl_min or sl_dist > self.sl_max:
                t += 1
                continue
            
            # Leverage & risk
            leverage, risk_pct = self._get_leverage_risk(total_conf)
            
            risk_dollars = starting_balance * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size:
                pos_size = max_size
            
            # Override check
            if position is not None:
                if chosen_conf > position['chosen_conf']:
                    override_pnl = (position['entry'] - cur_c) * position['curr_size']
                    equity += override_pnl
                    position['realized_pnl'] += override_pnl
                    trades.append(position['realized_pnl'])
                    overrides_count += 1
                    position = None
                else:
                    t += 1
                    continue
            
            # Open position
            strat_counts[chosen_name] = strat_counts.get(chosen_name, 0) + 1
            tp1_r = chosen_data['tp1']
            tp2_r = chosen_data['tp2']
            be_mult = chosen_data['be']
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_r * sl_dist, 2),
                'tp2': round(entry_price - tp2_r * sl_dist, 2),
                'be_mult': be_mult,
                'curr_size': pos_size,
                'realized_pnl': 0.0,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_name,
            }
            t += 1
        
        # === Metrics ===
        if len(trades) == 0:
            return {'trades': 0, 'net_pnl': 0, 'win_rate': 0, 'pf': 0, 'max_dd': 0, 'calmar': 0, 'equity': equity, 'overrides': 0, 'tp1_hits': 0, 'strat_counts': {}}
        
        wins = [p for p in trades if p > 0]
        losses = [abs(p) for p in trades if p < 0]
        pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
        net_pnl = sum(trades)
        win_rate = len(wins) / len(trades) * 100.0
        return_pct = (net_pnl / starting_balance) * 100.0
        
        # Max drawdown on equity curve
        eq_curve = [starting_balance]
        for p in trades:
            eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
        calmar = (return_pct / abs(max_dd)) if abs(max_dd) > 0 else 0.0
        
        return {
            'trades': len(trades),
            'net_pnl': round(net_pnl, 2),
            'return_pct': round(return_pct, 2),
            'win_rate': round(win_rate, 2),
            'pf': round(pf, 3),
            'max_dd': round(max_dd, 2),
            'calmar': round(calmar, 3),
            'equity': round(equity, 2),
            'overrides': overrides_count,
            'tp1_hits': tp1_hits,
            'strat_counts': strat_counts,
        }


def run_iterative_test():
    print("="*80)
    print("ITERATIVE 1-YEAR BACKTEST & OPTIMIZATION ENGINE")
    print("="*80)
    print(f"Data: {n:,} 1m bars | {df['datetime'].iloc[0]} to {df['datetime'].iloc[-1]}")
    print(f"Cycles: {ITERATIONS} improve->optimize rounds\n")
    
    # Define the 4 modes from v21
    MODES = {
        'TOP4_POSITIVE_LOW_DD_ONLY': ['MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'PROP_SHIELD_VWAS'],
        'TOP4_POSITIVE_PROFIT_RATIO_ONLY': ['ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION'],
        'TOP4_POSITIVE_WIN_RATE_ONLY': ['CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ELDER_RAY_BEAR_THRUST', 'ULTRA_VOLATILITY_SPIKE'],
        'ALL_POSITIVE_STRATEGIES_ONLY': ['ELDER_RAY_BEAR_THRUST', 'CYCLE_DPO_RUNNER', 'MFI_MONEY_FLOW_EXHAUSTION', 'ULTRA_VOLATILITY_SPIKE', 'PROP_SHIELD_VWAS'],
    }
    
    all_results = []
    
    for mode_name, strat_keys in MODES.items():
        print(f"\n{'='*80}")
        print(f"MODE: {mode_name}")
        print(f"{'='*80}")
        
        # Build catalog subset
        catalog = {k: CATALOG_12[k] for k in strat_keys if k in CATALOG_12}
        whitelist = set(strat_keys)
        
        # Baseline test
        bt = StrategyBacktester(catalog, whitelist)
        base = bt.run()
        print(f"\n[BASELINE] Trades: {base['trades']} | Net PnL: ${base['net_pnl']:+.2f} | WR: {base['win_rate']}% | PF: {base['pf']} | Max DD: {base['max_dd']}% | Calmar: {base['calmar']} | Overrides: {base['overrides']}")
        
        best_result = copy.deepcopy(base)
        best_params = {}
        
        # Iterative optimization cycles
        for cycle in range(1, ITERATIONS + 1):
            print(f"\n--- Cycle {cycle}/{ITERATIONS} ---")
            
            # Generate parameter variations around current best
            param_variants = []
            
            # Vary leverage tiers
            for lev70 in [3, 4, 5]:
                for risk70 in [0.035, 0.040, 0.045]:
                    for lev45 in [2, 3, 4]:
                        for risk45 in [0.030, 0.035, 0.040]:
                            for cooldown in [30, 45, 60]:
                                for min_vol in [1.20, 1.30, 1.40]:
                                    param_variants.append({
                                        'lev_70': lev70, 'risk_70': risk70,
                                        'lev_45': lev45, 'risk_45': risk45,
                                        'cooldown': cooldown,
                                        'min_vol_ratio': min_vol,
                                    })
            
            # Test variants
            best_cycle_result = None
            best_cycle_params = None
            
            for params in param_variants:
                bt2 = StrategyBacktester(
                    catalog, whitelist,
                    lev_70=params['lev_70'], risk_70=params['risk_70'],
                    lev_45=params['lev_45'], risk_45=params['risk_45'],
                    lev_25=2, risk_25=0.025,
                    lev_1=1, risk_1=0.015,
                    cooldown=params['cooldown'],
                    min_vol_ratio=params['min_vol_ratio'],
                )
                res = bt2.run()
                score = res['net_pnl'] - abs(res['max_dd']) * 50  # PnL penalized by DD
                if best_cycle_result is None or score > best_cycle_result['score']:
                    best_cycle_result = {'result': res, 'score': score, 'params': params}
            
            if best_cycle_result and best_cycle_result['result']['net_pnl'] > best_result['net_pnl']:
                best_result = copy.deepcopy(best_cycle_result['result'])
                best_params = best_cycle_result['params']
                print(f"  Cycle {cycle} IMPROVEMENT: PnL ${best_result['net_pnl']:+.2f} | WR {best_result['win_rate']}% | PF {best_result['pf']} | DD {best_result['max_dd']}% | Calmar {best_result['calmar']}")
                print(f"    Params: {best_params}")
            else:
                print(f"  Cycle {cycle}: No improvement over baseline (${base['net_pnl']:+.2f})")
                break
        
        all_results.append({
            'mode': mode_name,
            'strategies': strat_keys,
            'baseline': base,
            'optimized': best_result,
            'best_params': best_params,
        })
    
    # Save results
    out_file = f'{RESULTS_DIR}/ITERATIVE_OPTIMIZATION_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(all_results, f, indent=2)
    
    print(f"\n{'='*80}")
    print("FINAL SUMMARY - ALL MODES")
    print(f"{'='*80}")
    for r in all_results:
        b = r['baseline']
        o = r['optimized']
        print(f"\n{r['mode']}:")
        print(f"  Baseline:  Trades={b['trades']:3} PnL=${b['net_pnl']:+8.2f} WR={b['win_rate']:5.1f}% PF={b['pf']:5.3f} DD={b['max_dd']:6.2f}% Calmar={b['calmar']:5.2f}")
        print(f"  Optimized: Trades={o['trades']:3} PnL=${o['net_pnl']:+8.2f} WR={o['win_rate']:5.1f}% PF={o['pf']:5.3f} DD={o['max_dd']:6.2f}% Calmar={o['calmar']:5.2f} Overrides={o['overrides']}")
        if r['best_params']:
            print(f"  Best Params: {r['best_params']}")
    
    print(f"\nResults saved to: {out_file}")
    return all_results


if __name__ == '__main__':
    run_iterative_test()
