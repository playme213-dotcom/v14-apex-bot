import os, sys, time, json, bisect
from concurrent.futures import ProcessPoolExecutor, as_completed
import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/CONFIDENCE_BASE_LEVERAGE_1YEAR_RESULTS.json'
OUT_MD = '/home/local-ai/v21/STRATEGY_RESULTS/CONFIDENCE_BASE_LEVERAGE_1YEAR_REPORT.md'

print(f"[CONFIDENCE LEVERAGE] Loading 1-Year dataset from {CSV_1YEAR}...")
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

# Global Precomputations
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
df['net_delta_1m'] = df['buy_vol_1m'] - df['sell_vol_1m']
df['range_x_vol'] = (df['high'] - df['low']) * df['volume']

df_15m = df.groupby('dt_15m').agg({
    'open':'first','high':'max','low':'min','close':'last','volume':'sum',
    'net_delta_1m':'sum','range_x_vol':'sum'
}).dropna()
df_15m['delta'] = df_15m['net_delta_1m']
df_15m['cvd_accel'] = df_15m['delta'] - 2.0 * df_15m['delta'].shift(1) + df_15m['delta'].shift(2)
df_15m['vol_ma20'] = df_15m['volume'].rolling(20).mean()
df_15m['vwas'] = df_15m['range_x_vol'] / (df_15m['volume'] + 1e-9)
df_15m['vwas_ma20'] = df_15m['vwas'].rolling(20).mean()
df_15m['vwas_contracting'] = df_15m['vwas'] < df_15m['vwas_ma20']

mid_15m = df_15m['close'].rolling(20).mean()
std_15m = df_15m['close'].rolling(20).std()
df_15m['bb_pct_b'] = (df_15m['close'] - (mid_15m - 2*std_15m)) / (4*std_15m + 1e-9)

