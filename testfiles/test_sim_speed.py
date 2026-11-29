import time
import pandas as pd
import numpy as np

# Let's inspect what takes time in autonomous_master_loop_daemon.py
from autonomous_master_loop_daemon import MasterSwarmDaemon

d = MasterSwarmDaemon()
d.prepare_data()

t0 = time.time()
params = {
    'use_vwap_filter': True,
    'use_stoch_5m': False,
    'use_macd_5m': False,
    'require_15m_bb_filter': False,
    'h1_adx_min': 22,
    'proximity_factor': 0.992,
    'rejection_wick_ratio': 1.2,
    'engulfing_ratio': 0.65,
    'tp1_r': 2.0,
    'tp2_r': 3.5,
    'leverage': 3.0,
    'risk_per_trade': 0.035
}
res = d.run_simulation(params)
t1 = time.time()
print(f"One simulation took: {t1 - t0:.3f}s. Result: {res}")
