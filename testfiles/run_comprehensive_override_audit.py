import os, sys, time, json
from concurrent.futures import ProcessPoolExecutor, as_completed
import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/DYNAMIC_OVERRIDE_1YEAR_RESULTS.json'
OUT_MD = '/home/local-ai/v21/STRATEGY_RESULTS/DYNAMIC_OVERRIDE_1YEAR_REPORT.md'

print(f"[AUDIT] Loading 1-Year continuous dataset ({CSV_1YEAR})...")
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

# Shift and vectorize
s_1d_strict = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0) & (df_1d['rvol'] >= 0.65)).shift(1).fillna(False)
s_4h_strict = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.01) & ((df_4h['adx'].isna()) | ((df_4h['adx'] >= 18) & (df_4h['minus_di'] > df_4h['plus_di'])))).shift(1).fillna(False)
s_1h_strict = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & ((df_1h['rsi'].isna()) | (df_1h['rsi'] >= 35))).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

s_15m_bb = ((df_15m['bb_pct_b'] >= 0.40) & (df_15m['bb_pct_b'] <= 0.95)).shift(1).fillna(False)
s_15m_cmf = (df_15m['cmf'] <= 0.05).shift(1).fillna(False)
s_15m_obv = df_15m['obv_below_ema'].shift(1).fillna(False)
s_15m_obv_fall = df_15m['obv_falling'].shift(1).fillna(False)
s_15m_vwas = df_15m['vwas_contracting'].shift(1).fillna(False)
s_15m_cvd = (df_15m['cvd_accel'] <= 0.0).shift(1).fillna(False)

s_5m_stoch = df_5m['stoch_bear_cross'].shift(1).fillna(False)
s_5m_macd = df_5m['dual_vw_macd_neg'].shift(1).fillna(False)

roc1 = df_5m['close'].diff(10) / (df_5m['close'].shift(10) + 1e-9)
roc2 = df_5m['close'].diff(15) / (df_5m['close'].shift(15) + 1e-9)
roc3 = df_5m['close'].diff(20) / (df_5m['close'].shift(20) + 1e-9)
roc4 = df_5m['close'].diff(30) / (df_5m['close'].shift(30) + 1e-9)
kst_5m = (roc1.rolling(10).mean()*1.0) + (roc2.rolling(10).mean()*2.0) + (roc3.rolling(10).mean()*3.0) + (roc4.rolling(15).mean()*4.0)
s_5m_kst = (kst_5m <= 0).shift(1).fillna(False)
ppo_5m = ((df_5m['close'].ewm(span=12, adjust=False).mean() - df_5m['close'].ewm(span=26, adjust=False).mean()) / (df_5m['close'].ewm(span=26, adjust=False).mean() + 1e-9)) * 100.0
s_5m_ppo = (ppo_5m <= 0).shift(1).fillna(False)
dpo_5m = df_5m['close'] - df_5m['close'].rolling(20).mean().shift(11)
s_5m_dpo = ((dpo_5m < dpo_5m.shift(1)) & (dpo_5m.shift(1) > 0)).shift(1).fillna(False)

df['pass_1d'] = df['dt_1d'].map(s_1d_strict).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h_strict).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h_strict).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)

df['pass_15m_bb'] = df['dt_15m'].map(s_15m_bb).fillna(False).astype(bool)
df['pass_15m_cmf'] = df['dt_15m'].map(s_15m_cmf).fillna(False).astype(bool)
df['pass_15m_obv'] = df['dt_15m'].map(s_15m_obv).fillna(False).astype(bool)
df['sig_vwas'] = (df['dt_15m'].map(s_15m_vwas).fillna(False) & df['dt_15m'].map(s_15m_obv_fall).fillna(False)).astype(bool)
df['sig_cvd'] = df['dt_15m'].map(s_15m_cvd).fillna(False).astype(bool)

df['pass_5m_stoch'] = df['dt_5m'].map(s_5m_stoch).fillna(False).astype(bool)
df['pass_5m_macd'] = df['dt_5m'].map(s_5m_macd).fillna(False).astype(bool)
df['sig_dpo'] = df['dt_5m'].map(s_5m_dpo).fillna(False).astype(bool)
df['sig_ppo'] = df['dt_5m'].map(s_5m_ppo).fillna(False).astype(bool)
df['sig_kst'] = df['dt_5m'].map(s_5m_kst).fillna(False).astype(bool)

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

htf_mask = (df['pass_1d'] & df['pass_4h'] & df['pass_1h']).values
atr_1h_arr = df['atr_1h'].values

setup_pass = (df['pass_15m_bb'] & df['pass_15m_cmf'] & df['pass_15m_obv'] & df['pass_5m_stoch'] & df['pass_5m_macd']).values

