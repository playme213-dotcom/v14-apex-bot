import pandas as pd
import numpy as np
import bisect
import json
import time

def load_data(csv_path='/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'):
    print(f"[INIT] Loading 6-Month 1m Dataset: {csv_path}...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])
    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')
    return df

def precompute_base(df):
    print("[PRE-COMPUTE] Precomputing base 1H indicators and arrays...")
    # 1H Table (fixed structure)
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

    # 1m Rolling Volume
    vol_mas = df['volume'].rolling(20).mean().values

    # Base raw HTF tables
    df_1d_raw = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
    df_4h_raw = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()

    h1_dict = df_1h_all.to_dict('index')
    h1_keys = sorted(list(h1_dict.keys()))

    arrays = {
        'dt_1d_arr': df['dt_1d'].values,
        'dt_4h_arr': df['dt_4h'].values,
        'dt_1h_arr': df['dt_1h'].values,
        'highs': df['high'].values,
        'lows': df['low'].values,
        'opens': df['open'].values,
        'closes': df['close'].values,
        'volumes': df['volume'].values,
        'vol_mas': vol_mas,
        'datetimes': df['datetime'].values,
        'n': len(df)
    }

    return df_1d_raw, df_4h_raw, h1_dict, h1_keys, arrays

def compute_1d_indicators(df_1d_raw, ema_fast=20, ema_slow=50, compute_adx=True):
    df_1d = df_1d_raw.copy()
    df_1d['ema_fast'] = df_1d['close'].ewm(span=ema_fast, adjust=False).mean()
    df_1d['ema_slow'] = df_1d['close'].ewm(span=ema_slow, adjust=False).mean()
    df_1d['ema_fast_slope'] = df_1d['ema_fast'] - df_1d['ema_fast'].shift(1)
    df_1d['ema_slow_slope'] = df_1d['ema_slow'] - df_1d['ema_slow'].shift(1)

    if compute_adx:
        tr1 = df_1d['high'] - df_1d['low']
        tr2 = (df_1d['high'] - df_1d['close'].shift(1)).abs()
        tr3 = (df_1d['low'] - df_1d['close'].shift(1)).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr14 = tr.rolling(14).mean()
        up_move = df_1d['high'] - df_1d['high'].shift(1)
        down_move = df_1d['low'].shift(1) - df_1d['low']
        plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
        minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
        plus_di = 100 * (pd.Series(plus_dm, index=df_1d.index).rolling(14).mean() / atr14)
        minus_di = 100 * (pd.Series(minus_dm, index=df_1d.index).rolling(14).mean() / atr14)
        dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
        df_1d['adx'] = dx.rolling(14).mean()
    else:
        df_1d['adx'] = 0.0

    d1_dict = df_1d.to_dict('index')
    d1_keys = sorted(list(d1_dict.keys()))
    return d1_dict, d1_keys

def compute_4h_indicators(df_4h_raw, ema_fast=20, ema_slow=50, donchian_channel=False, channel_window=20):
    df_4h = df_4h_raw.copy()
    df_4h['ema_fast'] = df_4h['close'].ewm(span=ema_fast, adjust=False).mean()
    df_4h['ema_slow'] = df_4h['close'].ewm(span=ema_slow, adjust=False).mean()
    df_4h['ema_fast_slope'] = df_4h['ema_fast'] - df_4h['ema_fast'].shift(1)
    df_4h['ema_slow_slope'] = df_4h['ema_slow'] - df_4h['ema_slow'].shift(1)

    if donchian_channel:
        # Donchian channel lower / upper
        df_4h['channel_low'] = df_4h['low'].rolling(channel_window).min()
        df_4h['channel_high'] = df_4h['high'].rolling(channel_window).max()
        df_4h['channel_mid'] = (df_4h['channel_high'] + df_4h['channel_low']) / 2.0
    else:
        df_4h['channel_low'] = 0.0
        df_4h['channel_high'] = 0.0
        df_4h['channel_mid'] = 0.0

    h4_dict = df_4h.to_dict('index')
    h4_keys = sorted(list(h4_dict.keys()))
    return h4_dict, h4_keys

def run_simulation(arrays, d1_dict, d1_keys, h4_dict, h4_keys, h1_dict, h1_keys, macro_config):
    dt_1d_arr = arrays['dt_1d_arr']
    dt_4h_arr = arrays['dt_4h_arr']
    dt_1h_arr = arrays['dt_1h_arr']
    highs = arrays['highs']
    lows = arrays['lows']
    opens = arrays['opens']
    closes = arrays['closes']
    volumes = arrays['volumes']
    vol_mas = arrays['vol_mas']
    datetimes = arrays['datetimes']
    n = arrays['n']

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_time = None
    cooldown_minutes = 90

    be_threshold_r = 1.0
    tp1_r = 1.8
    tp2_r = 3.5

    # Config unpack
    # 1D params
    d1_rule = macro_config.get('d1_rule', 'close_ema20_and_slope')
    # choices:
    # 'close_ema20_and_slope': close <= ema20 and slope <= slope_th
    # 'close_ema50_and_slope': close <= ema50 and slope <= slope_th
    # 'ema20_lt_ema50_and_slope': ema20 <= ema50 and slope <= slope_th
    # 'close_lt_ema20_and_ema50': close <= ema20 and ema20 <= ema50
    d1_slope_threshold = macro_config.get('d1_slope_threshold', 0.0)
    d1_min_adx = macro_config.get('d1_min_adx', 0.0)

    # 4H params
    h4_rule = macro_config.get('h4_rule', 'ema20_lt_ema50_and_slope')
    # choices:
    # 'ema20_lt_ema50_and_slope': ema20 < ema50 and slope <= slope_th
    # 'close_lt_ema20_and_slope': close < ema20 and slope <= slope_th
    # 'ema_and_channel_break': ema20 < ema50 and (slope <= slope_th or close <= channel_mid)
    # 'close_lt_channel_mid': close <= channel_mid
    h4_slope_threshold = macro_config.get('h4_slope_threshold', 0.0)
    h4_require_channel_break = macro_config.get('h4_require_channel_break', False)

    for t in range(15000, n):
        cur_dt = datetimes[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        # 1. Manage Active Trade
        if position is not None:
            # Dynamic Breakeven at +1.0R
            if not position['be_active']:
                if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry']

            # Dynamic Profit Lock: Trail runner to +1.0R once +2.5R reached
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - 2.5 * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - 1.0 * position['sl_dist']

            # Stop Loss (Initial, Breakeven, or Trailed)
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

            # TP1: +1.8R (Take 50% profit, lock Breakeven)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry']

            # TP2: +3.5R (Runner target)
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

        # 2. Strict Zero-Lookahead Entry Rules
        if position is None:
            if last_exit_time is not None:
                if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_minutes:
                    continue

            # Daily Macro Gate
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]

            # 1D check
            if d1_rule == 'close_ema20_and_slope':
                if b_1d['close'] > b_1d['ema_fast'] or b_1d['ema_fast_slope'] > d1_slope_threshold:
                    continue
            elif d1_rule == 'close_ema50_and_slope':
                if b_1d['close'] > b_1d['ema_slow'] or b_1d['ema_slow_slope'] > d1_slope_threshold:
                    continue
            elif d1_rule == 'ema20_lt_ema50_and_slope':
                if b_1d['ema_fast'] > b_1d['ema_slow'] or b_1d['ema_fast_slope'] > d1_slope_threshold:
                    continue
            elif d1_rule == 'close_lt_ema20_and_ema50':
                if b_1d['close'] > b_1d['ema_fast'] or b_1d['ema_fast'] > b_1d['ema_slow'] or b_1d['ema_fast_slope'] > d1_slope_threshold:
                    continue

            if d1_min_adx > 0:
                if np.isnan(b_1d['adx']) or b_1d['adx'] < d1_min_adx:
                    continue

            # 4H Momentum Slope Gate
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]

            if h4_rule == 'ema20_lt_ema50_and_slope':
                if b_4h['ema_fast'] >= b_4h['ema_slow'] or b_4h['ema_fast_slope'] > h4_slope_threshold:
                    continue
            elif h4_rule == 'close_lt_ema20_and_slope':
                if b_4h['close'] >= b_4h['ema_fast'] or b_4h['ema_fast_slope'] > h4_slope_threshold:
                    continue
            elif h4_rule == 'close_and_ema_alignment':
                if b_4h['close'] >= b_4h['ema_fast'] or b_4h['ema_fast'] >= b_4h['ema_slow'] or b_4h['ema_fast_slope'] > h4_slope_threshold:
                    continue

            if h4_require_channel_break:
                # channel break: close must be below channel_mid or channel_low
                if b_4h['close'] > b_4h['channel_mid']:
                    continue

            # 1H Structure & Trend Gate (Fixed Pro Strategy)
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

            # 1m Liquidity Sweep at Swing High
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
                    'runner_trailed': False,
                    'pnl': 0.0,
                    'status': 'OPEN'
                }

    # Evaluate metrics
    if not trades:
        return {
            'trades_count': 0, 'win_rate': 0.0, 'profit_factor': 0.0,
            'net_pnl': 0.0, 'ending_capital': 10000.0, 'max_drawdown': 0.0,
            'trades': []
        }

    res_df = pd.DataFrame(trades)
    wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
    losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
    pf = round(wins / losses, 3) if losses > 0 else float('inf')
    net = round(res_df['pnl'].sum(), 2)
    win_count = len(res_df[res_df['pnl'] > 0])
    loss_count = len(res_df[res_df['pnl'] < 0])
    win_rate = round(win_count / len(res_df) * 100, 2)
    be_count = len(res_df[res_df['reason'] == 'BE_STOP'])
    trail_count = len(res_df[res_df['reason'] == 'TRAIL_PROFIT'])

    eq_curve = [starting_balance]
    for p in res_df['pnl']: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    drawdowns = (s_eq - s_eq.cummax()) / s_eq.cummax() * 100
    mdd = round(drawdowns.min(), 2)

    return {
        'trades_count': len(trades),
        'winning_trades': win_count,
        'losing_trades': loss_count,
        'be_count': be_count,
        'trail_count': trail_count,
        'win_rate': win_rate,
        'profit_factor': pf,
        'net_pnl': net,
        'ending_capital': round(starting_balance + net, 2),
        'max_drawdown': mdd,
        'return_pct': round((net / starting_balance) * 100, 2),
        'trades': trades
    }
