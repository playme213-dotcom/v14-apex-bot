import pandas as pd
import numpy as np
import json
import time

def calculate_fisher_transform(df_5m: pd.DataFrame, period: int = 10) -> pd.Series:
    med_price = (df_5m['high'] + df_5m['low']) / 2.0
    min_l = df_5m['low'].rolling(period).min()
    max_h = df_5m['high'].rolling(period).max()
    val_raw = (med_price - min_l) / (max_h - min_l + 1e-9) - 0.5
    val_arr = np.nan_to_num(val_raw.values, nan=0.0)
    n = len(val_arr)
    value = np.zeros(n)
    fisher = np.zeros(n)
    for i in range(1, n):
        v = 0.66 * val_arr[i] + 0.67 * value[i-1]
        v = max(min(v, 0.999), -0.999)
        value[i] = v
        fish = 0.5 * np.log((1.0 + v) / (1.0 - v)) + 0.5 * fisher[i-1]
        fisher[i] = fish
    return pd.Series(fisher, index=df_5m.index)

def calculate_stoch_rsi(close: pd.Series, rsi_period: int = 14, stoch_period: int = 14, k_smooth: int = 3, d_smooth: int = 3):
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(rsi_period).mean()
    loss = (-delta.clip(upper=0)).rolling(rsi_period).mean()
    rs = gain / (loss + 1e-9)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi_min = rsi.rolling(stoch_period).min()
    rsi_max = rsi.rolling(stoch_period).max()
    stoch = 100.0 * (rsi - rsi_min) / (rsi_max - rsi_min + 1e-9)
    k = stoch.rolling(k_smooth).mean()
    d = k.rolling(d_smooth).mean()
    return k, d

def calculate_dpo(close: pd.Series, period: int = 20) -> pd.Series:
    shift_k = int(period / 2 + 1)
    sma = close.rolling(period).mean()
    dpo = close - sma.shift(shift_k)
    return dpo

def calculate_cmo(close: pd.Series, period: int = 14) -> pd.Series:
    diff = close.diff()
    pos = diff.clip(lower=0)
    neg = (-diff).clip(lower=0)
    su = pos.rolling(period).sum()
    sd = neg.rolling(period).sum()
    cmo = 100.0 * (su - sd) / (su + sd + 1e-9)
    return cmo

t0 = time.time()
csv_path = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
print(f"[INIT] Loading {csv_path}...")
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
n_total = len(df)
print(f"Loaded {n_total:,} bars in {time.time() - t0:.2f}s.")

df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

# 1. Macro 1D Table
df_1d_all = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1d_all['ema20'] = df_1d_all['close'].ewm(span=20, adjust=False).mean()
df_1d_all['ema20_slope'] = df_1d_all['ema20'] - df_1d_all['ema20'].shift(1)
tr1_d = df_1d_all['high'] - df_1d_all['low']
tr2_d = (df_1d_all['high'] - df_1d_all['close'].shift(1)).abs()
tr3_d = (df_1d_all['low'] - df_1d_all['close'].shift(1)).abs()
tr_d = pd.concat([tr1_d, tr2_d, tr3_d], axis=1).max(axis=1)
df_1d_all['atr14'] = tr_d.rolling(14).mean()
df_1d_all['atr14_ma30'] = df_1d_all['atr14'].rolling(30).mean()
df_1d_all['atr_breaker_ok'] = df_1d_all['atr14'] <= (1.25 * df_1d_all['atr14_ma30'])
df_1d_all['d1_valid'] = (df_1d_all['close'] <= df_1d_all['ema20']) & (df_1d_all['ema20_slope'] <= 0) & df_1d_all['atr_breaker_ok']

# 2. 4H Momentum Table (Slope <= -0.03)
df_4h_all = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h_all['ema20'] = df_4h_all['close'].ewm(span=20, adjust=False).mean()
df_4h_all['ema50'] = df_4h_all['close'].ewm(span=50, adjust=False).mean()
df_4h_all['ema20_slope'] = df_4h_all['ema20'] - df_4h_all['ema20'].shift(1)
df_4h_all['h4_valid'] = (df_4h_all['ema20'] < df_4h_all['ema50']) & (df_4h_all['ema20_slope'] <= -0.03)

# 3. 1H Structure Table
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
df_1h_all['h1_trend_valid'] = (df_1h_all['close'] <= df_1h_all['ema20']) & (df_1h_all['ema20'] <= df_1h_all['ema50']) & (df_1h_all['rsi'] >= 36)

