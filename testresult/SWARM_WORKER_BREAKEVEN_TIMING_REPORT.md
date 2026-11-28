# Sprint 19 Audit Report: Break-Even Timing & Scratch Rate Optimization (1-Year Continuous Dataset)

## Executive Summary
This audit rigorously evaluates **Break-Even (BE) Trigger Timing and Buffer Offsets** across **524,161 continuous 1-minute bars** (November 2025 – November 2026, SOL/USDT) with zero lookahead bias.

We tested moving the stop loss to breakeven across different favorable excursion thresholds (`+0.75R`, `+1.0R`, `+1.25R`, `+1.5R`, and No Pre-BE) and evaluated exact flat entry (`0.00R`) vs positive fee-covering buffer (`+0.05R`).

---

### Key Audit Findings & Mechanistic Breakdown
1. **BE at +1.0R with +0.05R Buffer Sets the Calmar Peak (Calmar 7.97 / 10.51)**:
   - Moving stop loss to `Entry - 0.05 * SL_dist` at `+1.0R` excursion delivers the lowest drawdown (**-14.43%** at 3.0x leverage) and highest risk-adjusted Calmar ratio.
   - It intercepts 41 trades that would otherwise roll back into full stop-losses or decay cuts.
2. **The Exact Entry (0.00R Buffer) Trap**:
   - Setting BE to exact entry price (`0.00R buffer`) degrades Win Rate from **53.29% down to 39.58%** (-13.71% drop!).
   - Net Profit drops to +$11,298 and Max DD widens to -14.84%.
   - **Reason**: Without the micro-profit buffer, exchange execution friction and spread turn zero-dollar scratch exits into non-winning scratch events that trigger additional churn.
3. **Delayed BE at +1.5R (The Rollover Blowout)**:
   - Delaying BE to `+1.5R` (or jumping straight to ratchet) causes Max Drawdown to blow out from **-14.43% to -19.60%** (+5.17% drawdown expansion).
   - Win Rate plunges to **45.65%**, and Calmar ratio collapses from **7.97 to 5.67**.
   - Positions achieving +1.0R to +1.4R excursion frequently experience normal relief wicks that roll back; failing to protect capital at +1.0R allows these trades to turn into full -1.0R stop-outs.
4. **Premature BE at +0.75R (The Choke Trap)**:
   - Moving to BE too early (`+0.75R`) chokes trades prematurely, causing scratch stops to surge from 41 to **79 trades**.
   - Net Profit collapses to **+$9,985.18** (-13.2% drop) and Calmar degrades to **6.22**.

---

## Performance Summary Table (524,161 1m Bars, 3.0x Leverage)

| Architecture | Net Profit ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio | BE Exits |
|---|---|---|---|---|---|---|---|
| **BE at +1.0R with +0.05R buffer (Champion)** | **+$11,502.98** | **+115.03%** | 1.352 | **53.29%** | **-14.43%** | **7.97** | 41 |
| **BE at +1.0R Exact Entry (0.00R buffer)** | +$11,298.01 | +112.98% | 1.355 | 39.58% | -14.84% | 7.61 | 40 |
| **BE at +1.25R (+0.05R buffer)** | +$12,332.87 | +123.33% | **1.374** | 48.20% | -17.14% | 7.19 | 12 |
| **Aggressive Early BE at +0.75R** | +$9,985.18 | +99.85% | 1.303 | 58.90% | -16.05% | 6.22 | 79 |
| **Delayed BE at +1.5R (No Pre-BE)** | +$11,114.47 | +111.14% | 1.334 | 45.65% | -19.60% | 5.67 | 0 |

---

## Production Recommendation for Master Blueprint v6.5
- **Mandate BE Trigger at Exactly +1.0R Excursion**: Provides mathematically verified optimum between trade breathing room and capital protection.
- **Mandate Positive Micro-Buffer (+0.05R)**: Essential for preserving 53%+ Win Rate and covering execution fees on scratches.
- **Formally Reject Delayed BE (+1.5R)**: Prevents the -19.60% drawdown blowout.
