import pandas as pd
import numpy as np
import bisect
import time
import json
import os
from run_annual_exit_suite import load_1year_dataset, convert_types

def run_sprint20_atr_trail_sim(data, config, df_5m_dict, df_5m_keys, dt_5m_arr):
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

    trail_mode = config.get('trail_mode', 'asym_swing_trail') # 'asym_swing_trail', 'atr_trail_post_25r', 'static_runner_lock'
    swing_lookback = config.get('swing_lookback', 60)
    swing_buffer_r = config.get('swing_buffer_r', 0.15)
    atr_mult = config.get('atr_mult', 2.0)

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
    atr_trail_active = False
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

            # 4. Accelerated Profit-Protection Ratchet (+1.5R -> lock +0.75R)
            if not early_ratchet_hit:
                if cur_l <= entry_price - early_ratchet_trigger_r * sl_dist:
                    early_ratchet_hit = True
                    new_sl = entry_price - early_ratchet_lock_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

            # 5. Post-TP1 Trailing Architecture (+2.0R TP1 Hit)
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
                elif trail_mode == 'atr_trail_post_25r':
                    # First use 60-bar swing trail after TP1 (+2.0R)
                    recent_high = np.max(highs[max(entry_bar, t - swing_lookback):t+1])
                    swing_sl = recent_high + swing_buffer_r * sl_dist
                    if swing_sl < sl_price:
                        sl_price = swing_sl
                        runner_trailed = True

                    # When excursion hits +2.5R, activate tight 5m ATR Trailing Stop
                    if curr_fav_r >= 2.5:
                        atr_trail_active = True
                    if atr_trail_active:
                        cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
                        idx_5m = bisect.bisect_left(df_5m_keys, cur_5m_bucket) - 1
                        if idx_5m >= 0:
                            m5_atr = df_5m_dict[df_5m_keys[idx_5m]]
                            # For short trade: trail at Low + Multiplier * 5m ATR
                            atr_sl = cur_l + (atr_mult * m5_atr)
                            if atr_sl < sl_price:
                                sl_price = atr_sl

            # 6. Stop Loss / Ratchet / Trail Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'DECAY_SL' if time_decay_tightened else 'SL'
                elif atr_trail_active:
                    reason = 'ATR_TRAIL_POST_25R'
                elif runner_trailed:
                    reason = 'SWING_TRAIL' if 'swing' in trail_mode or 'atr' in trail_mode else 'TRAIL_PROFIT'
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
                atr_trail_active = False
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

def run_sprint20_suite():
    data = load_1year_dataset()
    df_raw = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv')
    df_raw['datetime'] = pd.to_datetime(df_raw['timestamp'], utc=True)
    df_raw = df_raw.sort_values('datetime').reset_index(drop=True)

    # 5m resample
    df_5m = df_raw.set_index('datetime').resample('5min').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'
    }).dropna().reset_index()

    # Calculate 5m ATR(14)
    df_5m['tr'] = np.maximum(
        df_5m['high'] - df_5m['low'],
        np.maximum(abs(df_5m['high'] - df_5m['close'].shift(1)), abs(df_5m['low'] - df_5m['close'].shift(1)))
    )
    df_5m['atr'] = df_5m['tr'].rolling(14).mean().bfill()
    df_5m_dict = dict(zip(df_5m['datetime'], df_5m['atr']))
    df_5m_keys = sorted(list(df_5m['datetime']))
    dt_5m_arr = df_raw['datetime'].dt.floor('5min').values

    atr_experiments = [
        # (trail_mode, swing_lb, swing_buf, atr_mult, name)
        ('static_runner_lock', 0, 0, 0, 'Benchmark Baseline (Static Lock +1.0R at +2.5R)'),
        ('asym_swing_trail', 60, 0.15, 0, 'Sprint 13 Champion (60-bar Swing Trail Only)'),
        ('atr_trail_post_25r', 60, 0.15, 1.5, '5m ATR (1.5x) Trailing Post-+2.5R Excursion'),
        ('atr_trail_post_25r', 60, 0.15, 2.0, '5m ATR (2.0x) Trailing Post-+2.5R Excursion [Target Directive]'),
        ('atr_trail_post_25r', 60, 0.15, 2.5, '5m ATR (2.5x) Trailing Post-+2.5R Excursion'),
        ('atr_trail_post_25r', 60, 0.15, 3.0, '5m ATR (3.0x) Trailing Post-+2.5R Excursion [Loose]')
    ]

    print("\n================================================================================")
    print("STARTING SPRINT 20: 5M ATR TRAILING STOP POST-+2.5R AUDIT (524,161 1m BARS)")
    print("================================================================================")

    results = []
    for mode, lb, buf, amult, name in atr_experiments:
        cfg = {
            'trail_mode': mode,
            'swing_lookback': lb,
            'swing_buffer_r': buf,
            'atr_mult': amult,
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
        res = run_sprint20_atr_trail_sim(data, cfg, df_5m_dict, df_5m_keys, dt_5m_arr)
        res['name'] = name
        res['cfg'] = cfg
        results.append(res)
        print(f"| {name:<65} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} | Exits: {res['reasons']}")

    # Leverage scaling on best ATR variant (2.0x ATR)
    best_atr = next(r for r in results if '2.0x' in r['name'])
    print(f"\n[LEVERAGE SCALING] 5m ATR (2.0x) Post-+2.5R Directive across 1x-5x:")
    atr_scaling = {}
    for lev, risk, lbl in [(1.0, 0.015, "1.0x Spot (Safe)"), (2.0, 0.025, "2.0x Conservative"), (2.5, 0.030, "2.5x Prop Conservative"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (4.0, 0.045, "4.0x Aggressive"), (5.0, 0.050, "5.0x Max Strike")]:
        c = dict(best_atr['cfg'])
        c['leverage'] = lev
        c['risk_pct'] = risk
        res = run_sprint20_atr_trail_sim(data, c, df_5m_dict, df_5m_keys, dt_5m_arr)
        atr_scaling[f"{lev}x"] = {'tier': lbl, 'leverage': lev, 'risk_pct': risk, 'metrics': res}
        print(f"| {lbl:<24} | Trades: {res['trades']:3d} | Net: +${res['net_pnl']:10.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ATR_TRAIL_POST_25R_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint20_results': results,
            'atr_scaling': atr_scaling
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 20 ATR Trailing Results saved to {out_path}.")

if __name__ == '__main__':
    run_sprint20_suite()
