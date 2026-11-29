import pandas as pd
import numpy as np
import json
import time

def compute_chop(df_htf, period=14):
    tr1 = df_htf['high'] - df_htf['low']
    tr2 = (df_htf['high'] - df_htf['close'].shift(1)).abs()
    tr3 = (df_htf['low'] - df_htf['close'].shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr_sum = tr.rolling(period).sum()
    high_max = df_htf['high'].rolling(period).max()
    low_min = df_htf['low'].rolling(period).min()
    diff = high_max - low_min
    chop = 100 * (np.log10(atr_sum / (diff + 1e-9)) / np.log10(period))
    return chop

def compute_tsi(series, r=13, s=25):
    diff = series.diff()
    ema1 = diff.ewm(span=r, adjust=False).mean()
    ema2 = ema1.ewm(span=s, adjust=False).mean()

    abs_diff = diff.abs()
    abs_ema1 = abs_diff.ewm(span=r, adjust=False).mean()
    abs_ema2 = abs_ema1.ewm(span=s, adjust=False).mean()

    tsi = 100 * (ema2 / (abs_ema2 + 1e-9))
    return tsi

def run_holy_grail_test():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset for Holy Grail Unified Engine: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n = len(df)
    print(f"Loaded {n} bars in {time.time() - t0:.2f}s.")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. 1D HTF Indicators
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)

    df_1d_all['vol_ma20'] = df_1d_all['volume'].rolling(20).mean()
    df_1d_all['rvol'] = df_1d_all['volume'] / (df_1d_all['vol_ma20'] + 1e-9)

    tr1_1d = df_1d_all['high'] - df_1d_all['low']
    tr2_1d = (df_1d_all['high'] - df_1d_all['close'].shift(1)).abs()
    tr3_1d = (df_1d_all['low'] - df_1d_all['close'].shift(1)).abs()
    tr_1d = pd.concat([tr1_1d, tr2_1d, tr3_1d], axis=1).max(axis=1)
    df_1d_all['atr14'] = tr_1d.rolling(14).mean()
    df_1d_all['atr_ma30'] = df_1d_all['atr14'].rolling(30).mean()
    df_1d_all['atr_ratio'] = df_1d_all['atr14'] / (df_1d_all['atr_ma30'] + 1e-9)

    df_1d_all['chop14'] = compute_chop(df_1d_all, 14)

    # Holy Grail D1 filters
    df_1d_all['d1_chop_38_2'] = df_1d_all['d1_valid'] & (df_1d_all['chop14'] <= 38.2) & (df_1d_all['rvol'] >= 0.70)
    df_1d_all['d1_chop_45_0'] = df_1d_all['d1_valid'] & (df_1d_all['chop14'] <= 45.0) & (df_1d_all['rvol'] >= 0.70)
    df_1d_all['d1_chop_50_0'] = df_1d_all['d1_valid'] & (df_1d_all['chop14'] <= 50.0) & (df_1d_all['rvol'] >= 0.70)

    # 2. 4H HTF (Champion PR-043: EMA20 < EMA50 & Slope <= -0.03 & ADX >= 20 & -DI > +DI)
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

    tr1_4h = df_4h_all['high'] - df_4h_all['low']
    tr2_4h = (df_4h_all['high'] - df_4h_all['close'].shift(1)).abs()
    tr3_4h = (df_4h_all['low'] - df_4h_all['close'].shift(1)).abs()
    tr_4h = pd.concat([tr1_4h, tr2_4h, tr3_4h], axis=1).max(axis=1)
    atr_4h = tr_4h.rolling(14).mean()

    up_move = df_4h_all['high'] - df_4h_all['high'].shift(1)
    down_move = df_4h_all['low'].shift(1) - df_4h_all['low']
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100 * (pd.Series(plus_dm, index=df_4h_all.index).rolling(14).mean() / (atr_4h + 1e-9))
    minus_di = 100 * (pd.Series(minus_dm, index=df_4h_all.index).rolling(14).mean() / (atr_4h + 1e-9))
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
    df_4h_all['adx14'] = dx.rolling(14).mean()
    df_4h_all['mdi14'] = minus_di
    df_4h_all['pdi14'] = plus_di

    df_4h_all['h4_champion'] = (
        (df_4h_all['ema20'] < df_4h_all['ema50']) &
        (df_4h_all['ema20_slope'] <= -0.03) &
        (df_4h_all['adx14'] >= 20) &
        (df_4h_all['mdi14'] > df_4h_all['pdi14'])
    )

    # 3. 1H Structure with Volume Profile VAH
    df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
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
    up_move_1h = df_1h_all['high'] - df_1h_all['high'].shift(1)
    down_move_1h = df_1h_all['low'].shift(1) - df_1h_all['low']
    plus_dm_1h = np.where((up_move_1h > down_move_1h) & (up_move_1h > 0), up_move_1h, 0.0)
    minus_dm_1h = np.where((down_move_1h > up_move_1h) & (down_move_1h > 0), down_move_1h, 0.0)
    plus_di_1h = 100 * (pd.Series(plus_dm_1h, index=df_1h_all.index).rolling(14).mean() / atr14)
    minus_di_1h = 100 * (pd.Series(minus_dm_1h, index=df_1h_all.index).rolling(14).mean() / atr14)
    dx_1h = 100 * ((plus_di_1h - minus_di_1h).abs() / (plus_di_1h + minus_di_1h + 1e-9))
    df_1h_all['adx'] = dx_1h.rolling(14).mean()
    df_1h_all['h1_trend_valid'] = (df_1h_all['close'] <= df_1h_all['ema20']) & (df_1h_all['ema20'] <= df_1h_all['ema50']) & (df_1h_all['rsi'] >= 36)

    # 1H Volume Profile VAH Proxy (Rolling 24h VAH = 70th percentile of volume-weighted range)
    # Using rolling 24-period (1 day) 1H rolling high/low approximation for VAH
    roll_1h_high = df_1h_all['high'].rolling(24).max()
    roll_1h_low = df_1h_all['low'].rolling(24).min()
    df_1h_all['vah_1h'] = roll_1h_low + 0.70 * (roll_1h_high - roll_1h_low)
    df_1h_all['h1_vah_valid'] = df_1h_all['close'] <= df_1h_all['vah_1h']

    # 4. 5m Stoch (9, 3) and 5m TSI (13, 25)
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

    # 5m TSI (13, 25)
    df_5m_all['tsi'] = compute_tsi(df_5m_all['close'], 13, 25)
    df_5m_all['tsi_below_zero'] = df_5m_all['tsi'] <= 0.0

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
    d1_cols = [c for c in df_1d_all.columns if 'chop' in c]
    d1_shift = df_1d_all[d1_cols].shift(1)
    h4_shift = df_4h_all[['h4_champion']].shift(1)
    h1_shift = df_1h_all[['h1_trend_valid', 'h1_vah_valid', 'adx', 'atr']].shift(1)
    m5_shift = df_5m_all[['stoch_k_below_d', 'tsi_below_zero', 'vw_macd_slope']].shift(1)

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
        (df['h4_champion'] == True) &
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
    print("\n--- SPRINT 18: Ultimate Holy Grail Unified Confluence Evaluation ---")

    # 1. Benchmark: Daily Chop <= 38.2 Alone
    m_chop38 = base_setup & (df['d1_chop_38_2'] == True).values
    res_chop38 = simulate(m_chop38)
    results['BENCHMARK_CHOP_38_2'] = res_chop38
    print(f"[Benchmark: Chop <= 38.2] Trades: {res_chop38['trades_count']} | WR: {res_chop38['win_rate']}% | PF: {res_chop38['profit_factor']} | PnL: +${res_chop38['net_pnl']} (+{res_chop38['return_pct']}%) | MaxDD: {res_chop38['max_drawdown']}% | Calmar: {res_chop38['calmar_ratio']}")

    # 2. Chop <= 38.2 + 5m TSI <= 0
    m_chop38_tsi = base_setup & (df['d1_chop_38_2'] == True).values & (df['m5_tsi_below_zero'] == True).values
    res_chop38_tsi = simulate(m_chop38_tsi)
    results['CHOP_38_2_x_TSI'] = res_chop38_tsi
    print(f"[Chop <= 38.2 + 5m TSI <= 0] Trades: {res_chop38_tsi['trades_count']} | WR: {res_chop38_tsi['win_rate']}% | PF: {res_chop38_tsi['profit_factor']} | PnL: +${res_chop38_tsi['net_pnl']} (+{res_chop38_tsi['return_pct']}%) | MaxDD: {res_chop38_tsi['max_drawdown']}% | Calmar: {res_chop38_tsi['calmar_ratio']}")

    # 3. Chop <= 38.2 + 1H VAH Cap
    m_chop38_vah = base_setup & (df['d1_chop_38_2'] == True).values & (df['h1_vah_valid'] == True).values
    res_chop38_vah = simulate(m_chop38_vah)
    results['CHOP_38_2_x_VAH'] = res_chop38_vah
    print(f"[Chop <= 38.2 + 1H VAH Cap] Trades: {res_chop38_vah['trades_count']} | WR: {res_chop38_vah['win_rate']}% | PF: {res_chop38_vah['profit_factor']} | PnL: +${res_chop38_vah['net_pnl']} (+{res_chop38_vah['return_pct']}%) | MaxDD: {res_chop38_vah['max_drawdown']}% | Calmar: {res_chop38_vah['calmar_ratio']}")

    # 4. Ultimate Holy Grail Triad: Chop <= 38.2 + 5m TSI <= 0 + 1H VAH Cap
    m_triad_38 = base_setup & (df['d1_chop_38_2'] == True).values & (df['m5_tsi_below_zero'] == True).values & (df['h1_vah_valid'] == True).values
    res_triad_38 = simulate(m_triad_38)
    results['HOLY_GRAIL_TRIAD_CHOP_38_2'] = res_triad_38
    print(f"[HOLY GRAIL TRIAD (Chop 38.2 + TSI + VAH)] Trades: {res_triad_38['trades_count']} | WR: {res_triad_38['win_rate']}% | PF: {res_triad_38['profit_factor']} | PnL: +${res_triad_38['net_pnl']} (+{res_triad_38['return_pct']}%) | MaxDD: {res_triad_38['max_drawdown']}% | Calmar: {res_triad_38['calmar_ratio']}")

    # 5. Balanced Holy Grail Triad: Chop <= 45.0 + 5m TSI <= 0 + 1H VAH Cap
    m_triad_45 = base_setup & (df['d1_chop_45_0'] == True).values & (df['m5_tsi_below_zero'] == True).values & (df['h1_vah_valid'] == True).values
    res_triad_45 = simulate(m_triad_45)
    results['BALANCED_TRIAD_CHOP_45_0'] = res_triad_45
    print(f"[BALANCED TRIAD (Chop 45.0 + TSI + VAH)] Trades: {res_triad_45['trades_count']} | WR: {res_triad_45['win_rate']}% | PF: {res_triad_45['profit_factor']} | PnL: +${res_triad_45['net_pnl']} (+{res_triad_45['return_pct']}%) | MaxDD: {res_triad_45['max_drawdown']}% | Calmar: {res_triad_45['calmar_ratio']}")

    # 6. Compounding Holy Grail Triad: Chop <= 50.0 + 5m TSI <= 0 + 1H VAH Cap
    m_triad_50 = base_setup & (df['d1_chop_50_0'] == True).values & (df['m5_tsi_below_zero'] == True).values & (df['h1_vah_valid'] == True).values
    res_triad_50 = simulate(m_triad_50)
    results['COMPOUNDING_TRIAD_CHOP_50_0'] = res_triad_50
    print(f"[COMPOUNDING TRIAD (Chop 50.0 + TSI + VAH)] Trades: {res_triad_50['trades_count']} | WR: {res_triad_50['win_rate']}% | PF: {res_triad_50['profit_factor']} | PnL: +${res_triad_50['net_pnl']} (+{res_triad_50['return_pct']}%) | MaxDD: {res_triad_50['max_drawdown']}% | Calmar: {res_triad_50['calmar_ratio']}")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_HOLY_GRAIL_UNIFIED_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\n[DONE] Saved Holy Grail Unified results to {out_file}")

if __name__ == '__main__':
    run_holy_grail_test()
