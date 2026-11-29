import time
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
t0 = time.time()
print("[LOAD] Loading 1-year SOL dataset...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
n = len(df)
print(f"[LOAD] Loaded {n:,} rows in {time.time()-t0:.2f}s")

# Extract series
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
opens = df['open'].values
volumes = df['volume'].values
quote_volumes = df['quote_volume'].values
trades_counts = df['trades_count'].values
timestamps = df['timestamp'].values

# Microstructure features
candle_ranges = np.maximum(highs - lows, 1e-4)
intra_vwaps = np.where(volumes > 0, quote_volumes / (volumes + 1e-9), (highs + lows + closes) / 3.0)
intra_vwaps = np.clip(intra_vwaps, lows, highs)
vwap_pos = (intra_vwaps - lows) / candle_ranges
upper_wicks = (highs - np.maximum(opens, closes)) / candle_ranges
lower_wicks = (np.minimum(opens, closes) - lows) / candle_ranges
body_ratios = np.abs(closes - opens) / candle_ranges

# ATR 14
tr = np.maximum(highs[1:] - lows[1:], np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])))
tr = np.insert(tr, 0, highs[0] - lows[0])
atr14 = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().values

# Volume MA 20 & Trades MA 20
vol_ma20 = pd.Series(volumes).rolling(20, min_periods=1).mean().values
vol_ratio = volumes / (vol_ma20 + 1e-9)
tc_ma20 = pd.Series(trades_counts).rolling(20, min_periods=1).mean().values
tc_ratio = trades_counts / (tc_ma20 + 1e-9)

# 24h rolling VWAP
tp = (highs + lows + closes) / 3.0
tp_vol = tp * volumes
rolling_tp_vol = pd.Series(tp_vol).rolling(1440, min_periods=60).sum().values
rolling_vol = pd.Series(volumes).rolling(1440, min_periods=60).sum().values
vwap_24h = np.where(rolling_vol > 0, rolling_tp_vol / (rolling_vol + 1e-9), closes)

# EMA 9, 20, 50, 200
ema9 = pd.Series(closes).ewm(span=9, adjust=False).mean().values
ema20 = pd.Series(closes).ewm(span=20, adjust=False).mean().values
ema50 = pd.Series(closes).ewm(span=50, adjust=False).mean().values
ema200 = pd.Series(closes).ewm(span=200, adjust=False).mean().values

# Estimated Delta & CVD 30
tick_skew = np.clip((intra_vwaps - (highs + lows)/2.0) / (candle_ranges/2.0 + 1e-9), -1.0, 1.0)
bar_deltas = volumes * tick_skew
cvd_30 = pd.Series(bar_deltas).rolling(30, min_periods=5).sum().values

# Absorption Ratio & Z-score
absorption_raw = volumes / candle_ranges
abs_mean = pd.Series(absorption_raw).rolling(50, min_periods=10).mean().values
abs_std = pd.Series(absorption_raw).rolling(50, min_periods=10).std().values
abs_zscore = np.where(abs_std > 0, (absorption_raw - abs_mean) / (abs_std + 1e-9), 0.0)

# Rolling High 30
rolling_high30 = pd.Series(highs).rolling(30, min_periods=5).max().values

print(f"[PREP] Feature arrays computed in {time.time()-t0:.2f}s")

def simulate_strategy(signals, entry_offset=1, leverage=5.0, pt_r=2.0, sl_mult=1.0, be_r=1.0, be_buf=0.05, max_bars=180, cooldown=60, fee_bps=5.0, slippage_bps=1.0):
    cost_factor = (fee_bps + slippage_bps) / 10000.0 # 6 bps one-way
    capital = 10000.0
    peak_capital = capital
    max_dd = 0.0
    trades = []
    in_pos = False
    entry_price = 0.0
    sl_price = 0.0
    pt_price = 0.0
    be_price = 0.0
    be_active = False
    unit_risk = 0.0
    entry_bar = 0
    last_exit_bar = -9999
    
    start_bar = 1440 * 2
    for i in range(start_bar, n - max_bars):
        if not in_pos:
            if signals[i] and (i - last_exit_bar >= cooldown):
                entry_bar = i + entry_offset
                if entry_bar >= n: break
                entry_price = opens[entry_bar]
                
                # SL based on local swing high + ATR buffer
                local_h = np.max(highs[max(0, i-5):i+1])
                risk = max((local_h - entry_price) * sl_mult, atr14[i] * 0.8)
                risk = max(risk, entry_price * 0.003) # at least 0.3%
                
                sl_price = entry_price + risk
                pt_price = entry_price - (risk * pt_r)
                be_price = entry_price - (risk * be_buf)
                be_active = False
                unit_risk = risk
                in_pos = True
        else:
            if i <= entry_bar:
                continue
            bars_held = i - entry_bar
            cur_h = highs[i]
            cur_l = lows[i]
            cur_c = closes[i]
            
            # Breakeven ratchet
            if not be_active and cur_l <= (entry_price - unit_risk * be_r):
                be_active = True
                sl_price = be_price
                
            # Check SL exit
            if cur_h >= sl_price:
                exit_price = max(sl_price, opens[i])
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - (2 * cost_factor)
                pnl = capital * net_pct * leverage
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (peak_capital - capital) / peak_capital * 100
                if dd > max_dd: max_dd = dd
                trades.append({
                    'result': 'BE' if be_active else 'SL',
                    'pct': net_pct,
                    'pnl': pnl,
                    'bars': bars_held,
                    'win': pnl > 0
                })
                last_exit_bar = i
                in_pos = False
                continue
                
            # Check PT exit
            if cur_l <= pt_price:
                exit_price = pt_price
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - (2 * cost_factor)
                pnl = capital * net_pct * leverage
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (peak_capital - capital) / peak_capital * 100
                if dd > max_dd: max_dd = dd
                trades.append({
                    'result': 'PT',
                    'pct': net_pct,
                    'pnl': pnl,
                    'bars': bars_held,
                    'win': True
                })
                last_exit_bar = i
                in_pos = False
                continue
                
            # Stagnation exit
            if bars_held >= max_bars:
                exit_price = cur_c
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - (2 * cost_factor)
                pnl = capital * net_pct * leverage
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (peak_capital - capital) / peak_capital * 100
                if dd > max_dd: max_dd = dd
                trades.append({
                    'result': 'TIME',
                    'pct': net_pct,
                    'pnl': pnl,
                    'bars': bars_held,
                    'win': pnl > 0
                })
                last_exit_bar = i
                in_pos = False
                continue

    tot = len(trades)
    if tot == 0:
        return {'trades': 0, 'win_rate': 0, 'net_pnl': 0, 'pf': 0, 'max_dd': 0, 'capital': capital}
    wins = [t for t in trades if t['win']]
    losses = [t for t in trades if not t['win']]
    wr = len(wins) / tot * 100.0
    sum_win = sum([t['pnl'] for t in wins]) if wins else 0.0
    sum_loss = abs(sum([t['pnl'] for t in losses])) if losses else 1e-9
    pf = sum_win / sum_loss if sum_loss > 0 else 999.0
    net_pnl = capital - 10000.0
    ret_pct = net_pnl / 10000.0 * 100.0
    
    return {
        'trades': tot,
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': round(wr, 2),
        'net_pnl': round(net_pnl, 2),
        'return_pct': round(ret_pct, 2),
        'profit_factor': round(pf, 3),
        'max_drawdown': round(max_dd, 2),
        'ending_capital': round(capital, 2)
    }