arr_vwas = df['sig_vwas'].values
arr_cvd = df['sig_cvd'].values
arr_dpo = df['sig_dpo'].values
arr_ppo = df['sig_ppo'].values
arr_kst = df['sig_kst'].values

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.1) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.60) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

STRAT_PROFILE = {
    'APEX_CONFLUENCE': {'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'weight': 40},
    'PROP_SHIELD_VWAS': {'tp1': 2.0, 'tp2': 3.0, 'be': 1.0, 'weight': 35},
    'GLOBAL_CALMAR_CVD': {'tp1': 1.8, 'tp2': 2.5, 'be': 0.8, 'weight': 25},
    'CYCLE_DPO_RUNNER': {'tp1': 2.0, 'tp2': 3.5, 'be': 0.8, 'weight': 15},
    'MOMENTUM_PPO': {'tp1': 1.8, 'tp2': 2.8, 'be': 0.8, 'weight': 15},
    'TREND_KST': {'tp1': 1.6, 'tp2': 2.4, 'be': 0.7, 'weight': 10},
}

def run_simulation(cfg):
    w_name = cfg['name']
    enable_override = cfg.get('enable_override', True)
    min_conf = cfg.get('min_conf', 25)
    cooldown = cfg.get('cooldown', 60)
    min_vol = cfg.get('min_vol', 1.40)
    lev_mode = cfg.get('lev_mode', 'TOTAL_CONFIDENCE_TIERED')

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    overrides_count = 0
    strat_counts = {}

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Manage Active Position
        if position is not None:
            mins_in = t - position['entry_bar']

            # Dynamic BE
            if not position['be_active']:
                if cur_l <= position['entry'] - position['be_thresh'] * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility lock
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.25 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.50 * position['sl_dist']

            # Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # TP1
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.5
                pnl = (position['entry'] - position['tp1']) * close_size
                equity += pnl
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # TP2
            elif cur_l <= position['tp2']:
                pnl = (position['entry'] - position['tp2']) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            # Stagnation cutoff
            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        # 2. Check for Incoming Signal (for either Fresh Entry OR Active Override)
        if not htf_mask[t]: continue
        lookback_h = rolling_high_60[t]
        if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
        if cur_c > vwap_24h_arr[t] * 1.001: continue
        if not setup_pass[t]: continue

        v_sig = arr_vwas[t]
        c_sig = arr_cvd[t]
        d_sig = arr_dpo[t]
        p_sig = arr_ppo[t]
        k_sig = arr_kst[t]

        active_strats = []
        if v_sig and c_sig: active_strats.append(('APEX_CONFLUENCE', 40))
        if v_sig: active_strats.append(('PROP_SHIELD_VWAS', 35))
        if c_sig: active_strats.append(('GLOBAL_CALMAR_CVD', 25))
        if d_sig: active_strats.append(('CYCLE_DPO_RUNNER', 15))
        if p_sig: active_strats.append(('MOMENTUM_PPO', 15))
        if k_sig: active_strats.append(('TREND_KST', 10))

        if len(active_strats) == 0: continue

        # TOTAL CONFIDENCE: Sum of all confirming engines
        total_confidence = (35 if v_sig else 0) + (25 if c_sig else 0) + (15 if d_sig else 0) + (15 if p_sig else 0) + (10 if k_sig else 0)
        if total_confidence < min_conf: continue

        # Priority Pick: Strategy with highest individual confidence score
        active_strats.sort(key=lambda x: x[1], reverse=True)
        chosen_strat, chosen_conf = active_strats[0]
        profile = STRAT_PROFILE[chosen_strat]

        v_rat = vol_ratios_1m[t]
        if np.isnan(v_rat) or v_rat < min_vol: continue
        if not valid_triggers[t]: continue

        entry_price = cur_c
        atr_val = atr_1h_arr[t]
        sl_price = round(lookback_h + 0.25 * atr_val, 2)
        sl_dist = sl_price - entry_price
        if sl_dist < 0.20 or sl_dist > 2.00: continue

        # Dynamic Leverage via TOTAL CONFIDENCE
        if lev_mode == 'TOTAL_CONFIDENCE_TIERED':
            if total_confidence >= 75: lev = 5.0; r_pct = 0.045
            elif total_confidence >= 50: lev = 3.0; r_pct = 0.035
            elif total_confidence >= 35: lev = 2.0; r_pct = 0.025
            else: lev = 1.0; r_pct = 0.015
        elif lev_mode == 'TOTAL_CONFIDENCE_LINEAR':
            lev = round(1.0 + (total_confidence / 100.0) * 4.0, 1)
            r_pct = round(0.015 + (total_confidence / 100.0) * 0.035, 4)
        else: # FLAT 3X
            lev = 3.0; r_pct = 0.035

        risk_dollars = starting_balance * r_pct
        pos_size = (risk_dollars / sl_dist) * lev
        max_size = (equity * lev) / entry_price
        if pos_size > max_size: pos_size = max_size

        # ACTIVE TRADE OVERRIDE CHECK
        if position is not None:
            if enable_override:
                is_higher_individual = chosen_conf > position['chosen_conf']
                is_higher_total = total_confidence > position['total_conf']
                if is_higher_individual or is_higher_total:
                    # OVERRIDE: Close existing lower-confidence position at market
                    realized_pnl = (position['entry'] - cur_c) * position['curr_size']
                    equity += realized_pnl
                    trades.append(realized_pnl)
                    overrides_count += 1
                    position = None  # Ready for immediate replacement
                else:
                    continue  # Existing trade has equal or higher conviction
            else:
                continue  # Overrides disabled

        # Fresh Entry or Post-Override Entry
        if position is None:
            if not enable_override and (t - last_exit_idx < cooldown): continue
            strat_counts[chosen_strat] = strat_counts.get(chosen_strat, 0) + 1
            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - profile['tp1'] * sl_dist, 2),
                'tp2': round(entry_price - profile['tp2'] * sl_dist, 2),
                'be_thresh': profile['be'],
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'chosen_conf': chosen_conf,
                'total_conf': total_confidence,
                'strat': chosen_strat
            }

    if len(trades) == 0:
        return {'worker': w_name, 'trades': 0, 'trades_per_month': 0.0, 'win_rate': 0.0, 'net_pnl': 0.0, 'return_pct': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'calmar': 0.0, 'overrides': 0}

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0
    trades_per_month = round(len(trades) / 12.0, 1)

    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'worker': w_name,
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
        'strat_counts': strat_counts
    }

