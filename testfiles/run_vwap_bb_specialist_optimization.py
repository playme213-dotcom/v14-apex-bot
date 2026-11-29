import os
import sys
import time
import json
import itertools
import pandas as pd
import numpy as np

print("[VWAP-SPECIALIST] Loading dataset and building aligned indicator pipelines...")
csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
t0 = time.time()
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_15m'] = df['datetime'].dt.floor('15min')

# HTFs
df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
df_1d_all['ema50'] = df_1d_all['close'].ewm(span=50, adjust=False).mean()
df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)

df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)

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

# 15m Bollinger Bands
df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_up_15'] = df_15m_all['bb_mid'] + 1.5 * df_15m_all['bb_std']
df_15m_all['bb_up_20'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_up_25'] = df_15m_all['bb_mid'] + 2.5 * df_15m_all['bb_std']

df['vol_ma20'] = df['volume'].rolling(20).mean()

d1_dict = df_1d_all.to_dict('index')
h4_dict = df_4h_all.to_dict('index')
h1_dict = df_1h_all.to_dict('index')
m15_dict = df_15m_all.to_dict('index')

import bisect
d1_keys = sorted(list(d1_dict.keys()))
h4_keys = sorted(list(h4_dict.keys()))
h1_keys = sorted(list(h1_dict.keys()))
m15_keys = sorted(list(m15_dict.keys()))

dt_1d_arr = df['dt_1d'].values
dt_4h_arr = df['dt_4h'].values
dt_1h_arr = df['dt_1h'].values
dt_15m_arr = df['dt_15m'].values

highs = df['high'].values
lows = df['low'].values
opens = df['open'].values
closes = df['close'].values
volumes = df['volume'].values
vol_mas = df['vol_ma20'].values
datetimes = df['datetime'].values
n = len(df)

print("[PRECOMPUTE] Calculating HTF gate filter array & 15m BB arrays...")
htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
bb_up_15_arr = np.zeros(n, dtype=np.float64)
bb_up_20_arr = np.zeros(n, dtype=np.float64)
bb_up_25_arr = np.zeros(n, dtype=np.float64)
bb_mid_arr = np.zeros(n, dtype=np.float64)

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
    if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > 0:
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

    htf_pass[t] = True
    if not np.isnan(b_1h['atr']):
        atr_1h_arr[t] = b_1h['atr']

    # Map 15m BB (strictly closed bars)
    cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
    idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
    if idx_15m >= 0:
        b_15m = m15_dict[m15_keys[idx_15m]]
        if not np.isnan(b_15m['bb_up_20']):
            bb_up_15_arr[t] = b_15m['bb_up_15']
            bb_up_20_arr[t] = b_15m['bb_up_20']
            bb_up_25_arr[t] = b_15m['bb_up_25']
            bb_mid_arr[t] = b_15m['bb_mid']

print(f"HTF Gate Filter complete: {htf_pass.sum():,} bars passed.")

# Dynamic Intraday VWAP & Standard Deviation Bands
print("[PRECOMPUTE] Calculating Dynamic Intraday VWAP & SD Bands (1.5, 2.0, 2.5)...")
date_grp = df['datetime'].dt.floor('D')
typical_price = (df['high'] + df['low'] + df['close']) / 3.0
tp_vol = typical_price * df['volume']
tp2_vol = (typical_price ** 2) * df['volume']

cum_tp_vol = tp_vol.groupby(date_grp).cumsum()
cum_tp2_vol = tp2_vol.groupby(date_grp).cumsum()
cum_vol = df['volume'].groupby(date_grp).cumsum()

vwap_s = cum_tp_vol / (cum_vol + 1e-9)
vwap_var = np.maximum(0.0, (cum_tp2_vol / (cum_vol + 1e-9)) - (vwap_s ** 2))
vwap_std_s = np.sqrt(vwap_var)

vwap_arr = vwap_s.values
vwap_std_arr = vwap_std_s.values
vwap_up_15_arr = (vwap_s + 1.5 * vwap_std_s).values
vwap_up_20_arr = (vwap_s + 2.0 * vwap_std_s).values
vwap_up_25_arr = (vwap_s + 2.5 * vwap_std_s).values

# Precompute rolling lookbacks for swing high (Worker 3 best = 60m)
high_s = pd.Series(highs)
rolling_high_60 = high_s.shift(1).rolling(60).max().values

# Volume ratio
vol_ratio_arr = volumes / (vol_mas + 1e-9)

def simulate_strategy(
    vwap_rule='none',              # 'none', 'below_vwap', 'below_vwap_02pct', 'reject_vwap', 'touch_vwap_sd15', 'touch_vwap_sd20', 'touch_vwap_sd25'
    bb_rule='none',                # 'none', 'touch_bb15', 'touch_bb20', 'touch_bb25', 'below_bb20', 'above_bb_mid'
    vol_breakout_mult=0.85,        # 0.7, 0.85, 1.0, 1.25, 1.5, 2.0
    swing_lookback_high=rolling_high_60,
    proximity_mult=0.992,          # 0.8% of swing high (Worker 3 optimal)
    wick_mult=1.2,                 # Worker 3 optimal
    engulf_thresh=0.65,            # Worker 3 optimal
    be_threshold_r=1.0,            # Worker 2 optimal
    tp1_r=1.8,                     # 1.8R or 2.0R
    tp2_r=3.5,                     # Worker 2 optimal
    trail_trigger_r=2.5,           # Worker 2 optimal
    trail_lock_r=1.0,              # Worker 2 optimal
    cooldown=90,                   # 90 bars
    risk_pct=0.015,                # 1.5% base
    stagnation_bars=180            # 3 hours stagnation cut
):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        # 1. Active trade management
        if position is not None:
            mins_in = t - position['entry_bar']

            # Dynamic Breakeven at +1.0R
            if not position['be_active']:
                if cur_l <= position['entry'] - be_threshold_r * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry']

            # Dynamic Profit Lock: Trail runner to +1.0R once +2.5R reached
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_STOP')
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # TP1: +1.8R
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry']

            # TP2: +3.5R
            elif position['tp1_hit'] and cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'TP2_RUNNER'
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # Stagnation exit
            elif mins_in >= stagnation_bars:
                exit_price = cur_c
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'STAGNATION'
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

        # 2. Entry evaluation
        if position is None:
            if t - last_exit_idx < cooldown:
                continue

            if not htf_pass[t]:
                continue

            lookback_high = swing_lookback_high[t]
            if np.isnan(lookback_high):
                continue

            # Proximity to swing high
            if cur_h < lookback_high * proximity_mult:
                continue

            # Volume filter
            vol_ratio = vol_ratio_arr[t]
            if np.isnan(vol_ratio) or vol_ratio < vol_breakout_mult:
                continue

            # VWAP Rule Filter
            v = vwap_arr[t]
            if vwap_rule == 'none':
                pass
            elif vwap_rule == 'below_vwap':
                # Price below VWAP (cur_c <= v)
                if cur_c > v:
                    continue
            elif vwap_rule == 'below_vwap_02pct':
                # Price strictly below VWAP + 0.2% tolerance
                if cur_c > v * 1.002:
                    continue
            elif vwap_rule == 'reject_vwap':
                # Bar tested above VWAP but closed below (rejection off VWAP line)
                if not (cur_h >= v and cur_c <= v):
                    continue
            elif vwap_rule == 'touch_vwap_sd15':
                # High pierced +1.5 SD VWAP envelope
                if cur_h < vwap_up_15_arr[t]:
                    continue
            elif vwap_rule == 'touch_vwap_sd20':
                # High pierced +2.0 SD VWAP envelope
                if cur_h < vwap_up_20_arr[t]:
                    continue
            elif vwap_rule == 'touch_vwap_sd25':
                # High pierced +2.5 SD VWAP envelope
                if cur_h < vwap_up_25_arr[t]:
                    continue

            # 15m Bollinger Band Rule Filter
            if bb_rule == 'none':
                pass
            elif bb_rule == 'touch_bb15':
                # High tested 15m Upper BB 1.5
                if cur_h < bb_up_15_arr[t] * 0.998 or bb_up_15_arr[t] == 0:
                    continue
            elif bb_rule == 'touch_bb20':
                # High tested 15m Upper BB 2.0
                if cur_h < bb_up_20_arr[t] * 0.998 or bb_up_20_arr[t] == 0:
                    continue
            elif bb_rule == 'touch_bb25':
                # High tested 15m Upper BB 2.5
                if cur_h < bb_up_25_arr[t] * 0.998 or bb_up_25_arr[t] == 0:
                    continue
            elif bb_rule == 'below_bb20':
                # Ensure 1m close is below 15m Upper BB 2.0 (avoid shorting into massive BB expansion breakout)
                if cur_c > bb_up_20_arr[t] and bb_up_20_arr[t] > 0:
                    continue
            elif bb_rule == 'above_bb_mid':
                # Ensure entry is in the upper half of 15m BB (reversion zone)
                if cur_c < bb_mid_arr[t] or bb_mid_arr[t] == 0:
                    continue

            # Candlestick validation
            candle_range = cur_h - cur_l
            if candle_range <= 0.05:
                continue

            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * wick_mult) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > engulf_thresh) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                sl_price = round(lookback_high + 0.25 * atr_1h_arr[t], 2)
                sl_dist = sl_price - entry_price
                if sl_dist < 0.20 or sl_dist > 2.00:
                    continue

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                position = {
                    'entry_bar': t,
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'tp1': round(entry_price - tp1_r * sl_dist, 2),
                    'tp2': round(entry_price - tp2_r * sl_dist, 2),
                    'init_size': position_size,
                    'curr_size': position_size,
                    'tp1_hit': False,
                    'be_active': False,
                    'runner_trailed': False,
                    'pnl': 0.0,
                }

    if len(trades) == 0:
        return None

    pnls = [tr['pnl'] for tr in trades]
    wins = [p for p in pnls if p > 0]
    losses = [abs(p) for p in pnls if p < 0]
    sum_wins = sum(wins)
    sum_losses = sum(losses)
    pf = sum_wins / sum_losses if sum_losses > 0 else 999.0
    net_pnl = sum(pnls)
    win_count = len(wins)
    loss_count = len(losses)
    win_rate = (win_count / len(trades)) * 100.0

    eq_curve = [starting_balance]
    for p in pnls:
        eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'avg_win': round(sum_wins / win_count, 2) if win_count > 0 else 0.0,
        'avg_loss': round(sum_losses / loss_count, 2) if loss_count > 0 else 0.0
    }