print("\n--- Strategy 1: Taker Climax & Bid Depletion (TC_BBD) ---")
sig1 = np.zeros(n, dtype=bool)
for t in range(50, n - 2):
    if (vol_ratio[t] >= 2.2 and vwap_pos[t] >= 0.58 and upper_wicks[t] >= 0.30 and closes[t] <= vwap_24h[t] * 1.008):
        if lows[t+1] < lows[t] and closes[t+1] < opens[t+1]:
            sig1[t+1] = True

res1 = simulate_strategy(sig1, entry_offset=1, leverage=5.0, pt_r=2.2, sl_mult=1.1, be_r=1.0, max_bars=120, cooldown=75)
print("S1 Results (5x):", res1)

print("\n--- Strategy 2: Aggressive Absorption / Iceberg Reversal (IA_TBF) ---")
sig2 = np.zeros(n, dtype=bool)
for t in range(50, n - 2):
    if (abs_zscore[t] >= 2.0 and tc_ratio[t] >= 1.5 and highs[t] >= rolling_high30[t] * 0.998):
        if (vwap_pos[t] >= 0.55 and upper_wicks[t] >= 0.25):
            if closes[t+1] < closes[t] and closes[t+1] < ema9[t+1]:
                sig2[t+1] = True

res2 = simulate_strategy(sig2, entry_offset=1, leverage=5.0, pt_r=2.5, sl_mult=1.1, be_r=1.0, max_bars=120, cooldown=75)
print("S2 Results (5x):", res2)

print("\n--- Strategy 3: Psychological Round Number OBI Top Rejection (OBI_PNR) ---")
sig3 = np.zeros(n, dtype=bool)
round_levels = np.round(highs)
sweep_above = (highs >= round_levels) & (highs <= round_levels + atr14 * 0.25)
rejected_below = (closes < round_levels) & (upper_wicks >= 0.35)
macro_bear = (closes <= ema200 * 1.005) | (closes <= vwap_24h * 1.002)
vol_confirm = vol_ratio >= 1.4

for t in range(50, n - 1):
    if sweep_above[t] and rejected_below[t] and macro_bear[t] and vol_confirm[t]:
        if intra_vwaps[t] >= round_levels[t] - atr14[t] * 0.1:
            sig3[t] = True

res3 = simulate_strategy(sig3, entry_offset=1, leverage=5.0, pt_r=2.0, sl_mult=1.0, be_r=1.0, max_bars=150, cooldown=60)
print("S3 Results (5x):", res3)

print("\n--- Strategy 4: Microstructure CVD Divergence Exhaustion (CVD_DIV) ---")
sig4 = np.zeros(n, dtype=bool)
for t in range(60, n - 1):
    if closes[t] <= vwap_24h[t] * 1.005:
        prev_h_window = highs[t-30:t-5]
        prev_cvd_window = cvd_30[t-30:t-5]
        if highs[t] > np.max(prev_h_window) and cvd_30[t] < np.max(prev_cvd_window) * 0.75:
            if closes[t] < opens[t] and closes[t] < ema9[t]:
                sig4[t] = True

res4 = simulate_strategy(sig4, entry_offset=1, leverage=5.0, pt_r=2.2, sl_mult=1.1, be_r=1.0, max_bars=150, cooldown=75)
print("S4 Results (5x):", res4)