# 8 Swarm Configurations Testing Strategy Priority Selection & Dynamic Overrides
roster = [
    # Baseline vs Override at Low Frequency (60pt threshold)
    {'name': 'Worker-1 (Low Freq 60pt: Standard No-Override)', 'enable_override': False, 'min_conf': 60, 'cooldown': 90, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},
    {'name': 'Worker-2 (Low Freq 60pt: Active Override ON)', 'enable_override': True, 'min_conf': 60, 'cooldown': 90, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},

    # Baseline vs Override at Balanced Medium Frequency (35pt threshold)
    {'name': 'Worker-3 (Med Freq 35pt: Standard No-Override)', 'enable_override': False, 'min_conf': 35, 'cooldown': 60, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},
    {'name': 'Worker-4 (Med Freq 35pt: Active Override ON)', 'enable_override': True, 'min_conf': 35, 'cooldown': 60, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},

    # Agile High-Throughput (25pt threshold)
    {'name': 'Worker-5 (Agile 25pt: Standard No-Override)', 'enable_override': False, 'min_conf': 25, 'cooldown': 45, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},
    {'name': 'Worker-6 (Agile 25pt: Active Override ON)', 'enable_override': True, 'min_conf': 25, 'cooldown': 45, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},

    # Continuous Linear Leverage with Override
    {'name': 'Worker-7 (Continuous Linear Lev: Active Override ON, 25pt)', 'enable_override': True, 'min_conf': 25, 'cooldown': 45, 'lev_mode': 'TOTAL_CONFIDENCE_LINEAR'},

    # Solo Signal Uncapped (15pt threshold) with Override
    {'name': 'Worker-8 (Solo Uncapped 15pt: Active Override ON, 30m CD)', 'enable_override': True, 'min_conf': 15, 'cooldown': 30, 'lev_mode': 'TOTAL_CONFIDENCE_TIERED'},
]

print(f"\n[SWARM LAUNCH] Dispatching 8 workers across Strategy Selection & Override Matrix...")
t_sim_start = time.time()
results = []
with ProcessPoolExecutor(max_workers=8) as executor:
    futures = {executor.submit(run_simulation, cfg): cfg['name'] for cfg in roster}
    for fut in as_completed(futures):
        res = fut.result()
        results.append(res)
        print(f"[{res['worker']:68}] Trades: {res['trades']:3} ({res['trades_per_month']:4.1f}/mo) | Overrides: {res['overrides']:2} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} ({res['return_pct']:+6.2f}%) | PF: {res['pf']:5.3f} | DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")

results.sort(key=lambda x: x['calmar'], reverse=True)

with open(OUT_JSON, 'w') as f:
    json.dump(results, f, indent=2)

print(f"\n[AUDIT COMPLETE] Completed 8-worker simulation across 524,161 candles in {time.time()-t_sim_start:.2f}s!")
