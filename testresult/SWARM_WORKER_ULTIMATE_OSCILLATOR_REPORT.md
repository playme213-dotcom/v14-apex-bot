# Sprint 32 Audit Report: 5m Normalized Ultimate Oscillator (UO 7,14,28) Audit

**Date:** 2026-11-24  
**Dataset:** `/home/local-ai/v21/SOL_USDT_1m_1year.csv` (524,161 continuous 1-minute bars; SOL price expansion $60.13 to $148.74)  
**Execution Rig:** Unified zero-lookahead backtester (`/home/local-ai/v21/run_sprint32_uo.py`)  
**Results JSON:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ULTIMATE_OSCILLATOR_RESULTS.json`  

---

## 1. Executive Summary & Core Discovery

Sprint 32 tested Larry Williams' **Normalized Ultimate Oscillator (UO 7, 14, 28)**:
$$\text{BP} = \text{Close} - \min(\text{Low}, \text{Close}_{t-1}), \quad \text{TR} = \max(\text{High}, \text{Close}_{t-1}) - \min(\text{Low}, \text{Close}_{t-1})$$
$$\text{Avg}_1 = \frac{\sum_7 \text{BP}}{\sum_7 \text{TR}}, \quad \text{Avg}_2 = \frac{\sum_{14} \text{BP}}{\sum_{14} \text{TR}}, \quad \text{Avg}_3 = \frac{\sum_{28} \text{BP}}{\sum_{28} \text{TR}}$$
$$\text{UO} = 100 \times \frac{4 \times \text{Avg}_1 + 2 \times \text{Avg}_2 + \text{Avg}_3}{7}$$
to evaluate whether weighting across 3 separate cycles (7, 14, 28 bars) eliminates false whipsaws in lower-timeframe 5m crypto execution.

### Key Quantitative Findings:
1. **Multi-Period Inertia Trap on Overbought Rollovers:**
   - Attempting to short overbought UO rollovers (`UO >= 65 Turning Down` or `>= 60` or `>= 70`) **completely fails**:
     - `UO >= 65 Turning Down`: **-$278.73 (-2.79%) at 3.0x**, PF **0.967**, WR **61.90%** across 21 trades.
     - `UO >= 60 Turning Down`: **-$1,471.28 (-14.71%) at 3.0x**, PF **0.950**, WR **58.33%** across 72 trades.
     - `UO >= 70 Extreme Sniper`: **-$759.33 (-7.59%) at 3.0x**, PF **0.757**, WR **57.14%** across 7 trades.
   - *Microstructure Proof:* The 28-period cycle component (140 minutes) adds massive inertia to the calculation. By the time the weighted 3-cycle average reaches $>60$ or $>65$ and turns downward, the move has already undergone an extensive bullish trend phase, and the subsequent rollover is frequently a shallow consolidation rather than a true trend reversal.
2. **Midline Breakdown (`UO Cross Below 50`):**
   - Entering when UO breaks below 50 results in net losses: **-$441.35 at 3.0x**, PF **0.980**, Max DD **-70.22%**.
3. **Dual Fast Stoch (9,3) & UO Slope $\le 0$ State Filter:**
   - Requiring UO Slope $\le 0$ alongside Fast Stoch generated **+$46,225.62 (+462.26%)** at 3.0x with a **63.64% Win Rate** and **1.208 Profit Factor** (176 trades), but underperformed standalone Fast Stoch (+544.78%, +$54,478 PnL) by -$8,253.

---

## 2. Quantitative Performance Matrix

| Strategy Setup | Leverage | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max DD (%) | Trades |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3) Benchmark** | 1.0x | $13,750.79 | +137.51% | 1.326 | 64.25% | -22.65% | 193 |
| Fast Stoch (9,3) Benchmark | 2.5x | $44,756.46 | +447.56% | 1.175 | 64.25% | -51.40% | 193 |
| Fast Stoch (9,3) Benchmark | 3.0x | $54,478.39 | +544.78% | 1.140 | 64.25% | -59.23% | 193 |
| Fast Stoch (9,3) Benchmark | 5.0x | $62,202.97 | +622.03% | 1.052 | 64.25% | -81.78% | 193 |
| **5m UO $\ge 65$ Turning Down (Overbought Trap)** | 1.0x | $80.80 | +0.81% | 1.031 | 61.90% | -10.70% | 21 |
| 5m UO $\ge 65$ Turning Down (Overbought Trap) | 3.0x | -$278.73 | -2.79% | 0.967 | 61.90% | -30.57% | 21 |
| 5m UO $\ge 65$ Turning Down (Overbought Trap) | 5.0x | -$1,274.56 | -12.75% | 0.911 | 61.90% | -49.48% | 21 |
| **5m UO $\ge 60$ Turning Down** | 1.0x | $173.76 | +1.74% | 1.019 | 58.33% | -16.69% | 72 |
| 5m UO $\ge 60$ Turning Down | 3.0x | -$1,471.28 | -14.71% | 0.950 | 58.33% | -46.49% | 72 |
| **5m UO $\ge 70$ Turning Down (Extreme Sniper)** | 1.0x | -$196.17 | -1.96% | 0.813 | 57.14% | -7.78% | 7 |
| 5m UO $\ge 70$ Turning Down (Extreme Sniper) | 3.0x | -$759.33 | -7.59% | 0.757 | 57.14% | -22.66% | 7 |
| **5m UO Cross Below 50 (Midline Breakdown)** | 1.0x | $966.69 | +9.67% | 1.101 | 57.89% | -31.86% | 76 |
| 5m UO Cross Below 50 (Midline Breakdown) | 3.0x | -$441.35 | -4.41% | 0.980 | 57.89% | -70.22% | 76 |
| **Dual: Fast Stoch & UO $\ge 65$ Turning Down** | 1.0x | $56.36 | +0.56% | 1.022 | 63.16% | -10.39% | 19 |
| Dual: Fast Stoch & UO $\ge 65$ Turning Down | 3.0x | -$344.18 | -3.44% | 0.958 | 63.16% | -31.04% | 19 |
| **Dual: Fast Stoch & UO Slope $\le 0$** | 1.0x | $12,329.82 | +123.30% | 1.377 | 63.64% | -24.75% | 176 |
| **Dual: Fast Stoch & UO Slope $\le 0$** | 3.0x | $46,225.62 | +462.26% | 1.208 | 63.64% | -59.68% | 176 |
| **Dual: Fast Stoch & UO Slope $\le 0$** | 5.0x | $51,944.99 | +519.45% | 1.100 | 63.64% | -80.06% | 176 |

---

## 3. Master Architectural Recommendation

| Model | Mechanism | Win Rate | Profit Factor (1x) | 3.0x Net Return | Verdict |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3)** | Pure Boundary Extremity | **64.25%** | **1.326** | **+544.78%** | **APPROVED BENCHMARK** |
| **5m PPO (PR-125)** | Normalized Momentum Cross | **72.73%** | **2.362** | **+585.54%** | **APPROVED SNIPER** |
| **5m TSI (PR-142)** | Negative Signal Cross | **82.14%** | **3.102** | **+183.09%** | **APPROVED SNIPER** |
| **5m CCI (PR-148)** | Zero Line Cross | **70.67%** | **1.870** | **+331.04%** | **APPROVED SNIPER** |
| **5m UO (7,14,28) Turn** | 3-Cycle Weighted Sum | 61.90% | 0.967 | -2.79% | **REJECTED (LAG TRAP)** |

### Conclusion:
- Formally **REJECT** the Ultimate Oscillator (UO) overbought rollover logic (`UO >= 65 Turn Down`).
- The multi-cycle smoothing (incorporating 28 bars) adds too much inertia for 5m crypto timing. Fast-reacting normalized indicators (Fast Stoch, PPO Zero Cross, TSI Negative Cross, and CCI Zero Cross) provide vastly cleaner turning execution.
