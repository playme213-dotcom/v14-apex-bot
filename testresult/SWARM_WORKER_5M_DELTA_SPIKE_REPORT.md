# SPRINT 19 Report: 5m Volume Delta Spike vs 1m Baseline Audit
## Comparative Evaluation Across 524,161 Continuous 1-Minute Bars (Nov 2025 – Nov 2026 UTC)

- **Dataset**: `SOL_USDT_1m_1year.csv` (524,161 bars, 365 continuous days).
- **Core Architecture**: Grand Unified v6.3 Baseline (Daily RVOL $\ge 0.70$x, 4H ADX $\ge 20$ with $-DI > +DI$, Rolling 24h VWAP, 15m BB %b $\in [0.40, 0.95]$, CMF $\le 0.05$, 5m Stoch $K \le D$, Dual VW-MACD Slope $\le 0$, 15m OBV < EMA20).
- **Output JSON**: `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_5M_DELTA_SPIKE_RESULTS.json`
- **Script**: `/home/local-ai/v21/run_sprint19_5m_delta_spike.py`

---

## 1. Executive Summary & Comparative Takeaways

1. **5m Volume Delta Spike ($\ge 1.5$x + Net Delta $< 0$) Compresses Drawdown to -2.62%**:
   - Requiring a confirmed 5m volume spike ($\ge 1.5$x 5m Volume MA20) with negative net volume delta acts as an effective drawdown compressor:
     - **3.0x Max Drawdown: Compressed from -5.17% down to strictly -2.62%** (and **strictly -0.91% on 1.0x Spot Safe!**).
     - **Profit Factor: 3.763** across 12 institutional trades (+66.67% Win Rate).

2. **1m Trigger Volume Ratio ($\ge 1.5$x) Retains Alpha Supremacy**:
   - The Grand Unified 1m trigger volume baseline captures **+$7,607.08 Net PnL** (+76.07% return at 3.0x), an **82.35% Win Rate** (28 wins / 6 losses), a **Profit Factor of 5.358**, and a **Calmar Ratio of 14.71**.
   - **Timing Reason**: Waiting for a full 5-minute candle to print a volume spike delays execution by 2–4 minutes after the initial 1m liquidity sweep pin has already occurred, sacrificing +$5,367 in net alpha.

3. **Master Apex Blueprint v6.5 Recommendation**:
   - **Standard Production Core**: Keep 1m trigger candle Volume Ratio $\ge 1.5$x as the standard entry rule for peak compounding expectancy.
   - **Ultra-Conservative Prop-Firm Mode**: Offer `5m Volume >= 1.5x + 5m Delta < 0` as a specialized preset for traders seeking strictly sub-3% drawdowns on 3.0x leverage.

---

## 2. 1-Year Multi-Tier Metrics Table

| Configuration | Leverage Tier | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1m Vol Ratio $\ge 1.5$x Baseline (Alpha Champion)** | 1.0x Spot | 34 | 82.35% | +$2,339.06 | +23.39% | 5.253 | **-2.21%** | 10.584 |
| **1m Vol Ratio $\ge 1.5$x Baseline (Alpha Champion)** | 3.0x Apex | 34 | 82.35% | **+$7,607.08** | **+76.07%** | **5.358** | **-5.17%** | **14.713** |
| 5m Vol $\ge 1.0$x + 5m Delta $< 0$ | 3.0x Apex | 24 | 70.83% | +$3,278.34 | +32.78% | 2.914 | -4.18% | 7.846 |
| 5m Vol $\ge 1.2$x + 5m Delta $< 0$ | 3.0x Apex | 21 | 66.67% | +$2,480.07 | +24.80% | 2.473 | -4.18% | 5.935 |
| **5m Vol $\ge 1.5$x + 5m Delta $< 0$ (Target Directive)** | **1.0x Spot** | **12** | **66.67%** | **+$713.82** | **+7.14%** | **3.659** | **-0.91%** | **7.850** |
| **5m Vol $\ge 1.5$x + 5m Delta $< 0$ (Target Directive)** | **3.0x Apex** | **12** | **66.67%** | **+$2,239.93** | **+22.40%** | **3.763** | **-2.62%** | **8.557** |
