import pandas as pd
import numpy as np
import json
import time
import os

def compute_historical_volatility(close_series, period=20):
    log_returns = np.log(close_series / close_series.shift(1))
    daily_vol = log_returns.rolling(period).std()
    annualized_hv = daily_vol * np.sqrt(365) * 100.0  # Crypto trades 365 days/year
    return annualized_hv

def compute_chande_kroll_stop(df_daily, p=10, x=1.5, q=9):
    """
    Chande Kroll Stop:
    1. Intermediate Stop:
       First High Stop = Highest(High, p) - x * ATR(p)
       First Low Stop = Lowest(Low, p) + x * ATR(p)
    2. Final Stop (smoothed over q periods):
       Stop Long = Highest(First High Stop, q)
       Stop Short = Lowest(First Low Stop, q)
    For short positions, we test whether Close <= Stop Short (i.e. trend is downward / below stop).
    Also test Stop High = Lowest(Highest(High, p) + x * ATR(p), q) (Standard Chande Kroll Short Stop).
    Let's calculate both standard definitions:
    Standard Tushar Chande / Stanley Kroll definition:
    - High_p = Highest(High, p)
    - Low_p = Lowest(Low, p)
    - ATR_p = ATR(p)
    - First Stop Short = Low_p + x * ATR_p
    - Stop Short = Lowest(First Stop Short, q)
    Alternative Short Ceiling:
    - First High Ceiling = High_p + x * ATR_p
    - High Ceiling = Highest(First High Ceiling, q)
    """
    high = df_daily['high']
    low = df_daily['low']
    close = df_daily['close']

    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(p).mean()

    high_p = high.rolling(p).max()
    low_p = low.rolling(p).min()

    # Standard Chande Kroll Short Stop
    first_stop_short = low_p + x * atr
    stop_short = first_stop_short.rolling(q).min()

    first_stop_long = high_p - x * atr
    stop_long = first_stop_long.rolling(q).max()

    return stop_short, stop_long

