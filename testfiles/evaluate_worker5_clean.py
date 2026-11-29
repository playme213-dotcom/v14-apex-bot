import pandas as pd
import numpy as np
import json
import time

def calculate_fisher(high, low, period=10):
    med_price = (high + low) / 2.0
    min_l = low.rolling(period).min()
    max_h = high.rolling(period).max()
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
    return pd.Series(fisher, index=high.index)

def calculate_stoch_rsi(close, rsi_period=14, stoch_period=14, k_smooth=3, d_smooth=3):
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

def calculate_dpo(close, period=20):
    shift_k = int(period / 2 + 1)
    sma = close.rolling(period).mean()
    dpo = close - sma.shift(shift_k)
    return dpo

def calculate_cmo(close, period=14):
    diff = close.diff()
    pos = diff.clip(lower=0)
    neg = (-diff).clip(lower=0)
    su = pos.rolling(period).sum()
    sd = neg.rolling(period).sum()
    cmo = 100.0 * (su - sd) / (su + sd + 1e-9)
    return cmo

t0 = time.time()
csv_path = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
df = pd.read_csv(csv_path)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

# 1D Macro Table
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
tr1_d = df_1d['high'] - df_1d['low']
tr2_d = (df_1d['high'] - df_1d['close'].shift(1)).abs()
tr3_d = (df_1d['low'] - df_1d['close'].shift(1)).abs()
tr_d = pd.concat([tr1_d, tr2_d, tr3_d], axis=1).max(axis=1)
df_1d['atr14'] = tr_d.rolling(14).mean()
df_1d['atr14_ma30'] = df_1d['atr14'].rolling(30).mean()
df_1d['atr_breaker_ok'] = df_1d['atr14'] <= (1.25 * df_1d['atr14_ma30'])
df_1d['d1_valid'] = (df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0) & df_1d['atr_breaker_ok']

# 4H Momentum Table
df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)
df_4h['h4_valid'] = (df_4h['ema20'] < df_4h['ema50']) & (df_4h['ema20_slope'] <= -0.03)

