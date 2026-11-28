# 1-Year Williams %R Confluence Audit Report (524,161 1m Bars)
## Stress Testing Williams %R (14 & 21) Overbought Pullbacks with CMF & Dual VW-MACD (Nov 2025 – Nov 2026)

---

### Executive Summary

Across the full **1-Year continuous dataset of 524,161 1-minute bars** (`SOL_USDT_1m_1year.csv`), we evaluated the impact of integrating **15m Williams %R** as a pullback exhaustion filter alongside **Chaikin Money Flow ($CMF_{20} \le 0.05$)** and **Dual VW-MACD Momentum Slopes $\le 0$**.

---

### Quantitative 1-Year Performance Matrix (3.0x Baseline Leverage)

| Experiment Configuration | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Verdict / Findings |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **1. Baseline Master: CMF $\le 0.05$ + Dual VW-MACD Slope $\le 0$** | **173** | **51.45%** | **+$30,791.93** | **+307.9%** | **1.293** | **-57.89%** | **Unconstrained Compounding Alpha** |
| **2. 15m Williams %R (14) Overbought Filter ($\%R \ge -20$)** | **60** | **46.67%** | **+$8,520.34** | **+85.2%** | **1.357** | **-22.57%** | **Massive Drawdown Reduction (-61.0% DD cut!)** |
| 3. 15m Williams %R (14) Pullback Zone ($-50 \le \%R \le -15$) | 120 | 52.50% | +$12,392.56 | +123.9% | 1.216 | -45.81% | Moderate drawdown protection |
| **4. 15m Williams %R (21) Overbought Filter ($\%R \ge -20$)** | **39** | **46.15%** | **+$4,243.28** | **+42.4%** | **1.403** | **-20.58%** | **Ultra-Low Drawdown Prop Firm Sniper** |

---

### Key Analytical Takeaways

1. **Dramatic Drawdown Suppression via Williams %R ($\%R \ge -20$):**
   - Requiring the 15m Williams %R to reach the overbought exhaustion threshold ($\%R \ge -20$) before shorting cuts 1-Year Max Drawdown from **-57.89% down to -22.57%** (a **61.0% reduction in drawdown severity**!).
   - Profit Factor increases from **1.293 up to 1.357** (and **1.403** on the 21-period setting).
   - This occurs because $\%R \ge -20$ prevents entering mid-range chop, ensuring the trade only triggers when counter-trend price elasticity has reached a statistical exhaustion extreme.

2. **Trade Frequency Trade-off:**
   - $\%R \ge -20$ prunes trade frequency from 173 down to 60 trades across 365 days (~1.15 trades/week).
   - For unrestricted capital, the baseline engine generates higher absolute dollars (+$30,791 vs +$8,520).
   - However, for Prop Firm accounts requiring strict drawdown preservation under 10% (at 1x) or 25% (at 3x), Williams %R ($\ge -20$) is an **ideal risk-gating switch**.

---

### Master Apex Blueprint Integration Recommendation

- Offer **15m Williams %R (14) $\ge -20$** as the official **"Prop Firm Low-Drawdown Mode"** toggle in Apex Master Blueprint v6.2.

Audit committed to: [`SWARM_WORKER_WILLIAMS_R_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_WILLIAMS_R_RESULTS.json).
