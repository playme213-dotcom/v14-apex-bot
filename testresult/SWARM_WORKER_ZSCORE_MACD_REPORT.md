# Sprint 19 Report: 5m Normalized MACD (Z-Score Histogram) Evaluation

**Specialist:** `oscillator-specialist`  
**Dataset:** 1-Year Continuous SOL/USDT 1-Minute (`SOL_USDT_1m_1year.csv` - 524,161 bars)  
**Execution:** Zero-Lookahead Shifted HTF Filters on 1m Liquidity Sweep Pin Trigger  
**JSON Audit:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ZSCORE_MACD_RESULTS.json`

---

## Executive Summary

Sprint 19 evaluated **Normalized 5m MACD Histogram (Z-Score)** to determine whether detecting extreme statistical overbought expansions ($Z \ge +2.0\sigma$ or $+1.5\sigma$) turning downward improves short entry precision across 524,161 bars.

### Empirical Findings:
1. **Severe Trade Starvation at $Z \ge +2.0\sigma$ (Negative Test Proof):**
   - Requiring the 5m MACD histogram to exceed $+2.0\sigma$ over a rolling 50-bar lookback before turning down starves the strategy of **95% of trades**:
     * Captured only 11 trades alone (9 trades when paired with Fast Stoch 9/3).
     * While Profit Factor reached **1.730** (1x) and Max Drawdown was small (**-7.31%** at 1x), Net PnL was choked to only **+$1,940.31 at 3x** (compared to **+$65,368.58** for TSI or **+$54,478** for Fast Stoch baseline).
2. **Moderate Threshold ($Z \ge +1.5\sigma$) Fails to Compensate:**
   - Relaxing to $+1.5\sigma$ produced 52 trades, but Profit Factor decayed to **1.226 (1x) / 1.121 (3x)** with Net PnL of only **+$2,388.61 (3x)** and Max DD widening to **-34.36% (3x)**.
3. **MACD Z-Score Crossing Below Zero Line Fails (Net Negative at 3x):**
   - Requiring a fresh cross below zero produced negative returns at 3x leverage (**-$352.89**, PF 0.979, DD -49.39%), confirming that crossing the zero line on price MACD acts as a lagging entry trap.
4. **Architectural Conclusion:**
   - **Normalized MACD Z-score is formally rejected.** Dynamic statistical normalization of price momentum fails because sustained bearish trend cascades spend the vast majority of their high-convexity duration below or near zero, never reaching $+2.0\sigma$ overbought spikes.
   - **Raw Volume-Weighted MACD (VW-MACD) Slope $\le 0$** and **5m TSI (13,25) $\le 0$** remain vastly superior, capturing volume impulsion without artificial statistical truncation.

---

## Performance Comparison Matrix (524,161 Bars)

| Setup | Trades | Win Rate | Profit Factor (1x) | Profit Factor (3x) | Net PnL (1.0x) | Net PnL (3.0x) | Max DD (1.0x) | Max DD (3.0x) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fast Stoch Benchmark** | 193 | 64.25% | 1.326 | 1.140 | +$13,750.79 | +$54,478.39 | -22.65% | -59.23% |
| **$Z \ge +2.0\sigma$ Overbought Turning** | 11 | 63.64% | **1.730** | **1.538** | +$744.30 | +$1,940.31 | **-7.31%** | **-21.03%** |
| **$Z \ge +1.5\sigma$ Overbought Turning** | 52 | 61.54% | 1.226 | 1.121 | +$1,431.54 | +$2,388.61 | -11.73% | -34.36% |
| **$Z$-Score Cross Below Zero Line** | 42 | 61.90% | 1.082 | 0.979 | +$453.17 | -$352.89 | -18.05% | -49.39% |
| **$Z$-Score $\le 0$ & Slope $\le 0$** | 114 | 59.65% | 1.204 | 1.082 | +$3,992.06 | +$7,029.15 | -23.66% | -59.94% |
| **Dual: Stoch & $Z \ge +2.0\sigma$ Turn** | 9 | **66.67%** | **1.872** | **1.653** | +$813.73 | +$2,175.90 | **-6.55%** | **-19.05%** |
| **Dual: Stoch & $Z \ge +1.5\sigma$ Turn** | 49 | 63.27% | 1.314 | 1.198 | +$1,922.71 | +$4,115.13 | -11.01% | -32.71% |

---

## Strategy Recommendation for Master Blueprint v6.4

- **Verdict:** REJECT Normalized MACD Z-score gating.
- **Permanent Policy:** Preserve **Dual VW-MACD Slope $\le 0$** + **5m TSI (13,25) $\le 0$** + **5m Fast Stoch (9,3) $K \le D$** as the primary lower-timeframe oscillator engine (+653.69% Net Return, PF 1.692).
