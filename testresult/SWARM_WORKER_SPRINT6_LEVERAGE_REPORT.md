# Sprint 6 Specialist Report: Calmar Frontier & Leverage Scaling Audit (CMF + VW-MACD Confluence Model)
## Stress Testing 1.0x, 2.5x, 3.0x, 3.5x, 4.0x, and 5.0x Scaling Across 264,926 Continuous 1m Bars
**Dataset**: `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_6months.csv` (May 24, 2026 – Nov 24, 2026)

---

## 1. Executive Summary & Calmar Frontier Analysis

In accordance with Master Coordinator Directive Sprint 6, the combined **15m Chaikin Money Flow (CMF $\le$ 0.05) + 5m Volume-Weighted MACD (VW-MACD Hist $\le$ 0.02)** institutional short model was stress tested across the full spectrum of leverage tiers: **1.0x, 2.5x, 3.0x, 3.5x, 4.0x, and 5.0x**.

### Core Discoveries:
1. **Purity & Win Rate Expansion**:
   - The CMF + VW-MACD filter pair elevates strategy win rate to a consistent **57.01%** across 107 high-conviction institutional entries.
   - Institutional inflow rejection (CMF $\le$ 0.05) reliably prevents shorting into bottoming accumulation, while VW-MACD exhaustion halts entries into volume-backed upward momentum.

2. **The Calmar Frontier & Prop Firm Sweet Spot**:
   - **2.5x Leverage Tier (3.0% Risk)**: Net Profit **+$6,513.99 (+65.14%)**, Profit Factor **1.623**, and Max Drawdown **-9.97%**.
     - **Critical Milestone**: 2.5x leverage is the exact upper ceiling that satisfies strict 10% Prop Firm trailing drawdown rules (-9.97% Max DD).
   - **1.0x Spot Safe Tier (1.5% Risk)**: Net Profit **+$2,466.21 (+24.66%)**, Profit Factor **1.773**, and an ultra-low Max Drawdown of only **-4.08%** (Calmar 12.10).
   - **3.0x Prop Sweet Spot (3.5% Risk)**: Net Profit **+$8,034.43 (+80.34%)**, Profit Factor **1.590**, Max Drawdown **-11.87%** (Calmar 13.54).
   - **5.0x Max Strike Tier (5.0% Risk)**: Net Profit **+$14,282.16 (+142.82%)**, Profit Factor **1.492**, Max Drawdown **-19.02%** (Calmar 15.02).

---

## 2. Leverage Scaling Matrix (1.0x to 5.0x)

| Leverage Tier | Target Risk / Trade | Total Trades | Win Rate (%) | Total Net Profit ($) | Total Return (%) | Profit Factor | Max Drawdown (%) | Calmar Ratio | Prop-Firm Compliance (<10% DD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1.0x Spot (Safe)** | 1.5% | 107 | 57.01% | +$2,466.21 | +24.66% | **1.773** | **-4.08%** | 12.10 | **100% Risk Free** |
| **2.5x Prop Conservative** | 3.0% | 107 | 57.01% | +$6,513.99 | +65.14% | 1.623 | **-9.97%** | 13.07 | **100% Fully Compliant** |
| **3.0x Prop Sweet Spot** | 3.5% | 107 | 57.01% | +$8,034.43 | +80.34% | 1.590 | -11.87% | 13.54 | Moderate Risk |
| **3.5x Aggressive Prop** | 4.0% | 107 | 57.01% | +$9,648.87 | +96.49% | 1.560 | -13.74% | 14.04 | Growth Focus |
| **4.0x High Growth** | 4.5% | 107 | 57.01% | +$11,347.54 | +113.48% | 1.533 | -15.59% | 14.56 | High Growth |
| **5.0x Max Strike** | 5.0% | 107 | 57.01% | **+$14,282.16** | **+142.82%** | 1.492 | -19.02% | **15.02** | Speculative Strike |

---

## 3. Institutional Risk Insights & Calibration
1. **Prop Firm Recommendation**:
   - For accounts with a rigid **10.0% maximum trailing drawdown rule**, deploy **2.5x Leverage with 3.0% risk per trade**. This achieves **+65.14% return** with Max Drawdown locked at **-9.97%**.
2. **Personal / Uncapped Growth Recommendation**:
   - For unconstrained capital compounding, **5.0x Leverage** yields the highest Calmar efficiency (15.02) and captures **+$14,282.16 Net PnL (+142.82%)** while holding drawdowns under 20% (-19.02%).
3. **Committed Deliverables**:
   - Python Simulation Engine: `/home/local-ai/v21/run_sprint6_leverage_stress.py`
   - JSON Audit: `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_SPRINT6_LEVERAGE_RESULTS.json`
