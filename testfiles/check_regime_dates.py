import pandas as pd
import json

with open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MACRO_1YEAR_RESULTS.json') as f:
    res = json.load(f)

# Re-run simulation trade extraction to inspect dates
from evaluate_1year_macro_regimes import *
# Let's inspect trades
df = pd.read_csv('/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv')
df['datetime'] = pd.to_datetime(df['datetime'])
df['dt_1d'] = df['datetime'].dt.floor('1D')
d1 = df.groupby('dt_1d').agg({'open':'first','high':'max','low':'min','close':'last'})
d1['ema50'] = d1['close'].ewm(span=50, adjust=False).mean()

# Check when August-October 2026 occurred
aug_oct = d1.loc['2026-08-01':'2026-10-15']
print("Aug-Oct 2026 Close vs EMA50:")
print(f"Total days: {len(aug_oct)}, Days close > ema50: {(aug_oct['close'] > aug_oct['ema50']).sum()}")

