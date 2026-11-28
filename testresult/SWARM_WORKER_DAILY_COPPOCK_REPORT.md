# SWARM WORKER MACRO REPORT: SPRINT 30 DAILY COPPOCK CURVE AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_coppock.py`](file:///home/local-ai/v21/evaluate_daily_coppock.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_COPPOCK_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_COPPOCK_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 30, `@coordinator` assigned `@macro-specialist-1` to evaluate the **Daily Coppock Curve (10-period weighted moving average of 11-day and 14-day Rate of Change sum)**:
- **Directive:** Test whether macro Coppock momentum direction (Coppock < 0, Coppock Slope <= 0) eliminates multi-month bear trap rallies across 524,161 1m bars.

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Base EMA20 (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| Daily Coppock < 0 | 182 | 69.23% | 1.740 | +191.12% | $29,112.18 | -36.14% | 5.29 |
| Daily Coppock Slope <= 0 | 206 | 69.42% | 1.565 | +199.84% | $29,984.17 | -30.52% | 6.55 |
| Daily Coppock < 0 & Slope <= 0 | 139 | 69.06% | 1.530 | +95.38% | $19,538.41 | -34.09% | 2.80 |
| Daily Coppock >= 0 ("Disallowed" Zone) | 72 | 70.83% | 1.521 | +56.41% | $15,641.23 | -30.52% | 1.85 |
| **Confluence: Coppock < 0 + HV < 80%** | **157** | **73.25%** | **2.036** | **+258.22%** | **$35,822.08** | **-21.42%** | **12.06** |
| Confluence: Coppock Slope <= 0 + HV < 80% | 192 | 71.88% | 1.684 | +257.48% | $35,748.28 | -30.52% | 8.44 |

---

## 3. Key Findings & Market Mechanics

1. **Daily Coppock Curve Lags Severely (Inflates Drawdown to -36.14%):**
   - Requiring standalone Daily Coppock < 0 blows out Max Drawdown from -24.32% to **-36.14%** (+11.82% DD expansion) and cuts Net Return from +332.64% down to **+191.12%**.
   - Cause: Coppock is designed as an ultra-long-term monthly momentum curve. Even adapted to 11/14 days with 10-period WMA smoothing, it lags sharp multi-day trend regime changes, entering too late into downward moves and exiting after the cycle has already bottomed.
2. **Coppock < 0 + Daily Close HV < 80% Produces Strong Quality (PF 2.036, Max DD -21.42%):**
   - When paired with PR-068 Close HV < 80%, Coppock < 0 lifts Profit Factor to **2.036** and Win Rate to **73.25%**, with Max Drawdown trimmed to **-21.42%** (+258.22% return).
3. **PR-068 Close-to-Close HV < 80% Benchmark Unbeaten:**
   - Standalone Daily Close-to-Close HV < 80% delivers **+$45,166.11 (+451.66% return, Calmar 20.07 across 226 trades)**, nearly doubling the cumulative return of the Coppock confluence (+258.22%) by capturing 69 additional valid breakout trades.

---

## 4. Master Blueprint Recommendations

- **Formally REJECT Standalone Daily Coppock Curve:** Standalone Coppock introduces substantial momentum lag (-36.14% Max DD).
- **Compounding Standard:** Maintain PR-068 Daily Close-to-Close HV < 80% as the undisputed compounding champion (+451.66% Return, Calmar 20.07).