# 4. 15m Bollinger %b, CMF
df_15m_all = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_15m_all['bb_mid'] = df_15m_all['close'].rolling(20).mean()
df_15m_all['bb_std'] = df_15m_all['close'].rolling(20).std()
df_15m_all['bb_upper'] = df_15m_all['bb_mid'] + 2.0 * df_15m_all['bb_std']
df_15m_all['bb_lower'] = df_15m_all['bb_mid'] - 2.0 * df_15m_all['bb_std']
df_15m_all['bb_pct_b'] = (df_15m_all['close'] - df_15m_all['bb_lower']) / (df_15m_all['bb_upper'] - df_15m_all['bb_lower'] + 1e-9)
mf_mult = ((df_15m_all['close'] - df_15m_all['low']) - (df_15m_all['high'] - df_15m_all['close'])) / (df_15m_all['high'] - df_15m_all['low'] + 1e-9)
mf_vol = mf_mult * df_15m_all['volume']
df_15m_all['cmf_20'] = mf_vol.rolling(20).sum() / (df_15m_all['volume'].rolling(20).sum() + 1e-9)

# 5. 5m Indicators:
df_5m_all = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()

# Fast Stoch (9,3)
low_k = df_5m_all['low'].rolling(9).min()
high_k = df_5m_all['high'].rolling(9).max()
stoch_k_9_3 = 100 * ((df_5m_all['close'] - low_k) / (high_k - low_k + 1e-9))
stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
df_5m_all['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

# Indicator 1: Fisher Transform (10) + Stoch RSI (14, 14, 3, 3)
df_5m_all['fisher_10'] = calculate_fisher_transform(df_5m_all, period=10)
df_5m_all['fisher_prev'] = df_5m_all['fisher_10'].shift(1)
df_5m_all['fisher_slope'] = df_5m_all['fisher_10'] - df_5m_all['fisher_prev']

stoch_k_rsi, stoch_d_rsi = calculate_stoch_rsi(df_5m_all['close'])
df_5m_all['stoch_rsi_k'] = stoch_k_rsi
df_5m_all['stoch_rsi_d'] = stoch_d_rsi

# Fisher Overbought Turnaround + Stoch RSI Divergence/Exhaustion
# Stoch RSI was overbought (>= 70) and crosses down below D, with Fisher rolling over from high territory (>= 0.75)
stoch_rsi_ob_cross = (df_5m_all['stoch_rsi_k'] <= df_5m_all['stoch_rsi_d']) & (df_5m_all['stoch_rsi_k'].shift(1) >= 65.0)
fisher_peak_roll = (df_5m_all['fisher_prev'] >= 0.75) & (df_5m_all['fisher_slope'] <= 0)
df_5m_all['sig_fisher_stoch_divergence'] = stoch_rsi_ob_cross & fisher_peak_roll

# Indicator 2: DPO (20) High-Frequency Cycle Peak Exhaustion
df_5m_all['dpo_20'] = calculate_dpo(df_5m_all['close'], period=20)
df_5m_all['dpo_prev'] = df_5m_all['dpo_20'].shift(1)
df_5m_all['dpo_slope'] = df_5m_all['dpo_20'] - df_5m_all['dpo_prev']
df_5m_all['sig_dpo_zero_cross'] = (df_5m_all['dpo_20'] <= 0) & (df_5m_all['dpo_prev'] > 0)
df_5m_all['sig_dpo_peak_exhaustion'] = (df_5m_all['dpo_prev'] > 0.08) & (df_5m_all['dpo_slope'] <= 0)
df_5m_all['sig_dpo_combined'] = df_5m_all['sig_dpo_zero_cross'] | df_5m_all['sig_dpo_peak_exhaustion']

# Indicator 3: CMO (14) Volatility Band Exhaustion
df_5m_all['cmo_14'] = calculate_cmo(df_5m_all['close'], period=14)
df_5m_all['cmo_prev'] = df_5m_all['cmo_14'].shift(1)
df_5m_all['cmo_slope'] = df_5m_all['cmo_14'] - df_5m_all['cmo_prev']
df_5m_all['cmo_mid'] = df_5m_all['cmo_14'].ewm(span=20, adjust=False).mean()
df_5m_all['cmo_std'] = df_5m_all['cmo_14'].rolling(20).std()
df_5m_all['cmo_upper_band'] = df_5m_all['cmo_mid'] + 1.8 * df_5m_all['cmo_std']
df_5m_all['sig_cmo_volband_exhaustion'] = (
    ((df_5m_all['cmo_prev'] >= df_5m_all['cmo_upper_band'].shift(1)) | (df_5m_all['cmo_prev'] >= 45.0)) &
    (df_5m_all['cmo_slope'] <= 0)
)
df_5m_all['sig_cmo_50_turn'] = (df_5m_all['cmo_prev'] >= 50.0) & (df_5m_all['cmo_slope'] <= 0)

# Indicator 4: Wavelet Multi-Scale / Statistical Confluence (Fisher + DPO + CMO)
# Multi-scale confluence when at least 2 of 3 oscillator triggers are active, or Fisher + DPO
df_5m_all['sig_wavelet_multiscale'] = (
    (df_5m_all['sig_fisher_stoch_divergence'].astype(int) + 
     df_5m_all['sig_dpo_combined'].astype(int) + 
     df_5m_all['sig_cmo_volband_exhaustion'].astype(int)) >= 2
) | (
    df_5m_all['sig_fisher_stoch_divergence'] & df_5m_all['sig_dpo_combined']
)

# Dual VW-MACD
vp = df_5m_all['close'] * df_5m_all['volume']
vol = df_5m_all['volume']
fast_vp_12 = vp.ewm(span=12, adjust=False).mean()
fast_v_12 = vol.ewm(span=12, adjust=False).mean()
slow_vp_26 = vp.ewm(span=26, adjust=False).mean()
slow_v_26 = vol.ewm(span=26, adjust=False).mean()
vw_macd_12_26 = (fast_vp_12 / (fast_v_12 + 1e-9)) - (slow_vp_26 / (slow_v_26 + 1e-9))
vw_sig_12_26 = vw_macd_12_26.ewm(span=9, adjust=False).mean()
vw_hist_12_26 = vw_macd_12_26 - vw_sig_12_26
df_5m_all['vw_slope_std_12_26'] = vw_hist_12_26 - vw_hist_12_26.shift(1)

fast_vp_8 = vp.ewm(span=8, adjust=False).mean()
fast_v_8 = vol.ewm(span=8, adjust=False).mean()
slow_vp_17 = vp.ewm(span=17, adjust=False).mean()
slow_v_17 = vol.ewm(span=17, adjust=False).mean()
vw_macd_8_17 = (fast_vp_8 / (fast_v_8 + 1e-9)) - (slow_vp_17 / (slow_v_17 + 1e-9))
vw_sig_8_17 = vw_macd_8_17.ewm(span=9, adjust=False).mean()
vw_hist_8_17 = vw_macd_8_17 - vw_sig_8_17
df_5m_all['vw_slope_fast_8_17'] = vw_hist_8_17 - vw_hist_8_17.shift(1)

# 6. Continuous Rolling 24h VWAP on 1m
df['typical_price'] = (df['high'] + df['low'] + df['close']) / 3.0
df['tp_vol'] = df['typical_price'] * df['volume']
rolling_tp_vol = df['tp_vol'].rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
df['rolling_24h_vwap'] = rolling_tp_vol / (rolling_vol + 1e-9)
df['price_below_rolling_vwap'] = df['close'] <= (df['rolling_24h_vwap'] * 1.001)

# Shift HTF tables for zero-lookahead
df_1d_shift = df_1d_all[['d1_valid']].shift(1)
df_4h_shift = df_4h_all[['h4_valid']].shift(1)
df_1h_shift = df_1h_all[['h1_trend_valid', 'adx', 'atr']].shift(1)
df_15m_shift = df_15m_all[['bb_pct_b', 'cmf_20']].shift(1)
df_5m_shift = df_5m_all[[
    'stoch_k_below_d',
    'sig_fisher_stoch_divergence',
    'sig_dpo_zero_cross',
    'sig_dpo_peak_exhaustion',
    'sig_dpo_combined',
    'sig_cmo_volband_exhaustion',
    'sig_cmo_50_turn',
    'sig_wavelet_multiscale',
    'vw_slope_std_12_26', 'vw_slope_fast_8_17'
]].shift(1)

df = df.merge(df_1d_shift, left_on='dt_1d', right_index=True, how='left')
df = df.merge(df_4h_shift, left_on='dt_4h', right_index=True, how='left')
df = df.merge(df_1h_shift, left_on='dt_1h', right_index=True, how='left')
df = df.merge(df_15m_shift.add_prefix('m15_'), left_on='dt_15m', right_index=True, how='left')
df = df.merge(df_5m_shift.add_prefix('m5_'), left_on='dt_5m', right_index=True, how='left')

df['vol_ma20'] = df['volume'].rolling(20).mean()
highs = df['high'].values
lows = df['low'].values
opens = df['open'].values
closes = df['close'].values
volumes = df['volume'].values
vol_mas = df['vol_ma20'].values
n = len(df)

candle_range = highs - lows
body = np.abs(closes - opens)
upper_wick = highs - np.maximum(opens, closes)

is_rejection = (upper_wick >= body * 1.1) & (closes < opens)
closes_prev = np.roll(closes, 1)
is_bear_engulf = (closes < opens) & ((body / (candle_range + 1e-9)) > 0.60) & (closes < closes_prev)
vol_ok = (volumes >= 0.85 * vol_mas)
roll_high = df['high'].rolling(60).max().shift(1).values
sweep_ok = highs >= (roll_high * 0.995)

base_cand_valid = (
    (df['d1_valid'] == True) &
    (df['h4_valid'] == True) &
    (df['h1_trend_valid'] == True) &
    (candle_range > 0.05) &
    (is_rejection | is_bear_engulf) &
    vol_ok &
    sweep_ok &
    (df['adx'] >= 22)
).values

atr_1h_arr = df['atr'].fillna(0.50).values
slope_std = df['m5_vw_slope_std_12_26'].values
slope_fast = df['m5_vw_slope_fast_8_17'].values

m15_pct_b = df['m15_bb_pct_b'].values
m15_cmf = df['m15_cmf_20'].values
price_below_vwap = (df['price_below_rolling_vwap'] == True).values

core_confluence = (
    base_cand_valid &
    (slope_std <= 0) &
    (slope_fast <= 0) &
    price_below_vwap &
    (m15_pct_b <= 0.95) &
    (m15_cmf <= 0.08)
)

# Individual Strategy Masks
mask_fisher = core_confluence & (df['m5_sig_fisher_stoch_divergence'] == True).values
mask_dpo = core_confluence & (df['m5_sig_dpo_combined'] == True).values
mask_cmo = core_confluence & (df['m5_sig_cmo_volband_exhaustion'] == True).values
mask_wavelet = core_confluence & (df['m5_sig_wavelet_multiscale'] == True).values
mask_cmo_50 = core_confluence & (df['m5_sig_cmo_50_turn'] == True).values

print("Core confluence and strategy masks ready.")
print(f"Mask counts: Fisher: {mask_fisher.sum()}, DPO: {mask_dpo.sum()}, CMO-VolBand: {mask_cmo.sum()}, Wavelet: {mask_wavelet.sum()}, CMO-50: {mask_cmo_50.sum()}")

def simulate_unified(entry_mask, leverage=5.0, risk_pct=0.035, cooldown_bars=90, taker_fee=0.0006):
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999

    be_threshold_r = 1.0
    be_buffer = 0.05
    ratchet_thresh_r = 1.5
    ratchet_lock_r = 0.75
    tp1_r = 2.0
    tp2_r = 3.5
    stagnation_bars = 180

    eq_curve = [starting_balance]

    for t in range(25000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        # 1. Active Position Management
        if position is not None:
            bars_held = t - position['entry_bar']

            # Stagnation exit
            if bars_held >= stagnation_bars and not position['tp1_hit']:
                exit_price = cur_c
                entry_fee = position['curr_size'] * position['entry'] * taker_fee
                exit_fee = position['curr_size'] * exit_price * taker_fee
                pnl = (position['entry'] - exit_price) * position['curr_size'] - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            best_r = (position['entry'] - cur_l) / position['sl_dist']

            # Profit lock ratchet
            if best_r >= ratchet_thresh_r and not position['ratchet_locked']:
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * ratchet_lock_r)
                position['ratchet_locked'] = True
            elif best_r >= be_threshold_r and not position['be_activated']:
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)
                position['be_activated'] = True

            # Stop Loss hit
            if cur_h >= position['stop_loss']:
                exit_price = position['stop_loss']
                entry_fee = position['curr_size'] * position['entry'] * taker_fee
                exit_fee = position['curr_size'] * exit_price * taker_fee
                pnl = (position['entry'] - exit_price) * position['curr_size'] - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # TP1 partial hit (50% close)
            if not position['tp1_hit'] and cur_l <= position['tp1_price']:
                exit_price = position['tp1_price']
                entry_fee = position['half_size'] * position['entry'] * taker_fee
                exit_fee = position['half_size'] * exit_price * taker_fee
                pnl = (position['entry'] - exit_price) * position['half_size'] - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                eq_curve.append(equity)
                position['curr_size'] = position['half_size']
                position['tp1_hit'] = True
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)

            # TP2 runner hit (remaining 50% close)
            if position['tp1_hit'] and cur_l <= position['tp2_price']:
                exit_price = position['tp2_price']
                entry_fee = position['curr_size'] * position['entry'] * taker_fee
                exit_fee = position['curr_size'] * exit_price * taker_fee
                pnl = (position['entry'] - exit_price) * position['curr_size'] - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

        # 2. Entry Logic
        if position is None:
            if (t - last_exit_idx) >= cooldown_bars:
                if entry_mask[t]:
                    entry_price = cur_c
                    local_swing_high = np.max(highs[max(0, t - 15):t + 1])
                    sl_dist = local_swing_high - entry_price

                    atr_1h = atr_1h_arr[t]
                    if sl_dist < 0.25 * atr_1h or sl_dist > 2.5 * atr_1h:
                        sl_dist = 0.8 * atr_1h

                    stop_loss = entry_price + sl_dist
                    tp1_price = entry_price - (sl_dist * tp1_r)
                    tp2_price = entry_price - (sl_dist * tp2_r)

                    risk_capital = equity * risk_pct * leverage
                    pos_size = risk_capital / sl_dist
                    max_size = (equity * leverage) / entry_price
                    pos_size = min(pos_size, max_size)

                    position = {
                        'entry': entry_price,
                        'curr_size': pos_size,
                        'half_size': pos_size * 0.5,
                        'sl_dist': sl_dist,
                        'stop_loss': stop_loss,
                        'tp1_price': tp1_price,
                        'tp2_price': tp2_price,
                        'entry_bar': t,
                        'be_activated': False,
                        'ratchet_locked': False,
                        'tp1_hit': False
                    }

    trades_arr = np.array(trades)
    if len(trades_arr) == 0:
        return {'trades': 0, 'win_rate': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'net_pnl': 0.0, 'ret_pct': 0.0, 'ending_equity': starting_balance}

    wins = trades_arr[trades_arr > 0]
    losses = trades_arr[trades_arr <= 0]
    gross_win = np.sum(wins) if len(wins) > 0 else 0.0
    gross_loss = np.abs(np.sum(losses)) if len(losses) > 0 else 1e-9

    pf = gross_win / gross_loss
    wr = len(wins) / len(trades_arr)
    net_pnl = equity - starting_balance
    ret_pct = (net_pnl / starting_balance) * 100.0

    s_eq = pd.Series(eq_curve)
    peaks = s_eq.cummax()
    drawdowns = (s_eq - peaks) / peaks * 100.0
    max_dd = drawdowns.min()

    return {
        'trades': int(len(trades_arr)),
        'wins': int(len(wins)),
        'losses': int(len(losses)),
        'win_rate': round(wr * 100.0, 2),
        'pf': round(pf, 3),
        'net_pnl': round(net_pnl, 2),
        'ret_pct': round(ret_pct, 2),
        'max_dd': round(max_dd, 2),
        'ending_equity': round(equity, 2)
    }

print("\n--- PERFORMANCE AT 5.0X LEVERAGE (Taker Fee 0.06%) ---")
for name, m in [
    ("1. Fisher Transform + Stoch RSI Divergence", mask_fisher),
    ("2. DPO High-Frequency Cycle Peak Exhaustion", mask_dpo),
    ("3. CMO Volatility Band Exhaustion", mask_cmo),
    ("4. Wavelet / Multi-Scale Oscillator Confluence", mask_wavelet),
    ("Ref: CMO >= +50 Overbought Turning", mask_cmo_50)
]:
    r = simulate_unified(m, leverage=5.0)
    print(f"{name:<45} | Trades: {r['trades']:3d} | WR: {r['win_rate']:5.2f}% | PF: {r['pf']:5.3f} | Net PnL: ${r['net_pnl']:9.2f} ({r['ret_pct']:+6.2f}%) | Max DD: {r['max_dd']:6.2f}%")
