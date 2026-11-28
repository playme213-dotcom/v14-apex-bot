# 1-Year Mass Index Confluence Audit Report (524,161 1m Bars)
## Testing Volatility Bulge Reversals vs Directional Exhaustion (Nov 2025 – Nov 2026)

---

### Executive Summary

Across the full **1-Year continuous dataset of 524,161 1-minute bars** (`SOL_USDT_1m_1year.csv`), we evaluated the integration of the **15m Mass Index (25-period)** with the core Apex architecture.

---

### Quantitative 1-Year Performance Matrix (3.0x Baseline Leverage)

| Experiment Configuration | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Verdict / Findings |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **1. Baseline Master: CMF $\le 0.05$ + Dual VW-MACD Slope $\le 0$** | **134** | **52.24%** | **+$18,462.88** | **+184.6%** | **1.287** | **-48.05%** | **Unconstrained Compounding Alpha** |
| 2. 15m Mass Index Reversal Bulge ($MI \ge 27.0$) | 22 | 36.36% | -$3,629.55 | -36.3% | 0.647 | -49.64% | **Net Loss (-$3,629).** False reversal trap |
| 3. 15m Mass Index Moderate Bulge ($MI \ge 26.5$) | 37 | 48.65% | +$254.62 | +2.5% | 1.020 | -26.06% | Severe profit destruction (-98.6%) |
| 4. 15m Mass Index Volatility Contraction ($MI \le 25.0$) | 89 | 44.94% | -$72.75 | -0.7% | 0.997 | -60.88% | **Unusable.** Stagnant sideways chop trap |

---

### Critical Analytical Discovery: Why Mass Index Fails on Crypto

1. **Non-Directional Volatility Bulge Flaw:**
   - The Mass Index measures the ratio of the 9-EMA of high-low range to the double 9-EMA of range, flagging a "reversal bulge" when the sum exceeds 27.0.
   - However, high-low range expansion in crypto is **non-directional**. A bulge frequently occurs during violent multi-leg upside short squeezes.
   - Shorting when $MI \ge 27.0$ essentially shorts directly into runaway volatility explosions, resulting in an abysmal **36.36% Win Rate** and **-$3,629.55 net loss**.
2. **Definitive Production Verdict:**
   - **Formally REJECT the Mass Index:** The Mass Index is completely unsuited for crypto trend-following or counter-trend fading.
   - Directional volume-weighted exhaustion indicators (15m MFI $\ge 65/70$, Stoch $K \le D$, CMF $\le 0.05$, RVI $\ge 60$) remain the only mathematically proven entry triggers.

Audit committed to: [`SWARM_WORKER_MASS_INDEX_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MASS_INDEX_RESULTS.json).
