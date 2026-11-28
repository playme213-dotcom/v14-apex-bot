# 1-Year Vortex Indicator Confluence Audit Report (524,161 1m Bars)
## Trend Breakdown Acceleration vs Counter-Trend Exhaustion (Nov 2025 – Nov 2026)

---

### Executive Summary

Across the full **1-Year continuous dataset of 524,161 1-minute bars** (`SOL_USDT_1m_1year.csv`), we evaluated the integration of the **15m Vortex Indicator (VI+ / VI-)** with the core Apex architecture.

---

### Quantitative 1-Year Performance Matrix (3.0x Baseline Leverage)

| Experiment Configuration | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Verdict / Findings |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **1. Baseline Master: CMF $\le 0.05$ + Dual VW-MACD Slope $\le 0$** | **173** | **51.45%** | **+$30,791.93** | **+307.9%** | **1.293** | **-57.89%** | **Unconstrained Compounding Champion** |
| 2. 15m Vortex Bearish State ($VI^- > VI^+$) | 139 | 50.36% | +$9,230.19 | +92.3% | 1.189 | -58.53% | **Lag Decay.** Cuts profit by -70.0% |
| 3. 15m Vortex Strong Acceleration ($VI^- > VI^+ \text{ and } VI^- \ge 1.10$) | 89 | 48.31% | +$606.09 | +6.1% | 1.019 | -53.50% | **Severe Degradation.** Breaks down |
| 4. 15m Vortex Extreme Breakdown ($VI^- \ge 1.20$) | 42 | 42.86% | -$1,765.73 | -17.7% | 0.882 | -61.45% | **Net Loss (-$1,765).** Chasing bottoms into V-reversals |

---

### Vital Mechanistic Takeaway: The "Momentum Chasing" Flaw of Vortex

1. **Vortex Lags Directional Inception:**
   - The Vortex indicator calculates high-to-low and low-to-high vortex flows over a 14-period window.
   - For $VI^-$ to expand above 1.10 or 1.20, price must have already experienced several aggressive downward candles.
   - Forcing short entries to wait for $VI^- \ge 1.10$ or $1.20$ results in **entering near the end of breakdown swings**, directly selling into institutional absorption wicks right before relief squeezes.
2. **Definitive Production Verdict:**
   - **Formally REJECT 15m Vortex Indicator:** Adding Vortex creates severe lag decay (cutting profit from +$30,791 to +$606) and turns negative at extreme thresholds.
   - Pullback exhaustion indicators (CMF $\le 0.05$, Stoch $K \le D$, Williams %R $\ge -20$, OBV $<$ EMA20) remain vastly superior to trend-chasing indicators like Vortex.

Audit committed to: [`SWARM_WORKER_VORTEX_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VORTEX_RESULTS.json).
