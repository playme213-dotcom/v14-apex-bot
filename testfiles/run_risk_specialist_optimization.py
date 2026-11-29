import pandas as pd
import numpy as np
import bisect
import json
import time

def load_data_and_precompute():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print("[INIT] Loading 264,926 1m candles for Risk Specialist Optimization...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[PRE-COMPUTE] Assembling Multi-Timeframe Reference Tables...")
    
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

    return {
        'df': df,
        'd1_dict': d1_dict,
        'h4_dict': h4_dict,
        'h1_dict': h1_dict,
        'd1_keys': d1_keys,
        'h4_keys': h4_keys,
        'h1_keys': h1_keys,
        'dt_1d_arr': df['dt_1d'].values,
        'dt_4h_arr': df['dt_4h'].values,
        'dt_1h_arr': df['dt_1h'].values,
        'highs': df['high'].values,
        'lows': df['low'].values,
        'opens': df['open'].values,
        'closes': df['close'].values,
        'volumes': df['volume'].values,
        'vol_mas': df['vol_ma20'].values,
        'datetimes': df['datetime'].values,
        'n': len(df)
    }

def simulate_strategy(ctx, be_threshold_r=1.0, tp1_r=1.8, tp2_r=4.0, 
                      trail_trigger_r=2.5, trail_lock_r=1.0, 
                      max_duration_hours=3.0, leverage=1.0, risk_pct=0.015,
                      cooldown_mins=90):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_time = None

    dt_1d_arr = ctx['dt_1d_arr']
    dt_4h_arr = ctx['dt_4h_arr']
    dt_1h_arr = ctx['dt_1h_arr']
    highs = ctx['highs']
    lows = ctx['lows']
    opens = ctx['opens']
    closes = ctx['closes']
    volumes = ctx['volumes']
    vol_mas = ctx['vol_mas']
    datetimes = ctx['datetimes']
    n = ctx['n']
    d1_dict = ctx['d1_dict']
    h4_dict = ctx['h4_dict']
    h1_dict = ctx['h1_dict']
    d1_keys = ctx['d1_keys']
    h4_keys = ctx['h4_keys']
    h1_keys = ctx['h1_keys']

    for t in range(15000, n):
        cur_dt = datetimes[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        # 1. Manage Active Position
        if position is not None:
            # Stagnation Capital Preservation Exit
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

        # 2. Strict Entry Evaluation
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

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                
                # Leverage cap if applied
                if leverage > 0:
                    max_size = (equity * leverage) / entry_price
                    if position_size > max_size:
                        position_size = max_size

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

    if len(trades) == 0:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'trades_list': []}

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

    # Reason breakdown
    reason_counts = res_df['reason'].value_counts().to_dict()

    for t_item in trades:
        if 'entry_dt' in t_item:
            del t_item['entry_dt']

    return {
        'trades': len(res_df),
        'win_count': win_count,
        'loss_count': len(res_df[res_df['pnl'] < 0]),
        'win_rate': win_rate,
        'net_pnl': net,
        'end_equity': starting_balance + net,
        'return_pct': (net / starting_balance) * 100,
        'pf': pf,
        'max_dd': dd,
        'reasons': reason_counts,
        'trades_list': trades
    }

