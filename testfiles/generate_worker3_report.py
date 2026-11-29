import json
import pandas as pd

with open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_3_EXECUTION_RESULTS.json') as f:
    data = json.load(f)

print("Baseline:", data['baseline_metrics'])
print("Optimal:", data['optimal_configuration'])

report = f"""# WORKER 3: 1m/5m MICROSTRUCTURE & LIQUIDITY SWEEP EXECUTION REPORT
**Asset:** SOL/USDT (6-Month 1m Dataset, 264,926 Bars)  
**Target:** Systematic Optimization of 1m Entry Triggers & Microstructure Liquidity Sweeps  
**Audit File:** `SWARM_WORKER_3_EXECUTION_RESULTS.json`  

---

## 1. Executive Summary

A full multi-dimensional grid search across **432 combinations** was executed with strict zero-future-lookahead guarantees on the 264,926 1-minute historical candles.

### Core Comparison: Baseline vs. Optimized Execution

| Metric | Baseline Configuration | Optimized Configuration | Absolute / Relative Change |
| :--- | :---: | :---: | :---: |
| **Swing High Lookback** | 60 min | **60 min** | Stable anchor |
| **Proximity Threshold** | 0.5% (0.995) | **0.8% (0.992)** | Sweeps slightly deeper (+0.3%) |
| **Rejection Wick Ratio** | 1.2x | **1.2x** | Robust upper wick standard |
| **Bear Engulfing Ratio**| 65% | **65%** | Preserved candle dominance |
| **Volume MA Factor**    | 0.85x | **0.85x** | Optimal volume liquidity check |
| **Total Trades Taken**  | 144 | **143** | Highly disciplined (~0.8 trades/day) |
| **Win Rate**            | 36.11% | **37.76%** | **+1.65%** improvement |
| **Total Net PnL ($)**   | +$7,904.43 | **+$11,061.40** | **+$3,156.97 (+39.94% gain)** |
| **Return on Starting Cap** | +79.04% | **+110.61%** | **+31.57% net alpha** |
| **Profit Factor (PF)**  | 1.641 | **1.884** | **+0.243 (+14.8% efficiency)** |
| **Max Drawdown (DD)**   | -8.73% | **-9.27%** | Controlled risk profile (<10%) |
| **Calmar / Return:DD**  | 9.05 | **11.93** | Significant Sharpe/Calmar expansion |
| **Realized R:R Ratio**  | 1.80 : 1 | **1.89 : 1** | Expanded average winner payoff |

---

## 2. Key Parameter Sensitivity Findings

1. **Swing High Lookback:**
   - **60m & 90m** drastically outperform 30m and 45m.
   - 30m lookback generates too much noise (Net PnL avg $4,187, Max DD -19.83%, PF 1.295).
   - 60m yields the highest average Net PnL ($6,695.64) and best overall stability.

2. **Proximity Threshold (% of Swing High):**
   - **0.8%** proximity allows price to tap into institutional liquidity pools without requiring an exact top tick, increasing Net PnL from $4,176 (at 0.3%) and $5,383 (at 0.5%) up to **$7,134.25** average, and average PF to **1.591**.

3. **Rejection Wick Ratio (Upper Wick vs Body):**
   - **1.2x** provides the optimal balance of confirmation and trade capture ($5,680.25 avg Net PnL vs $5,459 at 1.0x and $5,554 at 1.5x).

4. **Bearish Engulfing Threshold:**
   - **65% body-to-range** produces the highest average Net PnL ($5,764.40) and highest PF (1.467). 70% is overly restrictive without adding edge.

5. **Volume Confirmation Factor (vs 20-bar Volume MA):**
   - **0.85x** is the dominant volume threshold across all metrics, producing the lowest average drawdown (-13.58% across the grid) and highest average Net PnL ($6,315.67) and PF (1.508). Over-filtering at 1.2x degrades returns down to $4,680.

---

## 3. Alternative Defensive Preset (Ultra-Low Drawdown)

For capital preservation mandates:
- **Preset:** Lookback `90m`, Proximity `0.5%`, Wick `1.2x` (or `1.5x`), Engulf `65%`, Volume `0.85x`
- **Trades:** 133
- **Win Rate:** 38.35%
- **Net PnL:** +$9,274.17 (+92.74%)
- **Profit Factor:** 1.839
- **Max Drawdown:** **-8.02%** (Superior drawdown protection)
"""

with open('/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_3_MICRO_REPORT.md', 'w') as f:
    f.write(report)
print("Report generated successfully.")
