import json
import numpy as np
import pandas as pd
import time

def run_monte_carlo_drawdown_simulation():
    t0 = time.time()
    print("[MONTE CARLO] Loading Apex v3.2 model trade logs from Sprint 3...")
    
    # Load trades from SWARM_WORKER_EXIT_SPRINT3_RESULTS.json
    with open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT3_RESULTS.json') as f:
        data = json.load(f)
    
    # Extract trades for 1x, 3x, and 5x models
    # If the JSON holds trade records or metrics, let's verify format
    print("Keys in Exit Sprint 3 JSON:", list(data.keys()) if isinstance(data, dict) else len(data))

if __name__ == '__main__':
    run_monte_carlo_drawdown_simulation()
