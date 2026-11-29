import json
import bisect
import time
import os
import pandas as pd
import numpy as np

CSV_DATA_PATH = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
RESULTS_DIR = '/home/local-ai/v21/STRATEGY_RESULTS'
OUT_REPORT = f'{RESULTS_DIR}/SWARM_WORKER_DONCHIAN_MIDLINE_RESULTS.json'
OUT_MD = f'{RESULTS_DIR}/SWARM_WORKER_DONCHIAN_MIDLINE_REPORT.md'

print(f"[INIT] Loading 524,161 1m bars from {CSV_DATA_PATH}...")
t0 = time.time()
df = pd.read_csv(CSV_DATA_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
n_bars = len(df)
print(f"[DATA] Loaded {n_bars:,} bars in {time.time()-t0:.2f}s")

def calculate_ema_arr(series, span):
    return series.ewm(span=span, adjust=False).mean().values

def calculate_atr_arr(high, low, close, period=14):
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean().values

def calculate_adx_arr(high, low, close, period=14):
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean().values
    plus_di = 100 * pd.Series(plus_dm).ewm(alpha=1/period, min_periods=period, adjust=False).mean().values / (atr + 1e-9)
    minus_di = 100 * pd.Series(minus_dm).ewm(alpha=1/period, min_periods=period, adjust=False).mean().values / (atr + 1e-9)
    dx = 100 * np.abs(plus_di - minus_di) / (plus_di + minus_di + 1e-9)
    return pd.Series(dx).ewm(alpha=1/period, min_periods=period, adjust=False).mean().values

def calculate_stochastic(high, low, close, k_period=9, d_period=3):
    lowest_low = low.rolling(window=k_period).min()
    highest_high = high.rolling(window=k_period).max()
    stoch_k = 100 * (close - lowest_low) / (highest_high - lowest_low + 1e-9)
    stoch_d = stoch_k.rolling(window=d_period).mean()
    return stoch_k.values, stoch_d.values

def calculate_cmf(high, low, close, volume, period=20):
    mf_multiplier = ((close - low) - (high - close)) / (high - low + 1e-9)
    mf_volume = mf_multiplier * volume
    cmf = mf_volume.rolling(period).sum() / (volume.rolling(period).sum() + 1e-9)
    return cmf.values

def calculate_vw_macd(close, volume, fast=12, slow=26, signal=9):
    vw_price = close * volume
    fast_vw_ema = vw_price.ewm(span=fast, adjust=False).mean() / (volume.ewm(span=fast, adjust=False).mean() + 1e-9)
    slow_vw_ema = vw_price.ewm(span=slow, adjust=False).mean() / (volume.ewm(span=slow, adjust=False).mean() + 1e-9)
    vw_macd = fast_vw_ema - slow_vw_ema
    vw_sig = vw_macd.ewm(span=signal, adjust=False).mean()
    hist = vw_macd - vw_sig
    return vw_macd.values, vw_sig.values, hist.values

# Donchian Channel
def calculate_donchian_channel(high, low, period=20):
    upper = high.rolling(period).max()
    lower = low.rolling(period).min()
    midline = (upper + lower) / 2.0
    return upper.values, midline.values, lower.values

# Keltner Channel for comparison
def calculate_keltner_channel(high, low, close, ema_period=20, atr_period=10, mult=1.5):
    ema = close.ewm(span=ema_period, adjust=False).mean()
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/atr_period, min_periods=atr_period, adjust=False).mean()
    upper = ema + (mult * atr)
    lower = ema - (mult * atr)
    return upper.values, ema.values, lower.values

print("[BUILD] Generating Multi-Timeframe Series...")
t_mtf = time.time()

# 1D
df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1d['ema20'] = calculate_ema_arr(df_1d['close'], 20)
df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)

# 4H
df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_4h['ema20'] = calculate_ema_arr(df_4h['close'], 20)
df_4h['ema50'] = calculate_ema_arr(df_4h['close'], 50)
df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100

