# Sprint 21 Audit Report: Volatility-Scaled TP Targets vs Static Fixed R-Targets (1-Year Continuous Dataset)

## Executive Summary
This audit rigorously evaluates **Volatility-Scaled Take-Profit Targets** (`TP1 = mult * 15m ATR / Risk_Dist`, `TP2 = mult * 15m ATR / Risk_Dist`) versus **Fixed R-Multiple Targets** (`+2.0R / +3.5R`, `+1.5R / +3.0R`, `+2.5R / +4.0R`) across **524,161 continuous 1-minute bars** (November 2025 – November 2026, SOL/USDT) with zero lookahead bias.

---

### Key Audit Findings & Comparative Breakdown
1. **Definitive Failure of Dynamically Scaling TP Distance by 15m ATR**:
   - Setting TP targets dynamically based on 15m ATR (`1.5x / 3.0x ATR`) results in severe performance degradation:
     * Net Profit plunges from **+$15,144.99 down to +$9,440.29 (-37.7% profit drop!)**.
     * Max Drawdown expands from **-14.41% to -19.96%** (+5.55% DD expansion).
     * Calmar Ratio collapses from **10.51 down to 4.73** (-55% efficiency degradation).
   - Tighter scaling (`1.2x / 2.5x ATR`) worsens PnL further to +$6,813 (Calmar 3.64).
2. **Mathematical Root Cause (The Volatility Desynchronization Trap)**:
   - Our trade risk distance ($SL_{dist}$) is structurally pegged to the 1-Hour lookback high and 1H ATR (`lookback_high + 0.25 * atr_1h - entry_price`).
   - When 15m ATR compresses relative to 1H structural swing distance, the volatility-scaled TP distance shrinks, placing TP1 prematurely close to entry (cutting winners short on tiny micro-fluctuations).
   - Conversely, when 15m ATR expands during a volatility spike, TP targets are pushed artificially far away, making them unreachable before mean-reversion wicks hit.
   - Fixed R-multiples (`+2.0R / +3.5R`) are structurally anchored to the *exact initial risk taken*, guaranteeing invariant risk-to-reward ratios regardless of intraday volatility distortions.
3. **Static Target Sensitivity**:
   - **Static Champion (+2.0R / +3.5R)**: Retains the all-time Calmar crown (**10.51**), balancing high win rate with double-digit drawdown protection (**-14.41%** Max DD).
   - **Static Tight (+1.5R / +3.0R)**: Generates higher raw dollar profit (+174.3% return, PF 1.481), but widens drawdown to -17.64% (Calmar 9.89).
   - **Static Wide (+2.5R / +4.0R)**: Starves TP2 completions (only 18 hits), dropping return to +104.7%.

---

## Performance Summary Table (524,161 1m Bars, 3.0x Leverage)

| Architecture | Net Profit ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio | TP2 Hits |
|---|---|---|---|---|---|---|---|
| **Champion Baseline (Static +2.0R / +3.5R)** | **+$15,144.99** | **+151.45%** | 1.421 | 53.50% | **-14.41%** | **10.51** | 27 |
| **Static Tight (+1.5R / +3.0R)** | +$17,433.85 | +174.34% | **1.481** | **54.09%** | -17.64% | 9.89 | **37** |
| **Vol-Scaled Wide (1.8x / 3.5x 15m ATR)** | +$11,707.56 | +117.08% | 1.329 | 52.96% | -18.53% | 6.32 | 12 |
| **Static Wide (+2.5R / +4.0R)** | +$10,468.27 | +104.68% | 1.324 | 52.94% | -15.02% | 6.97 | 18 |
| **Vol-Scaled (1.5x / 3.0x 15m ATR) [Directive]** | +$9,440.29 | +94.40% | 1.287 | 52.80% | -19.96% | 4.73 | 16 |
| **Vol-Scaled Tight (1.2x / 2.5x 15m ATR)** | +$6,813.88 | +68.14% | 1.214 | 52.78% | -18.73% | 3.64 | 25 |

---

## Production Recommendation for Master Blueprint v6.5
1. **Formally REJECT Volatility-Scaled TP Target Distances**: Volatility scaling desynchronizes risk-to-reward ratios and erases 37.7% of strategy returns.
2. **Firmly Lock Static +2.0R TP1 / +3.5R TP2 as the Undisputed Master Target Architecture**: Guarantees maximum risk-adjusted compounding and maintains the peak Calmar ratio of 10.51.
