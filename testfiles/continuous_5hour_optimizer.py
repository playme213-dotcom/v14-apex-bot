#!/usr/bin/env python3
"""
Continuous Deep Iterative Strategy Optimizer & Machine Learning Parameter Search
Simulates 264,926 1m historical candles across dozens of multi-dimensional parameter sets.
Logs all experiments in real time with progressive score tracking.
"""

import sys
import os
import time
import json
import itertools
import pandas as pd
import numpy as np
import bisect

def run_deep_continuous_optimizer():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    results_dir = '/home/local-ai/v21/STRATEGY_RESULTS'
    log_csv = os.path.join(results_dir, 'CONTINUOUS_5HOUR_OPTIMIZER_LOG.csv')
    best_json = os.path.join(results_dir, 'BEST_OPTIMIZED_MODEL.json')

    print(f"[{time.strftime('%X')}] [INIT] Loading 264,926 1-minute historical candles from {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print(f"[{time.strftime('%X')}] [PRE-COMPUTE] Building multi-timeframe reference structures...")
    # 1D
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

    # 4H
    df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
    df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

    # 1H
    df_1h_all = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
    df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
    df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

    # RSI
    delta = df_1h_all['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h_all['rsi'] = 100 - (100 / (1 + rs))

    # ADX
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

    df['vol_ma20'] = df['volume'].rolling(20).mean()

    d1_dict = df_1d_all.to_dict('index')
    h4_dict = df_4h_all.to_dict('index')
    h1_dict = df_1h_all.to_dict('index')

    d1_keys = sorted(list(d1_dict.keys()))
    h4_keys = sorted(list(h4_dict.keys()))
    h1_keys = sorted(list(h1_dict.keys()))

    dt_1d_arr = df['dt_1d'].values
    dt_4h_arr = df['dt_4h'].values
    dt_1h_arr = df['dt_1h'].values
    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    vol_mas = df['vol_ma20'].values
    datetimes = df['datetime'].values
    n = len(df)

    # Parameter grid for progressive deep optimization
    be_thresholds = [0.8, 1.0, 1.2]
    tp1_targets = [1.5, 1.8, 2.0]
    tp2_targets = [3.5, 4.0, 4.5, 5.0]
    trail_triggers = [2.2, 2.5, 2.8]
    trail_locks = [1.0, 1.2, 1.5]
    stagnation_cuts = [2.5, 3.0, 4.0, None]
    cooldowns = [60, 90, 120]
    adx_thresholds = [20, 22, 25]
    rsi_thresholds = [34, 36, 40]
    leverage_settings = [1.0, 2.0, 3.0, 5.0]

    grid = list(itertools.product(
        be_thresholds,
        tp1_targets,
        tp2_targets,
        trail_triggers,
        trail_locks,
        stagnation_cuts,
        leverage_settings
    ))
    
    print(f"[{time.strftime('%X')}] [GRID] Total parameter combinations in search space: {len(grid):,}")

    best_score = -float('inf')
    best_model_data = None
    experiment_id = 1
    start_wall_time = time.time()
    max_duration_seconds = 5 * 3600 # 5 hours maximum run time

    # Check if log CSV exists or create header
    if not os.path.exists(log_csv):
        pd.DataFrame(columns=[
            'exp_id', 'timestamp', 'leverage', 'be_r', 'tp1_r', 'tp2_r',
            'trail_trig', 'trail_lock', 'stag_hours', 'trades', 'win_rate',
            'net_pnl', 'return_pct', 'profit_factor', 'max_drawdown', 'score'
        ]).to_csv(log_csv, index=False)

    for params in grid:
        elapsed = time.time() - start_wall_time
        if elapsed >= max_duration_seconds:
            print(f"[{time.strftime('%X')}] [HALT] 5-hour duration limit reached. Stopping optimizer.")
            break

        be_r, tp1_r, tp2_r, trail_trig, trail_lock, stag_hrs, lev = params
        
        # Risk percentage scaled with leverage
        risk_pct = 0.015 * (1.0 + 0.5 * (lev - 1.0))
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_time = None

        for t in range(15000, n):
            cur_dt = datetimes[t]
            cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

            # 1. Manage Active Position
            if position is not None:
                # Stagnation Cut
                if stag_hrs is not None and not position['tp1_hit']:
                    mins_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')
                    if mins_in >= stag_hrs * 60:
                        exit_price = cur_c
                        pnl = (position['entry'] - exit_price) * position['curr_size']
                        position['pnl'] += pnl
                        position['exit_time'] = str(cur_dt)
                        position['exit_price'] = exit_price
                        position['reason'] = 'TIME_EXIT'
                        position['status'] = 'CLOSED'
                        equity += position['pnl']
                        trades.append(position)
                        last_exit_time = cur_dt
                        position = None
                        continue

                # Breakeven Protection
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry']

                # Runner Trailing Lock
                if position['tp1_hit'] and not position['runner_trailed']:
                    if cur_l <= position['entry'] - trail_trig * position['sl_dist']:
                        position['runner_trailed'] = True
                        position['sl'] = position['entry'] - trail_lock * position['sl_dist']

                # Stop Loss
                if cur_h >= position['sl']:
                    exit_price = max(position['sl'], cur_o)
                    pnl = (position['entry'] - exit_price) * position['curr_size']
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                    position['status'] = 'CLOSED'
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

                # TP1
                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    close_size = position['init_size'] * 0.5
                    pnl = (position['entry'] - position['tp1']) * close_size
                    position['pnl'] += pnl
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry']

                # TP2
                elif position['tp1_hit'] and cur_l <= position['tp2']:
                    pnl = (position['entry'] - position['tp2']) * position['curr_size']
                    position['pnl'] += pnl
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = position['tp2']
                    position['reason'] = 'TP2_RUNNER'
                    position['status'] = 'CLOSED'
                    equity += position['pnl']
                    trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

            # 2. Entry Logic
            if position is None:
                if last_exit_time is not None:
                    if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < 90:
                        continue

                # 1D Macro Gate
                cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
                idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
                if idx_1d < 0: continue
                b_1d = d1_dict[d1_keys[idx_1d]]
                if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
                    continue

                # 4H Gate
                cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
                idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
                if idx_4h < 0: continue
                b_4h = h4_dict[h4_keys[idx_4h]]
                if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > 0:
                    continue

                # 1H Gate
                cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
                idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
                if idx_1h < 0: continue
                b_1h = h1_dict[h1_keys[idx_1h]]
                if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']:
                    continue
                if np.isnan(b_1h['adx']) or b_1h['adx'] < 22:
                    continue
                if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < 36:
                    continue

                lookback_high = np.max(highs[max(0, t-60):t])
                atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
                if cur_h < lookback_high * 0.995:
                    continue

                vol_ma = vol_mas[t]
                if not np.isnan(vol_ma) and cur_v < 0.85 * vol_ma:
                    continue

                candle_range = cur_h - cur_l
                if candle_range <= 0.05: continue
                body = abs(cur_c - cur_o)
                upper_wick = cur_h - max(cur_o, cur_c)

                is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
                is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

                if is_rejection or is_bear_engulf:
                    entry_price = cur_c
                    sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                    sl_dist = sl_price - entry_price
                    if sl_dist < 0.20 or sl_dist > 2.00:
                        continue

                    risk_dollars = equity * risk_pct
                    position_size = risk_dollars / sl_dist
                    max_allowable = (equity * lev) / entry_price
                    if position_size > max_allowable:
                        position_size = max_allowable

                    position = {
                        'trade_id': len(trades) + 1,
                        'entry_time': str(cur_dt),
                        'entry_dt': cur_dt,
                        'entry': entry_price,
                        'sl': sl_price,
                        'sl_dist': sl_dist,
                        'tp1': round(entry_price - tp1_r * sl_dist, 2),
                        'tp2': round(entry_price - tp2_r * sl_dist, 2),
                        'init_size': position_size,
                        'curr_size': position_size,
                        'init_risk_dollars': risk_dollars,
                        'tp1_hit': False,
                        'be_active': False,
                        'runner_trailed': False,
                        'pnl': 0.0,
                        'status': 'OPEN'
                    }

        res_df = pd.DataFrame(trades)
        if len(res_df) == 0:
            continue

        wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
        losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
        pf = wins / losses if losses > 0 else float('inf')
        net = res_df['pnl'].sum()
        win_rate = (res_df['pnl'] > 0).mean() * 100

        eq_curve = [starting_balance]
        for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100

        # Objective Score: Sharpe-like Return-to-Drawdown Ratio (Calmar / Recovery Ratio)
        # Score = Net Profit / abs(Max Drawdown in dollars)
        max_dd_dollars = abs(dd / 100.0) * starting_balance + 1e-9
        score = net / max_dd_dollars

        # Append to CSV log
        row = [
            experiment_id, time.strftime('%Y-%m-%d %H:%M:%S'), f"{lev:.1f}x", be_r, tp1_r, tp2_r,
            trail_trig, trail_lock, stag_hrs if stag_hrs else 'None', len(res_df), f"{win_rate:.1f}%",
            f"{net:.2f}", f"{(net/starting_balance)*100:+.2f}%", f"{pf:.2f}", f"{dd:.2f}%", f"{score:.2f}"
        ]
        with open(log_csv, 'a') as f:
            f.write(','.join(map(str, row)) + '\n')

        # Check for new high score
        if score > best_score and net > 0:
            best_score = score
            for t_item in trades:
                if 'entry_dt' in t_item:
                    del t_item['entry_dt']
            best_model_data = {
                'experiment_id': experiment_id,
                'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                'parameters': {
                    'leverage': lev,
                    'be_threshold_r': be_r,
                    'tp1_target_r': tp1_r,
                    'tp2_target_r': tp2_r,
                    'trail_trigger_r': trail_trig,
                    'trail_lock_r': trail_lock,
                    'stagnation_cut_hours': stag_hrs,
                    'risk_pct_per_trade': risk_pct
                },
                'metrics': {
                    'total_trades': len(res_df),
                    'win_rate': f"{win_rate:.2f}%",
                    'net_pnl_dollars': round(net, 2),
                    'net_return_pct': f"{(net/starting_balance)*100:+.2f}%",
                    'profit_factor': round(pf, 2),
                    'max_drawdown_pct': f"{dd:.2f}%",
                    'objective_score': round(score, 2)
                },
                'trades_sample': trades[:5] + trades[-5:]
            }
            with open(best_json, 'w') as f:
                json.dump(best_model_data, f, indent=2)

            print(f"[{time.strftime('%X')}] [NEW BEST #{experiment_id}] Lev: {lev}x | Return: +{(net/starting_balance)*100:.1f}% | PF: {pf:.2f} | DD: {dd:.1f}% | Score: {score:.2f}")

        experiment_id += 1

if __name__ == '__main__':
    run_deep_continuous_optimizer()