# 1. Baseline verification (Worker 3 optimal settings with no VWAP / BB constraints)
base_res = simulate_strategy(vwap_rule='none', bb_rule='none', vol_breakout_mult=0.85)
print(f"[BASELINE] Worker 3 Baseline (No VWAP/BB): Trades={base_res['trades']}, WR={base_res['win_rate']}%, Net=+${base_res['net_pnl']}, PF={base_res['pf']}, MaxDD={base_res['max_dd']}%")

# 2. Comprehensive Systematic Grid Search
vwap_rules = ['none', 'below_vwap', 'below_vwap_02pct', 'reject_vwap', 'touch_vwap_sd15', 'touch_vwap_sd20', 'touch_vwap_sd25']
bb_rules = ['none', 'touch_bb15', 'touch_bb20', 'touch_bb25', 'below_bb20', 'above_bb_mid']
vol_factors = [0.70, 0.85, 1.0, 1.25, 1.50, 2.0]

print(f"\n[GRID SEARCH] Exploring {len(vwap_rules) * len(bb_rules) * len(vol_factors)} parameter combinations across VWAP, Bollinger Bands & Volume Profiles...")

all_results = []
t_grid_start = time.time()
count = 0

for v_rule in vwap_rules:
    for b_rule in bb_rules:
        for v_mult in vol_factors:
            count += 1
            res = simulate_strategy(vwap_rule=v_rule, bb_rule=b_rule, vol_breakout_mult=v_mult)
            if res is not None:
                record = {
                    'vwap_rule': v_rule,
                    'bb_rule': b_rule,
                    'volume_breakout_factor': v_mult,
                    **res
                }
                all_results.append(record)