def run_all_risk_experiments():
    ctx = load_data_and_precompute()
    
    # 1. Baseline parameters
    # be_threshold_r: 1.0
    # tp1_r: 1.8
    # tp2_r: 4.0
    # trail_trigger_r: 2.5
    # trail_lock_r: 1.0
    # max_duration_hours: 3.0
    # leverage: 1.0 (spot / unscaled)
    # risk_pct: 0.015 (1.5%)

    results_report = {}

    # Experiment 1: Breakeven Triggers (0.8R, 0.9R, 1.0R, 1.2R)
    print("\n--- EXPERIMENT 1: Breakeven Triggers (0.8R, 0.9R, 1.0R, 1.2R) ---")
    be_results = []
    for be in [0.8, 0.9, 1.0, 1.2]:
        res = simulate_strategy(ctx, be_threshold_r=be, tp1_r=1.8, tp2_r=4.0, trail_trigger_r=2.5, max_duration_hours=3.0)
        res_summary = {
            'be_threshold_r': be,
            'trades': res['trades'],
            'win_rate': round(res['win_rate'], 2),
            'net_pnl': round(res['net_pnl'], 2),
            'pf': round(res['pf'], 2),
            'max_dd': round(res['max_dd'], 2),
            'reasons': res['reasons']
        }
        be_results.append(res_summary)
        print(f"BE {be}R: Trades={res['trades']}, WR={res['win_rate']:.1f}%, Net=${res['net_pnl']:.2f}, PF={res['pf']:.2f}, MaxDD={res['max_dd']:.2f}%")
    results_report['breakeven_triggers'] = be_results

    # Experiment 2: Take Profit 1 (TP1) (1.5R, 1.8R, 2.0R)
    print("\n--- EXPERIMENT 2: Take Profit 1 (1.5R, 1.8R, 2.0R) ---")
    tp1_results = []
    for tp1 in [1.5, 1.8, 2.0]:
        res = simulate_strategy(ctx, be_threshold_r=1.0, tp1_r=tp1, tp2_r=4.0, trail_trigger_r=2.5, max_duration_hours=3.0)
        res_summary = {
            'tp1_r': tp1,
            'trades': res['trades'],
            'win_rate': round(res['win_rate'], 2),
            'net_pnl': round(res['net_pnl'], 2),
            'pf': round(res['pf'], 2),
            'max_dd': round(res['max_dd'], 2),
            'reasons': res['reasons']
        }
        tp1_results.append(res_summary)
        print(f"TP1 {tp1}R: Trades={res['trades']}, WR={res['win_rate']:.1f}%, Net=${res['net_pnl']:.2f}, PF={res['pf']:.2f}, MaxDD={res['max_dd']:.2f}%")
    results_report['take_profit_1'] = tp1_results

    # Experiment 3: Take Profit 2 (TP2) (3.5R, 4.0R, 4.5R, 5.0R)
    print("\n--- EXPERIMENT 3: Take Profit 2 (3.5R, 4.0R, 4.5R, 5.0R) ---")
    tp2_results = []
    for tp2 in [3.5, 4.0, 4.5, 5.0]:
        res = simulate_strategy(ctx, be_threshold_r=1.0, tp1_r=1.8, tp2_r=tp2, trail_trigger_r=2.5, max_duration_hours=3.0)
        res_summary = {
            'tp2_r': tp2,
            'trades': res['trades'],
            'win_rate': round(res['win_rate'], 2),
            'net_pnl': round(res['net_pnl'], 2),
            'pf': round(res['pf'], 2),
            'max_dd': round(res['max_dd'], 2),
            'reasons': res['reasons']
        }
        tp2_results.append(res_summary)
        print(f"TP2 {tp2}R: Trades={res['trades']}, WR={res['win_rate']:.1f}%, Net=${res['net_pnl']:.2f}, PF={res['pf']:.2f}, MaxDD={res['max_dd']:.2f}%")
    results_report['take_profit_2'] = tp2_results

    # Experiment 4: Trailing Lock Triggers (2.0R to 2.8R)
    print("\n--- EXPERIMENT 4: Trailing Lock Triggers (2.0R, 2.2R, 2.5R, 2.8R) ---")
    trail_results = []
    for trail in [2.0, 2.2, 2.5, 2.8]:
        res = simulate_strategy(ctx, be_threshold_r=1.0, tp1_r=1.8, tp2_r=4.0, trail_trigger_r=trail, trail_lock_r=1.0, max_duration_hours=3.0)
        res_summary = {
            'trail_trigger_r': trail,
            'trades': res['trades'],
            'win_rate': round(res['win_rate'], 2),
            'net_pnl': round(res['net_pnl'], 2),
            'pf': round(res['pf'], 2),
            'max_dd': round(res['max_dd'], 2),
            'reasons': res['reasons']
        }
        trail_results.append(res_summary)
        print(f"Trail {trail}R: Trades={res['trades']}, WR={res['win_rate']:.1f}%, Net=${res['net_pnl']:.2f}, PF={res['pf']:.2f}, MaxDD={res['max_dd']:.2f}%")
    results_report['trailing_triggers'] = trail_results

    # Experiment 5: Stagnation Cuts (2.0h, 2.5h, 3.0h, 4.0h)
    print("\n--- EXPERIMENT 5: Stagnation Cuts (2h, 2.5h, 3h, 4h) ---")
    stagnation_results = []
    for stag in [2.0, 2.5, 3.0, 4.0]:
        res = simulate_strategy(ctx, be_threshold_r=1.0, tp1_r=1.8, tp2_r=4.0, trail_trigger_r=2.5, max_duration_hours=stag)
        res_summary = {
            'max_duration_hours': stag,
            'trades': res['trades'],
            'win_rate': round(res['win_rate'], 2),
            'net_pnl': round(res['net_pnl'], 2),
            'pf': round(res['pf'], 2),
            'max_dd': round(res['max_dd'], 2),
            'reasons': res['reasons']
        }
        stagnation_results.append(res_summary)
        print(f"Stagnation {stag}h: Trades={res['trades']}, WR={res['win_rate']:.1f}%, Net=${res['net_pnl']:.2f}, PF={res['pf']:.2f}, MaxDD={res['max_dd']:.2f}%")
    results_report['stagnation_cuts'] = stagnation_results

    # Experiment 6: Full Multi-Dimensional Grid Search for Optimal Risk Ladder
    print("\n--- MULTI-DIMENSIONAL GRID SEARCH FOR GLOBALLY OPTIMAL RISK LADDER ---")
    best_config = None
    best_score = -999999
    grid_results = []

    # Sweep grid
    for be in [0.8, 0.9, 1.0, 1.2]:
        for tp1 in [1.5, 1.8, 2.0]:
            for tp2 in [3.5, 4.0, 4.5, 5.0]:
                for trail in [2.0, 2.2, 2.5, 2.8]:
                    for stag in [2.0, 2.5, 3.0, 4.0]:
                        res = simulate_strategy(ctx, be_threshold_r=be, tp1_r=tp1, tp2_r=tp2, trail_trigger_r=trail, max_duration_hours=stag)
                        # Metric to optimize: Net PnL penalized by Max Drawdown (Calmar-like or Sharpe-like)
                        # Net PnL / (abs(max_dd) + 1.0)
                        score = res['net_pnl'] / (abs(res['max_dd']) + 1.0)
                        entry = {
                            'be': be,
                            'tp1': tp1,
                            'tp2': tp2,
                            'trail': trail,
                            'stag': stag,
                            'trades': res['trades'],
                            'win_rate': round(res['win_rate'], 2),
                            'net_pnl': round(res['net_pnl'], 2),
                            'pf': round(res['pf'], 2),
                            'max_dd': round(res['max_dd'], 2),
                            'score': round(score, 2)
                        }
                        grid_results.append(entry)
                        if score > best_score:
                            best_score = score
                            best_config = entry
                            print(f"[NEW BEST] BE={be}R, TP1={tp1}R, TP2={tp2}R, Trail={trail}R, Stag={stag}h => Net=${res['net_pnl']:.2f}, PF={res['pf']:.2f}, DD={res['max_dd']:.2f}%, Score={score:.2f}")

    results_report['best_risk_ladder'] = best_config
    
    # Sort top 10 configurations
    grid_results.sort(key=lambda x: x['score'], reverse=True)
    results_report['top_10_risk_ladders'] = grid_results[:10]

    # Experiment 7: Leverage Scaling on Best Risk Ladder (1x, 2x, 3x, 5x)
    print("\n--- EXPERIMENT 7: Leverage Scaling on Optimal Risk Ladder ---")
    leverage_results = []
    lev_tiers = [
        (1.0, 0.015, "1.0x (Spot / Conservative)"),
        (2.0, 0.025, "2.0x (Moderate Leverage)"),
        (3.0, 0.035, "3.0x (Optimal Growth Tier)"),
        (4.0, 0.045, "4.0x (Aggressive Leverage)"),
        (5.0, 0.050, "5.0x (Maximum Leverage Cap)")
    ]

    opt_be = best_config['be']
    opt_tp1 = best_config['tp1']
    opt_tp2 = best_config['tp2']
    opt_trail = best_config['trail']
    opt_stag = best_config['stag']

    opt_full_res = None
    for lev, risk, label in lev_tiers:
        res = simulate_strategy(ctx, be_threshold_r=opt_be, tp1_r=opt_tp1, tp2_r=opt_tp2, trail_trigger_r=opt_trail, max_duration_hours=opt_stag, leverage=lev, risk_pct=risk)
        if lev == 3.0: # Optimal tier
            opt_full_res = res
        lev_entry = {
            'tier': label,
            'max_leverage': lev,
            'risk_per_trade_pct': risk * 100,
            'trades': res['trades'],
            'win_rate': round(res['win_rate'], 2),
            'net_pnl': round(res['net_pnl'], 2),
            'return_pct': round(res['return_pct'], 2),
            'end_equity': round(res['end_equity'], 2),
            'pf': round(res['pf'], 2),
            'max_dd': round(res['max_dd'], 2),
            'reasons': res['reasons']
        }
        leverage_results.append(lev_entry)
        print(f"{label}: Net=+${res['net_pnl']:.2f} (+{res['return_pct']:.1f}%), PF={res['pf']:.2f}, MaxDD={res['max_dd']:.2f}%")
    results_report['leverage_scaling'] = leverage_results

    # Output path
    out_file = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_2_RISK_RESULTS.json'
    with open(out_file, 'w') as f:
        json.dump(results_report, f, indent=2)
    print(f"\n[DONE] Successfully saved complete risk optimization results to {out_file}")

if __name__ == '__main__':
    run_all_risk_experiments()
