import pandas as pd
import numpy as np
import json
import time

def run_grand_unified():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
    print(f"[INIT] Loading 1-Year 1m Dataset for Grand Unified Apex v6.1: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    n = len(df)
    print(f"Loaded {n} bars in {time.time() - t0:.2f}s.")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_15m'] = df['datetime'].dt.floor('15min')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # 1. 1D Macro Gating + ATR Contraction Circuit Breaker (PR-016 & PR-021)
    print("[COMPUTE] 1D Macro & ATR Volatility Circuit Breaker...")
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    tr1_1d = df_1d_all['high'] - df_1d_all['low']
    tr2_1d = (df_1d_all['high'] - df_1d_all['close'].shift(1)).abs()
    tr3_1d = (df_1d_all['low'] - df_1d_all['close'].shift(1)).abs()
    tr_1d = pd.concat([tr1_1d, tr2_1d, tr3_1d], axis=1).max(axis=1)
    df_1d_all['atr14'] = tr_1d.rolling(14).mean()
    df_1d_all['atr_ma30'] = df_1d_all['atr14'].rolling(30).mean()
    df_1d_all['atr_ratio'] = df_1d_all['atr14'] / (df_1d_all['atr_ma30'] + 1e-9)

    df_1d_all['d1_macro_valid'] = (
        (df_1d_all['close'] <= df_1d_all['ema20']) &
        (df_1d_all['ema20_slope'] <= 0.0) &
        (df_1d_all['atr_ratio'] <= 1.25)  # Circuit breaker
    )

    # 2. 4H Trend Gating & Calmar Champion Slope (PR-016)
    print("[COMPUTE] 4H Trend Filter & Slope...")
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_valid'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= -0.03)

    # 3. 1H Structure (ADX, ATR, RSI, Trend Alignment)
    print("[COMPUTE] 1H Structural Trend & ADX/ATR...")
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

    # 4. 15m Indicators: CMF, OBV, BB %b, BandWidth
    print("[COMPUTE] 15m CMF, OBV, Bollinger Bands...")
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    # 15m CMF
    mfm = ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (df_15m_all['high'] - df_15m_all['low'] + 1e-9)
    mfv = mfm * df_15m_all['volume']
    df_15m_all['cmf20'] = mfv.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)
    df_15m_all['cmf_valid'] = df_15m_all['cmf20'] <= 0.05

    # 15m OBV
    obv_change = np.where(df_15m_all['close'] > df_15m_all['close'].shift(1), df_15m_all['volume'],
                 np.where(df_15m_all['close'] < df_15m_all['close'].shift(1), -df_15m_all['volume'], 0.0))
    df_15m_all['obv'] = pd.Series(obv_change, index=df_15m_all.index).cumsum()
    df_15m_all['obv_ema20'] = df_15m_all['obv'].ewm(span=20, adjust=False).mean()
    df_15m_all['obv_valid'] = df_15m_all['obv'] < df_15m_all['obv_ema20']

    # 15m BB %b and BandWidth
    bb_mid = df_15m_all['close'].rolling(20).mean()
    bb_std = df_15m_all['close'].rolling(20).std()
    bb_upper = bb_mid + 2.0 * bb_std
    bb_lower = bb_mid - 2.0 * bb_std
    df_15m_all['bb_pct_b'] = (df_15m_all['close'] - bb_lower) / (bb_upper - bb_lower + 1e-9)
    df_15m_all['bandwidth'] = (bb_upper - bb_lower) / (bb_mid + 1e-9)
    df_15m_all['bw_ma20'] = df_15m_all['bandwidth'].rolling(20).mean()
    df_15m_all['bb_valid'] = (df_15m_all['bb_pct_b'] <= 0.95) & (df_15m_all['bandwidth'] <= 1.3 * df_15m_all['bw_ma20'])

    # 5. 5m Stoch (9, 3) and Dual VW-MACD
    print("[COMPUTE] 5m Stoch & Dual VW-MACD...")
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_valid'] = stoch_k_9_3 <= stoch_d_9_3

    vp = df_5m_all['close'] * df_5m_all['volume']
    vol = df_5m_all['volume']

    # Standard VW-MACD (12, 26, 9)
    fast_vp_12 = vp.ewm(span=12, adjust=False).mean()
    fast_v_12 = vol.ewm(span=12, adjust=False).mean()
    slow_vp_26 = vp.ewm(span=26, adjust=False).mean()
    slow_v_26 = vol.ewm(span=26, adjust=False).mean()
    macd_12_26 = (fast_vp_12 / (fast_v_12 + 1e-9)) - (slow_vp_26 / (slow_v_26 + 1e-9))
    sig_12_26 = macd_12_26.ewm(span=9, adjust=False).mean()
    hist_12_26 = macd_12_26 - sig_12_26
    df_5m_all['vw_macd_slope_std'] = hist_12_26 - hist_12_26.shift(1)

    # Fast VW-MACD (8, 17, 9)
    fast_vp_8 = vp.ewm(span=8, adjust=False).mean()
    fast_v_8 = vol.ewm(span=8, adjust=False).mean()
    slow_vp_17 = vp.ewm(span=17, adjust=False).mean()
    slow_v_17 = vol.ewm(span=17, adjust=False).mean()
    macd_8_17 = (fast_vp_8 / (fast_v_8 + 1e-9)) - (slow_vp_17 / (slow_v_17 + 1e-9))
    sig_8_17 = macd_8_17.ewm(span=9, adjust=False).mean()
    hist_8_17 = macd_8_17 - sig_8_17
    df_5m_all['vw_macd_slope_fast'] = hist_8_17 - hist_8_17.shift(1)

    df_5m_all['vw_macd_valid'] = (df_5m_all['vw_macd_slope_std'] <= 0.0) & (df_5m_all['vw_macd_slope_fast'] <= 0.0)

    # Shift all HTF signals to prevent lookahead
    df_1d_shift = df_1d_all[['d1_macro_valid']].shift(1)
    df_4h_shift = df_4h_all[['h4_valid']].shift(1)
    df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    df_15m_shift = df_15m_all[['cmf_valid', 'obv_valid', 'bb_valid']].shift(1)
    df_5m_shift = df_5m_all[['stoch_valid', 'vw_macd_valid']].shift(1)

    print("[MERGE] Merging all HTF signals into 1m dataframe...")
    df = df.merge(df_1d_shift, left_on='dt_1d', right_index=True, how='left')
    df = df.merge(df_4h_shift, left_on='dt_4h', right_index=True, how='left')
    df = df.merge(df_1h_shift, left_on='dt_1h', right_index=True, how='left')
    df = df.merge(df_15m_shift.add_prefix('m15_'), left_on='dt_15m', right_index=True, how='left')
    df = df.merge(df_5m_shift.add_prefix('m5_'), left_on='dt_5m', right_index=True, how='left')

    # Rolling 24h VWAP (1440 bars)
    print("[COMPUTE] Rolling 24h VWAP...")
    df['pv'] = df['close'] * df['volume']
    roll_pv = df['pv'].rolling(1440).sum()
    roll_v = df['volume'].rolling(1440).sum()
    df['vwap_24h'] = roll_pv / (roll_v + 1e-9)
    df['vwap_valid'] = df['close'] <= df['vwap_24h']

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
    vol_ok = (volumes >= 1.5 * vol_mas)  # Volume Ratio >= 1.5x champion
    roll_high = df['high'].rolling(60).max().shift(1).values
    sweep_ok = highs >= (roll_high * 0.995)

    grand_unified_entry = (
        (df['d1_macro_valid'] == True) &
        (df['h4_valid'] == True) &
        (df['h1_trend_valid'] == True) &
        (df['m15_cmf_valid'] == True) &
        (df['m15_obv_valid'] == True) &
        (df['m15_bb_valid'] == True) &
        (df['vwap_valid'] == True) &
        (df['m5_stoch_valid'] == True) &
        (df['m5_vw_macd_valid'] == True) &
        (candle_range > 0.05) &
        (is_rejection | is_bear_engulf) &
        vol_ok &
        sweep_ok &
        (df['adx'] >= 22)
    ).values

    atr_1h_arr = df['atr'].fillna(0.50).values

    print(f"Total Grand Unified Entry Signals identified: {grand_unified_entry.sum()}")

    # Multi-Leverage Simulation Suite (1.0x, 2.0x, 2.5x, 3.0x, 5.0x)
    leverage_tiers = [1.0, 2.0, 2.5, 3.0, 5.0]
    tier_results = {}

    for lev in leverage_tiers:
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        trade_details = []
        equity_curve = [starting_balance]
        position = None
        last_exit_idx = -999999
        cooldown_bars = 90
        risk_pct = 0.012 * lev  # Calibrated fixed fractional scaling

        be_buffer = 0.05

        for t in range(25000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            # Position Management (Ratchet +0.75R at +1.5R, 180m stagnation)
            if position is not None:
                bars_held = t - position['entry_idx']

                # 1. Breakeven at +1.0R
                if not position['be_active']:
                    if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry'] - be_buffer * position['sl_dist']

                # 2. Profit Ratchet: at +1.5R lock +0.75R (PR-020 Champion)
                if not position['ratchet_active']:
                    if cur_l <= position['entry'] - 1.5 * position['sl_dist']:
                        position['ratchet_active'] = True
                        position['sl'] = position['entry'] - 0.75 * position['sl_dist']

                # 3. Runner trailing at +2.5R
                if position['tp1_hit'] and not position['runner_trailed']:
                    if cur_l <= position['entry'] - 2.5 * position['sl_dist']:
                        position['runner_trailed'] = True
                        position['sl'] = position['entry'] - 1.0 * position['sl_dist']

                # 4. 180m Stagnation Exit
                if bars_held >= 180 and not position['tp1_hit'] and not position['be_active']:
                    # Exit at market to prevent holding decay
                    pnl = (position['entry'] - cur_c) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'exit_type': 'STAGNATION_180M',
                        'pnl': pnl
                    })
                    last_exit_idx = t
                    position = None
                    equity_curve.append(equity)
                    continue

                # 5. Check SL / Trailing stop
                if cur_h >= position['sl']:
                    exit_price = max(position['sl'], cur_o)
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'exit_type': 'SL_OR_TRAIL',
                        'pnl': pnl
                    })
                    last_exit_idx = t
                    position = None
                    equity_curve.append(equity)
                    continue

                # 6. TP1 Hit
                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    tp1_pct = position['tp1_ratio']
                    close_size = position['init_size'] * tp1_pct
                    pnl = (position['entry'] - position['tp1']) * close_size
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'exit_type': 'TP1',
                        'pnl': pnl
                    })
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_buffer * position['sl_dist']
                    equity_curve.append(equity)

                # 7. TP2 Hit (3.5R)
                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    equity += pnl
                    trades.append(pnl)
                    trade_details.append({
                        'entry_time': str(position['entry_time']),
                        'exit_time': str(datetimes[t]),
                        'exit_type': 'TP2',
                        'pnl': pnl
                    })
                    last_exit_idx = t
                    position = None
                    equity_curve.append(equity)
                    continue

            # Entry
            if position is None:
                if (t - last_exit_idx) < cooldown_bars:
                    continue

                if grand_unified_entry[t]:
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
                        'tp1': round(entry_price - 2.0 * sl_dist, 2),
                        'tp2': round(entry_price - 3.5 * sl_dist, 2),
                        'tp1_hit': False,
                        'be_active': False,
                        'ratchet_active': False,
                        'runner_trailed': False,
                        'tp1_ratio': tp1_ratio,
                        'entry_time': datetimes[t],
                        'entry_idx': t
                    }

        wins = [tr for tr in trades if tr > 0]
        losses = [tr for tr in trades if tr < 0]
        gp = sum(wins) if wins else 0.0
        gl = abs(sum(losses)) if losses else 0.0
        pf = gp / (gl + 1e-9)
        wr = (len(wins) / len(trades) * 100.0) if trades else 0.0

        eq = np.array(equity_curve)
        running_max = np.maximum.accumulate(eq)
        dd = (eq - running_max) / running_max
        max_dd = float(dd.min() * 100.0)

        net_pnl = equity - starting_balance
        ret_pct = (net_pnl / starting_balance) * 100.0
        calmar = round(ret_pct / abs(max_dd), 2) if max_dd != 0 else 0.0

        tier_results[f'{lev}x'] = {
            'leverage': f'{lev}x',
            'trades_count': len(trades),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'win_rate': round(wr, 2),
            'profit_factor': round(pf, 3),
            'net_pnl': round(net_pnl, 2),
            'ending_capital': round(equity, 2),
            'return_pct': round(ret_pct, 2),
            'max_drawdown': round(max_dd, 2),
            'calmar_ratio': calmar
        }

        print(f"[{lev}x Tier] Trades: {len(trades)} | WR: {wr:.2f}% | PF: {pf:.3f} | Net PnL: +${net_pnl:.2f} (+{ret_pct:.2f}%) | Max DD: {max_dd:.2f}% | Calmar: {calmar}")

    # Save to json
    out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_1YEAR_RESULTS.json'
    with open(out_path, 'w') as f:
        json.dump(tier_results, f, indent=2)
    print(f"\n[DONE] Grand Unified Results saved to {out_path}")

if __name__ == '__main__':
    run_grand_unified()
