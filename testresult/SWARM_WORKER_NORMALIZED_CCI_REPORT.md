# Sprint 30 Audit Report: 5m Normalized Commodity Channel Index (CCI 20 / ATR 14) Exhaustion Audit

**Date:** 2026-11-24  
**Dataset:** `/home/local-ai/v21/SOL_USDT_1m_1year.csv` (524,161 continuous 1-minute bars; SOL price expansion $60.13 to $148.74)  
**Execution Rig:** Unified zero-lookahead backtester (`/home/local-ai/v21/run_sprint30_cci.py`)  
**Results JSON:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_NORMALIZED_CCI_RESULTS.json`  

---

## 1. Executive Summary & Core Discovery

Sprint 30 tested **5m Normalized Commodity Channel Index (CCI 20 / ATR 14)** exhaustion mechanics:
$$\text{Typical Price (TP)} = \frac{H + L + C}{3}, \quad \text{CCI} = \frac{\text{TP} - \text{SMA}_{20}(\text{TP})}{0.015 \times \text{MeanDeviation}_{20}}$$
comparing overbought exhaustion rollover (`CCI Cross Below +100`) against centerline penetration (`CCI Cross Below Zero Line`) and ATR-normalized displacement (`(TP - SMA) / ATR <= 1.5`).

### Key Discoveries:
1. **Premature Entry Trap on CCI Cross Below +100:**
   - Entering shorts when **CCI crosses below +100** results in net losses:
     - **Net PnL (3.0x Leverage):** **-$1,869.73 (-18.70%)**, Profit Factor **0.849**, Win Rate **58.82%** across 34 trades.
     - *Microstructure Mechanism:* +100 is still well inside bullish territory (1.5 standard deviations above the 20-bar mean). When CCI dips from +150 to +95 during an uptrend, it frequently represents a minor pause before another leg up. Shorting here repeatedly catches continuation whipsaws.
2. **Breakthrough Discovery — 5m CCI Cross Below Zero Line is an Elite Sniper:**
   - Waiting for **5m CCI to cross below 0** confirms that Typical Price has decisively broken below its 20-period moving average with confirmed downward velocity:
     - **Win Rate:** **70.67%** (53 wins / 22 losses on 75 trades)
     - **Profit Factor:** **1.870** at 1.0x (**1.833** at 3.0x, **1.725** at 5.0x)
     - **Net PnL:** **+$33,104.09 (+331.04%)** at 3.0x; **+$58,762.53 (+587.63%)** at 5.0x!
     - **Max Drawdown:** Compressed to **-16.02%** at 1.0x, **-41.97%** at 3.0x (vs -59.23% Benchmark).
3. **Overbought Turning (>100 and falling):**
   - Entering when CCI is $>100$ and already turning downward yields a positive return (**+$2,922 at 3.0x, 65.31% WR, PF 1.263/1.149**), confirming the earlier Sprint 13 finding that turning slope is viable, but centerline penetration (`Cross Below 0`) is over **11x more profitable** ($33.1k vs $2.9k).

---

## 2. Quantitative Performance Matrix

| Strategy Setup | Leverage | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max DD (%) | Trades |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3) Benchmark** | 1.0x | $13,750.79 | +137.51% | 1.326 | 64.25% | -22.65% | 193 |
| Fast Stoch (9,3) Benchmark | 3.0x | $54,478.39 | +544.78% | 1.140 | 64.25% | -59.23% | 193 |
| Fast Stoch (9,3) Benchmark | 5.0x | $62,202.97 | +622.03% | 1.052 | 64.25% | -81.78% | 193 |
| **5m CCI Cross Below +100 (Rollover Trap)** | 1.0x | -$305.21 | -3.05% | 0.931 | 58.82% | -14.29% | 34 |
| 5m CCI Cross Below +100 (Rollover Trap) | 3.0x | -$1,869.73 | -18.70% | 0.849 | 58.82% | -38.42% | 34 |
| 5m CCI Cross Below +100 (Rollover Trap) | 5.0x | -$4,100.76 | -41.01% | 0.773 | 58.82% | -57.20% | 34 |
| **5m CCI Overbought Turning (>100)** | 1.0x | $1,554.19 | +15.54% | 1.263 | 65.31% | -19.54% | 49 |
| 5m CCI Overbought Turning (>100)** | 3.0x | $2,922.02 | +29.22% | 1.149 | 65.31% | -49.17% | 49 |
| **5m CCI Cross Below Zero Line (Sniper)** | **1.0x** | **$8,195.47** | **+81.95%** | **1.870** | **70.67%** | **-16.02%** | **75** |
| **5m CCI Cross Below Zero Line (Sniper)** | **2.5x** | **$26,124.51** | **+261.25%** | **1.850** | **70.67%** | **-36.18%** | **75** |
| **5m CCI Cross Below Zero Line (Sniper)** | **3.0x** | **$33,104.09** | **+331.04%** | **1.833** | **70.67%** | **-41.97%** | **75** |
| **5m CCI Cross Below Zero Line (Sniper)** | **5.0x** | **$58,762.53** | **+587.63%** | **1.725** | **70.67%** | **-61.11%** | **75** |
| **5m Norm CCI/ATR Cross Below +1.5 ATR** | 1.0x | $385.82 | +3.86% | 1.081 | 56.25% | -19.25% | 32 |
| 5m Norm CCI/ATR Cross Below +1.5 ATR | 3.0x | -$198.54 | -1.99% | 0.987 | 56.25% | -48.60% | 32 |
| **Dual: Fast Stoch & CCI Cross Below +100** | 1.0x | -$305.21 | -3.05% | 0.931 | 58.82% | -14.29% | 34 |
| Dual: Fast Stoch & CCI Cross Below +100 | 3.0x | -$1,869.73 | -18.70% | 0.849 | 58.82% | -38.42% | 34 |
| **Dual: Fast Stoch & CCI Overbought Turning**| 1.0x | $1,522.45 | +15.22% | 1.248 | 64.58% | -16.63% | 48 |
| Dual: Fast Stoch & CCI Overbought Turning | 3.0x | $2,816.10 | +28.16% | 1.128 | 64.58% | -43.21% | 48 |

---

## 3. Top Tier Oscillator Sniper Ranking (1-Year continuous SOL/USDT)

| Sniper Model | Trigger Mechanism | Win Rate | Profit Factor (1x) | Net PnL (3.0x) | 1x Max DD | Annual Trades |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **5m KST (PR-114)** | Cross Below Zero | **100.00%** | **$\infty$** | +$2,409.97 | **0.00%** | 8 |
| **5m TSI (PR-142)** | Cross Signal WHILE TSI $\le 0$ | **82.14%** | **3.102** | +$18,308.71 | **-6.88%** | 28 |
| **5m Fisher (PR-098)** | $\ge +1.5$ Overbought Turn | **75.00%** | **2.255** | +$9,306.40 | **-6.88%** | 20 |
| **5m PPO (PR-125)** | Cross Below Zero Line | **72.73%** | **2.362** | **+$58,553.66** | **-10.14%** | 55 |
| **5m CCI (PR-Candidate)**| Cross Below Zero Line | **70.67%** | **1.870** | **+$33,104.09** | **-16.02%** | **75** |
| **5m CCI +100 Rollover**| Cross Below +100 | 58.82% | 0.931 | -$1,869.73 | -14.29% | 34 |

### Conclusion & Master Recommendation:
- Formally **REJECT** CCI crossing below +100 as an entry trigger (enters too high in bullish structure, causing -$1.8k loss).
- Formally **APPROVE 5m CCI Cross Below Zero Line** as a high-frequency, high-profit sniper: **70.67% Win Rate**, **+$33,104.09 Net PnL at 3.0x**, capturing 75 trades across the year.
