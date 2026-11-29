import pandas as pd
import numpy as np
import bisect
import time
import json
import os
from run_annual_exit_suite import load_1year_dataset, convert_types

def calculate_15m_psar_series(df_15m, af_start=0.02, af_step=0.02, af_max=0.20):
    high = df_15m['high'].values
    low = df_15m['low'].values
    close = df_15m['close'].values
    n = len(df_15m)
    
    psar = np.zeros(n)
    trend = np.zeros(n)
    af = af_start
    ep = low[0]
    
    trend[0] = -1 if close[0] < close[min(1, n-1)] else 1
    psar[0] = high[0] if trend[0] == -1 else low[0]
    ep = low[0] if trend[0] == -1 else high[0]
    
    for i in range(1, n):
        prev_trend = trend[i-1]
        prev_psar = psar[i-1]
        
        if prev_trend == -1: # Downtrend
            cur_psar = prev_psar - af * (prev_psar - ep)
            cur_psar = max(cur_psar, high[i-1])
            if i >= 2:
                cur_psar = max(cur_psar, high[i-2])
                
            if high[i] > cur_psar:
                trend[i] = 1
                cur_psar = ep
                ep = high[i]
                af = af_start
            else:
                trend[i] = -1
                if low[i] < ep:
                    ep = low[i]
                    af = min(af + af_step, af_max)
        else: # Uptrend
            cur_psar = prev_psar + af * (ep - prev_psar)
            cur_psar = min(cur_psar, low[i-1])
            if i >= 2:
                cur_psar = min(cur_psar, low[i-2])
                
            if low[i] < cur_psar:
                trend[i] = -1
                cur_psar = ep
                ep = low[i]
                af = af_start
            else:
                trend[i] = 1
                if high[i] > ep:
                    ep = high[i]
                    af = min(af + af_step, af_max)
                    
        psar[i] = cur_psar
        
    return psar, trend

def run_sprint15_psar_sim(data, config, psar_15m_dict, psar_15m_keys, dt_15m_arr):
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

    trail_mode = config.get('trail_mode', 'asym_swing_trail') # 'static_runner_lock', 'asym_swing_trail', 'psar_trail'
    swing_lookback = config.get('swing_lookback', 60)
    swing_buffer_r = config.get('swing_buffer_r', 0.15)
    psar_key = config.get('psar_key', 'std')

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
                    'pnl': trade_pnl,
                    'reason': 'TIME_EXIT',
                    'holding_mins': mins_in,
                    'mfe_r': highest_favorable_r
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

            # 4. Accelerated Profit-Protection Ratchet (+1.5R -> lock +0.75R)
            if not early_ratchet_hit:
                if cur_l <= entry_price - early_ratchet_trigger_r * sl_dist:
                    early_ratchet_hit = True
                    new_sl = entry_price - early_ratchet_lock_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

            # 5. Post-TP1 Trailing Architecture: Static Lock vs Dynamic Swing Trail vs PSAR
            if tp1_hit:
                if trail_mode == 'static_runner_lock':
                    if not runner_trailed:
                        if cur_l <= entry_price - 2.5 * sl_dist:
                            runner_trailed = True
                            new_sl = entry_price - 1.0 * sl_dist
                            if new_sl < sl_price:
                                sl_price = new_sl
                elif trail_mode == 'asym_swing_trail':
                    recent_high = np.max(highs[max(entry_bar, t - swing_lookback):t+1])
                    swing_sl = recent_high + swing_buffer_r * sl_dist
                    if swing_sl < sl_price:
                        sl_price = swing_sl
                        runner_trailed = True
                elif trail_mode == 'psar_trail':
                    cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                    idx_15m = bisect.bisect_left(psar_15m_keys, cur_15m_bucket) - 1
                    if idx_15m >= 0:
                        psar_val = psar_15m_dict[psar_key][psar_15m_keys[idx_15m]]
                        # Ratchet downwards only
                        if psar_val < sl_price:
                            sl_price = psar_val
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
                    reason = 'PSAR_TRAIL' if trail_mode == 'psar_trail' else ('SWING_TRAIL' if trail_mode == 'asym_swing_trail' else 'TRAIL_PROFIT')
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

def run_sprint15_suite():
    data = load_1year_dataset()
    df_raw = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv')
    df_raw['datetime'] = pd.to_datetime(df_raw['timestamp'], utc=True)
    df_raw = df_raw.sort_values('datetime').reset_index(drop=True)

    # 15m resample
    df_15m = df_raw.set_index('datetime').resample('15min').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'
    }).dropna().reset_index()

    psar_cfgs = {
        'std': (0.02, 0.02, 0.20),
        'tight': (0.04, 0.04, 0.20),
        'loose': (0.01, 0.01, 0.10),
        'ultraloose': (0.005, 0.005, 0.05)
    }

    psar_15m_dict = {}
    for k, (af_s, af_step, af_m) in psar_cfgs.items():
        vals, _ = calculate_15m_psar_series(df_15m, af_s, af_step, af_m)
        psar_15m_dict[k] = dict(zip(df_15m['datetime'], vals))

    psar_15m_keys = sorted(list(df_15m['datetime']))
    dt_15m_arr = df_raw['datetime'].dt.floor('15min').values

    trail_experiments = [
        ('static_runner_lock', 0, 0, 'none', 'Benchmark Baseline (Static Lock +1.0R at +2.5R)'),
        ('asym_swing_trail', 60, 0.15, 'none', 'Sprint 13 Champion (60-bar Swing Trail)'),
        ('psar_trail', 0, 0, 'std', '15m PSAR Standard (0.02, 0.02, 0.20)'),
        ('psar_trail', 0, 0, 'tight', '15m PSAR Tight (0.04, 0.04, 0.20)'),
        ('psar_trail', 0, 0, 'loose', '15m PSAR Loose (0.01, 0.01, 0.10)'),
        ('psar_trail', 0, 0, 'ultraloose', '15m PSAR Ultra-Loose (0.005, 0.005, 0.05)')
    ]

    print("\n================================================================================")
    print("STARTING SPRINT 15: 15M PARABOLIC SAR RUNNER AUDIT (524,161 1m BARS)")
    print("================================================================================")

    results = []
    for mode, lb, buf, pkey, name in trail_experiments:
        cfg = {
            'trail_mode': mode,
            'swing_lookback': lb,
            'swing_buffer_r': buf,
            'psar_key': pkey,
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
        res = run_sprint15_psar_sim(data, cfg, psar_15m_dict, psar_15m_keys, dt_15m_arr)
        res['name'] = name
        res['cfg'] = cfg
        results.append(res)
        print(f"| {name:<46} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Exits: {res['reasons']}")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_PSAR_RUNNER_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint15_results': results
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 15 PSAR Results saved to {out_path}.")

if __name__ == '__main__':
    run_sprint15_suite()
