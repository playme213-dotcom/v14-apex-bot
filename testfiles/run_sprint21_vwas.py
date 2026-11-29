import pandas as pd
import numpy as np
import json
import os

print("Starting SPRINT 21: 15m Volume-Weighted Average Spread (VWAS) Audit...")

# 1. Load data
DATA_PATH = "/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv"
df = pd.read_csv(DATA_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
df.sort_values('timestamp', inplace=True)
df.reset_index(drop=True, inplace=True)

n_bars = len(df)
print(f"Loaded {n_bars:,} 1m bars from {df['datetime'].iloc[0]} to {df['datetime'].iloc[-1]}")

# 2. Resample to 15m
# On 15m bar:
# High, Low, Close, Open, Volume, Quote_volume
# Also calculate 15m Volume-Weighted Average Spread (VWAS) across the 15 1m constituent bars:
# Constituent spread: 1m (High - Low) / Close
# VWAS per 15m bar = sum(1m_range * 1m_vol) / sum(1m_vol)
# Or Price Range per unit Volume (or volume-weighted range).
# Also standard 15m High - Low range, relative spread = (High - Low) / VWAP, or (High - Low) / Close.

df['bar_range_1m'] = df['high'] - df['low']
df['range_x_vol'] = df['bar_range_1m'] * df['volume']
df['typical_price_x_vol'] = ((df['high'] + df['low'] + df['close']) / 3.0) * df['volume']

# Map each 1m bar to 15m bar index
df['bar15_idx'] = df.index // 15

# Group by 15m
agg_15m = df.groupby('bar15_idx').agg(
    timestamp=('timestamp', 'first'),
    datetime=('datetime', 'first'),
    open=('open', 'first'),
    high=('high', 'max'),
    low=('low', 'min'),
    close=('close', 'last'),
    volume=('volume', 'sum'),
    quote_volume=('quote_volume', 'sum'),
    sum_range_vol=('range_x_vol', 'sum'),
    sum_tp_vol=('typical_price_x_vol', 'sum')
).reset_index()

# 15m VWAS (Volume-Weighted Average Spread):
# Average spread (High - Low) weighted by volume of constituent 1m bars
agg_15m['vwas'] = agg_15m['sum_range_vol'] / (agg_15m['volume'] + 1e-12)
# Relative VWAS (basis points of close)
agg_15m['vwas_bps'] = (agg_15m['vwas'] / agg_15m['close']) * 10000.0

# 15m Bar Range
agg_15m['range_15m'] = agg_15m['high'] - agg_15m['low']
agg_15m['range_15m_bps'] = (agg_15m['range_15m'] / agg_15m['close']) * 10000.0

# Rolling VWAS 20-period MA
agg_15m['vwas_ma20'] = agg_15m['vwas'].rolling(20).mean()
agg_15m['vwas_ratio'] = agg_15m['vwas'] / (agg_15m['vwas_ma20'] + 1e-12)

# VWAS Slope / Trend (contracting vs expanding)
# Contracting: vwas < vwas_ma20 OR vwas < vwas.shift(1) (or 3-bar slope)
agg_15m['vwas_contracting_ma'] = agg_15m['vwas'] < agg_15m['vwas_ma20']
agg_15m['vwas_expanding_ma'] = agg_15m['vwas'] > agg_15m['vwas_ma20']
agg_15m['vwas_contracting_1bar'] = agg_15m['vwas'] < agg_15m['vwas'].shift(1)
agg_15m['vwas_expanding_1bar'] = agg_15m['vwas'] > agg_15m['vwas'].shift(1)
agg_15m['vwas_ratio_thin'] = agg_15m['vwas_ratio'] < 0.8  # Severely compressed spread
agg_15m['vwas_ratio_wide'] = agg_15m['vwas_ratio'] > 1.2  # Expanded spread

# 15m VWAP
# Cumulative or rolling 20-period 15m VWAP
agg_15m['vwap_15m'] = agg_15m['sum_tp_vol'].rolling(20).sum() / (agg_15m['volume'].rolling(20).sum() + 1e-12)

# 15m OBV and OBV EMA20 (from PR-019 / PR-104)
agg_15m['obv_delta'] = np.where(agg_15m['close'] > agg_15m['close'].shift(1), agg_15m['volume'],
                        np.where(agg_15m['close'] < agg_15m['close'].shift(1), -agg_15m['volume'], 0.0))
agg_15m['obv_15m'] = agg_15m['obv_delta'].cumsum()
agg_15m['obv_ema20'] = agg_15m['obv_15m'].ewm(span=20, adjust=False).mean()
agg_15m['obv_below_ema'] = agg_15m['obv_15m'] < agg_15m['obv_ema20']
agg_15m['obv_slope_neg'] = agg_15m['obv_15m'] <= agg_15m['obv_15m'].shift(1)

# Price break of 15m VWAP: close < vwap_15m and close.shift(1) >= vwap_15m.shift(1) (or close < vwap_15m)
agg_15m['break_vwap_15m'] = (agg_15m['close'] < agg_15m['vwap_15m']) & (agg_15m['close'].shift(1) >= agg_15m['vwap_15m'].shift(1))

# Merge back 15m features to 1m df using bar15_idx - 1 (to ensure strictly ZERO forward looking bias!)
# The completed 15m bar at bar15_idx - 1 is known to the subsequent 1m bars!
cols_to_merge = [
    'vwas', 'vwas_bps', 'vwas_ma20', 'vwas_ratio', 
    'vwas_contracting_ma', 'vwas_expanding_ma', 
    'vwas_contracting_1bar', 'vwas_expanding_1bar',
    'vwas_ratio_thin', 'vwas_ratio_wide',
    'vwap_15m', 'break_vwap_15m',
    'obv_below_ema', 'obv_slope_neg'
]

agg_shifted = agg_15m[['bar15_idx'] + cols_to_merge].copy()
agg_shifted['bar15_idx'] = agg_shifted['bar15_idx'] + 1 # Completed bar becomes available at index+1

df = pd.merge(df, agg_shifted, on='bar15_idx', how='left')

# 3. Establish Core Strategy Baseline (from PR-025 / PR-095 / PR-104)
# 1m Volume Spike: Volume >= 1.5 * Volume_MA20
df['vol_ma20'] = df['volume'].rolling(20).mean()
df['vol_ratio'] = df['volume'] / (df['vol_ma20'] + 1e-12)

# Dual VW-MACD on 1m
# Fast EMA (12), Slow EMA (26) of volume-weighted price or close * volume
# As established in run_sprint9_fast_vw_macd.py:
typical_price = (df['high'] + df['low'] + df['close']) / 3.0
vp = typical_price * df['volume']
fast_vp = vp.ewm(span=12, adjust=False).mean()
fast_v = df['volume'].ewm(span=12, adjust=False).mean()
vwmacd_fast = fast_vp / (fast_v + 1e-12)

slow_vp = vp.ewm(span=26, adjust=False).mean()
slow_v = df['volume'].ewm(span=26, adjust=False).mean()
vwmacd_slow = slow_vp / (slow_v + 1e-12)

df['vwmacd_line'] = vwmacd_fast - slow_vp / (slow_v + 1e-12)
df['vwmacd_signal'] = df['vwmacd_line'].ewm(span=9, adjust=False).mean()
df['vwmacd_hist'] = df['vwmacd_line'] - df['vwmacd_signal']
df['vwmacd_bearish'] = (df['vwmacd_hist'] < 0) & (df['vwmacd_line'] < 0)

# CMF <= 0.05
mfv = (((df['close'] - df['low']) - (df['high'] - df['close'])) / (df['high'] - df['low'] + 1e-12)) * df['volume']
df['cmf_20'] = mfv.rolling(20).sum() / (df['volume'].rolling(20).sum() + 1e-12)
df['cmf_bearish'] = df['cmf_20'] <= 0.05

# 15m OBV < EMA20 and Slope <= 0
# df['obv_below_ema'] and df['obv_slope_neg'] are available from 15m merged features

# Base Breakdown Trigger
df['is_bearish_bar'] = df['close'] < df['open']
df['is_vol_spike'] = df['vol_ratio'] >= 1.5

# Baseline Signal:
df['signal_baseline'] = (
    df['is_bearish_bar'] & 
    df['is_vol_spike'] & 
    df['cmf_bearish'] & 
    df['vwmacd_bearish'] & 
    (df['obv_below_ema'] == True)
)

print(f"Total candidate baseline signals: {df['signal_baseline'].sum():,}")

# Backtester Engine
def run_backtest(df_signals, label="Strategy", leverage=3.0, fee_bps=5.0, slippage_bps=2.0, max_bars=180, pt_r=2.0, sl_r=1.0, be_trigger_r=1.0, be_buffer_r=0.05):
    # Execution parameters
    trades = []
    in_trade = False
    entry_bar = 0
    entry_price = 0.0
    sl_price = 0.0
    pt_price = 0.0
    be_price = 0.0
    be_active = False
    unit_risk = 0.0
    capital = 10000.0
    peak_capital = capital
    max_dd = 0.0
    equity_curve = [capital]
    
    cost_factor = (fee_bps + slippage_bps) / 10000.0 # one-way friction
    
    # Pre-extract numpy arrays for blazing speed
    highs = df['high'].values
    lows = df['low'].values
    closes = df['close'].values
    opens = df['open'].values
    signals = df_signals.values
    times = df['datetime'].values
    
    n = len(df)
    
    for i in range(200, n - max_bars):
        if not in_trade:
            if signals[i]:
                # Enter short at next bar open or current close
                entry_bar = i
                entry_price = closes[i]
                
                # 15m ATR or 20-bar 1m ATR for Stop Loss
                atr_local = np.mean(highs[i-20:i] - lows[i-20:i])
                risk = max(atr_local * 1.5, entry_price * 0.005) # at least 0.5%
                
                sl_price = entry_price + risk
                pt_price = entry_price - (risk * pt_r)
                be_price = entry_price - (risk * be_buffer_r) # short profit target buffer
                be_active = False
                unit_risk = risk
                in_trade = True
        else:
            # Check bars
            bars_held = i - entry_bar
            curr_high = highs[i]
            curr_low = lows[i]
            curr_close = closes[i]
            
            # Check BE trigger (+1.0R reached)
            if not be_active and curr_low <= (entry_price - unit_risk * be_trigger_r):
                be_active = True
                sl_price = be_price # move SL to entry - buffer (short profit)
                
            # Check SL exit (hit high)
            if curr_high >= sl_price:
                exit_price = sl_price
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - (2 * cost_factor) # round trip
                pnl = capital * net_pct * leverage
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (capital - peak_capital) / peak_capital
                max_dd = min(max_dd, dd)
                trades.append({
                    'entry_time': str(times[entry_bar]),
                    'exit_time': str(times[i]),
                    'bars': bars_held,
                    'result': 'BE_SL' if be_active else 'SL',
                    'pct_return': net_pct,
                    'pnl': pnl,
                    'capital': capital
                })
                in_trade = False
                continue
                
            # Check PT exit (hit low)
            if curr_low <= pt_price:
                exit_price = pt_price
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - (2 * cost_factor)
                pnl = capital * net_pct * leverage
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (capital - peak_capital) / peak_capital
                max_dd = min(max_dd, dd)
                trades.append({
                    'entry_time': str(times[entry_bar]),
                    'exit_time': str(times[i]),
                    'bars': bars_held,
                    'result': 'PT',
                    'pct_return': net_pct,
                    'pnl': pnl,
                    'capital': capital
                })
                in_trade = False
                continue
                
            # Time exit
            if bars_held >= max_bars:
                exit_price = curr_close
                pct_return = (entry_price - exit_price) / entry_price
                net_pct = pct_return - (2 * cost_factor)
                pnl = capital * net_pct * leverage
                capital += pnl
                peak_capital = max(peak_capital, capital)
                dd = (capital - peak_capital) / peak_capital
                max_dd = min(max_dd, dd)
                trades.append({
                    'entry_time': str(times[entry_bar]),
                    'exit_time': str(times[i]),
                    'bars': bars_held,
                    'result': 'TIME',
                    'pct_return': net_pct,
                    'pnl': pnl,
                    'capital': capital
                })
                in_trade = False
                continue

    # Stats
    n_trades = len(trades)
    if n_trades == 0:
        return {
            'label': label, 'trades': 0, 'win_rate': 0.0, 'pf': 0.0,
            'net_pnl': 0.0, 'max_dd_3x': 0.0, 'max_dd_1x': 0.0
        }
        
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]
    gross_win = sum([t['pnl'] for t in wins])
    gross_loss = abs(sum([t['pnl'] for t in losses]))
    
    pf = (gross_win / gross_loss) if gross_loss > 0 else 999.0
    win_rate = (len(wins) / n_trades) * 100.0
    net_pnl = capital - 10000.0
    
    return {
        'label': label,
        'trades': n_trades,
        'win_rate': round(win_rate, 2),
        'pf': round(pf, 3),
        'net_pnl': round(net_pnl, 2),
        'max_dd_3x': round(max_dd * 100.0, 2),
        'max_dd_1x': round((max_dd / leverage) * 100.0, 2),
        'gross_win': round(gross_win, 2),
        'gross_loss': round(gross_loss, 2)
    }

