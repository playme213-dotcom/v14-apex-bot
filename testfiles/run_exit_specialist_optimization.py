import pandas as pd
import numpy as np
import bisect
import time
import json
import itertools
from concurrent.futures import ProcessPoolExecutor

def load_data_and_precompute():
    t0 = time.time()
    csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
    print("[INIT] Loading 264,926 1m candles for Exit Specialist Architecture...")
    df = pd.read_csv(csv_path)
    df['datetime'] = pd.to_datetime(df['datetime'])

    df['dt_1h'] = df['datetime'].dt.floor('1h')
    df['dt_4h'] = df['datetime'].dt.floor('4h')
    df['dt_1d'] = df['datetime'].dt.floor('1D')

    print("[PRE-COMPUTE] Assembling Multi-Timeframe Indicators...")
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

    delta = df_1h_all['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df_1h_all['rsi'] = 100 - (100 / (1 + rs))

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

    lookback_bars = 60
    proximity_factor = 0.992
    h4_slope_threshold = -0.02

    # Vectorized / fast extraction of entry signals
    print("[PRE-COMPUTE] Identifying valid short entry candle triggers...")
    is_signal = np.zeros(n, dtype=bool)
    signal_entry = np.zeros(n, dtype=np.float64)
    signal_sl = np.zeros(n, dtype=np.float64)
    signal_sl_dist = np.zeros(n, dtype=np.float64)
    signal_atr = np.zeros(n, dtype=np.float64)

    for t in range(15000, n):
        cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
        idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
        if idx_1d < 0: continue
        b_1d = d1_dict[d1_keys[idx_1d]]
        if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
            continue

        cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
        idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
        if idx_4h < 0: continue
        b_4h = h4_dict[h4_keys[idx_4h]]
        if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > h4_slope_threshold:
            continue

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
        if highs[t] < lookback_high * proximity_factor:
            continue

        vol_ma = vol_mas[t]
        if not np.isnan(vol_ma) and volumes[t] < 0.85 * vol_ma:
            continue

        candle_range = highs[t] - lows[t]
        if candle_range <= 0.05: continue
        body = abs(closes[t] - opens[t])
        upper_wick = highs[t] - max(opens[t], closes[t])

        is_rejection = (upper_wick >= body * 1.2) and (closes[t] < opens[t])
        is_bear_engulf = (closes[t] < opens[t]) and (body / candle_range > 0.65) and (closes[t] < closes[t-1])

        if is_rejection or is_bear_engulf:
            entry_price = closes[t]
            sl_price = round(lookback_high + 0.25 * atr_1h, 2)
            sl_dist = sl_price - entry_price
            if 0.20 <= sl_dist <= 2.00:
                is_signal[t] = True
                signal_entry[t] = entry_price
                signal_sl[t] = sl_price
                signal_sl_dist[t] = sl_dist
                signal_atr[t] = atr_1h

    print(f"[PRE-COMPUTE] Done in {time.time()-t0:.2f}s. Pre-identified signals: {np.sum(is_signal)}")
    
    # Pre-extract arrays
    timestamps_min = (datetimes - datetimes[0]) / np.timedelta64(1, 'm')
    timestamps_min = timestamps_min.astype(np.int64)

    return {
        'n': n,
        'datetimes': datetimes,
        'timestamps_min': timestamps_min,
        'opens': opens,
        'highs': highs,
        'lows': lows,
        'closes': closes,
        'is_signal': is_signal,
        'signal_entry': signal_entry,
        'signal_sl': signal_sl,
        'signal_sl_dist': signal_sl_dist,
        'signal_atr': signal_atr
    }

def run_simulation(data, config):
    # Unpack config
    # 1. Breakeven
    # be_mode: 'R' (multiple of sl_dist) or 'ATR' (multiple of atr)
    # be_val: trigger value
    # be_offset: offset added/subtracted (e.g. 0.0 for pure breakeven, or +0.1R buffer)
    be_mode = config.get('be_mode', 'R')
    be_val = config.get('be_val', 1.0)
    be_offset = config.get('be_offset', 0.0)

    # 2. Asymmetric Take Profit
    # tp1_r, tp2_r, tp3_r
    # tp1_pct, tp2_pct, tp3_pct (must sum to 1.0)
    tp1_r = config.get('tp1_r', 2.0)
    tp1_pct = config.get('tp1_pct', 0.5)
    tp2_r = config.get('tp2_r', 3.5)
    tp2_pct = config.get('tp2_pct', 0.5)
    tp3_r = config.get('tp3_r', None) # optional third tier
    tp3_pct = config.get('tp3_pct', 0.0)

    # 3. Trailing Stop Architecture
    # trail_type: 'single' (legacy), 'multi_stage' (stage 1 locks +1R, stage 2 trails dynamically), or 'atr_step'
    trail_type = config.get('trail_type', 'single')
    trail_stage1_trigger_r = config.get('trail_stage1_trigger_r', 2.5)
    trail_stage1_lock_r = config.get('trail_stage1_lock_r', 1.0)
    trail_stage2_trigger_r = config.get('trail_stage2_trigger_r', 3.5)
    trail_stage2_lock_r = config.get('trail_stage2_lock_r', 2.0)
    trail_step_atr = config.get('trail_step_atr', 1.5) # for ATR trailing

    # 4. Stagnation / Time Decay Architecture
    # stag_mode: 'fixed' (flat minutes), 'decay_sl' (progressively tightening SL after T mins), or 'atr_decay'
    stag_minutes = config.get('stag_minutes', 180) # default 3h = 180m
    stag_mode = config.get('stag_mode', 'fixed')
    stag_decay_start_m = config.get('stag_decay_start_m', 90) # when SL decay begins

    # Capital & Sizing
    leverage = config.get('leverage', 1.0)
    risk_pct = config.get('risk_pct', 0.015)
    cooldown_mins = config.get('cooldown_mins', 90)

    timestamps_min = data['timestamps_min']
    opens = data['opens']
    highs = data['highs']
    lows = data['lows']
    closes = data['closes']
    is_signal = data['is_signal']
    signal_entry = data['signal_entry']
    signal_sl = data['signal_sl']
    signal_sl_dist = data['signal_sl_dist']
    signal_atr = data['signal_atr']
    n = data['n']

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    
    # State tracking
    in_pos = False
    entry_price = 0.0
    sl_price = 0.0
    init_sl = 0.0
    sl_dist = 0.0
    atr_val = 0.0
    entry_bar = 0
    entry_min = 0
    init_size = 0.0
    curr_size = 0.0
    trade_pnl = 0.0
    be_active = False
    tp1_hit = False
    tp2_hit = False
    trail_stage1_active = False
    trail_stage2_active = False
    highest_favorable_r = 0.0
    exit_reason = ""
    last_exit_min = -999999

    for t in range(15000, n):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # Manage open position
        if in_pos:
            mins_in = cur_t_min - entry_min
            # Track peak favorable excursion
            curr_r = (entry_price - cur_l) / sl_dist
            if curr_r > highest_favorable_r:
                highest_favorable_r = curr_r

            # --- Stagnation / Time-Decay Logic ---
            should_time_exit = False
            if stag_mode == 'fixed':
                if not tp1_hit and mins_in >= stag_minutes:
                    should_time_exit = True
            elif stag_mode == 'decay_sl':
                # If trade exceeds decay start without TP1, gradually lower SL towards breakeven
                if not tp1_hit and mins_in >= stag_decay_start_m:
                    fraction = min(1.0, (mins_in - stag_decay_start_m) / max(1.0, (stag_minutes - stag_decay_start_m)))
                    # Decays SL from initial SL down to entry + 0.1R
                    decayed_sl = init_sl - fraction * (init_sl - (entry_price + 0.1 * sl_dist))
                    if decayed_sl < sl_price:
                        sl_price = decayed_sl
                    if mins_in >= stag_minutes:
                        should_time_exit = True
            elif stag_mode == 'all_phase':
                # Stagnation applies even if TP1 hit if trade stagnates past stag_minutes
                if mins_in >= stag_minutes:
                    should_time_exit = True

            if should_time_exit:
                exit_price = cur_c
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({
                    'pnl': trade_pnl,
                    'reason': 'TIME_EXIT',
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # --- Dynamic ATR or R-based Breakeven Gate ---
            if not be_active:
                if be_mode == 'R':
                    be_trigger_dist = be_val * sl_dist
                else: # 'ATR'
                    be_trigger_dist = be_val * atr_val
                
                if cur_l <= entry_price - be_trigger_dist:
                    be_active = True
                    # Lock entry with offset (offset in sl_dist units)
                    sl_price = entry_price - be_offset * sl_dist

            # --- Multi-Stage / Dynamic Trailing Protocol ---
            if trail_type == 'single':
                # Legacy single-stage runner lock
                if tp1_hit and not trail_stage1_active:
                    if cur_l <= entry_price - trail_stage1_trigger_r * sl_dist:
                        trail_stage1_active = True
                        new_sl = entry_price - trail_stage1_lock_r * sl_dist
                        if new_sl < sl_price:
                            sl_price = new_sl
            elif trail_type == 'multi_stage':
                # Stage 1 lock
                if tp1_hit and not trail_stage1_active:
                    if cur_l <= entry_price - trail_stage1_trigger_r * sl_dist:
                        trail_stage1_active = True
                        new_sl = entry_price - trail_stage1_lock_r * sl_dist
                        if new_sl < sl_price:
                            sl_price = new_sl
                # Stage 2 lock
                if tp1_hit and not trail_stage2_active:
                    if cur_l <= entry_price - trail_stage2_trigger_r * sl_dist:
                        trail_stage2_active = True
                        new_sl = entry_price - trail_stage2_lock_r * sl_dist
                        if new_sl < sl_price:
                            sl_price = new_sl
            elif trail_type == 'continuous_atr':
                # Continuous ratchet trailing after TP1
                if tp1_hit:
                    # Ratchet SL behind price by trail_step_atr * atr_val
                    ratchet_sl = cur_c + trail_step_atr * atr_val
                    if ratchet_sl < sl_price:
                        sl_price = ratchet_sl

            # --- Stop Loss Execution ---
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                
                if not be_active:
                    reason = 'SL'
                elif trail_stage2_active:
                    reason = 'TRAIL_STAGE2'
                elif trail_stage1_active:
                    reason = 'TRAIL_STAGE1'
                else:
                    reason = 'BE_STOP'

                trades.append({
                    'pnl': trade_pnl,
                    'reason': reason,
                    'bars': t - entry_bar,
                    'highest_r': highest_favorable_r
                })
                last_exit_min = cur_t_min
                in_pos = False
                continue

            # --- Asymmetric Partial Take Profit Ladder ---
            # TP1
            if not tp1_hit:
                tp1_target = entry_price - tp1_r * sl_dist
                if cur_l <= tp1_target:
                    tp1_hit = True
                    close_size = init_size * tp1_pct
                    pnl = (entry_price - tp1_target) * close_size
                    trade_pnl += pnl
                    curr_size -= close_size
                    # Move to Breakeven automatically upon TP1
                    be_active = True
                    if entry_price < sl_price:
                        sl_price = entry_price
            
            # TP2
            if tp1_hit and not tp2_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    tp2_hit = True
                    if tp3_r is None:
                        # TP2 closes the remainder
                        pnl = (entry_price - tp2_target) * curr_size
                        trade_pnl += pnl
                        equity += trade_pnl
                        trades.append({
                            'pnl': trade_pnl,
                            'reason': 'TP2_RUNNER',
                            'bars': t - entry_bar,
                            'highest_r': highest_favorable_r
                        })
                        last_exit_min = cur_t_min
                        in_pos = False
                        continue
                    else:
                        close_size = init_size * tp2_pct
                        pnl = (entry_price - tp2_target) * close_size
                        trade_pnl += pnl
                        curr_size -= close_size

            # TP3 (if configured)
            if tp2_hit and tp3_r is not None:
                tp3_target = entry_price - tp3_r * sl_dist
                if cur_l <= tp3_target:
                    pnl = (entry_price - tp3_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl,
                        'reason': 'TP3_RUNNER',
                        'bars': t - entry_bar,
                        'highest_r': highest_favorable_r
                    })
                    last_exit_min = cur_t_min
                    in_pos = False
                    continue

        # Check for new entry
        if not in_pos:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            if is_signal[t]:
                entry_price = signal_entry[t]
                sl_price = signal_sl[t]
                init_sl = sl_price
                sl_dist = signal_sl_dist[t]
                atr_val = signal_atr[t]

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                max_allowable = (equity * leverage) / entry_price
                if position_size > max_allowable:
                    position_size = max_allowable

                in_pos = True
                entry_bar = t
                entry_min = cur_t_min
                init_size = position_size
                curr_size = position_size
                trade_pnl = 0.0
                be_active = False
                tp1_hit = False
                tp2_hit = False
                trail_stage1_active = False
                trail_stage2_active = False
                highest_favorable_r = 0.0

    # Calculate metrics
    if len(trades) == 0:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'calmar': 0.0}

    res_df = pd.DataFrame(trades)
    wins = res_df[res_df['pnl'] > 0]['pnl'].sum()
    losses = abs(res_df[res_df['pnl'] < 0]['pnl'].sum())
    pf = wins / losses if losses > 0 else 999.0
    net_pnl = res_df['pnl'].sum()
    win_count = len(res_df[res_df['pnl'] > 0])
    win_rate = (win_count / len(res_df)) * 100

    eq_curve = [starting_balance]
    for p in res_df['pnl']:
        eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    dd_series = ((s_eq - s_eq.cummax()) / s_eq.cummax()) * 100
    max_dd = dd_series.min()

    # Exit reason breakdown
    reasons = res_df['reason'].value_counts().to_dict()

    ret_pct = (net_pnl / starting_balance) * 100
    calmar = ret_pct / abs(max_dd) if abs(max_dd) > 0.001 else ret_pct

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 2),
        'reasons': reasons
    }

if __name__ == '__main__':
    ctx = load_data_and_precompute()
    baseline_cfg = {
        'be_mode': 'R', 'be_val': 1.0, 'be_offset': 0.0,
        'tp1_r': 2.0, 'tp1_pct': 0.5,
        'tp2_r': 3.5, 'tp2_pct': 0.5,
        'trail_type': 'single', 'trail_stage1_trigger_r': 2.5, 'trail_stage1_lock_r': 1.0,
        'stag_minutes': 180, 'stag_mode': 'fixed',
        'leverage': 1.0, 'risk_pct': 0.015
    }
    res = run_simulation(ctx, baseline_cfg)
    print("Baseline Unified Model Results:")
    print(res)