mfv_15m = (((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)) * df_15m['volume']
df_15m['cmf'] = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

c_arr_15m = df_15m['close'].values
v_arr_15m = df_15m['volume'].values
obv_list = [0.0]
for i in range(1, len(c_arr_15m)):
    if c_arr_15m[i] > c_arr_15m[i-1]: obv_list.append(obv_list[-1] + v_arr_15m[i])
    elif c_arr_15m[i] < c_arr_15m[i-1]: obv_list.append(obv_list[-1] - v_arr_15m[i])
    else: obv_list.append(obv_list[-1])
s_obv = pd.Series(obv_list, index=df_15m.index)
df_15m['obv_below_ema'] = s_obv < s_obv.ewm(span=20, adjust=False).mean()
df_15m['obv_falling'] = s_obv <= s_obv.shift(1)

# 5m
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low9 = df_5m['low'].rolling(9).min()
high9 = df_5m['high'].rolling(9).max()
stoch_k = (100.0 * (df_5m['close'] - low9) / (high9 - low9 + 1e-9)).rolling(3).mean()
stoch_d = stoch_k.rolling(3).mean()
df_5m['stoch_bear_cross'] = stoch_k <= stoch_d

vp_5m = df_5m['close'] * df_5m['volume']
v_5m = df_5m['volume']
vw_12_26 = (vp_5m.ewm(span=12, adjust=False).mean() / (v_5m.ewm(span=12, adjust=False).mean() + 1e-9)) - (vp_5m.ewm(span=26, adjust=False).mean() / (v_5m.ewm(span=26, adjust=False).mean() + 1e-9))
hist_12_26 = vw_12_26 - vw_12_26.ewm(span=9, adjust=False).mean()
vw_8_17 = (vp_5m.ewm(span=8, adjust=False).mean() / (v_5m.ewm(span=8, adjust=False).mean() + 1e-9)) - (vp_5m.ewm(span=17, adjust=False).mean() / (v_5m.ewm(span=17, adjust=False).mean() + 1e-9))
hist_8_17 = vw_8_17 - vw_8_17.ewm(span=9, adjust=False).mean()
df_5m['dual_vw_macd_neg'] = (hist_12_26 - hist_12_26.shift(1) <= 0) & (hist_8_17 - hist_8_17.shift(1) <= 0)

# Indicators
roc1 = df_5m['close'].diff(10) / (df_5m['close'].shift(10) + 1e-9)
roc2 = df_5m['close'].diff(15) / (df_5m['close'].shift(15) + 1e-9)
roc3 = df_5m['close'].diff(20) / (df_5m['close'].shift(20) + 1e-9)
roc4 = df_5m['close'].diff(30) / (df_5m['close'].shift(30) + 1e-9)
kst_5m = (roc1.rolling(10).mean()*1.0) + (roc2.rolling(10).mean()*2.0) + (roc3.rolling(10).mean()*3.0) + (roc4.rolling(15).mean()*4.0)
df_5m['kst_below_zero'] = kst_5m <= 0

ppo_5m = ((df_5m['close'].ewm(span=12, adjust=False).mean() - df_5m['close'].ewm(span=26, adjust=False).mean()) / (df_5m['close'].ewm(span=26, adjust=False).mean() + 1e-9)) * 100.0
df_5m['ppo_below_zero'] = ppo_5m <= 0

dpo_5m = df_5m['close'] - df_5m['close'].rolling(20).mean().shift(11)
df_5m['dpo_peak_turning'] = (dpo_5m < dpo_5m.shift(1)) & (dpo_5m.shift(1) > 0)

d1_keys = df_1d.index
d1_dict = df_1d.to_dict('index')
h4_keys = df_4h.index
h4_dict = df_4h.to_dict('index')
h1_keys = df_1h.index
h1_dict = df_1h.to_dict('index')
m15_keys = df_15m.index
m15_dict = df_15m.to_dict('index')
m5_keys = df_5m.index
m5_dict = df_5m.to_dict('index')

dt_1d_arr = df['dt_1d'].values
dt_4h_arr = df['dt_4h'].values
dt_1h_arr = df['dt_1h'].values
dt_15m_arr = df['dt_15m'].values
dt_5m_arr = df['dt_5m'].values

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values

vol_ma20_1m = pd.Series(volumes).rolling(20).mean().values
vol_ratios_1m = volumes / (vol_ma20_1m + 1e-9)
rolling_high_60 = pd.Series(highs).rolling(60).max().values
cum_tp_vol = (((pd.Series(highs) + pd.Series(lows) + pd.Series(closes)) / 3.0) * pd.Series(volumes)).rolling(1440).sum().values
cum_vol_1440 = pd.Series(volumes).rolling(1440).sum().values
vwap_24h_arr = cum_tp_vol / (cum_vol_1440 + 1e-9)

print("[PRECOMPUTE] Indicators ready. Pre-building HTF filter mask...")

htf_pass = np.zeros(n, dtype=bool)
atr_1h_arr = np.full(n, 0.50, dtype=np.float64)
bb_pass_arr = np.zeros(n, dtype=bool)
cmf_pass_arr = np.zeros(n, dtype=bool)
obv_pass_arr = np.zeros(n, dtype=bool)
obv_falling_arr = np.zeros(n, dtype=bool)
cvd_accel_neg_arr = np.zeros(n, dtype=bool)
vwas_contracting_arr = np.zeros(n, dtype=bool)
stoch_bear_arr = np.zeros(n, dtype=bool)
dual_vw_macd_arr = np.zeros(n, dtype=bool)
kst_neg_arr = np.zeros(n, dtype=bool)
ppo_neg_arr = np.zeros(n, dtype=bool)
dpo_peak_turning_arr = np.zeros(n, dtype=bool)

for t in range(15000, n):
    cur_1d = pd.Timestamp(dt_1d_arr[t], tz='UTC')
    idx_1d = bisect.bisect_left(d1_keys, cur_1d) - 1
    if idx_1d < 0: continue
    b_1d = d1_dict[d1_keys[idx_1d]]

    cur_4h = pd.Timestamp(dt_4h_arr[t], tz='UTC')
    idx_4h = bisect.bisect_left(h4_keys, cur_4h) - 1
    if idx_4h < 0: continue
    b_4h = h4_dict[h4_keys[idx_4h]]

    cur_1h = pd.Timestamp(dt_1h_arr[t], tz='UTC')
    idx_1h = bisect.bisect_left(h1_keys, cur_1h) - 1
    if idx_1h < 0: continue
    b_1h = h1_dict[h1_keys[idx_1h]]

    strict_ok = (b_1d['close'] <= b_1d['ema20'] and b_1d['ema20_slope'] <= 0 and b_1d['rvol'] >= 0.65 and
                 b_4h['ema20'] <= b_4h['ema50'] and b_4h['ema20_slope'] <= -0.01 and
                 (np.isnan(b_4h['adx']) or (b_4h['adx'] >= 18 and b_4h['minus_di'] > b_4h['plus_di'])) and
                 b_1h['close'] <= b_1h['ema20'] and b_1h['ema20'] <= b_1h['ema50'] and
                 (np.isnan(b_1h['rsi']) or b_1h['rsi'] >= 35))

    htf_pass[t] = strict_ok
    if not np.isnan(b_1h['atr']): atr_1h_arr[t] = b_1h['atr']

    cur_15m = pd.Timestamp(dt_15m_arr[t], tz='UTC')
    idx_15m = bisect.bisect_left(m15_keys, cur_15m) - 1
    if idx_15m >= 0:
        b_15m = m15_dict[m15_keys[idx_15m]]
        bb_pass_arr[t] = (0.40 <= b_15m['bb_pct_b'] <= 0.95)
        cmf_pass_arr[t] = (b_15m['cmf'] <= 0.05)
        obv_pass_arr[t] = bool(b_15m['obv_below_ema'])
        obv_falling_arr[t] = bool(b_15m['obv_falling'])
        cvd_accel_neg_arr[t] = bool(b_15m['cvd_accel'] <= 0.0)
        vwas_contracting_arr[t] = bool(b_15m['vwas_contracting'])

    cur_5m = pd.Timestamp(dt_5m_arr[t], tz='UTC')
    idx_5m = bisect.bisect_left(m5_keys, cur_5m) - 1
    if idx_5m >= 0:
        b_5m = m5_dict[m5_keys[idx_5m]]
        stoch_bear_arr[t] = bool(b_5m['stoch_bear_cross'])
        dual_vw_macd_arr[t] = bool(b_5m['dual_vw_macd_neg'])
        kst_neg_arr[t] = bool(b_5m['kst_below_zero'])
        ppo_neg_arr[t] = bool(b_5m['ppo_below_zero'])
        dpo_peak_turning_arr[t] = bool(b_5m['dpo_peak_turning'])

print("[PRECOMPUTE] Precomputations complete. Defining Dynamic Confidence Leverage Engine...")

def get_leverage_and_risk(score, lev_scheme):
    """
    Computes leverage and risk according to confidence score and scheme:
    Schemes:
      1. 'STATIC_3X': baseline fixed 3x leverage, 3.5% risk
      2. 'CONSERVATIVE_STEP': Score >= 75 -> 3x, 50-74 -> 2x, 35-49 -> 1x
      3. 'AGGRESSIVE_SCALE': Score >= 75 -> 5x, 50-74 -> 3x, 35-49 -> 2x
      4. 'MAX_ALPHA_TIERED': Score >= 85 -> 7x, 70-84 -> 5x, 50-69 -> 3x, 35-49 -> 2x
      5. 'PROP_TIERED_GEOMETRY': Score >= 75 -> 4x (4.0% risk), 50-74 -> 3x (3.0% risk), 35-49 -> 1.5x (1.5% risk)
      6. 'CONFIDENCE_PROPORTIONAL': Leverage = round(1.0 + (score / 100.0) * 4.0, 1) -> 1.0x to 5.0x continuous
      7. 'ULTRA_CONSERVATIVE_CAP': Score >= 75 -> 2.5x, 50-74 -> 2.0x, 35-49 -> 1.0x
      8. 'HYBRID_COMPOUNDING': Score >= 75 -> 5.0x + dynamic compounding, 50-74 -> 3.0x, 35-49 -> 1.5x
    """
    if lev_scheme == 'STATIC_3X':
        return 3.0, 0.035
    elif lev_scheme == 'CONSERVATIVE_STEP':
        if score >= 75: return 3.0, 0.035
        elif score >= 50: return 2.0, 0.025
        else: return 1.0, 0.015
    elif lev_scheme == 'AGGRESSIVE_SCALE':
        if score >= 75: return 5.0, 0.045
        elif score >= 50: return 3.0, 0.035
        else: return 2.0, 0.025
    elif lev_scheme == 'MAX_ALPHA_TIERED':
        if score >= 85: return 7.0, 0.050
        elif score >= 70: return 5.0, 0.040
        elif score >= 50: return 3.0, 0.030
        else: return 2.0, 0.020
    elif lev_scheme == 'PROP_TIERED_GEOMETRY':
        if score >= 75: return 4.0, 0.040
        elif score >= 50: return 3.0, 0.030
        else: return 1.5, 0.018
    elif lev_scheme == 'CONFIDENCE_PROPORTIONAL':
        # Continuous linear scaling with confidence score
        lev = round(1.0 + (score / 100.0) * 4.0, 1)
        risk = round(0.015 + (score / 100.0) * 0.035, 4)
        return lev, risk
    elif lev_scheme == 'ULTRA_CONSERVATIVE_CAP':
        if score >= 75: return 2.5, 0.025
        elif score >= 50: return 2.0, 0.020
        else: return 1.0, 0.010
    elif lev_scheme == 'HYBRID_COMPOUNDING':
        if score >= 75: return 5.0, 0.040
        elif score >= 50: return 3.0, 0.030
        else: return 1.5, 0.020
    return 3.0, 0.035

def run_confidence_leverage_sim(cfg):
    w_name = cfg['name']
    scheme = cfg['scheme']
    min_confidence = cfg.get('min_confidence', 35)
    cooldown = cfg.get('cooldown', 90)
    min_vol_rat = cfg.get('min_vol_rat', 1.40)
    is_compounding = cfg.get('compounding', False)

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            # Dynamic BE
            if not position['be_active']:
                if cur_l <= position['entry'] - 1.0 * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility Accel Lock (+3.25R -> +2.50R)
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'SL' if not position['be_active'] else ('VOL_LOCK' if position['vol_accel_locked'] else 'BE_STOP')
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # TP1: +2.0R (Close 50%)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                position['pnl'] += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2: +3.5R (Full exit)
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'TP2'
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

            # Stagnation cutoff (180 mins)
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                position['pnl'] += pnl
                position['reason'] = 'STAGNATION'
                equity += position['pnl']
                trades.append(position)
                last_exit_idx = t
                position = None
                continue

        # Position Flat: Check Entry
        if position is None:
            if t - last_exit_idx < cooldown: continue
            if not htf_pass[t]: continue

            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
            if cur_c > vwap_24h_arr[t] * 1.001: continue
            if not (bb_pass_arr[t] and cmf_pass_arr[t] and obv_pass_arr[t]): continue
            if not (stoch_bear_arr[t] and dual_vw_macd_arr[t]): continue

            # Individual strategy signals
            sig_vwas = bool(vwas_contracting_arr[t] and obv_falling_arr[t])
            sig_cvd = bool(cvd_accel_neg_arr[t])
            sig_dpo = bool(dpo_peak_turning_arr[t])
            sig_ppo = bool(ppo_neg_arr[t])
            sig_kst = bool(kst_neg_arr[t])

            score = (35 if sig_vwas else 0) + (25 if sig_cvd else 0) + (15 if sig_dpo else 0) + (15 if sig_ppo else 0) + (10 if sig_kst else 0)
            if score < min_confidence: continue

            # 1m Execution Confirmation
            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < min_vol_rat: continue
            body = abs(cur_c - cur_o)
            rng = cur_h - cur_l
            if rng <= 0: continue
            upper_wick = cur_h - max(cur_o, cur_c)
            is_rejection = (upper_wick >= body * 1.1) and (cur_c < cur_o)
            is_bear_engulf = (cur_c < cur_o) and (body / rng > 0.60) and (cur_c < closes[t-1])
            if not (is_rejection or is_bear_engulf): continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            # CONFIDENCE BASE LEVERAGE & RISK SIZING
            leverage, risk_pct = get_leverage_and_risk(score, scheme)

            capital_base = equity if is_compounding else starting_balance
            risk_dollars = capital_base * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size: pos_size = max_size

            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - 2.0 * sl_dist, 2),
                'tp2': round(entry_price - 3.5 * sl_dist, 2),
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'pnl': 0.0,
                'score': score,
                'leverage': leverage,
                'risk_pct': risk_pct
            }

    if len(trades) == 0:
        return {'worker': w_name, 'trades': 0, 'trades_per_month': 0.0, 'win_rate': 0.0, 'net_pnl': 0.0, 'return_pct': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'calmar': 0.0}

    pnls = [tr['pnl'] for tr in trades]
    wins = [p for p in pnls if p > 0]
    losses = [abs(p) for p in pnls if p < 0]
    sum_wins = sum(wins)
    sum_losses = sum(losses)
    pf = sum_wins / sum_losses if sum_losses > 0 else 999.0
    net_pnl = sum(pnls)
    win_count = len(wins)
    win_rate = (win_count / len(trades)) * 100.0
    trades_per_month = round(len(trades) / 12.0, 1)

    eq_curve = [starting_balance]
    for p in pnls: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'worker': w_name,
        'scheme': scheme,
        'trades': len(trades),
        'trades_per_month': trades_per_month,
        'win_rate': round(win_rate, 2),
        'wins': win_count,
        'losses': len(losses),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round((net_pnl / starting_balance) * 100.0, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3),
        'ending_equity': round(equity, 2)
    }

