import os, sys, time, json
import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
OUT_JSON = '/home/local-ai/v21/STRATEGY_RESULTS/INDIVIDUAL_12_STRATEGIES_1YEAR_RANKING.json'

print(f"[12 STRATEGY BENCHMARK] Loading continuous 1-Year dataset ({CSV_1YEAR})...")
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

df_15m['ema20'] = df_15m['close'].ewm(span=20, adjust=False).mean()
delta_15m = df_15m['close'].diff()
gain_15m = delta_15m.where(delta_15m > 0, 0.0).rolling(14).mean()
loss_15m = (-delta_15m.where(delta_15m < 0, 0.0)).rolling(14).mean()
rs_15m = gain_15m / (loss_15m + 1e-9)
df_15m['rsi'] = 100 - (100 / (1 + rs_15m))

# Indicators on 15m
df_15m['typical'] = (df_15m['high'] + df_15m['low'] + df_15m['close']) / 3.0
df_15m['raw_mf'] = df_15m['typical'] * df_15m['volume']
df_15m['mf_sign'] = np.where(df_15m['typical'] > df_15m['typical'].shift(1), 1.0, -1.0)
pos_mf = pd.Series(np.where(df_15m['mf_sign'] > 0, df_15m['raw_mf'], 0.0), index=df_15m.index).rolling(14).sum()
neg_mf = pd.Series(np.where(df_15m['mf_sign'] < 0, df_15m['raw_mf'], 0.0), index=df_15m.index).rolling(14).sum()
df_15m['mfi'] = 100.0 - (100.0 / (1.0 + (pos_mf / (neg_mf + 1e-9))))

lowest_14 = df_15m['low'].rolling(14).min()
highest_14 = df_15m['high'].rolling(14).max()
df_15m['williams_r'] = -100.0 * ((highest_14 - df_15m['close']) / (highest_14 - lowest_14 + 1e-9))

# Bollinger Bands
df_15m['bb_mid'] = df_15m['close'].rolling(20).mean()
df_15m['bb_std'] = df_15m['close'].rolling(20).std()
df_15m['bb_up'] = df_15m['bb_mid'] + 2.0 * df_15m['bb_std']
df_15m['bb_dn'] = df_15m['bb_mid'] - 2.0 * df_15m['bb_std']
df_15m['bb_pct_b'] = (df_15m['close'] - df_15m['bb_dn']) / (df_15m['bb_up'] - df_15m['bb_dn'] + 1e-9)