def run_daily_chande_kroll_test():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset for Daily Chande Kroll Stop Evaluation: {csv_path}...")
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

    # Daily Close HV(20) PR-068 benchmark
    df_1d_all['close_hv20'] = compute_historical_volatility(df_1d_all['close'], 20)
    df_1d_all['d1_close_hv_lt_80'] = df_1d_all['d1_valid'] & (df_1d_all['close_hv20'] <= 80.0)

    # Compute Daily Chande Kroll Stop (10, 1.5, 9)
    stop_short_15, stop_long_15 = compute_chande_kroll_stop(df_1d_all, p=10, x=1.5, q=9)
    stop_short_10, stop_long_10 = compute_chande_kroll_stop(df_1d_all, p=10, x=1.0, q=9)
    stop_short_20, stop_long_20 = compute_chande_kroll_stop(df_1d_all, p=10, x=2.0, q=9)

    df_1d_all['stop_short_15'] = stop_short_15
    df_1d_all['stop_short_10'] = stop_short_10
    df_1d_all['stop_short_20'] = stop_short_20

    # Conditions to test:
    # 1. Close <= Chande Kroll Stop Short (1.5x)
    # 2. Close <= Chande Kroll Stop Short (1.0x)
    # 3. Close <= Chande Kroll Stop Short (2.0x)
    # 4. Pure Chande Kroll (replacing EMA20)
    df_1d_all['d1_ck_le_15'] = df_1d_all['d1_valid'] & (df_1d_all['close'] <= df_1d_all['stop_short_15'])
    df_1d_all['d1_ck_gt_15'] = df_1d_all['d1_valid'] & (df_1d_all['close'] > df_1d_all['stop_short_15'])
    df_1d_all['d1_ck_le_10'] = df_1d_all['d1_valid'] & (df_1d_all['close'] <= df_1d_all['stop_short_10'])
    df_1d_all['d1_ck_le_20'] = df_1d_all['d1_valid'] & (df_1d_all['close'] <= df_1d_all['stop_short_20'])
    df_1d_all['d1_pure_ck_15'] = (df_1d_all['close'] <= df_1d_all['stop_short_15'])

    # 2. 4H HTF Indicators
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
    up_move_1h = df_1h_all['high'] - df_1h_all['high'].shift(1)
    down_move_1h = df_1h_all['low'].shift(1) - df_1h_all['low']
    plus_dm_1h = np.where((up_move_1h > down_move_1h) & (up_move_1h > 0), up_move_1h, 0.0)
    minus_dm_1h = np.where((down_move_1h > up_move_1h) & (down_move_1h > 0), down_move_1h, 0.0)
    plus_di_1h = 100 * (pd.Series(plus_dm_1h, index=df_1h_all.index).rolling(14).mean() / (atr14 + 1e-9))
    minus_di_1h = 100 * (pd.Series(minus_dm_1h, index=df_1h_all.index).rolling(14).mean() / (atr14 + 1e-9))
    dx_1h = 100 * ((plus_di_1h - minus_di_1h).abs() / (plus_di_1h + minus_di_1h + 1e-9))
    df_1h_all['adx'] = dx_1h.rolling(14).mean()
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

    # Zero-lookahead shift of HTF series
    d1_cols = [c for c in df_1d_all.columns if 'ck' in c or 'hv' in c]
    d1_shift = df_1d_all[d1_cols + ['d1_valid']].shift(1)
    h4_shift = df_4h_all[['h4_champion']].shift(1)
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

                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    last_exit_idx = t
                    position = None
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
                    position = {
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'init_size': pos_size,
                        'curr_size': pos_size,
                        'tp1': entry_price - tp1_r * sl_dist,
                        'tp2': entry_price - tp2_r * sl_dist,
                        'tp1_ratio': 0.50,
                        'tp1_hit': False,
                        'be_active': False,
                        'runner_trailed': False
                    }

        if not trades:
            return {
                'trades_count': 0, 'winning_trades': 0, 'losing_trades': 0,
                'win_rate': 0.0, 'profit_factor': 0.0, 'net_pnl': 0.0,
                'ending_capital': starting_balance, 'return_pct': 0.0,
                'max_drawdown': 0.0, 'calmar_ratio': 0.0
            }

        wins = [p for p in trades if p > 0]
        losses = [abs(p) for p in trades if p <= 0]
        gross_profit = sum(wins)
        gross_loss = sum(losses)

        peak = starting_balance
        max_dd = 0.0
        running = starting_balance
        for p in trades:
            running += p
            if running > peak:
                peak = running
            dd = (running - peak) / peak * 100.0
            if dd < max_dd:
                max_dd = dd

        net_pnl = equity - starting_balance
        ret_pct = (net_pnl / starting_balance) * 100.0
        calmar = (ret_pct / abs(max_dd)) if max_dd < 0 else 0.0
        pf = (gross_profit / gross_loss) if gross_loss > 0 else 99.0

        return {
            'trades_count': len(trades),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'win_rate': round(len(wins) / len(trades) * 100.0, 2),
            'profit_factor': round(pf, 3),
            'net_pnl': round(net_pnl, 2),
            'ending_capital': round(equity, 2),
            'return_pct': round(ret_pct, 2),
            'max_drawdown': round(max_dd, 2),
            'calmar_ratio': round(calmar, 2)
        }

    # Experiments
    experiments = {
        'PR068_BENCHMARK_CLOSE_HV_LT_80': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_close_hv_lt_80'] == True)
        ).values,
        'NO_VOL_FILTER_BASE': (
            base_setup &
            (df['d1_valid'] == True)
        ).values,
        'DAILY_CHANDE_KROLL_15_DIRECTIVE': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_ck_le_15'] == True)
        ).values,
        'DAILY_CHANDE_KROLL_15_DISALLOWED': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_ck_gt_15'] == True)
        ).values,
        'DAILY_CHANDE_KROLL_10_TIGHT': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_ck_le_10'] == True)
        ).values,
        'DAILY_CHANDE_KROLL_20_LOOSE': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_ck_le_20'] == True)
        ).values,
        'PURE_CHANDE_KROLL_REPLACE_EMA20': (
            base_setup &
            (df['d1_pure_ck_15'] == True)
        ).values,
        'CONFLUENCE_CHANDE_KROLL_15_AND_HV_LT_80': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_ck_le_15'] == True) &
            (df['d1_close_hv_lt_80'] == True)
        ).values,
        'CONFLUENCE_CHANDE_KROLL_20_AND_HV_LT_80': (
            base_setup &
            (df['d1_valid'] == True) &
            (df['d1_ck_le_20'] == True) &
            (df['d1_close_hv_lt_80'] == True)
        ).values
    }

    results = {}
    print("\n[SIMULATION] Executing Daily Chande Kroll Stop audit across 524,161 1m bars...")
    for name, mask in experiments.items():
        res = simulate(mask)
        results[name] = res
        print(f"[{name}] Trades: {res['trades_count']} | WR: {res['win_rate']}% | PF: {res['profit_factor']} | Return: {res['return_pct']}% | PnL: ${res['net_pnl']} | Max DD: {res['max_drawdown']}% | Calmar: {res['calmar_ratio']}")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_CHANDE_KROLL_RESULTS.json'
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    with open(out_file, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\n[DONE] Results saved to {out_file} in {time.time() - t0:.2f}s.")

if __name__ == '__main__':
    run_daily_chande_kroll_test()
