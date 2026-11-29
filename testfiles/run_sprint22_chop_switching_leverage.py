import pandas as pd
import numpy as np
import bisect
import json
import time
import os

def run_sprint22_chop_switching_leverage():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CHOP_SWITCHING_LEVERAGE_RESULTS.json'
    print(f"[CHOP SWITCHING AUDIT] Loading 1-Year continuous dataset from {csv_path}...")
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

    def calculate_chop_index(high, low, close, length=14):
        tr1 = np.maximum(high[1:] - low[1:], np.abs(high[1:] - close[:-1]))
        tr = np.maximum(tr1, np.abs(low[1:] - close[:-1]))
        tr = np.insert(tr, 0, high[0] - low[0])
        tr_sum = pd.Series(tr).rolling(window=length).sum().values
        max_hi = pd.Series(high).rolling(window=length).max().values
        min_lo = pd.Series(low).rolling(window=length).min().values
        denom = max_hi - min_lo
        denom[denom == 0] = 1e-9
        ratio = tr_sum / denom
        ratio[ratio <= 0] = 1e-9
        chop = 100.0 * np.log10(ratio) / np.log10(length)
        return np.nan_to_num(chop, nan=50.0)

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

    def calculate_vw_macd(close, volume, fast, slow, signal):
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

    def calculate_bollinger_indicators(close, period=20, std_dev=2.0):
        sma = close.rolling(period).mean()
        std = close.rolling(period).std()
        upper = sma + (std_dev * std)
        lower = sma - (std_dev * std)
        pct_b = (close - lower) / (upper - lower + 1e-9)
        bandwidth = (upper - lower) / (sma + 1e-9)
        bandwidth_ma = bandwidth.rolling(20).mean()
        return pct_b.values, bandwidth.values, bandwidth_ma.values

    print("[CHOP SWITCHING AUDIT] Precomputing multi-timeframe indicators across 524,161 bars...")
    # 1D Table
    df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_1d['ema20'] = calculate_ema_arr(df_1d['close'], 20)
    df_1d['ema50'] = calculate_ema_arr(df_1d['close'], 50)
    df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100
    df_1d['atr14'] = calculate_atr_arr(df_1d['high'], df_1d['low'], df_1d['close'], 14)
    df_1d['atr14_ma30'] = pd.Series(df_1d['atr14']).rolling(30).mean().values
    df_1d['chop14'] = calculate_chop_index(df_1d['high'].values, df_1d['low'].values, df_1d['close'].values, 14)

    # 4H Table
    df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_4h['ema20'] = calculate_ema_arr(df_4h['close'], 20)
    df_4h['ema50'] = calculate_ema_arr(df_4h['close'], 50)
    df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100

    # 1H Table
    df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_1h['ema20'] = calculate_ema_arr(df_1h['close'], 20)
    df_1h['ema50'] = calculate_ema_arr(df_1h['close'], 50)
    df_1h['atr'] = calculate_atr_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
    df_1h['adx'] = calculate_adx_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)

    # 15m Table
    df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_15m['cmf'] = calculate_cmf(df_15m['high'], df_15m['low'], df_15m['close'], df_15m['volume'], 20)
    df_15m['bb_b'], df_15m['bb_width'], df_15m['bb_width_ma20'] = calculate_bollinger_indicators(df_15m['close'], 20, 2.0)

    # 5m Table
    df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
    df_5m['stoch_k'], df_5m['stoch_d'] = calculate_stochastic(df_5m['high'], df_5m['low'], df_5m['close'], 9, 3)
    _, df_5m['vw_macd_slope_fast'] = calculate_vw_macd(df_5m['close'], df_5m['volume'], 8, 17, 9)
    _, df_5m['vw_macd_slope_std'] = calculate_vw_macd(df_5m['close'], df_5m['volume'], 12, 26, 9)

    # 1m Rolling 24h VWAP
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
    stag_minutes = 180

    # Sprint 22 Directive:
    # Test Regime-Switching Margin Allocation: Running 1.0x leverage during Daily Chop > 40.0 (consolidation phase)
    # and 3.0x leverage during Daily Chop <= 40.0 (trending phase).
    experiments = [
        {"name": "1. 3.0x Baseline (Invariant 3.0x Leverage)", "base_lev": 3.0, "base_risk": 0.035, "chop_thresh": None, "low_lev": 3.0, "low_risk": 0.035},
        {"name": "2. Chop Switch (Directive: Chop > 40 -> 1.0x, Chop <= 40 -> 3.0x)", "base_lev": 3.0, "base_risk": 0.035, "chop_thresh": 40.0, "low_lev": 1.0, "low_risk": 0.011667},
        {"name": "3. Chop Switch: Chop > 45.0 -> 1.0x, Chop <= 45.0 -> 3.0x", "base_lev": 3.0, "base_risk": 0.035, "chop_thresh": 45.0, "low_lev": 1.0, "low_risk": 0.011667},
        {"name": "4. Chop Switch: Chop > 50.0 -> 1.0x, Chop <= 50.0 -> 3.0x", "base_lev": 3.0, "base_risk": 0.035, "chop_thresh": 50.0, "low_lev": 1.0, "low_risk": 0.011667},
        {"name": "5. Chop Switch: Chop > 40.0 -> 1.5x, Chop <= 40.0 -> 3.0x", "base_lev": 3.0, "base_risk": 0.035, "chop_thresh": 40.0, "low_lev": 1.5, "low_risk": 0.0175},
        {"name": "6. Chop Switch: Chop > 40.0 -> 0.5x, Chop <= 40.0 -> 3.0x", "base_lev": 3.0, "base_risk": 0.035, "chop_thresh": 40.0, "low_lev": 0.5, "low_risk": 0.005833},
        {"name": "7. 1.0x Spot Baseline (Invariant 1.0x Leverage)", "base_lev": 1.0, "base_risk": 0.015, "chop_thresh": None, "low_lev": 1.0, "low_risk": 0.015},
        {"name": "8. 1.0x Spot Chop Switch: Chop > 40.0 -> 0.5x, Chop <= 40.0 -> 1.0x", "base_lev": 1.0, "base_risk": 0.015, "chop_thresh": 40.0, "low_lev": 0.5, "low_risk": 0.0075},
    ]

    results = []

    for exp in experiments:
        starting_balance = 10000.0
        equity = starting_balance
        position = None
        trades = []
        last_exit_time = None

        base_lev = exp['base_lev']
        base_risk = exp['base_risk']
        chop_thresh = exp['chop_thresh']
        low_lev = exp['low_lev']
        low_risk = exp['low_risk']
        chop_derated_trades_count = 0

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

                # BE activation (+1.0R hit -> lock +0.05R positive buffer)
                if not position['be_active'] and (entry - cur_l) >= (1.0 * sl_dist):
                    position['be_active'] = True
                    position['sl'] = round(entry - (be_buf * sl_dist), 2)

                # Trail activation (+2.5R hit -> lock +1.0R runner profit)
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

                # Stagnation exit (180 mins)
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

                # 1. 1D Macro Gate & Volatility Circuit Breaker (PR-021)
                cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
                idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
                if idx_1d < 0: continue
                b_1d = d1_dict[d1_keys[idx_1d]]
                if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0: continue
                if not np.isnan(b_1d['atr14']) and not np.isnan(b_1d['atr14_ma30']) and b_1d['atr14'] > 1.25 * b_1d['atr14_ma30']:
                    continue

                # 2. 4H Macro Slope Gate (PR-016: Slope <= -0.03)
                cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
                idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
                if idx_4h < 0: continue
                b_4h = h4_dict[h4_keys[idx_4h]]
                if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.03: continue

                # 3. 1H Trend Gate
                cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
                idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
                if idx_1h < 0: continue
                b_1h = h1_dict[h1_keys[idx_1h]]
                if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']: continue
                if np.isnan(b_1h['adx']) or b_1h['adx'] < 22: continue

                # 4. Rolling 24h VWAP Anchor
                cur_vwap = vwaps_24h[t]
                if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001: continue

                # 5. 15m Bollinger %b <= 0.95, BandWidth <= 1.3x 20MA, CMF <= 0.08
                cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
                idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
                if idx_15m >= 0:
                    b_15m = m15_dict[m15_keys[idx_15m]]
                    if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > 0.08: continue
                    if not np.isnan(b_15m['bb_b']) and b_15m['bb_b'] > 0.95: continue
                    if not np.isnan(b_15m['bb_width']) and not np.isnan(b_15m['bb_width_ma20']) and b_15m['bb_width'] > 1.30 * b_15m['bb_width_ma20']:
                        continue

                # 6. 5m Stoch (9,3) K <= D AND Dual VW-MACD Slope <= 0 (PR-017)
                cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
                idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
                if idx_5m >= 0:
                    b_5m = m5_dict[m5_keys[idx_5m]]
                    if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']: continue
                    if not np.isnan(b_5m['vw_macd_slope_fast']) and b_5m['vw_macd_slope_fast'] > 0: continue
                    if not np.isnan(b_5m['vw_macd_slope_std']) and b_5m['vw_macd_slope_std'] > 0: continue

                # 7. 1m Pure Liquidity Sweep Pin (PR-022)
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

                    eff_equity = equity
                    eff_lev = base_lev
                    eff_risk = base_risk

                    d_chop = b_1d.get('chop14', 50.0)
                    is_chop_regime = (chop_thresh is not None and not np.isnan(d_chop) and d_chop > chop_thresh)

                    if is_chop_regime:
                        chop_derated_trades_count += 1
                        eff_lev = low_lev
                        eff_risk = low_risk

                    risk_dollars = eff_equity * eff_risk
                    pos_size = risk_dollars / sl_dist
                    max_size = (eff_equity * eff_lev) / entry_price
                    if pos_size > max_size: pos_size = max_size

                    position = {
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'init_size': pos_size,
                        'curr_size': pos_size,
                        'risk_dollars': risk_dollars,
                        'entry_dt': cur_dt,
                        'be_active': False,
                        'tp1_hit': False,
                        'runner_trailed': False,
                        'eff_lev': eff_lev,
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

        item = {
            'configuration': exp['name'],
            'trades': len(trades),
            'chop_derated_trades': chop_derated_trades_count,
            'win_rate': round(win_rate, 2),
            'net_profit': round(net_profit, 2),
            'return_pct': round(ret_pct, 2),
            'profit_factor': round(pf, 3),
            'max_drawdown_pct': round(max_dd, 2),
            'calmar_ratio': round(calmar, 2)
        }
        results.append(item)
        print(f"| {exp['name']:<60} | Trades: {len(trades):3d} | ChopTrades: {chop_derated_trades_count:3d} | WR: {win_rate:5.1f}% | Net: +$ {net_profit:8.2f} (+{ret_pct:5.1f}%) | PF: {pf:5.3f} | MaxDD: {max_dd:6.2f}% | Calmar: {calmar:5.2f} |")

    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\n[CHOP SWITCHING AUDIT COMPLETE] Committed to {out_json} in {time.time()-t0:.2f}s.")

if __name__ == "__main__":
    run_sprint22_chop_switching_leverage()