# CMF
hl_15m = (df_15m['high'] - df_15m['low']) + 1e-9
mfv = ((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / hl_15m * df_15m['volume']
df_15m['cmf'] = mfv.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

# OBV
obv_sign = np.sign(df_15m['close'].diff().fillna(0))
df_15m['obv'] = (obv_sign * df_15m['volume']).cumsum()
df_15m['obv_ema'] = df_15m['obv'].ewm(span=20, adjust=False).mean()
df_15m['obv_below_ema'] = df_15m['obv'] < df_15m['obv_ema']
df_15m['obv_falling'] = df_15m['obv'] < df_15m['obv'].shift(1)

# VWAS
df_15m['tp_vol'] = df_15m['typical'] * df_15m['volume']
df_15m['vwap'] = df_15m['tp_vol'].rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)
df_15m['vwas'] = df_15m['close'] - df_15m['vwap']
df_15m['vwas_contracting'] = df_15m['vwas'] < df_15m['vwas'].shift(1)

# CVD
df_15m['delta_cvd'] = df_15m['buy_vol_1m'] - df_15m['sell_vol_1m']
df_15m['cvd_accel'] = df_15m['delta_cvd'] - df_15m['delta_cvd'].shift(1)

# Williams R bear & MFI exhaustion
df_15m['williams_r_bear'] = df_15m['williams_r'] < -50.0
df_15m['mfi_bear_exhaustion'] = df_15m['mfi'] < 45.0

# Strategy 12: Elder Ray Bear Thrust (15m low - ema13 accelerating down)
df_15m['ema13'] = df_15m['close'].ewm(span=13, adjust=False).mean()
df_15m['bear_power'] = df_15m['low'] - df_15m['ema13']
df_15m['elder_ray_thrust'] = df_15m['bear_power'] < df_15m['bear_power'].shift(1)

# 5m Indicators
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low_14_5m = df_5m['low'].rolling(14).min()
high_14_5m = df_5m['high'].rolling(14).max()
k_fast = 100.0 * ((df_5m['close'] - low_14_5m) / (high_14_5m - low_14_5m + 1e-9))
df_5m['stoch_k'] = k_fast.rolling(3).mean()
df_5m['stoch_d'] = df_5m['stoch_k'].rolling(3).mean()
df_5m['stoch_bear_cross'] = (df_5m['stoch_k'] < df_5m['stoch_d']) & (df_5m['stoch_k'].shift(1) >= df_5m['stoch_d'].shift(1))

# Dual VW MACD
vw_close = df_5m['close'] * df_5m['volume']
vw_ema12 = vw_close.ewm(span=12, adjust=False).mean() / (df_5m['volume'].ewm(span=12, adjust=False).mean() + 1e-9)
vw_ema26 = vw_close.ewm(span=26, adjust=False).mean() / (df_5m['volume'].ewm(span=26, adjust=False).mean() + 1e-9)
df_5m['vw_macd'] = vw_ema12 - vw_ema26
df_5m['vw_macd_sig'] = df_5m['vw_macd'].ewm(span=9, adjust=False).mean()
df_5m['dual_vw_macd_neg'] = (df_5m['vw_macd'] < df_5m['vw_macd_sig']) & (df_5m['vw_macd'] < 0)

# DPO
df_5m['dpo'] = df_5m['close'] - df_5m['close'].rolling(20).mean().shift(11)
df_5m['dpo_peak_turning'] = (df_5m['dpo'] < df_5m['dpo'].shift(1)) & (df_5m['dpo'].shift(1) > df_5m['dpo'].shift(2))

# PPO
ppo_fast = df_5m['close'].ewm(span=12, adjust=False).mean()
ppo_slow = df_5m['close'].ewm(span=26, adjust=False).mean()
df_5m['ppo'] = ((ppo_fast - ppo_slow) / (ppo_slow + 1e-9)) * 100.0
df_5m['ppo_sig'] = df_5m['ppo'].ewm(span=9, adjust=False).mean()
df_5m['ppo_below_zero'] = (df_5m['ppo'] < df_5m['ppo_sig']) & (df_5m['ppo'] < 0)

# KST
rcma1 = (df_5m['close'].diff(10) / (df_5m['close'].shift(10) + 1e-9)).rolling(10).mean()
rcma2 = (df_5m['close'].diff(15) / (df_5m['close'].shift(15) + 1e-9)).rolling(10).mean()
rcma3 = (df_5m['close'].diff(20) / (df_5m['close'].shift(20) + 1e-9)).rolling(10).mean()
rcma4 = (df_5m['close'].diff(30) / (df_5m['close'].shift(30) + 1e-9)).rolling(15).mean()
df_5m['kst'] = (rcma1 * 1.0) + (rcma2 * 2.0) + (rcma3 * 3.0) + (rcma4 * 4.0)
df_5m['kst_below_zero'] = df_5m['kst'] < 0

# CCI
tp_5m = (df_5m['high'] + df_5m['low'] + df_5m['close']) / 3.0
ma_tp_5m = tp_5m.rolling(20).mean()
dev_5m = (tp_5m - ma_tp_5m).abs().rolling(20).mean()
df_5m['cci'] = (tp_5m - ma_tp_5m) / (0.015 * dev_5m + 1e-9)
df_5m['cci_bear_breakdown'] = (df_5m['cci'] < -50.0) & (df_5m['cci'] < df_5m['cci'].shift(1))

# Vortex
tr_5m = pd.concat([df_5m['high'] - df_5m['low'], (df_5m['high'] - df_5m['close'].shift(1)).abs(), (df_5m['low'] - df_5m['close'].shift(1)).abs()], axis=1).max(axis=1)
atr_vortex = tr_5m.rolling(14).sum()
vm_p = (df_5m['high'] - df_5m['low'].shift(1)).abs().rolling(14).sum()
vm_m = (df_5m['low'] - df_5m['high'].shift(1)).abs().rolling(14).sum()
df_5m['vi_plus'] = vm_p / (atr_vortex + 1e-9)
df_5m['vi_minus'] = vm_m / (atr_vortex + 1e-9)
df_5m['vortex_bearish'] = df_5m['vi_minus'] > df_5m['vi_plus'] * 1.15

# ZERO LOOKAHEAD VECTORIZED SHIFTS
s_1d_strict = ((df_1d['ema20_slope'] <= 0) | (df_1d['rvol'] >= 1.20)).shift(1).fillna(False)
s_4h_strict = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.01) & ((df_4h['adx'].isna()) | ((df_4h['adx'] >= 18) & (df_4h['minus_di'] > df_4h['plus_di'])))).shift(1).fillna(False)
s_1h_strict = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & ((df_1h['rsi'].isna()) | (df_1h['rsi'] >= 35))).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