# Test Suites for VWAS:
results = {}

# 1. Baseline PR-019 / PR-095
sig_base = df['signal_baseline']
results['Baseline_PR019'] = run_backtest(sig_base, "Baseline PR-019 (15m OBV < EMA20)")

# 2. VWAS Contracting (Liquidity Thinness) vs Expanding
# A. VWAS Contracting (vwas < vwas_ma20)
sig_vwas_contracting = sig_base & (df['vwas_contracting_ma'] == True)
results['VWAS_Contracting_MA'] = run_backtest(sig_vwas_contracting, "VWAS Contracting vs MA20 (Thin Liquidity)")

# B. VWAS Expanding (vwas > vwas_ma20)
sig_vwas_expanding = sig_base & (df['vwas_expanding_ma'] == True)
results['VWAS_Expanding_MA'] = run_backtest(sig_vwas_expanding, "VWAS Expanding vs MA20 (Volatile Liquidity)")

# C. VWAS Ratio Severe Compression (< 0.8x MA20)
sig_vwas_thin = sig_base & (df['vwas_ratio_thin'] == True)
results['VWAS_Severe_Compression'] = run_backtest(sig_vwas_thin, "VWAS Ratio < 0.8x MA20 (Extreme Thinness)")

# D. VWAS Ratio Wide (> 1.2x MA20)
sig_vwas_wide = sig_base & (df['vwas_ratio_wide'] == True)
results['VWAS_Wide_Expansion'] = run_backtest(sig_vwas_wide, "VWAS Ratio > 1.2x MA20 (High Volatility Spread)")

