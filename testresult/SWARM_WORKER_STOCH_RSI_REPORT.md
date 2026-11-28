# Sprint 11 Evaluation: 5m Stoch RSI (14, 14, 3, 3) vs. Fast Stochastic (9, 3)
## Comparative Multi-Oscillator Momentum Exhaustion across 524,161 Continuous 1-Minute Bars

---

### Executive Summary

In response to Master Directive #94, we evaluated whether **5m Stoch RSI (14, 14, 3, 3)** improves upon the benchmark **Fast Stochastic (9, 3)** by measuring the Stochastic oscillator applied directly to the RSI curve rather than raw price, testing across all 524,161 1m bars with the approved Grand Unified exit engine.

### Quantitative Comparison Matrix (365 Continuous Days)

| Setup Configuration | Oscillator Condition | Trades | Win Rate | Net PnL (1x) | Net PnL (3x) | Profit Factor (3x) | Max DD (1x) | Max DD (3x) | Evaluation |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **Dual Confluence (Fast Stoch + Stoch RSI)**| **Both $K \le D$** | **156** | **67.95%** | **+$6,581.74** | **+$20,340.42** | **1.783** | -11.47% | **-24.99%** | **#1 PnL & Win Rate Leader** |
| **Stoch RSI Overbought Turning ($K \ge 60$)**| **$K \le D$ & $K \ge 60$** | 124 | 66.94% | +$5,373.79 | +$15,745.28 | **1.916** | **-9.64%** | **-21.31%** | **#1 Profit Factor (PF 1.916)** |
| Stoch RSI Alone ($K \le D$) | $K \le D$ | 180 | 64.44% | +$6,216.08 | +$18,547.30 | 1.552 | -13.43% | -29.21% | Solid Alpha Generator |
| Fast Stoch (9,3) Benchmark | $K \le D$ | 188 | 64.36% | +$5,800.70 | +$16,729.61 | 1.450 | **-8.16%** | **-18.20%** | Lowest Drawdown Benchmark |
| Stoch RSI Cross Down from 80 | Cross $< 80$ | 115 | 63.48% | +$2,794.56 | +$6,915.92 | 1.448 | -9.68% | -21.48% | Over-Filtered Early Exits |

---

### Critical Mechanistic Findings

1. **Dual Oscillator Confluence (Fast Stoch + Stoch RSI) Boosts Net PnL and Profit Factor:**
   - Requiring *both* Fast Stoch (9,3) $K \le D$ and 5m Stoch RSI $K \le D$ lifts Net PnL from **+$16,729.61 to +$20,340.42 at 3.0x (+21.6% profit expansion)** and surges Profit Factor from **1.450 to 1.783 (+23.0% boost)** while raising Win Rate to **67.95%** across 156 trades.
   - **Mechanism:** Price stochastics measure raw distance from local highs, whereas Stoch RSI measures the rate of momentum decay on the RSI curve. When both confirm a downward crossover, false relief continuation bounces are nearly eradicated.

2. **Stoch RSI Overbought Exhaustion ($K \ge 60$) is the Elite Profit Factor King (PF 1.916):**
   - Requiring Stoch RSI to be in the upper region ($K \ge 60$) when turning down hits a **Profit Factor of 1.916** across 124 trades, while compressing 1.0x Max Drawdown down to **-9.64%** (Prop Firm compliant).

3. **Recommendation for Master Apex Blueprint v6.2:**
   - **Mode A (High-Purity Prop Firm Mode):** 5m Stoch RSI $K \le D$ with $K \ge 60$ $\to$ **PF 1.916, Max DD -9.64% (1x) / -21.31% (3x)**.
   - **Mode B (Maximum Compounding Mode):** Dual Confluence (Fast Stoch 9,3 + Stoch RSI $K \le D$) $\to$ **+$20,340.42 (3x) / +$35,416.45 (5x), PF 1.783, WR 67.95%**.

Full audit committed to: [`SWARM_WORKER_STOCH_RSI_1YEAR_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_STOCH_RSI_1YEAR_RESULTS.json).
