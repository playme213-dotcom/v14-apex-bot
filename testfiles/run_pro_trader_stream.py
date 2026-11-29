import pandas as pd
import numpy as np
import json
import time

def run_pro_trader_stream():
    csv_path = '/home/local-ai/v21/SOL_USDT_1m_verified.csv'
    print("Loading 1m dataset...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime']).dt.tz_convert('UTC')
    n = len(df)
    print(f"Total 1m candles: {n} (From {df['datetime'].iloc[0]} to {df['datetime'].iloc[-1]})")

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    df['dt_5m'] = df['datetime'].dt.floor('5min')

    # Simulation state
    starting_balance = 10000.0
    equity = starting_balance
    risk_per_trade_pct = 0.015 # 1.5% risk
    trades = []
    
    position = None # None or dict
    last_exit_time = None
    cooldown_minutes = 30 # 30-min cooldown after an exit
    
    # We need a warmup window so HTF indicators exist (e.g. 200 4H bars = 800 hours = 48,000 1m bars)
    warmup_bars = 30000 # ~20 days of 1m data for warmup
    
    # Fast tracking: precompute closed 4H and 1H tables
    df_1h_all = df.groupby('dt_1h').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    })
    df_1h_all['ema20'] = df_1h_all['close'].ewm(span=20, adjust=False).mean()
    df_1h_all['ema50'] = df_1h_all['close'].ewm(span=50, adjust=False).mean()
    df_1h_all['atr'] = (df_1h_all['high'] - df_1h_all['low']).rolling(14).mean()

    df_4h_all = df.groupby('dt_4h').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'
    })
    df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
    df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()

    # Map fast lookup by index
    # At any minute t, the latest CLOSED 1h bar is the one strictly before df['dt_1h'].iloc[t]
    # The latest CLOSED 4h bar is strictly before df['dt_4h'].iloc[t]
    dt_1h_arr = df['dt_1h'].values
    dt_4h_arr = df['dt_4h'].values
    highs = df['high'].values
    lows = df['low'].values
    opens = df['open'].values
    closes = df['close'].values
    volumes = df['volume'].values
    datetimes = df['datetime'].values

    # Pre-index 1h and 4h series dictionaries for O(1) closed lookup
    h1_dict = df_1h_all.to_dict('index')
    h4_dict = df_4h_all.to_dict('index')

    h1_keys = sorted(list(h1_dict.keys()))
    h4_keys = sorted(list(h4_dict.keys()))
    
    # Helper to find latest closed key without lookahead
    import bisect
    print("Beginning candle-by-candle stream execution...")
    t0 = time.time()

    trade_id = 1
    
    # 5m rolling tracking
    curr_5m_open = opens[0]
    curr_5m_high = highs[0]
    curr_5m_low = lows[0]
    curr_5m_vol = volumes[0]
    last_closed_5m_high = None
    last_closed_5m_low = None
    last_closed_5m_close = None

    for t in range(warmup_bars, n):
        cur_dt = datetimes[t]
        cur_o = opens[t]
        cur_h = highs[t]
        cur_l = lows[t]
        cur_c = closes[t]
        cur_v = volumes[t]
        
        # 1. If currently in position, manage it FIRST with candle t (SL / TP1 / TP2)
        if position is not None:
            # Check Stop Loss
            if cur_h >= position['sl']:
                exit_price = position['sl']
                # If gap above SL
                if cur_o > position['sl']:
                    exit_price = cur_o
                pnl = (position['entry'] - exit_price) * position['curr_size']
                r = (position['entry'] - exit_price) / (position['sl_dist'])
                position['pnl'] += pnl
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = exit_price
                position['status'] = 'CLOSED'
                position['reason'] = 'SL' if not position['tp1_hit'] else 'BE_STOP'
                position['final_r'] = position['pnl'] / (position['init_risk_dollars'])
                equity += position['pnl']
                trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

            # Check TP1 (if not already hit)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                fill_price = position['tp1']
                close_size = position['init_size'] * 0.5
                pnl = (position['entry'] - fill_price) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['tp1_time'] = str(cur_dt)
                # Move SL to Breakeven
                position['sl'] = position['entry']

            # Check TP2 / Runner target
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                fill_price = position['tp2']
                pnl = (position['entry'] - fill_price) * position['curr_size']
                position['pnl'] += pnl
                position['exit_time'] = str(cur_dt)
                position['exit_price'] = fill_price
                position['status'] = 'CLOSED'
                position['reason'] = 'TP2_RUNNER'
                position['final_r'] = position['pnl'] / (position['init_risk_dollars'])
                equity += position['pnl']
                trades.append(position)
                last_exit_time = cur_dt
                position = None
                continue

        # 2. Check for New Entry Setup (Strict Short-Only)
        if position is None:
            # Check cooldown
            if last_exit_time is not None:
                mins_since = (cur_dt - last_exit_time) / np.timedelta64(1, 'm')
                if mins_since < cooldown_minutes:
                    continue

            # Find latest strictly closed 4H bar
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0:
                continue
            bar_4h = h4_dict[h4_keys[idx_4h]]

            # PRO RULE 1: Higher Timeframe Filter (4H MUST BE BEARISH)
            if bar_4h['ema20'] >= bar_4h['ema50']:
                continue # NEVER short when 4H trend is bullish!

            # Find latest strictly closed 1H bar
            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0:
                continue
            bar_1h = h1_dict[h1_keys[idx_1h]]

            # PRO RULE 2: 1H Structure Filter (Price below 1H EMA20 & Bearish Stack)
            if bar_1h['close'] > bar_1h['ema20'] or bar_1h['ema20'] > bar_1h['ema50']:
                continue

            # PRO RULE 3: Swing Resistance & Liquidity Rejection (1m & 5m Price Action)
            # Resistance is 90th percentile of last 60 1m bars
            lookback_high = np.max(highs[max(0, t-60):t])
            atr_1h = bar_1h['atr'] if not np.isnan(bar_1h['atr']) else 0.50

            # Price must be retesting near resistance (within 0.8% of swing high)
            if cur_h < lookback_high * 0.995:
                continue

            # Trigger Candle: Bearish rejection candle on 1m
            # Wick rejection: upper wick > body, and close < open
            candle_range = cur_h - cur_l
            if candle_range <= 0.05:
                continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)
            
            # Bearish pin bar or strong bearish engulfing at resistance
            is_rejection = (upper_wick >= body) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.60) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                # Stop loss placed above swing high with buffer
                sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                sl_dist = sl_price - entry_price

                # Validate minimum and maximum risk parameters
                if sl_dist < 0.20 or sl_dist > 2.50:
                    continue # Ignore invalid or too-wide risk

                risk_dollars = equity * risk_per_trade_pct
                position_size = risk_dollars / sl_dist
                
                # Targets: TP1 at 2.0R, TP2 at 3.5R
                tp1_price = round(entry_price - 2.0 * sl_dist, 2)
                tp2_price = round(entry_price - 3.5 * sl_dist, 2)

                position = {
                    'trade_id': trade_id,
                    'entry_time': str(cur_dt),
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': tp1_price,
                    'tp2': tp2_price,
                    'init_size': position_size,
                    'curr_size': position_size,
                    'init_risk_dollars': risk_dollars,
                    'tp1_hit': False,
                    'pnl': 0.0,
                    'status': 'OPEN',
                    'setup': '4H_Bearish_Resistance_Sweep',
                    '4h_ema20': round(bar_4h['ema20'], 2),
                    '4h_ema50': round(bar_4h['ema50'], 2),
                    '1h_close': round(bar_1h['close'], 2),
                }
                trade_id += 1

    t1 = time.time()
    print(f"Streamed {n} candles in {t1 - t0:.2f}s. Completed {len(trades)} trades.")
    
    # Save results
    with open('/home/local-ai/v21/pro_trader_stream_results.json', 'w') as f:
        json.dump(trades, f, indent=2)

    df_res = pd.DataFrame(trades)
    if len(df_res) > 0:
        win_count = len(df_res[df_res['pnl'] > 0])
        total_pnl = df_res['pnl'].sum()
        gross_profit = df_res[df_res['pnl'] > 0]['pnl'].sum()
        gross_loss = abs(df_res[df_res['pnl'] < 0]['pnl'].sum())
        pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
        win_rate = (win_count / len(df_res)) * 100
        
        # Max drawdown
        equity_curve = [starting_balance]
        for p in df_res['pnl']:
            equity_curve.append(equity_curve[-1] + p)
        eq_series = pd.Series(equity_curve)
        peak = eq_series.cummax()
        dd = (eq_series - peak) / peak
        max_dd = dd.min() * 100

        print("\n================== PRO TRADER PERFORMANCE REPORT ==================")
        print(f"Total Trades Taken: {len(df_res)}")
        print(f"Winning Trades:     {win_count} ({win_rate:.2f}%)")
        print(f"Losing Trades:      {len(df_res) - win_count} ({100 - win_rate:.2f}%)")
        print(f"Starting Capital:   ${starting_balance:,.2f}")
        print(f"Ending Capital:     ${starting_balance + total_pnl:,.2f}")
        print(f"Total Net PnL:      ${total_pnl:,.2f} ({(total_pnl / starting_balance) * 100:+.2f}%)")
        print(f"Profit Factor:      {pf:.2f}")
        print(f"Max Drawdown:       {max_dd:.2f}%")
        print("===================================================================\n")

if __name__ == '__main__':
    run_pro_trader_stream()
