# Sprint 9 Synthesis: Fast & Dual-Frequency Volume-Weighted MACD (VW-MACD)
## Multi-Timeframe Velocity Study across 524,161 Continuous 1-Minute Bars (1 Full Year)

---

### Executive Summary

In execution of Master Directive #57, we evaluated whether **faster volume-weighted MACD momentum response times** (Fast $8/17/9$ vs Standard $12/26/9$) or a **Dual-Frequency Confluence** could capture breakdown expansions with lower noise and higher Calmar efficiency across 524,161 continuous 1m bars.

### Quantitative Comparison Matrix (365 Days)

| Setup Architecture | Fast/Std Settings | Trades | Win Rate | Net PnL (1x) | Net PnL (3x) | Profit Factor (3x) | Max DD (1x) | Max DD (3x) | Calmar (3x) |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Dual Fast + Std Slope $\le 0$** | **Both (8,17) & (12,26)** | **217** | **69.12%** | **+$9,103.24** | **+$30,229.63** | **1.793** | **-12.48%** | **-27.03%** | **11.18** |
| Standard VW-MACD | $(12, 26, 9)$ | 219 | 68.95% | +$8,832.28 | +$28,896.27 | 1.773 | -13.79% | -29.58% | 9.77 |
| Fast VW-MACD | $(8, 17, 9)$ | 228 | 67.11% | +$8,613.41 | +$27,536.36 | 1.689 | **-9.90%** | **-22.23%** | **12.39** |
| Ultra-Fast VW-MACD | $(5, 13, 6)$ | 231 | 67.10% | +$6,038.30 | +$16,779.34 | 1.467 | -10.92% | -24.19% | 6.94 |

---

### Key Discoveries & Recommendations

1. **Dual Fast + Standard Momentum Slope Sets the Global All-Time Apex Peak:**
   - Requiring *both* the Fast $(8, 17, 9)$ and Standard $(12, 26, 9)$ volume-weighted histogram slopes to be non-positive ($\le 0$) lifts Net PnL to **+$30,229.63 (+302.30% Net Return at 3x)** and pushes 5x return to **+$54,706.27 (+547.06%)**.
   - Win Rate surges to **69.12%** across 217 trades, while Profit Factor climbs to an institutional **1.793**.
   - 1x Drawdown is compressed down to **-12.48%** (and -27.03% at 3x).

2. **Fast $(8, 17, 9)$ Alone is the Pure Drawdown Shield (-9.90% Max DD at 1x):**
   - For ultra-strict prop accounts seeking sub-10% drawdown at 1.0x, Fast $(8, 17, 9)$ alone achieves a **-9.90% Max DD** and a **Calmar ratio of 12.39** while delivering +$27,536.36 at 3.0x.

3. **Ultra-Fast $(5, 13, 6)$ Over-Trades on Micro Noise:**
   - Accelerating down to $(5, 13, 6)$ introduces false reversals, dropping Net PnL to +$16.7k (3x) and degrading Profit Factor to 1.467.

### Recommendation for Apex Master Blueprint v5.1
- **Standard Champion:** Deploy **Dual Fast + Standard Slope Confluence** as the primary lower-timeframe momentum gate.

Full audit committed to: [`SWARM_WORKER_FAST_VW_MACD_1YEAR_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_FAST_VW_MACD_1YEAR_RESULTS.json).
