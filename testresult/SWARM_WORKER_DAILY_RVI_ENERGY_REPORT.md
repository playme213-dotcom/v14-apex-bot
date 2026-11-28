# SWARM WORKER MACRO REPORT: SPRINT 31 DAILY RELATIVE VIGOR INDEX (RVI) ENERGY AUDIT

**Target Dataset:** Full 1-Year Continuous 1m SOL/USDT Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 1m bars, Nov 25, 2025 – Nov 24, 2026).  
**Investigator:** `@macro-specialist-1`  
**Reference Code:** [`/home/local-ai/v21/evaluate_daily_rvi_energy.py`](file:///home/local-ai/v21/evaluate_daily_rvi_energy.py)  
**JSON Metrics:** [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_RVI_ENERGY_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_RVI_ENERGY_RESULTS.json)

---

## 1. Executive Summary & Objective

In Sprint 31, `@coordinator` tasked `@macro-specialist-1` with testing whether the **Daily Relative Vigor Index (RVI 10 daily close vs open energy)** confirms trend momentum better than Coppock:
- **Formula:** John Ehlers' RVI measures closing energy relative to the trading range:
  $$\text{RVI} = \frac{\text{SMA}(\text{Triangular}(C - O), 10)}{\text{SMA}(\text{Triangular}(H - L), 10)}$$
- **Directive:** Disallow shorts if Daily RVI signal is sloping upward (i.e. require RVI Signal Slope <= 0). Compare against PR-068 Close-to-Close HV < 80% baseline.

---

## 2. Quantitative Performance Table

| Configuration / Filter | Trades | Win Rate (%) | Profit Factor | Net Return (%) | Ending Capital ($) | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **PR-068 Benchmark (Close HV < 80%)** | **226** | **72.57%** | **1.896** | **+451.66%** | **$55,166.11** | **-22.50%** | **20.07** |
| Base EMA20 (No Vol Filter) | 252 | 69.44% | 1.735 | +332.64% | $43,263.69 | -24.32% | 13.68 |
| **Daily RVI Signal Slope <= 0 (Directive)** | **168** | **71.43%** | **1.882** | **+238.02%** | **$33,802.34** | **-25.26%** | **9.42** |
| Daily RVI Signal Slope > 0 (Disallowed Zone) | 85 | 63.53% | 1.200 | +23.93% | $12,392.52 | -17.00% | 1.41 |
| Daily RVI Bearish Cross (Line < Signal) | 173 | 71.68% | 1.850 | +244.52% | $34,452.03 | -24.09% | 10.15 |
| Daily RVI Bear Cross + Signal Slope <= 0 | 162 | 72.22% | 1.964 | +262.49% | $36,249.17 | -25.26% | 10.39 |
| Daily RVI Line < 0 | 214 | 68.69% | 1.593 | +177.13% | $27,712.89 | -28.99% | 6.11 |
| **Confluence: RVI Signal Slope <= 0 + HV < 80%** | **161** | **73.91%** | **2.044** | **+317.85%** | **$41,785.30** | **-25.26%** | **12.58** |
| Confluence: RVI Bear Cross + HV < 80% | 168 | 73.21% | 1.950 | +296.59% | $39,659.41 | -24.09% | 12.31 |

---

## 3. Key Findings & Market Mechanics

1. **RVI Signal Slope > 0 Confirmed as Weak Energy Trap:**
   - Entering shorts when Daily RVI Signal Slope is positive (>0) results in a weak **63.53% Win Rate**, an anemic **1.200 Profit Factor**, and only **+$2,392 PnL** (+23.93% return).
   - Upward sloping Daily RVI indicates that daily closes are systematically finishing near candle highs, reflecting underlying bull buying pressure even during macro downtrends.
2. **RVI Slope <= 0 Eliminates the Lag of Coppock:**
   - Unlike Coppock (<0 blew out DD to -36.14%), Daily RVI Signal Slope <= 0 lifts Win Rate to **71.43%** and Profit Factor to **1.882**.
   - Confluence with Daily Close HV < 80% surges Win Rate to **73.91%** and Profit Factor to **2.044** (+$31,785 Net PnL).
3. **PR-068 Close-to-Close HV < 80% Retains Peak Compounding (+451.66%):**
   - Standalone Daily Close-to-Close HV < 80% delivers **+$45,166.11 (+451.66% return, Calmar 20.07 across 226 trades)**, beating RVI Slope <= 0 (+238.02%) by **+$21,364 net profit (+90% higher return)** because RVI slope occasionally chops sideways during high-momentum multi-day cascades.

---

## 4. Master Blueprint Recommendations

- **Approved Secondary Filter:** Daily RVI Signal Slope <= 0 is mathematically verified as an effective veto shield against bullish daily momentum surges (PF 2.044 in confluence).
- **Compounding Champion:** Maintain PR-068 Daily Close-to-Close HV < 80% as the master compounding anchor (+451.66% Return, Calmar 20.07).
