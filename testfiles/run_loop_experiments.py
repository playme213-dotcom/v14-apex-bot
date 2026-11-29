import pandas as pd
import numpy as np
import bisect
import json
import time

def run_loop_optimization():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print("[OPTIMIZER] Loading 6-Month 1m Dataset...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[OPTIMIZER] Pre-computing closed HTF tables...")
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

    def evaluate_configuration(
        be_threshold_r=1.0,
        tp1_r=1.8,
        tp2_r=3.5,
        trail_trigger_r=2.5,
        trail_lock_r=1.0,
        cooldown_mins=90,
        adx_min=22,
        rsi_min=36,
        vol_factor=0.85,
        max_duration_hours=None
    ):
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
                # Time-based stagnation exit (if trade lingered past X hours without hitting TP1)
                if max_duration_hours is not None and not position['tp1_hit']:
                    mins_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')
                    if mins_in >= max_duration_hours * 60:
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

                # Breakeven Lock at threshold
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry']

                # Trail Profit Lock on Runner
                if position['tp1_hit'] and not position['runner_trailed']:
                    if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                        position['runner_trailed'] = True
                        position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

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

                # TP1 (+1.8R)
                elif not position['tp1_hit'] and cur_l <= position['tp1']:
                    close_size = position['init_size'] * 0.5
                    pnl = (position['entry'] - position['tp1']) * close_size
                    position['pnl'] += pnl
                    position['curr_size'] -= close_size
                    position['tp1_hit'] = True
                    position['be_active'] = True
                    position['sl'] = position['entry']

                # TP2 (+3.5R)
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
                    if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_mins:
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
                if np.isnan(b_1h['adx']) or b_1h['adx'] < adx_min:
                    continue
                if not np.isnan(b_1h['rsi']) and b_1h['rsi'] < rsi_min:
                    continue

                lookback_high = np.max(highs[max(0, t-60):t])
                atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
                if cur_h < lookback_high * 0.995:
                    continue

                vol_ma = vol_mas[t]
                if not np.isnan(vol_ma) and cur_v < vol_factor * vol_ma:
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

                    risk_dollars = equity * 0.015
                    position_size = risk_dollars / sl_dist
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
            return 0, 0, 0, 0, 0
        wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
        losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
        pf = wins / losses if losses > 0 else float('inf')
        net = res_df['pnl'].sum()
        win_rate = (res_df['pnl'] > 0).mean() * 100

        eq_curve = [10000.0]
        for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100

        return len(res_df), win_rate, net, pf, dd

    print("\n--- RUNNING SYSTEMATIC LOOP EXPERIMENTS ---")
    experiments = [
        # (Name, be_r, tp1_r, tp2_r, trail_trig, trail_lock, cooldown, adx, rsi, vol_fac, max_dur)
        ("Baseline Benchmark", 1.0, 1.8, 3.5, 2.5, 1.0, 90, 22, 36, 0.85, None),
        ("Exp 1: Fast BE (0.9R)", 0.9, 1.8, 3.5, 2.5, 1.0, 90, 22, 36, 0.85, None),
        ("Exp 2: Wider Runner (4.0R)", 1.0, 1.8, 4.0, 2.5, 1.0, 90, 22, 36, 0.85, None),
        ("Exp 3: Aggressive Trail (Lock 1.2R at 2.2R)", 1.0, 1.8, 3.8, 2.2, 1.2, 90, 22, 36, 0.85, None),
        ("Exp 4: Higher ADX Filter (>= 24)", 1.0, 1.8, 3.8, 2.2, 1.2, 90, 24, 36, 0.85, None),
        ("Exp 5: Stagnation Cut (Max 3h in trade)", 1.0, 1.8, 3.8, 2.2, 1.2, 90, 22, 36, 0.85, 3.0),
        ("Exp 6: Stagnation Cut (Max 2h in trade)", 1.0, 1.8, 3.8, 2.2, 1.2, 90, 22, 36, 0.85, 2.0),
        ("Exp 7: Vol Quality (1.0x Vol MA)", 1.0, 1.8, 3.8, 2.2, 1.2, 90, 22, 36, 1.00, None),
        ("Exp 8: Master Fusion (Fast BE 0.9R + 4.0R Runner + 1.2R Lock + 1.0x Vol)", 0.9, 1.8, 4.0, 2.2, 1.2, 90, 22, 36, 1.00, None),
    ]

    results_table = []
    for exp in experiments:
        name, be_r, tp1_r, tp2_r, trail_trig, trail_lock, cd, adx, rsi, vf, mdur = exp
        count, wr, net, pf, dd = evaluate_configuration(
            be_threshold_r=be_r,
            tp1_r=tp1_r,
            tp2_r=tp2_r,
            trail_trigger_r=trail_trig,
            trail_lock_r=trail_lock,
            cooldown_mins=cd,
            adx_min=adx,
            rsi_min=rsi,
            vol_factor=vf,
            max_duration_hours=mdur
        )
        print(f"| {name:<40} | Trades: {count:<3} | WR: {wr:4.1f}% | Net PnL: ${net:9,.2f} | PF: {pf:4.2f} | MaxDD: {dd:6.2f}% |")
        results_table.append({
            'Experiment': name,
            'Trades': count,
            'Win Rate': f'{wr:.1f}%',
            'Net Profit': f'${net:,.2f}',
            'Return': f'+{(net/10000)*100:.2f}%',
            'Profit Factor': f'{pf:.2f}',
            'Max Drawdown': f'{dd:.2f}%'
        })

    # Save to loop log
    df_res = pd.DataFrame(results_table)
    df_res.to_csv('/home/local-ai/v21/STRATEGY_RESULTS/LOOP_IMPROVEMENT_EXPERIMENTS.csv', index=False)
    print("\nSaved loop experiments to /home/local-ai/v21/STRATEGY_RESULTS/LOOP_IMPROVEMENT_EXPERIMENTS.csv")

if __name__ == '__main__':
    run_loop_optimization()
