import sys
import os
import time
import json
import bisect
import numpy as np
import pandas as pd
from datetime import datetime

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_1YEAR_RESULTS.json'
OUT_REPORT = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_1YEAR_REPORT.md'

def calculate_ema_arr(series, span):
    return series.ewm(span=span, adjust=False).mean().values

def calculate_atr_arr(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(period).mean().values

def calculate_adx_arr(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()
    up = high - high.shift(1)
    down = low.shift(1) - low
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    plus_di = 100 * (pd.Series(plus_dm, index=high.index).rolling(period).mean() / (atr + 1e-9))
    minus_di = 100 * (pd.Series(minus_dm, index=high.index).rolling(period).mean() / (atr + 1e-9))
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
    return dx.rolling(period).mean().values

def calculate_cmf(high, low, close, volume, period=20):
    mf_multiplier = ((close - low) - (high - close)) / (high - low + 1e-9)
    mf_volume = mf_multiplier * volume
    cmf = mf_volume.rolling(period).sum() / (volume.rolling(period).sum() + 1e-9)
    return cmf.values

def calculate_stochastic(high, low, close, k_period=9, d_period=3):
    lowest_low = low.rolling(k_period).min()
    highest_high = high.rolling(k_period).max()
    stoch_k = 100 * ((close - lowest_low) / (highest_high - lowest_low + 1e-9))
    stoch_d = stoch_k.rolling(d_period).mean()
    return stoch_k.values, stoch_d.values

print("[1-YEAR MONTE CARLO] Loading dataset...")
df = pd.read_csv(CSV_1YEAR)
df['datetime'] = pd.to_datetime(df['datetime'])
n_bars = len(df)
print(f"Loaded {n_bars:,} bars.")

print("Precomputing indicators...")
df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1d['ema20'] = calculate_ema_arr(df_1d['close'], 20)
df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100

df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_4h['ema20'] = calculate_ema_arr(df_4h['close'], 20)
df_4h['ema50'] = calculate_ema_arr(df_4h['close'], 50)
df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100

df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1h['ema20'] = calculate_ema_arr(df_1h['close'], 20)
df_1h['ema50'] = calculate_ema_arr(df_1h['close'], 50)
df_1h['atr'] = calculate_atr_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
df_1h['adx'] = calculate_adx_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)

df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_15m['cmf'] = calculate_cmf(df_15m['high'], df_15m['low'], df_15m['close'], df_15m['volume'], 20)

df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_5m['stoch_k'], df_5m['stoch_d'] = calculate_stochastic(df_5m['high'], df_5m['low'], df_5m['close'], 9, 3)

df['vol_ma20'] = df['volume'].rolling(20).mean().values
rolling_tp_vol = ((df['high'] + df['low'] + df['close']) / 3.0 * df['volume']).rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
df['vwap_24h'] = (rolling_tp_vol / (rolling_vol + 1e-9)).values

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

dt_1d_arr = df['datetime'].dt.floor('1D').values
dt_4h_arr = df['datetime'].dt.floor('4h').values
dt_1h_arr = df['datetime'].dt.floor('1h').values
dt_15m_arr = df['datetime'].dt.floor('15min').values
dt_5m_arr = df['datetime'].dt.floor('5min').values

dts = df['datetime'].values
opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values
vol_mas = df['vol_ma20'].values
vwaps_24h = df['vwap_24h'].values
start_idx = 15000

print("Simulating baseline trade sequence...")

def simulate_strategy(lev=2.5, risk_pct=0.030, stag_minutes=150, cooldown_mins=90, cmf_max=0.08, adx_min=22, be_buf=0.05, tp1_r=2.0, tp2_r=3.5, trail_trigger=2.5, trail_lock=1.0):
    starting_balance = 10000.0
    equity = starting_balance
    position = None
    trades = []
    last_exit_time = None

    for t in range(start_idx, n_bars):
        cur_dt = dts[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if position is not None:
            entry = position['entry']
            sl = position['sl']
            sl_dist = position['sl_dist']
            curr_size = position['curr_size']
            minutes_in = (cur_dt - position['entry_dt']) / np.timedelta64(1, 'm')

            # SL Check
            if cur_h >= sl:
                exit_price = sl
                pnl = (entry - exit_price) * curr_size
                equity += pnl
                position['pnl'] += pnl
                position['exit_time'] = cur_dt
                position['exit_price'] = exit_price
                position['exit_reason'] = 'BREAKEVEN_SCRATCH_STOP' if position['be_active'] else 'STOP_LOSS'
                position['pnl_pct'] = (position['pnl'] / position['init_equity']) * 100.0
                trades.append(position)
                position = None
                last_exit_time = cur_dt
                continue

            # BE activation
            if not position['be_active'] and (entry - cur_l) >= (1.0 * sl_dist):
                position['be_active'] = True
                position['sl'] = round(entry - (be_buf * sl_dist), 2)

            # Trail activation
            if not position['runner_trailed'] and (entry - cur_l) >= (trail_trigger * sl_dist):
                position['runner_trailed'] = True
                position['sl'] = round(entry - (trail_lock * sl_dist), 2)

            # TP1 partial (+2.0R, close 40%)
            if not position['tp1_hit'] and (entry - cur_l) >= (tp1_r * sl_dist):
                position['tp1_hit'] = True
                partial_size = position['init_size'] * 0.40
                pnl = (entry - (entry - tp1_r * sl_dist)) * partial_size
                equity += pnl
                position['pnl'] += pnl
                position['curr_size'] -= partial_size
                position['be_active'] = True
                position['sl'] = round(entry - (be_buf * sl_dist), 2)

            # TP2 runner (+3.5R, close remaining 60%)
            if position['tp1_hit'] and (entry - cur_l) >= (tp2_r * sl_dist):
                pnl = (entry - (entry - tp2_r * sl_dist)) * position['curr_size']
                equity += pnl
                position['pnl'] += pnl
                position['exit_time'] = cur_dt
                position['exit_price'] = round(entry - tp2_r * sl_dist, 2)
                position['exit_reason'] = 'TP2_RUNNER_PROFIT'
                position['pnl_pct'] = (position['pnl'] / position['init_equity']) * 100.0
                trades.append(position)
                position = None
                last_exit_time = cur_dt
                continue

            # Stagnation exit
            if not position['tp1_hit'] and minutes_in >= stag_minutes:
                exit_price = cur_c
                pnl = (entry - exit_price) * curr_size
                equity += pnl
                position['pnl'] += pnl
                position['exit_time'] = cur_dt
                position['exit_price'] = exit_price
                position['exit_reason'] = 'STAGNATION_TIMEOUT'
                position['pnl_pct'] = (position['pnl'] / position['init_equity']) * 100.0
                trades.append(position)
                position = None
                last_exit_time = cur_dt
                continue

        else:
            if last_exit_time is not None:
                if (cur_dt - last_exit_time) / np.timedelta64(1, 'm') < cooldown_mins:
                    continue

            # 1D & 4H
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0: continue

            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.02: continue

            # 1H
            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0: continue
            b_1h = h1_dict[h1_keys[idx_1h]]
            if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']: continue
            if np.isnan(b_1h['adx']) or b_1h['adx'] < adx_min: continue

            # Rolling 24h VWAP
            cur_vwap = vwaps_24h[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001: continue

            # 15m CMF
            cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
            idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
            if idx_15m >= 0:
                b_15m = m15_dict[m15_keys[idx_15m]]
                if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > cmf_max:
                    continue

            # 5m Stoch
            cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
            idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
            if idx_5m >= 0:
                b_5m = m5_dict[m5_keys[idx_5m]]
                if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']:
                    continue

            # 1m Liquidity Sweep
            lookback_high = np.max(highs[max(0, t-60):t])
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
            if cur_h < lookback_high * 0.992: continue

            vol_ma = vol_mas[t]
            if not np.isnan(vol_ma) and cur_v < 0.85 * vol_ma: continue

            candle_range = cur_h - cur_l
            if candle_range <= 0.05: continue
            body = abs(cur_c - cur_o)
            upper_wick = cur_h - max(cur_o, cur_c)

            is_rejection = (upper_wick >= body * 1.2) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / candle_range > 0.65) and (cur_c < closes[t-1])

            if is_rejection or is_bear_engulf:
                entry_price = cur_c
                sl_price = round(lookback_high + 0.25 * atr_1h, 2)
                sl_dist = round(sl_price - entry_price, 2)
                if sl_dist < 0.20 or sl_dist > 2.00: continue

                risk_dollars = equity * risk_pct
                pos_size = risk_dollars / sl_dist
                max_size = (equity * lev) / entry_price
                if pos_size > max_size: pos_size = max_size

                position = {
                    'entry': entry_price,
                    'sl': sl_price,
                    'sl_dist': sl_dist,
                    'init_size': pos_size,
                    'curr_size': pos_size,
                    'entry_dt': cur_dt,
                    'init_equity': equity,
                    'be_active': False,
                    'tp1_hit': False,
                    'runner_trailed': False,
                    'pnl': 0.0
                }

    res_df = pd.DataFrame(trades)
    return res_df, equity

# 1. Run simulation across tiers: 1x, 2.5x, 3x, 5x
leverage_configs = [
    (1.0, 0.015, "1.0x Spot Safe"),
    (2.5, 0.030, "2.5x Prop Conservative"),
    (3.0, 0.035, "3.0x Prop Sweet Spot"),
    (5.0, 0.050, "5.0x Max Strike")
]

sim_trades_by_tier = {}
for lev, risk, name in leverage_configs:
    t_start = time.time()
    trades_df, final_eq = simulate_strategy(lev=lev, risk_pct=risk)
    sim_trades_by_tier[f"{lev}x"] = {
        'trades': trades_df,
        'final_equity': final_eq,
        'name': name,
        'risk_pct': risk,
        'lev': lev
    }
    print(f"[{name}] {len(trades_df)} trades, Final Equity: ${final_eq:,.2f} in {time.time()-t_start:.1f}s")

# 2. Monte Carlo 10,000 Reshuffles
print("\nStarting 10,000-iteration Monte Carlo Trade Order Reshuffle...")
np.random.seed(42)
N_ITER = 10000

monte_carlo_results = {}

for tier_key, data_tier in sim_trades_by_tier.items():
    trades_df = data_tier['trades']
    pnl_pcts = trades_df['pnl_pct'].values # pnl as % of equity at entry
    n_t = len(pnl_pcts)
    
    # We will simulate compound equity curve: equity_t = equity_{t-1} * (1 + pnl_pct / 100)
    # Shuffling trade order:
    max_dds = np.zeros(N_ITER)
    final_equities = np.zeros(N_ITER)
    breach_10_count = 0
    breach_5_daily_count = 0
    ruin_50_count = 0
    ruin_100_count = 0
    
    # Also calculate daily DD in shuffled sequence:
    # We can assign approximate trade daily clusters or assume trades per day
    # Or measure intra-day peak-to-trough (e.g. within 2 consecutive trades or worst single trade DD)
    
    for i in range(N_ITER):
        shuffled_pnl_pct = np.random.permutation(pnl_pcts)
        # Compound growth factors
        factors = 1.0 + (shuffled_pnl_pct / 100.0)
        # Prevent equity dropping below 0
        cum_equity = np.cumprod(factors)
        cum_equity = np.insert(cum_equity, 0, 1.0)
        
        # Peak equity
        running_max = np.maximum.accumulate(cum_equity)
        drawdowns = (cum_equity - running_max) / running_max
        max_dd = np.min(drawdowns) * 100.0 # negative percentage
        max_dds[i] = max_dd
        final_equities[i] = cum_equity[-1] * 10000.0
        
        if max_dd <= -10.0:
            breach_10_count += 1
        if max_dd <= -50.0:
            ruin_50_count += 1
        if max_dd <= -99.0:
            ruin_100_count += 1

    # Daily DD risk: In actual trade timestamps, find max daily drawdown across calendar days
    # Also in MC, check worst single trade or multi-trade same-day drop
    trades_df['date'] = pd.to_datetime(trades_df['entry_dt']).dt.date
    daily_pnls = trades_df.groupby('date')['pnl'].sum()
    worst_historical_daily_loss = daily_pnls.min()
    
    monte_carlo_results[tier_key] = {
        'name': data_tier['name'],
        'trades_count': n_t,
        'baseline_net_profit': round(data_tier['final_equity'] - 10000.0, 2),
        'baseline_return_pct': round((data_tier['final_equity'] - 10000.0) / 100.0, 2),
        'mc_median_max_dd': round(float(np.median(max_dds)), 2),
        'mc_mean_max_dd': round(float(np.mean(max_dds)), 2),
        'mc_p90_max_dd': round(float(np.percentile(max_dds, 10)), 2), # 90th percentile worst
        'mc_p95_max_dd': round(float(np.percentile(max_dds, 5)), 2),  # 95th percentile worst
        'mc_p99_max_dd': round(float(np.percentile(max_dds, 1)), 2),  # 99th percentile worst
        'mc_worst_max_dd': round(float(np.min(max_dds)), 2),
        'prob_breach_10pct_dd': round((breach_10_count / N_ITER) * 100.0, 2),
        'prob_ruin_50pct': round((ruin_50_count / N_ITER) * 100.0, 2),
        'prob_ruin_100pct': round((ruin_100_count / N_ITER) * 100.0, 2),
        'mc_median_final_equity': round(float(np.median(final_equities)), 2),
        'mc_p5_final_equity': round(float(np.percentile(final_equities, 5)), 2),
        'mc_p95_final_equity': round(float(np.percentile(final_equities, 95)), 2),
        'historical_worst_single_day_pnl': round(float(worst_historical_daily_loss), 2),
        'historical_worst_single_day_pct': round(float(worst_historical_daily_loss / 10000.0 * 100.0), 2)
    }

print("\nMonte Carlo Results Summary:")
for k, v in monte_carlo_results.items():
    print(f"{k}: Median Max DD = {v['mc_median_max_dd']}%, 95th Percentile = {v['mc_p95_max_dd']}%, Prob 10% Breach = {v['prob_breach_10pct_dd']}%, Prob Ruin (50%) = {v['prob_ruin_50pct']}%")

# 3. Prop Firm Ruin & Sizing Grid Analysis
# What risk_pct at 2.5x and 3.0x keeps Prob(DD >= 10%) < 5% or 1%?
print("\nCalculating Prop Firm Safe Sizing Matrix...")
sizing_grid = {}
for test_lev in [2.5, 3.0]:
    sizing_grid[f"{test_lev}x"] = []
    # Test risks: 0.5%, 1.0%, 1.5%, 2.0%, 2.5%, 3.0%
    for test_risk in [0.005, 0.010, 0.015, 0.020, 0.025, 0.030]:
        t_df, f_eq = simulate_strategy(lev=test_lev, risk_pct=test_risk)
        p_pcts = t_df['pnl_pct'].values
        m_dds = np.zeros(2000)
        b10 = 0
        b5_daily = 0
        for i in range(2000):
            shuf = np.random.permutation(p_pcts)
            cum = np.cumprod(1.0 + shuf/100.0)
            cum = np.insert(cum, 0, 1.0)
            rm = np.maximum.accumulate(cum)
            mdd = np.min((cum - rm) / rm) * 100.0
            m_dds[i] = mdd
            if mdd <= -10.0: b10 += 1
            if np.min(shuf) <= -5.0: b5_daily += 1 # worst single trade hit
            
        sizing_grid[f"{test_lev}x"].append({
            'risk_per_trade_pct': test_risk * 100.0,
            'net_profit': round(f_eq - 10000.0, 2),
            'return_pct': round((f_eq - 10000.0) / 100.0, 2),
            'median_max_dd': round(float(np.median(m_dds)), 2),
            'p95_max_dd': round(float(np.percentile(m_dds, 5)), 2),
            'prob_breach_10pct': round((b10 / 2000) * 100.0, 2),
            'prop_pass_prob': round(100.0 - (b10 / 2000) * 100.0, 2)
        })

# 4. Parameter Sensitivity Analysis (+/- 10%, +/- 20%)
# Baseline:
# stag_minutes = 150
# cooldown_mins = 90
# cmf_max = 0.08
# adx_min = 22
# tp1_r = 2.0
# tp2_r = 3.5
# trail_trigger = 2.5
# trail_lock = 1.0
print("\nRunning Parameter Sensitivity Analysis (+/- 10%, +/- 20%)...")
sensitivity_results = {}

param_variations = [
    ('baseline', {}),
    ('stag_minus_20', {'stag_minutes': 120}),
    ('stag_minus_10', {'stag_minutes': 135}),
    ('stag_plus_10', {'stag_minutes': 165}),
    ('stag_plus_20', {'stag_minutes': 180}),
    ('cooldown_minus_20', {'cooldown_mins': 72}),
    ('cooldown_minus_10', {'cooldown_mins': 81}),
    ('cooldown_plus_10', {'cooldown_mins': 99}),
    ('cooldown_plus_20', {'cooldown_mins': 108}),
    ('cmf_minus_20', {'cmf_max': 0.064}),
    ('cmf_minus_10', {'cmf_max': 0.072}),
    ('cmf_plus_10', {'cmf_max': 0.088}),
    ('cmf_plus_20', {'cmf_max': 0.096}),
    ('adx_minus_20', {'adx_min': 17.6}),
    ('adx_minus_10', {'adx_min': 19.8}),
    ('adx_plus_10', {'adx_min': 24.2}),
    ('adx_plus_20', {'adx_min': 26.4}),
    ('tp1_minus_20', {'tp1_r': 1.6}),
    ('tp1_minus_10', {'tp1_r': 1.8}),
    ('tp1_plus_10', {'tp1_r': 2.2}),
    ('tp1_plus_20', {'tp1_r': 2.4}),
    ('tp2_minus_20', {'tp2_r': 2.8}),
    ('tp2_minus_10', {'tp2_r': 3.15}),
    ('tp2_plus_10', {'tp2_r': 3.85}),
    ('tp2_plus_20', {'tp2_r': 4.2}),
]

for var_name, kwargs in param_variations:
    t_start = time.time()
    t_df, f_eq = simulate_strategy(lev=2.5, risk_pct=0.030, **kwargs)
    wins = t_df[t_df['pnl'] > 0]['pnl'].sum() if len(t_df) > 0 else 0
    losses = abs(t_df[t_df['pnl'] < 0]['pnl'].sum()) if len(t_df) > 0 else 0
    pf = wins / losses if losses > 0 else 999.0
    win_rate = (len(t_df[t_df['pnl'] > 0]) / len(t_df) * 100.0) if len(t_df) > 0 else 0.0
    
    # Calculate historical Max DD for this variation
    cum_eq = 10000.0 + t_df['pnl'].cumsum()
    cum_eq = np.insert(cum_eq.values, 0, 10000.0)
    rm = np.maximum.accumulate(cum_eq)
    hist_mdd = np.min((cum_eq - rm) / rm) * 100.0
    
    sensitivity_results[var_name] = {
        'params': kwargs if kwargs else 'baseline',
        'trades': len(t_df),
        'win_rate': round(win_rate, 2),
        'net_profit': round(f_eq - 10000.0, 2),
        'return_pct': round((f_eq - 10000.0) / 100.0, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown_pct': round(hist_mdd, 2)
    }
    print(f"[{var_name}] Trades: {len(t_df)}, Win Rate: {win_rate:.1f}%, Net: ${f_eq-10000:.2f}, PF: {pf:.3f}, MDD: {hist_mdd:.2f}% ({time.time()-t_start:.1f}s)")

# Save full results JSON
final_output = {
    'monte_carlo_10000_reshuffle': monte_carlo_results,
    'prop_firm_safe_sizing_grid': sizing_grid,
    'parameter_sensitivity_analysis': sensitivity_results,
    'timestamp': datetime.utcnow().isoformat()
}

with open(OUT_JSON, 'w') as f:
    json.dump(final_output, f, indent=2)

print(f"\nAll results saved to {OUT_JSON}")