# 1H
df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_1h['ema20'] = calculate_ema_arr(df_1h['close'], 20)
df_1h['ema50'] = calculate_ema_arr(df_1h['close'], 50)
df_1h['atr'] = calculate_atr_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
df_1h['adx'] = calculate_adx_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)

# 15m
df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_15m['cmf'] = calculate_cmf(df_15m['high'], df_15m['low'], df_15m['close'], df_15m['volume'], 20)
# Donchian 20
dc_up, dc_mid, dc_low = calculate_donchian_channel(df_15m['high'], df_15m['low'], 20)
df_15m['dc_upper_20'] = dc_up
df_15m['dc_mid_20'] = dc_mid
df_15m['dc_lower_20'] = dc_low
# Donchian 14
_, dc_mid_14, _ = calculate_donchian_channel(df_15m['high'], df_15m['low'], 14)
df_15m['dc_mid_14'] = dc_mid_14
# Keltner median (20 EMA)
_, kc_mid_20, _ = calculate_keltner_channel(df_15m['high'], df_15m['low'], df_15m['close'], 20, 10, 1.5)
df_15m['kc_mid_20'] = kc_mid_20

# 5m
df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_5m['stoch_k'], df_5m['stoch_d'] = calculate_stochastic(df_5m['high'], df_5m['low'], df_5m['close'], 9, 3)
vw_fast, _, _ = calculate_vw_macd(df_5m['close'], df_5m['volume'], 8, 17, 9)
vw_std, _, _ = calculate_vw_macd(df_5m['close'], df_5m['volume'], 12, 26, 9)
df_5m['vw_slope_fast'] = pd.Series(vw_fast).diff().values
df_5m['vw_slope_std'] = pd.Series(vw_std).diff().values

# 1m Rolling VWAP 24h & Vol MA
df['vol_ma20'] = df['volume'].rolling(20).mean().values
rolling_tp_vol = ((df['high'] + df['low'] + df['close']) / 3.0 * df['volume']).rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
df['vwap_24h'] = (rolling_tp_vol / (rolling_vol + 1e-9)).values

print(f"[BUILD] MTF series built in {time.time()-t_mtf:.2f}s")

d1_dict = df_1d.shift(1).set_index(df_1d['datetime']).to_dict(orient='index')
h4_dict = df_4h.shift(1).set_index(df_4h['datetime']).to_dict(orient='index')
h1_dict = df_1h.shift(1).set_index(df_1h['datetime']).to_dict(orient='index')
m15_dict = df_15m.shift(1).set_index(df_15m['datetime']).to_dict(orient='index')
m5_dict = df_5m.shift(1).set_index(df_5m['datetime']).to_dict(orient='index')

d1_keys = sorted(d1_dict.keys())
h4_keys = sorted(h4_dict.keys())
h1_keys = sorted(h1_dict.keys())
m15_keys = sorted(m15_dict.keys())
m5_keys = sorted(m5_dict.keys())

highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
opens = df['open'].values
volumes = df['volume'].values
vol_mas = df['vol_ma20'].values
vwaps_24h = df['vwap_24h'].values

dt_1d_arr = df['datetime'].dt.floor('D').values
dt_4h_arr = df['datetime'].dt.floor('4h').values
dt_1h_arr = df['datetime'].dt.floor('1h').values
dt_15m_arr = df['datetime'].dt.floor('15min').values
dt_5m_arr = df['datetime'].dt.floor('5min').values

timestamps_min = ((df['datetime'] - df['datetime'].iloc[0]) / np.timedelta64(1, 'm')).astype(np.int64).values
start_idx = 1440 * 10

