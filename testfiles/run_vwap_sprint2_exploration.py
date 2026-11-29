import os
import sys
import time
import json
import itertools
import pandas as pd
import numpy as np

print("[VWAP-SPECIALIST: SPRINT 2] Initializing Multi-Anchor VWAP & 15m %b Exhaustion Explorer...")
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

# 15m Bollinger Bands and %b
df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_up'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_low'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
# Bollinger %b = (close - lower) / (upper - lower)
df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_low']) / (df_15m_all['bb_up'] - df_15m_all['bb_low'] + 1e-9)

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

print("[PRECOMPUTE] Calculating HTF gate filter array & 15m %b array...")
htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
bb_pct_b_arr = np.full(n, 0.50, dtype=np.float64)
bb_up_arr = np.zeros(n, dtype=np.float64)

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
    if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.02:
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

    # Map 15m Bollinger %b (strictly closed bars)
    cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
    idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
    if idx_15m >= 0:
        b_15m = m15_dict[m15_keys[idx_15m]]
        if not np.isnan(b_15m['bb_pct_b']):
            bb_pct_b_arr[t] = b_15m['bb_pct_b']
            bb_up_arr[t] = b_15m['bb_up']

# Precompute 1: Intraday Session VWAP (Midnight UTC reset)
print("[PRECOMPUTE] Calculating Session VWAP...")
date_grp = df['datetime'].dt.floor('D')
typical_price = (df['high'] + df['low'] + df['close']) / 3.0
tp_vol = typical_price * df['volume']
cum_tp_vol = tp_vol.groupby(date_grp).cumsum()
cum_vol = df['volume'].groupby(date_grp).cumsum()
session_vwap_arr = (cum_tp_vol / (cum_vol + 1e-9)).values

# Precompute 2: Rolling 24h VWAP (1440 bars rolling)
print("[PRECOMPUTE] Calculating Rolling 24h VWAP...")
rolling_tp_vol = tp_vol.rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
rolling_24h_vwap = rolling_tp_vol / (rolling_vol + 1e-9)
rolling_24h_vwap_arr = np.where(rolling_24h_vwap.isna(), session_vwap_arr, rolling_24h_vwap.values)

# Rolling high 60m lookback
high_s = pd.Series(highs)
rolling_high_60 = high_s.shift(1).rolling(60).max().values

# Volume ratio
vol_ratio_arr = volumes / (vol_mas + 1e-9)

print(f"Preparation complete in {time.time()-t0:.2f}s. Pre-running Sprint 2 Grid Simulation...")

def simulate_sprint2(
    vwap_confluence_mode='session_only',  # 'none', 'session_only', 'rolling_only', 'dual_vwap_below', 'dual_vwap_pinch', 'vwap_spread_favorable'
    bb_pct_b_min=0.0,                    # Min %b threshold (e.g. 0.0, 0.50, 0.70, 0.80, 0.85, 0.90, 0.95)
    bb_pct_b_max=1.0,                    # Max %b threshold (e.g. 1.0, 1.05, 1.10)
    leverage=3.0,
    risk_pct=0.035,
    be_offset_r=0.05,                    # Worker Exit discovery (+0.05R positive buffer)
    tp1_pct=0.40,                        # 40% TP1 / 60% TP2
    tp1_r=2.0,
    tp2_r=3.5,
    trail_trigger_r=2.5,
    trail_lock_r=1.0,
    stagnation_bars=180
):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 90

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        # 1. Manage active position
        if position is not None:
            mins_in = t - position['entry_bar']

            # Dynamic Breakeven at +1.0R with +0.05R positive buffer offset!
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # Dynamic Profit Lock: Trail runner to +1.0R once +2.5R reached
            if position['tp1_hit'] and not position['runner_trailed']:
                if cur_l <= position['entry'] - trail_trigger_r * position['sl_dist']:
                    position['runner_trailed'] = True
                    position['sl'] = position['entry'] - trail_lock_r * position['sl_dist']

            # Stop Loss (or Positive Buffer BE Stop)
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'SL' if not position['be_active'] else ('TRAIL_PROFIT' if position['runner_trailed'] else 'BE_BUFFER_STOP')
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # TP1: +2.0R (Close 40%)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['init_size'] * tp1_pct
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - be_offset_r * position['sl_dist']

            # TP2: +3.5R (Close remaining 60%)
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

            lookback_high = rolling_high_60[t]
            if np.isnan(lookback_high):
                continue

            # Proximity to swing high
            if cur_h < lookback_high * 0.992:
                continue

            # Volume filter
            vol_ratio = vol_ratio_arr[t]
            if np.isnan(vol_ratio) or vol_ratio < 0.85:
                continue

            # MULTI-ANCHOR VWAP CONFLUENCE
            s_vwap = session_vwap_arr[t]
            r_vwap = rolling_24h_vwap_arr[t]

            if vwap_confluence_mode == 'none':
                pass
            elif vwap_confluence_mode == 'session_only':
                # Price <= Session VWAP * 1.001 (Blueprint v3 baseline)
                if cur_c > s_vwap * 1.001:
                    continue
            elif vwap_confluence_mode == 'rolling_only':
                # Price <= Rolling 24h VWAP * 1.001
                if cur_c > r_vwap * 1.001:
                    continue
            elif vwap_confluence_mode == 'dual_vwap_below':
                # Price strictly below BOTH Session VWAP AND Rolling 24h VWAP
                if cur_c > s_vwap * 1.001 or cur_c > r_vwap * 1.001:
                    continue
            elif vwap_confluence_mode == 'dual_vwap_pinch':
                # Rejection occurring between Session VWAP and Rolling 24h VWAP (Pinch / Liquidity zone)
                v_min = min(s_vwap, r_vwap)
                v_max = max(s_vwap, r_vwap)
                if not (cur_l <= v_max and cur_h >= v_min):
                    continue
            elif vwap_confluence_mode == 'session_below_rolling':
                # Session VWAP is below Rolling 24h VWAP (Intraday trend is bearish relative to 24h structure)
                if s_vwap > r_vwap or cur_c > s_vwap * 1.001:
                    continue

            # 15M BOLLINGER %b EXHAUSTION GATE
            pct_b = bb_pct_b_arr[t]
            if pct_b < bb_pct_b_min or pct_b > bb_pct_b_max:
                continue

            # Candlestick validation
            candle_range = cur_h - cur_l
            if candle_range <= 0.05:
                continue

            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                sl_price = round(lookback_high + 0.25 * atr_1h_arr[t], 2)
                sl_dist = sl_price - entry_price
                if sl_dist < 0.20 or sl_dist > 2.00:
                    continue

                risk_dollars = equity * risk_pct
                position_size = risk_dollars / sl_dist
                max_size = (equity * leverage) / entry_price
                if position_size > max_size: position_size = max_size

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

