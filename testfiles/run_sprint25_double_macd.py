import pandas as pd
import numpy as np
import json
import time

def calculate_macd(series: pd.Series, fast: int, slow: int, signal: int):
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    sig_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - sig_line
    return macd_line, sig_line, hist

def calculate_normalized_macd(hist: pd.Series, lookback: int = 50) -> pd.Series:
    roll_mean = hist.rolling(lookback).mean()
    roll_std = hist.rolling(lookback).std()
    z_score = (hist - roll_mean) / (roll_std + 1e-9)
    return z_score

def run_sprint25_double_macd():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n_total = len(df)
    print(f"Loaded {n_total} bars in {time.time() - t0:.2f}s.")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. Macro 1D Table
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    tr1_d = df_1d_all['high'] - df_1d_all['low']
    tr2_d = (df_1d_all['high'] - df_1d_all['close'].shift(1)).abs()
    tr3_d = (df_1d_all['low'] - df_1d_all['close'].shift(1)).abs()
    tr_d = pd.concat([tr1_d, tr2_d, tr3_d], axis=1).max(axis=1)
    df_1d_all['atr14'] = tr_d.rolling(14).mean()
    df_1d_all['atr14_ma30'] = df_1d_all['atr14'].rolling(30).mean()
    df_1d_all['atr_breaker_ok'] = df_1d_all['atr14'] <= (1.25 * df_1d_all['atr14_ma30'])
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0) & df_1d_all['atr_breaker_ok']

    # 2. 4H Momentum Table (Slope <= -0.03)
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_valid'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= -0.03)

    # 3. 1H Structure Table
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

    # 4. 15m Bollinger %b, CMF
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
    df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
    df_15m_all['bb_upper'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_lower'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_lower']) / (df_15m_all['bb_upper'] - df_15m_all['bb_lower'] + 1e-9)
    mf_mult = ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (df_15m_all['high'] - df_15m_all['low'] + 1e-9)
    mf_vol = mf_mult * df_15m_all['volume']
    df_15m_all['cmf_20'] = mf_vol.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

    # 5. 5m Indicators: Fast Stoch (9,3) AND 5m Normalized Double MACD (Fast 6/13 + Slow 12/26)
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

    # Fast MACD (6, 13, 5)
    _, _, fast_hist = calculate_macd(df_5m_all['close'], fast=6, slow=13, signal=5)
    df_5m_all['fast_macd_hist'] = fast_hist
    df_5m_all['fast_macd_slope'] = fast_hist - fast_hist.shift(1)
    df_5m_all['fast_zscore'] = calculate_normalized_macd(fast_hist, lookback=50)

    # Slow MACD (12, 26, 9)
    _, _, slow_hist = calculate_macd(df_5m_all['close'], fast=12, slow=26, signal=9)
    df_5m_all['slow_macd_hist'] = slow_hist
    df_5m_all['slow_macd_slope'] = slow_hist - slow_hist.shift(1)
    df_5m_all['slow_zscore'] = calculate_normalized_macd(slow_hist, lookback=50)

    # Double MACD Conditions:
    # 1. Slope Confluence: Both Fast (6/13) and Slow (12/26) MACD histogram slopes <= 0
    df_5m_all['double_macd_slope_down'] = (df_5m_all['fast_macd_slope'] <= 0) & (df_5m_all['slow_macd_slope'] <= 0)

    # 2. Dual Zero Line Confluence: Both Fast and Slow histograms <= 0
    df_5m_all['double_macd_neg'] = (df_5m_all['fast_macd_hist'] <= 0) & (df_5m_all['slow_macd_hist'] <= 0)

    # 3. Fast Overbought Turn + Slow Negative: Fast Z-score was >= +1.0 and now turning down, while Slow MACD <= 0
    df_5m_all['fast_ob_slow_neg'] = (df_5m_all['fast_zscore'].shift(1) >= 1.0) & (df_5m_all['fast_macd_slope'] <= 0) & (df_5m_all['slow_macd_hist'] <= 0)

    # 4. Normalized Dual Slope Confluence: (Fast Z-Score slope <= 0) and (Slow Z-Score slope <= 0)
    fast_z_slope = df_5m_all['fast_zscore'] - df_5m_all['fast_zscore'].shift(1)
    slow_z_slope = df_5m_all['slow_zscore'] - df_5m_all['slow_zscore'].shift(1)
    df_5m_all['dual_z_slope_down'] = (fast_z_slope <= 0) & (slow_z_slope <= 0)

    # 5. Dual Bearish Cascade: Both Z-scores <= 0 and both slopes <= 0
    df_5m_all['dual_z_neg_and_down'] = (df_5m_all['fast_zscore'] <= 0) & (df_5m_all['slow_zscore'] <= 0) & (df_5m_all['fast_macd_slope'] <= 0) & (df_5m_all['slow_macd_slope'] <= 0)

    # Dual VW-MACD
    vp = df_5m_all['close'] * df_5m_all['volume']
    vol = df_5m_all['volume']
    fast_vp_12 = vp.ewm(span=12, adjust=False).mean()
    fast_v_12 = vol.ewm(span=12, adjust=False).mean()
    slow_vp_26 = vp.ewm(span=26, adjust=False).mean()
    slow_v_26 = vol.ewm(span=26, adjust=False).mean()
    vw_macd_12_26 = (fast_vp_12 / (fast_v_12 + 1e-9)) - (slow_vp_26 / (slow_v_26 + 1e-9))
    vw_sig_12_26 = vw_macd_12_26.ewm(span=9, adjust=False).mean()
    vw_hist_12_26 = vw_macd_12_26 - vw_sig_12_26
    df_5m_all['vw_slope_std_12_26'] = vw_hist_12_26 - vw_hist_12_26.shift(1)

    fast_vp_8 = vp.ewm(span=8, adjust=False).mean()
    fast_v_8 = vol.ewm(span=8, adjust=False).mean()
    slow_vp_17 = vp.ewm(span=17, adjust=False).mean()
    slow_v_17 = vol.ewm(span=17, adjust=False).mean()
    vw_macd_8_17 = (fast_vp_8 / (fast_v_8 + 1e-9)) - (slow_vp_17 / (slow_v_17 + 1e-9))
    vw_sig_8_17 = vw_macd_8_17.ewm(span=9, adjust=False).mean()
    vw_hist_8_17 = vw_macd_8_17 - vw_sig_8_17
    df_5m_all['vw_slope_fast_8_17'] = vw_hist_8_17 - vw_hist_8_17.shift(1)

    # 6. Continuous Rolling 24h VWAP on 1m
    df['typical_price'] = (df['high'] + df['low'] + df['close']) / 3.0
    df['tp_vol'] = df['typical_price'] * df['volume']
    rolling_tp_vol = df['tp_vol'].rolling(1440).sum()
    rolling_vol = df['volume'].rolling(1440).sum()
    df['rolling_24h_vwap'] = rolling_tp_vol / (rolling_vol + 1e-9)
    df['price_below_rolling_vwap'] = df['close'] <= (df['rolling_24h_vwap'] * 1.001)

    # Shift HTF tables
    df_1d_shift = df_1d_all[['d1_valid']].shift(1)
    df_4h_shift = df_4h_all[['h4_valid']].shift(1)
    df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    df_15m_shift = df_15m_all[['bb_pct_b', 'cmf_20']].shift(1)
    df_5m_shift = df_5m_all[[
        'stoch_k_below_d',
        'double_macd_slope_down', 'double_macd_neg', 'fast_ob_slow_neg',
        'dual_z_slope_down', 'dual_z_neg_and_down',
        'vw_slope_std_12_26', 'vw_slope_fast_8_17'
    ]].shift(1)

    df = df.merge(df_1d_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(df_4h_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(df_1h_shift, left_on='dt_1h', right_index=True, how='left')
    df = df.merge(df_15m_shift.add_prefix('m15_'), left_on='dt_15m', right_index=True, how='left')
    df = df.merge(df_5m_shift.add_prefix('m5_'), left_on='dt_5m', right_index=True, how='left')

    df['vol_ma20'] = df['volume'].rolling(20).mean()
    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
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
        sweep_ok &
        (df['adx'] >= 22)
    ).values

    atr_1h_arr = df['atr'].fillna(0.50).values
    stoch_k_below_d = (df['m5_stoch_k_below_d'] == True).values

    d_slope_down = (df['m5_double_macd_slope_down'] == True).values
    d_neg = (df['m5_double_macd_neg'] == True).values
    fast_ob_slow_neg = (df['m5_fast_ob_slow_neg'] == True).values
    d_z_slope_down = (df['m5_dual_z_slope_down'] == True).values
    d_z_neg_down = (df['m5_dual_z_neg_and_down'] == True).values

    slope_std = df['m5_vw_slope_std_12_26'].values
    slope_fast = df['m5_vw_slope_fast_8_17'].values

    m15_pct_b = df['m15_bb_pct_b'].values
    m15_cmf = df['m15_cmf_20'].values
    price_below_vwap = (df['price_below_rolling_vwap'] == True).values

    core_confluence = (
        base_cand_valid &
        (slope_std <= 0) &
        (slope_fast <= 0) &
        price_below_vwap &
        (m15_pct_b <= 0.95) &
        (m15_cmf <= 0.08)
    )

    def simulate_unified_1year(entry_mask, leverage=3.0, risk_pct=0.035, be_buffer=0.05):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_idx = -999999
        cooldown_bars = 90

        be_threshold_r = 1.0
        ratchet_thresh_r = 1.5
        ratchet_lock_r = 0.75
        tp1_r = 2.0
        tp2_r = 3.5
        stagnation_bars = 180

        for t in range(25000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            # 1. Active Position Management
            if position is not None:
                bars_held = t - position['entry_bar']

                if bars_held >= stagnation_bars and not position['tp1_hit']:
                    exit_price = cur_c
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    last_exit_idx = t
                    position = None
                    continue

                best_r = (position['entry'] - cur_l) / position['sl_dist']

                if best_r >= ratchet_thresh_r and not position['ratchet_locked']:
                    position['stop_loss'] = position['entry'] - (position['sl_dist'] * ratchet_lock_r)
                    position['ratchet_locked'] = True
                elif best_r >= be_threshold_r and not position['be_activated']:
                    position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)
                    position['be_activated'] = True

                if cur_h >= position['stop_loss']:
                    exit_price = position['stop_loss']
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    last_exit_idx = t
                    position = None
                    continue

                if not position['tp1_hit'] and cur_l <= position['tp1_price']:
                    exit_price = position['tp1_price']
                    pnl = (position['entry'] - exit_price) * position['half_size']
                    equity += pnl
                    trades.append(pnl)
                    position['curr_size'] = position['half_size']
                    position['tp1_hit'] = True
                    position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)

                if position['tp1_hit'] and cur_l <= position['tp2_price']:
                    exit_price = position['tp2_price']
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    last_exit_idx = t
                    position = None
                    continue

            # 2. Entry Logic
            if position is None:
                if (t - last_exit_idx) >= cooldown_bars:
                    if entry_mask[t]:
                        entry_price = cur_c
                        local_swing_high = np.max(highs[max(0, t - 15):t + 1])
                        sl_dist = local_swing_high - entry_price

                        atr_1h = atr_1h_arr[t]
                        if sl_dist < 0.25 * atr_1h or sl_dist > 2.5 * atr_1h:
                            sl_dist = 0.8 * atr_1h

                        stop_loss = entry_price + sl_dist
                        tp1_price = entry_price - (sl_dist * tp1_r)
                        tp2_price = entry_price - (sl_dist * tp2_r)

                        risk_capital = equity * risk_pct * leverage
                        pos_size = risk_capital / sl_dist

                        position = {
                            'entry': entry_price,
                            'curr_size': pos_size,
                            'half_size': pos_size * 0.5,
                            'sl_dist': sl_dist,
                            'stop_loss': stop_loss,
                            'tp1_price': tp1_price,
                            'tp2_price': tp2_price,
                            'entry_bar': t,
                            'be_activated': False,
                            'ratchet_locked': False,
                            'tp1_hit': False
                        }

        # Calculate metrics
        trades_arr = np.array(trades)
        if len(trades_arr) == 0:
            return {'trades': 0, 'win_rate': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'net_pnl': 0.0, 'ret_pct': 0.0}

        wins = trades_arr[trades_arr > 0]
        losses = trades_arr[trades_arr < 0]
        gross_win = np.sum(wins) if len(wins) > 0 else 0.0
        gross_loss = np.abs(np.sum(losses)) if len(losses) > 0 else 1e-9

        pf = gross_win / gross_loss
        wr = len(wins) / len(trades_arr)
        net_pnl = equity - starting_balance
        ret_pct = (net_pnl / starting_balance) * 100.0

        cum_equity = np.cumsum(trades_arr) + starting_balance
        peak = np.maximum.accumulate(cum_equity)
        drawdowns = (cum_equity - peak) / peak
        max_dd = np.min(drawdowns)

        return {
            'trades': int(len(trades_arr)),
            'win_rate': float(wr),
            'pf': float(pf),
            'max_dd': float(max_dd),
            'net_pnl': float(net_pnl),
            'ret_pct': float(ret_pct)
        }

    c_stoch_benchmark = core_confluence & stoch_k_below_d
    c_double_slope = core_confluence & d_slope_down
    c_double_neg = core_confluence & d_neg
    c_fast_ob_slow_neg = core_confluence & fast_ob_slow_neg
    c_dual_z_neg = core_confluence & d_z_neg_down
    c_dual_stoch_double_slope = core_confluence & stoch_k_below_d & d_slope_down
    c_dual_stoch_double_neg = core_confluence & stoch_k_below_d & d_neg

    configs = [
        ("Fast Stoch (9,3) Benchmark", c_stoch_benchmark),
        ("5m Double MACD (6/13 + 12/26) Slopes <= 0", c_double_slope),
        ("5m Double MACD Both Histograms <= 0", c_double_neg),
        ("Fast MACD Z-Score >= +1.0 Turn & Slow MACD <= 0", c_fast_ob_slow_neg),
        ("Dual MACD Z-Scores <= 0 & Slopes <= 0", c_dual_z_neg),
        ("Dual: Fast Stoch & Double MACD Slopes <= 0", c_dual_stoch_double_slope),
        ("Dual: Fast Stoch & Double MACD Histograms <= 0", c_dual_stoch_double_neg),
    ]

    leverage_levels = [1.0, 2.5, 3.0, 5.0]
    results = {}

    print("\n--- SPRINT 25: 5m NORMALIZED DOUBLE MACD (6/13 + 12/26) AUDIT (524,161 BARS) ---")
    for name, mask in configs:
        results[name] = {}
        for lev in leverage_levels:
            res = simulate_unified_1year(mask, leverage=lev)
            results[name][f"{lev}x"] = res
            print(f"{name:<50} [{lev:3.1f}x] -> Net PnL: ${res['net_pnl']:9.2f} (+{res['ret_pct']:6.2f}%) | "
                  f"PF: {res['pf']:.3f} | WR: {res['win_rate']*100:.2f}% | Max DD: {res['max_dd']*100:6.2f}% | Trades: {res['trades']}")

    out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DOUBLE_MACD_RESULTS.json'
    with open(out_json, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved Sprint 25 5m Double MACD audit to {out_json} in {time.time() - t0:.2f}s.")

if __name__ == '__main__':
    run_sprint25_double_macd()
