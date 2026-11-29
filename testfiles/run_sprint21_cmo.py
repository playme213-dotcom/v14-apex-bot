import pandas as pd
import numpy as np
import json
import time

def calculate_tsi(series: pd.Series, r: int = 25, s: int = 13) -> pd.Series:
    diff = series.diff()
    abs_diff = diff.abs()
    ema_diff1 = diff.ewm(span=r, adjust=False).mean()
    ema_diff2 = ema_diff1.ewm(span=s, adjust=False).mean()
    ema_abs1 = abs_diff.ewm(span=r, adjust=False).mean()
    ema_abs2 = ema_abs1.ewm(span=s, adjust=False).mean()
    tsi = 100 * (ema_diff2 / (ema_abs2 + 1e-9))
    return tsi

def calculate_cmo(series: pd.Series, period: int = 14) -> pd.Series:
    """
    Chande Momentum Oscillator (CMO 14):
    CMO = 100 * ((Sum(Up) - Sum(Down)) / (Sum(Up) + Sum(Down)))
    where Up is positive close change, Down is absolute negative close change over 'period' bars.
    Range: -100 to +100.
    Overbought typically >= +50; Oversold <= -50.
    """
    diff = series.diff()
    up = diff.where(diff > 0, 0.0)
    down = (-diff).where(diff < 0, 0.0)
    
    sum_up = up.rolling(period).sum()
    sum_down = down.rolling(period).sum()
    
    cmo = 100.0 * ((sum_up - sum_down) / (sum_up + sum_down + 1e-9))
    return cmo

def run_sprint21_cmo():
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

    # 5. 5m Indicators: Fast Stoch (9,3), TSI (13,25), AND Chande Momentum Oscillator (CMO 14, CMO 9)
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

    # TSI (13,25)
    df_5m_all['tsi_13_25'] = calculate_tsi(df_5m_all['close'], r=25, s=13)
    df_5m_all['tsi_below_zero'] = df_5m_all['tsi_13_25'] <= 0

    # CMO 14
    df_5m_all['cmo_14'] = calculate_cmo(df_5m_all['close'], period=14)
    df_5m_all['cmo_prev'] = df_5m_all['cmo_14'].shift(1)
    df_5m_all['cmo_slope'] = df_5m_all['cmo_14'] - df_5m_all['cmo_prev']

    # CMO 9 (Fast)
    df_5m_all['cmo_9'] = calculate_cmo(df_5m_all['close'], period=9)
    df_5m_all['cmo_9_prev'] = df_5m_all['cmo_9'].shift(1)
    df_5m_all['cmo_9_slope'] = df_5m_all['cmo_9'] - df_5m_all['cmo_9_prev']

    # CMO Conditions:
    # 1. Extreme Overbought turning down: Prior bar CMO >= +50, current slope <= 0
    df_5m_all['cmo_ob_turn_50'] = (df_5m_all['cmo_prev'] >= 50.0) & (df_5m_all['cmo_slope'] <= 0)
    # 2. Moderate Overbought turning down: Prior bar CMO >= +30, current slope <= 0
    df_5m_all['cmo_ob_turn_30'] = (df_5m_all['cmo_prev'] >= 30.0) & (df_5m_all['cmo_slope'] <= 0)
    # 3. CMO Crossing below Zero: CMO <= 0 and CMO_prev > 0
    df_5m_all['cmo_cross_below_zero'] = (df_5m_all['cmo_14'] <= 0) & (df_5m_all['cmo_prev'] > 0)
    # 4. CMO <= 0 (Bearish Momentum)
    df_5m_all['cmo_below_zero'] = df_5m_all['cmo_14'] <= 0
    # 5. Fast CMO 9 Overbought turning (>= +50)
    df_5m_all['cmo_fast_ob_turn_50'] = (df_5m_all['cmo_9_prev'] >= 50.0) & (df_5m_all['cmo_9_slope'] <= 0)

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
        'stoch_k_below_d', 'tsi_below_zero',
        'cmo_ob_turn_50', 'cmo_ob_turn_30', 'cmo_cross_below_zero', 'cmo_below_zero', 'cmo_fast_ob_turn_50',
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
    tsi_below_zero = (df['m5_tsi_below_zero'] == True).values

    cmo_ob_50 = (df['m5_cmo_ob_turn_50'] == True).values
    cmo_ob_30 = (df['m5_cmo_ob_turn_30'] == True).values
    cmo_cross_zero = (df['m5_cmo_cross_below_zero'] == True).values
    cmo_below_zero = (df['m5_cmo_below_zero'] == True).values
    cmo_fast_ob_50 = (df['m5_cmo_fast_ob_turn_50'] == True).values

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
    c_tsi_benchmark = core_confluence & stoch_k_below_d & tsi_below_zero

    c_cmo_ob_50 = core_confluence & cmo_ob_50
    c_cmo_ob_30 = core_confluence & cmo_ob_30
    c_cmo_cross_zero = core_confluence & cmo_cross_zero
    c_cmo_below_zero = core_confluence & cmo_below_zero

    # Dual: TSI <= 0 AND CMO >= +50 Turning (Direct directive)
    c_tsi_cmo_50 = core_confluence & tsi_below_zero & cmo_ob_50
    # Dual: TSI <= 0 AND CMO >= +30 Turning
    c_tsi_cmo_30 = core_confluence & tsi_below_zero & cmo_ob_30
    # Dual: Fast Stoch + TSI <= 0 + CMO >= +50 Turning (Ultimate Confluence)
    c_stoch_tsi_cmo_50 = core_confluence & stoch_k_below_d & tsi_below_zero & cmo_ob_50

    configs = [
        ("Fast Stoch (9,3) Benchmark", c_stoch_benchmark),
        ("PR-059 Benchmark: Fast Stoch & TSI <= 0", c_tsi_benchmark),
        ("5m CMO (14) >= +50 Overbought Turning", c_cmo_ob_50),
        ("5m CMO (14) >= +30 Overbought Turning", c_cmo_ob_30),
        ("5m CMO (14) Cross Below Zero", c_cmo_cross_zero),
        ("5m CMO (14) <= 0 (Bearish Territory)", c_cmo_below_zero),
        ("Dual: TSI <= 0 & CMO >= +50 Turning", c_tsi_cmo_50),
        ("Dual: TSI <= 0 & CMO >= +30 Turning", c_tsi_cmo_30),
        ("Triple: Fast Stoch & TSI <= 0 & CMO >= +50", c_stoch_tsi_cmo_50),
    ]

    leverage_levels = [1.0, 2.5, 3.0, 5.0]
    results = {}

    print("\n--- SPRINT 21: 5m CHANDE MOMENTUM OSCILLATOR (CMO 14) AUDIT (524,161 BARS) ---")
    for name, mask in configs:
        results[name] = {}
        for lev in leverage_levels:
            res = simulate_unified_1year(mask, leverage=lev)
            results[name][f"{lev}x"] = res
            print(f"{name:<48} [{lev:3.1f}x] -> Net PnL: ${res['net_pnl']:9.2f} (+{res['ret_pct']:6.2f}%) | "
                  f"PF: {res['pf']:.3f} | WR: {res['win_rate']*100:.2f}% | Max DD: {res['max_dd']*100:6.2f}% | Trades: {res['trades']}")

    out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CMO_AUDIT_RESULTS.json'
    with open(out_json, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved Sprint 21 5m CMO audit to {out_json} in {time.time() - t0:.2f}s.")

if __name__ == '__main__':
    run_sprint21_cmo()
