import pandas as pd
import numpy as np
import bisect
import time
import json
import os
from run_annual_exit_suite import load_1year_dataset, convert_types

def calculate_atr_series(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(period).mean().values

def run_sprint11_chandelier_simulation(data, config):
    # Base Exit Architecture Settings
    stag_minutes = config.get('stag_minutes', 180)
    be_val = config.get('be_val', 1.0)
    be_offset = config.get('be_offset', 0.05)
    tp1_r = config.get('tp1_r', 2.0)
    tp2_r = config.get('tp2_r', 3.5)
    trail_trigger_r = config.get('trail_trigger_r', 2.5)
    trail_lock_r = config.get('trail_lock_r', 1.0)
    cooldown_mins = config.get('cooldown_mins', 90)

    # Dynamic ATR TP1
    use_dynamic_atr = config.get('use_dynamic_atr', True)
    atr_hi = config.get('atr_hi', 0.8)
    atr_lo = config.get('atr_lo', 0.5)
    p_hi = config.get('p_hi', 0.20)
    p_mid = config.get('p_mid', 0.40)
    p_lo = config.get('p_lo', 0.60)
    static_tp1_p = config.get('static_tp1_p', 0.40)

    # SPRINT 11: Chandelier Trailing Stop vs Static Ratchet
    # mode: 'static_ratchet' (+1.5R -> lock +0.75R) vs 'chandelier_exit'
    trail_mode = config.get('trail_mode', 'static_ratchet')
    early_ratchet_trigger_r = config.get('early_ratchet_trigger_r', 1.5)
    early_ratchet_lock_r = config.get('early_ratchet_lock_r', 0.75)
    
    # Chandelier parameters:
    # Triggered once favorable excursion hits chandelier_trigger_r (e.g. 1.0R, 1.2R, 1.5R)
    # SL trailed at (Lowest Low + chandelier_atr_mult * 15m ATR) for shorts
    chandelier_trigger_r = config.get('chandelier_trigger_r', 1.0)
    chandelier_atr_mult = config.get('chandelier_atr_mult', 2.0)
    chandelier_lookback = config.get('chandelier_lookback', 15) # bars

    leverage = config.get('leverage', 3.0)
    risk_pct = config.get('risk_pct', 0.035)

    n = data['n']
    timestamps_min = data['timestamps_min']
    opens = data['opens']
    highs = data['highs']
    lows = data['lows']
    closes = data['closes']
    volumes = data['volumes']
    vol_mas = data['vol_mas']
    vwaps_24h = data['vwaps_24h']
    
    d1_dict = data['d1_dict']
    h4_dict = data['h4_dict']
    h1_dict = data['h1_dict']
    m5_dict = data['m5_dict']
    d1_keys = data['d1_keys']
    h4_keys = data['h4_keys']
    h1_keys = data['h1_keys']
    m5_keys = data['m5_keys']
    dt_1d_arr = data['dt_1d_arr']
    dt_4h_arr = data['dt_4h_arr']
    dt_1h_arr = data['dt_1h_arr']
    dt_5m_arr = data['dt_5m_arr']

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
    early_ratchet_hit = False
    chandelier_active = False
    tp1_hit = False
    runner_trailed = False
    highest_favorable_r = 0.0
    lowest_price_seen = 999999.0
    last_exit_min = -999999

    for t in range(25000, n):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if in_pos:
            mins_in = cur_t_min - entry_min
            curr_fav_r = (entry_price - cur_l) / sl_dist
            if curr_fav_r > highest_favorable_r:
                highest_favorable_r = curr_fav_r
            if cur_l < lowest_price_seen:
                lowest_price_seen = cur_l

            # 1. Stagnation Exit
            if not tp1_hit and mins_in >= stag_minutes:
                exit_price = cur_c
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({
                    'pnl': trade_pnl,
                    'reason': 'TIME_EXIT',
                    'holding_mins': mins_in,
                    'mfe_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 2. Breakeven Gate
            if not be_active:
                if cur_l <= entry_price - be_val * sl_dist:
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 3. Trailing Stop Architecture: Static Ratchet vs Chandelier Exit
            if trail_mode == 'static_ratchet':
                if not early_ratchet_hit:
                    if cur_l <= entry_price - early_ratchet_trigger_r * sl_dist:
                        early_ratchet_hit = True
                        new_sl = entry_price - early_ratchet_lock_r * sl_dist
                        if new_sl < sl_price:
                            sl_price = new_sl

            elif trail_mode == 'chandelier_exit':
                if not chandelier_active:
                    if cur_l <= entry_price - chandelier_trigger_r * sl_dist:
                        chandelier_active = True
                
                if chandelier_active:
                    # Chandelier Stop pegged above lowest low by mult * ATR
                    # For short: Stop = Lowest_Low_N + mult * ATR
                    recent_low = np.min(lows[max(entry_bar, t - chandelier_lookback):t+1])
                    chandelier_sl = recent_low + chandelier_atr_mult * atr_val
                    if chandelier_sl < sl_price:
                        sl_price = chandelier_sl

            # 4. Runner Trailing Lock (+2.5R -> lock +1.0R)
            if tp1_hit and not runner_trailed:
                if cur_l <= entry_price - trail_trigger_r * sl_dist:
                    runner_trailed = True
                    new_sl = entry_price - trail_lock_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

            # 5. Stop Loss / Ratchet / Chandelier Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'SL'
                elif runner_trailed:
                    reason = 'TRAIL_PROFIT'
                elif chandelier_active:
                    reason = 'CHANDELIER_EXIT'
                elif early_ratchet_hit:
                    reason = 'RATCHET_EARLY'
                else:
                    reason = 'BE_STOP'

                trades.append({
                    'pnl': trade_pnl,
                    'reason': reason,
                    'holding_mins': mins_in,
                    'mfe_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 6. TP1 Hit
            if not tp1_hit:
                tp1_target = entry_price - tp1_r * sl_dist
                if cur_l <= tp1_target:
                    tp1_hit = True
                    close_size = init_size * assigned_tp1_pct
                    pnl = (entry_price - tp1_target) * close_size
                    trade_pnl += pnl
                    curr_size -= close_size
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 7. TP2 Runner Hit (+3.5R)
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    pnl = (entry_price - tp2_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl,
                        'reason': 'TP2_RUNNER',
                        'holding_mins': mins_in,
                        'mfe_r': highest_favorable_r
                    })
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

        if not in_pos:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
                continue

            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.02:
                continue

            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0: continue
            b_1h = h1_dict[h1_keys[idx_1h]]
            if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']:
                continue
            if np.isnan(b_1h['adx']) or b_1h['adx'] < 22:
                continue
            if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < 36:
                continue

            cur_vwap = vwaps_24h[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001:
                continue

            cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
            idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
            if idx_5m >= 0:
                b_5m = m5_dict[m5_keys[idx_5m]]
                if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']:
                    continue

            lookback_high = np.max(highs[max(0, t-60):t])
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
            if cur_h < lookback_high * 0.992:
                continue

            vol_ma = vol_mas[t]
            if not np.isnan(vol_ma) and volumes[t] < 0.85 * vol_ma:
                continue

            candle_range = cur_h - cur_l
            if candle_range <= 0.05: continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                sl_dist = sl_price - entry_price
                if sl_dist < 0.20 or sl_dist > 2.00:
                    continue

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                max_allowable = (equity * leverage) / entry_price
                if position_size > max_allowable:
                    position_size = max_allowable

                if use_dynamic_atr:
                    if atr_1h >= atr_hi:
                        assigned_tp1_pct = p_hi
                    elif atr_1h <= atr_lo:
                        assigned_tp1_pct = p_lo
                    else:
                        assigned_tp1_pct = p_mid
                else:
                    assigned_tp1_pct = static_tp1_p

                in_pos = True
                entry_bar = t
                entry_min = cur_t_min
                init_size = position_size
                curr_size = position_size
                trade_pnl = 0.0
                be_active = False
                early_ratchet_hit = False
                chandelier_active = False
                tp1_hit = False
                runner_trailed = False
                highest_favorable_r = 0.0
                lowest_price_seen = cur_l

    if len(trades) == 0:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'calmar': 0.0}

    res_df = pd.DataFrame(trades)
    wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
    losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
    pf = wins / losses if losses > 0 else 999.0
    net_pnl = res_df['pnl'].sum()
    win_count = len(res_df[res_df['pnl'] > 0])
    win_rate = (win_count / len(res_df)) * 100

    eq_curve = [starting_balance]
    for p in res_df['pnl']:
        eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    dd_series = ((s_eq - s_eq.cummax()) / s_eq.cummax()) * 100
    max_dd = dd_series.min()
    reasons = res_df['reason'].value_counts().to_dict()
    ret_pct = (net_pnl / starting_balance) * 100
    calmar = ret_pct / abs(max_dd) if abs(max_dd) > 0.001 else ret_pct

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 2),
        'reasons': reasons
    }

def run_sprint11_suite():
    data = load_1year_dataset()
    print("\n" + "="*80)
    print("STARTING SPRINT 11: CHANDELIER EXIT VS STATIC RATCHET AUDIT (524,161 1m BARS)")
    print("================================================================================")

    chandelier_tests = [
        # (trail_mode, trig_r, atr_mult, lookback, name)
        ('static_ratchet', 1.5, 0, 0, "Benchmark: Static Ratchet (+1.5R -> lock +0.75R)"),
        ('chandelier_exit', 1.0, 1.5, 15, "Chandelier (Trig 1.0R, 1.5x ATR, 15 bars)"),
        ('chandelier_exit', 1.0, 2.0, 15, "Chandelier (Trig 1.0R, 2.0x ATR, 15 bars)"),
        ('chandelier_exit', 1.0, 2.5, 15, "Chandelier (Trig 1.0R, 2.5x ATR, 15 bars)"),
        ('chandelier_exit', 1.2, 2.0, 15, "Chandelier (Trig 1.2R, 2.0x ATR, 15 bars)"),
        ('chandelier_exit', 1.5, 1.5, 15, "Chandelier (Trig 1.5R, 1.5x ATR, 15 bars)"),
        ('chandelier_exit', 1.5, 2.0, 15, "Chandelier (Trig 1.5R, 2.0x ATR, 15 bars)"),
        ('chandelier_exit', 1.5, 2.5, 15, "Chandelier (Trig 1.5R, 2.5x ATR, 15 bars)"),
        ('chandelier_exit', 1.0, 2.0, 30, "Chandelier (Trig 1.0R, 2.0x ATR, 30 bars)"),
        ('chandelier_exit', 1.5, 2.0, 30, "Chandelier (Trig 1.5R, 2.0x ATR, 30 bars)")
    ]

    results_sprint11 = []
    print("\n>>> Evaluating Chandelier Trailing Stop Parameters at 3.0x Leverage...")
    for mode, trig, mult, lb, name in chandelier_tests:
        cfg = {
            'trail_mode': mode,
            'chandelier_trigger_r': trig,
            'chandelier_atr_mult': mult,
            'chandelier_lookback': lb,
            'early_ratchet_trigger_r': 1.5,
            'early_ratchet_lock_r': 0.75,
            'stag_minutes': 180,
            'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp2_r': 3.5,
            'trail_trigger_r': 2.5, 'trail_lock_r': 1.0,
            'use_dynamic_atr': True,
            'cooldown_mins': 90,
            'leverage': 3.0, 'risk_pct': 0.035
        }
        res = run_sprint11_chandelier_simulation(data, cfg)
        res['name'] = name
        res['cfg'] = cfg
        results_sprint11.append(res)
        print(f"| {name:<46} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    results_sprint11.sort(key=lambda x: (x['calmar'], x['net_pnl']), reverse=True)

    print("\n" + "="*80)
    print("SPRINT 11 TOP 5 TRAILING ARCHITECTURES (3.0x Leverage):")
    print("="*80)
    for i, r in enumerate(results_sprint11[:5], 1):
        print(f"#{i} {r['name']:<46} | Net: +${r['net_pnl']:9.2f} (+{r['return_pct']:6.1f}%) | PF: {r['pf']:5.3f} | WR: {r['win_rate']:5.2f}% | MaxDD: {r['max_dd']:5.2f}% | Calmar: {r['calmar']:5.2f} | Exits: {r['reasons']}")

    # Leverage scaling on the #1 Champion
    champ = results_sprint11[0]
    champ_cfg = champ['cfg']
    print(f"\n[LEVERAGE SCALING] Testing #1 Champion ({champ['name']}) across 1x-5x:")
    champ_scaling = {}
    for lev, risk, lbl in [(1.0, 0.015, "1.0x Spot (Safe)"), (2.0, 0.025, "2.0x Conservative"), (2.5, 0.030, "2.5x Prop Conservative"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (4.0, 0.045, "4.0x Aggressive"), (5.0, 0.050, "5.0x Max Strike")]:
        c = dict(champ_cfg)
        c['leverage'] = lev
        c['risk_pct'] = risk
        res = run_sprint11_chandelier_simulation(data, c)
        champ_scaling[f"{lev}x"] = {
            'tier': lbl, 'leverage': lev, 'risk_pct': risk, 'metrics': res
        }
        print(f"| {lbl:<24} | Trades: {res['trades']:3d} | Net: +${res['net_pnl']:10.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CHANDELIER_EXIT_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint11_results': results_sprint11,
            'top_champion': champ,
            'champion_scaling': champ_scaling
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 11 Chandelier Exit Audit saved to {out_path}.")

if __name__ == '__main__':
    run_sprint11_suite()
