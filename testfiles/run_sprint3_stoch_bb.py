import pandas as pd
import numpy as np
import json
import time

def run_sprint3_stoch_bb_coupling():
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

    # 1D Table
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
    df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0)

    # 4H Table
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
    df_4h_all['h4_valid'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= 0)

    # 1H Table
    df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
    df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
    df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

    # 1H RSI
    delta = df_1h_all['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h_all['rsi'] = 100 - (100 / (1 + rs))

    # 1H ADX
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

    # 15m Table with Bollinger Bands (20, 2.0 std)
    df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
    df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
    df_15m_all['bb_upper'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
    df_15m_all['bb_upper_1_5'] = df_15m_all['bb_mid'] + 1.5 * df_15m_all['bb_std']
    df_15m_all['bb_lower'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
    # %b: (close - bb_lower) / (bb_upper - bb_lower)
    df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_lower']) / (df_15m_all['bb_upper'] - df_15m_all['bb_lower'] + 1e-9)
    # Upper exhaustion touch: high >= bb_upper * 0.998 or high >= bb_upper_1_5
    df_15m_all['bb_upper_touch_2_0'] = df_15m_all['high'] >= (df_15m_all['bb_upper'] * 0.998)
    df_15m_all['bb_upper_touch_1_5'] = df_15m_all['high'] >= (df_15m_all['bb_upper_1_5'] * 0.998)
    df_15m_all['bb_pct_b_gt_80'] = df_15m_all['bb_pct_b'] >= 0.80
    df_15m_all['bb_close_below_upper'] = df_15m_all['close'] <= df_15m_all['bb_upper'] # Avoid breakout

    # 5m Table with Stoch (9, 3)
    df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    low_k = df_5m_all['low'].rolling(9).min()
    high_k = df_5m_all['high'].rolling(9).max()
    stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
    stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
    df_5m_all['stoch_k_9_3'] = stoch_k_9_3
    df_5m_all['stoch_d_9_3'] = stoch_d_9_3
    df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

    # Shift HTF tables by 1
    df_1d_shift = df_1d_all[['d1_valid']].shift(1)
    df_4h_shift = df_4h_all[['h4_valid']].shift(1)
    df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
    df_15m_shift = df_15m_all[['bb_upper', 'bb_mid', 'bb_pct_b', 'bb_upper_touch_2_0', 'bb_upper_touch_1_5', 'bb_pct_b_gt_80', 'bb_close_below_upper']].shift(1)
    df_5m_shift = df_5m_all[['stoch_k_9_3', 'stoch_d_9_3', 'stoch_k_below_d']].shift(1)

    print("[MERGE] Merging completed higher timeframe indicators onto 1m records...")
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

    bb_touch_2_0 = (df['m15_bb_upper_touch_2_0'] == True).values
    bb_touch_1_5 = (df['m15_bb_upper_touch_1_5'] == True).values
    bb_pct_b_80 = (df['m15_bb_pct_b_gt_80'] == True).values
    bb_close_below = (df['m15_bb_close_below_upper'] == True).values

    # Fast simulator function
    def simulate_fast(entry_mask):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_idx = -999999
        cooldown_bars = 90

        be_threshold_r = 1.0
        tp1_r = 1.8
        tp2_r = 3.5

        for t in range(15000, n):
            cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

            # 1. Active Position Management
            if position is not None:
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry']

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
                    close_size = position['init_size'] * 0.5
                    pnl = (position['entry'] - position['tp1']) * close_size
                    equity += pnl
                    trades.append(pnl) # partial
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry']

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

                    risk_dollars = equity * 0.015
                    pos_size = risk_dollars / sl_dist
                    position = {
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'tp1': round(entry_price - tp1_r * sl_dist, 2),
                        'tp2': round(entry_price - tp2_r * sl_dist, 2),
                        'init_size': pos_size,
                        'curr_size': pos_size,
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

    experiments = []

    # 1. Baseline: 5m Stoch (9,3) K <= D alone
    m_base = base_cand_valid & stoch_k_below_d
    r_base = simulate_fast(m_base)
    r_base['test'] = 'STOCH_5m_9_3_ALONE'
    experiments.append(r_base)
    print(f"Stoch 5m (9,3) alone: Net PnL ${r_base['net_pnl']}, PF {r_base['pf']}, DD {r_base['max_dd']}%")

    # 2. Coupled with 15m BB Upper Touch 1.5 SD
    m_bb15 = base_cand_valid & stoch_k_below_d & bb_touch_1_5
    r_bb15 = simulate_fast(m_bb15)
    r_bb15['test'] = 'COUPLED_Stoch9_3_and_15m_BB_Touch_1_5'
    experiments.append(r_bb15)
    print(f"Coupled with BB 1.5 SD touch: Net PnL ${r_bb15['net_pnl']}, PF {r_bb15['pf']}, DD {r_bb15['max_dd']}%, Trades: {r_bb15['trades']}")

    # 3. Coupled with 15m BB Upper Touch 2.0 SD
    m_bb20 = base_cand_valid & stoch_k_below_d & bb_touch_2_0
    r_bb20 = simulate_fast(m_bb20)
    r_bb20['test'] = 'COUPLED_Stoch9_3_and_15m_BB_Touch_2_0'
    experiments.append(r_bb20)
    print(f"Coupled with BB 2.0 SD touch: Net PnL ${r_bb20['net_pnl']}, PF {r_bb20['pf']}, DD {r_bb20['max_dd']}%, Trades: {r_bb20['trades']}")

    # 4. Coupled with 15m BB %b >= 0.80 (Upper Exhaustion Band)
    m_pctb = base_cand_valid & stoch_k_below_d & bb_pct_b_80
    r_pctb = simulate_fast(m_pctb)
    r_pctb['test'] = 'COUPLED_Stoch9_3_and_15m_BB_PctB_80'
    experiments.append(r_pctb)
    print(f"Coupled with BB %b >= 0.80: Net PnL ${r_pctb['net_pnl']}, PF {r_pctb['pf']}, DD {r_pctb['max_dd']}%, Trades: {r_pctb['trades']}")

    # 5. Coupled with BB Close Below Upper Band (Safe Regime) + 1.5 SD Touch
    m_safe = base_cand_valid & stoch_k_below_d & bb_close_below & bb_touch_1_5
    r_safe = simulate_fast(m_safe)
    r_safe['test'] = 'COUPLED_Stoch9_3_BB_Safe_Regime_and_Touch_1_5'
    experiments.append(r_safe)
    print(f"Coupled with Safe Regime + 1.5 SD: Net PnL ${r_safe['net_pnl']}, PF {r_safe['pf']}, DD {r_safe['max_dd']}%, Trades: {r_safe['trades']}")

    # 6. Coupled with BB Close Below Upper Band (Safe Regime) + 2.0 SD Touch
    m_safe20 = base_cand_valid & stoch_k_below_d & bb_close_below & bb_touch_2_0
    r_safe20 = simulate_fast(m_safe20)
    r_safe20['test'] = 'COUPLED_Stoch9_3_BB_Safe_Regime_and_Touch_2_0'
    experiments.append(r_safe20)
    print(f"Coupled with Safe Regime + 2.0 SD: Net PnL ${r_safe20['net_pnl']}, PF {r_safe20['pf']}, DD {r_safe20['max_dd']}%, Trades: {r_safe20['trades']}")

    # 7. Disjunctive High-Probability Pullback: (Stoch 9,3 K <= D) AND (BB Touch 1.5 SD OR BB %b >= 0.75)
    bb_pct_b_75 = df['m15_bb_pct_b'].values >= 0.75
    m_disj = base_cand_valid & stoch_k_below_d & (bb_touch_1_5 | bb_pct_b_75) & bb_close_below
    r_disj = simulate_fast(m_disj)
    r_disj['test'] = 'COUPLED_Stoch9_3_and_BB_Exhaustion_Zone'
    experiments.append(r_disj)
    print(f"Coupled with BB Exhaustion Zone: Net PnL ${r_disj['net_pnl']}, PF {r_disj['pf']}, DD {r_disj['max_dd']}%, Trades: {r_disj['trades']}")

    # Save Sprint 3 results
    out_json = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OSCILLATOR_SPRINT3_RESULTS.json'
    with open(out_json, 'w') as f:
        json.dump({
            'sprint': 'Sprint 3: 5m Stoch (9,3) coupled with 15m Bollinger Band Upper Exhaustion',
            'experiments': experiments
        }, f, indent=2)
    print(f"Saved Sprint 3 audit to {out_json}")

if __name__ == '__main__':
    run_sprint3_stoch_bb_coupling()
