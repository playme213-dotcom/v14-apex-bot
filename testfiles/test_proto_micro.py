import time
import numpy as np
import pandas as pd

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
t0 = time.time()
print("[LOAD] Reading CSV...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'], utc=True)
df = df.sort_values('datetime').reset_index(drop=True)
print(f"[LOAD] Done {len(df):,} rows in {time.time()-t0:.2f}s")

# Basic arrays
highs = df['high'].values
lows = df['low'].values
closes = df['close'].values
opens = df['open'].values
volumes = df['volume'].values
quote_volumes = df['quote_volume'].values
trades_counts = df['trades_count'].values
n = len(df)

# Intrabar VWAP
intra_vwaps = np.where(volumes > 0, quote_volumes / (volumes + 1e-9), closes)
candle_ranges = np.maximum(highs - lows, 1e-4)
vwap_pos = np.clip((intra_vwaps - lows) / candle_ranges, 0.0, 1.0)
upper_wicks = np.clip((highs - np.maximum(opens, closes)) / candle_ranges, 0.0, 1.0)

# ATR 14 on 1m
tr = np.maximum(highs[1:] - lows[1:], np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])))
tr = np.insert(tr, 0, highs[0] - lows[0])
atr_series = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().values

# Volume MA 20
vol_ma20 = pd.Series(volumes).rolling(20, min_periods=1).mean().values
vol_ratio = volumes / (vol_ma20 + 1e-9)

# 24h rolling VWAP
tp = (highs + lows + closes) / 3.0
rolling_tp_vol = pd.Series(tp * volumes).rolling(1440, min_periods=60).sum().values
rolling_vol = pd.Series(volumes).rolling(1440, min_periods=60).sum().values
vwap_24h = np.where(rolling_vol > 0, rolling_tp_vol / (rolling_vol + 1e-9), closes)

print(f"[INDICATORS] Computed in {time.time()-t0:.2f}s")

# Let's test Strategy 1: Taker Buy Volume Climax + Bid Book Depletion
# Condition:
# Bar t: Climax
# - vol_ratio >= 2.5
# - vwap_pos >= 0.55 (taker buy aggressive at high)
# - upper_wick >= 0.35 or closes[t] < opens[t]
# - closes[t] <= vwap_24h[t] * 1.01 (bearish/neutral macro)
# Bar t+1 or t+2: Break below climax low
signals_s1 = np.zeros(n, dtype=bool)
for t in range(20, n - 3):
    if vol_ratio[t] >= 2.2 and vwap_pos[t] >= 0.55 and (upper_wicks[t] >= 0.35 or closes[t] < opens[t]):
        if closes[t] <= vwap_24h[t] * 1.01:
            climax_low = lows[t]
            # check next 1 or 2 bars
            if lows[t+1] < climax_low:
                signals_s1[t+1] = True
            elif lows[t+2] < climax_low:
                signals_s1[t+2] = True

print(f"[STRAT 1] Found {np.sum(signals_s1):,} raw signals")
