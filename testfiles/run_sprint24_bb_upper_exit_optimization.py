import pandas as pd
import numpy as np
import bisect
import time
import json
import os
from run_annual_exit_suite import load_1year_dataset, convert_types
from run_sprint23_vwap_slope_optimization import calculate_15m_vwap_slope

def calculate_15m_bb_pct_b(df_raw, period=20, num_std=2.0):
    df = df_raw.copy()
    df['dt'] = pd.to_datetime(df['datetime'], utc=True)
    df_15m = df.set_index('dt').resample('15min').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    }).dropna().reset_index()
    
    df_15m['sma'] = df_15m['close'].rolling(period, min_periods=period).mean()
    df_15m['std'] = df_15m['close'].rolling(period, min_periods=period).std(ddof=0)
    df_15m['upper'] = df_15m['sma'] + num_std * df_15m['std']
    df_15m['lower'] = df_15m['sma'] - num_std * df_15m['std']
    df_15m['pct_b'] = (df_15m['close'] - df_15m['lower']) / (df_15m['upper'] - df_15m['lower'] + 1e-9)
    
    return dict(zip(df_15m['dt'], df_15m['pct_b'])), sorted(list(df_15m['dt']))

def run_sprint24_bb_exit_sim(data, config, slope_15m_dict, slope_15m_keys, bb_15m_dict, bb_15m_keys, dt_15m_arr):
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

    trail_mode = config.get('trail_mode', 'asym_swing_trail')
    swing_lookback = config.get('swing_lookback', 60)
    swing_buffer_r = config.get('swing_buffer_r', 0.15)

    # Volatility Acceleration Stop Lock (+3.25R -> lock +2.5R Champion)
    use_vol_accel_lock = config.get('use_vol_accel_lock', True)
    accel_trigger_r = config.get('accel_trigger_r', 3.25)
    accel_lock_r = config.get('accel_lock_r', 2.50)

    # PR-144: 15m VWAP Slope Reversal Exit (> +0.010%/bar, min 15m)
    use_vwap_slope_exit = config.get('use_vwap_slope_exit', True)
    slope_exit_thresh = config.get('slope_exit_thresh', 0.010)
    min_holding_before_slope_exit = config.get('min_holding_before_slope_exit', 15)

    # SPRINT 24: 15m Bollinger Band %b Upper Band Exit
    use_bb_upper_exit = config.get('use_bb_upper_exit', False)
    bb_pct_b_thresh = config.get('bb_pct_b_thresh', 0.95)
    min_holding_before_bb_exit = config.get('min_holding_before_bb_exit', 30)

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
    trade_pnl = 0.0
    
    tp1_hit = False
    be_active = False
    early_ratchet_hit = False
    time_decay_tightened = False
    runner_trailed = False
    vol_accel_hit = False
    highest_favorable_r = 0.0
    last_exit_min = -999999
    assigned_tp1_pct = static_tp1_p

    for t in range(25000, n):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if in_pos:
            mins_in = cur_t_min - entry_min
            curr_fav_r = (entry_price - cur_l) / sl_dist
            if curr_fav_r > highest_favorable_r:
                highest_favorable_r = curr_fav_r

            # 1. Emergency 15m Bollinger Band %b Upper Band Exit
            if use_bb_upper_exit and mins_in >= min_holding_before_bb_exit:
                cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                idx_15m_bb = bisect.bisect_left(bb_15m_keys, cur_15m_bucket) - 1
                if idx_15m_bb >= 0:
                    pct_b = bb_15m_dict.get(bb_15m_keys[idx_15m_bb], 0.5)
                    if pct_b >= bb_pct_b_thresh:
                        exit_price = cur_c
                        pnl = (entry_price - exit_price) * curr_size
                        trade_pnl += pnl
                        equity += trade_pnl
                        trades.append({
                            'pnl': trade_pnl, 'reason': 'BB_UPPER_EXIT', 'holding_mins': mins_in, 'mfe_r': highest_favorable_r
                        })
                        last_exit_min = cur_t_min
                        in_pos = False
                        continue

            # 2. Emergency 15m VWAP Slope Reversal Exit (PR-144 Champion)
            if use_vwap_slope_exit and mins_in >= min_holding_before_slope_exit:
                cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                idx_15m = bisect.bisect_left(slope_15m_keys, cur_15m_bucket) - 1
                if idx_15m >= 0:
                    v_slope = slope_15m_dict.get(slope_15m_keys[idx_15m], 0.0)
                    if v_slope >= slope_exit_thresh:
                        exit_price = cur_c
                        pnl = (entry_price - exit_price) * curr_size
                        trade_pnl += pnl
                        equity += trade_pnl
                        trades.append({
                            'pnl': trade_pnl, 'reason': 'VWAP_SLOPE_REVERSAL', 'holding_mins': mins_in, 'mfe_r': highest_favorable_r
                        })
                        last_exit_min = cur_t_min
                        in_pos = False
                        continue

            # 3. 180m Stagnation Cut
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

            # 4. 120m Time-Decay Stop Tightening (Tighten to 0.80R)
            if not be_active and not time_decay_tightened:
                if mins_in >= time_decay_thresh_m:
                    time_decay_tightened = True
                    tightened_sl = entry_price + time_decay_tight_r * sl_dist
                    if tightened_sl < sl_price:
                        sl_price = tightened_sl

            # 5. Breakeven Gate (+1.0R -> lock +0.05R buffer)
            if not be_active:
                if cur_l <= entry_price - be_val * sl_dist:
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 6. Accelerated Profit-Protection Ratchet (+1.5R -> lock +0.75R)
            if not early_ratchet_hit:
                if cur_l <= entry_price - early_ratchet_trigger_r * sl_dist:
                    early_ratchet_hit = True
                    new_sl = entry_price - early_ratchet_lock_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

            # 7. Post-TP1 Trailing Architecture (+2.0R TP1 Hit)
            if tp1_hit:
                if trail_mode == 'asym_swing_trail':
                    recent_high = np.max(highs[max(entry_bar, t - swing_lookback):t+1])
                    swing_sl = recent_high + swing_buffer_r * sl_dist
                    if swing_sl < sl_price:
                        sl_price = swing_sl
                        runner_trailed = True

            # 8. Volatility Acceleration Stop Lock (+3.25R excursion -> lock +2.5R)
            if use_vol_accel_lock and not vol_accel_hit:
                if curr_fav_r >= accel_trigger_r:
                    vol_accel_hit = True
                    accel_sl = entry_price - accel_lock_r * sl_dist
                    if accel_sl < sl_price:
                        sl_price = accel_sl

            # 9. Stop Loss / Ratchet / Trail Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'DECAY_SL' if time_decay_tightened else 'SL'
                elif vol_accel_hit:
                    reason = 'VOL_ACCEL_STOP'
                elif runner_trailed:
                    reason = 'SWING_TRAIL'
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

            # 10. TP1 Hit (+2.0R)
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

            # 11. TP2 Runner Hit (+3.5R)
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
                vol_accel_hit = False
                highest_favorable_r = 0.0

    if in_pos:
        exit_price = closes[-1]
        pnl = (entry_price - exit_price) * curr_size
        trade_pnl += pnl
        equity += trade_pnl
        trades.append({
            'pnl': trade_pnl, 'reason': 'END_DATA', 'holding_mins': timestamps_min[-1] - entry_min, 'mfe_r': highest_favorable_r
        })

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

