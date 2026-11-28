# Sprint 13 Report: 5m Commodity Channel Index (CCI 20) Evaluation

**Specialist:** `oscillator-specialist`  
**Dataset:** 1-Year Continuous SOL/USDT 1-Minute (`SOL_USDT_1m_1year.csv` - 524,161 bars)  
**Execution:** Zero-Lookahead Shifted HTF Filters on 1m Liquidity Sweep Pin Trigger  
**JSON Audit:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_5M_CCI_RESULTS.json`

---

## Executive Summary

Sprint 13 evaluated whether the **5m Commodity Channel Index (CCI 20)** effectively captures local counter-trend exhaustion and short entry confirmation across 1 year of continuous 1m data (524,161 bars).

### Key Empirical Findings:
1. **CCI Crossing Below -50 Underperforms:**
   - Waiting for CCI to cross below -50 significantly lags the liquidity sweep pin rejection. It produced only 57 trades with a Net PnL of **+$2,165.30 (3x)** and Profit Factor of **1.331** (WR 61.40%), lagging the baseline Fast Stoch (9,3) benchmark (+$16,729.61 at 3x, PF 1.450).
2. **CCI Overbought Turning (>100) Discovered as Elite Purity Filter:**
   - Requiring the previous 5m bar to have been in extreme overbought territory ($CCI > 100$) before turning down produced **exceptional purity**:
     - **Profit Factor:** **1.813** (1x) / **1.723** (3x)
     - **Win Rate:** **72.15%** across 79 trades
     - **Max Drawdown:** Only **-5.87%** (1x) / **-13.28%** (3x)
     - **Net PnL (3x):** **+$8,324.35** (+83.24%)
     - **Net PnL (5x):** **+$12,881.30** (+128.81%)
3. **CCI Crossing Below Zero Line (Sniper Mode):**
   - $CCI \le 0 \land CCI_{t-1} > 0$ also generated high purity: **PF 1.808 (1x) / 1.771 (3x)**, **WR 70.77%**, Max DD **-7.64% (1x)**.
4. **Dual Confluence with Fast Stoch (9,3) & Deep Negative CCI Zone ($CCI \le -50$):**
   - Requiring $CCI \le -50$ while entering shorts acts as a severe lagging/oversold trap: Win Rate drops to 53.49% and PnL turns negative (-$191.13 at 3x, DD -29.60%). Entering shorts when 5m CCI is already below -50 chases exhausted momentum.

---

## Comprehensive Performance Matrix

| Metric | Fast Stoch Benchmark | CCI Cross Below -50 | CCI Cross Below 0 | CCI Overbought (>100) Turning | Stoch & CCI Cross Below -50 | Stoch & CCI <= -50 (Bearish Zone) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Trades** | 188 | 57 | 65 | 79 | 54 | 86 |
| **Win Rate** | 64.36% | 61.40% | 70.77% | **72.15%** | 59.26% | 53.49% |
| **Profit Factor (1x)** | 1.501 | 1.359 | 1.808 | **1.813** | 1.235 | 1.009 |
| **Profit Factor (3x)** | 1.450 | 1.331 | 1.771 | **1.723** | 1.206 | 0.985 |
| **Net PnL (1x)** | +$5,800.70 | +$972.31 | +$2,200.64 | **+$3,167.28** | +$628.20 | +$47.82 |
| **Net PnL (3x)** | +$16,729.61 | +$2,165.30 | +$5,504.59 | **+$8,324.35** | +$1,303.16 | -$191.13 |
| **Net PnL (5x)** | +$27,339.88 | +$2,952.03 | +$8,223.36 | **+$12,881.30** | +$1,671.20 | -$576.78 |
| **Max DD (1x)** | -8.16% | -7.64% | -7.64% | **-5.87%** | -7.64% | -13.46% |
| **Max DD (3x)** | -18.20% | -17.13% | -17.13% | **-13.28%** | -17.13% | -29.60% |
| **Max DD (5x)** | -25.14% | -23.73% | -23.73% | **-18.55%** | -23.73% | -40.31% |

---

## Architectural & Strategic Takeaways

1. **Overbought Reversal Confirmation > Oversold Threshold Confirmation:**
   - Confirming that the market reached statistically extreme overbought conditions ($CCI > 100$) on the 5m timeframe before rolling over filters out low-conviction chop while preserving optimal entry location.
   - Result: Highest win rate (72.15%) and lowest maximum drawdown (-5.87% at 1x, -13.28% at 3x) among single-indicator oscillator setups.
2. **Never Short Into $CCI \le -50$:**
   - Once 5m CCI is already below -50, mean-reversion risk rises sharply on 1m liquidity sweeps, turning the trade into an oversold continuation trap (PF dropped to 1.009, DD doubled to -13.46%).
3. **Recommendation:**
   - For high-frequency compounding, maintain **Dual VW-MACD + Fast Stoch (9,3)** (+302.3% PnL).
   - For ultra-strict prop-firm / institutional low-drawdown profiles, deploy **5m CCI Overbought Turning (>100)** (72.15% WR, PF 1.813, Max DD -5.87%).
