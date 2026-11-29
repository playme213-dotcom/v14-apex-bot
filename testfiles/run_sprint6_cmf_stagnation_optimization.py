import pandas as pd
import numpy as np
import bisect
import time
import json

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

def calculate_ema_arr(series, span):
    return series.ewm(span=span, adjust=False).mean().values

def calculate_atr_arr(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(period).mean().values

def calculate_adx_arr(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()
    up = high - high.shift(1)
    down = low.shift(1) - low
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    plus_di = 100 * (pd.Series(plus_dm, index=high.index).rolling(period).mean() / (atr + 1e-9))
    minus_di = 100 * (pd.Series(minus_dm, index=high.index).rolling(period).mean() / (atr + 1e-9))
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
    return dx.rolling(period).mean().values

def calculate_cmf(high, low, close, volume, period=20):
    mf_multiplier = ((close - low) - (high - close)) / (high - low + 1e-9)
    mf_volume = mf_multiplier * volume
    cmf = mf_volume.rolling(period).sum() / (volume.rolling(period).sum() + 1e-9)
    return cmf.values

def calculate_stochastic(high, low, close, k_period=9, d_period=3):
    lowest_low = low.rolling(k_period).min()
    highest_high = high.rolling(k_period).max()
    stoch_k = 100 * ((close - lowest_low) / (highest_high - lowest_low + 1e-9))
    stoch_d = stoch_k.rolling(d_period).mean()
    return stoch_k.values, stoch_d.values

def load_data_and_prepare():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print("[INIT] Loading 264,926 1m candles for Sprint 6 Exit Architecture...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1D
    df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
    df_1d['ema20'] = calculate_ema_arr(df_1d['close'], 20)
    df_1d['ema50'] = calculate_ema_arr(df_1d['close'], 50)
    df_1d['ema20_slope'] = pd.Series(df_1d['ema20']).diff().values

    # 4H
    df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
    df_4h['ema20'] = calculate_ema_arr(df_4h['close'], 20)
    df_4h['ema50'] = calculate_ema_arr(df_4h['close'], 50)
    df_4h['ema20_slope'] = pd.Series(df_4h['ema20']).diff().values

    # 1H
    df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
    df_1h['ema20'] = calculate_ema_arr(df_1h['close'], 20)
    df_1h['ema50'] = calculate_ema_arr(df_1h['close'], 50)
    df_1h['atr'] = calculate_atr_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
    df_1h['adx'] = calculate_adx_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
    delta = df_1h['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h['rsi'] = (100 - (100 / (1 + rs))).values

    # 15m (CMF)
    df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_15m['cmf'] = calculate_cmf(df_15m['high'], df_15m['low'], df_15m['close'], df_15m['volume'], 20)

    # 5m (Stoch 9,3)
    df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_5m['stoch_k'], df_5m['stoch_d'] = calculate_stochastic(df_5m['high'], df_5m['low'], df_5m['close'], 9, 3)

    # 1m Rolling VWAP 24h & Vol MA
    df['vol_ma20'] = df['volume'].rolling(20).mean().values
    rolling_tp_vol = ((df['high'] + df['low'] + df['close']) / 3.0 * df['volume']).rolling(1440).sum()
    rolling_vol = df['volume'].rolling(1440).sum()
    df['vwap_24h'] = (rolling_tp_vol / (rolling_vol + 1e-9)).values

    d1_dict = df_1d.set_index('datetime').to_dict('index')
    h4_dict = df_4h.set_index('datetime').to_dict('index')
    h1_dict = df_1h.set_index('datetime').to_dict('index')
    m15_dict = df_15m.set_index('datetime').to_dict('index')
    m5_dict = df_5m.set_index('datetime').to_dict('index')

    d1_keys = sorted(list(d1_dict.keys()))
    h4_keys = sorted(list(h4_dict.keys()))
    h1_keys = sorted(list(h1_dict.keys()))
    m15_keys = sorted(list(m15_dict.keys()))
    m5_keys = sorted(list(m5_dict.keys()))

    dt_1d_arr = df['dt_1d'].values
    dt_4h_arr = df['dt_4h'].values
    dt_1h_arr = df['dt_1h'].values
    dt_15m_arr = df['dt_15m'].values
    dt_5m_arr = df['dt_5m'].values

    timestamps_min = ((df['datetime'] - df['datetime'].iloc[0]) / np.timedelta64(1, 'm')).astype(np.int64).values

    print(f"[INIT] Multi-timeframe tables assembled in {time.time()-t0:.2f}s.")
    return {
        'n': len(df),
        'timestamps_min': timestamps_min,
        'opens': df['open'].values,
        'highs': df['high'].values,
        'lows': df['low'].values,
        'closes': df['close'].values,
        'volumes': df['volume'].values,
        'vol_mas': df['vol_ma20'].values,
        'vwaps_24h': df['vwap_24h'].values,
        'd1_dict': d1_dict, 'h4_dict': h4_dict, 'h1_dict': h1_dict,
        'm15_dict': m15_dict, 'm5_dict': m5_dict,
        'd1_keys': d1_keys, 'h4_keys': h4_keys, 'h1_keys': h1_keys,
        'm15_keys': m15_keys, 'm5_keys': m5_keys,
        'dt_1d_arr': dt_1d_arr, 'dt_4h_arr': dt_4h_arr, 'dt_1h_arr': dt_1h_arr,
        'dt_15m_arr': dt_15m_arr, 'dt_5m_arr': dt_5m_arr
    }

def run_sprint6_sim(data, config):
    use_cmf = config.get('use_cmf', True)
    cmf_max = config.get('cmf_max', 0.05)
    stag_minutes = config.get('stag_minutes', 180) # 120m, 150m, 180m
    
    # Dynamic ATR Partial TP1
    use_dynamic_atr = config.get('use_dynamic_atr', True)
    atr_hi = config.get('atr_hi', 0.8)
    atr_lo = config.get('atr_lo', 0.5)
    p_hi = config.get('p_hi', 0.20)
    p_mid = config.get('p_mid', 0.40)
    p_lo = config.get('p_lo', 0.60)
    static_tp1_p = config.get('static_tp1_p', 0.40)

    be_val = 1.0
    be_offset = 0.05
    tp1_r = 2.0
    tp2_r = 3.5
    trail_trigger_r = 2.5
    trail_lock_r = 1.0
    cooldown_mins = 90
    leverage = config.get('leverage', 1.0)
    risk_pct = config.get('risk_pct', 0.015)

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
    m15_dict = data['m15_dict']
    m5_dict = data['m5_dict']
    d1_keys = data['d1_keys']
    h4_keys = data['h4_keys']
    h1_keys = data['h1_keys']
    m15_keys = data['m15_keys']
    m5_keys = data['m5_keys']
    dt_1d_arr = data['dt_1d_arr']
    dt_4h_arr = data['dt_4h_arr']
    dt_1h_arr = data['dt_1h_arr']
    dt_15m_arr = data['dt_15m_arr']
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
                trades.append({
                    'pnl': trade_pnl,
                    'reason': 'TIME_EXIT',
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 2. Breakeven Gate
            if not be_active:
                if cur_l <= entry_price - be_val * sl_dist:
                    be_active = True
                    sl_price = entry_price - be_offset * sl_dist

            # 3. Runner Trailing Lock
            if tp1_hit and not runner_trailed:
                if cur_l <= entry_price - trail_trigger_r * sl_dist:
                    runner_trailed = True
                    new_sl = entry_price - trail_lock_r * sl_dist
                    if new_sl < sl_price:
                        sl_price = new_sl

            # 4. Stop Loss / Trailing Stop Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'SL'
                elif runner_trailed:
                    reason = 'TRAIL_PROFIT'
                else:
                    reason = 'BE_STOP'

                trades.append({
                    'pnl': trade_pnl,
                    'reason': reason,
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # 5. TP1 Hit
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

            # 6. TP2 Runner Hit
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    pnl = (entry_price - tp2_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl,
                        'reason': 'TP2_RUNNER',
                        'bars': t - entry_bar,
                        'highest_r': highest_favorable_r
                    })
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

        if not in_pos:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            # Macro Gating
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

            # Rolling 24h VWAP
            cur_vwap = vwaps_24h[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001:
                continue

            # 15m CMF Filter
            if use_cmf:
                cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
                if idx_15m >= 0:
                    b_15m = m15_dict[m15_keys[idx_15m]]
                    if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > cmf_max:
                        continue

            # 5m Fast Stoch (9,3) K <= D
            cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
            idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
            if idx_5m >= 0:
                b_5m = m5_dict[m5_keys[idx_5m]]
                if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']:
                    continue

            # Micro Execution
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

def run_sprint6_suite():
    data = load_data_and_prepare()
    print("\n" + "="*80)
    print("STARTING SPRINT 6: CMF EXHAUSTION + DYNAMIC ATR PARTIALS + STAGNATION CUTS (120m vs 150m vs 180m)")
    print("="*80)

    results_sprint6 = []

    # Test Stagnation Cuts: 90m, 120m, 150m, 180m, 210m, 240m
    # Under both CMF active (<= 0.05) and CMF inactive
    # Under Dynamic ATR scaling vs Static 40/60
    stag_cuts = [90, 120, 150, 180, 210, 240]
    cmf_options = [
        (True, 0.05, "CMF <= 0.05 (Approved Institutional Guard)"),
        (True, 0.02, "CMF <= 0.02 (Strict Inflow Cap)"),
        (False, 0.0, "Without CMF (Baseline Model)")
    ]

    for use_cmf, cmf_max, cmf_lbl in cmf_options:
        print(f"\n>>> Evaluating {cmf_lbl}...")
        for stag in stag_cuts:
            # Dynamic ATR scaling
            cfg_dyn = {
                'use_cmf': use_cmf, 'cmf_max': cmf_max,
                'stag_minutes': stag, 'use_dynamic_atr': True,
                'leverage': 1.0, 'risk_pct': 0.015
            }
            res_dyn = run_sprint6_sim(data, cfg_dyn)
            res_dyn['name'] = f"{cmf_lbl} | Stag {stag}m (Dynamic ATR 20/40/60)"
            res_dyn['stag_minutes'] = stag
            res_dyn['use_cmf'] = use_cmf
            res_dyn['cmf_max'] = cmf_max
            res_dyn['scaling'] = 'dynamic_atr'
            res_dyn['cfg'] = cfg_dyn
            results_sprint6.append(res_dyn)
            print(f"| {res_dyn['name']:<58} | Trades: {res_dyn['trades']:3d} | Net: +${res_dyn['net_pnl']:8.2f} (+{res_dyn['return_pct']:5.2f}%) | PF: {res_dyn['pf']:5.3f} | WR: {res_dyn['win_rate']:5.2f}% | MaxDD: {res_dyn['max_dd']:5.2f}% | Calmar: {res_dyn['calmar']:5.2f} |")

    # Sort champions
    results_sprint6.sort(key=lambda x: (x['calmar'], x['net_pnl']), reverse=True)

    print("\n" + "="*80)
    print("SPRINT 6 TOP 5 GLOBAL CHAMPIONS (1x Spot):")
    print("="*80)
    for i, r in enumerate(results_sprint6[:5], 1):
        print(f"#{i} {r['name']:<60} | Trades: {r['trades']:3d} | Net: +${r['net_pnl']:8.2f} (+{r['return_pct']:5.2f}%) | PF: {r['pf']:5.3f} | WR: {r['win_rate']:5.2f}% | MaxDD: {r['max_dd']:5.2f}% | Calmar: {r['calmar']:5.2f}")

    # Leverage scaling on the #1 Sprint 6 champion across 1x-5x tiers
    champ = results_sprint6[0]
    champ_cfg = champ['cfg']
    print(f"\n[LEVERAGE SCALING] Testing #1 Champion ({champ['name']}) across 1x-5x:")
    champ_scaling = {}
    for lev, risk, lbl in [(1.0, 0.015, "1.0x Spot (Safe)"), (2.0, 0.025, "2.0x Conservative"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (4.0, 0.045, "4.0x Aggressive"), (5.0, 0.050, "5.0x Max Strike")]:
        c = dict(champ_cfg)
        c['leverage'] = lev
        c['risk_pct'] = risk
        res = run_sprint6_sim(data, c)
        champ_scaling[f"{int(lev)}x"] = {
            'tier': lbl, 'leverage': lev, 'risk_pct': risk, 'metrics': res
        }
        print(f"| {lbl:<22} | Trades: {res['trades']:3d} | Net: +${res['net_pnl']:9.2f} (+{res['return_pct']:6.1f}%) | PF: {res['pf']:5.3f} | WR: {res['win_rate']:5.2f}% | MaxDD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} |")

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT6_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(convert_types({
            'sprint6_results': results_sprint6,
            'top_champion': champ,
            'champion_scaling': champ_scaling
        }), f, indent=2)
    print(f"\n[COMPLETE] Sprint 6 audit saved to {out_path}.")

if __name__ == '__main__':
    run_sprint6_suite()
