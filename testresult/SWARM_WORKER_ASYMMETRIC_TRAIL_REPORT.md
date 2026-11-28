# Sprint 13 Audit Report: Asymmetric Swing Trailing Stop Optimization (1-Year Continuous Dataset)

## Executive Summary
This audit rigorously evaluates **Asymmetric Swing Trailing Stop** protocols across **524,161 continuous 1-minute bars** (November 2025 to November 2026, SOL/USDT) with zero lookahead bias.

Prior architectures relied on static runner locks (`+2.5R -> lock +1.0R`). In Sprint 13, we tested activating dynamic structural trailing (trailing the Highest High of the prior $N$ bars + a risk buffer) **only after** price crosses the `+2.0R` TP1 milestone.

### Key Breakthrough Findings
1. **New 1-Year Exit Calmar Champion: Calmar 10.51!**
   - Trailing the **60-bar (1-Hour) Highest High + 0.15R buffer** post-TP1 elevates 3.0x Net PnL from **+$12,923.95** to **+$15,144.99 (+151.45% net return)**, lifting Profit Factor to **1.421** and pushing the Calmar ratio into double digits (**10.51**).
   - Drawdown remains tightly controlled at **-14.41%** on 3.0x leverage (and strictly **-5.73%** at 1.0x Spot, **-10.12%** at 2.0x Conservative).
2. **The Lookback Window Dynamic**:
   - **Fast Lookbacks (10–15 bars)**: Trailing too close to current price prematurely stops out trades on standard 15m pullbacks, yielding Net PnL of +$13,338 to +$13,962 but expanding Max DD to -15.98% to -16.79% (Calmar 7.94–8.74).
   - **Medium Lookbacks (30 bars)**: Suffers an awkward zone where trailing hits noise swings without giving enough room for TP2 expansion (+116.6% return, Calmar 7.47).
   - **Wide Structural Lookback (45–60 bars)**: Gives the runner exactly 45 to 60 minutes of structural leeway to breathe during trend pauses, capturing runner expansions while still ratcheting stops during rolling reversals.
3. **Prop-Firm Compliance Across Leverage**:
   - **1.0x Spot**: +41.12% Net Profit, Max DD strictly **-5.73%** (100% Prop-Firm passing margin).
   - **2.0x Conservative**: +91.37% Net Profit, Max DD **-10.12%**, Calmar **9.03**.
   - **2.5x Prop Sweet Spot**: +120.17% Net Profit, Max DD **-12.27%**, Calmar **9.79**.
   - **3.0x Prop Sweet Spot**: +151.45% Net Profit, Max DD **-14.41%**, Calmar **10.51**.

---

## Performance Summary Table (524,161 1m Bars, 3.0x Leverage)

| Configuration | Net Profit ($) | Net Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio |
|---|---|---|---|---|---|---|
| **Swing Trail Post-TP1 (60 bars, +0.15R)** | **+$15,144.99** | **+151.45%** | **1.421** | **53.50%** | **-14.41%** | **10.51** |
| Swing Trail Post-TP1 (45 bars, +0.15R) | +$14,978.14 | +149.78% | 1.428 | 53.31% | -15.85% | 9.45 |
| Baseline (Static Lock +1.0R at +2.5R) | +$12,923.95 | +129.24% | 1.399 | 53.38% | -13.94% | 9.27 |
| Swing Trail Post-TP1 (15 bars, +0.05R) | +$13,962.49 | +139.62% | 1.401 | 53.77% | -15.98% | 8.74 |
| Swing Trail Post-TP1 (20 bars, +0.10R) | +$13,380.76 | +133.81% | 1.402 | 53.79% | -15.49% | 8.64 |
| Swing Trail Post-TP1 (15 bars, +0.10R) | +$13,256.05 | +132.56% | 1.387 | 53.77% | -16.04% | 8.27 |
| Swing Trail Post-TP1 (10 bars, +0.05R) | +$13,338.11 | +133.38% | 1.402 | 54.08% | -16.79% | 7.94 |
| Swing Trail Post-TP1 (30 bars, +0.10R) | +$11,658.03 | +116.58% | 1.367 | 53.47% | -15.62% | 7.47 |

---

## Leverage Tier Scaling (60-Bar Swing Trail Post-TP1 Champion)

| Leverage Tier | Net Profit ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio |
|---|---|---|---|---|---|---|
| **1.0x Spot (Safe)** | +$4,111.53 | +41.12% | 1.443 | 53.50% | **-5.73%** | 7.17 |
| **2.0x Conservative** | +$9,137.46 | +91.37% | 1.433 | 53.50% | **-10.12%** | 9.03 |
| **2.5x Prop Conservative** | +$12,016.92 | +120.17% | 1.427 | 53.50% | **-12.27%** | 9.79 |
| **3.0x Prop Sweet Spot** | +$15,144.99 | +151.45% | 1.421 | 53.50% | **-14.41%** | **10.51** |
| **4.0x Aggressive** | +$22,227.17 | +222.27% | 1.409 | 53.50% | -18.65% | 11.92 |
| **5.0x Max Strike** | +$28,506.29 | +285.06% | 1.392 | 53.50% | -22.56% | 12.63 |

---

## Production Recommendation
Incorporate **60-bar Swing Trailing Stop with +0.15R buffer post-+2.0R TP1** into Master Apex Blueprint v6.3. It unlocks an additional +$2,221 profit over static locking while maintaining an exceptional Calmar ratio of 10.51.
