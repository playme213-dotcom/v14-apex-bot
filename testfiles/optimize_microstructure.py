import time
import bisect
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
t0 = time.time()
print("[LOAD] Reading CSV...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
n = len(df)

highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
opens = df['open'].values
volumes = df['volume'].values
quote_volumes = df['quote_volume'].values
trades_counts = df['trades_count'].values
timestamps_min = ((df['datetime'] - df['datetime'].iloc[0]) / np.timedelta64(1, 'm')).astype(np.int64).values

# Microstructure features
candle_ranges = np.maximum(highs - lows, 1e-4)
intra_vwaps = np.where(volumes > 0, quote_volumes / (volumes + 1e-9), (highs + lows + closes) / 3.0)
intra_vwaps = np.clip(intra_vwaps, lows, highs)
vwap_pos = (intra_vwaps - lows) / candle_ranges
upper_wicks = (highs - np.maximum(opens, closes)) / candle_ranges
lower_wicks = (np.minimum(opens, closes) - lows) / candle_ranges
body_ratios = np.abs(closes - opens) / candle_ranges

vol_ma20 = pd.Series(volumes).rolling(20, min_periods=1).mean().values
vol_ratios = volumes / (vol_ma20 + 1e-9)
tc_ma20 = pd.Series(trades_counts).rolling(20, min_periods=1).mean().values
tc_ratios = trades_counts / (tc_ma20 + 1e-9)

tp = (highs + lows + closes) / 3.0
rolling_tp_vol = pd.Series(tp * volumes).rolling(1440, min_periods=60).sum().values
rolling_vol = pd.Series(volumes).rolling(1440, min_periods=60).sum().values
vwaps_24h = np.where(rolling_vol > 0, rolling_tp_vol / (rolling_vol + 1e-9), closes)

absorption_raw = volumes / candle_ranges
abs_mean = pd.Series(absorption_raw).rolling(50, min_periods=10).mean().values
abs_std = pd.Series(absorption_raw).rolling(50, min_periods=10).std().values
abs_zscore = np.where(abs_std > 0, (absorption_raw - abs_mean) / (abs_std + 1e-9), 0.0)

tick_skew = np.clip((intra_vwaps - (highs + lows)/2.0) / (candle_ranges/2.0 + 1e-9), -1.0, 1.0)
bar_deltas = volumes * tick_skew
cvd_30 = pd.Series(bar_deltas).rolling(30, min_periods=5).sum().values

rolling_high20 = pd.Series(highs).rolling(20, min_periods=5).max().values
rolling_high30 = pd.Series(highs).rolling(30, min_periods=5).max().values
rolling_high60 = pd.Series(highs).rolling(60, min_periods=10).max().values
ema9 = pd.Series(closes).ewm(span=9, adjust=False).mean().values
ema20 = pd.Series(closes).ewm(span=20, adjust=False).mean().values

# MTF
df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100

df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100

df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
tr_1h = np.maximum(df_1h['high'].values[1:] - df_1h['low'].values[1:], np.maximum(np.abs(df_1h['high'].values[1:] - df_1h['close'].values[:-1]), np.abs(df_1h['low'].values[1:] - df_1h['close'].values[:-1])))
tr_1h = np.insert(tr_1h, 0, df_1h['high'].values[0] - df_1h['low'].values[0])
df_1h['atr'] = pd.Series(tr_1h).ewm(alpha=1/14, adjust=False).mean().values

df_15m = df.resample('15min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna().reset_index()
delta_15m = df_15m['close'].diff()
gain_15m = delta_15m.where(delta_15m > 0, 0.0)
loss_15m = -delta_15m.where(delta_15m < 0, 0.0)
avg_g = gain_15m.ewm(alpha=1/14, adjust=False).mean()
avg_l = loss_15m.ewm(alpha=1/14, adjust=False).mean()
rs_15m = avg_g / (avg_l + 1e-9)
df_15m['rsi14'] = (100 - (100 / (1 + rs_15m))).values
mf_mult = ((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)
df_15m['cmf'] = (mf_mult * df_15m['volume']).rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)

df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
lowest_l = df_5m['low'].rolling(9).min()
highest_h = df_5m['high'].rolling(9).max()
stoch_k = 100 * (df_5m['close'] - lowest_l) / (highest_h - lowest_l + 1e-9)
df_5m['stoch_k'] = stoch_k
df_5m['stoch_d'] = stoch_k.rolling(3).mean()

d1_shifted = df_1d.shift(1).set_index('datetime')
h4_shifted = df_4h.shift(1).set_index('datetime')
h1_shifted = df_1h.shift(1).set_index('datetime')
m15_shifted = df_15m.shift(1).set_index('datetime')
m5_shifted = df_5m.shift(1).set_index('datetime')

s_1d = df['datetime'].dt.floor('D')
s_4h = df['datetime'].dt.floor('4h')
s_1h = df['datetime'].dt.floor('1h')
s_15m = df['datetime'].dt.floor('15min')
s_5m = df['datetime'].dt.floor('5min')

arr_1d_close = s_1d.map(d1_shifted['close']).values
arr_1d_ema20 = s_1d.map(d1_shifted['ema20']).values
arr_1d_slope = s_1d.map(d1_shifted['ema20_slope']).values

arr_4h_ema20 = s_4h.map(h4_shifted['ema20']).values
arr_4h_ema50 = s_4h.map(h4_shifted['ema50']).values
arr_4h_slope = s_4h.map(h4_shifted['ema20_slope']).values

arr_1h_close = s_1h.map(h1_shifted['close']).values
arr_1h_ema20 = s_1h.map(h1_shifted['ema20']).values
arr_1h_ema50 = s_1h.map(h1_shifted['ema50']).values
arr_1h_atr = s_1h.map(h1_shifted['atr']).fillna(0.8).values

arr_15m_cmf = s_15m.map(m15_shifted['cmf']).fillna(0.0).values
arr_15m_rsi = s_15m.map(m15_shifted['rsi14']).fillna(50.0).values

arr_5m_stoch_k = s_5m.map(m5_shifted['stoch_k']).fillna(50.0).values
arr_5m_stoch_d = s_5m.map(m5_shifted['stoch_d']).fillna(50.0).values

# Macro bearish alignment mask
macro_bear = (closes <= vwaps_24h * 1.002) & \
             ~((arr_1d_close > arr_1d_ema20) & (arr_1d_slope > 0.05)) & \
             ~((arr_4h_ema20 > arr_4h_ema50) & (arr_4h_slope > 0.05)) & \
             (arr_15m_cmf <= 0.08) & \
             (arr_15m_rsi >= 45.0) & (arr_15m_rsi <= 75.0)

def simulate_engine(signals, leverage=5.0, risk_pct=0.03, atr_mult=1.3, tp1_r=1.8, tp2_r=3.2, be_r=0.9, be_buf=0.05, stag_mins=180, cooldown_mins=60):
    starting_balance = 10000.0
    equity = starting_balance
    peak_equity = starting_balance
    max_dd_pct = 0.0
    fee_rate = 0.0006
    
    in_pos = False
    entry_price = 0.0
    sl_price = 0.0
    sl_dist = 0.0
    entry_min = 0
    init_size = 0.0
    curr_size = 0.0
    trade_pnl = 0.0
    be_active = False
    tp1_hit = False
    runner_trailed = False
    last_exit_min = -999999
    
    wins = 0
    losses = 0
    gross_profit = 0.0
    gross_loss = 0.0
    trade_history = []
    
    start_idx = 1440 * 10
    for t in range(start_idx, n - 1):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c = opens[t], highs[t], lows[t], closes[t]
        
        if in_pos:
            mins_in = cur_t_min - entry_min
            
            # Stagnation timeout
            if not tp1_hit and mins_in >= stag_mins:
                exit_price = cur_c
                fee = (entry_price + exit_price) * curr_size * fee_rate
                pnl = (entry_price - exit_price) * curr_size - fee
                trade_pnl += pnl
                equity += trade_pnl
                if trade_pnl > 0:
                    wins += 1
                    gross_profit += trade_pnl
                else:
                    losses += 1
                    gross_loss += abs(trade_pnl)
                trade_history.append({'pnl': trade_pnl, 'type': 'TIME', 'bars': mins_in, 'win': trade_pnl > 0})
                last_exit_min = cur_t_min
                in_pos = False
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100
                if dd > max_dd_pct: max_dd_pct = dd
                continue
                
            # BE activation (+be_r)
            if not be_active and (cur_l <= entry_price - be_r * sl_dist):
                be_active = True
                sl_price = entry_price - be_buf * sl_dist
                
            # Runner trail (+2.2R)
            if tp1_hit and not runner_trailed and (cur_l <= entry_price - 2.2 * sl_dist):
                runner_trailed = True
                new_sl = entry_price - 1.0 * sl_dist
                if new_sl < sl_price: sl_price = new_sl
                
            # SL hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                fee = (entry_price + exit_price) * curr_size * fee_rate
                pnl = (entry_price - exit_price) * curr_size - fee
                trade_pnl += pnl
                equity += trade_pnl
                if trade_pnl > 0:
                    wins += 1
                    gross_profit += trade_pnl
                else:
                    losses += 1
                    gross_loss += abs(trade_pnl)
                trade_history.append({'pnl': trade_pnl, 'type': 'BE' if be_active else 'SL', 'bars': mins_in, 'win': trade_pnl > 0})
                last_exit_min = cur_t_min
                in_pos = False
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100
                if dd > max_dd_pct: max_dd_pct = dd
                continue
                
            # TP1 hit (close 50%)
            if not tp1_hit:
                tp1_target = entry_price - tp1_r * sl_dist
                if cur_l <= tp1_target:
                    tp1_hit = True
                    close_size = init_size * 0.50
                    fee = (entry_price + tp1_target) * close_size * fee_rate
                    realized_pnl = (entry_price - tp1_target) * close_size - fee
                    trade_pnl += realized_pnl
                    curr_size -= close_size
                    be_active = True
                    sl_price = entry_price - be_buf * sl_dist
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    fee = (entry_price + tp2_target) * curr_size * fee_rate
                    pnl = (entry_price - tp2_target) * curr_size - fee
                    trade_pnl += pnl
                    equity += trade_pnl
                    wins += 1
                    gross_profit += trade_pnl
                    trade_history.append({'pnl': trade_pnl, 'type': 'TP2', 'bars': mins_in, 'win': True})
                    last_exit_min = cur_t_min
                    in_pos = False
                    if equity > peak_equity: peak_equity = equity
                    dd = (peak_equity - equity) / peak_equity * 100
                    if dd > max_dd_pct: max_dd_pct = dd
                    continue
                    
        else:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue
            if not signals[t]:
                continue
                
            atr_val = arr_1h_atr[t]
            entry_price = cur_c
            sl_price = round(entry_price + (atr_mult * atr_val), 2)
            sl_dist = sl_price - entry_price
            if sl_dist <= 0.05: continue
            
            dollar_risk = equity * risk_pct
            max_size = (equity * leverage) / entry_price
            init_size = min(dollar_risk / sl_dist, max_size)
            curr_size = init_size
            entry_min = cur_t_min
            trade_pnl = 0.0
            be_active = False
            tp1_hit = False
            runner_trailed = False
            in_pos = True
            
    tot = wins + losses
    wr = (wins / tot * 100.0) if tot > 0 else 0.0
    pf = (gross_profit / gross_loss) if gross_loss > 0 else 999.0
    net_pnl = equity - starting_balance
    ret_pct = net_pnl / starting_balance * 100.0
    return {
        'trades': tot, 'wins': wins, 'losses': losses, 'win_rate': round(wr, 2),
        'net_pnl': round(net_pnl, 2), 'return_pct': round(ret_pct, 2),
        'profit_factor': round(pf, 3), 'max_drawdown': round(-max_dd_pct, 2),
        'ending_equity': round(equity, 2),
        'trades_history': trade_history
    }

print("\n--- Tuning 1: TC_BBD (Microstructure Taker Climax & Bid Depletion) ---")
# Require climax at swing high (high >= rolling_high20 * 0.998) + 5m Stoch K crossing D downward + bid depletion break
for vr in [2.0, 2.5]:
    for atr_m in [1.1, 1.3]:
        for tp1 in [1.6, 2.0]:
            sig = np.zeros(n, dtype=bool)
            for t in range(50, n - 1):
                if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                    for prev in [t-1, t-2]:
                        if vol_ratios[prev] >= vr and vwap_pos[prev] >= 0.55 and upper_wicks[prev] >= 0.28:
                            if highs[prev] >= rolling_high20[prev] * 0.998:
                                if lows[t] < lows[prev] and closes[t] < opens[t]:
                                    sig[t] = True
                                    break
            r = simulate_engine(sig, leverage=5.0, risk_pct=0.03, atr_mult=atr_m, tp1_r=tp1, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
            print(f"TC_BBD | VR={vr} ATRm={atr_m} TP1={tp1} -> Trades: {r['trades']} WR: {r['win_rate']}% PF: {r['profit_factor']} Net: ${r['net_pnl']} MaxDD: {r['max_drawdown']}%")

print("\n--- Tuning 2: IA_TBF (Iceberg Absorption & Trapped Buyer Flush) ---")
for abs_z in [1.8, 2.2]:
    for atr_m in [1.1, 1.3]:
        for tp1 in [1.6, 2.0]:
            sig = np.zeros(n, dtype=bool)
            for t in range(50, n - 1):
                if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                    for prev in [t-1, t-2]:
                        if abs_zscore[prev] >= abs_z and tc_ratios[prev] >= 1.4 and highs[prev] >= rolling_high20[prev] * 0.998:
                            if vwap_pos[prev] >= 0.52 and closes[t] < closes[prev] and closes[t] < opens[t]:
                                sig[t] = True
                                break
            r = simulate_engine(sig, leverage=5.0, risk_pct=0.03, atr_mult=atr_m, tp1_r=tp1, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
            print(f"IA_TBF | AbsZ={abs_z} ATRm={atr_m} TP1={tp1} -> Trades: {r['trades']} WR: {r['win_rate']}% PF: {r['profit_factor']} Net: ${r['net_pnl']} MaxDD: {r['max_drawdown']}%")

print("\n--- Tuning 3: OBI_PNR (Psychological Round Number OBI Top Rejection) ---")
for step in [1.0, 2.5, 5.0]:
    for atr_m in [1.1, 1.3]:
        for tp1 in [1.6, 2.0]:
            sig = np.zeros(n, dtype=bool)
            for t in range(50, n - 1):
                if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                    r_val = round(highs[t] / step) * step
                    if highs[t] >= r_val and closes[t] < r_val and upper_wicks[t] >= 0.30:
                        if vol_ratios[t] >= 1.2 and intra_vwaps[t] >= r_val - 0.25:
                            sig[t] = True
            r = simulate_engine(sig, leverage=5.0, risk_pct=0.03, atr_mult=atr_m, tp1_r=tp1, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
            print(f"OBI_PNR | Step={step} ATRm={atr_m} TP1={tp1} -> Trades: {r['trades']} WR: {r['win_rate']}% PF: {r['profit_factor']} Net: ${r['net_pnl']} MaxDD: {r['max_drawdown']}%")

print("\n--- Tuning 4: CVD_DIV (Microstructure CVD Divergence) ---")
for lb in [25, 35]:
    for div_r in [0.5, 0.7]:
        for tp1 in [1.6, 2.0]:
            sig = np.zeros(n, dtype=bool)
            for t in range(60, n - 1):
                if macro_bear[t] and arr_5m_stoch_k[t] <= arr_5m_stoch_d[t]:
                    prev_h = np.max(highs[t-lb:t-5])
                    prev_cvd = np.max(cvd_30[t-lb:t-5])
                    if highs[t] > prev_h and cvd_30[t] < prev_cvd * div_r:
                        if closes[t] < opens[t] and upper_wicks[t] >= 0.20:
                            sig[t] = True
            r = simulate_engine(sig, leverage=5.0, risk_pct=0.03, atr_mult=1.2, tp1_r=tp1, tp2_r=3.2, be_r=0.85, cooldown_mins=60)
            print(f"CVD_DIV | LB={lb} DivR={div_r} TP1={tp1} -> Trades: {r['trades']} WR: {r['win_rate']}% PF: {r['profit_factor']} Net: ${r['net_pnl']} MaxDD: {r['max_drawdown']}%")