df['pass_1d'] = df['dt_1d'].map(s_1d_strict).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h_strict).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h_strict).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)

df['pass_15m_bb'] = df['dt_15m'].map(((df_15m['bb_pct_b'] >= 0.40) & (df_15m['bb_pct_b'] <= 0.95)).shift(1)).fillna(False).astype(bool)
df['pass_15m_cmf'] = df['dt_15m'].map((df_15m['cmf'] <= 0.05).shift(1)).fillna(False).astype(bool)
df['pass_15m_obv'] = df['dt_15m'].map(df_15m['obv_below_ema'].shift(1)).fillna(False).astype(bool)
df['sig_vwas'] = (df['dt_15m'].map(df_15m['vwas_contracting'].shift(1)).fillna(False) & df['dt_15m'].map(df_15m['obv_falling'].shift(1)).fillna(False)).astype(bool)
df['sig_cvd'] = df['dt_15m'].map((df_15m['cvd_accel'] <= 0.0).shift(1)).fillna(False).astype(bool)
df['sig_wr'] = df['dt_15m'].map(df_15m['williams_r_bear'].shift(1)).fillna(False).astype(bool)
df['sig_mfi'] = df['dt_15m'].map(df_15m['mfi_bear_exhaustion'].shift(1)).fillna(False).astype(bool)
df['sig_elder'] = df['dt_15m'].map(df_15m['elder_ray_thrust'].shift(1)).fillna(False).astype(bool)

df['pass_5m_stoch'] = df['dt_5m'].map(df_5m['stoch_bear_cross'].shift(1)).fillna(False).astype(bool)
df['pass_5m_macd'] = df['dt_5m'].map(df_5m['dual_vw_macd_neg'].shift(1)).fillna(False).astype(bool)
df['sig_dpo'] = df['dt_5m'].map(df_5m['dpo_peak_turning'].shift(1)).fillna(False).astype(bool)
df['sig_ppo'] = df['dt_5m'].map(df_5m['ppo_below_zero'].shift(1)).fillna(False).astype(bool)
df['sig_kst'] = df['dt_5m'].map(df_5m['kst_below_zero'].shift(1)).fillna(False).astype(bool)
df['sig_cci'] = df['dt_5m'].map(df_5m['cci_bear_breakdown'].shift(1)).fillna(False).astype(bool)
df['sig_vortex'] = df['dt_5m'].map(df_5m['vortex_bearish'].shift(1)).fillna(False).astype(bool)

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

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.1) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.60) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

