import os
import json
import pandas as pd

results_dir = '/home/local-ai/v21/STRATEGY_RESULTS'

# Read reports from all specialists
vwap_res = json.load(open(f'{results_dir}/SWARM_WORKER_VWAP_BB_RESULTS.json')) if os.path.exists(f'{results_dir}/SWARM_WORKER_VWAP_BB_RESULTS.json') else {}
exit_res = json.load(open(f'{results_dir}/SWARM_WORKER_EXIT_RESULTS.json')) if os.path.exists(f'{results_dir}/SWARM_WORKER_EXIT_RESULTS.json') else {}
lev_res = json.load(open(f'{results_dir}/SWARM_WORKER_LEVERAGE_STRESS_RESULTS.json')) if os.path.exists(f'{results_dir}/SWARM_WORKER_LEVERAGE_STRESS_RESULTS.json') else {}

print("=== SWARM PULL REQUEST SYNTHESIS ===")
print("1. vwap-specialist: Best config ->", vwap_res.get('best_configuration'))
print("2. exit-specialist: Best config ->", exit_res.get('optimal_configuration'))
print("3. leverage-specialist: 3x Net ->", lev_res.get('leverage_tiers', {}).get('3.0x', {}).get('net_pnl'))
