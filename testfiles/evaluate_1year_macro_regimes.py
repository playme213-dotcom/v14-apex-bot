import pandas as pd
import numpy as np
import json
import time

def run_macro_analysis():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n_total = len(df)
    print(f"Loaded {n_total} bars ({df['datetime'].min()} to {df['datetime'].max()}) in {time.time() - t0:.2f}s.")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. 1D HTF Indicators
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema200'] = df_1d_all['close'].ewm(span=200, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['ema50_slope'] = df_1d_all['ema50'] - df_1d_all['ema50'].shift(1)
    df_1d_all['ema200_slope'] = df_1d_all['ema200'] - df_1d_all['ema200'].shift(1)

    # 1D Regimes
    # D1 Rule A (Apex v5.0 baseline): close <= ema20 and ema20_slope <= 0
    df_1d_all['d1_baseline'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)
    # D1 Rule B (EMA200 gating): close <= ema200
    df_1d_all['d1_ema200_close'] = (df_1d_all['close'] <= df_1d_all['ema200'])
    # D1 Rule C (EMA200 + EMA200 slope <= 0):
    df_1d_all['d1_ema200_trend'] = (df_1d_all['close'] <= df_1d_all['ema200']) & (df_1d_all['ema200_slope'] <= 0)
    # D1 Rule D (EMA50 + EMA200 death cross): ema50 < ema200
    df_1d_all['d1_death_cross'] = (df_1d_all['ema50'] < df_1d_all['ema200'])
    # D1 Rule E (Close <= EMA50 and EMA50 slope <= 0):
    df_1d_all['d1_ema50_trend'] = (df_1d_all['close'] <= df_1d_all['ema50']) & (df_1d_all['ema50_slope'] <= 0)
    # D1 Rule F (EMA20 < EMA50):
    df_1d_all['d1_ema20_below_ema50'] = (df_1d_all['ema20'] < df_1d_all['ema50'])
    # D1 Rule G (Ultra Conservative: close <= ema200 and ema50 < ema200 and ema20 < ema50):
    df_1d_all['d1_triple_bear'] = (df_1d_all['close'] <= df_1d_all['ema200']) & (df_1d_all['ema50'] < df_1d_all['ema200']) & (df_1d_all['ema20'] < df_1d_all['ema50'])

    # 2. 4H HTF Indicators
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema200'] = df_4h_all['close'].ewm(span=200, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['ema50_slope'] = df_4h_all['ema50'] - df_4h_all['ema50'].shift(1)

    # 4H Slope Gates: ema20 < ema50 AND slope <= threshold
    # Also evaluate without ema20 < ema50
    slopes = [0.0, -0.01, -0.02, -0.03, -0.05, -0.10]
    for s in slopes:
        s_key = str(s).replace('.', '_').replace('-', 'neg_')
        df_4h_all[f'h4_slope_{s_key}'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= s)
        df_4h_all[f'h4_slope_only_{s_key}'] = (df_4h_all['ema20_slope'] <= s)

    # 3. 1H Structure (consistent with Apex engine)
    df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
    df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
    df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

    delta = df_1h_all['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h_all['rsi'] = 100 - (100 / (1 + rs))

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

    # 4. 5m Stoch (9, 3) and VW-MACD
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

    vp = df_5m_all['close'] * df_5m_all['volume']
    vol = df_5m_all['volume']
    fast_vp_ema = vp.ewm(span=12, adjust=False).mean()
    fast_v_ema = vol.ewm(span=12, adjust=False).mean()
    slow_vp_ema = vp.ewm(span=26, adjust=False).mean()
    slow_v_ema = vol.ewm(span=26, adjust=False).mean()

    vw_macd_line = (fast_vp_ema / (fast_v_ema + 1e-9)) - (slow_vp_ema / (slow_v_ema + 1e-9))
    vw_macd_signal = vw_macd_line.ewm(span=9, adjust=False).mean()
    vw_macd_hist = vw_macd_line - vw_macd_signal
    df_5m_all['vw_macd_slope'] = vw_macd_hist - vw_macd_hist.shift(1)

    # Shift HTF tables to prevent lookahead
    d1_cols = [c for c in df_1d_all.columns if c.startswith('d1_')]
    h4_cols = [c for c in df_4h_all.columns if c.startswith('h4_')]

    df_1d_shift = df_1d_all[d1_cols].shift(1)
    df_4h_shift = df_4h_all[h4_cols].shift(1)
    df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    df_5m_shift = df_5m_all[['stoch_k_below_d', 'vw_macd_slope']].shift(1)

    print("[MERGE] Merging HTF signals into 1m dataframe...")
    df = df.merge(df_1d_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(df_4h_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(df_1h_shift, left_on='dt_1h', right_index=True, how='left')
    df = df.merge(df_5m_shift.add_prefix('m5_'), left_on='dt_5m', right_index=True, how='left')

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

    base_setup = (
        (df['h1_trend_valid'] == True) &
        (candle_range > 0.05) &
        (is_rejection | is_bear_engulf) &
        vol_ok &
        sweep_ok &
        (df['adx'] >= 22) &
        (df['m5_stoch_k_below_d'] == True) &
        (df['m5_vw_macd_slope'] <= 0.0)
    ).values

    atr_1h_arr = df['atr'].fillna(0.50).values

    # Determine Bull Rally vs Bear Flush Periods
    # Let's inspect SOL price over 1 year
    # SOL price: started ~138, dropped to ~110, surged to 146, flushed down to 62, etc.
    # We can classify each 1D candle or multi-month phase as Bull Rally or Bear Flush
    d1_close_map = df_1d_all['close'].to_dict()
    df['d1_close'] = df['dt_1d'].map(d1_close_map)

    # Let's define the simulation function
    def simulate(entry_mask, leverage=3.0, risk_pct=0.035, be_buffer=0.05):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_idx = -999999
        cooldown_bars = 90

        be_threshold_r = 1.0
        tp1_r = 2.0
        tp2_r = 3.5

        # Track equity curve for Max Drawdown
        equity_curve = []
        trade_details = []

        for t in range(25000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            # 1. Active Position Management
            if position is not None:
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry'] - be_buffer * position['sl_dist']

                if position['tp1_hit'] and not position['runner_trailed']:
                    if cur_l <= position['entry'] - 2.5 * position['sl_dist']:
                        position['runner_trailed'] = True
                        position['sl'] = position['entry'] - 1.0 * position['sl_dist']

                if cur_h >= position['sl']:
                    exit_price = max(position['sl'], cur_o)
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'entry_price': position['entry'],
                        'exit_price': exit_price,
                        'pnl': pnl,
                        'r_mult': pnl / position['risk_dollars'],
                        'hit_type': 'SL' if not position['be_active'] else 'BE_OR_TRAIL'
                    })
                    last_exit_idx = t
                    position = None
                    equity_curve.append(equity)
                    continue

                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    tp1_pct = position['tp1_ratio']
                    close_size = position['init_size'] * tp1_pct
                    pnl = (position['entry'] - position['tp1']) * close_size
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'entry_price': position['entry'],
                        'exit_price': position['tp1'],
                        'pnl': pnl,
                        'r_mult': pnl / (position['risk_dollars'] * tp1_pct),
                        'hit_type': 'TP1'
                    })
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_buffer * position['sl_dist']
                    equity_curve.append(equity)

                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'entry_price': position['entry'],
                        'exit_price': position['tp2'],
                        'pnl': pnl,
                        'r_mult': pnl / (position['risk_dollars'] * (1 - position['tp1_ratio'])),
                        'hit_type': 'TP2'
                    })
                    last_exit_idx = t
                    position = None
                    equity_curve.append(equity)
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

                    risk_dollars = equity * risk_pct
                    pos_size = risk_dollars / sl_dist

                    if atr_1h >= 0.80:
                        tp1_ratio = 0.20
                    elif atr_1h <= 0.50:
                        tp1_ratio = 0.60
                    else:
                        tp1_ratio = 0.40

                    position = {
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'init_size': pos_size,
                        'curr_size': pos_size,
                        'risk_dollars': risk_dollars,
                        'tp1': round(entry_price - tp1_r * sl_dist, 2),
                        'tp2': round(entry_price - tp2_r * sl_dist, 2),
                        'tp1_hit': False,
                        'be_active': False,
                        'runner_trailed': False,
                        'tp1_ratio': tp1_ratio,
                        'entry_time': datetimes[t]
                    }

        if len(trades) == 0:
            return {
                'trades_count': 0, 'win_rate': 0.0, 'profit_factor': 0.0,
                'net_pnl': 0.0, 'ending_capital': 10000.0, 'return_pct': 0.0, 'max_drawdown': 0.0,
                'trades': []
            }

        wins = [t for t in trades if t > 0]
        losses = [t for t in trades if t < 0]
        gross_profit = sum(wins) if wins else 0.0
        gross_loss = abs(sum(losses)) if losses else 0.0
        profit_factor = gross_profit / (gross_loss + 1e-9)
        win_rate = (len(wins) / len(trades)) * 100.0

        # Peak drawdown calculation
        eq = np.array(equity_curve) if len(equity_curve) > 0 else np.array([starting_balance])
        running_max = np.maximum.accumulate(eq)
        dd = (eq - running_max) / running_max
        max_dd = float(dd.min() * 100.0)

        net_pnl = equity - starting_balance
        return {
            'trades_count': len(trade_details),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'win_rate': round(win_rate, 2),
            'profit_factor': round(profit_factor, 3),
            'net_pnl': round(net_pnl, 2),
            'ending_capital': round(equity, 2),
            'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
            'max_drawdown': round(max_dd, 2),
            'trade_details': trade_details
        }

    # Experiments:
    print("[RUN] Running Macro Filter Combinations across 1-Year Dataset...")
    results = {}

    # Define Macro D1 and H4 combinations
    d1_variants = {
        'D1_BASELINE_EMA20': (df['d1_baseline'] == True).values,
        'D1_EMA200_CLOSE': (df['d1_ema200_close'] == True).values,
        'D1_EMA200_TREND': (df['d1_ema200_trend'] == True).values,
        'D1_DEATH_CROSS_50_200': (df['d1_death_cross'] == True).values,
        'D1_EMA50_TREND': (df['d1_ema50_trend'] == True).values,
        'D1_EMA20_BELOW_50': (df['d1_ema20_below_ema50'] == True).values,
        'D1_TRIPLE_BEAR': (df['d1_triple_bear'] == True).values,
        'D1_UNFILTERED': np.ones(n, dtype=bool)
    }

    h4_variants = {
        'H4_SLOPE_0_0': (df['h4_slope_0_0'] == True).values,
        'H4_SLOPE_NEG_0_01': (df['h4_slope_neg_0_01'] == True).values,
        'H4_SLOPE_NEG_0_02': (df['h4_slope_neg_0_02'] == True).values,
        'H4_SLOPE_NEG_0_03': (df['h4_slope_neg_0_03'] == True).values,
        'H4_SLOPE_NEG_0_05': (df['h4_slope_neg_0_05'] == True).values,
        'H4_SLOPE_NEG_0_10': (df['h4_slope_neg_0_1'] == True).values,
        'H4_SLOPE_ONLY_NEG_0_02': (df['h4_slope_only_neg_0_02'] == True).values,
        'H4_UNFILTERED': np.ones(n, dtype=bool)
    }

    # Test 1: Daily Regime Filters (keeping H4 at baseline: H4_SLOPE_0_0)
    print("\n--- TEST 1: Daily Regime Filter Comparison ---")
    d1_results = {}
    for name, d1_mask in d1_variants.items():
        mask = base_setup & d1_mask & h4_variants['H4_SLOPE_0_0']
        res = simulate(mask)
        d1_results[name] = {k: v for k, v in res.items() if k != 'trade_details'}
        print(f"[{name}] Trades: {res['trades_count']} | WR: {res['win_rate']}% | PF: {res['profit_factor']} | PnL: +${res['net_pnl']} (+{res['return_pct']}%) | MaxDD: {res['max_drawdown']}%")
    results['d1_comparison'] = d1_results

    # Test 2: 4H EMA20 Slope Thresholds (keeping D1 at baseline)
    print("\n--- TEST 2: 4H EMA20 Slope Threshold Comparison ---")
    h4_results = {}
    for name, h4_mask in h4_variants.items():
        mask = base_setup & d1_variants['D1_BASELINE_EMA20'] & h4_mask
        res = simulate(mask)
        h4_results[name] = {k: v for k, v in res.items() if k != 'trade_details'}
        print(f"[{name}] Trades: {res['trades_count']} | WR: {res['win_rate']}% | PF: {res['profit_factor']} | PnL: +${res['net_pnl']} (+{res['return_pct']}%) | MaxDD: {res['max_drawdown']}%")
    results['h4_comparison'] = h4_results

    # Test 3: Matrix Sweep of Best D1 x H4
    print("\n--- TEST 3: Best D1 x H4 Confluence Matrix ---")
    matrix_results = {}
    test_d1_keys = ['D1_BASELINE_EMA20', 'D1_EMA200_CLOSE', 'D1_EMA50_TREND', 'D1_DEATH_CROSS_50_200']
    test_h4_keys = ['H4_SLOPE_0_0', 'H4_SLOPE_NEG_0_01', 'H4_SLOPE_NEG_0_02', 'H4_SLOPE_NEG_0_03', 'H4_SLOPE_NEG_0_05']
    for d1_k in test_d1_keys:
        for h4_k in test_h4_keys:
            combo_name = f"{d1_k}_x_{h4_k}"
            mask = base_setup & d1_variants[d1_k] & h4_variants[h4_k]
            res = simulate(mask)
            matrix_results[combo_name] = {k: v for k, v in res.items() if k != 'trade_details'}
            print(f"[{combo_name}] Trades: {res['trades_count']} | WR: {res['win_rate']}% | PF: {res['profit_factor']} | PnL: +${res['net_pnl']} (+{res['return_pct']}%) | MaxDD: {res['max_drawdown']}%")
    results['confluence_matrix'] = matrix_results

    # Test 4: Bull Rally vs Bear Flush Performance Breakdown
    print("\n--- TEST 4: Performance in Bull Rally vs Bear Flush Phases ---")
    # Identify bull rally periods vs bear flush periods over the 1-year history
    # Let's inspect daily price milestones:
    # 2025-11-25 to ~2026-01-15: Bull rally / high consolidation ($120 - $146)
    # 2026-01-15 to 2026-04-15: Major Bear Flush ($146 -> $68)
    # 2026-04-15 to 2026-07-15: Chop & Recovery rally ($68 -> $110)
    # 2026-07-15 to 2026-09-30: Second Bull Surge ($90 -> $135)
    # 2026-09-30 to 2026-11-24: Second Bear Flush ($135 -> $62 -> $72)
    # Let's run the baseline and the top candidate, and break down trade performance by regime:
    # Regime classification per trade:
    # Bull phase: 1D close > 1D EMA50 (or price surging)
    # Bear phase: 1D close <= 1D EMA50

    best_setup_mask = base_setup & d1_variants['D1_BASELINE_EMA20'] & h4_variants['H4_SLOPE_NEG_0_02']
    baseline_setup_mask = base_setup & d1_variants['D1_BASELINE_EMA20'] & h4_variants['H4_SLOPE_0_0']
    unfiltered_macro_mask = base_setup & d1_variants['D1_UNFILTERED'] & h4_variants['H4_UNFILTERED']

    def analyze_regime_breakdown(mask_eval, label):
        sim_res = simulate(mask_eval)
        trades = sim_res['trade_details']
        if len(trades) == 0:
            return {}

        # Tag each trade with market regime at entry time
        bull_trades = []
        bear_trades = []

        # Find 1D close vs 1D EMA50 or EMA200 for that date
        for tr in trades:
            e_time = pd.to_datetime(tr['entry_time'])
            if e_time.tz is None:
                e_time = e_time.tz_localize('UTC')
            d_key = e_time.floor('1D')
            if d_key in df_1d_all.index:
                row = df_1d_all.loc[d_key]
                # Bull rally phase: close > EMA50 (or close > EMA20)
                if row['close'] > row['ema50']:
                    bull_trades.append(tr)
                else:
                    bear_trades.append(tr)
            else:
                bear_trades.append(tr)

        def get_regime_stats(trade_list):
            if not trade_list:
                return {'count': 0, 'win_rate': 0.0, 'profit_factor': 0.0, 'net_pnl': 0.0}
            pnls = [t['pnl'] for t in trade_list]
            wins = [p for p in pnls if p > 0]
            losses = [p for p in pnls if p < 0]
            gp = sum(wins) if wins else 0.0
            gl = abs(sum(losses)) if losses else 0.0
            pf = gp / (gl + 1e-9)
            wr = (len(wins) / len(pnls)) * 100.0
            return {
                'count': len(trade_list),
                'win_rate': round(wr, 2),
                'profit_factor': round(pf, 3),
                'net_pnl': round(sum(pnls), 2),
                'gross_profit': round(gp, 2),
                'gross_loss': round(gl, 2)
            }

        bull_stats = get_regime_stats(bull_trades)
        bear_stats = get_regime_stats(bear_trades)
        total_stats = {k: v for k, v in sim_res.items() if k != 'trade_details'}

        return {
            'label': label,
            'total': total_stats,
            'bull_rally_phase': bull_stats,
            'bear_flush_phase': bear_stats
        }

    regime_breakdowns = {
        'UNFILTERED_MACRO': analyze_regime_breakdown(unfiltered_macro_mask, "Unfiltered Macro (No 1D/4H Gates)"),
        'BASELINE_MACRO': analyze_regime_breakdown(baseline_setup_mask, "Baseline Apex v5.0 (1D EMA20 & 4H Slope<=0)"),
        'OPTIMIZED_MACRO_SLOPE_0_02': analyze_regime_breakdown(best_setup_mask, "Optimized Macro (1D EMA20 & 4H Slope<=-0.02)"),
        'STRICT_EMA200_MACRO': analyze_regime_breakdown(base_setup & d1_variants['D1_EMA200_CLOSE'] & h4_variants['H4_SLOPE_NEG_0_02'], "Strict 1D EMA200 + 4H Slope<=-0.02")
    }
    results['regime_breakdown'] = regime_breakdowns

    for k, v in regime_breakdowns.items():
        print(f"\n=== Regime Breakdown: {v['label']} ===")
        print(f"Total: {v['total']['trades_count']} trades, PnL: ${v['total']['net_pnl']}, MaxDD: {v['total']['max_drawdown']}%")
        print(f"  Bull Phase: {v['bull_rally_phase']['count']} trades, PnL: ${v['bull_rally_phase']['net_pnl']}, WR: {v['bull_rally_phase']['win_rate']}%, PF: {v['bull_rally_phase']['profit_factor']}")
        print(f"  Bear Phase: {v['bear_flush_phase']['count']} trades, PnL: ${v['bear_flush_phase']['net_pnl']}, WR: {v['bear_flush_phase']['win_rate']}%, PF: {v['bear_flush_phase']['profit_factor']}")

    # Save results to JSON
    json_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MACRO_1YEAR_RESULTS.json'
    with open(json_path, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\n[DONE] Saved macro results to {json_path}")

if __name__ == '__main__':
    run_macro_analysis()
