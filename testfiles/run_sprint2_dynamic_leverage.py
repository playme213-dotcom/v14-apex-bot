import pandas as pd
import numpy as np
import bisect
import json
import time

def run_sprint2_dynamic_volatility_leverage():
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print(f"[SPRINT 2] Loading data from {csv_path}...")
    t0 = time.time()
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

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

    # Use the optimized exit ladder:
    # BE threshold: 1.0R, BE buffer offset: +0.05R (monetizes scratches)
    # TP1: 2.0R (close 40%), TP2: 3.5R (close 60%), Trail: 2.5R (lock 1.0R), Stag: 3.0h, Cooldown: 90m
    be_threshold_r = 1.0
    be_buffer_r = 0.05
    tp1_r = 2.0
    tp2_r = 3.5
    trail_trigger_r = 2.5
    trail_lock_r = 1.0
    max_duration_hours = 3.0
    cooldown_mins = 90

    raw_trades = []
    position = None
    last_exit_time = None

    for t in range(15000, n):
        cur_dt = datetimes[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if position is not None:
            # Stagnation Exit
            if not position['tp1_hit']:
                mins_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')
                if mins_in >= max_duration_hours * 60:
                    exit_price = cur_c
                    position['exit_time'] = str(cur_dt)
                    position['exit_price'] = exit_price
                    position['reason'] = 'TIME_EXIT'
                    position['status'] = 'CLOSED'
                    position['legs'] = [{'exit_price': exit_price, 'fraction': 1.0, 'stage': 'STAGNATION'}]
                    raw_trades.append(position)
                    last_exit_time = cur_dt
                    position = None
                    continue

            # Breakeven Protection with +0.05R buffer
            if not position['be_active']:
                if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                    position['be_active'] = True
                    # Lock entry minus positive scratch buffer
                    position['sl'] = position['entry'] - be_buffer_r * position['sl_dist']

            # Runner Trailing Lock
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = exit_price
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_BUFFER_STOP')
                position['status'] = 'CLOSED'
                remaining_frac = 0.6 if position['tp1_hit'] else 1.0
                position['legs'].append({'exit_price': exit_price, 'fraction': remaining_frac, 'stage': position['reason']})
                raw_trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

            # TP1 (+2.0R, 40% partial)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - be_buffer_r * position['sl_dist']
                position['legs'].append({'exit_price': position['tp1'], 'fraction': 0.4, 'stage': 'TP1'})

            # TP2 (+3.5R, 60% runner)
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = position['tp2']
                position['reason'] = 'TP2_RUNNER'
                position['status'] = 'CLOSED'
                position['legs'].append({'exit_price': position['tp2'], 'fraction': 0.6, 'stage': 'TP2'})
                raw_trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

        # Entry logic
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
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.02:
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
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.80
            if cur_h < lookback_high * 0.992:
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

                position = {
                    'trade_id': len(raw_trades) + 1,
                    'entry_time': str(cur_dt),
                    'entry_dt': cur_dt,
                    'entry': entry_price,
                    'sl': sl_price,
                    'orig_sl': sl_price,
                    'sl_dist': sl_dist,
                    'atr_1h': atr_1h,
                    'tp1': round(entry_price - tp1_r * sl_dist, 2),
                    'tp2': round(entry_price - tp2_r * sl_dist, 2),
                    'tp1_hit': False,
                    'be_active': False,
                    'runner_trailed': False,
                    'legs': [],
                    'status': 'OPEN'
                }

    print(f"Base trade events captured: {len(raw_trades)} trades.")

    # Now evaluate Dynamic Volatility Scaling Models
    # Models to test:
    # 1. Benchmark Static: Fixed 2.0x, Fixed 3.0x, Fixed 4.0x
    # 2. Dynamic 2-Tier: High ATR (> median 0.76) -> 2.0x (risk 2.5%), Low ATR (<= 0.76) -> 4.0x (risk 4.5%)
    # 3. Dynamic 3-Tier: Low ATR (< 0.55) -> 4.0x (4.5% risk), Mid ATR (0.55-0.95) -> 3.0x (3.5% risk), High ATR (> 0.95) -> 2.0x (2.5% risk)
    # 4. Continuous Inverse Volatility Scaling: Leverage = np.clip(3.0 * (0.76 / atr), 1.5, 4.5)
    # 5. Volatility Regime with Threshold Sweep (ATR cutoffs from 0.60 to 1.00)

    def simulate_dynamic_vol_strategy(trade_list, regime_rule, name):
        starting_equity = 10000.0
        equity = starting_equity
        equity_curve = [equity]
        trade_records = []

        for tr in trade_list:
            if equity <= 100.0: break

            lev, risk_pct = regime_rule(tr['atr_1h'])
            risk_dollars = equity * risk_pct
            pos_size = risk_dollars / tr['sl_dist']
            notional = pos_size * tr['entry']
            max_notional = equity * lev
            if notional > max_notional:
                pos_size = max_notional / tr['entry']
                notional = max_notional

            trade_pnl = 0.0
            for leg in tr['legs']:
                leg_size = pos_size * leg['fraction']
                trade_pnl += (tr['entry'] - leg['exit_price']) * leg_size

            equity += trade_pnl
            equity_curve.append(equity)
            trade_records.append({
                'trade_id': tr['trade_id'],
                'entry_time': tr['entry_time'],
                'atr_1h': round(tr['atr_1h'], 3),
                'leverage_applied': round(lev, 2),
                'risk_pct_applied': round(risk_pct, 4),
                'pnl': round(trade_pnl, 2),
                'equity_after': round(equity, 2)
            })

        pnl_series = pd.Series([t['pnl'] for t in trade_records])
        wins = pnl_series[pnl_series > 0].sum()
        losses = abs(pnl_series[pnl_series < 0].sum())
        pf = wins / losses if losses > 0 else 999.0
        net_profit = equity - starting_equity
        ret_pct = (net_profit / starting_equity) * 100.0

        eq_s = pd.Series(equity_curve)
        cummax = eq_s.cummax()
        dd_s = (eq_s - cummax) / cummax
        max_dd = dd_s.min() * 100.0
        calmar = (ret_pct * 2.0) / abs(max_dd) if max_dd < 0 else 0.0
        win_count = len(pnl_series[pnl_series > 0])
        win_rate = (win_count / len(pnl_series)) * 100.0

        return {
            'name': name,
            'trades': len(trade_records),
            'win_rate': round(win_rate, 2),
            'net_profit': round(net_profit, 2),
            'return_pct': round(ret_pct, 2),
            'ending_equity': round(equity, 2),
            'profit_factor': round(pf, 3),
            'max_drawdown_pct': round(max_dd, 2),
            'calmar_ratio': round(calmar, 2),
            'trades_data': trade_records
        }

    experiments = []

    # Benchmark Fixed
    experiments.append(simulate_dynamic_vol_strategy(raw_trades, lambda atr: (2.0, 0.025), "Static 2.0x Benchmark"))
    experiments.append(simulate_dynamic_vol_strategy(raw_trades, lambda atr: (3.0, 0.035), "Static 3.0x Benchmark (Prop Sweet Spot)"))
    experiments.append(simulate_dynamic_vol_strategy(raw_trades, lambda atr: (4.0, 0.045), "Static 4.0x Benchmark (Aggressive)"))

    # Dynamic 2-Tier with ATR Cutoff Sweep
    for cutoff in [0.65, 0.75, 0.85, 0.95]:
        def make_rule(c):
            return lambda atr: (4.0, 0.045) if atr <= c else (2.0, 0.025)
        experiments.append(simulate_dynamic_vol_strategy(raw_trades, make_rule(cutoff), f"Dynamic 2-Tier (Cutoff ATR={cutoff:.2f})"))

    # Dynamic 3-Tier
    def rule_3tier(atr):
        if atr <= 0.60:
            return (4.0, 0.045) # Low ATR: tight consolidation, pump leverage
        elif atr <= 1.00:
            return (3.0, 0.035) # Mid ATR: standard baseline
        else:
            return (2.0, 0.025) # High ATR: wild volatility, throttle leverage
    experiments.append(simulate_dynamic_vol_strategy(raw_trades, rule_3tier, "Dynamic 3-Tier (4x Low / 3x Mid / 2x High ATR)"))

    # Continuous Inverse Volatility Scaling
    def rule_continuous(atr):
        # target notional risk scaled inversely
        lev = float(np.clip(3.0 * (0.76 / max(atr, 0.3)), 1.5, 4.5))
        risk = float(np.clip(0.035 * (0.76 / max(atr, 0.3)), 0.02, 0.05))
        return (lev, risk)
    experiments.append(simulate_dynamic_vol_strategy(raw_trades, rule_continuous, "Continuous Inverse-ATR Dynamic Scaling"))

    # Print summary table
    print("\n" + "="*95)
    print(f"{'Strategy Architecture':<42} | {'Net Profit':<12} | {'Return %':<10} | {'Max DD %':<10} | {'PF':<6} | {'Calmar':<6}")
    print("="*95)
    for exp in experiments:
        print(f"{exp['name']:<42} | ${exp['net_profit']:<11.2f} | +{exp['return_pct']:<9.2f}% | {exp['max_drawdown_pct']:<10.2f}% | {exp['profit_factor']:<6.3f} | {exp['calmar_ratio']:<6.2f}")
    print("="*95)

    # Save to JSON
    output_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_SPRINT2_DYNAMIC_VOL_RESULTS.json'
    clean_res = [{k: v for k, v in exp.items() if k != 'trades_data'} for exp in experiments]
    with open(output_path, 'w') as f:
        json.dump(clean_res, f, indent=2)
    print(f"\nSaved Sprint 2 results to {output_path}")

if __name__ == '__main__':
    run_sprint2_dynamic_volatility_leverage()
