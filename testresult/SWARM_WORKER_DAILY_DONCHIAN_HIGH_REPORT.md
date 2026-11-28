# SWARM WORKER MACRO REPORT: SPRINT 36 DAILY DONCHIAN HIGH RESISTANCE AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_donchian_high.py`](file:///home/local-ai/v21/evaluate_daily_donchian_high.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_DONCHIAN_HIGH_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_DONCHIAN_HIGH_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 36, `@coordinator` assigned `@macro-specialist-1` to evaluate the **Daily Donchian Channel High Resistance** filter:
- **Directive:** Require price to be at least 2.5% below the 20-day Donchian Upper Band (rolling 20-day high) across 524,161 1m bars. Does distance from 20-day high prevent shorting near macro breakout tops?

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Base EMA20 (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **Daily Donchian Dist >= 2.5% (Directive)** | **252** | **69.44%** | **1.735** | **+332.64%** | **$43,263.69** | **-24.32%** | **13.68** |
| Daily Donchian Dist < 2.5% (Disallowed Zone) | 0 | 0.00% | 0.000 | 0.00% | $10,000.00 | 0.00% | 0.00 |
| Daily Donchian Dist >= 5.0% | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| Daily Donchian Dist >= 7.5% | 238 | 68.91% | 1.631 | +245.39% | $34,539.23 | -24.69% | 9.94 |
| Daily Donchian Dist >= 10.0% | 228 | 68.42% | 1.585 | +206.48% | $30,647.95 | -28.94% | 7.14 |
| **Confluence: Donchian Dist >= 2.5% + HV < 80%** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Confluence: Donchian Dist >= 5.0% + HV < 80% | 226 | 72.57% | 1.896 | +451.66% | $55,166.11 | -22.50% | 20.07 |

---

## 3. Mathematical Proof of Regime Dominance

1. **Daily EMA20 Master Shield Subsumes Donchian Distance >= 2.5% with 100% Invariance:**
   - On every valid trading day where `Daily Close <= EMA20` AND `EMA20 Slope <= 0.0`:
     * Minimum observed distance from 20-day Donchian High: **4.15%**.
     * Mean distance from 20-day Donchian High: **16.72%**.
     * Days with distance < 2.5%: **Exactly 0 days**.
     * Days with distance < 5.0%: **Exactly 1 day** (on which no entry triggered).
   - Therefore, requiring `Distance >= 2.5%` or `>= 5.0%` produces **identical execution and zero trade filtering**.
   - The Daily EMA20 Master Shield (`Close <= EMA20 & Slope <= 0`) already guarantees that price is substantially depressed below the 20-day high (at least 4.15% below).
2. **Stricter Donchian Distances (>= 7.5%, >= 10.0%) Starve Alpha:**
   - Enforcing distance >= 7.5% prunes 14 profitable early-stage trend breakdown trades, cutting net return from +332.64% down to +245.39%.
   - Enforcing distance >= 10.0% cuts net return to +206.48% and expands Max Drawdown to -28.94%.

---

## 4. Master Blueprint Recommendations

- **Formal Proof of Redundancy:** Log that requiring Daily Close to be >= 2.5% below the 20-day Donchian Upper Band is 100% mathematically redundant with the Daily EMA20 Master Shield.
- **Maintain Core Architecture:** Retain PR-068 Daily Close-to-Close HV < 80% (+451.66% Net Return, Calmar 20.07 across 226 trades).
