# SWARM WORKER MACRO REPORT: SPRINT 34 DAILY VOLUME-WEIGHTED MACD (VW-MACD) AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_vw_macd.py`](file:///home/local-ai/v21/evaluate_daily_vw_macd.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_VW_MACD_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_VW_MACD_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 34, `@coordinator` assigned `@macro-specialist-1` to evaluate the **Daily Volume-Weighted MACD (VW-MACD 12,26,9 daily histogram <= 0)**:
- **Formula:** Fast EMA(Close * Vol) / EMA(Vol) minus Slow EMA(Close * Vol) / EMA(Vol), smoothed by 9-period EMA signal line.
- **Directive:** Test whether Daily VW-MACD Histogram <= 0 provides cleaner macro regime isolation than standard MACD across 524,161 1m bars.

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Base EMA20 (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **Daily VW-MACD Hist <= 0 (Directive)** | **205** | **68.78%** | **1.574** | **+159.80%** | **$25,979.80** | **-31.23%** | **5.12** |
| Daily VW-MACD Hist > 0 ("Disallowed" Zone) | 48 | 70.83% | 2.048 | +60.70% | $16,069.97 | -16.32% | 3.72 |
| Daily VW-MACD Hist Slope <= 0 | 169 | 69.23% | 1.484 | +134.59% | $23,458.95 | -24.40% | 5.51 |
| Daily VW-MACD Line <= 0 | 183 | 68.31% | 1.685 | +170.63% | $27,062.63 | -34.60% | 4.93 |
| Daily Unweighted MACD Hist <= 0 | 208 | 68.75% | 1.609 | +163.87% | $26,386.71 | -37.38% | 4.38 |
| Confluence: VW Hist <= 0 + HV < 80% | 191 | 71.20% | 1.725 | +209.74% | $30,974.11 | -25.47% | 8.23 |
| Confluence: VW Slope <= 0 + HV < 80% | 159 | 71.70% | 1.621 | +199.46% | $29,946.04 | -22.50% | 8.86 |

---

## 3. Definitive Negative-Test Proof & Market Mechanics

1. **Daily VW-MACD Histogram <= 0 Slashes Return by -52% & Blows Out Drawdown:**
   - Requiring Daily VW-MACD Hist <= 0 drops Net Return from +332.64% down to **+159.80%** (a **-$17,284 profit erasure**) and inflates Max Drawdown from -24.32% up to **-31.23%** (Calmar collapses from 13.68 to 5.12).
2. **The Disallowed Zone (Hist > 0) Achieves Higher Quality (PF 2.048, Max DD -16.32%):**
   - Trades initiated when Daily VW-MACD Hist > 0 achieved a **70.83% Win Rate**, a **Profit Factor of 2.048**, and a low Max Drawdown of **-16.32%**.
   - Cause: In a confirmed downtrend (`Close <= Daily EMA20`), when Daily VW-MACD Hist flips positive, it signals an institutional high-volume relief bounce into descending resistance. Shorting at the top of these relief bounces (timed via 15m Keltner and 5m Stoch) delivers elite risk-to-reward entries.
   - Forcing Hist <= 0 delays entries until the daily momentum has already expanded downwards, forcing entries at cascade exhaustion and taking full hits from subsequent mean-reverting relief wicks.
3. **Volume-Weighted vs Unweighted Comparison:**
   - Daily VW-MACD Hist <= 0 does slightly outperform Unweighted Daily MACD Hist <= 0 in drawdown containment (-31.23% vs -37.38%), but both filters are mathematically inferior to standalone Daily EMA20.

---

## 4. Master Blueprint Recommendations

- **Formally REJECT Daily VW-MACD Histogram <= 0 Gating:** Gating by Daily VW-MACD Hist <= 0 introduces severe multi-day entry lag, erases -$17.2k in profit, and inflates drawdown to -31.23%.
- **Retain PR-068 Close-to-Close Daily HV < 80%:** Keep Close-to-Close HV < 80% as the permanent compounding crown (+451.66% Return, Calmar 20.07 across 226 trades).
