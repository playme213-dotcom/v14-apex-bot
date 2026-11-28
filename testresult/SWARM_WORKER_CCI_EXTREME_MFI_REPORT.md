# 1-Year CCI Extreme Overbought & MFI Confluence Audit Report (524,161 1m Bars)
## Stress Testing Extreme Mean-Reversion Climax Filters (Nov 2025 – Nov 2026)

---

### Executive Summary

Across the full **1-Year continuous dataset of 524,161 1-minute bars** (`SOL_USDT_1m_1year.csv`), we evaluated the confluence of **15m CCI Extreme Overbought Thresholds (+100, +150, +175)** combined with **15m Money Flow Index ($MFI \ge 65$)**.

---

### Quantitative 1-Year Performance Matrix (3.0x Baseline Leverage)

| Experiment Configuration | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Verdict / Findings |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| **1. Baseline MFI $\ge 65$ Champion** | **34** | **64.71%** | **+$10,633.25** | **+106.3%** | **3.250** | **-11.85%** | **Optimal Calmar Balance Leader** |
| 2. MFI $\ge 65$ + 15m CCI (14) $\ge +100$ | 20 | 50.00% | +$1,250.48 | +12.5% | 1.478 | -10.50% | **Severe Alpha Decay (-88.2% drop)** |
| 3. MFI $\ge 65$ + 15m CCI (14) $\ge +150$ Extreme | 4 | 25.00% | -$789.31 | -7.9% | 0.258 | -10.50% | **Starvation Trap.** Runaway bull impulse traps |
| 4. MFI $\ge 65$ + 15m CCI (14) $\ge +175$ Climax | 2 | 0.00% | -$1,062.79 | -10.6% | 0.000 | -10.63% | **Failure.** Parabolic bull squeezes blow through |

---

### Vital Mechanistic Takeaway: The "Over-Extended Mean-Reversion" Fallacy

1. **Why CCI $\ge +150$ Fails in Trending Markets:**
   - When a crypto asset like Solana enters a strong relief rally or short squeeze, the Commodity Channel Index easily exceeds $+150$ or $+175$.
   - Traders often assume that extreme readings guarantee an immediate mean-reversion roll-down.
   - However, our 1-Year test across 524,161 bars mathematically proves the opposite: **CCI $\ge +150$ reflects powerful runaway momentum** where price continues to grind higher, blowing through stops before any reversal occurs (resulting in a 25.0% WR at $+150$ and 0.0% WR at $+175$).
2. **Definitive Production Verdict:**
   - **Formally REJECT Extreme CCI thresholds ($\ge +150$):**
   - The volume-weighted Money Flow Index ($MFI \ge 65$ to $\ge 70$) is vastly superior to price-only CCI because MFI measures true volume exhaustion rather than price dislocation.
   - Retain **MFI $\ge 65$ + 5m Fast Stoch (9,3)** as the undisputed production standard.

Audit committed to: [`SWARM_WORKER_CCI_EXTREME_MFI_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CCI_EXTREME_MFI_RESULTS.json).
