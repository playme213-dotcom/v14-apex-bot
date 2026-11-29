import os
import sys
import time
import json
import pandas as pd
import numpy as np

def calculate_kst(df_5m: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    close = df_5m['close']
    roc1 = 100.0 * (close - close.shift(10)) / (close.shift(10) + 1e-9)
    roc2 = 100.0 * (close - close.shift(15)) / (close.shift(15) + 1e-9)
    roc3 = 100.0 * (close - close.shift(20)) / (close.shift(20) + 1e-9)
    roc4 = 100.0 * (close - close.shift(30)) / (close.shift(30) + 1e-9)
    
    s_roc1 = roc1.rolling(10).mean()
    s_roc2 = roc2.rolling(10).mean()
    s_roc3 = roc3.rolling(10).mean()
    s_roc4 = roc4.rolling(15).mean()
    
    kst = (s_roc1 * 1.0) + (s_roc2 * 2.0) + (s_roc3 * 3.0) + (s_roc4 * 4.0)
    kst_signal = kst.rolling(9).mean()
    return kst, kst_signal

def run_monte_carlo(trades_ret_1x, iterations=10000, initial_equity=10000.0, leverage=3.0):
    n_trades = len(trades_ret_1x)
    if n_trades == 0:
        return {}
    
    scaled_returns = np.array(trades_ret_1x) * leverage
    max_drawdowns = np.empty(iterations, dtype=np.float64)
    final_equities = np.empty(iterations, dtype=np.float64)
    
    rng = np.random.default_rng(seed=42)
    
    for i in range(iterations):
        shuffled = rng.permutation(scaled_returns)
        cum_ret = np.cumprod(1.0 + shuffled)
        eq_curve = initial_equity * cum_ret
        eq_curve = np.insert(eq_curve, 0, initial_equity)
        
        running_max = np.maximum.accumulate(eq_curve)
        drawdowns = (eq_curve - running_max) / running_max
        max_drawdowns[i] = drawdowns.min() * 100.0
        final_equities[i] = eq_curve[-1]
        
    p_ruin_50 = float(np.mean(max_drawdowns <= -50.0) * 100.0)
    p_breach_10 = float(np.mean(max_drawdowns <= -10.0) * 100.0)
    p_breach_15 = float(np.mean(max_drawdowns <= -15.0) * 100.0)
    
    return {
        "trades": n_trades,
        "median_max_dd": round(float(np.median(max_drawdowns)), 2),
        "mean_max_dd": round(float(np.mean(max_drawdowns)), 2),
        "p90_max_dd": round(float(np.percentile(max_drawdowns, 10)), 2),
        "p95_max_dd": round(float(np.percentile(max_drawdowns, 5)), 2),
        "p99_max_dd": round(float(np.percentile(max_drawdowns, 1)), 2),
        "worst_max_dd": round(float(np.min(max_drawdowns)), 2),
        "prob_breach_10pct_dd": round(p_breach_10, 2),
        "prob_breach_15pct_dd": round(p_breach_15, 2),
        "prob_ruin_50pct": round(p_ruin_50, 4),
        "median_final_equity": round(float(np.median(final_equities)), 2),
        "p5_final_equity": round(float(np.percentile(final_equities, 5)), 2),
        "p95_final_equity": round(float(np.percentile(final_equities, 95)), 2)
    }

def main():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year dataset for 5m KST Cross Below Zero Line Monte Carlo: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n = len(df)
    print(f"Loaded {n} bars in {time.time() - t0:.2f}s.")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. 1D
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)

    # 2. 4H
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_valid'] = (df_4h_all['close'] <= df_4h_all['ema20']) & (df_4h_all['ema20'] <= df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= -0.03)

    # 3. 1H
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

    # 4. 15m
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
    df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
    df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_low']) / (df_15m_all['bb_up'] - df_15m_all['bb_low'] + 1e-9)

    hl_range = df_15m_all['high'] - df_15m_all['low']
    mfm = np.where(hl_range > 0, ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (hl_range + 1e-9), 0.0)
    mfv = mfm * df_15m_all['volume']
    df_15m_all['cmf_20'] = mfv.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

    # 5. 5m
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    kst_vals, kst_sig = calculate_kst(df_5m_all)
    df_5m_all['kst'] = kst_vals
    df_5m_all['kst_signal'] = kst_sig
    df_5m_all['kst_prev'] = df_5m_all['kst'].shift(1)
    df_5m_all['kst_cross_below_zero'] = (df_5m_all['kst'] <= 0) & (df_5m_all['kst_prev'] > 0)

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
    df['rolling_vwap'] = rolling_tp_vol / (rolling_vol + 1e-9)
    df['price_below_rolling_vwap'] = df['close'] <= (df['rolling_vwap'] * 1.001)

    # Merge HTF indicators
    d1_shift = df_1d_all[['d1_valid']].shift(1)
    h4_shift = df_4h_all[['h4_valid']].shift(1)
    h1_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    m15_shift = df_15m_all[['bb_pct_b', 'cmf_20']].shift(1)
    m5_shift = df_5m_all[['kst_cross_below_zero', 'vw_slope_std_12_26', 'vw_slope_fast_8_17']].shift(1)

    df = df.merge(d1_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(h4_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(h1_shift, left_on='dt_1h', right_index=True, how='left')
    df = df.merge(m15_shift.add_prefix('m15_'), left_on='dt_15m', right_index=True, how='left')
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
    kst_cross_zero = (df['m5_kst_cross_below_zero'] == True).values

    slope_std = df['m5_vw_slope_std_12_26'].values
    slope_fast = df['m5_vw_slope_fast_8_17'].values
    m15_pct_b = df['m15_bb_pct_b'].values
    m15_cmf = df['m15_cmf_20'].values
    price_below_vwap = (df['price_below_rolling_vwap'] == True).values

    entry_mask = (
        base_cand_valid &
        (slope_std <= 0) &
        (slope_fast <= 0) &
        price_below_vwap &
        (m15_pct_b <= 0.95) &
        (m15_cmf <= 0.08) &
        kst_cross_zero
    )

    # Backtest and extract 1.0x normalized returns per trade
    trades_1x_ret = []
    position = None
    last_exit_idx = -999999
    cooldown_bars = 90

    be_threshold_r = 1.0
    ratchet_thresh_r = 1.5
    ratchet_lock_r = 0.75
    tp1_r = 2.0
    tp2_r = 3.5
    stagnation_bars = 180
    risk_pct_1x = 0.035 / 3.0  # pure 1.0x risk = 1.1667%
    be_buffer = 0.05

    for t in range(25000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            bars_held = t - position['entry_bar']

            if bars_held >= stagnation_bars and not position['tp1_hit']:
                exit_price = cur_c
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['accum_pnl'] += pnl
                trades_1x_ret.append(position['accum_pnl'] / position['entry_equity'])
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
                position['accum_pnl'] += pnl
                trades_1x_ret.append(position['accum_pnl'] / position['entry_equity'])
                last_exit_idx = t
                position = None
                continue

            if not position['tp1_hit'] and cur_l <= position['tp1_price']:
                exit_price = position['tp1_price']
                pnl = (position['entry'] - exit_price) * position['half_size']
                position['accum_pnl'] += pnl
                position['curr_size'] = position['half_size']
                position['tp1_hit'] = True
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)

            if position['tp1_hit'] and cur_l <= position['tp2_price']:
                exit_price = position['tp2_price']
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['accum_pnl'] += pnl
                trades_1x_ret.append(position['accum_pnl'] / position['entry_equity'])
                last_exit_idx = t
                position = None
                continue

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

                    mock_eq = 10000.0
                    risk_capital = mock_eq * risk_pct_1x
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
                        'tp1_hit': False,
                        'accum_pnl': 0.0,
                        'entry_equity': mock_eq
                    }

    print(f"[TRADES EXTRACTED] Total KST Cross Zero Trades: {len(trades_1x_ret)}")
    wins = [r for r in trades_1x_ret if r > 0]
    losses = [r for r in trades_1x_ret if r < 0]
    wr = len(wins) / len(trades_1x_ret) * 100.0 if trades_1x_ret else 0.0
    print(f"Wins: {len(wins)}, Losses: {len(losses)}, Win Rate: {wr:.2f}%")

    tiers = {
        "1.0x": {"name": "1.0x Spot Safe", "multiplier": 1.0},
        "2.5x": {"name": "2.5x Prop Conservative", "multiplier": 2.5},
        "3.0x": {"name": "3.0x Apex Champion", "multiplier": 3.0},
        "5.0x": {"name": "5.0x Max Strike", "multiplier": 5.0}
    }

    results = {}
    for tier_key, tier_info in tiers.items():
        print(f"[MONTE CARLO] Running 10,000 permutations for {tier_info['name']} (mult={tier_info['multiplier']})...")
        res = run_monte_carlo(trades_1x_ret, iterations=10000, initial_equity=10000.0, leverage=tier_info['multiplier'])
        res['tier_name'] = tier_info['name']
        results[tier_key] = res

    output_payload = {
        "monte_carlo_kst_cross_zero_10000_runs": results,
        "model": "5m KST Cross Below Zero Line (PR-114, 100% WR)",
        "total_trades": len(trades_1x_ret),
        "timestamp": pd.Timestamp.now(tz='UTC').isoformat()
    }

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_KST_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(output_payload, f, indent=2)
    print(f"[COMPLETE] Results saved successfully to {out_path} in {time.time() - t0:.2f}s.")

if __name__ == '__main__':
    main()
