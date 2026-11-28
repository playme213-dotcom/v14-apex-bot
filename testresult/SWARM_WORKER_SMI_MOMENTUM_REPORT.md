# Sprint 28 Audit Report: 5m Normalized Stochastic Momentum Index (SMI 14,3,3) Audit

**Date:** 2026-11-24  
**Dataset:** `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv` (524,161 continuous 1-minute bars; SOL price expansion $60.13 to $148.74)  
**Execution Rig:** Unified zero-lookahead backtester (`/home/local-ai/v21/run_sprint28_smi.py`)  
**Results JSON:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_SMI_MOMENTUM_RESULTS.json`  

---

## 1. Executive Summary & Core Discovery

Sprint 28 investigated the **Normalized Stochastic Momentum Index (SMI 14, 3, 3)**:
$$\text{Midpoint} = \frac{\text{HH}_{14} + \text{LL}_{14}}{2}, \quad D = \text{Close} - \text{Midpoint}$$
$$\text{SMI} = 100 \times \frac{\text{EMA}_3(\text{EMA}_3(D))}{\frac{1}{2}\text{EMA}_3(\text{EMA}_3(\text{HH}_{14} - \text{LL}_{14}))}$$
which double-smooths price's distance from the center of the 14-period range rather than anchoring to the absolute high/low boundary like standard Stochastic %K.

### Core Discoveries:
1. **Double-Smoothing Lag Trap on SMI Overbought Turning:**
   - Attempting to short overbought SMI turn-downs (`SMI >= +40` or `+50` and turning down) **destroys strategy profitability**:
     - `SMI >= +40 Turning Down`: **-$6,333.84 (-63.34%) at 3.0x**, PF **0.831**, Max DD **-80.90%**!
     - `SMI >= +50 Turning Down`: **-$7,462.73 (-74.63%) at 3.0x**, PF **0.622**, Max DD **-75.53%**!
   - *Microstructure Mechanism:* Because SMI double-smooths distance from the midpoint using two cascading 3-period EMAs, by the time SMI peaks above +40/+50 and reverses, price has already been pinned near local highs for extended periods. The turn occurs too late into strong upward continuation momentum, leading to heavy losses.
2. **SMI Cross Below Signal (Dynamic Cross) Retains Moderate Positive Expectancy:**
   - Entering when **SMI crosses below its 3-period Signal Line** remains profitable:
     - **Win Rate:** **64.71%** (66 wins / 36 losses across 102 trades)
     - **Profit Factor:** **1.287** at 1.0x (**1.146** at 3.0x)
     - **Net PnL:** **+$11,185.26 (+111.85%)** at 3.0x
     - However, this is significantly inferior to Fast Stoch (9,3) (+544.78% at 3.0x, PF 1.326/1.140, 193 trades) and PPO Zero Cross (PF 2.362, +585.54%).
3. **Midline Zero Cross (`SMI Cross Below 0`):**
   - Yields a solid **65.71% Win Rate** and **1.271 Profit Factor**, with a compressed **-16.93% Max DD at 1.0x**, but starves trade frequency down to just 35 trades.

---

## 2. Quantitative Performance Matrix

| Strategy Setup | Leverage | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max DD (%) | Trades |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3) Benchmark** | 1.0x | $13,750.79 | +137.51% | 1.326 | 64.25% | -22.65% | 193 |
| Fast Stoch (9,3) Benchmark | 2.5x | $44,756.46 | +447.56% | 1.175 | 64.25% | -51.40% | 193 |
| Fast Stoch (9,3) Benchmark | 3.0x | $54,478.39 | +544.78% | 1.140 | 64.25% | -59.23% | 193 |
| Fast Stoch (9,3) Benchmark | 5.0x | $62,202.97 | +622.03% | 1.052 | 64.25% | -81.78% | 193 |
| **5m SMI $\ge +40$ Turning Down** | 1.0x | -$2,081.12 | -20.81% | 0.842 | 56.04% | -39.55% | 91 |
| 5m SMI $\ge +40$ Turning Down | 3.0x | -$6,333.84 | -63.34% | 0.831 | 56.04% | -80.90% | 91 |
| **5m SMI $\ge +50$ Turning Down** | 1.0x | -$3,268.37 | -32.68% | 0.619 | 52.31% | -35.46% | 65 |
| 5m SMI $\ge +50$ Turning Down | 3.0x | -$7,462.73 | -74.63% | 0.622 | 52.31% | -75.53% | 65 |
| **5m SMI Cross Below Signal (Dynamic)** | 1.0x | $4,733.96 | +47.34% | 1.287 | 64.71% | -23.73% | 102 |
| 5m SMI Cross Below Signal (Dynamic)** | 2.5x | $10,309.64 | +103.10% | 1.175 | 64.71% | -50.44% | 102 |
| 5m SMI Cross Below Signal (Dynamic)** | 3.0x | $11,185.26 | +111.85% | 1.146 | 64.71% | -57.38% | 102 |
| 5m SMI Cross Below Signal (Dynamic)** | 5.0x | $8,492.83 | +84.93% | 1.056 | 64.71% | -77.56% | 102 |
| **5m SMI Cross Below Midline 0** | 1.0x | $1,308.62 | +13.09% | 1.271 | 65.71% | -16.93% | 35 |
| 5m SMI Cross Below Midline 0 | 3.0x | $2,422.93 | +24.23% | 1.136 | 65.71% | -46.56% | 35 |
| **5m SMI Slope $\le 0$ (State Filter)** | 1.0x | -$785.68 | -7.86% | 0.971 | 56.91% | -46.69% | 181 |
| 5m SMI Slope $\le 0$ (State Filter)** | 3.0x | -$5,942.65 | -59.43% | 0.926 | 56.91% | -87.99% | 181 |
| **Dual: Fast Stoch & SMI Slope $\le 0$** | 1.0x | $2,412.54 | +24.13% | 1.083 | 59.09% | -38.39% | 176 |
| Dual: Fast Stoch & SMI Slope $\le 0$ | 3.0x | -$238.50 | -2.38% | 0.998 | 59.09% | -79.39% | 176 |
| **Dual: Fast Stoch & SMI $\ge +40$ Turn** | 1.0x | -$1,360.54 | -13.61% | 0.893 | 58.14% | -35.98% | 86 |
| Dual: Fast Stoch & SMI $\ge +40$ Turn | 3.0x | -$5,194.66 | -51.95% | 0.867 | 58.14% | -77.19% | 86 |

---

## 3. Comparative Architecture & Recommendation

| Indicator | Type | 1.0x Profit Factor | 1.0x Win Rate | 3.0x Net Return | Verdict |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3)** | Range Extremity | **1.326** | **64.25%** | **+544.78%** | **APPROVED BENCHMARK** |
| **PPO (12,26)** | Percentage MACD | **2.362** | **72.73%** | **+585.54%** | **APPROVED SNIPER (PR-125)** |
| **KST** | Quad-Cycle WMA | **$\infty$** | **100.00%** | **+24.10%** | **IMMORTAL SNIPER (PR-114)** |
| **SMI (14,3,3) Turn** | Midpoint Smoothed | **0.842** | **56.04%** | **-63.34%** | **REJECTED (LAG TRAP)** |
| **SMI Cross Signal** | Dynamic Signal Line | **1.287** | **64.71%** | **+111.85%** | **SUB-OPTIMAL** |

### Recommendation:
- Formally **REJECT** Stochastic Momentum Index (SMI) overbought turning logic (`SMI >= +40/+50 Turn Down`). 
- Double-smoothing of distance from midpoint induces fatal phase lag on crypto 5m bars, converting what would be clean high-ground rejections into late entries into strong bullish continuation.
- Fast Stoch (9,3) remains decisively superior for short-term cyclical turning timing.
