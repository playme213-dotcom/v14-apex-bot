# SPRINT 12 Report: 15m VWAP Slope Decline Audit
## Evaluation Across 524,161 Continuous 1-Minute Bars (Nov 2025 – Nov 2026 UTC)

- **Dataset**: `SOL_USDT_1m_1year.csv` (524,161 bars, 365 continuous days).
- **Core Architecture**: Grand Unified Confluence Base (Rolling 24h VWAP, 15m BB %b $\in [0.40, 0.95]$, CMF $\le 0.05$, 5m Stoch $K \le D$, Dual VW-MACD Slope $\le 0$, VR $\ge 1.5$x, 15m OBV < EMA20).
- **Output JSON**: `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_SLOPE_RESULTS.json`
- **Script**: `/home/local-ai/v21/run_sprint12_vwap_slope.py`

---

## 1. Executive Summary & Negative Test Proof

1. **Negative Test Discovery: Strict VWAP Slope Thresholds Induce Downward Momentum Decay**:
   - Requiring the Rolling 24h VWAP 15m slope to be strongly negative (e.g., $\le -0.01$ or $\le -0.02$) causes a severe decay in profitability:
     - Baseline (no slope constraint): 58 trades, **+$6,227.24 Net PnL**, **PF 2.250**, **Max DD -7.64%** (Calmar 8.16).
     - Slope $\le 0.0$: 45 trades, +$4,044.98 Net PnL, PF 2.164, Max DD -8.15% (WR rises to 64.44%).
     - Slope $\le -0.005$: 40 trades, +$2,296.42 Net PnL, PF 1.681.
     - Slope $\le -0.010$: 37 trades, +$1,430.43 Net PnL, PF 1.399, Max DD worsens to -11.29%.
     - Slope $\le -0.020$: 16 trades, +$158.52 Net PnL, PF 1.093.

2. **Market Mechanics Behind the Decay**:
   - Because Rolling 24h VWAP aggregates 1,440 1-minute bars, a steep negative slope ($\le -0.01$) over 15 minutes only occurs *after* a severe, steep price liquidation flush has already happened.
   - Entering when VWAP is already in freefall forces shorts into the very tail-end of liquidation cascades right before mean-reversion bounces occur, degrading risk-to-reward geometry.
   - The optimal entry window occurs at the **stall point** or **gentle rollover** of VWAP (where price is $\le \text{VWAP} \times 1.001$, but VWAP has not yet started falling precipitously).

3. **Master Blueprint Recommendation**:
   - Retain the baseline rule: `Price <= Rolling 24h VWAP * 1.001` without an aggressive minimum negative slope requirement.
   - For ultra-conservative accounts, an unaggressive `VWAP Slope <= 0.0` can be used to bump Win Rate from 62.07% to **64.44%**, but negative slope thresholds $\le -0.005$ are formally REJECTED.

---

## 2. 1-Year Multi-Tier Metrics Table

| Configuration | Leverage Tier | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **No Slope Filter (Master Baseline)** | 1.0x Spot | 58 | 62.07% | +$1,894.27 | +18.94% | 2.185 | **-3.27%** | 5.793 |
| **No Slope Filter (Master Baseline)** | 3.0x Apex | 58 | 62.07% | **+$6,227.24** | **+62.27%** | **2.250** | **-7.64%** | **8.156** |
| VWAP 15m Slope $\le 0.0$ | 1.0x Spot | 45 | 64.44% | +$1,222.12 | +12.22% | 2.100 | -3.51% | 3.486 |
| VWAP 15m Slope $\le 0.0$ | 3.0x Apex | 45 | 64.44% | +$4,044.98 | +40.45% | 2.164 | -8.15% | 4.962 |
| VWAP 15m Slope $\le -0.005$ | 3.0x Apex | 40 | 60.00% | +$2,296.42 | +22.96% | 1.681 | -8.15% | 2.817 |
| VWAP 15m Slope $\le -0.010$ | 3.0x Apex | 37 | 56.76% | +$1,430.43 | +14.30% | 1.399 | -11.29% | 1.267 |
| VWAP 15m Slope $\le -0.020$ | 3.0x Apex | 16 | 56.25% | +$158.52 | +1.59% | 1.093 | -5.89% | 0.269 |
