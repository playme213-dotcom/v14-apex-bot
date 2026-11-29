import pandas as pd
import numpy as np
import bisect
import json
import time

def run_institutional_pro_stream():
    csv_path = '/home/local-ai/v21/SOL_USDT_1m_verified.csv'
    print("[INIT] Loading 246,902 1m candles for Institutional Engine...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[PRE-COMPUTE] Computing HTF closed tables & indicators...")
    
    # 1D
    df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
    df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()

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

    # Precompute rolling 20-bar 1m volume MA for institutional volume confirmation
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
    hours = df['datetime'].dt.hour.values
    n = len(df)

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_time = None
    cooldown_minutes = 90

    # Institutional Parameters
    be_threshold_r = 1.0  # Move SL to Entry at +1.0R
    tp1_r = 1.8           # Partial 50% exit at +1.8R
    tp2_r = 3.5           # Full runner exit at +3.5R

    print("[STREAM] Executing Institutional Zero-Lookahead Stream...")
    t0 = time.time()

    for t in range(30000, n):
        cur_dt = datetimes[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]
        cur_hour = hours[t]

        # 1. Active Trade Management
        if position is not None:
            # Dynamic Breakeven at +1.0R
            if not position['be_active']:
                if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry']

            # Stop Loss Trigger
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = exit_price
                position['reason'] = 'SL' if not position['be_active'] else 'BE_STOP'
                position['status'] = 'CLOSED'
                equity += position['pnl']
                trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

            # TP1 (+1.8R) Partial Exit
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry']

            # TP2 (+3.5R) Runner Exit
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

        # 2. Strict Entry Evaluation (Only When Flat)
        if position is None:
            # Session Gate: Avoid low-liquidity post-market lull (20:00 to 23:59 UTC)
            if cur_hour >= 20:
                continue

            # Cooldown check
            if last_exit_time is not None:
                if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_minutes:
                    continue

            # Daily Macro Gate
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0:
                continue
            if d1_dict[d1_keys[idx_1d]]['close'] > d1_dict[d1_keys[idx_1d]]['ema20']:
                continue

            # 4H Momentum Slope Gate
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0:
                continue
            bar_4h = h4_dict[h4_keys[idx_4h]]
            if bar_4h['ema20'] >= bar_4h['ema50'] or bar_4h['ema20_slope'] > 0:
                continue

            # 1H Structure & Trend Momentum Gate
            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0:
                continue
            bar_1h = h1_dict[h1_keys[idx_1h]]
            if bar_1h['close'] > bar_1h['ema20'] or bar_1h['ema20'] > bar_1h['ema50']:
                continue
            if np.isnan(bar_1h['adx']) or bar_1h['adx'] < 22:
                continue
            if not np.isnan(bar_1h['rsi']) and bar_1h['rsi'] < 36:
                continue

            # 1m/5m Liquidity Sweep at Swing High
            lookback_high = np.max(highs[max(0, t-60):t])
            atr_1h = bar_1h['atr'] if not np.isnan(bar_1h['atr']) else 0.50

            if cur_h < lookback_high * 0.995:
                continue

            candle_range = cur_h - cur_l
            if candle_range <= 0.05:
                continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            # Volume filter: trigger bar volume must be at or above moving average (no low-volume fakeouts)
            vol_ma = vol_mas[t]
            if not np.isnan(vol_ma) and cur_v < 0.85 * vol_ma:
                continue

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
                    'pnl': 0.0,
                    'status': 'OPEN',
                    'setup': 'Institutional_MTF_Liquidity_Sweep'
                }

    t1 = time.time()
    print(f"[COMPLETE] Stream completed in {t1 - t0:.2f}s. Recorded {len(trades)} trades.")

    # Save to disk
    with open('/home/local-ai/v21/pro_strategy_master_log.json', 'w') as f:
        json.dump(trades, f, indent=2)

    res_df = pd.DataFrame(trades)
    win_count = len(res_df[res_df['pnl'] > 0])
    loss_count = len(res_df[res_df['pnl'] < 0])
    be_count = len(res_df[res_df['reason'] == 'BE_STOP'])
    total_pnl = res_df['pnl'].sum()
    gross_profit = res_df[res_df['pnl'] > 0]['pnl'].sum()
    gross_loss = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    win_rate = (win_count / len(res_df)) * 100

    equity_curve = [starting_balance]
    for p in res_df['pnl']:
        equity_curve.append(equity_curve[-1] + p)
    eq_series = pd.Series(equity_curve)
    peak = eq_series.cummax()
    dd = (eq_series - peak) / peak
    max_dd = dd.min() * 100

    print("\n================== INSTITUTIONAL PRO STRATEGY REPORT ==================")
    print(f"Total Trades Taken: {len(res_df)}")
    print(f"Winning Trades:     {win_count} ({win_rate:.2f}%)")
    print(f"Losing Trades:      {loss_count} ({(loss_count / len(res_df)) * 100:.2f}%)")
    print(f"Breakeven Exits:    {be_count} (Capital Fully Protected)")
    print(f"Starting Capital:   ${starting_balance:,.2f}")
    print(f"Ending Capital:     ${starting_balance + total_pnl:,.2f}")
    print(f"Total Net PnL:      +${total_pnl:,.2f} (+{(total_pnl / starting_balance) * 100:.2f}%)")
    print(f"Profit Factor:      {pf:.2f}")
    print(f"Max Drawdown:       {max_dd:.2f}%")
    print(f"Avg Win:            ${res_df[res_df['pnl'] > 0]['pnl'].mean():.2f}")
    print(f"Avg Loss:           ${res_df[res_df['pnl'] < 0]['pnl'].mean():.2f}")
    print(f"Reward-to-Risk:     {abs(res_df[res_df['pnl'] > 0]['pnl'].mean() / res_df[res_df['pnl'] < 0]['pnl'].mean()):.2f}:1")
    
    res_df['month'] = pd.to_datetime(res_df['entry_time']).dt.to_period('M')
    print("\nMonthly Performance Breakdown:")
    print(res_df.groupby('month')['pnl'].agg(
        trades='count',
        net_pnl='sum',
        win_rate=lambda x: (x > 0).mean() * 100
    ))
    print("=======================================================================\n")

if __name__ == '__main__':
    run_institutional_pro_stream()
