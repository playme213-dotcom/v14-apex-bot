import time
import pandas as pd
import numpy as np

# Profile the bottleneck in run_simulation
from autonomous_master_loop_daemon import MasterSwarmDaemon
import bisect

d = MasterSwarmDaemon()
d.prepare_data()

df = d.df
d1_dict = d.d1_dict
h4_dict = d.h4_dict
h1_dict = d.h1_dict
m15_dict = d.m15_dict
m5_dict = d.m5_dict

d1_keys = sorted(d1_dict.keys())
h4_keys = sorted(h4_dict.keys())
h1_keys = sorted(h1_dict.keys())
m15_keys = sorted(m15_dict.keys())
m5_keys = sorted(m5_dict.keys())

n_bars = len(df)
dt_1d_arr = df['datetime'].dt.floor('D').values
dt_4h_arr = df['datetime'].dt.floor('4h').values
dt_1h_arr = df['datetime'].dt.floor('1h').values

t0 = time.time()
# Test mapping each bar to its 1D, 4H, 1H, 15m, 5m values upfront
# In df, we can simply map or merge!
print("Mapping HTF columns directly onto df...")
# Since df has datetime, we can map precomputed arrays directly!
t1 = time.time()
print(f"Elapsed: {t1 - t0:.3f}s")
