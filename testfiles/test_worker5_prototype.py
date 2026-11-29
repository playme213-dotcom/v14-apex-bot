import time
import numpy as np
import pandas as pd
import json

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
print(f"[INIT] Loading {CSV_PATH}...")
t0 = time.time()
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
df['dt_4h'] = df['datetime'].dt.floor('4h')
df['dt_1h'] = df['datetime'].dt.floor('1h')
df['dt_15m'] = df['datetime'].dt.floor('15min')
df['dt_5m'] = df['datetime'].dt.floor('5min')

n = len(df)
print(f"Loaded {n:,} rows in {time.time()-t0:.2f}s")

# Higher timeframe calculations
# 1D Trend
df_1d = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = df_1d['ema20'] - df_1d['ema20'].shift(1)
df_1d['vol_ma20'] = df_1d['volume'].rolling(20).mean()
df_1d['rvol'] = df_1d['volume'] / (df_1d['vol_ma20'] + 1e-9)
s_1d = ((df_1d['close'] <= df_1d['ema20']) & (df_1d['ema20_slope'] <= 0)).shift(1).fillna(False)

# 4H Momentum
df_4h = df.groupby('dt_4h').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = df_4h['ema20'] - df_4h['ema20'].shift(1)
s_4h = ((df_4h['ema20'] <= df_4h['ema50']) & (df_4h['ema20_slope'] <= 0)).shift(1).fillna(False)

# 1H Trend
df_1h = df.groupby('dt_1h').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
tr_1h = pd.concat([df_1h['high'] - df_1h['low'], (df_1h['high'] - df_1h['close'].shift(1)).abs(), (df_1h['low'] - df_1h['close'].shift(1)).abs()], axis=1).max(axis=1)
df_1h['atr'] = tr_1h.rolling(14).mean()
s_1h = ((df_1h['close'] <= df_1h['ema20']) & (df_1h['ema20'] <= df_1h['ema50'])).shift(1).fillna(False)
atr_1h_s = df_1h['atr'].shift(1).fillna(0.50)

df['pass_1d'] = df['dt_1d'].map(s_1d).fillna(False).astype(bool)
df['pass_4h'] = df['dt_4h'].map(s_4h).fillna(False).astype(bool)
df['pass_1h'] = df['dt_1h'].map(s_1h).fillna(False).astype(bool)
df['atr_1h'] = df['dt_1h'].map(atr_1h_s).fillna(0.50).astype(float)
htf_mask = (df['pass_1d'] & df['pass_4h'] & df['pass_1h']).values

opens = df['open'].values
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
volumes = df['volume'].values
atr_1h_arr = df['atr_1h'].values

rolling_high_60 = pd.Series(highs).rolling(60).max().values
cum_tp_vol = (((pd.Series(highs) + pd.Series(lows) + pd.Series(closes)) / 3.0) * pd.Series(volumes)).rolling(1440).sum().values
cum_vol_1440 = pd.Series(volumes).rolling(1440).sum().values
vwap_24h_arr = cum_tp_vol / (cum_vol_1440 + 1e-9)

bodies = np.abs(closes - opens)
rngs = highs - lows
ranges_safe = np.where(rngs <= 0, 1e-9, rngs)
upper_wicks = highs - np.maximum(opens, closes)
prev_closes = np.roll(closes, 1)
is_rejections = (upper_wicks >= bodies * 1.1) & (closes < opens)
is_bear_engulfs = (closes < opens) & ((bodies / ranges_safe) > 0.55) & (closes < prev_closes)
valid_triggers = (is_rejections | is_bear_engulfs)

print("HTF and 1m base triggers computed.")

# 5m HTF Indicators
df_5m = df.groupby('dt_5m').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()

# 1. Fisher Transform (10-period)
med_5m = (df_5m['high'] + df_5m['low']) / 2.0
min_l = df_5m['low'].rolling(10).min()
max_h = df_5m['high'].rolling(10).max()
raw_fish = (med_5m - min_l) / (max_h - min_l + 1e-9) - 0.5
raw_fish_arr = np.nan_to_num(raw_fish.values, nan=0.0)
n_5m = len(raw_fish_arr)
val_arr = np.zeros(n_5m)
fish_arr = np.zeros(n_5m)
for i in range(1, n_5m):
    v = 0.66 * raw_fish_arr[i] + 0.67 * val_arr[i-1]
    v = max(min(v, 0.999), -0.999)
    val_arr[i] = v
    fish_arr[i] = 0.5 * np.log((1.0 + v) / (1.0 - v)) + 0.5 * fish_arr[i-1]
df_5m['fisher'] = fish_arr
df_5m['fisher_signal'] = df_5m['fisher'].shift(1)
df_5m['fisher_slope'] = df_5m['fisher'] - df_5m['fisher'].shift(1)

