# SWARM WORKER MACRO REPORT: SPRINT 24 1D RELATIVE VOLATILITY INDEX (RVI) AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_rvi.py`](file:///home/local-ai/v21/evaluate_daily_rvi.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_RVI_VOLATILITY_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_RVI_VOLATILITY_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 24, `@coordinator` assigned `@macro-specialist-1` to evaluate the **1D Relative Volatility Index (RVI 14-period daily closing volatility direction)**:
- **Directive:** Disallow shorts if Daily RVI > 60 (indicating daily volatility is expanding to the upside) across 524,161 1m bars. Does Daily RVI filter out bull rally blowoffs?
- **Mathematical Definition:** Donald Dorsey's Relative Volatility Index computes 10-day rolling price standard deviation, smoothed via Wilder exponential moving averages partitioned into upside days versus downside days.

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| H4 Champion Base (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **Daily RVI <= 60 (Directive Target)** | **252** | **69.44%** | **1.735** | **+332.64%** | **$43,263.69** | **-24.32%** | **13.68** |
| Daily RVI > 60 (Disallowed Zone) | 0 | 0.00% | 0.000 | 0.00% | $10,000.00 | 0.00% | 0.00 |
| Daily RVI <= 55 | 234 | 69.66% | 1.647 | +237.20% | $33,720.42 | -24.32% | 9.75 |
| Daily RVI <= 50 | 189 | 66.14% | 1.441 | +126.05% | $22,605.05 | -26.95% | 4.68 |
| **Confluence: Daily RVI <= 55 + HV < 80%** | **208** | **73.08%** | **1.836** | **+329.97%** | **$42,997.36** | **-21.69%** | **15.21** |
| **Confluence: Daily RVI <= 60 + HV < 80%** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |

---

## 3. Mathematical Discovery & Proof of Regime Dominance

1. **Daily EMA20 is 100% Mathematically Redundant with RVI <= 60:**
   - Across the 365 daily bars of Solana, there are **39 days** where Daily RVI > 60 (bull rally expansion).
   - In **100.0% of those 39 days**, `Daily Close > Daily EMA20` or `EMA20 Slope > 0.0`.
   - On days where `Daily Close <= EMA20` and `EMA20 Slope <= 0.0` (our Master Shield), Daily RVI has a **maximum observed value of 59.01** and an average of **41.78**.
   - Therefore, `Daily RVI > 60` never occurs during valid trend regimes. The Master Shield (`Close <= EMA20 & Slope <= 0`) already completely filters out all bull blowoff phases before RVI is even checked.
2. **Over-Constraining Below RVI <= 55 Degrades Alpha:**
   - Restricting Daily RVI to `<= 55` cuts 18 valid continuation trades and reduces return from +451.66% to +329.97%.
   - Restricting to `<= 50` degrades win rate to 66.14% and profit factor to 1.441.

---

## 4. Master Blueprint Recommendations

- **Redundancy Proof Logged:** Formally confirm that Donald Dorsey's Daily RVI > 60 bull-blowoff filter is completely subsumed by the Daily EMA20 Master Trend Shield.
- **Maintain Core Stack:** Keep `Daily Close <= EMA20 & Slope <= 0` paired with `Daily HV(20) < 80%` (Calmar 20.07, +451.66% return).
