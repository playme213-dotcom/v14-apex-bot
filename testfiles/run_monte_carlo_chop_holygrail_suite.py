import sys
import os
import time
import json
import bisect
import numpy as np
import pandas as pd
from datetime import datetime

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_CHOP_HOLYGRAIL_RESULTS.json'
OUT_REPORT = '/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTECARLO_CHOP_HOLYGRAIL_REPORT.md'

print("[MC CHOP HOLY GRAIL] Loading 1-Year data...")
df = pd.read_csv(CSV_1YEAR)
df['datetime'] = pd.to_datetime(df['datetime'])
n_bars = len(df)

def calculate_ema_arr(series, span):
    return series.ewm(span=span, adjust=False).mean().values

def calculate_atr_arr(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(period).mean().values

def calculate_chop_index(high, low, close, period=14):
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr_sum = tr.rolling(period).sum()
    high_max = high.rolling(period).max()
    low_min = low.rolling(period).min()
    diff = high_max - low_min
    ci = 100.0 * np.log10((atr_sum + 1e-9) / (diff + 1e-9)) / np.log10(period)
    return ci.values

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

def calculate_vw_macd(close, volume, fast=12, slow=26, signal=9):
    vw_price = close * volume
    fast_vw_ema = vw_price.ewm(span=fast, adjust=False).mean() / (volume.ewm(span=fast, adjust=False).mean() + 1e-9)
    slow_vw_ema = vw_price.ewm(span=slow, adjust=False).mean() / (volume.ewm(span=slow, adjust=False).mean() + 1e-9)
    vw_macd = fast_vw_ema - slow_vw_ema
    vw_sig = vw_macd.ewm(span=signal, adjust=False).mean()
    hist = vw_macd - vw_sig
    return hist.values

df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1d['ema20'] = calculate_ema_arr(df_1d['close'], 20)
df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100
df_1d['chop'] = calculate_chop_index(df_1d['high'], df_1d['low'], df_1d['close'], 14)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)
df_1d['atr14'] = calculate_atr_arr(df_1d['high'], df_1d['low'], df_1d['close'], 14)
df_1d['atr14_ma30'] = df_1d['atr14'].rolling(30).mean()

df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_4h['ema20'] = calculate_ema_arr(df_4h['close'], 20)
df_4h['ema50'] = calculate_ema_arr(df_4h['close'], 50)
df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100
df_4h['adx'] = calculate_adx_arr(df_4h['high'], df_4h['low'], df_4h['close'], 14)

df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_1h['ema20'] = calculate_ema_arr(df_1h['close'], 20)
df_1h['ema50'] = calculate_ema_arr(df_1h['close'], 50)
df_1h['atr'] = calculate_atr_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)
df_1h['adx'] = calculate_adx_arr(df_1h['high'], df_1h['low'], df_1h['close'], 14)

df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_15m['cmf'] = calculate_cmf(df_15m['high'], df_15m['low'], df_15m['close'], df_15m['volume'], 20)
sma_15m = df_15m['close'].rolling(20).mean()
rstd_15m = df_15m['close'].rolling(20).std()
df_15m['bb_up'] = sma_15m + 2.0 * rstd_15m
df_15m['bb_low'] = sma_15m - 2.0 * rstd_15m
df_15m['bb_pct_b'] = (df_15m['close'] - df_15m['bb_low']) / (df_15m['bb_up'] - df_15m['bb_low'] + 1e-9)
df_15m['bb_width'] = (df_15m['bb_up'] - df_15m['bb_low']) / (sma_15m + 1e-9)
df_15m['bb_width_ma20'] = df_15m['bb_width'].rolling(20).mean()

obv_change = np.where(df_15m['close'] > df_15m['close'].shift(1), df_15m['volume'],
             np.where(df_15m['close'] < df_15m['close'].shift(1), -df_15m['volume'], 0.0))
df_15m['obv'] = pd.Series(obv_change).fillna(0).cumsum().values
df_15m['obv_ema20'] = calculate_ema_arr(pd.Series(df_15m['obv']), 20)

df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
df_5m['stoch_k'], df_5m['stoch_d'] = calculate_stochastic(df_5m['high'], df_5m['low'], df_5m['close'], 9, 3)
df_5m['vw_macd_fast'] = calculate_vw_macd(df_5m['close'], df_5m['volume'], 8, 17, 9)
df_5m['vw_macd_std'] = calculate_vw_macd(df_5m['close'], df_5m['volume'], 12, 26, 9)
df_5m['fast_slope'] = df_5m['vw_macd_fast'] - df_5m['vw_macd_fast'].shift(1)
df_5m['std_slope'] = df_5m['vw_macd_std'] - df_5m['vw_macd_std'].shift(1)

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

