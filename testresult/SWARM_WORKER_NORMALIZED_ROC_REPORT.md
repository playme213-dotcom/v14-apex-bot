# Sprint 27 Audit Report: 5m Normalized Rate of Change (ROC 14 / ATR 14) Audit

**Date:** 2026-11-24  
**Dataset:** `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv` (524,161 continuous 1-minute bars; SOL price expansion $60.13 to $148.74)  
**Execution Rig:** Unified zero-lookahead backtester (`/home/local-ai/v21/run_sprint27_norm_roc.py`)  
**Results JSON:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_NORMALIZED_ROC_RESULTS.json`  

---

## 1. Executive Summary & Core Findings

Sprint 27 investigated **5m Normalized Rate of Change (Norm ROC)**:
$$\text{Norm ROC}_{14} = \frac{\text{Close}_t - \text{Close}_{t-14}}{\text{ATR}_{14}(5\text{m})}$$
which expresses 14-period displacement in terms of average true range units (standard volatility units per 14-bar interval).

### Core Discoveries:
1. **Dynamic Crossing Trigger Fails as Standalone Sniper:**
   - Crossing below -1.5 ATRs (`Norm ROC Cross Below -1.5`) produced net negative results (**-$1,663.79 at 3.0x, PF 0.886, WR 55.88%**).
   - *Microstructure Explanation:* When price rapidly moves -1.5 ATRs within 14 bars (70 minutes), the downward impulse on 5m is already over-extended. Crossing below -1.5 ATRs triggers entry directly into mean-reverting relief bounces.
2. **Normalized Velocity as an Elite Regime Shield (Dual Confluence):**
   - While crossing triggers suffered from chasing momentum, **filtering Fast Stoch (9,3) by `Norm ROC <= -1.5`** formed a robust volatility shield:
     - **Profit Factor:** **1.625** at 1.0x (**1.446** at 3.0x, **1.300** at 5.0x) vs Benchmark PF 1.326/1.140
     - **Max Drawdown:** Compressed from **-22.65% down to -13.97%** at 1.0x, and from **-59.23% down to -37.73%** at 3.0x!
     - **Win Rate:** **63.49%** (40 wins / 23 losses across 63 trades)
     - **Net PnL:** **+$17,552.36** at 3.0x; **+$26,543.65** at 5.0x.
3. **Extreme Velocity Filter (`Norm ROC <= -2.0`):**
   - Requiring downward velocity $\le -2.0$ ATRs compressed 1.0x Max DD to just **-12.17%** (and **-35.29%** at 3.0x), but starved trade frequency down to 54 trades.

---

## 2. Quantitative Performance Matrix

| Strategy Setup | Leverage | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max DD (%) | Trades |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3) Benchmark** | 1.0x | $13,750.79 | +137.51% | 1.326 | 64.25% | -22.65% | 193 |
| Fast Stoch (9,3) Benchmark | 2.5x | $44,756.46 | +447.56% | 1.175 | 64.25% | -51.40% | 193 |
| Fast Stoch (9,3) Benchmark | 3.0x | $54,478.39 | +544.78% | 1.140 | 64.25% | -59.23% | 193 |
| Fast Stoch (9,3) Benchmark | 5.0x | $62,202.97 | +622.03% | 1.052 | 64.25% | -81.78% | 193 |
| **5m Norm ROC $\le -1.5$ (State Filter)** | 1.0x | $4,227.29 | +42.27% | 1.393 | 60.27% | -14.44% | 73 |
| 5m Norm ROC $\le -1.5$ (State Filter) | 3.0x | $11,698.39 | +116.98% | 1.227 | 60.27% | -42.08% | 73 |
| **5m Norm ROC Cross Below -1.5 (Sniper)** | 1.0x | -$211.08 | -2.11% | 0.956 | 55.88% | -24.67% | 34 |
| 5m Norm ROC Cross Below -1.5 (Sniper) | 3.0x | -$1,663.79 | -16.64% | 0.886 | 55.88% | -58.61% | 34 |
| **5m Norm ROC $\le -1.0$ (Mild Filter)** | 1.0x | $3,929.68 | +39.30% | 1.279 | 59.78% | -20.92% | 92 |
| 5m Norm ROC $\le -1.0$ (Mild Filter) | 3.0x | $8,671.51 | +86.72% | 1.149 | 59.78% | -56.27% | 92 |
| **5m Norm ROC $\le -2.0$ (Extreme Filter)** | 1.0x | $2,433.41 | +24.33% | 1.342 | 59.26% | -12.17% | 54 |
| 5m Norm ROC $\le -2.0$ (Extreme Filter) | 3.0x | $5,669.20 | +56.69% | 1.215 | 59.26% | -35.29% | 54 |
| **Dual: Fast Stoch & Norm ROC $\le -1.5$** | **1.0x** | **$5,286.08** | **+52.86%** | **1.625** | **63.49%** | **-13.97%** | **63** |
| **Dual: Fast Stoch & Norm ROC $\le -1.5$** | **2.5x** | **$14,508.64** | **+145.09%** | **1.487** | **63.49%** | **-32.29%** | **63** |
| **Dual: Fast Stoch & Norm ROC $\le -1.5$** | **3.0x** | **$17,552.36** | **+175.52%** | **1.446** | **63.49%** | **-37.73%** | **63** |
| **Dual: Fast Stoch & Norm ROC $\le -1.5$** | **5.0x** | **$26,543.65** | **+265.44%** | **1.300** | **63.49%** | **-56.39%** | **63** |
| **Dual: Fast Stoch & Norm ROC $\le 0.0$** | 1.0x | $8,915.43 | +89.15% | 1.308 | 62.41% | -25.09% | 141 |
| **Dual: Fast Stoch & Norm ROC $\le 0.0$** | 3.0x | $26,487.71 | +264.88% | 1.138 | 62.41% | -61.65% | 141 |

---

## 3. Comparison: Volatility-Normalized Velocity vs Fixed Oscillators

| Indicator Mechanism | Entry Logic | Profit Factor (1x) | Win Rate | 3.0x Max DD | 3.0x Net Return |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **5m PPO (PR-125)** | Cross Below Zero | **2.362** | **72.73%** | **-28.31%** | **+585.54%** |
| **5m KST (PR-114)** | Cross Below Zero | **$\infty$** | **100.00%** | **0.00%** | **+24.10%** |
| **5m Fisher (PR-098)** | $\ge +1.5$ Turn Down | **2.255** | **75.00%** | **-20.12%** | **+93.06%** |
| **Norm ROC $\le -1.5$ + Stoch** | Regime Filter | **1.625** | **63.49%** | **-37.73%** | **+175.52%** |
| **Raw Norm ROC Cross** | Cross Below -1.5 | 0.956 | 55.88% | -58.61% | -16.64% |

### Key Insight:
- Normalized ROC acts as a **displacement velocity metric**, not a cycle turning point. 
- Using dynamic threshold crossings on pure velocity triggers entries at the **bottom of localized exhaustion bars**, leading to whipsaws.
- However, when used as a **conditioning state** (`Norm ROC <= -1.5`), it ensures that Fast Stochastic pullbacks only execute when the broader 70-minute market is actively dislocating downward, driving Profit Factor up to **1.625** and compressing Max DD by **36.3%**.
