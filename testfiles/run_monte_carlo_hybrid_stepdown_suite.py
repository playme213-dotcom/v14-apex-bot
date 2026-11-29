import pandas as pd
import numpy as np
import json
import time

def compute_historical_volatility(close_series, period=20):
    log_returns = np.log(close_series / close_series.shift(1))
    daily_vol = log_returns.rolling(period).std()
    annualized_hv = daily_vol * np.sqrt(365) * 100.0
    return annualized_hv

def run_monte_carlo_hybrid(trades_data, iterations=10000, initial_equity=10000.0, stepdown_trigger=-0.05, stepdown_leverage=1.5, base_leverage=3.0):
    """
    Simulates sequential dynamic drawdown step-down under randomized trade permutations:
    - Base risk is scaled by base_leverage (e.g. 3.0x -> 3.5% base risk, so multiplier=base_leverage/3.0 if trades are normalized to 3.0x).
    - If current peak-to-trough drawdown <= stepdown_trigger (e.g. -5.0%), leverage steps down to stepdown_leverage (e.g. 1.5x, halving risk).
    - Once equity recovers to new high-water mark (DD = 0%), leverage returns to base_leverage.
    """
    n_trades = len(trades_data)
    if n_trades == 0:
        return {}
    
    # trades_data contains normalized 1.0x trade returns (i.e. percentage return on equity per trade at 1.0x)
    returns_arr = np.array(trades_data)
    
    max_drawdowns = np.empty(iterations, dtype=np.float64)
    final_equities = np.empty(iterations, dtype=np.float64)
    stepdown_trade_counts = np.empty(iterations, dtype=np.int32)
    
    rng = np.random.default_rng(seed=42)
    
    for i in range(iterations):
        shuffled = rng.permutation(returns_arr)
        equity = initial_equity
        peak = initial_equity
        in_stepdown = False
        stepdown_cnt = 0
        min_dd = 0.0
        
        for r in shuffled:
            # Check DD from peak
            current_dd = (equity - peak) / peak
            if current_dd <= stepdown_trigger:
                in_stepdown = True
            elif equity >= peak:
                in_stepdown = False
                
            active_lev = stepdown_leverage if in_stepdown else base_leverage
            if in_stepdown:
                stepdown_cnt += 1
                
            # Trade return scaled by active leverage
            trade_pct = r * active_lev
            equity *= (1.0 + trade_pct)
            
            if equity > peak:
                peak = equity
                in_stepdown = False
                
            dd = (equity - peak) / peak
            if dd < min_dd:
                min_dd = dd
                
        max_drawdowns[i] = min_dd * 100.0
        final_equities[i] = equity
        stepdown_trade_counts[i] = stepdown_cnt
        
    p_ruin_50 = float(np.mean(max_drawdowns <= -50.0) * 100.0)
    p_breach_15 = float(np.mean(max_drawdowns <= -15.0) * 100.0)
    p_breach_10 = float(np.mean(max_drawdowns <= -10.0) * 100.0)
    
    return {
        "trades": n_trades,
        "base_leverage": base_leverage,
        "stepdown_leverage": stepdown_leverage,
        "stepdown_trigger_pct": stepdown_trigger * 100.0,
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
        "p95_final_equity": round(float(np.percentile(final_equities, 95)), 2),
        "median_stepdown_trades": int(np.median(stepdown_trade_counts))
    }