# 1. Baseline Benchmark on Sprint 2 Foundation
base_bench = simulate_sprint2(vwap_confluence_mode='session_only', bb_pct_b_min=0.0, bb_pct_b_max=1.0)
print(f"[BENCHMARK] Blueprint v3 Baseline: Trades={base_bench['trades']}, WR={base_bench['win_rate']}%, Net=+${base_bench['net_pnl']}, PF={base_bench['pf']}, MaxDD={base_bench['max_dd']}%")

# 2. Multi-Anchor VWAP Variations
vwap_modes = ['none', 'session_only', 'rolling_only', 'dual_vwap_below', 'dual_vwap_pinch', 'session_below_rolling']
# 3. 15m Bollinger %b Exhaustion Windows
# e.g. entry when %b is in upper half [0.5, 1.0], [0.6, 1.0], [0.7, 1.0], [0.75, 1.05], [0.80, 1.10]
pct_b_windows = [
    (0.0, 1.0, 'No %b Filter (<= 1.0)'),
    (0.0, 0.95, 'Overextension Guard (<= 0.95)'),
    (0.40, 1.0, 'Upper Half Rebound (0.40 - 1.0)'),
    (0.50, 1.0, 'Upper Half Mean Reversion (0.50 - 1.0)'),
    (0.60, 1.0, 'Strong Pullback (0.60 - 1.0)'),
    (0.70, 1.05, 'Upper Band Exhaustion (0.70 - 1.05)'),
    (0.75, 1.10, 'Peak Band Stretch (0.75 - 1.10)'),
]

print(f"\n[SPRINT 2 GRID] Testing {len(vwap_modes) * len(pct_b_windows)} parameter configurations...")
results_sprint2 = []

for v_mode in vwap_modes:
    for b_min, b_max, label in pct_b_windows:
        res = simulate_sprint2(vwap_confluence_mode=v_mode, bb_pct_b_min=b_min, bb_pct_b_max=b_max)
        if res is not None:
            results_sprint2.append({
                'vwap_mode': v_mode,
                'bb_pct_b_min': b_min,
                'bb_pct_b_max': b_max,
                'bb_label': label,
                **res
            })

print(f"Sprint 2 Grid Search Complete: {len(results_sprint2)} valid runs.")

# Sort results
top_pnl = sorted(results_sprint2, key=lambda x: x['net_pnl'], reverse=True)
top_pf = sorted([r for r in results_sprint2 if r['trades'] >= 40], key=lambda x: x['pf'], reverse=True)
top_safe = sorted([r for r in results_sprint2 if r['trades'] >= 60 and r['net_pnl'] > 5000], key=lambda x: abs(x['max_dd']))

print("\n--- TOP 5 SPRINT 2 CONFIGS BY NET PNL ---")
for r in top_pnl[:5]:
    print(f"VWAP: {r['vwap_mode']:22} | %b: {r['bb_label']:32} -> Trades: {r['trades']:3} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:.3f} | DD: {r['max_dd']}%")

print("\n--- TOP 5 SPRINT 2 CONFIGS BY PROFIT FACTOR (min 40 trades) ---")
for r in top_pf[:5]:
    print(f"VWAP: {r['vwap_mode']:22} | %b: {r['bb_label']:32} -> Trades: {r['trades']:3} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:.3f} | DD: {r['max_dd']}%")

print("\n--- TOP 5 SPRINT 2 CONFIGS BY MIN MAX DRAWDOWN (min 60 trades, Net > $5,000) ---")
for r in top_safe[:5]:
    print(f"VWAP: {r['vwap_mode']:22} | %b: {r['bb_label']:32} -> Trades: {r['trades']:3} | WR: {r['win_rate']}% | PnL: +${r['net_pnl']:8.2f} | PF: {r['pf']:.3f} | DD: {r['max_dd']}%")

# Save detailed JSON output
output_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_SPRINT2_RESULTS.json'
with open(output_path, 'w') as f:
    json.dump({
        'benchmark': base_bench,
        'top_by_net_pnl': top_pnl[:10],
        'top_by_profit_factor': top_pf[:10],
        'top_by_min_drawdown': top_safe[:10],
        'all_results': results_sprint2
    }, f, indent=2)

print(f"\n[SAVED] Sprint 2 audit exported to {output_path}")