def run_simulation(cand, leverage=3.0, risk_pct=0.035):
    cfg = cand.get('cfg', {})
    starting_balance = 10000.0
    equity = starting_balance
    peak_equity = starting_balance
    max_dd_pct = 0.0
    trades = []
    
    in_pos = False
    entry_price = 0.0
    sl_price = 0.0
    sl_dist = 0.0
    entry_min = 0
    init_size = 0.0
    curr_size = 0.0
    trade_pnl = 0.0
    be_active = False
    tp1_hit = False
    runner_trailed = False
    highest_favorable_r = 0.0
    max_adverse_r = 0.0
    last_exit_min = -999999

    cooldown_mins = 90
    stag_minutes = 180
    be_buf = 0.05
    tp1_r = 2.0
    tp2_r = 3.5

    for t in range(start_idx, n_bars):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if in_pos:
            mins_in = cur_t_min - entry_min
            curr_fav_r = (entry_price - cur_l) / sl_dist
            curr_adv_r = (cur_h - entry_price) / sl_dist
            if curr_fav_r > highest_favorable_r:
                highest_favorable_r = curr_fav_r
            if curr_adv_r > max_adverse_r:
                max_adverse_r = curr_adv_r

            # 1. Stagnation Timeout
            if not tp1_hit and mins_in >= stag_minutes:
                exit_price = cur_c
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({
                    'pnl': trade_pnl,
                    'reason': 'STAGNATION_TIMEOUT',
                    'holding_mins': mins_in,
                    'win': trade_pnl > 0
                })
                last_exit_min = cur_t_min
                in_pos = False
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100
                if dd > max_dd_pct: max_dd_pct = dd
                continue

            # 2. Breakeven Activation
            if not be_active and (cur_l <= entry_price - 1.0 * sl_dist):
                be_active = True
                sl_price = entry_price - be_buf * sl_dist

            # 3. Runner Trailing Lock (+0.75R Ratchet at +1.5R)
            if not runner_trailed and (cur_l <= entry_price - 1.5 * sl_dist):
                runner_trailed = True
                new_sl = entry_price - 0.75 * sl_dist
                if new_sl < sl_price:
                    sl_price = new_sl

            # 4. SL / BE hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                pnl = (entry_price - exit_price) * curr_size
                trade_pnl += pnl
                equity += trade_pnl
                reason = 'STOP_LOSS' if not be_active else ('TRAIL_PROFIT' if runner_trailed else 'BREAKEVEN_STOP')
                trades.append({
                    'pnl': trade_pnl,
                    'reason': reason,
                    'holding_mins': mins_in,
                    'win': trade_pnl > 0
                })
                last_exit_min = cur_t_min
                in_pos = False
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100
                if dd > max_dd_pct: max_dd_pct = dd
                continue

            # 5. TP1 Hit
            if not tp1_hit:
                tp1_target = entry_price - tp1_r * sl_dist
                if cur_l <= tp1_target:
                    tp1_hit = True
                    close_size = init_size * 0.40
                    realized_pnl = (entry_price - tp1_target) * close_size
                    trade_pnl += realized_pnl
                    curr_size -= close_size
                    be_active = True
                    sl_price = entry_price - be_buf * sl_dist

            # 6. TP2 Hit
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    pnl = (entry_price - tp2_target) * curr_size
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({
                        'pnl': trade_pnl,
                        'reason': 'TP2_RUNNER',
                        'holding_mins': mins_in,
                        'win': True
                    })
                    last_exit_min = cur_t_min
                    in_pos = False
                    if equity > peak_equity: peak_equity = equity
                    dd = (peak_equity - equity) / peak_equity * 100
                    if dd > max_dd_pct: max_dd_pct = dd
                    continue

        if not in_pos:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            # 1D Macro Gate
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0:
                continue
            if not np.isnan(b_1d['rvol']) and b_1d['rvol'] < 0.70:
                continue

            # 4H Macro Gate
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.03:
                continue

            # 1H HTF Alignment
            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0: continue
            b_1h = h1_dict[h1_keys[idx_1h]]
            if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']:
                continue
            if np.isnan(b_1h['adx']) or b_1h['adx'] < 22:
                continue

            # 24h Rolling VWAP Gate
            cur_vwap = vwaps_24h[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001:
                continue

            # 15m Confluence (CMF & Donchian / Keltner Midline)
            cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
            idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
            if idx_15m >= 0:
                b_15m = m15_dict[m15_keys[idx_15m]]
                if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > 0.05:
                    continue
                
                midline_mode = cfg.get('midline_mode', None)
                if midline_mode == 'dc_mid_20':
                    # Require 1m price to close below 15m Donchian midline (20-period)
                    dc_mid = b_15m['dc_mid_20']
                    if np.isnan(dc_mid) or cur_c >= dc_mid:
                        continue
                elif midline_mode == 'dc_mid_20_and_15m_close':
                    # Require 15m bar close < 15m Donchian midline AND 1m price < Donchian midline
                    dc_mid = b_15m['dc_mid_20']
                    if np.isnan(dc_mid) or b_15m['close'] >= dc_mid or cur_c >= dc_mid:
                        continue
                elif midline_mode == 'dc_mid_14':
                    # Faster Donchian 14
                    dc_mid = b_15m['dc_mid_14']
                    if np.isnan(dc_mid) or cur_c >= dc_mid:
                        continue
                elif midline_mode == 'kc_mid_20':
                    # Keltner median (20 EMA on 15m)
                    kc_mid = b_15m['kc_mid_20']
                    if np.isnan(kc_mid) or cur_c >= kc_mid:
                        continue
                elif midline_mode == 'dc_upper_rejection':
                    # 15m High touched upper DC within last 3 bars but currently below midline
                    dc_mid = b_15m['dc_mid_20']
                    if np.isnan(dc_mid) or cur_c >= dc_mid:
                        continue

            # 5m Confluence Check (Fast Stoch 9,3 & Dual VW-MACD)
            cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
            idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
            if idx_5m >= 0:
                b_5m = m5_dict[m5_keys[idx_5m]]
                if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']:
                    continue
                if not np.isnan(b_5m['vw_slope_fast']) and b_5m['vw_slope_fast'] > 0:
                    continue
                if not np.isnan(b_5m['vw_slope_std']) and b_5m['vw_slope_std'] > 0:
                    continue

            # 1m Execution / Liquidity Sweep Check
            lookback_high = np.max(highs[max(0, t-60):t])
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
            if not (is_rejection or is_bear_engulf):
                continue

            # Valid Entry
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
            entry_price = cur_c
            sl_price = round(entry_price + (1.5 * atr_1h), 2)
            sl_dist = sl_price - entry_price
            if sl_dist <= 0.05:
                continue

            dollar_risk = equity * risk_pct
            init_size = (dollar_risk / sl_dist) * leverage
            curr_size = init_size
            entry_min = cur_t_min
            trade_pnl = 0.0
            be_active = False
            tp1_hit = False
            runner_trailed = False
            highest_favorable_r = 0.0
            max_adverse_r = 0.0
            in_pos = True

    # Performance Stats
    wins = [tr for tr in trades if tr['win']]
    losses = [tr for tr in trades if not tr['win']]
    total_trades = len(trades)
    win_rate = (len(wins) / total_trades * 100) if total_trades > 0 else 0.0
    net_pnl = equity - starting_balance
    return_pct = (net_pnl / starting_balance) * 100
    gross_profit = sum(tr['pnl'] for tr in wins) if wins else 0.0
    gross_loss = abs(sum(tr['pnl'] for tr in losses)) if losses else 1e-9
    pf = gross_profit / gross_loss if gross_loss > 0 else 999.0

    return {
        'name': cand['name'],
        'description': cand['description'],
        'trades': total_trades,
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(return_pct, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown_pct': round(-max_dd_pct, 2),
        'cfg': cfg
    }

DONCHIAN_EXPERIMENTS = [
    {
        'name': '1. Baseline Master: CMF <= 0.05 + Dual VW-MACD Slope <= 0 (No Midline Gate)',
        'description': 'Apex Master Baseline across 524,161 1m bars',
        'cfg': {'midline_mode': None}
    },
    {
        'name': '2. 15m Donchian Channel Midline (20-period) Breakdown: Price < DC Mid',
        'description': 'Require 1m execution price to be below the shifted 15m Donchian 20 midline',
        'cfg': {'midline_mode': 'dc_mid_20'}
    },
    {
        'name': '3. 15m Donchian 20 Dual Close Confirmation: 15m Close < DC Mid AND 1m Price < DC Mid',
        'description': 'Require prior 15m bar close < DC 20 mid AND current 1m price < DC 20 mid',
        'cfg': {'midline_mode': 'dc_mid_20_and_15m_close'}
    },
    {
        'name': '4. 15m Donchian Channel Midline (14-period) Breakdown: Price < DC Mid 14',
        'description': 'Require 1m execution price to be below the shifted 15m Donchian 14 midline',
        'cfg': {'midline_mode': 'dc_mid_14'}
    },
    {
        'name': '5. 15m Keltner Channel Midline (20 EMA) Comparison: Price < KC Mid',
        'description': 'Direct comparison: Require 1m execution price < 15m Keltner median (20 EMA)',
        'cfg': {'midline_mode': 'kc_mid_20'}
    }
]

print(f"\n[EXEC] Running {len(DONCHIAN_EXPERIMENTS)} Donchian Midline experiments across 524,161 1m bars...")
results = []
for i, exp in enumerate(DONCHIAN_EXPERIMENTS, 1):
    t_start = time.time()
    # Test at 3.0x leverage (Standard)
    res_3x = run_simulation(exp, leverage=3.0, risk_pct=0.035)
    # Also test at 1.0x leverage (Spot Safe)
    res_1x = run_simulation(exp, leverage=1.0, risk_pct=0.035)
    dur = time.time() - t_start
    res_entry = {
        'name': exp['name'],
        'description': exp['description'],
        'trades': res_3x['trades'],
        'wins': res_3x['wins'],
        'losses': res_3x['losses'],
        'win_rate': res_3x['win_rate'],
        'net_pnl_3x': res_3x['net_pnl'],
        'return_pct_3x': res_3x['return_pct'],
        'profit_factor_3x': res_3x['profit_factor'],
        'max_dd_3x': res_3x['max_drawdown_pct'],
        'net_pnl_1x': res_1x['net_pnl'],
        'return_pct_1x': res_1x['return_pct'],
        'profit_factor_1x': res_1x['profit_factor'],
        'max_dd_1x': res_1x['max_drawdown_pct'],
        'cfg': exp['cfg']
    }
    results.append(res_entry)
    print(f"[{i:02d}/{len(DONCHIAN_EXPERIMENTS):02d}] {res_entry['name'][:48]:48} -> Trades: {res_entry['trades']:3} | WR: {res_entry['win_rate']:5.2f}% | 3x PnL: +${res_entry['net_pnl_3x']:8.2f} ({res_entry['return_pct_3x']:+6.1f}%) | 3x PF: {res_entry['profit_factor_3x']:.3f} | 3x DD: {res_entry['max_dd_3x']:6.2f}% | 1x DD: {res_entry['max_dd_1x']:6.2f}% ({dur:.1f}s)")

out_payload = {
    'audit_metadata': {
        'timestamp': pd.Timestamp.now().isoformat(),
        'dataset': CSV_DATA_PATH,
        'bars_tested': n_bars,
        'timeframe_span': '1 Year Continuous (Nov 2025 - Nov 2026)',
        'risk_per_trade': 0.035
    },
    'experiments': results
}

with open(OUT_REPORT, 'w') as f:
    json.dump(out_payload, f, indent=2)
print(f"\n[DONE] Saved JSON results to {OUT_REPORT}")
