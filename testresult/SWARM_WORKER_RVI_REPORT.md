# 1-Year Relative Volatility Index (RVI) Confluence Audit Report (524,161 1m Bars)
## Measuring Standard Deviation Directional Expansion across Solana Cycle (Nov 2025 – Nov 2026)

---

### Executive Summary

Across the full **1-Year continuous dataset of 524,161 1-minute bars** (`SOL_USDT_1m_1year.csv`), we evaluated the integration of the **15m Relative Volatility Index (RVI 14)** with the core Apex architecture.

---

### Quantitative 1-Year Performance Matrix (3.0x Baseline Leverage)

| Experiment Configuration | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Verdict / Findings |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **1. Baseline Master: CMF $\le 0.05$ + Dual VW-MACD Slope $\le 0$** | **134** | **52.24%** | **+$18,462.88** | **+184.6%** | **1.287** | **-48.05%** | **Unconstrained Compounding Alpha** |
| **2. 15m Relative Volatility Index Overbought ($RVI \ge 60$)** | **44** | **61.36%** | **+$5,664.18** | **+56.6%** | **1.348** | **-34.52%** | **Win Rate Booster (+9.12% WR, -28.2% DD cut)** |
| 3. 15m Relative Volatility Index Extreme ($RVI \ge 65$) | 23 | 56.52% | +$740.05 | +7.4% | 1.149 | -13.73% | Over-filtered; degrades compounding |
| 4. 15m Relative Volatility Index Pullback Zone ($50 \le RVI \le 65$) | 90 | 45.56% | -$3,686.36 | -36.9% | 0.890 | -72.43% | **Failure Zone.** High false whipsaws |

---

### Key Analytical Takeaways

1. **RVI $\ge 60$ acts as a Quality Win-Rate Filter:**
   - Requiring the 15m Relative Volatility Index to reach $\ge 60$ elevates Win Rate from **52.24% to 61.36%** across 44 trades, while compressing 1-Year Max Drawdown from **-48.05% down to -34.52%**.
   - Unlike standard RSI, RVI measures the direction of volatility (standard deviation of price changes). An RVI reading $\ge 60$ confirms that upward volatility has expanded to an overstretched point before the short is initiated.
2. **The Pullback Trap ($50 \le RVI \le 65$):**
   - Attempting to short when RVI is mid-range ($50–65$) produced negative returns (-$3,686.36, PF 0.890), proving that volatility must be definitively exhausted ($\ge 60$) rather than in transition.

Audit committed to: [`SWARM_WORKER_RVI_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_RVI_RESULTS.json).
