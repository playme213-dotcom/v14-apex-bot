import numpy as np
import pandas as pd
import time

CSV_PATH = '/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv'
print(f"Loading {CSV_PATH}...")
df = pd.read_csv(CSV_PATH)
df['datetime'] = pd.to_datetime(df['datetime'])
print(f"Loaded {len(df)} rows.")

# Let's inspect John Carter Squeeze on 15m and 5m and 1m.
# Definition of John Carter Squeeze:
# BB(20, 2.0), Keltner Channel: EMA(20), ATR(20) mult=1.5 (standard) or mult=2.0.
# Squeeze ON: bb_upper < kc_upper and bb_lower > kc_lower (BB is completely inside KC).
# Squeeze OFF (fires): BB expands outside KC (bb_upper > kc_upper or bb_lower < kc_lower).
# Momentum Histogram: Linear Regression of (close - avg(avg(highest(20), lowest(20)), sma(close, 20)))
# Or standard Momentum / MACD histogram flip from positive to negative (for short).

print("Testing Carter squeeze calculation...")
