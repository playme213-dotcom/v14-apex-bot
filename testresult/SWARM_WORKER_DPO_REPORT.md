# Sprint 12 Evaluation: 5m Detrended Price Oscillator (DPO 20) Audit
## Cycle Peak Isolation Analysis Across 524,161 Continuous 1-Minute Bars (1 Full Year)

---

### Executive Summary

In response to Master Directive #108, we evaluated the **5m Detrended Price Oscillator (DPO 20)**:
$$\text{DPO}_t = \text{Close}_{t - (N/2 + 1)} - \text{SMA}_N(\text{Close})_t \quad (N=20)$$
tested across 524,161 1m bars to determine if cycle displacement zero-line rejections provide superior entry timing compared to price oscillators.

### Quantitative Comparison Matrix (524,161 Continuous 1m Bars)

| Setup Architecture | DPO Condition | Trades | Win Rate | Net PnL (1x) | Net PnL (3x) | Profit Factor (3x) | Max DD (1x) | Max DD (3x) | Evaluation |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **Fast Stoch (9,3) Benchmark** | **$K \le D$** | **188** | **64.36%** | **+$5,800.70** | **+$16,729.61** | **1.450** | **-8.16%** | **-18.20%** | **Alpha Compounding Champion** |
| **DPO Cross Below Zero Line** | **$\text{DPO} \le 0$ Cross** | **71** | **69.01%** | **+$3,316.06** | **+$8,841.89** | **1.747** | **-8.16%** | **-18.19%** | **High-Purity Sniper (PF 1.747)** |
| DPO Positive Turning Alone | $\text{DPO} \ge 0$ & Slope $\le 0$ | 67 | 62.69% | +$157.68 | +$200.78 | 1.029 | -8.37% | -19.16% | Lagging Peak Recognition |
| Dual Stoch & DPO Positive Turning | Both Active | 56 | 60.71% | +$29.83 | -$86.46 | 0.986 | -8.96% | -20.22% | Signal Destruction |
| DPO Extreme Overbought ($>0.25$) | DPO $\ge 0.25$ | 0 | 0.00% | $0.00 | $0.00 | 0.000 | 0.00% | 0.00% | Unreachable Extreme |

---

### Key Mechanistic Discoveries

1. **DPO Zero-Line Crossing is a High-Precision Sniper Trigger (69.01% Win Rate, PF 1.747):**
   - Requiring the 5m DPO to cross below the zero line ($\text{DPO} \le 0$) isolates the exact moment when intermediate cycle momentum rolls from premium into discount.
   - This elevates the **Profit Factor to 1.747** and pushes the Win Rate to **69.01%** across 71 trades, yielding **+$8,841.89 Net PnL at 3.0x** while holding Max Drawdown to strictly **-8.16% at 1.0x** and **-18.19% at 3.0x**.

2. **DPO Positive Turning Over-Filters Runners:**
   - Attempting to short when DPO is above zero and turning down degrades Net PnL to nearly breakeven (+0.3% return), because strong crypto trends push DPO negative almost immediately upon breakdown initiation; waiting for an above-zero rollover catches chop instead of clean directional flushes.

3. **Master Blueprint Recommendation for Apex v6.3:**
   - **Compounding Standard:** Fast Stoch (9,3) $K \le D$ $\to$ +$16,729.61 at 3x, 188 trades.
   - **Prop Firm Ultra-Purity Preset:** DPO (20) Zero-Line Cross Down $\to$ **PF 1.747, Win Rate 69.01%, Max DD -8.16% (1x) / -18.19% (3x)**.

Full audit committed to: [`SWARM_WORKER_DPO_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DPO_RESULTS.json).
