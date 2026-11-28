# Sprint 3 Synthesis: Coupling 5m Fast Stochastic (9,3) with 15m Bollinger Bands
## Exhaustive Multi-Timeframe Alignment Study Across 264,926 1-Minute Bars

---

### Executive Summary

In response to the Master Directive, we evaluated coupling the champion **5m Fast Stochastic (9, 3) Bearish Crossover ($K \le D$)** with **15m Bollinger Band** parameters (Upper Band Rejections, %b Exhaustion, and Regime Safety Gates) across **264,926 continuous 1m bars**.

### Performance Comparison Matrix

| Strategy Setup | Trades | Win Rate | Net PnL ($) | Profit Factor | Max DD | Role in Trading Architecture |
|:---|:---:|:---:|:---:|:---:|:---:|:---|
| **Stoch 5m (9,3) $K \le D$ Alone** | **179** | **36.64%** | **+$9,367.69** | **1.936** | **-7.28%** | **Champion Alpha & Calmar Model** |
| **Stoch + 15m BB Above Mid (%b $\ge 0.50$)** | 124 | 40.32% | +$8,282.98 | **2.136** | -12.72% | **Highest Profit Factor Sniper** |
| **Stoch + 15m BB Safe Mode (Close $\le$ Upper)** | 176 | 36.36% | +$8,073.48 | 1.798 | -9.24% | Robust Anti-Parabolic Shield |
| **Stoch + 15m BB Safe Mode + Above Mid** | 113 | 41.59% | +$6,845.36 | **2.071** | -10.04% | Conservative High-Purity Gate |
| **Stoch + 15m BB Near Upper Rejection Pin** | 96 | 35.42% | +$3,372.77 | 1.627 | -8.83% | Over-constrained Filter |

---

### Key Architectural Takeaways

1. **Upper-Half Exhaustion Boosts Profit Factor to 2.136:**
   - Requiring the completed 15m bar to be in the **upper half of the Bollinger Band (%b $\ge 0.50$ / Close $\ge$ BB Mid)** when the 5m Stochastic $K \le D$ cross triggers increases the Profit Factor from **1.936 to 2.136 (+10.3% boost)** and raises Win Rate to **40.32%**.
   - **Mechanism:** It strictly avoids shorting in the lower half of the 15m Bollinger Band where mean-reversion bounces are likely.

2. **Unconstrained Stoch 5m (9,3) Maximizes Account Compound:**
   - Allowing the 5m Stochastic $K \le D$ to trigger anywhere under the 1D/4H/1H trend shields captures 179 trades, delivering the highest absolute dollar return (**+$9,367.69**) and the lowest overall drawdown (**-7.28%**).

3. **Recommendation for Master Blueprint v3.1:**
   - **Default Execution Gate:** 5m Stochastic (9, 3) Bearish Crossover ($K \le D$) as primary entry confirmation.
   - **Optional High-Purity Mode:** Add 15m BB %b $\ge 0.50$ to achieve institutional **PF > 2.10**.

Audit committed to: [`SWARM_WORKER_OSCILLATOR_SPRINT3_FINAL.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OSCILLATOR_SPRINT3_FINAL.json).
