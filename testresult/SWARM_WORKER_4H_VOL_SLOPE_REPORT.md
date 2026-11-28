# SWARM WORKER MACRO REPORT: SPRINT 23 4H REALIZED VOLATILITY SLOPE AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_4h_vol_slope.py`](file:///home/local-ai/v21/evaluate_4h_vol_slope.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_4H_VOL_SLOPE_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_4H_VOL_SLOPE_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 23, `@coordinator` tasked `@macro-specialist-1` with testing whether the **4H Realized Volatility Slope** (14-period rolling annualized std of log returns) active contraction vs expansion outperforms static daily volatility gating:
- **Hypothesis:** Does shorting only when 4H Realized Volatility is actively contracting (negative slope) protect against volatility explosions and outperform static Daily Close-to-Close HV < 80%?
- **Dataset:** 524,161 1m bars, zero lookahead (`.shift(1)` on 4H and 1D data).

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Daily Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| H4 Champion Base (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **4H RV Slope Negative Only (Contraction)** | **154** | **70.13%** | **1.919** | **+167.82%** | **$26,782.45** | **-24.98%** | **6.72** |
| 4H RV Slope Positive Only (Expansion) | 127 | 61.42% | 1.100 | +19.39% | $11,939.02 | -36.11% | 0.54 |
| 4H RV 3-Bar Slope Negative | 146 | 67.12% | 1.536 | +105.78% | $20,578.45 | -28.50% | 3.71 |
| 4H RV 3-Bar Slope Positive | 122 | 67.21% | 1.431 | +79.76% | $17,975.62 | -16.17% | 4.93 |
| **Confluence: 4H RV Neg + Daily Close HV < 80%** | **141** | **71.63%** | **2.064** | **+185.94%** | **$28,594.12** | **-21.83%** | **8.52** |
| Confluence: 4H RV Pos + Daily Close HV < 80% | 112 | 66.07% | 1.275 | +53.12% | $15,312.17 | -36.11% | 1.47 |

---

## 3. Key Findings & Market Mechanics

1. **4H RV Expansion (Positive Slope) is Toxic for Trend-Continuation Shorts:**
   - When 4H RV slope is positive, Profit Factor collapses to **1.100** (from 1.919), Win Rate drops to **61.42%**, Net PnL plunges by **-88.4%** (+$1,939 vs +$16,782), and Max Drawdown blows out to **-36.11%**.
   - Expanding 4H volatility in crypto signifies violent two-sided stop runs and short squeezes rather than orderly trend descents.
2. **Confluence Boosts Profit Factor to 2.064 and Reduces DD to -21.83%:**
   - Combining `4H RV Slope < 0.0` with `Daily Close HV < 80%` lifts Profit Factor to **2.064** and Win Rate to **71.63%**, trimming Max Drawdown to **-21.83%**.
3. **Daily Static HV < 80% Retains Absolute Compounding Supremacy (+451.66%):**
   - While 4H RV contraction provides higher trade quality (PF 2.064 vs 1.896), requiring negative 4H RV slope every 4 hours starves the strategy of 85 profitable trend continuation trades, cutting cumulative compounding return from +451.66% down to +185.94%.

---

## 4. Master Blueprint Recommendations

- **Standard Compounding Runner:** Retain static `Daily Close-to-Close HV < 80%` (226 trades, +451.66% Return, Calmar 20.07).
- **Drawdown-Averse / Prop-Firm Shield:** Implement `4H RV Slope < 0.0` as a veto rule to reject entries during intraday volatility expansion spikes (lifts PF to 2.064, eliminates the -36.11% positive-slope drawdown cliff).
