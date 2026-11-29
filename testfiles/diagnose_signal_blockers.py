import pandas as pd
import numpy as np

CSV_1YEAR = '/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv'
df = pd.read_csv(CSV_1YEAR)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)

# HTF
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)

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

df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
delta_1h = df_1h['close'].diff()
gain_1h = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h['rsi'] = 100 - (100 / (1 + rs_1h))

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

dpo_5m = df_5m['close'] - df_5m['close'].rolling(20).mean().shift(11)
df_5m['dpo_peak_turning'] = (dpo_5m < dpo_5m.shift(1)) & (dpo_5m.shift(1) > 0)
ppo_5m = ((df_5m['close'].ewm(span=12, adjust=False).mean() - df_5m['close'].ewm(span=26, adjust=False).mean()) / (df_5m['close'].ewm(span=26, adjust=False).mean() + 1e-9)) * 100.0
df_5m['ppo_below_zero'] = ppo_5m <= 0
roc1 = df_5m['close'].diff(10) / (df_5m['close'].shift(10) + 1e-9)
roc2 = df_5m['close'].diff(15) / (df_5m['close'].shift(15) + 1e-9)
roc3 = df_5m['close'].diff(20) / (df_5m['close'].shift(20) + 1e-9)
roc4 = df_5m['close'].diff(30) / (df_5m['close'].shift(30) + 1e-9)
kst_5m = (roc1.rolling(10).mean()*1.0) + (roc2.rolling(10).mean()*2.0) + (roc3.rolling(10).mean()*3.0) + (roc4.rolling(15).mean()*4.0)
df_5m['kst_below_zero'] = kst_5m <= 0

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
s_5m_dpo = (df_5m['dpo_peak_turning']).shift(1).fillna(False)
s_5m_ppo = (df_5m['ppo_below_zero']).shift(1).fillna(False)
s_5m_kst = (df_5m['kst_below_zero']).shift(1).fillna(False)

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

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.1) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.60) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

# Count raw strategy triggers
any_strategy_signal = (df['sig_vwas'] | df['sig_cvd'] | df['sig_dpo'] | df['sig_ppo'] | df['sig_kst']).values

print(f"Total 1m candles: {n:,}")
print(f"1. Raw Strategy Signals Triggered: {any_strategy_signal.sum():,} bars ({any_strategy_signal.sum()/n*100:.1f}%)")

# Filter funnel
pass_htf = htf_mask
print(f"   -> Blocked by HTF 1D/4H/1H Macro Gates: {(any_strategy_signal & ~pass_htf).sum():,} bars")

pass_vwap_pullback = pass_htf & (highs >= rolling_high_60 * 0.992) & (closes <= vwap_24h_arr * 1.001)
print(f"   -> Blocked by 24h VWAP / High Lookback: {(any_strategy_signal & pass_htf & ~pass_vwap_pullback).sum():,} bars")

pass_setup = pass_vwap_pullback & setup_pass
print(f"   -> Blocked by 15m/5m Base Setup (BB, CMF, OBV, Stoch, MACD): {(any_strategy_signal & pass_vwap_pullback & ~pass_setup).sum():,} bars")

pass_1m_trigger = pass_setup & (vol_ratios_1m >= 1.30) & valid_triggers
print(f"   -> Blocked by 1m Volume Spike (1.30x) & Candlestick Rejection: {(any_strategy_signal & pass_setup & ~pass_1m_trigger).sum():,} bars")

# Sl distance check
sl_prices = np.round(rolling_high_60 + 0.25 * atr_1h_arr, 2)
sl_dists = sl_prices - closes
valid_sl = (sl_dists >= 0.20) & (sl_dists <= 2.00)
pass_final = pass_1m_trigger & valid_sl
print(f"   -> Blocked by SL Distance bounds [0.20, 2.00]: {(pass_1m_trigger & ~valid_sl).sum():,} bars")

print(f"\n2. Fully Valid Entry Candles Reached: {pass_final.sum():,} bars")

# Let's count in-position and override blocks during actual simulation
cooldown = 45
trades = []
blocked_by_open_position_lower_or_equal = 0
overridden_count = 0
position = None
last_exit_idx = -999999

for t in range(15000, n):
    cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

    if position is not None:
        if cur_h >= position['sl'] or cur_l <= position['tp2'] or (t - position['entry_bar'] >= 180):
            position = None
            last_exit_idx = t

    if pass_final[t]:
        # compute confidence
        v_sig = df['sig_vwas'].values[t]
        c_sig = df['sig_cvd'].values[t]
        d_sig = df['sig_dpo'].values[t]
        p_sig = df['sig_ppo'].values[t]
        k_sig = df['sig_kst'].values[t]

        total_conf = (35 if v_sig else 0) + (25 if c_sig else 0) + (15 if d_sig else 0) + (15 if p_sig else 0) + (10 if k_sig else 0)
        chosen_conf = 40 if (v_sig and c_sig) else (35 if v_sig else (25 if c_sig else 15))

        if position is not None:
            # Check override rule
            if chosen_conf > position['chosen_conf'] or total_conf > position['total_conf']:
                overridden_count += 1
                position = {'entry_bar': t, 'sl': sl_prices[t], 'tp2': cur_c - 3.5*sl_dists[t], 'chosen_conf': chosen_conf, 'total_conf': total_conf}
                trades.append(t)
            else:
                blocked_by_open_position_lower_or_equal += 1
        else:
            if t - last_exit_idx >= cooldown:
                position = {'entry_bar': t, 'sl': sl_prices[t], 'tp2': cur_c - 3.5*sl_dists[t], 'chosen_conf': chosen_conf, 'total_conf': total_conf}
                trades.append(t)

print(f"3. Executed Trades: {len(trades)} (Overrides: {overridden_count})")
print(f"4. Blocked because open trade had EQUAL or HIGHER confidence: {blocked_by_open_position_lower_or_equal} signals")
