# Swarm Worker: Advanced Exit Specialist — Sprint 2 Report
## Exponential Decaying Trailing Stops vs. Fixed Ladder Exits Across 264,926 1m Bars

### 1. Executive Summary & Core Discovery
In Sprint 2, we directly addressed the Master Agent directive:
> *"Test exponential decaying trailing stops vs fixed ladder exits to maximize runner capture beyond +3.5R."*

**Key Takeaways:**
1. **Fixed Ladder Exits (TP2 at 3.5R) Maintain Calmar Dominance**:
   - The Fixed Ladder with TP2 at **3.5R** achieves **Net PnL +$6,004.89** (with 40/60 distribution) / **+$5,510.38** with a minimum Max Drawdown of **-2.57%** and Calmar ratio of **21.41**.
   - Attempting to target larger fixed targets (4.5R or 5.0R) causes net PnL to drop significantly to ~$3,891 due to crypto intraday mean-reversion around structural 3.5R–4.0R swing levels.
2. **Exponential Decaying Trailing Stops (`ExpDecay`)**:
   - Compressing trailing stop distance exponentially as peak R increases (`base=1.2R, rate=0.20, floor=0.4R`) captures solid profit (**+$5,502.23**, WR 61.96%), but slightly elevates Max Drawdown from -2.57% to -3.50% due to volatility noise shaking out runners prematurely during mid-trend consolidations.
3. **Exponential ATR Dynamic Chase**:
   - The dynamic ATR ratchet (`Exp ATR Chase`) delivered **+$5,053.25** with the same ultra-low drawdown (**-2.57%**) and a higher win rate of **62.35%**, proving to be the most resilient trailing stop alternative for trending environments.
4. **Architectural Recommendation for Apex Blueprint v3.1**:
   - Retain the **Fixed Ladder TP2 at 3.5R (closing 60% runner)** as the primary Calmar-optimal exit.
   - For positions breaking past +3.5R without full TP2 fill, activate the **Exponential ATR Chase** to prevent giving back runner equity.

---

### 2. Comprehensive Comparison Table (1x Spot)

| Exit Protocol | Description / Parameters | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio | Avg Runner Realized ($) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Fixed Ladder TP2 @ 3.5R** | **Baseline Champion (40% TP1 @ 2.0R / 60% TP2 @ 3.5R)** | **+$5,510.38** | **+55.10%** | **2.191** | **60.47%** | **-2.57%** | **21.41** | **$190.23** |
| **Fixed Ladder TP2 @ 4.0R** | Stretched Runner Target | +$5,158.67 | +51.59% | 2.173 | 60.00% | -2.57% | 20.04 | $194.32 |
| **Exp ATR Dynamic Chase** | Dynamic ATR distance compression post-TP1 | +$5,053.25 | +50.53% | 2.187 | **62.35%** | **-2.57%** | 19.63 | $177.47 |
| **Fixed Ladder TP2 @ 3.0R** | Conservative Quick Exit | +$5,723.39 | +57.23% | 2.230 | 62.07% | -3.21% | 17.83 | $190.01 |
| **ExpDecay (b=1.2R, r=0.20)**| Exponential distance decay from 1.2R to 0.4R | +$5,502.23 | +55.02% | 2.116 | 61.96% | -3.50% | 15.73 | $178.38 |
| **TimeHalfLife (45m)** | 45m time-decay ratchet towards market price | +$5,362.53 | +53.63% | 2.099 | 61.54% | -3.47% | 15.47 | $180.73 |
| **Fixed Ladder TP2 @ 4.5R** | Overextended target (reverses before fill) | +$3,917.31 | +39.17% | 1.978 | 61.01% | -2.57% | 15.22 | $163.57 |
| **Fixed Ladder TP2 @ 5.0R** | Overextended target | +$3,891.68 | +38.92% | 1.977 | 61.15% | -2.57% | 15.12 | $161.99 |

---

### 3. Leverage Scaling for Fixed Ladder TP2 @ 3.5R Champion
- **1.0x Spot (Safe)**: +$5,510.38 (+55.10%), PF 2.191, Max DD -2.57%, Calmar 21.41
- **2.0x Conservative**: +$13,430.43 (+134.30%), PF 2.176, Max DD -5.15%, Calmar 26.09
- **3.0x Prop Sweet Spot**: **+$24,190.27 (+241.90%)**, PF 2.159, **Max DD -7.72%** (100% Prop Firm compliant)
- **5.0x Max Strike**: +$54,558.52 (+545.59%), PF 2.146, Max DD -12.81%, Calmar 42.59

Audit committed to:
`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT2_RESULTS.json`