print(f"Grid search completed: {len(all_results)} valid runs in {time.time() - t_grid_start:.2f}s")

# Sort by Net PnL and Profit Factor
top_pnl = sorted(all_results, key=lambda x: x['net_pnl'], reverse=True)[:10]
top_pf = sorted([r for r in all_results if r['trades'] >= 50], key=lambda x: x['pf'], reverse=True)[:10]
top_low_dd = sorted([r for r in all_results if r['trades'] >= 60 and r['net_pnl'] > 7000], key=lambda x: abs(x['max_dd']))[:10]

print("\n--- TOP 5 BY NET PNL ---")
for r in top_pnl[:5]:
    print(f"VWAP: {r['vwap_rule']:18} | BB: {r['bb_rule']:14} | Vol: {r['volume_breakout_factor']:4}x -> Trades: {r['trades']:3} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:.3f} | DD: {r['max_dd']}%")

print("\n--- TOP 5 BY PROFIT FACTOR (min 50 trades) ---")
for r in top_pf[:5]:
    print(f"VWAP: {r['vwap_rule']:18} | BB: {r['bb_rule']:14} | Vol: {r['volume_breakout_factor']:4}x -> Trades: {r['trades']:3} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:.3f} | DD: {r['max_dd']}%")

print("\n--- TOP 5 BY MIN MAX DRAWDOWN (min 60 trades, PnL > $7,000) ---")
for r in top_low_dd[:5]:
    print(f"VWAP: {r['vwap_rule']:18} | BB: {r['bb_rule']:14} | Vol: {r['volume_breakout_factor']:4}x -> Trades: {r['trades']:3} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:.3f} | DD: {r['max_dd']}%")

# Save detailed JSON output
output_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_BB_RESULTS.json'
output_data = {
    'total_configurations_tested': len(all_results),
    'baseline_metrics': base_res,
    'top_by_net_pnl': top_pnl,
    'top_by_profit_factor': top_pf,
    'top_by_lowest_drawdown': top_low_dd,
    'all_results': all_results
}

with open(output_path, 'w') as f:
    json.dump(output_data, f, indent=2)

print(f"\n[SAVED] Full optimization audit exported to {output_path}")
