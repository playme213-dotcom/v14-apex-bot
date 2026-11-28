# SPRINT 17 Report: 15m Taker Sell Volume Absorption Ratio Audit
## Analysis Across 524,161 Continuous 1-Minute Bars (Nov 2025 – Nov 2026 UTC)

- **Dataset**: `SOL_USDT_1m_1year.csv` (524,161 bars, 365 continuous days).
- **Core Architecture**: Grand Unified v6.3 Baseline (Daily RVOL $\ge 0.70$x, 4H ADX $\ge 20$ with $-DI > +DI$, Rolling 24h VWAP, 15m BB %b $\in [0.40, 0.95]$, CMF $\le 0.05$, 5m Stoch $K \le D$, Dual VW-MACD Slope $\le 0$, VR $\ge 1.5$x, 15m OBV < EMA20).
- **Output JSON**: `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_TAKER_ABSORPTION_RESULTS.json`
- **Script**: `/home/local-ai/v21/run_sprint17_taker_absorption.py`

---

## 1. Executive Summary & Microstructure Insights

1. **The 60% Taker Sell Climax Boundary (Zero Trades Above 60%)**:
   - Across all 524,161 bars under confirmed 4H downtrends, there were **0 trades** that printed a 15m Taker Sell Volume $\ge 60\%$.
   - **Market Mechanics**: Because crypto perpetual futures have continuous two-sided liquidity wicking, a full 15-minute bar almost never maintains $\ge 60\%$ aggressive market selling unless it is an ultra-rare catastrophic liquidation wick (which is already filtered out by our Daily ATR $\le 1.25$x circuit breaker).

2. **The 55% Taker Sell Sweet Spot (90.00% Win Rate)**:
   - Requiring 15m Taker Sell Volume $\ge 55\%$ captures 10 high-conviction institutional dumps:
     - **Win Rate: 90.00% (9 Wins / 1 Loss across 365 days)**.
     - **Profit Factor: 5.817**.
     - **Max Drawdown: Slashed to strictly -2.21% ON 3.0X LEVERAGE (and -0.76% on 1.0x Spot!)**.

3. **Baseline Compounding Superiority**:
   - The unconstrained Grand Unified Baseline (34 trades, 82.35% Win Rate, +$7,607.08 Net PnL, PF 5.358, Max DD -5.17%, Calmar 14.71) remains the optimal compounding champion.
   - `Taker Sell Volume >= 55%` serves as an ultra-pure prop-firm preservation filter when strict sub-3% drawdowns are required.

---

## 2. 1-Year Multi-Tier Metrics Table

| Configuration | Leverage Tier | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Grand Unified Baseline (No Taker Constraint)** | 1.0x Spot | 34 | 82.35% | +$2,339.06 | +23.39% | 5.253 | **-2.21%** | 10.584 |
| **Grand Unified Baseline (No Taker Constraint)** | 3.0x Apex | 34 | 82.35% | **+$7,607.08** | **+76.07%** | **5.358** | **-5.17%** | **14.713** |
| Taker Sell Volume $\ge 50\%$ | 1.0x Spot | 24 | 79.17% | +$1,787.27 | +17.87% | 4.672 | -1.95% | 9.177 |
| Taker Sell Volume $\ge 50\%$ | 3.0x Apex | 24 | 79.17% | +$5,633.56 | +56.34% | 4.769 | -4.56% | 12.348 |
| **Taker Sell Volume $\ge 55\%$ (Confirmed Dump)** | **1.0x Spot** | **10** | **90.00%** | **+$334.82** | **+3.35%** | **5.748** | **-0.76%** | **4.405** |
| **Taker Sell Volume $\ge 55\%$ (Confirmed Dump)** | **3.0x Apex** | **10** | **90.00%** | **+$1,064.00** | **+10.64%** | **5.817** | **-2.21%** | **4.817** |
| Taker Sell Volume $\ge 60\%$ (Climax Boundary) | All Tiers | 0 | N/A | $0.00 | 0.00% | N/A | 0.00% | 0.000 |