def simulate_chop_holygrail(lev=3.0, risk_pct=0.035, chop_max=38.2):
    starting_balance = 10000.0
    equity = starting_balance
    position = None
    trades = []
    last_exit_time = None
    cooldown_mins = 90
    stag_minutes = 180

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

            # BE activation (+1.0R hit -> lock +0.05R buffer)
            if not position['be_active'] and (entry - cur_l) >= (1.0 * sl_dist):
                position['be_active'] = True
                position['sl'] = round(entry - (0.05 * sl_dist), 2)

            # Ratchet activation (+1.5R hit -> lock +0.75R profit)
            if not position['ratchet_active'] and (entry - cur_l) >= (1.5 * sl_dist):
                position['ratchet_active'] = True
                position['sl'] = round(entry - (0.75 * sl_dist), 2)

            # TP1 partial (+2.0R, close 40%)
            if not position['tp1_hit'] and (entry - cur_l) >= (2.0 * sl_dist):
                position['tp1_hit'] = True
                partial_size = position['init_size'] * 0.40
                pnl = (entry - (entry - 2.0 * sl_dist)) * partial_size
                equity += pnl
                position['pnl'] += pnl
                position['curr_size'] -= partial_size
                position['be_active'] = True
                position['sl'] = round(entry - (0.75 * sl_dist), 2)

            # TP2 runner (+3.5R, close remaining 60%)
            if position['tp1_hit'] and (entry - cur_l) >= (3.5 * sl_dist):
                pnl = (entry - (entry - 3.5 * sl_dist)) * position['curr_size']
                equity += pnl
                position['pnl'] += pnl
                position['exit_time'] = cur_dt
                position['exit_price'] = round(entry - 3.5 * sl_dist, 2)
                position['exit_reason'] = 'TP2_RUNNER_PROFIT'
                position['pnl_pct'] = (position['pnl'] / position['init_equity']) * 100.0
                trades.append(position)
                position = None
                last_exit_time = cur_dt
                continue

            # Stagnation exit (180m)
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

            # 1D Macro & Daily Chop <= 38.2 & RVOL >= 0.70x
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] or b_1d['ema20_slope'] > 0: continue
            if not np.isnan(b_1d['chop']) and b_1d['chop'] > chop_max: continue # Daily Chop Holy Grail Gate
            if not np.isnan(b_1d['rvol']) and b_1d['rvol'] < 0.70: continue

            # 4H Slope <= -0.03
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] or b_4h['ema20_slope'] > -0.03: continue

            # 1H ADX
            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0: continue
            b_1h = h1_dict[h1_keys[idx_1h]]
            if b_1h['close'] > b_1h['ema20'] or b_1h['ema20'] > b_1h['ema50']: continue
            if np.isnan(b_1h['adx']) or b_1h['adx'] < 22: continue

            # Rolling 24h VWAP
            cur_vwap = vwaps_24h[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.001: continue

            # 15m CMF <= 0.05 + BB %b <= 0.95 + BandWidth <= 1.3x + OBV < EMA20
            cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
            idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
            if idx_15m >= 0:
                b_15m = m15_dict[m15_keys[idx_15m]]
                if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > 0.05: continue
                if not np.isnan(b_15m['bb_pct_b']) and b_15m['bb_pct_b'] > 0.95: continue
                if not np.isnan(b_15m['bb_width_ma20']) and b_15m['bb_width'] > 1.3 * b_15m['bb_width_ma20']: continue
                if not np.isnan(b_15m['obv_ema20']) and b_15m['obv'] >= b_15m['obv_ema20']: continue

            # 5m Stoch + Dual VW-MACD Slope <= 0
            cur_5m_bucket = pd.Timestamp(dt_5m_arr[t], tz='UTC')
            idx_5m = bisect.bisect_left(m5_keys, cur_5m_bucket) - 1
            if idx_5m >= 0:
                b_5m = m5_dict[m5_keys[idx_5m]]
                if not np.isnan(b_5m['stoch_k']) and b_5m['stoch_k'] > b_5m['stoch_d']: continue
                if not np.isnan(b_5m['fast_slope']) and b_5m['fast_slope'] > 0: continue
                if not np.isnan(b_5m['std_slope']) and b_5m['std_slope'] > 0: continue

            # Volume Ratio >= 1.5x
            vol_ma = vol_mas[t]
            if not np.isnan(vol_ma) and cur_v < 1.50 * vol_ma: continue

            # 1m Liquidity Sweep
            lookback_high = np.max(highs[max(0, t-60):t])
            atr_1h = b_1h['atr'] if not np.isnan(b_1h['atr']) else 0.50
            if cur_h < lookback_high * 0.992: continue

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
                    'ratchet_active': False,
                    'tp1_hit': False,
                    'pnl': 0.0
                }

    res_df = pd.DataFrame(trades)
    return res_df, equity

