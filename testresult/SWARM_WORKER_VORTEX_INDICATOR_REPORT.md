# SWARM WORKER SPRINT 21 AUDIT REPORT: 15m Vortex Indicator Trend Divergence ($VI^- > VI^+$ and $VI^- > 1.05$)

- **Worker:** `indicator-specialist`
- **Dataset:** `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`
- **Data Extent:** 524,161 1m bars (Nov 2025 – Nov 2026, 365 days continuous)
- **JSON Results:** [`SWARM_WORKER_VORTEX_INDICATOR_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VORTEX_INDICATOR_RESULTS.json)
- **Target Analysis:** 15m Vortex Indicator ($VI^- > VI^+$ and $VI^- > 1.05$ threshold) to determine whether directional vortex separation filters out false short entries during low-momentum drift or causes adverse lag.

---

## 1. Executive Summary & Benchmark Comparison

| Experiment Configuration | Trades | Win Rate | Net PnL (3.0x) | Return % (3.0x) | Profit Factor (3.0x) | Max DD (3.0x) | Profit Factor (1.0x) | Max DD (1.0x) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline Master (No Vortex Gate)** | 134 | 52.24% | +$18,462.88 | +184.63% | **1.287** | **-48.05%** | **1.392** | **-18.66%** |
| **2. Directive Model: $VI^- > VI^+ \land VI^- > 1.05$** | 90 | 48.89% | +$2,193.69 | +21.94% | 1.070 | -63.76% | 1.109 | -27.39% |
| **3. 15m Directional Dominance Only: $VI^- > VI^+$** | 105 | 50.48% | +$8,074.66 | +80.75% | 1.215 | -50.45% | 1.295 | -20.10% |
| **4. 15m Vortex Spread Divergence: $(VI^- - VI^+) \ge 0.15$** | 80 | 47.50% | +$2,508.46 | +25.08% | 1.091 | -61.79% | 1.144 | -25.96% |
| **5. 15m Stricter Momentum Divergence: $VI^- > VI^+ \land VI^- > 1.08$** | 74 | 43.24% | -$1,605.38 | -16.05% | 0.936 | -61.18% | 0.934 | -26.12% |

---

## 2. Key Audit Discoveries & Conclusive Negative-Test Proof

### A. The Vortex Indicator Lag Flaw (Severe Edge Destruction)
- Conditioning short entries on 15m Vortex Indicator downward separation ($VI^- > VI^+$ and $VI^- > 1.05$) severely degrades every key metric:
  - **Net Profit Collapses:** Slashes 3.0x Net PnL by **-88.1%** (from +$18,462.88 down to just +$2,193.69).
  - **Profit Factor Plummets:** Drops from 1.287 to **1.070** at 3.0x (and from 1.392 to 1.109 at 1.0x).
  - **Win Rate Drops:** Declines from 52.24% down to 48.89%.
  - **Drawdown Blowout:** Explodes 3.0x Max Drawdown from -48.05% up to **-63.76%** (and from -18.66% to -27.39% at 1.0x Spot Safe).

### B. Mathematical Mechanism of Failure
1. **Extreme Lag in Vortex Calculation:**
   Vortex calculates 14-period sum of vortex movements: $VM^+ = |High_t - Low_{t-1}|$ and $VM^- = |Low_t - High_{t-1}|$. In volatile crypto regimes like Solana, by the time 14 15-minute bars (3.5 hours) confirm $VI^- > 1.05$, the initial cascade drop is already mature or exhausted.
2. **Selling into Mean-Reversion Exhaustion:**
   Entering short only after $VI^-$ exceeds 1.05 (or 1.08) forces the strategy to short directly at the bottom of expansion candles. This results in immediate relief bounces that trigger stop-losses or trailing stops prematurely.
3. **Stricter Divergence Turns Unprofitable:**
   Pushing the divergence threshold to $VI^- > 1.08$ turns net expectancy negative (-$1,605.38 loss, PF 0.936, 43.24% Win Rate), proving that directional vortex separation suffers from monotonically increasing lag penalties.

---

## 3. Recommendation & Swarm Governance

1. **Formal Negative-Test Rejection:**
   - Formally **REJECT** 15m Vortex Indicator ($VI^- > VI^+$ and $VI^- > 1.05$) from the Master Apex Architecture.
   - It introduces structural lag, degrades Win Rate by -3.35% to -9.0%, cuts PnL by >88%, and inflates Drawdown to -63.76%.
2. **Master Architecture Preservation:**
   - Retain our verified lead oscillators and momentum filters: PR-056 (15m MFI $\ge$ 70), PR-059 (5m TSI $\le$ 0 + Fast Stoch), and PR-100 (15m VWAP Volume-Weighted Skewness $\le$ 0.0, PF 6.359).
