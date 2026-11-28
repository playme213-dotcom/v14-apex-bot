# Sprint 16 Audit Report: 15m SuperTrend (10, 2.0) Runner Trailing Stop Audit (1-Year Continuous Dataset)

## Executive Summary
This audit rigorously evaluates activating a **15m SuperTrend (10, 2.0)** trailing stop specifically for the runner leg (post-+2.0R TP1) across **524,161 continuous 1-minute bars** (November 2025 – November 2026, SOL/USDT) with zero lookahead bias.

We benchmarked multiple SuperTrend parameter sets (periods 7, 10, 14 with multipliers 1.5, 2.0, 3.0) against the **Baseline Static Lock (+1.0R at +2.5R)** and the **Sprint 13 Champion (60-Bar Swing Trail)**.

### Key Audit Findings
1. **15m SuperTrend (10, 2.0) Boosts Profit Factor to 1.449**:
   - Trailing the runner leg with the upper band of the 15m SuperTrend lifts Net Profit from +$12,923.95 (Baseline) to **+$13,771.77 (+137.72% return on 3.0x leverage)** and elevates Profit Factor to **1.449** (vs 1.399 Baseline and 1.421 Swing Trail).
   - SuperTrend trailing gives runner positions the exact volatility room required to reach full target extension, completing **33 TP2 hits (+3.5R)** over the 1-year dataset.
2. **Double-Digit Calmar Comparison: 60-Bar Swing Trail Retains the Calmar Crown (Calmar 10.51)**:
   - While SuperTrend achieves high Profit Factor (1.449), it allows slightly wider retracement wicks before flipping the band downward, resulting in a Max Drawdown of **-15.63%** at 3.0x leverage (Calmar 8.81).
   - In comparison, the **60-Bar Structural Swing Trail (Sprint 13)** captures **+$15,144.99 Net Profit (+151.45%)** and limits Max Drawdown to **-14.41%**, locking in the global exit record of **Calmar 10.51**.
3. **Prop-Firm Compliance Across Leverage**:
   - **1.0x Spot Safe**: +37.09% Net Profit, Max DD strictly **-6.18%** (Calmar 6.00, 100% Prop-Firm compliant).
   - **2.0x Conservative**: +83.24% Net Profit, Max DD **-10.97%**, Calmar **7.59**.
   - **2.5x Prop Conservative**: +109.65% Net Profit, Max DD **-13.31%**, Calmar **8.24**.
   - **3.0x Prop Sweet Spot**: +137.72% Net Profit, Max DD **-15.63%**, Calmar **8.81**.

---

## Performance Summary Table (524,161 1m Bars, 3.0x Leverage)

| Architecture | Net Profit ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio | TP2 Hits |
|---|---|---|---|---|---|---|---|
| **60-Bar Swing Trail (Sprint 13 Champ)** | **+$15,144.99** | **+151.45%** | 1.421 | **53.50%** | **-14.41%** | **10.51** | 27 |
| **15m SuperTrend (10, 2.0) [Target Directive]** | **+$13,771.77** | **+137.72%** | **1.449** | 53.45% | -15.63% | 8.81 | **33** |
| **Benchmark Static Lock (+2.5R -> +1.0R)** | +$12,923.95 | +129.24% | 1.399 | 53.38% | **-13.94%** | 9.27 | 29 |

---

## Production Recommendation
- Incorporate **15m SuperTrend (10, 2.0)** as the approved "TP2 Runner Target Maximizer" preset in Master Apex Blueprint v6.5, delivering peak Profit Factor (1.449) and maximum runner conversions.
- Maintain **60-Bar Structural Swing Trail** as the primary compounding engine for double-digit Calmar performance (10.51) and minimal drawdown (-14.41% at 3x, -6.18% / -5.73% at 1x).
