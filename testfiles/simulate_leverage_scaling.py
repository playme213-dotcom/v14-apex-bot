import pandas as pd
import numpy as np
import bisect
import json
import time

def evaluate_leverage_scaling():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print("[LEVERAGE SIMULATOR] Loading 6-Month 1m Dataset...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[LEVERAGE SIMULATOR] Pre-computing closed HTF tables...")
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

    def run_simulation_with_leverage(max_leverage=1.0, risk_per_trade_pct=0.015):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_time = None

        be_threshold_r = 1.0
        tp1_r = 1.8
        tp2_r = 4.0
        trail_trigger_r = 2.5
        trail_lock_r = 1.0
        max_duration_hours = 3.0
        cooldown_mins = 90

        for t in range(15000, n):
            cur_dt = datetimes[t]
            cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

            # 1. Manage Active Position
            if position is not None:
                # Stagnation Exit
                if not position['tp1_hit']:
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

                # Breakeven Protection
                if not position['be_active']:
                    if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                        position['be_active'] = True
                        position['sl'] = position['entry']

                # Runner Trailing Lock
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

                # TP2 (+4.0R)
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

                    # Risk dollars based on account risk percentage
                    risk_dollars = equity * risk_per_trade_pct
                    position_size = risk_dollars / sl_dist
                    
                    # Enforce Maximum Leverage Cap
                    max_allowable_size = (equity * max_leverage) / entry_price
                    if position_size > max_allowable_size:
                        position_size = max_allowable_size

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
        wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
        losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
        pf = wins / losses if losses > 0 else float('inf')
        net = res_df['pnl'].sum()
        win_count = len(res_df[res_df['pnl'] > 0])
        win_rate = (win_count / len(res_df)) * 100

        eq_curve = [starting_balance]
        for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
        s_eq = pd.Series(eq_curve)
        dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100

        return len(res_df), win_rate, net, starting_balance + net, pf, dd

    print("\n================== LEVERAGE COMPARISON MATRIX (1x to 5x) ==================")
    leverage_results = []
    
    # Test tiers:
    # 1x Leverage: 1.5% Risk per trade
    # 2x Leverage: 2.5% Risk per trade
    # 3x Leverage: 3.5% Risk per trade
    # 4x Leverage: 4.5% Risk per trade
    # 5x Leverage: 5.0% Risk per trade
    tiers = [
        (1.0, 0.015, "1.0x (Spot / Conservative)"),
        (2.0, 0.025, "2.0x (Moderate Leverage)"),
        (3.0, 0.035, "3.0x (Optimal Growth Tier)"),
        (4.0, 0.045, "4.0x (Aggressive Leverage)"),
        (5.0, 0.050, "5.0x (Maximum Leverage Cap)")
    ]

    for lev, risk_pct, label in tiers:
        count, wr, net, end_eq, pf, dd = run_simulation_with_leverage(max_leverage=lev, risk_per_trade_pct=risk_pct)
        print(f"| {label:<28} | Trades: {count:<3} | WR: {wr:4.1f}% | Ending Eq: ${end_eq:10,.2f} | Net: +${net:9,.2f} (+{(net/10000)*100:6.1f}%) | PF: {pf:4.2f} | MaxDD: {dd:6.2f}% |")
        leverage_results.append({
            'Leverage Tier': label,
            'Max Leverage': f'{lev:.1f}x',
            'Risk Per Trade': f'{risk_pct * 100:.1f}%',
            'Trades': count,
            'Win Rate': f'{wr:.1f}%',
            'Ending Equity': f'${end_eq:,.2f}',
            'Total Net Profit': f'+${net:,.2f}',
            'Total Return': f'+{(net/10000)*100:.2f}%',
            'Profit Factor': f'{pf:.2f}',
            'Max Drawdown': f'{dd:.2f}%'
        })

    df_lev = pd.DataFrame(leverage_results)
    df_lev.to_csv('/home/local-ai/v21/STRATEGY_RESULTS/LEVERAGE_SCALING_ANALYSIS.csv', index=False)
    print("\nSaved leverage scaling matrix to /home/local-ai/v21/STRATEGY_RESULTS/LEVERAGE_SCALING_ANALYSIS.csv")

if __name__ == '__main__':
    evaluate_leverage_scaling()
