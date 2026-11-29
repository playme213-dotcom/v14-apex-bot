import pandas as pd
import numpy as np
import bisect
import json
import time

def run_grand_unified_swarm_engine():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print("[FUSION ENGINE] Loading 264,926 1m candles for Swarm Synthesis...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[FUSION ENGINE] Building Macro & HTF indicator tables...")
    # 1D
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
    df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

    # 4H (incorporating Worker 1 slope threshold of -0.02)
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

    # GRAND UNIFIED PARAMETERS (SYNTHESIS OF WORKERS 1, 2, & 3)
    # Worker 1 (Macro): 1D Close < EMA20 (slope <= 0), 4H EMA20 < EMA50 with slope <= -0.02
    # Worker 3 (Micro): Lookback 60m, Proximity 0.8% (0.992), Rejection Wick 1.2x, Bear Engulf 65%, Vol 0.85x
    # Worker 2 (Risk Ladder): BE at 1.0R, TP1 at 2.0R, TP2 at 3.5R, Trail Lock 1.0R at 2.5R, Stagnation 3.0h
    
    def run_fused_backtest(max_leverage=3.0, risk_per_trade_pct=0.035):
        starting_balance = 10000.0
        equity = starting_balance
        trades = []
        position = None
        last_exit_time = None

        lookback_bars = 60
        proximity_factor = 0.992 # 0.8% proximity from Worker 3
        h4_slope_threshold = -0.02 # Worker 1
        be_threshold_r = 1.0
        tp1_r = 2.0 # Worker 2 optimal TP1
        tp2_r = 3.5 # Worker 2 optimal TP2
        trail_trigger_r = 2.5
        trail_lock_r = 1.0
        max_duration_hours = 3.0
        cooldown_mins = 90

        for t in range(15000, n):
            cur_dt = datetimes[t]
            cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

            # 1. Manage Active Position
            if position is not None:
                # Stagnation Time Cut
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

                # TP1 (+2.0R)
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

                # 4H Gate (with slope <= -0.02 from Worker 1)
                cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
                idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
                if idx_4h < 0: continue
                b_4h = h4_dict[h4_keys[idx_4h]]
                if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > h4_slope_threshold:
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

                lookback_high = np.max(highs[max(0, t-lookback_bars):t])
                atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
                if cur_h < lookback_high * proximity_factor:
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

                    risk_dollars = equity * risk_per_trade_pct
                    position_size = risk_dollars / sl_dist
                    max_allowable = (equity * max_leverage) / entry_price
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

        # Clean trades for JSON serialization
        for t_item in trades:
            if 'entry_dt' in t_item:
                del t_item['entry_dt']

        return res_df, trades, win_rate, net, starting_balance + net, pf, dd

    print("\n--- EVALUATING UNIFIED SWARM SYNTHESIS MODEL ---")
    unified_metrics = {}
    for lev, risk_pct, label in [(1.0, 0.015, "1.0x Spot (Safe)"), (3.0, 0.035, "3.0x Prop Sweet Spot"), (5.0, 0.05, "5.0x Max Strike")]:
        df_res, trades_list, wr, net, end_eq, pf, dd = run_fused_backtest(max_leverage=lev, risk_per_trade_pct=risk_pct)
        print(f"| {label:<22} | Trades: {len(df_res):<3} | WR: {wr:4.1f}% | Ending Eq: ${end_eq:10,.2f} | Net: +${net:9,.2f} (+{(net/10000)*100:6.1f}%) | PF: {pf:4.2f} | MaxDD: {dd:6.2f}% |")
        
        unified_metrics[f"{int(lev)}x"] = {
            'name': label,
            'leverage': lev,
            'risk_per_trade_pct': risk_pct,
            'trades': len(df_res),
            'win_rate': wr,
            'net_pnl': net,
            'return_pct': (net / 10000) * 100,
            'ending_equity': end_eq,
            'profit_factor': pf,
            'max_drawdown_pct': dd
        }
        
        # Save trade logs for each tier
        with open(f'/home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_TRADES_{int(lev)}X.json', 'w') as f:
            json.dump(trades_list, f, indent=2)

    with open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_METRICS.json', 'w') as f:
        json.dump(unified_metrics, f, indent=2)

if __name__ == '__main__':
    run_grand_unified_swarm_engine()
