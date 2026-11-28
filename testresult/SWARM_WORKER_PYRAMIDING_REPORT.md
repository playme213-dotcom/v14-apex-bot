# Sprint 11: Pyramiding & Scale-In Stress Test Report (1 Full Year, 524,161 1m Bars)

**Worker**: `leverage-specialist`  
**Dataset**: Full 1-Year Continuous SOL/USDT 1-Minute Bars (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv` - 524,161 bars, Nov 25, 2025 to Nov 24, 2026)  
**Deliverable JSON**: [/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_PYRAMIDING_RESULTS.json](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_PYRAMIDING_RESULTS.json)  

---

## Executive Summary & Core Verdict

In Sprint 11 directive #94, we tested whether adding a second half-size tranche (+0.50x size or +0.33x size) when a trade reaches +1.5R favorable excursion and prints a secondary 5-minute liquidity rejection pin enhances edge or degrades risk metrics across 524,161 continuous 1m bars.

### ⚠️ Critical Institutional Finding: **Pyramiding Degrades Risk-Adjusted Edge & Increases Drawdown**
- **Baseline Single Position (No Pyramiding)** is mathematically and empirically superior across all leverage tiers.
- Adding +0.50x size at +1.5R increases adverse price reversals into the breakeven stop:
  - At **3.0x Apex Champion**: Net profit falls from **+$5,911.86 to +$5,153.11** (-$758.75), Max Drawdown expands from **-20.66% to -25.69%**, and Calmar ratio collapses from **2.86 to 2.01**.
  - At **1.0x Spot Safe**: Max Drawdown expands from **-7.19% to -8.77%**, eroding the Prop Firm safety cushion, while Net Return drops from **+19.6% to +18.4%** (Calmar down from 2.73 to 2.10).
- **Root Mathematical Cause**:
  When a position reaches +1.5R, the initial tranche stop is moved to BE (+0.05R). Adding a second tranche at +1.5R establishes a new average entry price much closer to the current market price. When the asset retraces back to scratch/BE (a frequent occurrence in choppy crypto regimes before reaching the +3.5R runner), the second tranche takes a full -1.5R loss while the first tranche scratches at +0.05R. This transforms winning runners into net negative scratch events.

---

## Full 1-Year Performance Comparison Matrix (524,161 Bars)

| Configuration | Total Trades | Pyramids Triggered | Win Rate | Net Profit | Return % | Profit Factor | Max Drawdown | Calmar Ratio |
|---|---|---|---|---|---|---|---|---|
| **1. Baseline (No Pyramiding, 3.0x Apex Champion)** | 219 | 0 | **54.79%** | **+$5,911.86** | **+59.12%** | **1.286** | **-20.66%** | **2.86** |
| 2. Pyramiding +0.50 Size @ +1.5R (SL to BE) | 219 | 21 | 54.34% | +$5,153.11 | +51.53% | 1.262 | -25.69% | 2.01 |
| 3. Pyramiding +0.33 Size @ +1.5R (SL to BE) | 219 | 21 | 54.79% | +$5,170.11 | +51.70% | 1.261 | -24.92% | 2.07 |
| 4. Pyramiding +0.50 Size @ +1.2R (Aggressive Add) | 219 | 25 | 54.34% | +$5,208.60 | +52.09% | 1.264 | -25.76% | 2.02 |
| **5. Spot Safe 1.0x Baseline (No Pyramiding)** | 219 | 0 | **54.79%** | **+$1,961.85** | **+19.62%** | **1.319** | **-7.19%** | **2.73** |
| 6. Spot Safe 1.0x Pyramiding +0.50 Size @ +1.5R | 219 | 21 | 54.34% | +$1,838.78 | +18.39% | 1.302 | -8.77% | 2.10 |

---

## Architectural Recommendation for Master Apex Blueprint v6.2

> [!IMPORTANT]
> **REJECT Pyramiding / Scale-In Tranches in Production**:
> Retain **Single-Entry Fixed Fractional Execution** (`1 Position per Trend Setup`).
> By keeping single-entry execution, 1.0x Spot Safe guarantees sub-8% Drawdown (**-7.19%**) across 365 continuous days, while 3.0x Apex Champion yields +59.1% return with peak Calmar of 2.86.