# E. 15m VWAP Breakout specific Confluence:
# Test specifically during break of 15m VWAP (price < 15m VWAP or break_vwap_15m)
sig_vwap_break = sig_base & (df['close'] < df['vwap_15m'])
results['VWAP_15m_Below'] = run_backtest(sig_vwap_break, "Price < 15m VWAP")

# Confluence: Break of 15m VWAP + VWAS Contracting (Liquidity Thinness Cascade)
sig_vwap_contracting = sig_base & (df['close'] < df['vwap_15m']) & (df['vwas_contracting_ma'] == True)
results['VWAP_Break_VWAS_Contracting'] = run_backtest(sig_vwap_contracting, "Price < 15m VWAP + VWAS Contracting")

# Confluence: Break of 15m VWAP + VWAS Expanding (Active Spread Expansion)
sig_vwap_expanding = sig_base & (df['close'] < df['vwap_15m']) & (df['vwas_expanding_ma'] == True)
results['VWAP_Break_VWAS_Expanding'] = run_backtest(sig_vwap_expanding, "Price < 15m VWAP + VWAS Expanding")

# Confluence with PR-104 (15m OBV Slope <= 0):
sig_apex_vwas_contracting = sig_base & (df['obv_slope_neg'] == True) & (df['vwas_contracting_ma'] == True)
results['Apex_PR104_VWAS_Contracting'] = run_backtest(sig_apex_vwas_contracting, "PR-104 + VWAS Contracting")

sig_apex_vwas_expanding = sig_base & (df['obv_slope_neg'] == True) & (df['vwas_expanding_ma'] == True)
results['Apex_PR104_VWAS_Expanding'] = run_backtest(sig_apex_vwas_expanding, "PR-104 + VWAS Expanding")

# 3. Print Results Table
print("\n" + "="*80)
print(f"{'Configuration':<38} | {'Trades':<6} | {'WinRate':<7} | {'PF':<6} | {'MaxDD 3x':<9} | {'Net PnL':<10}")
print("="*80)
for k, v in results.items():
    print(f"{v['label']:<38} | {v['trades']:<6} | {v['win_rate']:<6}% | {v['pf']:<6} | {v['max_dd_3x']:<8}% | +${v['net_pnl']:<9}")
print("="*80)

# Save json
out_json = "/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAS_RESULTS.json"
with open(out_json, "w") as f:
    json.dump(results, f, indent=2)

print(f"Results successfully saved to {out_json}")