# 8 Workers Benchmarking Confidence Base Leverage Architectures
confidence_leverage_roster = [
    {'name': 'Worker-1 (Static Control: Flat 3.0x Lev)', 'scheme': 'STATIC_3X', 'min_confidence': 35},
    {'name': 'Worker-2 (Ultra-Conservative: 1.0x - 2.5x Lev)', 'scheme': 'ULTRA_CONSERVATIVE_CAP', 'min_confidence': 35},
    {'name': 'Worker-3 (Conservative Step: 1.0x / 2.0x / 3.0x)', 'scheme': 'CONSERVATIVE_STEP', 'min_confidence': 35},
    {'name': 'Worker-4 (Prop-Tiered Geometry: 1.5x / 3.0x / 4.0x)', 'scheme': 'PROP_TIERED_GEOMETRY', 'min_confidence': 35},
    {'name': 'Worker-5 (Confidence Linear Scale: 1.0x to 5.0x Continuous)', 'scheme': 'CONFIDENCE_PROPORTIONAL', 'min_confidence': 35},
    {'name': 'Worker-6 (Aggressive Scale: 2.0x / 3.0x / 5.0x)', 'scheme': 'AGGRESSIVE_SCALE', 'min_confidence': 35},
    {'name': 'Worker-7 (Max Alpha Tiered: 2.0x / 3.0x / 5.0x / 7.0x)', 'scheme': 'MAX_ALPHA_TIERED', 'min_confidence': 35},
    {'name': 'Worker-8 (Hybrid Geometric Compounding + Confidence Lev)', 'scheme': 'HYBRID_COMPOUNDING', 'min_confidence': 35, 'compounding': True},
]

print(f"\n[SWARM LAUNCH] Dispatching 8 workers across Confidence-Based Leverage Matrix...")
t_sim_start = time.time()
results = []
with ProcessPoolExecutor(max_workers=8) as executor:
    futures = {executor.submit(run_confidence_leverage_sim, cfg): cfg['name'] for cfg in confidence_leverage_roster}
    for fut in as_completed(futures):
        res = fut.result()
        results.append(res)
        print(f"[{res['worker']:58}] Trades: {res['trades']:3} ({res['trades_per_month']:4.1f}/mo) | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")

results.sort(key=lambda x: x['calmar'], reverse=True)

with open(OUT_JSON, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[CONFIDENCE LEVERAGE COMPLETE] Completed 8-worker audit in {time.time()-t_sim_start:.2f}s!")
