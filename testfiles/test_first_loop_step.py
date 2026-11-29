import sys
sys.path.append('/home/local-ai/v21')
from autonomous_master_loop_daemon import MasterSwarmDaemon
import time
import itertools
import numpy as np

d = MasterSwarmDaemon()
d.prepare_data()

grid_spaces = [
    {
        'name': 'Cycle A: 1-Year Multi-Oscillator & VW-MACD Confluence',
        'space': {
            'use_rolling_vwap': [True, False],
            'use_15m_pctb': [True, False],
            'use_15m_cmf': [True, False],
            'use_15m_obv': [True, False],
            'use_5m_stoch': [True, False],
            'use_vw_macd': [True, False],
            'daily_rvol_min': [0.0, 0.70],
            'proximity_factor': [0.990, 0.992],
            'leverage': [3.0],
            'risk_per_trade': [0.035]
        }
    }
]

cycle = grid_spaces[0]
keys, values = zip(*cycle['space'].items())
permutations = [dict(zip(keys, v)) for v in itertools.product(*values)]
print("Total permutations:", len(permutations))
print("Running permutation 1...")
p1 = permutations[0]
res = d.run_simulation(p1)
print("Permutation 1 result:", res)
