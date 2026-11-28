# Sprint 23 Report: 5m Detrended Price Oscillator (DPO 20) Cycle Peak Audit

**Specialist:** `oscillator-specialist`  
**Dataset:** 1-Year Continuous SOL/USDT 1-Minute (`SOL_USDT_1m_1year.csv` - 524,161 bars)  
**Execution:** Zero-Lookahead Shifted HTF Filters on 1m Liquidity Sweep Pin Trigger  
**JSON Audit:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DPO_AUDIT_RESULTS.json`

---

## Executive Summary

Sprint 23 investigated the **5m Detrended Price Oscillator (DPO 20)** across 524,161 continuous 1m bars (1 Full Year). Unlike standard moving averages, DPO eliminates the long-term trend by comparing close to a displaced moving average ($SMA(20)$ displaced back 11 bars), isolating pure cyclical overbought/oversold swings without moving average lag.

### Key Breakthrough Findings:
1. **MAJOR ALPHA DISCOVERY: 5m DPO Peak $>0$ Turning Down Delivers New Annual Compounding Peak (+655.19% Return!):**
   - Requiring the 5m cycle to reach an overbought peak above its displaced moving average ($DPO_{t-1} > 0$) before rolling downward ($DPO_t \le DPO_{t-1}$) paired with Fast Stoch (9,3) $K \le D$ sets an all-time compounding record:
     * **Net PnL (3.0x Leverage):** **+$65,519.23** (+655.19% return) — beats baseline Stoch alone (+$54,478) by **+$11,040.84 (+20.3%)**!
     * **Net PnL (5.0x Leverage):** **+$110,674.58** (+1,106.75% return!)
     * **Profit Factor:** **1.512** (1.0x) / **1.295** (3.0x)
     * **Win Rate:** **65.41%** (87 wins / 46 losses across 133 trades)
2. **Standalone 5m DPO Peak $>0$ Turning Down Competes Favorably:**
   - Even without Stoch, 5m DPO peak turning down captures 136 trades with **+$58,510.76 Net PnL (3.0x)** and **+$91,706.23 at 5.0x** with a **1.494 Profit Factor (1.0x)**, confirming that cycle peak detrending effectively isolates counter-trend exhaustion.
3. **CRITICAL NEGATIVE TEST: Crossing Below Zero Line Completely Fails (-$4,807 Loss):**
   - Requiring DPO to cross below zero turns returns heavily negative at 3x leverage (**-$4,807.59**, PF 0.596, WR 47.83%, DD -79.69%).
   - *Mechanics:* Because of DPO's 11-bar displacement, waiting for DPO to cross below zero introduces massive cycle lag, causing trades to short at the cyclical trough rather than the cyclical crest!
4. **Fast DPO (14) Suffers Cycle Compression Degradation:**
   - Shortening lookback to 14 periods degrades 3x PnL by -88% (from +$58,510 down to +$6,844). A 20-period cycle (100 minutes) matches the natural intra-session oscillation frequency of SOL.

---

## Performance Comparison Matrix (524,161 Bars)

| Setup | Trades | Win Rate | Profit Factor (1x) | Profit Factor (3x) | Net PnL (1.0x) | Net PnL (3.0x) | Net PnL (5.0x) | Max DD (1x) | Max DD (3x) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fast Stoch Benchmark** | 193 | 64.25% | 1.326 | 1.140 | +$13,750.79 | +$54,478.39 | +$62,202.97 | -22.65% | -59.23% |
| **5m DPO (20) Peak $>0$ Turn** | 136 | 64.71% | 1.494 | 1.290 | +$13,069.33 | +$58,510.76 | +$91,706.23 | -25.69% | -60.82% |
| **5m DPO (20) Cross Below 0** | 46 | 47.83% | 0.768 | 0.596 | -$1,423.86 | -$4,807.59 | -$7,540.52 | -39.08% | -79.69% |
| **5m DPO (20) $\le 0$ (Bearish Half)**| 131 | 57.25% | 1.141 | 1.027 | +$2,405.09 | +$1,068.93 | -$4,924.67 | -36.39% | -76.79% |
| **Dual: Stoch & DPO Peak $>0$** | 133 | **65.41%** | **1.512** | **1.295** | **+$13,792.46** | **+$65,519.23** | **+$110,674.58** | -25.69% | -60.82% |
| **Dual: Stoch & DPO Cross Below 0**| 45 | 48.89% | 0.779 | 0.606 | -$1,343.52 | -$4,658.89 | -$7,420.85 | -38.51% | -79.11% |
| **Fast DPO (14) Peak $>0$ Turn** | 145 | 60.69% | 1.193 | 1.083 | +$4,349.79 | +$6,844.22 | -$84.39 | -26.55% | -62.39% |

---

## Strategy Recommendations for Master Blueprint v6.5

1. **Cycle Compounding Integration:**
   - Incorporate `5m DPO (20) Cycle Peak > 0 Turning Down` alongside Fast Stoch (9,3) into Master Apex Blueprint v6.5. It sets a new annual return peak of **+$65,519.23 Net PnL (+655.19% at 3x)** and **+$110,674 at 5x**.
2. **Negative Constraint:**
   - Strict rule: NEVER enter shorts on DPO zero-line cross under (causes a catastrophic -$4,807 loss due to displacement lag).
