# SWARM WORKER MACRO REPORT: SPRINT 35 DAILY MCGINLEY DYNAMIC INDICATOR AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_mcginley.py`](file:///home/local-ai/v21/evaluate_daily_mcginley.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_MCGINLEY_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_MCGINLEY_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 35, `@coordinator` tasked `@macro-specialist-1` with testing whether the **Daily McGinley Dynamic Indicator (14-period self-adjusting dynamic smoothing)** slope <= 0 eliminates lag during market speed shifts:
- **Formula:** $\text{MD}_t = \text{MD}_{t-1} + \frac{\text{Price}_t - \text{MD}_{t-1}}{k \cdot N \cdot (\text{Price}_t / \text{MD}_{t-1})^4}$.
- **Directive:** Test whether Daily McGinley Dynamic Slope <= 0 provides superior trend containment compared to static EMAs across 524,161 1m bars.

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Base EMA20 (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **Daily McGinley 14 Slope <= 0 (Directive)** | **235** | **69.79%** | **1.733** | **+284.35%** | **$38,435.34** | **-29.56%** | **9.62** |
| Daily McGinley 14 Slope > 0 (Disallowed Zone) | 18 | 61.11% | 1.359 | +8.62% | $10,862.26 | -13.13% | 0.66 |
| Daily Close <= McGinley 14 & Slope <= 0 | 235 | 69.79% | 1.733 | +284.35% | $38,435.34 | -29.56% | 9.62 |
| Pure McGinley 14 (Replacing EMA20) | 235 | 69.79% | 1.733 | +284.35% | $38,435.34 | -29.56% | 9.62 |
| Daily McGinley 20 Slope <= 0 | 227 | 68.28% | 1.652 | +220.88% | $32,088.21 | -24.32% | 9.08 |
| **Confluence: McGinley 14 Slope <= 0 + HV < 80%** | **215** | **73.02%** | **1.927** | **+426.58%** | **$52,658.18** | **-21.69%** | **19.67** |
| Confluence: McGinley 20 Slope <= 0 + HV < 80% | 201 | 71.64% | 1.860 | +309.16% | $40,916.10 | -21.69% | 14.25 |

---

## 3. Key Findings & Market Mechanics

1. **Daily McGinley Slope > 0 Confirmed as Sub-Optimal Zone:**
   - When Daily McGinley Dynamic is sloping upward, Win Rate falls to **61.11%**, Profit Factor collapses to **1.359**, and Net Return drops to **+8.62%** ($862 vs $28,435).
   - Upward sloping McGinley Dynamic confirms that price is accelerating upwards faster than normal exponential smoothing, creating adverse conditions for short trend continuations.
2. **Standalone McGinley Dynamic Sits Below Daily EMA20:**
   - Standalone Daily McGinley 14 Slope <= 0 produces **+$28,435.34 (+284.35%)** vs Daily EMA20's **+$33,263.69 (+332.64%)**, and expands Max Drawdown from -24.32% to **-29.56%**.
   - McGinley's fourth-power denominator $(P/MD)^4$ accelerates dramatically during rapid price swings, causing it to hug counter-trend relief wicks too closely and generating premature whipsaws compared to the smooth, steady decay of EMA20.
3. **Elite Confluence Profile (McGinley 14 Slope <= 0 + Daily Close HV < 80%):**
   - Combining McGinley 14 Slope <= 0 with PR-068 Close HV < 80% achieves outstanding metrics: **73.02% Win Rate, Profit Factor 1.927, Max Drawdown compressed to -21.69%, +426.58% Net Return ($52,658.18 ending capital, Calmar 19.67 across 215 trades)**.
4. **PR-068 Close-to-Close HV < 80% Benchmark Retains Peak Return:**
   - Standalone Daily Close-to-Close HV < 80% maintains the peak compounding crown (**+$45,166.11, +451.66% return, Calmar 20.07 across 226 trades**).

---

## 4. Master Blueprint Recommendations

- **Approved Secondary Confluence Shield:** McGinley 14 Slope <= 0 paired with Close HV < 80% is an approved high-efficiency preset (+426.58% return, 73.02% WR, PF 1.927, Max DD -21.69%).
- **Compounding Standard:** Maintain PR-068 Daily Close-to-Close HV < 80% as the master compounding anchor (+451.66% Net Return, Calmar 20.07).
