import pandas as pd
import numpy as np
import bisect
import time
import json
import os
from run_annual_exit_suite import load_1year_dataset, convert_types

def calculate_5m_vwap_bands(df_raw, std_multiplier=1.0):
    """
    Computes 5m rolling VWAP and +1.0 / +1.5 / +2.0 StdDev bands on 1m data mapped to 5m.
    """
    df = df_raw.copy()
    # 5m bucket
    df['bucket_5m'] = df['datetime'].dt.floor('5min')
    
    # Calculate typical price and volume typical price
    df['tp'] = (df['high'] + df['low'] + df['close']) / 3.0
    df['tp_v'] = df['tp'] * df['volume']
    
    # Rolling 24-hour VWAP on 1m
    # Or session/intraday 5m VWAP
    # Let's compute rolling 24h VWAP and StdDev
    window = 1440 # 24h in minutes
    roll_tp_v = df['tp_v'].rolling(window, min_periods=60).sum()
    roll_v = df['volume'].rolling(window, min_periods=60).sum()
    vwap = roll_tp_v / (roll_v + 1e-9)
    
    # StdDev from VWAP
    variance = ((df['tp'] - vwap)**2 * df['volume']).rolling(window, min_periods=60).sum() / (roll_v + 1e-9)
    vwap_std = np.sqrt(variance)
    
    upper_band = vwap + std_multiplier * vwap_std
    return vwap.values, upper_band.values

