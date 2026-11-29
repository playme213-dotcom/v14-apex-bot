import pandas as pd
import numpy as np
import json
import time

def run_sprint6_vw_macd_stoch():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print(f"[INIT] Loading 6-Month 1m Dataset: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. Macro 1D & 4H
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)

    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_valid'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= 0)

    # 2. 1H Structure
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

    # 3. 5m Stoch (9, 3) and Volume-Weighted MACD (VW-MACD)
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

    # VW-MACD:
    # Volume-weighted price: v_p = close * volume
    # Fast EMA(v_p, 12) / EMA(v, 12) - Slow EMA(v_p, 26) / EMA(v, 26)
    vp = df_5m_all['close'] * df_5m_all['volume']
    vol = df_5m_all['volume']
    
    fast_vp_ema = vp.ewm(span=12, adjust=False).mean()
    fast_v_ema = vol.ewm(span=12, adjust=False).mean()
    slow_vp_ema = vp.ewm(span=26, adjust=False).mean()
    slow_v_ema = vol.ewm(span=26, adjust=False).mean()

    vw_macd_line = (fast_vp_ema / (fast_v_ema + 1e-9)) - (slow_vp_ema / (slow_v_ema + 1e-9))
    vw_macd_signal = vw_macd_line.ewm(span=9, adjust=False).mean()
    vw_macd_hist = vw_macd_line - vw_macd_signal
    df_5m_all['vw_macd_hist'] = vw_macd_hist
    df_5m_all['vw_macd_slope'] = vw_macd_hist - vw_macd_hist.shift(1)

    # Shift HTF tables
    df_1d_shift = df_1d_all[['d1_valid']].shift(1)
    df_4h_shift = df_4h_all[['h4_valid']].shift(1)
    df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    df_5m_shift = df_5m_all[['stoch_k_below_d', 'vw_macd_hist', 'vw_macd_slope']].shift(1)

    df = df.merge(df_1d_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(df_4h_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(df_1h_shift, left_on='dt_1h', right_index=True, how='left')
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
    vw_macd_hist_arr = df['m5_vw_macd_hist'].values
    vw_macd_slope_arr = df['m5_vw_macd_slope'].values

    # Unified Simulator with Dynamic Partial Scaling based on ATR & +0.05R BE buffer
    def simulate_sprint6(entry_mask, leverage=3.0, risk_pct=0.035, be_buffer=0.05):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_idx = -999999
        cooldown_bars = 90

        be_threshold_r = 1.0
        tp1_r = 2.0
        tp2_r = 3.5

        for t in range(15000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            # 1. Active Position Management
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

                # TP1 with dynamic partial scaling based on ATR:
                # High volatility ATR >= 0.80: close 20%
                # Low volatility ATR <= 0.50: close 60%
                # Medium: close 40%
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

            # 2. Entry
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

                    # Dynamic partial ratio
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
                        'tp1': round(entry_price - tp1_r * sl_dist, 2),
                        'tp2': round(entry_price - tp2_r * sl_dist, 2),
                        'init_size': pos_size,
                        'curr_size': pos_size,
                        'tp1_ratio': tp1_ratio,
                        'tp1_hit': False,
                        'be_active': False,
                        'runner_trailed': False
                    }

        if len(trades) == 0:
            return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'return_pct': 0.0}

        wins = sum([p for p in trades if p > 0])
        losses = abs(sum([p for p in trades if p < 0]))
        pf = round(float(wins / losses), 3) if losses > 0 else 999.0
        net = round(float(sum(trades)), 2)
        win_count = sum([1 for p in trades if p > 0])
        win_rate = round(float(win_count / len(trades) * 100), 2)

        eq_curve = [starting_balance]
        for p in trades: eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        peak = s_eq.cummax()
        dd = (s_eq - peak) / peak * 100
        max_dd = round(float(dd.min()), 2)

        return {
            'trades': len(trades),
            'win_rate': win_rate,
            'net_pnl': net,
            'pf': pf,
            'max_dd': max_dd,
            'final_equity': round(float(equity), 2),
            'return_pct': round(float((equity - starting_balance) / starting_balance * 100), 2)
        }

    # SPRINT 6 SWEEP:
    # Test VW-MACD histogram cap thresholds: [None (Baseline), 0.00, 0.01, 0.02, 0.05]
    # Also test VW-MACD slope <= 0
    hist_caps = [None, 0.00, 0.01, 0.02, 0.05]
    
    print("\n--- SPRINT 6: VW-MACD + 5m STOCH (9,3) EXPERIMENTAL AUDIT ---")
    results = []

    # 1. Baseline: 5m Stoch (9,3) alone
    m_base = base_cand_valid & stoch_k_below_d
    r1x = simulate_sprint6(m_base, leverage=1.0, risk_pct=0.015)
    r3x = simulate_sprint6(m_base, leverage=3.0, risk_pct=0.035)
    r5x = simulate_sprint6(m_base, leverage=5.0, risk_pct=0.050)
    results.append({
        'setup': 'Stoch 5m (9,3) Baseline (No VW-MACD)',
        'cap': None,
        '1x': r1x,
        '3x': r3x,
        '5x': r5x
    })
    print(f"Baseline -> 1x: ${r1x['net_pnl']} (PF {r1x['pf']}, DD {r1x['max_dd']}%) | 3x: ${r3x['net_pnl']} (PF {r3x['pf']}, DD {r3x['max_dd']}%)")

    for cap in [0.00, 0.01, 0.02, 0.05]:
        m_cap = base_cand_valid & stoch_k_below_d & (vw_macd_hist_arr <= cap)
        r1 = simulate_sprint6(m_cap, leverage=1.0, risk_pct=0.015)
        r3 = simulate_sprint6(m_cap, leverage=3.0, risk_pct=0.035)
        r5 = simulate_sprint6(m_cap, leverage=5.0, risk_pct=0.050)
        results.append({
            'setup': f'Stoch 5m (9,3) + VW-MACD Hist <= {cap}',
            'cap': cap,
            '1x': r1,
            '3x': r3,
            '5x': r5
        })
        print(f"VW-MACD Hist <= {cap:4.2f} -> 1x: ${r1['net_pnl']} (PF {r1['pf']}, WR {r1['win_rate']}%, DD {r1['max_dd']}%, Trades: {r1['trades']}) | 3x: ${r3['net_pnl']} (PF {r3['pf']}, DD {r3['max_dd']}%)")

    # Also test VW-MACD Slope <= 0 (Falling volume-weighted momentum)
    m_slope = base_cand_valid & stoch_k_below_d & (vw_macd_slope_arr <= 0)
    rs1 = simulate_sprint6(m_slope, leverage=1.0, risk_pct=0.015)
    rs3 = simulate_sprint6(m_slope, leverage=3.0, risk_pct=0.035)
    rs5 = simulate_sprint6(m_slope, leverage=5.0, risk_pct=0.050)
    results.append({
        'setup': 'Stoch 5m (9,3) + VW-MACD Slope <= 0',
        'cap': 'slope_neg',
        '1x': rs1,
        '3x': rs3,
        '5x': rs5
    })
    print(f"VW-MACD Slope <= 0    -> 1x: ${rs1['net_pnl']} (PF {rs1['pf']}, WR {rs1['win_rate']}%, DD {rs1['max_dd']}%, Trades: {rs1['trades']}) | 3x: ${rs3['net_pnl']} (PF {rs3['pf']}, DD {rs3['max_dd']}%)")

    # Also test Hist <= 0.02 + Slope <= 0 combined
    m_both = base_cand_valid & stoch_k_below_d & (vw_macd_hist_arr <= 0.02) & (vw_macd_slope_arr <= 0)
    rb1 = simulate_sprint6(m_both, leverage=1.0, risk_pct=0.015)
    rb3 = simulate_sprint6(m_both, leverage=3.0, risk_pct=0.035)
    rb5 = simulate_sprint6(m_both, leverage=5.0, risk_pct=0.050)
    results.append({
        'setup': 'Stoch 5m (9,3) + VW-MACD Hist <= 0.02 & Slope <= 0',
        'cap': 'hist_0.02_and_slope_neg',
        '1x': rb1,
        '3x': rb3,
        '5x': rb5
    })
    print(f"VW-MACD Hist<=0.02 & Slope<=0 -> 1x: ${rb1['net_pnl']} (PF {rb1['pf']}, WR {rb1['win_rate']}%, DD {rb1['max_dd']}%, Trades: {rb1['trades']}) | 3x: ${rb3['net_pnl']} (PF {rb3['pf']}, DD {rb3['max_dd']}%)")

    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OSCILLATOR_SPRINT6_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved Sprint 6 audit to {out_file}")

if __name__ == '__main__':
    run_sprint6_vw_macd_stoch()
