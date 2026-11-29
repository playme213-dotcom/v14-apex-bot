import pandas as pd
import numpy as np
import itertools
import json
import time

csv_path = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv'
print(f"[INIT] Loading 1m dataset: {csv_path}")
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')

# Precompute HTF indicators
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

df['vol_ma20'] = df['volume'].rolling(20).mean()

d1_dict = df_1d_all.to_dict('index')
h4_dict = df_4h_all.to_dict('index')
h1_dict = df_1h_all.to_dict('index')

import bisect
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

print("[PRECOMPUTE] Calculating HTF gate filter array...")
htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)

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

print(f"HTF Gate Filter complete: {htf_pass.sum()} bars passed.")

# Precompute rolling lookbacks for swing high
high_s = pd.Series(highs)
lookback_dict = {
    30: high_s.shift(1).rolling(30).max().values,
    45: high_s.shift(1).rolling(45).max().values,
    60: high_s.shift(1).rolling(60).max().values,
    90: high_s.shift(1).rolling(90).max().values,
}

# Parameter Grids
lookbacks = [30, 45, 60, 90]
proximities = [0.003, 0.005, 0.008]       # 0.3%, 0.5%, 0.8% -> mult: 1 - prox
wick_ratios = [1.0, 1.2, 1.5]             # 1.0x, 1.2x, 1.5x
engulf_threshs = [0.60, 0.65, 0.70]       # 60%, 65%, 70%
vol_factors = [0.7, 0.85, 1.0, 1.2]       # 0.7x, 0.85x, 1.0x, 1.2x

param_combinations = list(itertools.product(lookbacks, proximities, wick_ratios, engulf_threshs, vol_factors))
print(f"[GRID SEARCH] Total combinations to simulate: {len(param_combinations)}")

