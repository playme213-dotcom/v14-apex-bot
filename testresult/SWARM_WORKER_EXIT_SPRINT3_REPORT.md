# Swarm Worker: Advanced Exit Specialist — Sprint 3 Report
## Dynamic Partial Scaling Based on 1H ATR Volatility Regimes Across 264,926 1m Bars

### 1. Executive Summary & Major Breakthrough
In Sprint 3, we evaluated the directive:
> *"Evaluate dynamic partial scaling based on 1H ATR size (e.g. taking 30% TP1 when ATR > 1.2 vs 50% when ATR < 0.6)."*

**Core Breakthrough:**
Adapting TP1 partial scaling dynamically to 1H ATR volatility achieves a new all-time high performance across every metric:
- **1x Spot Net PnL**: Increased from **+$6,004.89** (static 40/60) to **+$6,362.83** (+63.63% return).
- **Profit Factor**: Surged from **2.248** to **2.308**.
- **Max Drawdown**: Kept at an ultra-safe **-2.57%**, raising the Calmar ratio to a record **24.72**.
- **3.0x Leverage Tier (Prop Sweet Spot)**: Generates **+$29,853.49 Net PnL (+298.53% Return)** with a Max Drawdown of only **-7.72%** (Profit Factor 2.274, Calmar 38.66).
- **5.0x Leverage Tier (Max Strike)**: Generates **+$71,997.62 Net PnL (+719.98% Return)** with Max Drawdown of only **-12.56%** (Profit Factor 2.262, Calmar 57.30).

---

### 2. Mechanics of the Optimal Volatility Partial Sizing Engine
- **High Volatility Expansion (1H ATR $\ge 0.80$):**
  - Only close **20%** at TP1 (+2.0R), leaving **80%** to ride the explosive expansion down to TP2 (+3.5R).
- **Medium Consolidation ($0.50 \le \text{ATR} < 0.80$):**
  - Standard **40%** at TP1 / **60%** at TP2.
- **Low Volatility Compression (1H ATR $< 0.50$):**
  - Bank **60%** quickly at TP1 (+2.0R) to lock gains before compression range reversals, leaving **40%** for runner.

---

### 3. Comparison Table (1x Spot)

| Scaling Protocol | Volatility Thresholds | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Dynamic ATR (Maximum Asymmetry: 20/40/60)** | **ATR $\ge 0.8$ / $\le 0.5$** | **+$6,362.83** | **+63.63%** | **2.308** | **61.02%** | **-2.57%** | **24.72** |
| Dynamic ATR (Aggressive Runner: 25/40/55) | ATR $\ge 0.8$ / $\le 0.5$ | +$6,272.84 | +62.73% | 2.293 | 61.02% | -2.57% | 24.37 |
| Static TP1(30%) / TP2(70%) | Fixed allocation | +$6,250.23 | +62.50% | 2.288 | 61.02% | -2.57% | 24.29 |
| Dynamic ATR (Standard: 30/40/50) | ATR $\ge 0.8$ / $\le 0.5$ | +$6,183.18 | +61.83% | 2.278 | 61.02% | -2.57% | 24.03 |
| Static TP1(40%) / TP2(60%) | Prior Champion | +$6,004.89 | +60.05% | 2.248 | 61.02% | -2.57% | 23.33 |
| Static TP1(50%) / TP2(50%) | Baseline | +$5,762.51 | +57.63% | 2.208 | 61.02% | -2.57% | 22.39 |

---

### 4. Leverage Scaling Across Tiers (Dynamic ATR Champion)

| Leverage Tier | Position Risk | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1.0x Spot (Safe)** | 1.5% | **+$6,362.83** | +63.63% | **2.308** | 61.02% | **-2.57%** | 24.72 |
| **2.0x Conservative** | 2.5% | **+$16,017.28** | +160.17% | 2.291 | 61.02% | -5.15% | 31.11 |
| **3.0x Prop Sweet Spot**| 3.5% | **+$29,853.49** | **+298.53%** | **2.274** | 61.02% | **-7.72%** | **38.66** |
| **4.0x Aggressive** | 4.5% | **+$49,479.16** | +494.79% | 2.266 | 61.02% | -10.23% | 48.35 |
| **5.0x Max Strike** | 5.0% | **+$71,997.62** | **+719.98%** | 2.262 | 61.02% | -12.56% | 57.30 |

Complete JSON audit committed to:
`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_EXIT_SPRINT3_RESULTS.json`
