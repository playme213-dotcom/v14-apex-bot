import pandas as pd
import numpy as np
import json
import time

def run_fast_oscillator_sprint():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print(f"[INIT] Loading 6-Month 1m Dataset: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1D Table
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)

    # 4H Table
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_valid'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= 0)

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
    df_1h_all['h1_trend_valid'] = (df_1h_all['close'] <= df_1h_all['ema20']) & (df_1h_all['ema20'] <= df_1h_all['ema50']) & (df_1h_all['rsi'] >= 36)

    # 15m Table
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    # 5m Table
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()

    # Precalculate Stochastics and MACD and RSI on 15m and 5m
    for tf_name, tf_df in [('15m', df_15m_all), ('5m', df_5m_all)]:
        # RSI
        d = tf_df['close'].diff()
        g = (d.where(d > 0, 0)).rolling(14).mean()
        l = (-d.where(d < 0, 0)).rolling(14).mean()
        tf_df[f'rsi_14'] = 100 - (100 / (1 + (g / (l + 1e-9))))
        # RSI Slope / Turning down: rsi < rsi.shift(1)
        tf_df[f'rsi_slope'] = tf_df[f'rsi_14'] - tf_df[f'rsi_14'].shift(1)

        # Stoch pairs: (14, 3), (21, 5), (9, 3)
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

    # Shift all HTF tables by 1 period so they strictly represent PREVIOUS COMPLETED BARS (0 lookahead!)
    df_1d_shift = df_1d_all[['d1_valid']].shift(1)
    df_4h_shift = df_4h_all[['h4_valid']].shift(1)
    df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    df_15m_shift = df_15m_all.shift(1)
    df_5m_shift = df_5m_all.shift(1)

    print("[MERGE] Merging completed higher timeframe indicators onto 1m records...")
    df = df.merge(df_1d_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(df_4h_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(df_1h_shift, left_on='dt_1h', right_index=True, how='left')

    # Merge 15m cols
    cols_15m = [c for c in df_15m_shift.columns if c not in ['open', 'high', 'low', 'close']]
    df = df.merge(df_15m_shift[cols_15m].add_prefix('m15_'), left_on='dt_15m', right_index=True, how='left')

    # Merge 5m cols
    cols_5m = [c for c in df_5m_shift.columns if c not in ['open', 'high', 'low', 'close']]
    df = df.merge(df_5m_shift[cols_5m].add_prefix('m5_'), left_on='dt_5m', right_index=True, how='left')

    # Micro conditions
    df['vol_ma20'] = df['volume'].rolling(20).mean()
    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
    datetimes = df['datetime'].values
    n = len(df)

    candle_range = highs - lows
    body = np.abs(closes - opens)
    upper_wick = highs - np.maximum(opens, closes)

    is_rejection = (upper_wick >= body * 1.2) & (closes < opens)
    closes_prev = np.roll(closes, 1)
    is_bear_engulf = (closes < opens) & ((body / (candle_range + 1e-9)) > 0.65) & (closes < closes_prev)
    vol_ok = (volumes >= 0.85 * vol_mas)
    roll_high = df['high'].rolling(60).max().shift(1).values
    sweep_ok = highs >= (roll_high * 0.995)

    base_cand_valid = (
        (df['d1_valid'] == True) &
        (df['h4_valid'] == True) &
        (df['h1_trend_valid'] == True) &
        (candle_range > 0.05) &
        (is_rejection | is_bear_engulf) &
        vol_ok &
        sweep_ok
    ).values

    atr_1h_arr = df['atr'].fillna(0.50).values
    adx_arr = df['adx'].values

    # Pre-extract arrays for indicators to avoid pandas overhead in simulation
    m5_stoch_k_14_3 = df['m5_stoch_k_14_3'].values
    m5_stoch_d_14_3 = df['m5_stoch_d_14_3'].values
    m5_stoch_k_21_5 = df['m5_stoch_k_21_5'].values
    m5_stoch_d_21_5 = df['m5_stoch_d_21_5'].values
    m5_stoch_k_9_3 = df['m5_stoch_k_9_3'].values
    m5_stoch_d_9_3 = df['m5_stoch_d_9_3'].values

    m15_stoch_k_14_3 = df['m15_stoch_k_14_3'].values
    m15_stoch_d_14_3 = df['m15_stoch_d_14_3'].values
    m15_stoch_k_21_5 = df['m15_stoch_k_21_5'].values
    m15_stoch_d_21_5 = df['m15_stoch_d_21_5'].values
    m15_stoch_k_9_3 = df['m15_stoch_k_9_3'].values
    m15_stoch_d_9_3 = df['m15_stoch_d_9_3'].values

    m5_macd_hist = df['m5_macd_hist'].values
    m5_macd_hist_slope = df['m5_macd_hist_slope'].values
    m15_macd_hist = df['m15_macd_hist'].values
    m15_macd_hist_slope = df['m15_macd_hist_slope'].values

    m5_rsi = df['m5_rsi_14'].values
    m5_rsi_slope = df['m5_rsi_slope'].values
    m15_rsi = df['m15_rsi_14'].values
    m15_rsi_slope = df['m15_rsi_slope'].values

    print(f"[DATA] Preparation complete in {time.time() - t0:.2f}s. Candidate pool prepared.")

    # High-speed simulation engine taking boolean entry masks
    def simulate_fast(entry_mask):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_idx = -999999
        cooldown_bars = 90

        be_threshold_r = 1.0
        tp1_r = 1.8
        tp2_r = 3.5

        # We only iterate over candles where either a position is open OR entry_mask is True!
        # Even simpler: stream 1m bars from 15000 to n
        for t in range(15000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            # 1. Active Position Management
            if position is not None:
                # Dynamic Breakeven
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry']

                # Trailing runner lock
                if position['tp1_hit'] and not position['runner_trailed']:
                    if cur_l <= position['entry'] - 2.5 * position['sl_dist']:
                        position['runner_trailed'] = True
                        position['sl'] = position['entry'] - 1.0 * position['sl_dist']

                # Stop Loss
                if cur_h >= position['sl']:
                    exit_price = max(position['sl'], cur_o)
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    position['pnl'] += pnl
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_idx = t
                    position = None
                    continue

                # TP1
                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    close_size = position['init_size'] * 0.5
                    pnl = (position['entry'] - position['tp1']) * close_size
                    position['pnl'] += pnl
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry']

                # TP2
                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    position['pnl'] += pnl
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_idx = t
                    position = None
                    continue

            # 2. Entry
            if position is None:
                if (t - last_exit_idx) < cooldown_bars:
                    continue

                if entry_mask[t]:
                    lookback_high = roll_high[t]
                    atr_1h = atr_1h_arr[t]
                    entry_price = cur_c
                    sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                    sl_dist = sl_price - entry_price
                    if sl_dist < 0.20 or sl_dist > 2.00:
                        continue

                    risk_dollars = equity * 0.015
                    pos_size = risk_dollars / sl_dist
                    position = {
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'tp1': round(entry_price - tp1_r * sl_dist, 2),
                        'tp2': round(entry_price - tp2_r * sl_dist, 2),
                        'init_size': pos_size,
                        'curr_size': pos_size,
                        'tp1_hit': False,
                        'be_active': False,
                        'runner_trailed': False,
                        'pnl': 0.0
                    }

        if len(trades) == 0:
            return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'final_equity': 10000.0, 'return_pct': 0.0}

        pnls = [tr['pnl'] for tr in trades]
        wins = sum([p for p in pnls if p > 0])
        losses = abs(sum([p for p in pnls if p < 0]))
        pf = round(float(wins / losses), 3) if losses > 0 else 999.0
        net = round(float(sum(pnls)), 2)
        win_count = sum([1 for p in pnls if p > 0])
        win_rate = round(float(win_count / len(trades) * 100), 2)

        eq_curve = [starting_balance]
        for p in pnls: eq_curve.append(eq_curve[-1] + p)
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

    # Verify Baseline
    base_mask = base_cand_valid & (adx_arr >= 22)
    base_res = simulate_fast(base_mask)
    print("Fast Baseline Check:", base_res)

    results = []

    # SPRINT 1: Exploration of ADX thresholds
    print("\n--- SPRINT 1.1: 1H ADX THRESHOLD EXPLORATION ---")
    for adx_val in [None, 16, 18, 20, 22, 24, 26, 28]:
        mask = base_cand_valid if adx_val is None else (base_cand_valid & (adx_arr >= adx_val))
        res = simulate_fast(mask)
        res['test'] = f'ADX_THRESH_{adx_val}'
        res['adx'] = adx_val
        results.append(res)
        print(f"ADX {adx_val} -> Net PnL: ${res['net_pnl']} | PF: {res['pf']} | Trades: {res['trades']} | Max DD: {res['max_dd']}%")

    # SPRINT 1.2: Stochastic Settings & Multi-TF rules
    print("\n--- SPRINT 1.2: 5m & 15m STOCHASTIC SETTINGS & CROSSOVERS ---")
    stoch_configs = [
        ('5m', '14_3', m5_stoch_k_14_3, m5_stoch_d_14_3),
        ('5m', '21_5', m5_stoch_k_21_5, m5_stoch_d_21_5),
        ('5m', '9_3', m5_stoch_k_9_3, m5_stoch_d_9_3),
        ('15m', '14_3', m15_stoch_k_14_3, m15_stoch_d_14_3),
        ('15m', '21_5', m15_stoch_k_21_5, m15_stoch_d_21_5),
        ('15m', '9_3', m15_stoch_k_9_3, m15_stoch_d_9_3),
    ]

    for tf_label, param_label, k_arr, d_arr in stoch_configs:
        rules = [
            ('k_below_d', (k_arr <= d_arr)),
            ('k_gt_50', (k_arr >= 50)),
            ('k_gt_60', (k_arr >= 60)),
            ('k_gt_70', (k_arr >= 70)),
            ('k_below_d_and_gt_50', (k_arr <= d_arr) & (k_arr >= 50)),
            ('k_below_d_and_gt_60', (k_arr <= d_arr) & (k_arr >= 60)),
            ('k_lt_80', (k_arr <= 80)),
        ]
        for rule_name, rule_mask in rules:
            for adx_val in [20, 22]:
                mask = base_cand_valid & (adx_arr >= adx_val) & rule_mask
                res = simulate_fast(mask)
                res['test'] = f'STOCH_{tf_label}_{param_label}_{rule_name}_ADX{adx_val}'
                results.append(res)

    # SPRINT 1.3: MACD Histogram Momentum Slope
    print("\n--- SPRINT 1.3: MACD HISTOGRAM MOMENTUM SLOPE ---")
    macd_configs = [
        ('5m', m5_macd_hist, m5_macd_hist_slope),
        ('15m', m15_macd_hist, m15_macd_hist_slope),
    ]
    for tf_label, hist_arr, slope_arr in macd_configs:
        rules = [
            ('slope_neg', (slope_arr <= 0)),
            ('hist_neg', (hist_arr <= 0)),
            ('slope_neg_or_hist_neg', (slope_arr <= 0) | (hist_arr <= 0)),
            ('slope_neg_and_hist_neg', (slope_arr <= 0) & (hist_arr <= 0)),
        ]
        for rule_name, rule_mask in rules:
            for adx_val in [20, 22]:
                mask = base_cand_valid & (adx_arr >= adx_val) & rule_mask
                res = simulate_fast(mask)
                res['test'] = f'MACD_{tf_label}_{rule_name}_ADX{adx_val}'
                results.append(res)

    # SPRINT 2: RSI Divergence & Stochastic Multi-Oscillator Confluence (Per Coordinator directive #16)
    print("\n--- SPRINT 2: RSI DIVERGENCE & MULTI-OSCILLATOR CONFLUENCE ---")
    # Test combinations of 5m/15m RSI falling momentum (rsi < 60, rsi_slope < 0) + Stochastic K/D + MACD slope
    confluence_tests = [
        # 1. 5m RSI slope < 0 + 5m Stoch K >= 50
        ('CONFLUENCE_5m_RSI_turning_and_Stoch_gt_50', (m5_rsi_slope <= 0) & (m5_stoch_k_14_3 >= 50)),
        # 2. 5m RSI slope < 0 + 5m Stoch K < D
        ('CONFLUENCE_5m_RSI_turning_and_Stoch_k_below_d', (m5_rsi_slope <= 0) & (m5_stoch_k_14_3 <= m5_stoch_d_14_3)),
        # 3. 15m RSI slope < 0 + 15m Stoch K >= 50
        ('CONFLUENCE_15m_RSI_turning_and_Stoch_gt_50', (m15_rsi_slope <= 0) & (m15_stoch_k_14_3 >= 50)),
        # 4. Multi-TF Oscillator alignment: 5m MACD slope <= 0 AND 5m Stoch K >= 50
        ('CONFLUENCE_5m_MACD_slope_and_Stoch_gt_50', (m5_macd_hist_slope <= 0) & (m5_stoch_k_14_3 >= 50)),
        # 5. Triple Oscillator Snipe: 5m MACD slope <= 0 AND 5m RSI slope <= 0 AND 5m Stoch K < D
        ('CONFLUENCE_Triple_5m_MACD_RSI_Stoch', (m5_macd_hist_slope <= 0) & (m5_rsi_slope <= 0) & (m5_stoch_k_14_3 <= m5_stoch_d_14_3)),
        # 6. 15m Momentum Exhaustion Confluence: 15m Stoch K < D AND 5m Stoch K >= 45 (Master Blueprint Rule 3)
        ('CONFLUENCE_15m_Stoch_Cross_and_5m_Pullback', (m15_stoch_k_14_3 <= m15_stoch_d_14_3) & (m5_stoch_k_14_3 >= 45)),
        # 7. High-probability Oscillator Filter: 5m Stoch (21,5) K < D and 5m MACD hist slope <= 0
        ('CONFLUENCE_Stoch21_5_and_MACD_slope', (m5_stoch_k_21_5 <= m5_stoch_d_21_5) & (m5_macd_hist_slope <= 0)),
        # 8. Stoch (9,3) fast trigger with 15m MACD negative
        ('CONFLUENCE_FastStoch9_3_and_15mMACD', (m5_stoch_k_9_3 <= m5_stoch_d_9_3) & (m15_macd_hist <= 0)),
        # 9. Exhaustion Divergence: 5m RSI >= 55 & turning down (slope < 0) + 5m Stoch K >= 50
        ('CONFLUENCE_Overbought_RSI_and_Stoch_Pullback', (m5_rsi >= 55) & (m5_rsi_slope <= 0) & (m5_stoch_k_14_3 >= 50)),
        # 10. RSI < 70 (not parabolic blowout) & Stoch K < D & MACD slope <= 0
        ('CONFLUENCE_Safe_Pullback_Sniper', (m5_rsi <= 70) & (m5_stoch_k_14_3 <= m5_stoch_d_14_3) & (m5_macd_hist_slope <= 0)),
    ]

    for conf_name, conf_mask in confluence_tests:
        for adx_val in [18, 20, 22]:
            mask = base_cand_valid & (adx_arr >= adx_val) & conf_mask
            res = simulate_fast(mask)
            res['test'] = f'{conf_name}_ADX{adx_val}'
            results.append(res)

    print(f"\nCompleted {len(results)} backtest simulations in {time.time() - t0:.2f}s!")

    # Sort results
    results_by_pnl = sorted(results, key=lambda x: (x['net_pnl'], x['pf']), reverse=True)
    results_by_pf = sorted([r for r in results if r['trades'] >= 75], key=lambda x: (x['pf'], x['net_pnl']), reverse=True)

    print("\n================== TOP 10 BY NET PNL ==================")
    for i, r in enumerate(results_by_pnl[:10]):
        print(f"{i+1:2d}. {r['test']:<50} | Net PnL: ${r['net_pnl']:>9.2f} | PF: {r['pf']:>5.3f} | WinRate: {r['win_rate']:>5.2f}% | Trades: {r['trades']:>3d} | MaxDD: {r['max_dd']:>6.2f}%")

    print("\n======== TOP 10 BY PROFIT FACTOR (Trades >= 75) ========")
    for i, r in enumerate(results_by_pf[:10]):
        print(f"{i+1:2d}. {r['test']:<50} | Net PnL: ${r['net_pnl']:>9.2f} | PF: {r['pf']:>5.3f} | WinRate: {r['win_rate']:>5.2f}% | Trades: {r['trades']:>3d} | MaxDD: {r['max_dd']:>6.2f}%")

    # Output to JSON
    out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OSCILLATOR_RESULTS.json'
    with open(out_json, 'w') as f:
        json.dump({
            'total_experiments': len(results),
            'baseline': base_res,
            'top_by_pnl': results_by_pnl[:25],
            'top_by_pf_filtered': results_by_pf[:25],
            'all_results': results
        }, f, indent=2)
    print(f"\nWrote full experiment audit to {out_json}")

if __name__ == '__main__':
    run_fast_oscillator_sprint()
