import pandas as pd
import numpy as np
import json
import time

def wma(s, period):
    weights = np.arange(1, period + 1)
    return s.rolling(period).apply(lambda prices: np.dot(prices, weights) / weights.sum(), raw=True)

def hma(s, period):
    half_period = int(period / 2)
    sqrt_period = int(np.sqrt(period))
    wma_half = wma(s, half_period)
    wma_full = wma(s, period)
    diff = 2.0 * wma_half - wma_full
    return wma(diff, sqrt_period)

def run_hull_macro_test():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset for Hull MA Macro Evaluation: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n = len(df)
    print(f"Loaded {n} bars in {time.time() - t0:.2f}s.")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. 1D HTF
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)

    # 2. 4H HTF (Compare EMA20 vs HMA20 vs HMA50)
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_ema_baseline'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= -0.03)

    # Compute 4H Hull Moving Averages
    print("[COMPUTE] Calculating 4H Hull Moving Averages (HMA20, HMA50)...")
    df_4h_all['hma20'] = hma(df_4h_all['close'], 20)
    df_4h_all['hma50'] = hma(df_4h_all['close'], 50)
    df_4h_all['hma20_slope'] = df_4h_all['hma20'] - df_4h_all['hma20'].shift(1)
    df_4h_all['hma50_slope'] = df_4h_all['hma50'] - df_4h_all['hma50'].shift(1)

    # Test HMA variants
    # Variant A: HMA20 Slope <= 0
    df_4h_all['h4_hma20_slope_0'] = df_4h_all['hma20_slope'] <= 0.0
    # Variant B: HMA20 Slope <= -0.03
    df_4h_all['h4_hma20_slope_neg03'] = df_4h_all['hma20_slope'] <= -0.03
    # Variant C: HMA20 < HMA50 & HMA20 Slope <= 0
    df_4h_all['h4_hma_cross_slope0'] = (df_4h_all['hma20'] < df_4h_all['hma50']) & (df_4h_all['hma20_slope'] <= 0.0)
    # Variant D: HMA20 < HMA50 & HMA20 Slope <= -0.03
    df_4h_all['h4_hma_cross_slope_neg03'] = (df_4h_all['hma20'] < df_4h_all['hma50']) & (df_4h_all['hma20_slope'] <= -0.03)
    # Variant E: Dual Confluence (4H EMA baseline AND 4H HMA20 Slope <= 0)
    df_4h_all['h4_dual_ema_hma'] = df_4h_all['h4_ema_baseline'] & (df_4h_all['hma20_slope'] <= 0.0)

    # 3. 1H Structure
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

    # Shift HTF tables
    h4_cols = [c for c in df_4h_all.columns if c.startswith('h4_')]
    d1_shift = df_1d_all[['d1_valid']].shift(1)
    h4_shift = df_4h_all[h4_cols].shift(1)
    h1_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    m5_shift = df_5m_all[['stoch_k_below_d', 'vw_macd_slope']].shift(1)

    print("[MERGE] Merging indicators into 1m timeline...")
    df = df.merge(d1_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(h4_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(h1_shift, left_on='dt_1h', right_index=True, how='left')
    df = df.merge(m5_shift.add_prefix('m5_'), left_on='dt_5m', right_index=True, how='left')

    df['vol_ma20'] = df['volume'].rolling(20).mean()
    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
    datetimes = df['datetime'].values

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
        (df['d1_valid'] == True) &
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

        equity_curve = []

        for t in range(25000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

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
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_buffer * position['sl_dist']
                    equity_curve.append(equity)

                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    last_exit_idx = t
                    position = None
                    equity_curve.append(equity)
                    continue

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
            return {'trades_count': 0, 'win_rate': 0.0, 'profit_factor': 0.0, 'net_pnl': 0.0, 'return_pct': 0.0, 'max_drawdown': 0.0, 'calmar_ratio': 0.0}

        wins = [t for t in trades if t > 0]
        losses = [t for t in trades if t < 0]
        gp = sum(wins) if wins else 0.0
        gl = abs(sum(losses)) if losses else 0.0
        profit_factor = gp / (gl + 1e-9)
        win_rate = (len(wins) / len(trades)) * 100.0

        eq = np.array(equity_curve) if len(equity_curve) > 0 else np.array([starting_balance])
        running_max = np.maximum.accumulate(eq)
        dd = (eq - running_max) / running_max
        max_dd = float(dd.min() * 100.0)

        net_pnl = equity - starting_balance
        calmar = round((net_pnl / starting_balance * 100.0) / abs(max_dd), 2) if max_dd != 0 else 0.0
        return {
            'trades_count': len(trades),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'win_rate': round(win_rate, 2),
            'profit_factor': round(profit_factor, 3),
            'net_pnl': round(net_pnl, 2),
            'ending_capital': round(equity, 2),
            'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
            'max_drawdown': round(max_dd, 2),
            'calmar_ratio': calmar
        }

    results = {}
    print("\n--- SPRINT 12: 4H Hull Moving Average vs EMA Macro Comparison ---")

    # Baseline: 4H EMA20 < EMA50 & Slope <= -0.03
    m_base = base_setup & (df['h4_ema_baseline'] == True).values
    res_base = simulate(m_base)
    results['BASELINE_4H_EMA20_SLOPE_03'] = res_base
    print(f"[BASELINE: 4H EMA20 Slope <= -0.03] Trades: {res_base['trades_count']} | WR: {res_base['win_rate']}% | PF: {res_base['profit_factor']} | PnL: +${res_base['net_pnl']} (+{res_base['return_pct']}%) | MaxDD: {res_base['max_drawdown']}% | Calmar: {res_base['calmar_ratio']}")

    # Variant A: HMA20 Slope <= 0
    m_hma_0 = base_setup & (df['h4_hma20_slope_0'] == True).values
    res_hma_0 = simulate(m_hma_0)
    results['HMA20_SLOPE_0'] = res_hma_0
    print(f"[4H HMA20 Slope <= 0.0] Trades: {res_hma_0['trades_count']} | WR: {res_hma_0['win_rate']}% | PF: {res_hma_0['profit_factor']} | PnL: +${res_hma_0['net_pnl']} (+{res_hma_0['return_pct']}%) | MaxDD: {res_hma_0['max_drawdown']}% | Calmar: {res_hma_0['calmar_ratio']}")

    # Variant B: HMA20 Slope <= -0.03
    m_hma_03 = base_setup & (df['h4_hma20_slope_neg03'] == True).values
    res_hma_03 = simulate(m_hma_03)
    results['HMA20_SLOPE_NEG03'] = res_hma_03
    print(f"[4H HMA20 Slope <= -0.03] Trades: {res_hma_03['trades_count']} | WR: {res_hma_03['win_rate']}% | PF: {res_hma_03['profit_factor']} | PnL: +${res_hma_03['net_pnl']} (+{res_hma_03['return_pct']}%) | MaxDD: {res_hma_03['max_drawdown']}% | Calmar: {res_hma_03['calmar_ratio']}")

    # Variant C: HMA20 < HMA50 & Slope <= 0
    m_hma_cross_0 = base_setup & (df['h4_hma_cross_slope0'] == True).values
    res_hma_cross_0 = simulate(m_hma_cross_0)
    results['HMA20_BELOW_HMA50_SLOPE_0'] = res_hma_cross_0
    print(f"[4H HMA20 < HMA50 & Slope <= 0] Trades: {res_hma_cross_0['trades_count']} | WR: {res_hma_cross_0['win_rate']}% | PF: {res_hma_cross_0['profit_factor']} | PnL: +${res_hma_cross_0['net_pnl']} (+{res_hma_cross_0['return_pct']}%) | MaxDD: {res_hma_cross_0['max_drawdown']}% | Calmar: {res_hma_cross_0['calmar_ratio']}")

    # Variant D: HMA20 < HMA50 & Slope <= -0.03
    m_hma_cross_03 = base_setup & (df['h4_hma_cross_slope_neg03'] == True).values
    res_hma_cross_03 = simulate(m_hma_cross_03)
    results['HMA20_BELOW_HMA50_SLOPE_NEG03'] = res_hma_cross_03
    print(f"[4H HMA20 < HMA50 & Slope <= -0.03] Trades: {res_hma_cross_03['trades_count']} | WR: {res_hma_cross_03['win_rate']}% | PF: {res_hma_cross_03['profit_factor']} | PnL: +${res_hma_cross_03['net_pnl']} (+{res_hma_cross_03['return_pct']}%) | MaxDD: {res_hma_cross_03['max_drawdown']}% | Calmar: {res_hma_cross_03['calmar_ratio']}")

    # Variant E: Dual Confluence (4H EMA baseline + 4H HMA20 Slope <= 0)
    m_dual = base_setup & (df['h4_dual_ema_hma'] == True).values
    res_dual = simulate(m_dual)
    results['DUAL_EMA_PLUS_HMA_CONFLUENCE'] = res_dual
    print(f"[Dual 4H EMA + HMA Confluence] Trades: {res_dual['trades_count']} | WR: {res_dual['win_rate']}% | PF: {res_dual['profit_factor']} | PnL: +${res_dual['net_pnl']} (+{res_dual['return_pct']}%) | MaxDD: {res_dual['max_drawdown']}% | Calmar: {res_dual['calmar_ratio']}")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_HULL_MACRO_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\n[DONE] Saved Hull MA macro results to {out_file}")

if __name__ == '__main__':
    run_hull_macro_test()
