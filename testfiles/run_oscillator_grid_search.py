import pandas as pd
import numpy as np
import bisect
import json
import time

def run_oscillator_grid_search():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print(f"[INIT] Loading 6-Month 1m Dataset: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    print("[PRE-COMPUTE] Building closed Higher Timeframe reference frames...")

    # 1D Table
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

    # 4H Table
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

    # 1H Table
    df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
    df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
    df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

    # 1H RSI
    delta = df_1h_all['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h_all['rsi'] = 100 - (100 / (1 + rs))

    # 1H ADX
    tr1 = df_1h_all['high'] - df_1h_all['low']
    tr2 = (df_1h_all['high'] - df_1h_all['close'].shift(1)).abs()
    tr3 = (df_1h_all['low'] - df_1h_all['close'].shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr14 = tr.rolling(14).mean()
    up_move = df_1h_all['high'] - df_1h_all['high'].shift(1)
    down_move = df_1h_all['low'].shift(1) - df_1h_all['low']
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100 * (pd.Series(plus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
    minus_di = 100 * (pd.Series(minus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
    df_1h_all['adx'] = dx.rolling(14).mean()

    # 15m Table
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    # 5m Table
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()

    # Precalculate Stochastics and MACD on 15m and 5m
    for tf_name, tf_df in [('15m', df_15m_all), ('5m', df_5m_all)]:
        for k_period, d_period in [(14, 3), (21, 5), (9, 3)]:
            low_k = tf_df['low'].rolling(k_period).min()
            high_k = tf_df['high'].rolling(k_period).max()
            stoch_k = 100 * ((tf_df['close'] - low_k) / (high_k - low_k + 1e-9))
            stoch_d = stoch_k.rolling(d_period).mean()
            tf_df[f'stoch_k_{k_period}_{d_period}'] = stoch_k
            tf_df[f'stoch_d_{k_period}_{d_period}'] = stoch_d

        # MACD (12, 26, 9)
        ema12 = tf_df['close'].ewm(span=12, adjust=False).mean()
        ema26 = tf_df['close'].ewm(span=26, adjust=False).mean()
        macd_line = ema12 - ema26
        signal_line = macd_line.ewm(span=9, adjust=False).mean()
        hist = macd_line - signal_line
        hist_slope = hist - hist.shift(1)
        tf_df['macd_line'] = macd_line
        tf_df['macd_signal'] = signal_line
        tf_df['macd_hist'] = hist
        tf_df['macd_hist_slope'] = hist_slope

    # 1m Rolling Volume
    df['vol_ma20'] = df['volume'].rolling(20).mean()

    d1_dict = df_1d_all.to_dict('index')
    h4_dict = df_4h_all.to_dict('index')
    h1_dict = df_1h_all.to_dict('index')
    m15_dict = df_15m_all.to_dict('index')
    m5_dict = df_5m_all.to_dict('index')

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

    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
    datetimes = df['datetime'].values
    n = len(df)

    def evaluate_strategy(
        adx_thresh=22,
        stoch_tf=None,          # None, '5m', '15m'
        stoch_params=(14, 3),   # (14, 3), (21, 5), (9, 3)
        stoch_rule=None,        # None, 'k_below_d', 'k_gt_50', 'k_below_d_and_gt_50', 'k_lt_80', 'k_gt_60', 'k_slope_neg'
        macd_tf=None,           # None, '5m', '15m'
        macd_rule=None          # None, 'hist_slope_neg', 'hist_neg', 'hist_slope_neg_or_hist_neg', 'hist_slope_neg_and_hist_neg'
    ):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_time = None
        cooldown_minutes = 90

        be_threshold_r = 1.0
        tp1_r = 1.8
        tp2_r = 3.5

        k_col = f'stoch_k_{stoch_params[0]}_{stoch_params[1]}' if stoch_tf else None
        d_col = f'stoch_d_{stoch_params[0]}_{stoch_params[1]}' if stoch_tf else None

        for t in range(15000, n):
            cur_dt = datetimes[t]
            cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

            # 1. Manage Active Trade
            if position is not None:
                # Dynamic Breakeven at +1.0R
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry']

                # Dynamic Profit Lock: Trail runner to +1.0R once +2.5R reached
                if position['tp1_hit'] and not position['runner_trailed']:
                    if cur_l <= position['entry'] - 2.5 * position['sl_dist']:
                        position['runner_trailed'] = True
                        position['sl'] = position['entry'] - 1.0 * position['sl_dist']

                # Stop Loss
                if cur_h >= position['sl']:
                    exit_price = max(position['sl'], cur_o)
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                    position['status'] = 'CLOSED'
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

                # TP1: +1.8R
                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    close_size = position['init_size'] * 0.5
                    pnl = (position['entry'] - position['tp1']) * close_size
                    position['pnl'] += pnl
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry']

                # TP2: +3.5R
                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = position['tp2']
                    position['reason'] = 'TP2_RUNNER'
                    position['status'] = 'CLOSED'
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

            # 2. Entry Rules
            if position is None:
                if last_exit_time is not None:
                    if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_minutes:
                        continue

                # Daily Macro Gate
                cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
                idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
                if idx_1d < 0: continue
                b_1d = d1_dict[d1_keys[idx_1d]]
                if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
                    continue

                # 4H Momentum Slope Gate
                cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
                idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
                if idx_4h < 0: continue
                b_4h = h4_dict[h4_keys[idx_4h]]
                if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > 0:
                    continue

                # 1H Structure & Trend Gate
                cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
                idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
                if idx_1h < 0: continue
                b_1h = h1_dict[h1_keys[idx_1h]]
                if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']:
                    continue
                if adx_thresh is not None:
                    if np.isnan(b_1h['adx']) or b_1h['adx'] < adx_thresh:
                        continue
                if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < 36:
                    continue

                # Stochastic Filter
                if stoch_tf is not None and stoch_rule is not None:
                    if stoch_tf == '5m':
                        cur_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
                        idx_tf = bisect.bisect_left(m5_keys, cur_bucket) - 1
                        if idx_tf < 0: continue
                        b_stoch = m5_dict[m5_keys[idx_tf]]
                    else: # 15m
                        cur_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                        idx_tf = bisect.bisect_left(m15_keys, cur_bucket) - 1
                        if idx_tf < 0: continue
                        b_stoch = m15_dict[m15_keys[idx_tf]]

                    k_val = b_stoch[k_col]
                    d_val = b_stoch[d_col]
                    if np.isnan(k_val) or np.isnan(d_val):
                        continue

                    if stoch_rule == 'k_below_d':
                        if not (k_val <= d_val): continue
                    elif stoch_rule == 'k_gt_50': # Not oversold short filter
                        if not (k_val >= 50): continue
                    elif stoch_rule == 'k_gt_60': # Overbought threshold
                        if not (k_val >= 60): continue
                    elif stoch_rule == 'k_below_d_and_gt_50':
                        if not (k_val <= d_val and k_val >= 50): continue
                    elif stoch_rule == 'k_lt_80': # Avoid extreme overbought blowout
                        if not (k_val <= 80): continue
                    elif stoch_rule == 'k_overbought_turning': # k >= 70 or k <= d
                        if not (k_val >= 70 or k_val <= d_val): continue

                # MACD Filter
                if macd_tf is not None and macd_rule is not None:
                    if macd_tf == '5m':
                        cur_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
                        idx_tf = bisect.bisect_left(m5_keys, cur_bucket) - 1
                        if idx_tf < 0: continue
                        b_macd = m5_dict[m5_keys[idx_tf]]
                    else: # 15m
                        cur_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                        idx_tf = bisect.bisect_left(m15_keys, cur_bucket) - 1
                        if idx_tf < 0: continue
                        b_macd = m15_dict[m15_keys[idx_tf]]

                    m_slope = b_macd['macd_hist_slope']
                    m_hist = b_macd['macd_hist']
                    if np.isnan(m_slope) or np.isnan(m_hist):
                        continue

                    if macd_rule == 'hist_slope_neg':
                        if not (m_slope <= 0): continue
                    elif macd_rule == 'hist_neg':
                        if not (m_hist <= 0): continue
                    elif macd_rule == 'hist_slope_neg_or_hist_neg':
                        if not (m_slope <= 0 or m_hist <= 0): continue
                    elif macd_rule == 'hist_slope_neg_and_hist_neg':
                        if not (m_slope <= 0 and m_hist <= 0): continue

                # 1m Liquidity Sweep at Swing High
                lookback_high = np.max(highs[max(0, t-60):t])
                atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
                if cur_h < lookback_high * 0.995:
                    continue

                vol_ma = vol_mas[t]
                if not np.isnan(vol_ma) and cur_v < 0.85 * vol_ma:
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

                    risk_dollars = equity * 0.015
                    position_size = risk_dollars / sl_dist
                    position = {
                        'trade_id': len(trades) + 1,
                        'entry_time': str(cur_dt),
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'tp1': round(entry_price - tp1_r * sl_dist, 2),
                        'tp2': round(entry_price - tp2_r * sl_dist, 2),
                        'init_size': position_size,
                        'curr_size': position_size,
                        'init_risk_dollars': risk_dollars,
                        'tp1_hit': False,
                        'be_active': False,
                        'runner_trailed': False,
                        'pnl': 0.0,
                        'status': 'OPEN'
                    }

        # Metrics calculation
        res_df = pd.DataFrame(trades)
        if len(res_df) == 0:
            return {
                'trades': 0, 'win_rate': 0, 'net_pnl': 0, 'pf': 0, 'max_dd': 0, 'return_pct': 0, 'ending_capital': starting_balance
            }
        wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
        losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
        pf = round(float(wins / losses), 3) if losses > 0 else 999.0
        net = round(float(res_df['pnl'].sum()), 2)
        win_count = len(res_df[res_df['pnl'] > 0])
        win_rate = round(float(win_count / len(res_df) * 100), 2)
        
        eq_curve = [starting_balance]
        for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        peak = s_eq.cummax()
        dd = (s_eq - peak) / peak * 100
        max_dd = round(float(dd.min()), 2)

        return {
            'trades': len(trades),
            'win_rate': win_rate,
            'net_pnl': net,
            'pf': pf,
            'max_dd': max_dd,
            'final_equity': round(float(equity), 2),
            'return_pct': round(float((equity - starting_balance) / starting_balance * 100), 2)
        }

    # Now define the sweep grid
    adx_values = [None, 18, 20, 22, 25]
    stoch_tfs = [None, '5m', '15m']
    stoch_param_sets = [(14, 3), (21, 5), (9, 3)]
    stoch_rules = [None, 'k_below_d', 'k_gt_50', 'k_below_d_and_gt_50', 'k_lt_80']
    macd_tfs = [None, '5m', '15m']
    macd_rules = [None, 'hist_slope_neg', 'hist_neg', 'hist_slope_neg_or_hist_neg']

    experiments = []

    # 1. Baseline
    print("Running baseline...")
    base_res = evaluate_strategy(adx_thresh=22, stoch_tf=None, stoch_rule=None, macd_tf=None, macd_rule=None)
    base_res['name'] = 'BASELINE (ADX 22, No Osc)'
    base_res['config'] = {'adx': 22, 'stoch': None, 'macd': None}
    experiments.append(base_res)
    print("Baseline:", base_res)

    # 2. ADX exploration alone
    print("Exploring 1H ADX thresholds...")
    for adx in [None, 16, 18, 20, 22, 24, 26, 28, 30]:
        res = evaluate_strategy(adx_thresh=adx, stoch_tf=None, stoch_rule=None, macd_tf=None, macd_rule=None)
        res['name'] = f'ADX_FILTER_{adx}'
        res['config'] = {'adx': adx, 'stoch': None, 'macd': None}
        experiments.append(res)

    # 3. Stochastic exploration alone (ADX=22 fixed)
    print("Exploring Stochastic settings on 5m and 15m...")
    for stf in ['5m', '15m']:
        for sparams in [(14, 3), (21, 5), (9, 3)]:
            for srule in ['k_below_d', 'k_gt_50', 'k_below_d_and_gt_50', 'k_lt_80', 'k_gt_60']:
                res = evaluate_strategy(adx_thresh=22, stoch_tf=stf, stoch_params=sparams, stoch_rule=srule, macd_tf=None, macd_rule=None)
                res['name'] = f'STOCH_{stf}_{sparams[0]}_{sparams[1]}_{srule}'
                res['config'] = {'adx': 22, 'stoch_tf': stf, 'stoch_params': sparams, 'stoch_rule': srule, 'macd': None}
                experiments.append(res)

    # 4. MACD exploration alone (ADX=22 fixed)
    print("Exploring MACD histogram momentum on 5m and 15m...")
    for mtf in ['5m', '15m']:
        for mrule in ['hist_slope_neg', 'hist_neg', 'hist_slope_neg_or_hist_neg', 'hist_slope_neg_and_hist_neg']:
            res = evaluate_strategy(adx_thresh=22, stoch_tf=None, stoch_rule=None, macd_tf=mtf, macd_rule=mrule)
            res['name'] = f'MACD_{mtf}_{mrule}'
            res['config'] = {'adx': 22, 'stoch': None, 'macd_tf': mtf, 'macd_rule': mrule}
            experiments.append(res)

    # 5. Combined Best-of-Breed Grid (Multi-TF Momentum + Stoch + ADX)
    print("Exploring Combined Combinations...")
    # Select promising combinations
    for adx in [18, 20, 22, 25]:
        for stf in ['5m', '15m']:
            for sparams in [(14, 3), (21, 5), (9, 3)]:
                for srule in ['k_below_d', 'k_gt_50', 'k_below_d_and_gt_50']:
                    for mtf in ['5m', '15m']:
                        for mrule in ['hist_slope_neg', 'hist_neg']:
                            res = evaluate_strategy(adx_thresh=adx, stoch_tf=stf, stoch_params=sparams, stoch_rule=srule, macd_tf=mtf, macd_rule=mrule)
                            res['name'] = f'COMBO_ADX{adx}_{stf}_{sparams[0]}_{sparams[1]}_{srule}_{mtf}_{mrule}'
                            res['config'] = {
                                'adx': adx,
                                'stoch_tf': stf,
                                'stoch_params': sparams,
                                'stoch_rule': srule,
                                'macd_tf': mtf,
                                'macd_rule': mrule
                            }
                            experiments.append(res)

    print(f"Total experiments evaluated: {len(experiments)}")

    # Sort experiments by net_pnl, profit factor, max_dd
    experiments.sort(key=lambda x: (x['net_pnl'], x['pf']), reverse=True)

    top_20_pnl = experiments[:20]
    print("\n=== TOP 10 BY NET PNL ===")
    for i, exp in enumerate(experiments[:10]):
        print(f"{i+1}. {exp['name']} | Net PnL: ${exp['net_pnl']} | PF: {exp['pf']} | WinRate: {exp['win_rate']}% | Trades: {exp['trades']} | MaxDD: {exp['max_dd']}%")

    # Also sort by Profit Factor (for strategies with >= 70 trades)
    eligible_pf = [e for e in experiments if e['trades'] >= 70]
    eligible_pf.sort(key=lambda x: (x['pf'], x['net_pnl']), reverse=True)
    top_10_pf = eligible_pf[:10]
    print("\n=== TOP 10 BY PROFIT FACTOR (Trades >= 70) ===")
    for i, exp in enumerate(top_10_pf):
        print(f"{i+1}. {exp['name']} | Net PnL: ${exp['net_pnl']} | PF: {exp['pf']} | WinRate: {exp['win_rate']}% | Trades: {exp['trades']} | MaxDD: {exp['max_dd']}%")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OSCILLATOR_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump({
            'total_experiments': len(experiments),
            'baseline': base_res,
            'top_by_pnl': top_20_pnl,
            'top_by_pf': top_10_pf,
            'all_experiments': experiments
        }, f, indent=2)

    print(f"\nSaved complete results to {out_file}")

if __name__ == '__main__':
    t_start = time.time()
    run_oscillator_grid_search()
    t_end = time.time()
    print(f"Total run time: {t_end - t_start:.2f}s")