CATALOG_12 = {
    'Prop Shield VWAS': {'weight': 35, 'tp1': 2.0, 'tp2': 3.0, 'be': 1.0, 'sig': df['sig_vwas'].values},
    'Global Calmar CVD': {'weight': 25, 'tp1': 1.8, 'tp2': 2.5, 'be': 0.8, 'sig': df['sig_cvd'].values},
    'Apex Power Confluence': {'weight': 40, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_vwas'].values & df['sig_cvd'].values},
    'Cycle DPO Runner': {'weight': 15, 'tp1': 2.0, 'tp2': 3.5, 'be': 0.8, 'sig': df['sig_dpo'].values},
    'Momentum PPO Pulse': {'weight': 15, 'tp1': 1.8, 'tp2': 2.8, 'be': 0.8, 'sig': df['sig_ppo'].values},
    'Trend KST Surge': {'weight': 10, 'tp1': 1.6, 'tp2': 2.4, 'be': 0.7, 'sig': df['sig_kst'].values},
    'Williams %R Exhaustion': {'weight': 15, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_wr'].values},
    'MFI Money Flow Exhaustion': {'weight': 15, 'tp1': 1.8, 'tp2': 2.6, 'be': 0.8, 'sig': df['sig_mfi'].values},
    'Commodity Channel (CCI)': {'weight': 15, 'tp1': 1.8, 'tp2': 2.7, 'be': 0.8, 'sig': df['sig_cci'].values},
    'Vortex Trend Flusher': {'weight': 15, 'tp1': 1.9, 'tp2': 2.8, 'be': 0.8, 'sig': df['sig_vortex'].values},
    'Ultra Volatility Spike': {'weight': 20, 'tp1': 2.2, 'tp2': 3.8, 'be': 1.0, 'sig': (vol_ratios_1m >= 1.60) & valid_triggers},
    'Elder Ray Bear Thrust': {'weight': 25, 'tp1': 2.0, 'tp2': 3.5, 'be': 1.0, 'sig': df['sig_elder'].values}
}

def eval_single(name, s_cfg):
    sig_arr = s_cfg['sig']
    tp1_mult = s_cfg['tp1']
    tp2_mult = s_cfg['tp2']
    be_mult = s_cfg['be']

    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    cooldown = 45
    min_vol = 1.30
    leverage = 3.0
    risk_pct = 0.035

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            if not position['be_active']:
                if cur_l <= position['entry'] - be_mult * position['sl_dist']:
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
                last_exit_idx = t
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
                last_exit_idx = t
                position = None
                continue

            elif mins_in >= 180 and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

        if position is None:
            if t - last_exit_idx < cooldown: continue
            if not htf_mask[t]: continue
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992: continue
            if cur_c > vwap_24h_arr[t] * 1.001: continue
            if not setup_pass[t]: continue
            if not sig_arr[t]: continue

            v_rat = vol_ratios_1m[t]
            if np.isnan(v_rat) or v_rat < min_vol: continue
            if not valid_triggers[t]: continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00: continue

            risk_dollars = starting_balance * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            if pos_size > max_size: pos_size = max_size

            position = {
                'entry_bar': t,
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1_mult * sl_dist, 2),
                'tp2': round(entry_price - tp2_mult * sl_dist, 2),
                'curr_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False
            }

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p < 0]
    pf = sum(wins) / sum(losses) if sum(losses) > 0 else 999.0
    net_pnl = sum(trades)
    win_rate = (len(wins) / len(trades)) * 100.0 if trades else 0.0

    eq_curve = [starting_balance]
    for p in trades: eq_curve.append(eq_curve[-1] + p)
    s_eq = pd.Series(eq_curve)
    max_dd = ((s_eq - s_eq.cummax()) / s_eq.cummax()).min() * 100.0
    calmar = (net_pnl / starting_balance * 100.0) / abs(max_dd) if abs(max_dd) > 0 else 0.0

    return {
        'name': name,
        'trades': len(trades),
        'trades_per_month': round(len(trades)/12.0, 1),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2),
        'calmar': round(calmar, 3)
    }

print("\n[RANKING] Auditing all 12 strategies individually over 1 Year...")
results_12 = []
for name, cfg in CATALOG_12.items():
    res = eval_single(name, cfg)
    results_12.append(res)
    print(f"[{res['name']:32}] Trades: {res['trades']:3} | WR: {res['win_rate']:5.2f}% | PnL: +${res['net_pnl']:8.2f} | PF: {res['pf']:5.3f} | Max DD: {res['max_dd']:6.2f}% | Calmar: {res['calmar']:5.2f}")

with open(OUT_JSON, 'w') as f:
    json.dump(results_12, f, indent=2)

print(f"\nSaved 12 strategy rankings to {OUT_JSON}!")
