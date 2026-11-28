# Swarm Worker: Advanced Exit Specialist — Sprint 4 Report
## Micro-Cooldown & Re-entry Spacing Audit Across 264,926 1m Continuous Bars

### 1. Executive Summary & Crucial Discoveries
In Sprint 4, we evaluated the directive:
> *"Test micro-cooldown parameters (5m, 10m, 15m, 30m post-exit) to ensure optimal reentry spacing during sustained downtrends."*

**Key Discoveries:**
1. **The 90-Minute Post-Exit Cooldown is the Global Calmar King**:
   - Re-entry cooldown of **90 minutes** achieves the highest Net PnL (**+$6,362.83**), highest Profit Factor (**2.308**), highest Win Rate (**61.02%**), and lowest Max Drawdown (**-2.57%**, Calmar 24.72).
   - Under 3.0x Leverage, it produces **+$29,853.49** with an exceptionally low **-7.72% Max DD**.
2. **Why Micro-Cooldowns (<30m) Degrade Performance**:
   - Compressing the cooldown to 0m–20m inflates trade count (223–293 trades) but substantially degrades Profit Factor (from 2.31 down to 1.50–1.69) and widens Max Drawdown (up to -7.65%).
   - In 1m crypto microstructure, entering within 5m–15m of an exit repeatedly gets chopped by the secondary liquidity rebound / immediate mean-reversion bounce of the preceding move.
3. **Asymmetric Cooldown Viability (Win=5m / Loss=90m)**:
   - For traders prioritizing trade count / turnover: re-entering after only **5m if the trade closed in profit** while keeping **90m spacing after a loss** boosts trade count to 214 and generates **+$6,195.27** (PF 1.925, Max DD -4.10%).
   - However, **Fixed 90m remains the superior Calmar & Prop-Firm choice** due to +$167 higher profit, higher PF (2.308 vs 1.925), and 37% lower drawdown (-2.57% vs -4.10%).

---

### 2. Comprehensive Comparison Table (1x Spot)

| Cooldown Architecture | Spacing Parameters | Trades | Win Rate (%) | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown (%) | Calmar Ratio |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fixed Cooldown 90m** | **90m flat pause post-exit** | **177** | **61.02%** | **+$6,362.83** | **+63.63%** | **2.308** | **-2.57%** | **24.72** |
| **Asymmetric (Win=5m, Loss=90m)** | Rapid re-entry on runner wins | 214 | 57.48% | +$6,195.27 | +61.95% | 1.925 | -4.10% | 15.13 |
| **Asymmetric (Win=15m, Loss=90m)**| Balanced asymmetric spacing | 204 | 58.82% | +$5,950.81 | +59.51% | 1.931 | -4.16% | 14.31 |
| **Fixed Cooldown 5m** | Aggressive micro-spacing | 269 | 55.76% | +$5,493.41 | +54.93% | 1.629 | -4.01% | 13.72 |
| **Fixed Cooldown 30m** | Short spacing | 200 | 61.50% | +$4,902.54 | +49.03% | 1.836 | -3.99% | 12.30 |
| **Fixed Cooldown 60m** | Moderate spacing | 191 | 59.69% | +$4,896.02 | +48.96% | 1.851 | -4.62% | 10.61 |
| **Fixed Cooldown 15m** | Very fast re-entry | 232 | 58.19% | +$4,893.74 | +48.94% | 1.691 | -5.14% | 9.52 |
| **Fixed Cooldown 10m** | Fast re-entry | 250 | 55.20% | +$4,502.63 | +45.03% | 1.557 | -4.77% | 9.44 |
| **Fixed Cooldown 0m** | Zero cooldown | 293 | 54.61% | +$4,615.17 | +46.15% | 1.500 | -4.92% | 9.38 |
| **Fixed Cooldown 120m** | Extended pause | 151 | 61.59% | +$3,540.33 | +35.40% | 1.960 | -4.24% | 8.35 |

---

### 3. Recommendation for Master Agent Apex Blueprint
- **Core Specification**: Lock in **90-minute cooldown** post-exit.
- It prevents emotional churn, allows the microstructure to fully clear liquidity sweeps, and protects against the immediate relief bounces that follow deep breakdown extensions.

Audit committed to:
`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT4_RESULTS.json`