# 2. Stochastic RSI (14, 14, 3, 3)
delta_5m = df_5m['close'].diff()
gain_5m = delta_5m.clip(lower=0).rolling(14).mean()
loss_5m = (-delta_5m.clip(upper=0)).rolling(14).mean()
rs_5m = gain_5m / (loss_5m + 1e-9)
rsi_5m = 100.0 - (100.0 / (1.0 + rs_5m))
rsi_low_5m = rsi_5m.rolling(14).min()
rsi_high_5m = rsi_5m.rolling(14).max()
stoch_5m = 100.0 * (rsi_5m - rsi_low_5m) / (rsi_high_5m - rsi_low_5m + 1e-9)
df_5m['stoch_rsi_k'] = stoch_5m.rolling(3).mean()
df_5m['stoch_rsi_d'] = df_5m['stoch_rsi_k'].rolling(3).mean()

# Fisher + Stoch RSI signals
# Overbought Fisher turning down with Stoch RSI >= 70 or K < D
df_5m['sig_fisher_stoch'] = (
    (df_5m['fisher'].shift(1) >= 1.2) & 
    (df_5m['fisher_slope'] <= 0) & 
    (df_5m['stoch_rsi_k'] <= df_5m['stoch_rsi_d']) &
    (df_5m['stoch_rsi_k'].shift(1) >= 65)
)

# 3. Detrended Price Oscillator (DPO 20)
shift_dpo = 11
sma_20 = df_5m['close'].rolling(20).mean()
df_5m['dpo'] = df_5m['close'] - sma_20.shift(shift_dpo)
df_5m['dpo_std'] = df_5m['dpo'].rolling(20).std()
df_5m['dpo_prev'] = df_5m['dpo'].shift(1)
df_5m['dpo_slope'] = df_5m['dpo'] - df_5m['dpo_prev']

# DPO Peak Exhaustion: DPO was above zero / upper band and turns down or crosses zero
df_5m['sig_dpo_exhaustion'] = (
    (df_5m['dpo_prev'] >= 0.05) & 
    (df_5m['dpo_slope'] <= 0)
) | (
    (df_5m['dpo'] <= 0) & 
    (df_5m['dpo_prev'] > 0)
)

# 4. Chande Momentum Oscillator (CMO 14) + Volatility Bands
diff_cmo = df_5m['close'].diff()
pos_cmo = diff_cmo.clip(lower=0)
neg_cmo = (-diff_cmo).clip(lower=0)
su_cmo = pos_cmo.rolling(14).sum()
sd_cmo = neg_cmo.rolling(14).sum()
df_5m['cmo'] = 100.0 * (su_cmo - sd_cmo) / (su_cmo + sd_cmo + 1e-9)
df_5m['cmo_mid'] = df_5m['cmo'].ewm(span=20, adjust=False).mean()
df_5m['cmo_std'] = df_5m['cmo'].rolling(20).std()
df_5m['cmo_upper'] = df_5m['cmo_mid'] + 1.8 * df_5m['cmo_std']
df_5m['cmo_prev'] = df_5m['cmo'].shift(1)
df_5m['cmo_slope'] = df_5m['cmo'] - df_5m['cmo_prev']

# CMO Volatility Band Exhaustion: CMO pierced upper band or >= +40 and hooks down
df_5m['sig_cmo_volband'] = (
    ((df_5m['cmo_prev'] >= df_5m['cmo_upper'].shift(1)) | (df_5m['cmo_prev'] >= 40.0)) &
    (df_5m['cmo_slope'] <= 0)
)

# Map 5m signals back to 1m with 1-bar shift for zero-lookahead
sig_fisher_s = df_5m['sig_fisher_stoch'].shift(1).fillna(False)
sig_dpo_s = df_5m['sig_dpo_exhaustion'].shift(1).fillna(False)
sig_cmo_s = df_5m['sig_cmo_volband'].shift(1).fillna(False)

df['sig_fisher'] = df['dt_5m'].map(sig_fisher_s).fillna(False).astype(bool)
df['sig_dpo'] = df['dt_5m'].map(sig_dpo_s).fillna(False).astype(bool)
df['sig_cmo'] = df['dt_5m'].map(sig_cmo_s).fillna(False).astype(bool)

# Strategy 4: Multi-Scale Wavelet / Oscillator Confluence (At least 2 of 3)
score_osc = df['sig_fisher'].astype(int) + df['sig_dpo'].astype(int) + df['sig_cmo'].astype(int)
df['sig_wavelet_confluence'] = (score_osc >= 2)

print(f"5m Signals mapped:")
print(f"  Fisher + StochRSI bars: {df['sig_fisher'].sum():,}")
print(f"  DPO Exhaustion bars: {df['sig_dpo'].sum():,}")
print(f"  CMO VolBand bars: {df['sig_cmo'].sum():,}")
print(f"  Wavelet Confluence bars: {df['sig_wavelet_confluence'].sum():,}")

