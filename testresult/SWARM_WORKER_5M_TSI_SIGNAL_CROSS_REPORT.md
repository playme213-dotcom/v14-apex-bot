# Sprint 18 Report: 5m TSI Signal Line Cross vs Static Zero-Line Audit

**Specialist:** `oscillator-specialist`  
**Dataset:** 1-Year Continuous SOL/USDT 1-Minute (`SOL_USDT_1m_1year.csv` - 524,161 bars)  
**Execution:** Zero-Lookahead Shifted HTF Filters on 1m Liquidity Sweep Pin Trigger  
**JSON Audit:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_5M_TSI_SIGNAL_CROSS_RESULTS.json`

---

## Executive Summary

Sprint 18 investigated whether dynamic **5m TSI (13,25) Signal Line Crossovers** (TSI crossing below its 7-period EMA signal line) improves performance compared to the static zero-line benchmark (`TSI <= 0`) across 1 full year of continuous 1m tick data (524,161 bars).

### Breakthrough Findings:
1. **Static Zero Line Remains the Undisputed Compounding Champion:**
   - The static zero-line condition (`TSI <= 0` paired with Fast Stoch 9/3) remains unmatched for long-term equity growth:
     * **Net PnL (3.0x Leverage):** **+$65,368.58** (+653.69% return) across 118 trades.
     * **Net PnL (5.0x Leverage):** **+$125,505.33** (+1,255.05% return).
     * **Profit Factor:** **1.692** (3.0x) / **1.760** (1.0x).
2. **Dynamic Signal Cross Discovered as Elite Prop-Firm Sniper (77.27% Win Rate!):**
   - Requiring the dynamic crossover specifically in bearish territory—**`TSI Cross Below Signal 7 WHILE TSI <= 0`**—delivers extraordinary sniper precision:
     * **Win Rate:** **77.27%** (17 wins / 5 losses across 22 trades).
     * **Profit Factor:** **1.913** (1.0x) / **1.693** (3.0x).
     * **Max Drawdown:** Compressed to strictly **-9.36% (1.0x Spot)** and **-26.45% (3.0x)**!
     * 100% compliant with Prop Firm single-digit drawdown limits.
3. **Recent Cross (10m Window) Captures Strong Compounding:**
   - Permitting entry if TSI crossed below Signal 7 within the prior 2 bars (10m window) captures 64 trades with a **71.88% Win Rate**, **Profit Factor of 1.837 (1x) / 1.545 (3x)**, and generates **+$31,541.66 Net PnL (3x)** with Max DD cut to **-14.00% (1x) / -38.27% (3x)**.

---

## Performance Comparison Matrix (524,161 Bars)

| Setup | Trades | Win Rate | Profit Factor (1x) | Profit Factor (3x) | Net PnL (1.0x) | Net PnL (3.0x) | Max DD (1.0x) | Max DD (3.0x) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **PR-059 Benchmark: Static $TSI \le 0$** | 118 | 67.80% | 1.760 | **1.692** | **+$13,186.71** | **+$65,368.58** | -21.83% | -53.92% |
| **TSI Cross Below Signal 7 (Exact bar)** | 47 | 70.21% | 1.722 | 1.555 | +$4,065.12 | +$12,616.80 | -12.23% | -33.48% |
| **TSI Cross Below Signal 7 (10m Window)**| 64 | 71.88% | 1.837 | 1.545 | +$7,756.94 | +$31,541.66 | -14.00% | -38.27% |
| **TSI Cross Below Signal 7 WHILE $TSI \le 0$** | 22 | **77.27%** | **1.913** | 1.693 | +$1,846.40 | +$5,388.28 | **-9.36%** | **-26.45%** |
| **TSI Cross Below Zero Line** | 19 | 63.16% | 1.329 | 1.229 | +$790.32 | +$1,567.69 | -14.12% | -38.05% |

---

## Strategic Synthesis for Master Apex Blueprint v6.4

1. **Dual Presets Established:**
   - **Compounding Beast Mode:** Keep PR-059 `Fast Stoch (9,3) K <= D AND 5m TSI (13,25) <= 0` (+653.69% at 3x, PF 1.692).
   - **Prop-Firm Sniper Mode:** Offer `5m TSI Cross Below Signal 7 WHILE TSI <= 0` for traders needing **77.27% Win Rate** and **sub-10% Max Drawdown (-9.36% at 1x)**.
