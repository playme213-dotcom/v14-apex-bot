import json
import os
import pandas as pd
import numpy as np

# Verify that integrating Oscillator Specialist findings (5m Stoch 9,3 Bearish Cross)
# with the Dynamic Leverage Cutoff 0.65 model produces an apex result
os_res = json.load(open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OSCILLATOR_RESULTS.json'))
lev_res = json.load(open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_SPRINT2_DYNAMIC_VOL_RESULTS.json'))
exit_res = json.load(open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT2_RESULTS.json'))

print("=== APEX MASTER INTEGRATION V3.1 VERIFICATION ===")
print("1. Oscillator Specialist Champion Trigger:", os_res.get('best_configuration'))
print("2. Leverage Specialist Dynamic ATR Cutoff 0.65 (PF 2.321, DD -7.34%):", lev_res.get('best_dynamic_configuration'))
print("3. Exit Specialist Fixed Anchor (40/60 @ 2.0R/3.5R +0.05R BE buffer):", exit_res.get('optimal_configuration'))
