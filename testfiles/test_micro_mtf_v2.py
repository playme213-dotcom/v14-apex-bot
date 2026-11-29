import time
import bisect
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
t0 = time.time()
print("[LOAD] Reading 1-year SOL 1m dataset...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
n_bars = len(df)
print(f"[LOAD] Loaded {n_bars:,} bars in {time.time()-t0:.2f}s")

# Extract 1m arrays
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

# Volume MA 20 & Trades MA 20
vol_ma20 = pd.Series(volumes).rolling(20, min_periods=1).mean().values
vol_ratios = volumes / (vol_ma20 + 1e-9)
tc_ma20 = pd.Series(trades_counts).rolling(20, min_periods=1).mean().values
tc_ratios = trades_counts / (tc_ma20 + 1e-9)

# 24h rolling VWAP
tp = (highs + lows + closes) / 3.0
rolling_tp_vol = pd.Series(tp * volumes).rolling(1440, min_periods=60).sum().values
rolling_vol = pd.Series(volumes).rolling(1440, min_periods=60).sum().values
vwaps_24h = np.where(rolling_vol > 0, rolling_tp_vol / (rolling_vol + 1e-9), closes)

# Absorption & CVD
absorption_raw = volumes / candle_ranges
abs_mean = pd.Series(absorption_raw).rolling(50, min_periods=10).mean().values
abs_std = pd.Series(absorption_raw).rolling(50, min_periods=10).std().values
abs_zscore = np.where(abs_std > 0, (absorption_raw - abs_mean) / (abs_std + 1e-9), 0.0)

tick_skew = np.clip((intra_vwaps - (highs + lows)/2.0) / (candle_ranges/2.0 + 1e-9), -1.0, 1.0)
bar_deltas = volumes * tick_skew
cvd_30 = pd.Series(bar_deltas).rolling(30, min_periods=5).sum().values

# Rolling 1m lookbacks
rolling_high30 = pd.Series(highs).rolling(30, min_periods=5).max().values
rolling_high60 = pd.Series(highs).rolling(60, min_periods=10).max().values
ema9 = pd.Series(closes).ewm(span=9, adjust=False).mean().values
ema20 = pd.Series(closes).ewm(span=20, adjust=False).mean().values

print("[BUILD] Generating MTF series with shift(1)...")
# 1D
df_1d = df.resample('1D', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_1d['ema20'] = df_1d['close'].ewm(span=20, adjust=False).mean()
df_1d['ema20_slope'] = (df_1d['ema20'] - df_1d['ema20'].shift(1)) / (df_1d['ema20'].shift(1) + 1e-9) * 100

# 4H
df_4h = df.resample('4h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_4h['ema20'] = df_4h['close'].ewm(span=20, adjust=False).mean()
df_4h['ema50'] = df_4h['close'].ewm(span=50, adjust=False).mean()
df_4h['ema20_slope'] = (df_4h['ema20'] - df_4h['ema20'].shift(1)) / (df_4h['ema20'].shift(1) + 1e-9) * 100

# 1H
df_1h = df.resample('1h', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
df_1h['ema20'] = df_1h['close'].ewm(span=20, adjust=False).mean()
df_1h['ema50'] = df_1h['close'].ewm(span=50, adjust=False).mean()
tr_1h = np.maximum(df_1h['high'].values[1:] - df_1h['low'].values[1:], np.maximum(np.abs(df_1h['high'].values[1:] - df_1h['close'].values[:-1]), np.abs(df_1h['low'].values[1:] - df_1h['close'].values[:-1])))
tr_1h = np.insert(tr_1h, 0, df_1h['high'].values[0] - df_1h['low'].values[0])
df_1h['atr'] = pd.Series(tr_1h).ewm(alpha=1/14, adjust=False).mean().values

# 15m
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

# 5m
df_5m = df.resample('5min', on='datetime').agg({'open':'first','high':'max','low':'min','close':'last'}).dropna().reset_index()
lowest_l = df_5m['low'].rolling(9).min()
highest_h = df_5m['high'].rolling(9).max()
stoch_k = 100 * (df_5m['close'] - lowest_l) / (highest_h - lowest_l + 1e-9)
df_5m['stoch_k'] = stoch_k
df_5m['stoch_d'] = stoch_k.rolling(3).mean()

# Build shifted lookup dictionaries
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

dt_1d_arr = df['datetime'].dt.floor('D').values
dt_4h_arr = df['datetime'].dt.floor('4h').values
dt_1h_arr = df['datetime'].dt.floor('1h').values
dt_15m_arr = df['datetime'].dt.floor('15min').values
dt_5m_arr = df['datetime'].dt.floor('5min').values

print(f"[SETUP] Ready in {time.time()-t0:.2f}s")

def run_simulation(strategy_name, signal_func, cfg):
    leverage = cfg.get('leverage', 5.0)
    risk_pct = cfg.get('risk_pct', 0.02) # 2% dollar risk per trade at 5x isolated leverage
    tp1_r = cfg.get('tp1_r', 2.0)
    tp2_r = cfg.get('tp2_r', 3.5)
    be_buf = cfg.get('be_buf', 0.05)
    stag_minutes = cfg.get('stag_minutes', 180)
    cooldown_mins = cfg.get('cooldown_mins', 60)
    atr_mult = cfg.get('atr_mult', 1.5)
    fee_rate = 0.0006 # 0.05% taker + 0.01% slippage
    
    starting_balance = 10000.0
    equity = starting_balance
    peak_equity = starting_balance
    max_dd_pct = 0.0
    trades = []
    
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
    
    start_idx = 1440 * 10
    for t in range(start_idx, n_bars):
        cur_t_min = timestamps_min[t]
        cur_o, cur_h, cur_l, cur_c, cur_v = opens[t], highs[t], lows[t], closes[t], volumes[t]
        
        if in_pos:
            mins_in = cur_t_min - entry_min
            
            # 1. Stagnation Timeout
            if not tp1_hit and mins_in >= stag_minutes:
                exit_price = cur_c
                fee = (entry_price + exit_price) * curr_size * fee_rate
                pnl = (entry_price - exit_price) * curr_size - fee
                trade_pnl += pnl
                equity += trade_pnl
                trades.append({'pnl': trade_pnl, 'reason': 'STAGNATION_TIMEOUT', 'holding_mins': mins_in, 'win': trade_pnl > 0})
                last_exit_min = cur_t_min
                in_pos = False
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100
                if dd > max_dd_pct: max_dd_pct = dd
                continue
                
            # 2. Breakeven Activation (+1.0R)
            if not be_active and (cur_l <= entry_price - 1.0 * sl_dist):
                be_active = True
                sl_price = entry_price - be_buf * sl_dist
                
            # 3. Runner Trailing (+2.5R)
            if tp1_hit and not runner_trailed and (cur_l <= entry_price - 2.5 * sl_dist):
                runner_trailed = True
                new_sl = entry_price - 1.0 * sl_dist
                if new_sl < sl_price:
                    sl_price = new_sl
                    
            # 4. SL / BE Hit
            if cur_h >= sl_price:
                exit_price = max(sl_price, cur_o)
                fee = (entry_price + exit_price) * curr_size * fee_rate
                pnl = (entry_price - exit_price) * curr_size - fee
                trade_pnl += pnl
                equity += trade_pnl
                reason = 'STOP_LOSS' if not be_active else ('TRAIL_PROFIT' if runner_trailed else 'BREAKEVEN_STOP')
                trades.append({'pnl': trade_pnl, 'reason': reason, 'holding_mins': mins_in, 'win': trade_pnl > 0})
                last_exit_min = cur_t_min
                in_pos = False
                if equity > peak_equity: peak_equity = equity
                dd = (peak_equity - equity) / peak_equity * 100
                if dd > max_dd_pct: max_dd_pct = dd
                continue
                
            # 5. TP1 Hit (close 50% position)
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
                    
            # 6. TP2 Hit (close remaining 50%)
            elif tp1_hit:
                tp2_target = entry_price - tp2_r * sl_dist
                if cur_l <= tp2_target:
                    fee = (entry_price + tp2_target) * curr_size * fee_rate
                    pnl = (entry_price - tp2_target) * curr_size - fee
                    trade_pnl += pnl
                    equity += trade_pnl
                    trades.append({'pnl': trade_pnl, 'reason': 'TP2_RUNNER', 'holding_mins': mins_in, 'win': True})
                    last_exit_min = cur_t_min
                    in_pos = False
                    if equity > peak_equity: peak_equity = equity
                    dd = (peak_equity - equity) / peak_equity * 100
                    if dd > max_dd_pct: max_dd_pct = dd
                    continue
                    
        else:
            if cur_t_min - last_exit_min < cooldown_mins:
                continue

            # 1D Macro Gate
            cur_1d_bucket = pd.Timestamp(dt_1d_arr[t], tz='UTC')
            idx_1d = bisect.bisect_left(d1_keys, cur_1d_bucket) - 1
            if idx_1d < 0: continue
            b_1d = d1_dict[d1_keys[idx_1d]]
            if b_1d['close'] > b_1d['ema20'] and b_1d['ema20_slope'] > 0:
                continue

            # 4H Macro Gate
            cur_4h_bucket = pd.Timestamp(dt_4h_arr[t], tz='UTC')
            idx_4h = bisect.bisect_left(h4_keys, cur_4h_bucket) - 1
            if idx_4h < 0: continue
            b_4h = h4_dict[h4_keys[idx_4h]]
            if b_4h['ema20'] >= b_4h['ema50'] and b_4h['ema20_slope'] > 0.05:
                continue

            # 24h Rolling VWAP Gate
            cur_vwap = vwaps_24h[t]
            if not np.isnan(cur_vwap) and cur_c > cur_vwap * 1.002:
                continue

            # 15m Confluence (CMF & RSI Exhaustion Zone)
            cur_15m_bucket = pd.Timestamp(dt_15m_arr[t], tz='UTC')
            idx_15m = bisect.bisect_left(m15_keys, cur_15m_bucket) - 1
            if idx_15m >= 0:
                b_15m = m15_dict[m15_keys[idx_15m]]
                if not np.isnan(b_15m['cmf']) and b_15m['cmf'] > 0.08:
                    continue
                if not np.isnan(b_15m['rsi14']) and b_15m['rsi14'] < 42:
                    continue # Avoid shorting deep oversold RSI

            # 1H HTF lookup for ATR
            cur_1h_bucket = pd.Timestamp(dt_1h_arr[t], tz='UTC')
            idx_1h = bisect.bisect_left(h1_keys, cur_1h_bucket) - 1
            if idx_1h < 0: continue
            b_1h = h1_dict[h1_keys[idx_1h]]
            atr_1h = b_1h.get('atr', 0.8)
            if np.isnan(atr_1h) or atr_1h <= 0.05: atr_1h = 0.8

            # Check Microstructure Trigger Signal
            if not signal_func(t, b_1h, atr_1h):
                continue
                
            entry_price = cur_c
            sl_price = round(entry_price + (atr_mult * atr_1h), 2)
            sl_dist = sl_price - entry_price
            if sl_dist <= 0.05: continue
            
            dollar_risk = equity * risk_pct
            # Cap maximum position size to isolated 5x margin
            max_size = (equity * leverage) / entry_price
            init_size = min(dollar_risk / sl_dist, max_size)
            curr_size = init_size
            entry_min = cur_t_min
            trade_pnl = 0.0
            be_active = False
            tp1_hit = False
            runner_trailed = False
            in_pos = True

    # Performance
    wins = [tr for tr in trades if tr['win']]
    losses = [tr for tr in trades if not tr['win']]
    total_trades = len(trades)
    win_rate = (len(wins) / total_trades * 100) if total_trades > 0 else 0.0
    net_pnl = equity - starting_balance
    return_pct = (net_pnl / starting_balance) * 100
    gross_profit = sum(tr['pnl'] for tr in wins) if wins else 0.0
    gross_loss = abs(sum(tr['pnl'] for tr in losses)) if losses else 1e-9
    pf = gross_profit / gross_loss if gross_loss > 0 else 999.0
    
    return {
        'strategy': strategy_name,
        'trades': total_trades,
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(win_rate, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(return_pct, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown': round(-max_dd_pct, 2),
        'ending_equity': round(equity, 2)
    }

# 1. Microstructure Taker Buy Climax + Bid Depletion
def sig_taker_climax(t, b_1h, atr_1h):
    # Climax at t-1 or t-2: volume ratio >= 2.0, vwap_pos >= 0.55
    # Depletion at t: break below climax low, bearish close
    for prev in [t-1, t-2]:
        if vol_ratios[prev] >= 1.8 and vwap_pos[prev] >= 0.55 and (upper_wicks[prev] >= 0.28 or closes[prev] < opens[prev]):
            if lows[t] < lows[prev] and closes[t] < opens[t]:
                return True
    return False

# 2. Tick-Level Aggressive Absorption & Trapped Flush
def sig_iceberg_absorption(t, b_1h, atr_1h):
    # Absorption at t-1 or t-2: high absorption z-score near local high, confirmation at t
    for prev in [t-1, t-2]:
        if abs_zscore[prev] >= 1.6 and tc_ratios[prev] >= 1.3 and highs[prev] >= rolling_high30[prev] * 0.997:
            if vwap_pos[prev] >= 0.52 and closes[t] < closes[prev] and closes[t] < opens[t]:
                return True
    return False

# 3. Psychological Round Number OBI Top Rejection
def sig_round_rejection(t, b_1h, atr_1h):
    r = round(highs[t])
    if highs[t] >= r and closes[t] < r and upper_wicks[t] >= 0.30:
        if vol_ratios[t] >= 1.2 and intra_vwaps[t] >= r - 0.25:
            return True
    return False

# 4. Microstructure CVD Divergence
def sig_cvd_divergence(t, b_1h, atr_1h):
    prev_h = np.max(highs[t-30:t-5])
    prev_cvd = np.max(cvd_30[t-30:t-5])
    if highs[t] > prev_h and cvd_30[t] < prev_cvd * 0.70:
        if closes[t] < opens[t] and upper_wicks[t] >= 0.22:
            return True
    return False

print("\n--- Running Calibrated 5x Isolated Leverage Simulations ---")
cfg = {'leverage': 5.0, 'risk_pct': 0.025, 'tp1_r': 2.0, 'tp2_r': 3.5, 'stag_minutes': 180, 'cooldown_mins': 60, 'atr_mult': 1.5}

res1 = run_simulation("TC_BBD (Taker Climax & Bid Depletion)", sig_taker_climax, cfg)
print(res1)

res2 = run_simulation("IA_TBF (Iceberg Absorption & Trapped Flush)", sig_iceberg_absorption, cfg)
print(res2)

res3 = run_simulation("OBI_PNR (Psychological Round OBI Rejection)", sig_round_rejection, cfg)
print(res3)

res4 = run_simulation("CVD_DIV (Microstructure CVD Divergence)", sig_cvd_divergence, cfg)
print(res4)