def main():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset for Hybrid HV < 80% + Dynamic Step-Down Monte Carlo: {csv_path}...")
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

    # Compute Daily HV(20)
    df_1d_all['hv20'] = compute_historical_volatility(df_1d_all['close'], 20)
    df_1d_all['d1_hv_lt_80'] = df_1d_all['d1_valid'] & (df_1d_all['hv20'] <= 80.0)

    # 2. PR-043 4H setup base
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
    plus_di_1h = 100 * (pd.Series(plus_dm_1h, index=df_1h_all.index).rolling(14).mean() / atr14)
    minus_di_1h = 100 * (pd.Series(minus_dm_1h, index=df_1h_all.index).rolling(14).mean() / atr14)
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

    # Shift HTF tables
    d1_shift = df_1d_all[['d1_hv_lt_80']].shift(1)
    h4_shift = df_4h_all[['h4_champion']].shift(1)
    h1_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    m5_shift = df_5m_all[['stoch_k_below_d', 'vw_macd_slope']].shift(1)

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

    entry_mask = (
        (df['d1_hv_lt_80'] == True) &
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

    # Extract 1.0x normalized returns per trade
    trades_r_pct = []
    position = None
    last_exit_idx = -999999
    cooldown_bars = 90
    be_threshold_r = 1.0
    tp1_r = 2.0
    tp2_r = 3.5
    be_buffer = 0.05
    risk_pct = 0.035 / 3.0  # pure 1.0x risk (1.1667%)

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
                rem_size = position['curr_size']
                rem_pnl = (position['entry'] - exit_price) * rem_size
                total_pnl = position['accum_pnl'] + rem_pnl
                pct_return = total_pnl / position['entry_equity']
                trades_r_pct.append(pct_return)
                last_exit_idx = t
                position = None
                continue

            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                tp1_pct = position['tp1_ratio']
                close_size = position['init_size'] * tp1_pct
                pnl = (position['entry'] - position['tp1']) * close_size
                position['accum_pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - be_buffer * position['sl_dist']

            elif position['tp1_hit'] and cur_l <= position['tp2']:
                rem_size = position['curr_size']
                pnl = (position['entry'] - position['tp2']) * rem_size
                total_pnl = position['accum_pnl'] + pnl
                pct_return = total_pnl / position['entry_equity']
                trades_r_pct.append(pct_return)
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

                mock_equity = 10000.0
                risk_dollars = mock_equity * risk_pct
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
                    'accum_pnl': 0.0,
                    'entry_equity': mock_equity,
                    'tp1': round(entry_price - tp1_r * sl_dist, 2),
                    'tp2': round(entry_price - tp2_r * sl_dist, 2),
                    'tp1_hit': False,
                    'be_active': False,
                    'runner_trailed': False,
                    'tp1_ratio': tp1_ratio
                }

    print(f"[TRADES] 1.0x normalized trades extracted: {len(trades_r_pct)}")

    # Configurations to test in Monte Carlo:
    # 1. 3.0x Static Baseline (no stepdown)
    # 2. 3.0x -> 1.5x at -5.0% DD (Coordinator primary target)
    # 3. 3.0x -> 1.5x at -4.0% DD
    # 4. 3.0x -> 1.0x at -5.0% DD (Aggressive de-risking)
    # 5. 2.5x -> 1.25x at -5.0% DD (Prop firm ultimate)
    # 6. 1.0x Spot Safe -> 0.5x at -3.0% DD

    configs = {
        "3.0x_static_baseline": {
            "name": "3.0x Constant Baseline",
            "base_lev": 3.0,
            "step_lev": 3.0,
            "trigger": -0.05
        },
        "3.0x_to_1.5x_at_neg5pct": {
            "name": "3.0x with -5% DD -> 1.5x Step-Down (Champion)",
            "base_lev": 3.0,
            "step_lev": 1.5,
            "trigger": -0.05
        },
        "3.0x_to_1.5x_at_neg4pct": {
            "name": "3.0x with -4% DD -> 1.5x Step-Down",
            "base_lev": 3.0,
            "step_lev": 1.5,
            "trigger": -0.04
        },
        "3.0x_to_1.0x_at_neg5pct": {
            "name": "3.0x with -5% DD -> 1.0x Ultra De-risk",
            "base_lev": 3.0,
            "step_lev": 1.0,
            "trigger": -0.05
        },
        "2.5x_to_1.25x_at_neg5pct": {
            "name": "2.5x Prop Firm with -5% DD -> 1.25x Step-Down",
            "base_lev": 2.5,
            "step_lev": 1.25,
            "trigger": -0.05
        },
        "1.0x_to_0.5x_at_neg3pct": {
            "name": "1.0x Spot Safe with -3% DD -> 0.5x Step-Down",
            "base_lev": 1.0,
            "step_lev": 0.5,
            "trigger": -0.03
        }
    }

    results = {}
    for c_id, conf in configs.items():
        print(f"[RUNNING] 10,000 iterations for {conf['name']}...")
        res = run_monte_carlo_hybrid(
            trades_r_pct,
            iterations=10000,
            initial_equity=10000.0,
            stepdown_trigger=conf['trigger'],
            stepdown_leverage=conf['step_lev'],
            base_leverage=conf['base_lev']
        )
        res['config_name'] = conf['name']
        results[c_id] = res

    output_payload = {
        "monte_carlo_hybrid_stepdown_10000_runs": results,
        "model": "Daily Annualized HV(20) < 80% + Dynamic Drawdown Step-Down",
        "total_trades": len(trades_r_pct),
        "timestamp": pd.Timestamp.now(tz='UTC').isoformat()
    }

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_HYBRID_STEPDOWN_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(output_payload, f, indent=2)
    print(f"[COMPLETE] Hybrid Monte Carlo audit written to {out_path} in {time.time() - t0:.2f}s.")

if __name__ == '__main__':
    main()