def run_sprint17_vwap_band_sim(data, config, vwap_upper_arr):
    stag_minutes = config.get('stag_minutes', 180)
    be_val = config.get('be_val', 1.0)
    be_offset = config.get('be_offset', 0.05)
    tp1_r = config.get('tp1_r', 2.0)
    tp2_r = config.get('tp2_r', 3.5)
    early_ratchet_trigger_r = config.get('early_ratchet_trigger_r', 1.5)
    early_ratchet_lock_r = config.get('early_ratchet_lock_r', 0.75)
    time_decay_thresh_m = config.get('time_decay_thresh_m', 120)
    time_decay_tight_r = config.get('time_decay_tight_r', 0.80)
    cooldown_mins = config.get('cooldown_mins', 90)

    use_dynamic_atr = config.get('use_dynamic_atr', True)
    atr_hi = config.get('atr_hi', 0.8)
    atr_lo = config.get('atr_lo', 0.5)
    p_hi = config.get('p_hi', 0.20)
    p_mid = config.get('p_mid', 0.40)
    p_lo = config.get('p_lo', 0.60)
    static_tp1_p = config.get('static_tp1_p', 0.40)

    trail_mode = config.get('trail_mode', 'swing_trail') # 'static_runner_lock', 'swing_trail', 'vwap_band_trail'
    swing_lookback = config.get('swing_lookback', 60)
    swing_buffer_r = config.get('swing_buffer_r', 0.15)
    ratchet_to_vwap_at_1_5r = config.get('ratchet_to_vwap_at_1_5r', False)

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
    time_decay_tightened = False
    early_ratchet_hit = False
    tp1_hit = False
    runner_trailed = False
    highest_favorable_r = 0.0
    last_exit_min = -999999

    for t in range(25000, n):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if in_pos:
            mins_in = cur_t_min - entry_min
            curr_fav_r = (entry_price - cur_l) / sl_dist
            if curr_fav_r > highest_favorable_r:
                highest_favorable_r = curr_fav_r

            # 1. 180m Stagnation Cut
            if not tp1_hit and mins_in >= stag_minutes:
                exit_price = cur_c
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({
                    'pnl': trade_pnl, 'reason': 'TIME_EXIT', 'holding_mins': mins_in, 'mfe_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 2. 120m Time-Decay Stop Tightening (Tighten to 0.80R)
            if not be_active and not time_decay_tightened:
                if mins_in >= time_decay_thresh_m:
                    time_decay_tightened = True
                    tightened_sl = entry_price + time_decay_tight_r * sl_dist
                    if tightened_sl < sl_price:
                        sl_price = tightened_sl

            # 3. Breakeven Gate (+1.0R -> lock +0.05R buffer)
            if not be_active:
                if cur_l <= entry_price - be_val * sl_dist:
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 4. Accelerated Profit-Protection Ratchet (+1.5R favorable excursion)
            if not early_ratchet_hit:
                if cur_l <= entry_price - early_ratchet_trigger_r * sl_dist:
                    early_ratchet_hit = True
                    if ratchet_to_vwap_at_1_5r and vwap_upper_arr is not None:
                        # Trail to VWAP Upper Band
                        vwap_upper = vwap_upper_arr[t]
                        if not np.isnan(vwap_upper) and vwap_upper < sl_price:
                            sl_price = vwap_upper
                    else:
                        new_sl = entry_price - early_ratchet_lock_r * sl_dist
                        if new_sl < sl_price:
                            sl_price = new_sl

            # Continuous VWAP Upper Band Trailing post-+1.5R if configured
            if early_ratchet_hit and ratchet_to_vwap_at_1_5r and vwap_upper_arr is not None:
                vwap_upper = vwap_upper_arr[t]
                if not np.isnan(vwap_upper) and vwap_upper < sl_price:
                    sl_price = vwap_upper

            # 5. Post-TP1 Trailing Architecture: Static Lock vs 60-Bar Swing vs VWAP Band
            if tp1_hit:
                if trail_mode == 'static_runner_lock':
                    if not runner_trailed:
                        if cur_l <= entry_price - 2.5 * sl_dist:
                            runner_trailed = True
                            new_sl = entry_price - 1.0 * sl_dist
                            if new_sl < sl_price:
                                sl_price = new_sl
                elif trail_mode == 'swing_trail':
                    recent_high = np.max(highs[max(entry_bar, t - swing_lookback):t+1])
                    swing_sl = recent_high + swing_buffer_r * sl_dist
                    if swing_sl < sl_price:
                        sl_price = swing_sl
                        runner_trailed = True
                elif trail_mode == 'vwap_band_trail':
                    if vwap_upper_arr is not None:
                        vwap_upper = vwap_upper_arr[t]
                        if not np.isnan(vwap_upper) and vwap_upper < sl_price:
                            sl_price = vwap_upper
                            runner_trailed = True

            # 6. Stop Loss / Ratchet / Trail Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'DECAY_SL' if time_decay_tightened else 'SL'
                elif runner_trailed:
                    reason = 'VWAP_BAND_TRAIL' if trail_mode == 'vwap_band_trail' else ('SWING_TRAIL' if trail_mode == 'swing_trail' else 'TRAIL_PROFIT')
                elif early_ratchet_hit:
                    reason = 'RATCHET_EARLY'
                else:
                    reason = 'BE_STOP'

                trades.append({
                    'pnl': trade_pnl, 'reason': reason, 'holding_mins': mins_in, 'mfe_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 7. TP1 Hit (+2.0R)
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

            # 8. TP2 Runner Hit (+3.5R)
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    pnl = (entry_price - tp2_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl, 'reason': 'TP2_RUNNER', 'holding_mins': mins_in, 'mfe_r': highest_favorable_r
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
                time_decay_tightened = False
                early_ratchet_hit = False
                tp1_hit = False
                runner_trailed = False
                highest_favorable_r = 0.0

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

def run_sprint17_suite():
    data = load_1year_dataset()
    df_raw = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv')
    df_raw['datetime'] = pd.to_datetime(df_raw['timestamp'], utc=True)
    df_raw = df_raw.sort_values('datetime').reset_index(drop=True)

    print("[INIT] Computing rolling VWAP bands (+0.5, +1.0, +1.5, +2.0 StdDev)...")
    _, upper_0_5 = calculate_5m_vwap_bands(df_raw, 0.5)
    _, upper_1_0 = calculate_5m_vwap_bands(df_raw, 1.0)
    _, upper_1_5 = calculate_5m_vwap_bands(df_raw, 1.5)
    _, upper_2_0 = calculate_5m_vwap_bands(df_raw, 2.0)

    trail_experiments = [
        # (trail_mode, swing_lb, swing_buf, ratchet_to_vwap, vwap_arr, name)
        ('static_runner_lock', 0, 0, False, None, 'Benchmark Baseline (Static Lock +1.0R at +2.5R)'),
        ('swing_trail', 60, 0.15, False, None, 'Sprint 13 Champion (60-bar Swing Trail)'),
        ('swing_trail', 60, 0.15, True, upper_1_0, 'Dynamic Ratchet at +1.5R to VWAP +1.0 StdDev + Swing Trail Post-TP1'),
        ('swing_trail', 60, 0.15, True, upper_0_5, 'Dynamic Ratchet at +1.5R to VWAP +0.5 StdDev + Swing Trail Post-TP1'),
        ('swing_trail', 60, 0.15, True, upper_1_5, 'Dynamic Ratchet at +1.5R to VWAP +1.5 StdDev + Swing Trail Post-TP1'),
        ('vwap_band_trail', 0, 0, False, upper_1_0, 'VWAP +1.0 StdDev Band Trail Post-TP1 (Pure VWAP Trail)'),
        ('vwap_band_trail', 0, 0, False, upper_1_5, 'VWAP +1.5 StdDev Band Trail Post-TP1 (Pure VWAP Trail)'),
        ('vwap_band_trail', 0, 0, False, upper_2_0, 'VWAP +2.0 StdDev Band Trail Post-TP1 (Pure VWAP Trail)')
    ]

    print("\n================================================================================")
    print("STARTING SPRINT 17: VWAP UPPER BAND DYNAMIC RATCHET AUDIT (524,161 1m BARS)")
    print("================================================================================")

    results = []
    for mode, lb, buf, r_vwap, v_arr, name in trail_experiments:
        cfg = {
            'trail_mode': mode,
            'swing_lookback': lb,
            'swing_buffer_r': buf,
            'ratchet_to_vwap_at_1_5r': r_vwap,
            'early_ratchet_trigger_r': 1.5,
            'early_ratchet_lock_r': 0.75,
            'time_decay_thresh_m': 120,
            'time_decay_tight_r': 0.80,
            'stag_minutes': 180,
            'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp2_r': 3.5,
            'use_dynamic_atr': True,
            'cooldown_mins': 90,
            'leverage': 3.0, 'risk_pct': 0.035
        }
        res = run_sprint17_vwap_band_sim(data, cfg, v_arr)
        res['name'] = name
        res['cfg'] = cfg
        results.append(res)
        print(f"| {name:<70} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_BAND_TRAIL_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint17_results': results
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 17 VWAP Band Results saved to {out_path}.")

if __name__ == '__main__':
    run_sprint17_suite()
