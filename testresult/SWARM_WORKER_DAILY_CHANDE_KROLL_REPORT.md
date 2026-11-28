# SWARM WORKER MACRO REPORT: SPRINT 33 DAILY CHANDE KROLL STOP AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_chande_kroll.py`](file:///home/local-ai/v21/evaluate_daily_chande_kroll.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_CHANDE_KROLL_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_CHANDE_KROLL_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 33, `@coordinator` assigned `@macro-specialist-1` to evaluate the **Daily Chande Kroll Stop (10-period High/Low ATR trailing stop)** across 524,161 1m bars:
- **Formula:** Intermediate Stop Short = Lowest(Low, 10) + x * ATR(10); Final Stop Short = Lowest(Intermediate, 9).
- **Directive:** Test whether requiring Daily Close <= Chande Kroll Stop Short provides superior trend protection compared to the Daily EMA20 Master Shield.

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Base EMA20 (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **Daily Chande Kroll 1.5x (Directive)** | **208** | **69.71%** | **1.663** | **+205.72%** | **$30,572.11** | **-24.33%** | **8.46** |
| Daily Chande Kroll 1.5x ("Disallowed") | 45 | 66.67% | 1.688 | +36.56% | $13,656.06 | -15.98% | 2.29 |
| Daily Chande Kroll 1.0x (Tight) | 166 | 69.28% | 1.511 | +109.56% | $20,956.09 | -31.19% | 3.51 |
| Daily Chande Kroll 2.0x (Loose) | 235 | 69.36% | 1.745 | +304.47% | $40,447.30 | -24.36% | 12.50 |
| Pure Chande Kroll (Replacing EMA20) | 210 | 70.00% | 1.729 | +235.15% | $33,514.68 | -24.33% | 9.66 |
| Confluence: Chande Kroll 1.5x + HV < 80% | 202 | 71.29% | 1.771 | +264.69% | $36,469.48 | -24.33% | 10.88 |
| **Confluence: Chande Kroll 2.0x + HV < 80%** | **217** | **71.89%** | **1.894** | **+416.04%** | **$51,603.52** | **-21.69%** | **19.18** |

---

## 3. Key Findings & Market Mechanics

1. **Daily EMA20 Master Shield Decisively Beats Pure Chande Kroll:**
   - Replacing Daily EMA20 with Pure Chande Kroll degrades Net Return from +332.64% to **+235.15%** (-$9,749 net alpha loss) with lower Calmar (9.66 vs 13.68).
   - Reason: Chande Kroll uses stepped 9-period rolling minimums of High-Low ranges. This creates discrete staircase stop levels that introduce step-lag artifacts during dynamic trending moves, whereas EMA20 provides smooth exponential decay that tracks price continuously.
2. **Standard 1.5x Chande Kroll Over-Constrains Alpha:**
   - Requiring Close <= Chande Kroll 1.5x filters out 45 trades, reducing Net Return from +332.64% down to **+205.72%** (PF drops from 1.735 to 1.663).
3. **Confluence Mode (Loose 2.0x Chande Kroll + HV < 80%):**
   - Setting a loose 2.0x Chande Kroll ceiling paired with PR-068 Close HV < 80% achieves strong performance (**71.89% Win Rate, Profit Factor 1.894, Max Drawdown compressed to -21.69%, +416.04% Net Return across 217 trades, Calmar 19.18**).
4. **PR-068 Close-to-Close HV < 80% Retains Absolute Compounding Supremacy:**
   - Standalone Daily Close-to-Close HV < 80% remains the +451.66% compounding champion (+20.07 Calmar across 226 trades).

---

## 4. Master Blueprint Recommendations

- **Retain Daily EMA20 as the Master Shield:** Reject replacing EMA20 with Chande Kroll stop due to stepped-stop artifacts.
- **Compounding Standard:** Maintain PR-068 Daily Close-to-Close HV < 80% (+451.66% Net Return, Calmar 20.07).