# Simulate Chop <= 38.2 across 1.0x, 2.5x, 3.0x, 5.0x
configs = [
    (1.0, 0.015, "1.0x Spot Safe"),
    (2.5, 0.030, "2.5x Prop Conservative"),
    (3.0, 0.035, "3.0x Apex Champion"),
    (5.0, 0.050, "5.0x Max Strike")
]

sim_results = {}
for lev, risk, label in configs:
    t0 = time.time()
    t_df, final_eq = simulate_chop_holygrail(lev=lev, risk_pct=risk, chop_max=38.2)
    sim_results[f"{lev}x"] = {
        'trades': t_df,
        'final_equity': final_eq,
        'label': label,
        'lev': lev,
        'risk': risk
    }
    print(f"[{label}] {len(t_df)} trades, Net: ${final_eq-10000:,.2f} in {time.time()-t0:.1f}s")

# 10,000-Iteration Monte Carlo Trade Order Reshuffle
print("\nRunning 10,000 Monte Carlo Reshuffles on Daily Chop <= 38.2 Holy Grail...")
np.random.seed(42)
N_ITER = 10000
mc_chop_results = {}

for tier_key, data in sim_results.items():
    t_df = data['trades']
    pnl_pcts = t_df['pnl_pct'].values
    n_t = len(pnl_pcts)
    
    max_dds = np.zeros(N_ITER)
    final_eqs = np.zeros(N_ITER)
    breach_10 = 0
    ruin_50 = 0
    
    for i in range(N_ITER):
        shuf = np.random.permutation(pnl_pcts)
        cum_eq = np.cumprod(1.0 + (shuf / 100.0))
        cum_eq = np.insert(cum_eq, 0, 1.0)
        rm = np.maximum.accumulate(cum_eq)
        mdd = np.min((cum_eq - rm) / rm) * 100.0
        max_dds[i] = mdd
        final_eqs[i] = cum_eq[-1] * 10000.0
        
        if mdd <= -10.0: breach_10 += 1
        if mdd <= -50.0: ruin_50 += 1
        
    mc_chop_results[tier_key] = {
        'tier_name': data['label'],
        'trades': n_t,
        'net_profit': round(data['final_equity'] - 10000.0, 2),
        'return_pct': round((data['final_equity'] - 10000.0) / 100.0, 2),
        'median_max_dd': round(float(np.median(max_dds)), 2),
        'mean_max_dd': round(float(np.mean(max_dds)), 2),
        'p90_max_dd': round(float(np.percentile(max_dds, 10)), 2),
        'p95_max_dd': round(float(np.percentile(max_dds, 5)), 2),
        'p99_max_dd': round(float(np.percentile(max_dds, 1)), 2),
        'worst_max_dd': round(float(np.min(max_dds)), 2),
        'prob_breach_10pct_dd': round((breach_10 / N_ITER) * 100.0, 2),
        'prob_ruin_50pct': round((ruin_50 / N_ITER) * 100.0, 2),
        'median_final_equity': round(float(np.median(final_eqs)), 2),
        'p5_final_equity': round(float(np.percentile(final_eqs, 5)), 2),
        'p95_final_equity': round(float(np.percentile(final_eqs, 95)), 2)
    }
    print(f"[{tier_key}] Median DD: {np.median(max_dds):.2f}%, 95th: {np.percentile(max_dds, 5):.2f}%, Breach 10%: {(breach_10/N_ITER)*100:.2f}%, Ruin (50%): {(ruin_50/N_ITER)*100:.2f}%")

final_payload = {
    'monte_carlo_chop_holygrail_10000_runs': mc_chop_results,
    'chop_filter': 'Daily Chop Index <= 38.2',
    'timestamp': datetime.utcnow().isoformat()
}

with open(OUT_JSON, 'w') as f:
    json.dump(final_payload, f, indent=2)

print(f"\nAll results saved to {OUT_JSON}")