def run_sprint24_suite():
    data = load_1year_dataset()
    df_raw = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv')
    slope_15m_dict, slope_15m_keys = calculate_15m_vwap_slope(df_raw)
    bb_15m_dict, bb_15m_keys = calculate_15m_bb_pct_b(df_raw, period=20, num_std=2.0)
    dt_15m_arr = df_raw['datetime'].astype('datetime64[ns, UTC]').dt.floor('15min').values

    experiments = [
        # (use_bb, thresh, min_hold, lev, name)
        (False, 0.95, 30, 3.0, "PR-144 Champion Baseline (Calmar 12.73, Vol Accel + VWAP Slope)"),
        (True, 0.95, 30, 3.0, "15m BB %b Upper Exit (> 0.95, min 30m hold) [Target Directive]"),
        (True, 1.00, 30, 3.0, "15m BB %b Upper Exit (> 1.00 Upper Band Break, min 30m hold)"),
        (True, 1.05, 30, 3.0, "15m BB %b Upper Exit (> 1.05 Volatility Squeeze Spike, min 30m hold)"),
        (True, 0.90, 30, 3.0, "15m BB %b Upper Exit (> 0.90 Premature Squeeze Cut, min 30m hold)"),
        (True, 0.95, 15, 3.0, "15m BB %b Upper Exit (> 0.95, min 15m hold)"),
        (True, 0.95, 60, 3.0, "15m BB %b Upper Exit (> 0.95, min 60m hold)"),
        (True, 0.95, 30, 1.0, "15m BB %b Upper Exit (> 0.95, min 30m hold) [1.0x Spot Safe]"),
        (True, 0.95, 30, 2.0, "15m BB %b Upper Exit (> 0.95, min 30m hold) [2.0x Prop Conservative]"),
        (True, 0.95, 30, 5.0, "15m BB %b Upper Exit (> 0.95, min 30m hold) [5.0x Aggressive]")
    ]

    print("\n================================================================================")
    print("STARTING SPRINT 24: 15M BOLLINGER BAND %b UPPER EXIT AUDIT (524,161 1m BARS)")
    print("================================================================================")

    results = []
    for use_bb, thr, mhold, lev, name in experiments:
        cfg = {
            'use_bb_upper_exit': use_bb,
            'bb_pct_b_thresh': thr,
            'min_holding_before_bb_exit': mhold,
            'use_vwap_slope_exit': True,
            'slope_exit_thresh': 0.010,
            'min_holding_before_slope_exit': 15,
            'use_vol_accel_lock': True,
            'accel_trigger_r': 3.25,
            'accel_lock_r': 2.50,
            'early_ratchet_trigger_r': 1.5,
            'early_ratchet_lock_r': 0.75,
            'time_decay_thresh_m': 120,
            'time_decay_tight_r': 0.80,
            'stag_minutes': 180,
            'be_val': 1.0, 'be_offset': 0.05,
            'tp1_r': 2.0, 'tp2_r': 3.5,
            'use_dynamic_atr': True,
            'cooldown_mins': 90,
            'trail_mode': 'asym_swing_trail',
            'swing_lookback': 60,
            'swing_buffer_r': 0.15,
            'leverage': lev, 'risk_pct': 0.035
        }
        res = run_sprint24_bb_exit_sim(data, cfg, slope_15m_dict, slope_15m_keys, bb_15m_dict, bb_15m_keys, dt_15m_arr)
        res['name'] = name
        res['cfg'] = cfg
        results.append(res)
        print(f"| {name:<72} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Exits: {res['reasons']}")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_BB_UPPER_EXIT_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint24_results': results
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 24 BB Upper Exit Results saved to {out_path}.")

if __name__ == '__main__':
    run_sprint24_suite()
