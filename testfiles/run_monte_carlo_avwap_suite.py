import os
import sys
import time
import json
import bisect
import pandas as pd
import numpy as np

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
    print(f"[INIT] Loading 1-Year dataset for Anchored VWAP from Daily Swing High Monte Carlo: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')
    df['day_id'] = df['datetime'].dt.date

    n = len(df)
    print(f"Loaded {n:,} candles in {time.time()-t0:.2f}s")

    # HTFs
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

    tr1_d = df_1d_all['high'] - df_1d_all['low']
    tr2_d = (df_1d_all['high'] - df_1d_all['close'].shift(1)).abs()
    tr3_d = (df_1d_all['low'] - df_1d_all['close'].shift(1)).abs()
    tr_d = pd.concat([tr1_d, tr2_d, tr3_d], axis=1).max(axis=1)
    df_1d_all['atr14'] = tr_d.rolling(14).mean()
    df_1d_all['atr14_ma30'] = df_1d_all['atr14'].rolling(30).mean()
    df_1d_all['daily_atr_pass'] = df_1d_all['atr14'] <= (1.25 * df_1d_all['atr14_ma30'])

    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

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
    up_move = df_1h_all['high'] - df_1h_all['high'].shift(1)
    down_move = df_1h_all['low'].shift(1) - df_1h_all['low']
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100 * (pd.Series(plus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
    minus_di = 100 * (pd.Series(minus_dm, index=df_1h_all.index).rolling(14).mean() / atr14)
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
    df_1h_all['adx'] = dx.rolling(14).mean()

    # 15m
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
    df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
    df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_low']) / (df_15m_all['bb_up'] - df_15m_all['bb_low'] + 1e-9)
    df_15m_all['bb_width'] = (df_15m_all['bb_up'] - df_15m_all['bb_low']) / (df_15m_all['bb_mid'] + 1e-9)
    df_15m_all['bb_width_ma'] = df_15m_all['bb_width'].rolling(20).mean()
    df_15m_all['bb_width_ratio'] = df_15m_all['bb_width'] / (df_15m_all['bb_width_ma'] + 1e-9)

    hl_range = df_15m_all['high'] - df_15m_all['low']
    mfm = np.where(hl_range > 0, ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (hl_range + 1e-9), 0.0)
    mfv = mfm * df_15m_all['volume']
    df_15m_all['cmf_20'] = mfv.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

    close_diff = df_15m_all['close'].diff()
    obv_change = np.where(close_diff > 0, df_15m_all['volume'], np.where(close_diff < 0, -df_15m_all['volume'], 0.0))
    df_15m_all['obv'] = obv_change.cumsum()
    df_15m_all['obv_ema20'] = df_15m_all['obv'].ewm(span=20, adjust=False).mean()
    df_15m_all['obv_bear_pass'] = df_15m_all['obv'] < df_15m_all['obv_ema20']

    # 5m Fast Stoch (9,3) & Dual VW-MACD
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low9 = df_5m_all['low'].rolling(9).min()
    high9 = df_5m_all['high'].rolling(9).max()
    stoch_k_raw = 100.0 * (df_5m_all['close'] - low9) / (high9 - low9 + 1e-9)
    df_5m_all['stoch_k'] = stoch_k_raw.rolling(3).mean()
    df_5m_all['stoch_d'] = df_5m_all['stoch_k'].rolling(3).mean()
    df_5m_all['stoch_bear_cross'] = df_5m_all['stoch_k'] <= df_5m_all['stoch_d']

    vol_weight = df_5m_all['volume'] / (df_5m_all['volume'].rolling(20).mean() + 1e-9)
    vw_price = df_5m_all['close'] * vol_weight
    fast_vw8 = vw_price.ewm(span=8, adjust=False).mean()
    slow_vw17 = vw_price.ewm(span=17, adjust=False).mean()
    vw_macd8 = fast_vw8 - slow_vw17
    vw_sig8 = vw_macd8.ewm(span=9, adjust=False).mean()
    vw_hist8 = vw_macd8 - vw_sig8
    df_5m_all['vw_macd8_slope_neg'] = (vw_hist8 - vw_hist8.shift(1)) <= 0.0

    fast_vw12 = vw_price.ewm(span=12, adjust=False).mean()
    slow_vw26 = vw_price.ewm(span=26, adjust=False).mean()
    vw_macd12 = fast_vw12 - slow_vw26
    vw_sig12 = vw_macd12.ewm(span=9, adjust=False).mean()
    vw_hist12 = vw_macd12 - vw_sig12
    df_5m_all['vw_macd12_slope_neg'] = (vw_hist12 - vw_hist12.shift(1)) <= 0.0

    df['vol_ma20'] = df['volume'].rolling(20).mean()

    # Precompute Anchored VWAP from Daily Swing High
    typical_price = (df['high'] + df['low'] + df['close']) / 3.0
    tp_vol = typical_price * df['volume']
    cum_tp_vol = tp_vol.cumsum().values
    cum_vol = df['volume'].cumsum().values

    rolling_tp_vol_24h = tp_vol.rolling(1440).sum()
    rolling_vol_24h = df['volume'].rolling(1440).sum()
    rolling_24h_vwap_arr = (rolling_tp_vol_24h / (rolling_vol_24h + 1e-9)).bfill().values
    anchored_vwap_arr = np.copy(rolling_24h_vwap_arr)

    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values

    for day_id, group in df.groupby('day_id'):
        g_idx = group.index.values
        if len(g_idx) < 10:
            continue
        g_highs = highs[g_idx]
        running_max_idx = np.zeros(len(g_idx), dtype=int)
        cur_max = -1.0
        cur_idx = g_idx[0]
        for k in range(len(g_idx)):
            if g_highs[k] > cur_max:
                cur_max = g_highs[k]
                cur_idx = g_idx[k]
            running_max_idx[k] = cur_idx
            
        anchors = running_max_idx
        anchors_prev = np.maximum(anchors - 1, 0)
        
        tp_vol_diff = cum_tp_vol[g_idx] - np.where(anchors > 0, cum_tp_vol[anchors_prev], 0.0)
        vol_diff = cum_vol[g_idx] - np.where(anchors > 0, cum_vol[anchors_prev], 0.0)
        avwap_vals = np.where(vol_diff > 0, tp_vol_diff / (vol_diff + 1e-9), typical_price.values[g_idx])
        anchored_vwap_arr[g_idx] = avwap_vals

    d1_dict = df_1d_all.to_dict('index')
    h4_dict = df_4h_all.to_dict('index')
    h1_dict = df_1h_all.to_dict('index')
    m15_dict = df_15m_all.to_dict('index')
    m5_dict = df_5m_all.to_dict('index')

    d1_keys = sorted(list(d1_dict.keys()))
    h4_keys = sorted(list(h4_dict.keys()))
    h1_keys = sorted(list(h1_dict.keys()))
    m15_keys = sorted(list(m15_dict.keys()))
    m5_keys = sorted(list(m5_dict.keys()))

    dt_1d_arr = df['dt_1d'].values
    dt_4h_arr = df['dt_4h'].values
    dt_1h_arr = df['dt_1h'].values
    dt_15m_arr = df['dt_15m'].values
    dt_5m_arr = df['dt_5m'].values

    htf_pass = np.zeros(n, dtype=bool)
    atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
    bb_pct_b_arr = np.full(n, 0.50, dtype=np.float64)
    bb_width_ratio_arr = np.full(n, 1.0, dtype=np.float64)
    cmf_15m_arr = np.full(n, 0.0, dtype=np.float64)
    obv_pass_arr = np.ones(n, dtype=bool)
    stoch_bear_cross_arr = np.ones(n, dtype=bool)
    vw_macd_dual_slope_neg_arr = np.ones(n, dtype=bool)

    for t in range(15000, n):
        cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
        idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
        if idx_1d < 0: continue
        b_1d = d1_dict[d1_keys[idx_1d]]
        if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
            continue
        if 'daily_atr_pass' in b_1d and not b_1d['daily_atr_pass']:
            continue

        cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
        idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
        if idx_4h < 0: continue
        b_4h = h4_dict[h4_keys[idx_4h]]
        if b_4h['close'] > b_4h['ema20'] or b_4h['ema20'] > b_4h['ema50'] or b_4h['ema20_slope'] > -0.03:
            continue

        cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
        idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
        if idx_1h < 0: continue
        b_1h = h1_dict[h1_keys[idx_1h]]
        if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50'] or b_1h['rsi'] < 36 or b_1h['adx'] < 20:
            continue

        cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
        idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
        if idx_15m < 0: continue
        b_15m = m15_dict[m15_keys[idx_15m]]
        if b_15m['bb_pct_b'] > 0.85 or b_15m['cmf_20'] > 0.05 or not b_15m['obv_bear_pass']:
            continue

        cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
        idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
        if idx_5m < 0: continue
        b_5m = m5_dict[m5_keys[idx_5m]]
        if not b_5m['stoch_bear_cross'] or not (b_5m['vw_macd8_slope_neg'] and b_5m['vw_macd12_slope_neg']):
            continue

        htf_pass[t] = True
        atr_1h_arr[t] = b_1h['atr']
        bb_pct_b_arr[t] = b_15m['bb_pct_b']
        bb_width_ratio_arr[t] = b_15m['bb_width_ratio']
        cmf_15m_arr[t] = b_15m['cmf_20']
        obv_pass_arr[t] = b_15m['obv_bear_pass']
        stoch_bear_cross_arr[t] = b_5m['stoch_bear_cross']
        vw_macd_dual_slope_neg_arr[t] = (b_5m['vw_macd8_slope_neg'] and b_5m['vw_macd12_slope_neg'])

    high_s = pd.Series(highs)
    rolling_high_60 = high_s.shift(1).rolling(60).max().values
    vol_ratio_arr = volumes / (vol_mas + 1e-9)

    # Extract 1.0x normalized returns matching anchored_only (cur_c <= avwap * 1.001)
    trades_1x_ret = []
    position = None
    last_exit_idx = -999999
    cooldown = 90
    risk_pct = 0.035 / 3.0  # pure 1.0x risk

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            if not position['ratchet_locked']:
                if cur_l <= position['entry'] - 1.5 * position['sl_dist']:
                    position['ratchet_locked'] = True
                    position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                trades_1x_ret.append(position['pnl'] / position['entry_equity'])
                last_exit_idx = t
                position = None
                continue

            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * position['tp1_ratio']
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            elif position['tp1_hit'] and cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['pnl'] += pnl
                trades_1x_ret.append(position['pnl'] / position['entry_equity'])
                last_exit_idx = t
                position = None
                continue

            elif mins_in >= 180:
                exit_price = cur_c
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                trades_1x_ret.append(position['pnl'] / position['entry_equity'])
                last_exit_idx = t
                position = None
                continue

        if position is None:
            if t - last_exit_idx < cooldown or not htf_pass[t]:
                continue

            lookback_high = rolling_high_60[t]
            if np.isnan(lookback_high) or cur_h < lookback_high * 0.992:
                continue

            vol_ratio = vol_ratio_arr[t]
            if np.isnan(vol_ratio) or vol_ratio < 1.5:
                continue

            avwap = anchored_vwap_arr[t]
            # Anchored VWAP mode: Price <= AVWAP * 1.001
            if cur_c > avwap * 1.001:
                continue

            # 15m Bollinger %b in [0.40, 0.95]
            pct_b = bb_pct_b_arr[t]
            if pct_b < 0.40 or pct_b > 0.95:
                continue

            # 15m BandWidth Expansion Cap <= 1.3x
            if bb_width_ratio_arr[t] > 1.3:
                continue

            # 15m CMF <= 0.05
            if cmf_15m_arr[t] > 0.05:
                continue

            # 15m OBV < OBV EMA20
            if not obv_pass_arr[t]:
                continue

            # 5m Stoch (9,3) Confluence
            if not stoch_bear_cross_arr[t]:
                continue

            # 5m Dual-Frequency VW-MACD Slope Confluence
            if not vw_macd_dual_slope_neg_arr[t]:
                continue

            candle_range = cur_h - cur_l
            if candle_range <= 0.05: continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                atr_val = atr_1h_arr[t]
                sl_price = round(lookback_high + 0.25 * atr_val, 2)
                sl_dist = sl_price - entry_price
                if sl_dist <= 0.10:
                    sl_dist = 0.50
                    sl_price = entry_price + sl_dist

                tp1_price = round(entry_price - 2.0 * sl_dist, 2)
                tp2_price = round(entry_price - 3.5 * sl_dist, 2)

                mock_eq = 10000.0
                pos_risk_val = mock_eq * risk_pct
                pos_units = pos_risk_val / sl_dist

                position = {
                    'entry': entry_price,
                    'sl': sl_price,
                    'orig_sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': tp1_price,
                    'tp2': tp2_price,
                    'init_size': pos_units,
                    'curr_size': pos_units,
                    'tp1_ratio': 0.40,
                    'tp1_hit': False,
                    'be_active': False,
                    'ratchet_locked': False,
                    'entry_bar': t,
                    'pnl': 0.0,
                    'entry_equity': mock_eq
                }

    print(f"[TRADES EXTRACTED] Total Daily High Anchored VWAP Trades: {len(trades_1x_ret)}")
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
        "monte_carlo_anchored_vwap_10000_runs": results,
        "model": "Anchored VWAP from Daily Swing High (PR-118, PF 4.305, 77.78% WR)",
        "total_trades": len(trades_1x_ret),
        "timestamp": pd.Timestamp.now(tz='UTC').isoformat()
    }

    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_AVWAP_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(output_payload, f, indent=2)
    print(f"[COMPLETE] Results saved successfully to {out_path} in {time.time() - t0:.2f}s.")

if __name__ == '__main__':
    main()
