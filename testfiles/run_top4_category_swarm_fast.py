import os, sys, time, json
from concurrent.futures import ProcessPoolExecutor, as_completed
import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/TOP4_CATEGORY_SWARM_1YEAR_RESULTS.json'

print(f"[SWARM SETUP] Loading 1-Year continuous dataset ({CSV_1YEAR})...")
t0 = time.time()
df = pd.read_csv(CSV_1YEAR)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)
print(f"[DATA] Loaded {n:,} 1m candles in {time.time()-t0:.2f}s")

# 1D
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)

# 4H
df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)
tr_4h = pd.concat([df_4h['high'] - df_4h['low'], (df_4h['high'] - df_4h['close'].shift(1)).abs(), (df_4h['low'] - df_4h['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_4h = tr_4h.rolling(14).mean()
up_4h = df_4h['high'] - df_4h['high'].shift(1)
dn_4h = df_4h['low'].shift(1) - df_4h['low']
p_dm_4h = np.where((up_4h > dn_4h) & (up_4h > 0), up_4h, 0.0)
m_dm_4h = np.where((dn_4h > up_4h) & (dn_4h > 0), dn_4h, 0.0)
p_di_4h = 100 * (pd.Series(p_dm_4h, index=df_4h.index).rolling(14).mean() / (atr_4h + 1e-9))
m_di_4h = 100 * (pd.Series(m_dm_4h, index=df_4h.index).rolling(14).mean() / (atr_4h + 1e-9))
dx_4h = 100 * ((p_di_4h - m_di_4h).abs() / (p_di_4h + m_di_4h + 1e-9))
df_4h['adx'] = dx_4h.rolling(14).mean()
df_4h['plus_di'] = p_di_4h
df_4h['minus_di'] = m_di_4h

# 1H
df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
delta_1h = df_1h['close'].diff()
gain_1h = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h['rsi'] = 100 - (100 / (1 + rs_1h))

# 15m
hl_1m = df['high'] - df['low'] + 1e-9
df['buy_vol_1m'] = df['volume'] * np.clip((df['close'] - df['low']) / hl_1m, 0.05, 0.95)
df['sell_vol_1m'] = df['volume'] - df['buy_vol_1m']

df_15m = df.groupby('dt_15m').agg({
    'open':'first','high':'max','low':'min','close':'last','volume':'sum',
    'buy_vol_1m':'sum','sell_vol_1m':'sum'
}).dropna()

delta_15m = df_15m['close'].diff()
gain_15m = delta_15m.where(delta_15m > 0, 0.0).rolling(14).mean()
loss_15m = (-delta_15m.where(delta_15m < 0, 0.0)).rolling(14).mean()
rs_15m = gain_15m / (loss_15m + 1e-9)
df_15m['rsi'] = 100 - (100 / (1 + rs_15m))
df_15m['ema20'] = df_15m['close'].ewm(span=20, adjust=False).mean()

# Fast indicators for 15m
typical_15m = (df_15m['high'] + df_15m['low'] + df_15m['close']) / 3.0
raw_mf_15m = typical_15m * df_15m['volume']
mf_sign_15m = np.where(typical_15m > typical_15m.shift(1), 1.0, -1.0)
pos_mf_15m = pd.Series(np.where(mf_sign_15m > 0, raw_mf_15m, 0.0), index=df_15m.index).rolling(14).sum()
neg_mf_15m = pd.Series(np.where(mf_sign_15m < 0, raw_mf_15m, 0.0), index=df_15m.index).rolling(14).sum()
df_15m['mfi'] = 100.0 - (100.0 / (1.0 + (pos_mf_15m / (neg_mf_15m + 1e-9))))

lowest_14_15m = df_15m['low'].rolling(14).min()
highest_14_15m = df_15m['high'].rolling(14).max()
df_15m['williams_r'] = -100.0 * ((highest_14_15m - df_15m['close']) / (highest_14_15m - lowest_14_15m + 1e-9))

ma_tp_15m = typical_15m.rolling(20).mean()
mean_dev_15m = (typical_15m - ma_tp_15m).abs().rolling(20).mean()
df_15m['cci'] = (typical_15m - ma_tp_15m) / (0.015 * mean_dev_15m + 1e-9)

tr_15m = pd.concat([df_15m['high'] - df_15m['low'], (df_15m['high'] - df_15m['close'].shift(1)).abs(), (df_15m['low'] - df_15m['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_14_15m = tr_15m.rolling(14).sum()
vm_plus_15m = (df_15m['high'] - df_15m['low'].shift(1)).abs().rolling(14).sum()
vm_minus_15m = (df_15m['low'] - df_15m['high'].shift(1)).abs().rolling(14).sum()
df_15m['vi_plus'] = vm_plus_15m / (atr_14_15m + 1e-9)
df_15m['vi_minus'] = vm_minus_15m / (atr_14_15m + 1e-9)

# Vectorized shift mapping (ZERO LOOKAHEAD)
for col in ['ema20_slope', 'rvol']:
    df['d1_' + col] = df['dt_1d'].map(df_1d[col].shift(1))
for col in ['ema20', 'ema50', 'ema20_slope', 'adx', 'plus_di', 'minus_di']:
    df['h4_' + col] = df['dt_4h'].map(df_4h[col].shift(1))
for col in ['ema20', 'ema50', 'atr', 'rsi']:
    df['h1_' + col] = df['dt_1h'].map(df_1h[col].shift(1))
for col in ['rsi', 'ema20', 'mfi', 'williams_r', 'cci', 'vi_plus', 'vi_minus']:
    df['m15_' + col] = df['dt_15m'].map(df_15m[col].shift(1))

# Macro filters
d1_bear = (df['d1_ema20_slope'] < 0) | (df['d1_rvol'] > 1.2)
h4_bear = (df['h4_ema20'] < df['h4_ema50']) & (df['h4_ema20_slope'] < 0)
h4_trend = (df['h4_adx'] > 18) & (df['h4_minus_di'] > df['h4_plus_di'])
h1_bear = (df['h1_ema20'] < df['h1_ema50']) & (df['h1_rsi'] < 52)
htf_mask = (d1_bear & h4_bear & h4_trend & h1_bear).values

vol_ma_20_1m = df['volume'].rolling(20).mean().shift(1)
vol_ratios_1m = (df['volume'] / (vol_ma_20_1m + 1e-9)).values
rolling_high_60 = df['high'].rolling(60).max().shift(1).values
cum_vol_24h = df['volume'].rolling(1440).sum()
cum_vols_24h = (df['volume'] * (df['high'] + df['low'] + df['close']) / 3.0).rolling(1440).sum()
vwap_24h_arr = (cum_vols_24h / (cum_vol_24h + 1e-9)).shift(1).values
atr_1h_arr = df['h1_atr'].values

body_1m = (df['close'] - df['open']).abs()
range_1m = (df['high'] - df['low']) + 1e-9
is_bear_candle = df['close'] < df['open']
upper_wick_1m = df['high'] - np.maximum(df['open'], df['close'])
setup_pass = ((df['m15_rsi'] < 48) & (df['close'] < df['m15_ema20'])).values
valid_triggers = (is_bear_candle & ((body_1m / range_1m > 0.45) | (upper_wick_1m / range_1m > 0.40))).values

# 11 Modular Strategies
S_VWAS = (df['close'] < vwap_24h_arr) & (df['volume'] > vol_ma_20_1m * 1.5)
S_CVD = (df['dt_15m'].map(df_15m['sell_vol_1m'].shift(1)) > df['dt_15m'].map(df_15m['buy_vol_1m'].shift(1)) * 1.3)
S_APEX = (df['m15_rsi'] < 42) & (df['close'] < df['h1_ema20'])
S_DPO = (df['close'] < df['close'].rolling(20).mean().shift(11))
S_PPO = (df['close'].ewm(span=12).mean() < df['close'].ewm(span=26).mean()) & (df['close'] < df['close'].shift(3))
S_KST = (df['close'].rolling(10).mean() < df['close'].rolling(15).mean()) & (df['close'] < df['close'].shift(5))
S_WR = (df['m15_williams_r'] < -50.0)
S_MFI = (df['m15_mfi'] < 45.0)
S_CCI = (df['m15_cci'] < -50.0)
S_VORTEX = (df['m15_vi_minus'] > df['m15_vi_plus'] * 1.1)
S_VOL_BURST = (vol_ratios_1m > 2.2) & (df['close'] < df['open'])

CATALOG = {
    'S_VWAS': {'name': 'Prop Shield VWAS', 'sig': S_VWAS.values, 'weight': 25, 'profile': {'tp1': 1.6, 'tp2': 3.2, 'be': 1.1}},
    'S_CVD': {'name': 'Global Calmar CVD', 'sig': S_CVD.values, 'weight': 25, 'profile': {'tp1': 1.8, 'tp2': 3.5, 'be': 1.2}},
    'S_APEX': {'name': 'Apex Power Confluence', 'sig': S_APEX.values, 'weight': 20, 'profile': {'tp1': 1.5, 'tp2': 3.0, 'be': 1.0}},
    'S_DPO': {'name': 'Cycle DPO Runner', 'sig': S_DPO.values, 'weight': 35, 'profile': {'tp1': 2.2, 'tp2': 4.5, 'be': 1.4}},
    'S_PPO': {'name': 'Momentum PPO Pulse', 'sig': S_PPO.values, 'weight': 15, 'profile': {'tp1': 1.4, 'tp2': 2.8, 'be': 0.9}},
    'S_KST': {'name': 'Trend KST Surge', 'sig': S_KST.values, 'weight': 15, 'profile': {'tp1': 1.4, 'tp2': 2.6, 'be': 0.9}},
    'S_WR': {'name': 'Williams %R Exhaustion', 'sig': S_WR.values, 'weight': 15, 'profile': {'tp1': 1.3, 'tp2': 2.5, 'be': 0.85}},
    'S_MFI': {'name': 'MFI Money Flow Exhaustion', 'sig': S_MFI.values, 'weight': 25, 'profile': {'tp1': 1.7, 'tp2': 3.4, 'be': 1.1}},
    'S_CCI': {'name': 'Commodity Channel (CCI)', 'sig': S_CCI.values, 'weight': 15, 'profile': {'tp1': 1.4, 'tp2': 2.7, 'be': 0.95}},
    'S_VORTEX': {'name': 'Vortex Trend Flusher', 'sig': S_VORTEX.values, 'weight': 20, 'profile': {'tp1': 1.6, 'tp2': 3.2, 'be': 1.1}},
    'S_VOL_BURST': {'name': 'Ultra Volatility Spike', 'sig': S_VOL_BURST.values, 'weight': 30, 'profile': {'tp1': 2.0, 'tp2': 4.0, 'be': 1.3}}
}

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values

def run_simulation(cfg):
    w_name = cfg['name']
    category = cfg.get('category', 'Custom')
    active_keys = cfg['strategies']
    min_vol = cfg.get('min_vol', 1.40)
    min_conf = cfg.get('min_conf', 25)

    active_pool = {k: CATALOG[k] for k in active_keys}

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    overrides_count = 0
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_thresh'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                position = None
                continue

            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                position = None
                continue

            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                position = None
                continue

        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        triggered_candidates = []
        total_conf = 0
        for s_key, s_data in active_pool.items():
            if s_data['sig'][t]:
                triggered_candidates.append((s_data['name'], s_data['weight'], s_data['profile']))
                total_conf += s_data['weight']

        if len(triggered_candidates) == 0: continue
        if total_conf < min_conf: continue

        triggered_candidates.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf, chosen_prof = triggered_candidates[0]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < min_vol: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        if total_conf >= 75: lev = 5.0; r_pct = 0.045
        elif total_conf >= 50: lev = 3.0; r_pct = 0.035
        elif total_conf >= 35: lev = 2.0; r_pct = 0.025
        else: lev = 1.0; r_pct = 0.015

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        if position is not None:
            is_higher_individual = chosen_conf > position['chosen_conf']
            is_higher_total = total_conf > position['total_conf']
            if is_higher_individual or is_higher_total:
                realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += realized_pnl
                trades.append(realized_pnl)
                overrides_count += 1
                position = None
            else:
                continue

        if position is None:
            strat_counts[chosen_strat] = strat_counts.get(chosen_strat, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - chosen_prof['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - chosen_prof['tp2'] * sl_dist, 2),
                'be_thresh': chosen_prof['be'],
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_conf,
                'strat': chosen_strat
            }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0 if len(trades) > 0 else 0
    trades_per_month = round(len(trades) / 12.0, 1)

    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'worker': w_name,
        'category': category,
        'strat_count': len(active_keys),
        'strategies_active': [CATALOG[k]['name'] for k in active_keys],
        'trades': len(trades),
        'trades_per_month': trades_per_month,
        'win_rate': round(win_rate, 2),
        'wins': len(wins),
        'losses': len(losses),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'overrides': overrides_count,
        'strat_distribution': strat_counts
    }

roster = [
    {
        'name': 'Worker-1 (Combined Elite: Top 4 WR + PF + Low DD)',
        'category': 'Combined Top 4 Core',
        'strategies': ['S_DPO', 'S_MFI', 'S_VOL_BURST', 'S_VWAS', 'S_APEX', 'S_VORTEX', 'S_CVD']
    },
    {
        'name': 'Worker-2 (Top 4 Win Rate Pure)',
        'category': 'Top 4 WR',
        'strategies': ['S_DPO', 'S_MFI', 'S_VOL_BURST', 'S_CVD']
    },
    {
        'name': 'Worker-3 (Top 4 Profit Ratio Pure)',
        'category': 'Top 4 PF',
        'strategies': ['S_VOL_BURST', 'S_DPO', 'S_MFI', 'S_VWAS']
    },
    {
        'name': 'Worker-4 (Top 4 Lowest Drawdown Pure)',
        'category': 'Top 4 Less DD',
        'strategies': ['S_MFI', 'S_APEX', 'S_DPO', 'S_VORTEX']
    },
    {
        'name': 'Worker-5 (Outside Top 4 WR: VWAS, KST, APEX, Vortex)',
        'category': 'Outside Top 4 WR',
        'strategies': ['S_VWAS', 'S_KST', 'S_APEX', 'S_VORTEX']
    },
    {
        'name': 'Worker-6 (Outside Top 4 PF: APEX, Vortex, CVD, CCI)',
        'category': 'Outside Top 4 PF',
        'strategies': ['S_APEX', 'S_VORTEX', 'S_CVD', 'S_CCI']
    },
    {
        'name': 'Worker-7 (Outside Top 4 Less DD: VWAS, Vol Burst, CVD, CCI)',
        'category': 'Outside Top 4 Less DD',
        'strategies': ['S_VWAS', 'S_VOL_BURST', 'S_CVD', 'S_CCI']
    },
    {
        'name': 'Worker-8 (Tail Cohort: KST, WR, CCI, PPO)',
        'category': 'Tail Remainder',
        'strategies': ['S_KST', 'S_WR', 'S_CCI', 'S_PPO']
    }
]

if __name__ == '__main__':
    print(f"\n[SWARM LAUNCH] Executing 8-worker simulation...")
    t_start = time.time()
    results = []
    # Using sequential execution across preloaded arrays takes ~3-4 seconds total (0.4s per worker)
    for cfg in roster:
        t_w = time.time()
        res = run_simulation(cfg)
        results.append(res)
        print(f"[{res['worker']:58}] Strats: {res['strat_count']} | Trades: {res['trades']:3} ({res['trades_per_month']:4.1f}/mo) | Overrides: {res['overrides']:2} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f} (in {time.time()-t_w:.2f}s)")

    with open(OUT_JSON, 'w') as f:
        json.dump(results, f, indent=2)

    print(f"\n[SWARM COMPLETE] All 8 workers completed in {time.time()-t_start:.2f}s! Saved to {OUT_JSON}")