def backtest_strategy(sig_series, name, leverage=5.0, tp1=2.0, tp2=3.8, be=1.0, risk_pct=0.035, cooldown=30, taker_fee=0.0006):
    sig_arr = sig_series.values
    starting_balance = 10000.0
    equity = starting_balance
    trades = []
    position = None
    last_exit_idx = -999999
    eq_curve = [starting_balance]

    for t in range(15000, n):
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]

        if position is not None:
            mins_in = t - position['entry_bar']

            # Breakeven ratchet
            if not position['be_active']:
                if cur_l <= position['entry'] - be * position['sl_dist']:
                    position['be_active'] = True
                    position['sl'] = position['entry'] - 0.05 * position['sl_dist']

            # Volatility lock / runner ratchet at 3.0R
            if not position['vol_accel_locked']:
                if cur_l <= position['entry'] - 3.0 * position['sl_dist']:
                    position['vol_accel_locked'] = True
                    position['sl'] = position['entry'] - 2.25 * position['sl_dist']

            # Check Stop Loss
            if cur_h >= position['sl']:
                exit_price = max(position['sl'], cur_o)
                # Taker fee on entry + exit
                entry_fee = position['curr_size'] * position['entry'] * taker_fee
                exit_fee = position['curr_size'] * exit_price * taker_fee
                pnl = (position['entry'] - exit_price) * position['curr_size'] - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Check TP1 (50% partial close)
            elif not position['tp1_hit'] and cur_l <= position['tp1']:
                close_size = position['curr_size'] * 0.50
                entry_fee = close_size * position['entry'] * taker_fee
                exit_fee = close_size * position['tp1'] * taker_fee
                pnl = (position['entry'] - position['tp1']) * close_size - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                position['curr_size'] -= close_size
                position['tp1_hit'] = True
                position['be_active'] = True
                position['sl'] = position['entry'] - 0.75 * position['sl_dist']

            # Check TP2 (Final runner close)
            elif cur_l <= position['tp2']:
                entry_fee = position['curr_size'] * position['entry'] * taker_fee
                exit_fee = position['curr_size'] * position['tp2'] * taker_fee
                pnl = (position['entry'] - position['tp2']) * position['curr_size'] - (entry_fee + exit_fee)
                equity += pnl
                trades.append(pnl)
                eq_curve.append(equity)
                last_exit_idx = t
                position = None
                continue

            # Max hold time stop (180 mins if TP1 not reached)
            elif mins_in >= 180 and not position['tp1_hit']:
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

        if position is None:
            if t - last_exit_idx < cooldown:
                continue
            if not htf_mask[t]:
                continue
            lookback_h = rolling_high_60[t]
            if np.isnan(lookback_h) or cur_h < lookback_h * 0.992:
                continue
            if cur_c > vwap_24h_arr[t] * 1.001:
                continue
            if not valid_triggers[t]:
                continue
            if not sig_arr[t]:
                continue

            entry_price = cur_c
            atr_val = atr_1h_arr[t]
            sl_price = round(lookback_h + 0.25 * atr_val, 2)
            sl_dist = sl_price - entry_price
            if sl_dist < 0.20 or sl_dist > 2.00:
                continue

            risk_dollars = starting_balance * risk_pct
            pos_size = (risk_dollars / sl_dist) * leverage
            max_size = (equity * leverage) / entry_price
            pos_size = min(pos_size, max_size)
            if pos_size <= 0:
                continue

            position = {
                'entry': entry_price,
                'sl': sl_price,
                'sl_dist': sl_dist,
                'tp1': round(entry_price - tp1 * sl_dist, 2),
                'tp2': round(entry_price - tp2 * sl_dist, 2),
                'curr_size': pos_size,
                'orig_size': pos_size,
                'tp1_hit': False,
                'be_active': False,
                'vol_accel_locked': False,
                'entry_bar': t
            }

    if not trades:
        return {'trades': 0, 'win_rate': 0.0, 'net_pnl': 0.0, 'return_pct': 0.0, 'pf': 0.0, 'max_dd': 0.0}

    wins = [p for p in trades if p > 0]
    losses = [abs(p) for p in trades if p <= 0]
    wr = (len(wins) / len(trades)) * 100.0
    gross_win = sum(wins)
    gross_loss = sum(losses)
    pf = gross_win / gross_loss if gross_loss > 0 else 999.0
    net_pnl = equity - starting_balance
    ret_pct = (net_pnl / starting_balance) * 100.0

    s_eq = pd.Series(eq_curve)
    peaks = s_eq.cummax()
    dds = (s_eq - peaks) / peaks * 100.0
    max_dd = dds.min()

    res = {
        'strategy': name,
        'trades': len(trades),
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(wr, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'pf': round(pf, 3),
        'max_dd': round(max_dd, 2)
    }
    print(f"[{name}] Trades: {res['trades']:3d} | WR: {res['win_rate']:5.2f}% | PF: {res['pf']:5.3f} | Net PnL: ${res['net_pnl']:9.2f} ({res['return_pct']:+6.2f}%) | Max DD: {res['max_dd']:6.2f}%")
    return res

print("\n--- BENCHMARK RESULTS AT 5X LEVERAGE (Taker fee 0.06%) ---")
backtest_strategy(df['sig_fisher'], "Fisher Transform + Stoch RSI", leverage=5.0)
backtest_strategy(df['sig_dpo'], "DPO Cycle Peak Exhaustion", leverage=5.0)
backtest_strategy(df['sig_cmo'], "CMO Volatility Band Exhaustion", leverage=5.0)
backtest_strategy(df['sig_wavelet_confluence'], "Wavelet / Multi-Scale Confluence", leverage=5.0)