def simulate(rolling_high, prox, wick_mult, engulf_thresh, vol_mult):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 90
    be_threshold_r = 1.0
    tp1_r = 1.8
    tp2_r = 3.5
    prox_mult = 1.0 - prox

    for t in range(15000, n):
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

        # 2. Entry
        if position is None:
            if t - last_exit_idx < cooldown:
                continue

            if not htf_pass[t]:
                continue

            lookback_high = rolling_high[t]
            if np.isnan(lookback_high):
                continue

            if cur_h < lookback_high * prox_mult:
                continue

            vol_ma = vol_mas[t]
            if not np.isnan(vol_ma) and cur_v < vol_mult * vol_ma:
                continue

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

                risk_dollars = equity * 0.015
                position_size = risk_dollars / sl_dist
                position = {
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
    avg_win = sum_wins / win_count if win_count > 0 else 0.0
    avg_loss = sum_losses / loss_count if loss_count > 0 else 0.0
    rr = avg_win / avg_loss if avg_loss > 0 else 0.0

    return {
        'trades': len(trades),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'avg_win': round(avg_win, 2),
        'avg_loss': round(avg_loss, 2),
        'rr': round(rr, 2),
        'final_equity': round(starting_balance + net_pnl, 2)
    }

results = []
t0 = time.time()
for idx, (lb, prox, wick, engulf, vol) in enumerate(param_combinations):
    r_high = lookback_dict[lb]
    metrics = simulate(r_high, prox, wick, engulf, vol)
    if metrics is not None:
        row = {
            'swing_lookback_min': lb,
            'proximity_threshold_pct': round(prox * 100, 2),
            'rejection_wick_ratio': wick,
            'bear_engulfing_threshold_pct': round(engulf * 100, 1),
            'volume_ma_factor': vol,
            **metrics
        }
        results.append(row)
    if (idx + 1) % 50 == 0 or (idx + 1) == len(param_combinations):
        print(f"Progress: {idx+1}/{len(param_combinations)} combinations simulated in {time.time()-t0:.1f}s")

res_df = pd.DataFrame(results)

# Sort by different criteria
# 1. Net PnL
res_df_by_pnl = res_df.sort_values(by='net_pnl', ascending=False)
# 2. Profit Factor (with minimum 80 trades for institutional sample significance)
sig_df = res_df[res_df['trades'] >= 80].copy()
sig_df_by_pf = sig_df.sort_values(by='pf', ascending=False)
# 3. Composite Score: (Return / MaxDD) * PF
sig_df['composite_score'] = (sig_df['return_pct'] / abs(sig_df['max_dd'])) * sig_df['pf']
sig_df_by_comp = sig_df.sort_values(by='composite_score', ascending=False)

print("\n--- TOP 5 BY NET PNL ---")
print(res_df_by_pnl[['swing_lookback_min','proximity_threshold_pct','rejection_wick_ratio','bear_engulfing_threshold_pct','volume_ma_factor','trades','win_rate','net_pnl','pf','max_dd']].head(5).to_string(index=False))

print("\n--- TOP 5 BY PROFIT FACTOR (>=80 TRADES) ---")
print(sig_df_by_pf[['swing_lookback_min','proximity_threshold_pct','rejection_wick_ratio','bear_engulfing_threshold_pct','volume_ma_factor','trades','win_rate','net_pnl','pf','max_dd']].head(5).to_string(index=False))

print("\n--- TOP 5 BY COMPOSITE CALMAR*PF (>=80 TRADES) ---")
print(sig_df_by_comp[['swing_lookback_min','proximity_threshold_pct','rejection_wick_ratio','bear_engulfing_threshold_pct','volume_ma_factor','trades','win_rate','net_pnl','pf','max_dd','composite_score']].head(5).to_string(index=False))

# Baseline parameters row
baseline = res_df[
    (res_df['swing_lookback_min'] == 60) &
    (res_df['proximity_threshold_pct'] == 0.5) &
    (res_df['rejection_wick_ratio'] == 1.2) &
    (res_df['bear_engulfing_threshold_pct'] == 65.0) &
    (res_df['volume_ma_factor'] == 0.85)
]
print("\n--- BASELINE CONFIGURATION ---")
print(baseline[['swing_lookback_min','proximity_threshold_pct','rejection_wick_ratio','bear_engulfing_threshold_pct','volume_ma_factor','trades','win_rate','net_pnl','pf','max_dd']].to_string(index=False))

# Parameter sensitivity analysis
print("\n--- SENSITIVITY BY SWING LOOKBACK ---")
print(res_df.groupby('swing_lookback_min')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_string())

print("\n--- SENSITIVITY BY PROXIMITY THRESHOLD ---")
print(res_df.groupby('proximity_threshold_pct')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_string())

print("\n--- SENSITIVITY BY REJECTION WICK RATIO ---")
print(res_df.groupby('rejection_wick_ratio')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_string())

print("\n--- SENSITIVITY BY BEAR ENGULFING THRESHOLD ---")
print(res_df.groupby('bear_engulfing_threshold_pct')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_string())

print("\n--- SENSITIVITY BY VOLUME FACTOR ---")
print(res_df.groupby('volume_ma_factor')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_string())

# Save complete JSON audit
output_json = {
    'total_configurations_tested': len(res_df),
    'baseline_metrics': baseline.to_dict('records')[0] if len(baseline) > 0 else {},
    'top_by_net_pnl': res_df_by_pnl.head(10).to_dict('records'),
    'top_by_profit_factor': sig_df_by_pf.head(10).to_dict('records'),
    'top_by_composite_score': sig_df_by_comp.head(10).to_dict('records'),
    'sensitivity_analysis': {
        'swing_lookback': res_df.groupby('swing_lookback_min')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_dict('index'),
        'proximity_threshold': res_df.groupby('proximity_threshold_pct')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_dict('index'),
        'rejection_wick_ratio': res_df.groupby('rejection_wick_ratio')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_dict('index'),
        'bear_engulfing_threshold': res_df.groupby('bear_engulfing_threshold_pct')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_dict('index'),
        'volume_factor': res_df.groupby('volume_ma_factor')[['trades','win_rate','net_pnl','pf','max_dd']].mean().to_dict('index')
    },
    'optimal_configuration': sig_df_by_comp.iloc[0].to_dict(),
    'all_results_summary': res_df.describe().to_dict()
}

out_path = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_3_EXECUTION_RESULTS.json'
with open(out_path, 'w') as f:
    json.dump(output_json, f, indent=2)

print(f"\n[DONE] Saved comprehensive execution results to {out_path}")