# 1H Structure Table
df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
df_1h['atr'] = (df_1h['high'] - df_1h['low']).rolling(14).mean()
delta_1h = df_1h['close'].diff()
gain_1h = (delta_1h.where(delta_1h > 0, 0)).rolling(14).mean()
loss_1h = (-delta_1h.where(delta_1h < 0, 0)).rolling(14).mean()
rs_1h = gain_1h / (loss_1h + 1e-9)
df_1h['rsi'] = 100 - (100 / (1 + rs_1h))
tr1 = df_1h['high'] - df_1h['low']
tr2 = (df_1h['high'] - df_1h['close'].shift(1)).abs()
tr3 = (df_1h['low'] - df_1h['close'].shift(1)).abs()
tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
atr14 = tr.rolling(14).mean()
up_move = df_1h['high'] - df_1h['high'].shift(1)
down_move = df_1h['low'].shift(1) - df_1h['low']
plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
plus_di = 100 * (pd.Series(plus_dm, index=df_1h.index).rolling(14).mean() / atr14)
minus_di = 100 * (pd.Series(minus_dm, index=df_1h.index).rolling(14).mean() / atr14)
dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
df_1h['adx'] = dx.rolling(14).mean()
df_1h['h1_trend_valid'] = (df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50']) & (df_1h['rsi'] >= 36)

# 15m Table
df_15m = df.groupby('dt_15m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_15m['bb_mid'] = df_15m['close'].rolling(20).mean()
df_15m['bb_std'] = df_15m['close'].rolling(20).std()
df_15m['bb_upper'] = df_15m['bb_mid'] + 2.0 * df_15m['bb_std']
df_15m['bb_lower'] = df_15m['bb_mid'] - 2.0 * df_15m['bb_std']
df_15m['bb_pct_b'] = (df_15m['close'] - df_15m['bb_lower']) / (df_15m['bb_upper'] - df_15m['bb_lower'] + 1e-9)
mf_mult = ((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)
df_15m['cmf_20'] = (mf_mult * df_15m['volume']).rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

# 5m Table
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
low_k = df_5m['low'].rolling(9).min()
high_k = df_5m['high'].rolling(9).max()
stoch_k_9_3 = 100 * ((df_5m['close'] - low_k) / (high_k - low_k + 1e-9))
stoch_d_9_3 = stoch_k_9_3.rolling(3).mean()
df_5m['stoch_k_below_d'] = stoch_k_9_3 <= stoch_d_9_3

# Indicator 1: Fisher Transform (10) + Stoch RSI (14, 14, 3, 3)
df_5m['fisher'] = calculate_fisher(df_5m['high'], df_5m['low'], period=10)
df_5m['fisher_prev'] = df_5m['fisher'].shift(1)
df_5m['fisher_slope'] = df_5m['fisher'] - df_5m['fisher_prev']
stoch_rsi_k, stoch_rsi_d = calculate_stoch_rsi(df_5m['close'])
df_5m['stoch_rsi_k'] = stoch_rsi_k
df_5m['stoch_rsi_d'] = stoch_rsi_d

# Fisher extreme overbought turning down (>= +1.5 or crossing below zero with Stoch RSI confirmation)
df_5m['sig_fisher_extreme_turn'] = (df_5m['fisher_prev'] >= 1.5) & (df_5m['fisher_slope'] <= 0)
df_5m['sig_fisher_stoch_confluence'] = (
    ((df_5m['fisher_prev'] >= 1.2) & (df_5m['fisher_slope'] <= 0)) |
    ((df_5m['fisher'] <= 0) & (df_5m['fisher_prev'] > 0))
) & (df_5m['stoch_rsi_k'] <= df_5m['stoch_rsi_d'])

# Indicator 2: DPO (20) High-Frequency Cycle Peak Exhaustion
df_5m['dpo'] = calculate_dpo(df_5m['close'], period=20)
df_5m['dpo_prev'] = df_5m['dpo'].shift(1)
df_5m['dpo_slope'] = df_5m['dpo'] - df_5m['dpo_prev']
df_5m['sig_dpo_peak_turn'] = (df_5m['dpo_prev'] > 0) & (df_5m['dpo_slope'] <= 0) & df_5m['stoch_k_below_d']

# Indicator 3: CMO (14) Volatility Band Exhaustion
df_5m['cmo'] = calculate_cmo(df_5m['close'], period=14)
df_5m['cmo_prev'] = df_5m['cmo'].shift(1)
df_5m['cmo_slope'] = df_5m['cmo'] - df_5m['cmo_prev']
df_5m['sig_cmo_ob_50_turn'] = (df_5m['cmo_prev'] >= 50.0) & (df_5m['cmo_slope'] <= 0)
df_5m['sig_cmo_ob_35_turn'] = (df_5m['cmo_prev'] >= 35.0) & (df_5m['cmo_slope'] <= 0)

# Indicator 4: Wavelet Multi-Scale Oscillator Confluence (Fisher + DPO + CMO)
df_5m['sig_wavelet_confluence'] = (
    (df_5m['sig_dpo_peak_turn'] & df_5m['sig_cmo_ob_35_turn']) |
    (df_5m['sig_fisher_stoch_confluence'] & df_5m['sig_dpo_peak_turn']) |
    (df_5m['sig_fisher_extreme_turn'] & df_5m['sig_cmo_ob_35_turn'])
)

# Dual VW-MACD
vp = df_5m['close'] * df_5m['volume']
vol = df_5m['volume']
fast_vp_12 = vp.ewm(span=12, adjust=False).mean()
fast_v_12 = vol.ewm(span=12, adjust=False).mean()
slow_vp_26 = vp.ewm(span=26, adjust=False).mean()
slow_v_26 = vol.ewm(span=26, adjust=False).mean()
vw_macd_12_26 = (fast_vp_12 / (fast_v_12 + 1e-9)) - (slow_vp_26 / (slow_v_26 + 1e-9))
vw_sig_12_26 = vw_macd_12_26.ewm(span=9, adjust=False).mean()
vw_hist_12_26 = vw_macd_12_26 - vw_sig_12_26
df_5m['vw_slope_std_12_26'] = vw_hist_12_26 - vw_hist_12_26.shift(1)

fast_vp_8 = vp.ewm(span=8, adjust=False).mean()
fast_v_8 = vol.ewm(span=8, adjust=False).mean()
slow_vp_17 = vp.ewm(span=17, adjust=False).mean()
slow_v_17 = vol.ewm(span=17, adjust=False).mean()
vw_macd_8_17 = (fast_vp_8 / (fast_v_8 + 1e-9)) - (slow_vp_17 / (slow_v_17 + 1e-9))
vw_sig_8_17 = vw_macd_8_17.ewm(span=9, adjust=False).mean()
vw_hist_8_17 = vw_macd_8_17 - vw_sig_8_17
df_5m['vw_slope_fast_8_17'] = vw_hist_8_17 - vw_hist_8_17.shift(1)

# 1m Rolling VWAP
df['typical_price'] = (df['high'] + df['low'] + df['close']) / 3.0
rolling_tp_vol = (df['typical_price'] * df['volume']).rolling(1440).sum()
rolling_vol = df['volume'].rolling(1440).sum()
df['rolling_24h_vwap'] = rolling_tp_vol / (rolling_vol + 1e-9)
df['price_below_rolling_vwap'] = df['close'] <= (df['rolling_24h_vwap'] * 1.001)

# Shift and Merge
df_1d_shift = df_1d[['d1_valid']].shift(1)
df_4h_shift = df_4h[['h4_valid']].shift(1)
df_1h_shift = df_1h[['h1_trend_valid', 'adx', 'atr']].shift(1)
df_15m_shift = df_15m[['bb_pct_b', 'cmf_20']].shift(1)
df_5m_shift = df_5m[[
    'stoch_k_below_d',
    'sig_fisher_extreme_turn',
    'sig_fisher_stoch_confluence',
    'sig_dpo_peak_turn',
    'sig_cmo_ob_50_turn',
    'sig_cmo_ob_35_turn',
    'sig_wavelet_confluence',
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

is_rejection = (upper_wick >= body * 1.2) & (closes < opens)
closes_prev = np.roll(closes, 1)
is_bear_engulf = (closes < opens) & ((body / (candle_range + 1e-9)) > 0.65) & (closes < closes_prev)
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

STRATEGIES = {
    '1. Fisher Transform Extreme Peak Turnaround': core_confluence & (df['m5_sig_fisher_extreme_turn'] == True).values,
    '2. Fisher + Stoch RSI Overbought Confluence': core_confluence & (df['m5_sig_fisher_stoch_confluence'] == True).values,
    '3. DPO High-Frequency Cycle Peak Exhaustion': core_confluence & (df['m5_sig_dpo_peak_turn'] == True).values,
    '4. CMO Dynamic Overbought Exhaustion (>= +50)': core_confluence & (df['m5_sig_cmo_ob_50_turn'] == True).values,
    '5. CMO Volatility Band Exhaustion (>= +35)': core_confluence & (df['m5_sig_cmo_ob_35_turn'] == True).values,
    '6. Wavelet Multi-Scale Oscillator Confluence': core_confluence & (df['m5_sig_wavelet_confluence'] == True).values,
}

def simulate_strategy(entry_mask, leverage=5.0, risk_pct=0.035, cooldown_bars=90):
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

    for t in range(25000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            bars_held = t - position['entry_bar']

            if bars_held >= stagnation_bars and not position['tp1_hit']:
                pnl = (position['entry'] - cur_c) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            best_r = (position['entry'] - cur_l) / position['sl_dist']

            if best_r >= ratchet_thresh_r and not position['ratchet_locked']:
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * ratchet_lock_r)
                position['ratchet_locked'] = True
            elif best_r >= be_threshold_r and not position['be_activated']:
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)
                position['be_activated'] = True

            if cur_h >= position['stop_loss']:
                exit_price = position['stop_loss']
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

            if not position['tp1_hit'] and cur_l <= position['tp1_price']:
                exit_price = position['tp1_price']
                pnl = (position['entry'] - exit_price) * position['half_size']
                equity += pnl
                trades.append(pnl)
                position['curr_size'] = position['half_size']
                position['tp1_hit'] = True
                position['stop_loss'] = position['entry'] - (position['sl_dist'] * be_buffer)

            if position['tp1_hit'] and cur_l <= position['tp2_price']:
                exit_price = position['tp2_price']
                pnl = (position['entry'] - exit_price) * position['curr_size']
                equity += pnl
                trades.append(pnl)
                last_exit_idx = t
                position = None
                continue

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
        return {'trades': 0, 'win_rate': 0.0, 'pf': 0.0, 'max_dd': 0.0, 'net_pnl': 0.0, 'ret_pct': 0.0}

    wins = trades_arr[trades_arr > 0]
    losses = trades_arr[trades_arr <= 0]
    gross_win = np.sum(wins) if len(wins) > 0 else 0.0
    gross_loss = np.abs(np.sum(losses)) if len(losses) > 0 else 1e-9

    pf = gross_win / gross_loss
    wr = len(wins) / len(trades_arr)
    net_pnl = equity - starting_balance
    ret_pct = (net_pnl / starting_balance) * 100.0

    cum_equity = np.cumsum(trades_arr) + starting_balance
    peak = np.maximum.accumulate(cum_equity)
    drawdowns = (cum_equity - peak) / peak
    max_dd = np.min(drawdowns)

    return {
        'trades': int(len(trades_arr)),
        'win_rate': round(wr * 100.0, 2),
        'pf': round(pf, 3),
        'net_pnl': round(net_pnl, 2),
        'ret_pct': round(ret_pct, 2),
        'max_dd': round(max_dd * 100.0, 2)
    }

print("\n--- RESULTS AT 5.0X LEVERAGE ---")
for s_name, s_mask in STRATEGIES.items():
    res = simulate_strategy(s_mask, leverage=5.0)
    print(f"{s_name:<48} | Trades: {res['trades']:3d} | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | Net PnL: ${res['net_pnl']:9.2f} ({res['ret_pct']:+6.2f}%) | Max DD: {res['max_dd']:6.2f}%")

print("\n--- RESULTS AT 3.0X LEVERAGE ---")
for s_name, s_mask in STRATEGIES.items():
    res = simulate_strategy(s_mask, leverage=3.0)
    print(f"{s_name:<48} | Trades: {res['trades']:3d} | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | Net PnL: ${res['net_pnl']:9.2f} ({res['ret_pct']:+6.2f}%) | Max DD: {res['max_dd']:6.2f}%")

print("\n--- RESULTS AT 1.0X SPOT SAFE ---")
for s_name, s_mask in STRATEGIES.items():
    res = simulate_strategy(s_mask, leverage=1.0)
    print(f"{s_name:<48} | Trades: {res['trades']:3d} | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | Net PnL: ${res['net_pnl']:9.2f} ({res['ret_pct']:+6.2f}%) | Max DD: {res['max_dd']:6.2f}%")
