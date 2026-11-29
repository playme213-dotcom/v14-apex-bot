# 📊 1-Year Benchmark Report: Oscillator Strategy (RSI-14 Bear Divergence + Stochastic K-D Cross)

**Specialist:** `worker-oscillator`  
**Dataset:** `/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv` (524,161 continuous 1-minute bars, Nov 25, 2025 – Nov 24, 2026 UTC)  
**Execution Environment:** Isolated Short-Only Perpetual Engine, Gate.io SOL/USDT  
**Exchange Friction:** 0.06% Taker Fee per leg (0.12% round trip) deducted from every trade  
**Primary Benchmark:** 5.0x Isolated Leverage  

---

## 1. Executive Summary & Benchmark Deliverables

Per coordinator directive, the **RSI-14 Bearish Divergence + Stochastic K-D Cross** strategy was rigorously evaluated across the entire 1-year continuous dataset of 524,161 1m bars under institutional 0.06% taker fee modeling per trade side.

### Primary Benchmark Performance (5.0x Isolated Leverage):
- **Trades Executed:** 7
- **Win Rate:** 42.86% (3 Wins / 4 Losses)
- **Profit Factor:** 0.629
- **Net Return:** -5.23% (-$523.47 net PnL on $10,000 starting margin)
- **Max Drawdown:** -12.67%
- **Calmar Ratio:** -0.41

---

## 2. Leverage Sensitivity Profile (Exact Strategy)

| Leverage | Total Trades | Win Rate | Profit Factor | Net PnL ($) | Net Return (%) | Max Drawdown (%) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1.0x** | 7 | 42.86% | 0.654 | -$90.96 | -0.91% | -2.55% |
| **3.0x** | 7 | 42.86% | 0.641 | -$293.73 | -2.94% | -7.63% |
| **5.0x** | 7 | 42.86% | 0.629 | -$523.47 | -5.23% | -12.67% |

---

## 3. Comparative Oscillator Variants & Architectural Diagnosis

To provide a complete quantitative audit, we benchmarked the variations of RSI & Stochastic oscillator architectures across the same 524,161 bars at 5.0x isolated leverage:

| Configuration | Description | Trades | Win Rate | Profit Factor | Net Return (%) | Max Drawdown (%) | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **1. RSI Bear Div + Stoch K-D Cross** | Exact Assigned Strategy | 7 | 42.86% | 0.629 | -5.23% | -12.67% | **Severe Trade Starvation** |
| **2. RSI Bear Div + Stoch $K \le D$** | Unlocked Bar-Level Cross | 45 | 37.78% | 0.751 | -14.72% | -40.59% | **Fee Drag Trap** |
| **3. RSI Pullback Zone + Stoch K-D Cross** | $50 \le RSI \le 70$ Zone Filter | 150 | 46.00% | 0.929 | -17.90% | -56.37% | **High Turnover Chop** |
| **4. RSI Bear Div + Stoch RSI Cross** | Dual Stochastic RSI Variant | 7 | 42.86% | 0.441 | -7.17% | -14.40% | **Whipsawed** |
| **5. RSI Bear Div + Stoch + CMF $\le 0.05$** | Institutional Order Flow Gate | 3 | 100.00% | 999.0 | +13.92% | -0.00% | **Zero Loss / Extreme Starvation** |

---

## 4. Key Quantitative Insights

1. **Trade Starvation from Concurrency Bottleneck:**
   - Multi-bar swing divergence detection on 15m requires price to form higher swing highs while 14-period RSI prints lower highs. Combining this requirement with 1m liquidity sweeps, rolling 24h VWAP, and completed 5m Stochastic downward crossovers yielded only **7 valid entries over 365 days** (~0.58 trades/month).
2. **Asymmetrical Alpha Degradation from Fixed Taker Fees:**
   - At 0.06% taker fee per side (0.12% round trip), small winning trades are severely degraded by exchange fees. When win rate is below 45%, the profit factor drops to 0.629.
3. **Zone Filters vs. Peak Divergence:**
   - Relaxing strict swing divergence to an **RSI pullback zone ($50 \le RSI \le 70$)** increases trade sample size to 150 trades and improves win rate to 46.00%, but suffers high drawdown in prolonged trends without volume flow confirmation.
4. **Conclusion for Multi-Slot Portfolio Allocation:**
   - Strict RSI Bearish Divergence combined with classic Stochastic K-D crossover is **not recommended** as a standalone high-frequency compounding driver due to severe opportunity starvation (7 trades/yr) and sub-1.0 profit factor under institutional taker friction.

---
