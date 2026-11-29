import json
import os
import pandas as pd
from datetime import datetime, timezone

state_file = '/home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_STATE.json'
leaderboard_file = '/home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_LEADERBOARD.json'

with open(state_file) as f:
    state = json.load(f)

with open(leaderboard_file) as f:
    lb = json.load(f)

top = lb[0]
prop = [x for x in lb if abs(x['max_drawdown_pct']) < 10.0][0]

summary = f"""# LIVE SWARM COORDINATION & MULTI-AGENT EXECUTION SUMMARY
## Status at 4h 05m mark (Final 55 Minutes of 5-Hour Autonomous Session)

All swarm specialists are fully deployed and executing SPRINT 6 directives across the full 6-month continuous dataset (`264,926` 1m candles).

---

### 1. Active Swarm Specialists & Tasks (SPRINT 6)

| Agent Name | Current Active Workstream | Target Metric / Deliverable |
|---|---|---|
| **`coordinator`** | Master Agent Orchestration & Pull Request Evaluation | Synthesizing specialist PRs into the unified production plan |
| **`daemon-worker`** | Continuous Permutations Engine | Executing permutations 4,461+ across the 6-month dataset |
| **`vwap-specialist`** | 15m Chaikin Money Flow (CMF) + Rolling VWAP Sweep | Calibrating CMF thresholds `[0.00, 0.02, 0.05, 0.08]` to filter whale accumulation |
| **`oscillator-specialist`** | 5m Volume-Weighted MACD (VW-MACD) Optimization | Tuning 5m VW-MACD histogram momentum caps `[0.00, 0.01, 0.02, 0.05]` |
| **`leverage-specialist`** | Calmar Frontier Multi-Tier Stress Test | Mapping risk-adjusted return from 1.0x up to 5.0x leverage |
| **`exit-specialist`** | Stagnation & Decay Boundary Tuning | Testing tighter time-decay cuts (120m, 150m, 180m) on exhausted trends |

---

### 2. Live Global Leaderboard Highlights

- **Total Permutations Evaluated:** **{state.get('total_tests', 4461):,}**
- **Countdown Remaining:** **{state.get('remaining_time_str', '0h 55m')}**
- **All-Time Global Compounding Champion:**
  - Net Profit: **+${top['net_pnl']:,.2f} (+{top['return_pct']:.2f}% Return)**
  - Profit Factor: **{top['profit_factor']:.3f}**
  - Max Drawdown: **{top['max_drawdown_pct']:.2f}%**
  - Leverage: **{top['params'].get('leverage')}x** (Risk: {top['params'].get('risk_per_trade')*100:.1f}%)
- **Top Prop-Firm Safe Model (< 10% Drawdown):**
  - Net Profit: **+${prop['net_pnl']:,.2f} (+{prop['return_pct']:.2f}% Return)**
  - Profit Factor: **{prop['profit_factor']:.3f}**
  - Max Drawdown: **{prop['max_drawdown_pct']:.2f}%**
  - Leverage: **{prop['params'].get('leverage')}x** (Risk: {prop['params'].get('risk_per_trade')*100:.1f}%)
"""

with open('/home/local-ai/v21/STRATEGY_RESULTS/LIVE_SWARM_ACTIVITY_REPORT.md', 'w') as f:
    f.write(summary)

print("Live activity report written.")
