import pandas as pd
import numpy as np
import bisect
import json
import time

def run_sprint8_regime_adaptive_leverage():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[SPRINT 8 LEVERAGE SPECIALIST] Loading 1-Year dataset from {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n_bars = len(df)

    def calculate_ema_arr(series, span):
        return series.ewm(span=span, adjust=False).mean().values

    def calculate_atr_arr(high, low, close, period=14):
        tr1 = high - low
        tr2 = (high - close.shift(1)).abs()
        tr3 = (low - close.shift(1)).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.rolling(period).mean().values

    def calculate_adx_arr(high, low, close, period=14):
        tr1 = high - low
        tr2 = (high - close.shift(1)).abs()
        tr3 = (low - close.shift(1)).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(period).mean()
        up = high - high.shift(1)
        down = low.shift(1) - low
        plus_dm = np.where((up > down) & (up > 0), up, 0.0)
        minus_dm = np.where((down > up) & (down > 0), down, 0.0)
        plus_di = 100 * (pd.Series(plus_dm, index=high.index).rolling(period).mean() / (atr + 1e-9))
        minus_di = 100 * (pd.Series(minus_dm, index=high.index).rolling(period).mean() / (atr + 1e-9))
        dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
        return dx.rolling(period).mean().values

    def calculate_cmf(high, low, close, volume, period=20):
        mf_multiplier = ((close - low) - (high - close)) / (high - low + 1e-9)
        mf_volume = mf_multiplier * volume
        cmf = mf_volume.rolling(period).sum() / (volume.rolling(period).sum() + 1e-9)
        return cmf.values

    def calculate_vw_macd(close, volume, fast=12, slow=26, signal=9):
        vw_price = close * volume
        fast_vw_ema = vw_price.ewm(span=fast, adjust=False).mean() / (volume.ewm(span=fast, adjust=False).mean() + 1e-9)
        slow_vw_ema = vw_price.ewm(span=slow, adjust=False).mean() / (volume.ewm(span=slow, adjust=False).mean() + 1e-9)
        vw_macd = fast_vw_ema - slow_vw_ema
        vw_sig = vw_macd.ewm(span=signal, adjust=False).mean()
        hist = vw_macd - vw_sig
        slope = hist - hist.shift(1)
        return hist.values, slope.values

    def calculate_stochastic(high, low, close, k_period=9, d_period=3):
        lowest_low = low.rolling(k_period).min()
        highest_high = high.rolling(k_period).max()
        stoch_k = 100 * ((close - lowest_low) / (highest_high - lowest_low + 1e-9))
        stoch_d = stoch_k.rolling(d_period).mean()
        return stoch_k.values, stoch_d.values

    def calculate_bollinger_b(close, period=20, std_dev=2.0):
        sma = close.rolling(period).mean()
        std = close.rolling(period).std()
        upper = sma + (std_dev * std)
        lower = sma - (std_dev * std)
        pct_b = (close - lower) / (upper - lower + 1e-9)
        return pct_b.values

    print("[SPRINT 8] Precomputing multi-timeframe indicator tables...")
    df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_1d['ema20'] = calculate_ema_arr(df_1d['close'], 20)
    df_1d['ema50'] = calculate_ema_arr(df_1d['close'], 50)
    df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100

    df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_4h['ema20'] = calculate_ema_arr(df_4h['close'], 20)
    df_4h['ema50'] = calculate_ema_arr(df_4h['close'], 50)
    df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100

    df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_1h['ema20'] = calculate_ema_arr(df_1h['close'], 20)
    df_1h['ema50'] = calculate_ema_arr(df_1h['close'], 50)
    df_1h['atr'] = calculate_atr_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
    df_1h['adx'] = calculate_adx_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)

    df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_15m['cmf'] = calculate_cmf(df_15m['high'], df_15m['low'], df_15m['close'], df_15m['volume'], 20)
    df_15m['bb_b'] = calculate_bollinger_b(df_15m['close'], 20, 2.0)

    df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_5m['stoch_k'], df_5m['stoch_d'] = calculate_stochastic(df_5m['high'], df_5m['low'], df_5m['close'], 9, 3)
    _, df_5m['vw_macd_slope'] = calculate_vw_macd(df_5m['close'], df_5m['volume'], 12, 26, 9)

    df['vol_ma20'] = df['volume'].rolling(20).mean().values
    rolling_tp_vol = ((df['high'] + df['low'] + df['close']) / 3.0 * df['volume']).rolling(1440).sum()
    rolling_vol = df['volume'].rolling(1440).sum()
    df['vwap_24h'] = (rolling_tp_vol / (rolling_vol + 1e-9)).values

    d1_dict = df_1d.shift(1).set_index(df_1d['datetime']).to_dict(orient='index')
    h4_dict = df_4h.shift(1).set_index(df_4h['datetime']).to_dict(orient='index')
    h1_dict = df_1h.shift(1).set_index(df_1h['datetime']).to_dict(orient='index')
    m15_dict = df_15m.shift(1).set_index(df_15m['datetime']).to_dict(orient='index')
    m5_dict = df_5m.shift(1).set_index(df_5m['datetime']).to_dict(orient='index')

    d1_keys = sorted(d1_dict.keys())
    h4_keys = sorted(h4_dict.keys())
    h1_keys = sorted(h1_dict.keys())
    m15_keys = sorted(m15_dict.keys())
    m5_keys = sorted(m5_dict.keys())

    dt_1d_arr = df['datetime'].dt.floor('1D').values
    dt_4h_arr = df['datetime'].dt.floor('4h').values
    dt_1h_arr = df['datetime'].dt.floor('1h').values
    dt_15m_arr = df['datetime'].dt.floor('15min').values
    dt_5m_arr = df['datetime'].dt.floor('5min').values

    dts = df['datetime'].values
    opens = df['open'].values
    highs = df['high'].values
    lows = df['low'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
    vwaps_24h = df['vwap_24h'].values
    start_idx = 15000

    be_buf = 0.05
    cooldown_mins = 90
    stag_minutes = 150

    # Models to evaluate on 1-Year Data:
    # 1. Benchmark: Static 1.0x (1.5% risk)
    # 2. Benchmark: Static 2.5x (3.0% risk)
    # 3. Benchmark: Static 3.0x (3.5% risk)
    # 4. Regime Model A: 1.0x (1.5% risk) during Bull/Neutral (1D Close > EMA20 or 4H slope > -0.02) vs 3.0x (3.5% risk) during Confirmed Breakdown (4H slope <= -0.02)
    # 5. Regime Model B: 1.0x (1.2% risk) in Bull vs 2.5x (2.8% risk) in Breakdown
    # 6. Regime Model C: Triple-Tier (1.0x Bull / 2.0x Consolidation / 3.0x Confirmed Cascade)
    # 7. Regime Model D: 1.5x (1.5% risk) Baseline with Dynamic 4.0x Spike on High-Confluence Breakdowns

    models = [
        ('Static 1.0x Benchmark', lambda d1, h4: (1.0, 0.015)),
        ('Static 2.5x Benchmark', lambda d1, h4: (2.5, 0.030)),
        ('Static 3.0x Benchmark', lambda d1, h4: (3.0, 0.035)),
        ('Regime-Adaptive A (1x Bull / 3x Cascade)', lambda d1, h4: (3.0, 0.035) if h4['ema20_slope'] <= -0.02 and d1['close'] <= d1['ema20'] else (1.0, 0.015)),
        ('Regime-Adaptive B (1x Bull / 2.5x Cascade - Prop Target)', lambda d1, h4: (2.5, 0.028) if h4['ema20_slope'] <= -0.02 and d1['close'] <= d1['ema20'] else (1.0, 0.012)),
        ('Regime-Adaptive C (Triple-Tier: 1.0x / 2.0x / 3.0x)', lambda d1, h4: (3.0, 0.035) if h4['ema20_slope'] <= -0.04 else ((2.0, 0.025) if h4['ema20_slope'] <= -0.02 else (1.0, 0.015))),
        ('Regime-Adaptive D (1.5x Base / 3.5x Confluence Surge)', lambda d1, h4: (3.5, 0.038) if h4['ema20_slope'] <= -0.02 and d1['ema20_slope'] <= 0 else (1.5, 0.018))
    ]

    results = []

    print("\nRunning Sprint 8 Regime-Adaptive simulations across 524,161 1m bars...")

    for model_name, rule_fn in models:
        starting_balance = 10000.0
        equity = starting_balance
        position = None
        trades = []
        last_exit_time = None

        for t in range(start_idx, n_bars):
            cur_dt = dts[t]
            cur_o = opens[t]
            cur_h = highs[t]
            cur_l = lows[t]
            cur_c = closes[t]
            cur_v = volumes[t]

            if position is not None:
                entry = position['entry']
                sl = position['sl']
                sl_dist = position['sl_dist']
                curr_size = position['curr_size']
                minutes_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')

                # SL Check
                if cur_h >= sl:
                    exit_price = sl
                    pnl = (entry - exit_price) * curr_size
                    equity += pnl
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['exit_reason'] = 'BREAKEVEN_SCRATCH_STOP' if position['be_active'] else 'STOP_LOSS'
                    trades.append(position)
                    position = None
                    last_exit_time = cur_dt
                    continue

                # BE activation
                if not position['be_active'] and (entry - cur_l) >= (1.0 * sl_dist):
                    position['be_active'] = True
                    position['sl'] = round(entry - (be_buf * sl_dist), 2)

                # Trail activation
                if not position['runner_trailed'] and (entry - cur_l) >= (2.5 * sl_dist):
                    position['runner_trailed'] = True
                    position['sl'] = round(entry - (1.0 * sl_dist), 2)

                # TP1 partial (+2.0R, close 40%)
                if not position['tp1_hit'] and (entry - cur_l) >= (2.0 * sl_dist):
                    position['tp1_hit'] = True
                    partial_size = position['init_size'] * 0.40
                    pnl = (entry - (entry - 2.0 * sl_dist)) * partial_size
                    equity += pnl
                    position['pnl'] += pnl
                    position['curr_size'] -= partial_size
                    position['be_active'] = True
                    position['sl'] = round(entry - (be_buf * sl_dist), 2)

                # TP2 runner (+3.5R, close remaining 60%)
                if position['tp1_hit'] and (entry - cur_l) >= (3.5 * sl_dist):
                    pnl = (entry - (entry - 3.5 * sl_dist)) * position['curr_size']
                    equity += pnl
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = round(entry - 3.5 * sl_dist, 2)
                    position['exit_reason'] = 'TP2_RUNNER_PROFIT'
                    trades.append(position)
                    position = None
                    last_exit_time = cur_dt
                    continue

                # Stagnation exit
                if not position['tp1_hit'] and minutes_in >= stag_minutes:
                    exit_price = cur_c
                    pnl = (entry - exit_price) * curr_size
                    equity += pnl
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['exit_reason'] = 'STAGNATION_TIMEOUT'
                    trades.append(position)
                    position = None
                    last_exit_time = cur_dt
                    continue

            else:
                if last_exit_time is not None:
                    if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_mins:
                        continue

                # 1D & 4H
                cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
                idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
                if idx_1d < 0: continue
                b_1d = d1_dict[d1_keys[idx_1d]]
                if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0: continue

                cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
                idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
                if idx_4h < 0: continue
                b_4h = h4_dict[h4_keys[idx_4h]]
                if b_4h['ema20'] >= b_4h['ema50']: continue

                # 1H
                cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
                idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
                if idx_1h < 0: continue
                b_1h = h1_dict[h1_keys[idx_1h]]
                if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']: continue
                if np.isnan(b_1h['adx']) or b_1h['adx'] < 22: continue

                # Rolling 24h VWAP
                cur_vwap = vwaps_24h[t]
                if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001: continue

                # 15m CMF <= 0.08 & %b in [0.40, 0.95]
                cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
                if idx_15m >= 0:
                    b_15m = m15_dict[m15_keys[idx_15m]]
                    if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > 0.08: continue
                    if not np.isnan(b_15m['bb_b']) and (b_15m['bb_b'] < 0.40 or b_15m['bb_b'] > 0.95): continue

                # 5m Stoch K <= D
                cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
                idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
                if idx_5m >= 0:
                    b_5m = m5_dict[m5_keys[idx_5m]]
                    if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']: continue

                # 1m Liquidity Sweep
                lookback_high = np.max(highs[max(0, t-60):t])
                atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
                if cur_h < lookback_high * 0.992: continue

                vol_ma = vol_mas[t]
                if not np.isnan(vol_ma) and cur_v < 0.85 * vol_ma: continue

                candle_range = cur_h - cur_l
                if candle_range <= 0.05: continue
                body = abs(cur_c - cur_o)
                upper_wick = cur_h - max(cur_o, cur_c)

                is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
                is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

                if is_rejection or is_bear_engulf:
                    entry_price = cur_c
                    sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                    sl_dist = round(sl_price - entry_price, 2)
                    if sl_dist < 0.20 or sl_dist > 2.00: continue

                    # Apply Regime-Adaptive Leverage & Risk Rule
                    lev, risk_pct = rule_fn(b_1d, b_4h)

                    risk_dollars = equity * risk_pct
                    pos_size = risk_dollars / sl_dist
                    max_size = (equity * lev) / entry_price
                    if pos_size > max_size: pos_size = max_size

                    position = {
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'init_size': pos_size,
                        'curr_size': pos_size,
                        'entry_dt': cur_dt,
                        'be_active': False,
                        'tp1_hit': False,
                        'runner_trailed': False,
                        'pnl': 0.0
                    }

        res_df = pd.DataFrame(trades)
        wins = res_df[res_df['pnl'] > 0]['pnl'].sum() if len(res_df) > 0 else 0
        losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum()) if len(res_df) > 0 else 0
        pf = wins / losses if losses > 0 else 999.0
        net_profit = equity - starting_balance
        ret_pct = (net_profit / starting_balance) * 100.0
        win_count = len(res_df[res_df['pnl'] > 0]) if len(res_df) > 0 else 0
        win_rate = (win_count / len(res_df)) * 100.0 if len(res_df) > 0 else 0

        eq_curve = [starting_balance]
        for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        cummax = s_eq.cummax()
        dd_series = ((s_eq - cummax) / cummax) * 100.0
        max_dd = dd_series.min()
        calmar = (ret_pct) / abs(max_dd) if abs(max_dd) > 0.01 else 0.0

        model_entry = {
            'model_name': model_name,
            'trades': len(trades),
            'win_rate': round(win_rate, 2),
            'net_profit': round(net_profit, 2),
            'return_pct': round(ret_pct, 2),
            'profit_factor': round(pf, 3),
            'max_drawdown_pct': round(max_dd, 2),
            'calmar_ratio': round(calmar, 2)
        }
        results.append(model_entry)
        print(f"| {model_name:<46} | Trades: {len(trades):<3} | WR: {win_rate:5.1f}% | Net: +${net_profit:9,.2f} (+{ret_pct:6.1f}%) | PF: {pf:5.3f} | MaxDD: {max_dd:6.2f}% | Calmar: {calmar:5.2f} |")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_REGIME_ADAPTIVE_LEVERAGE_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\n[SPRINT 8 COMPLETE] Saved results to {out_file} in {time.time()-t0:.2f}s.")

if __name__ == '__main__':
    run_sprint8_regime_adaptive_leverage()
