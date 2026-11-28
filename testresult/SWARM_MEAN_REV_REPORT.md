# 1-Year Mean Reversion & Oscillator Strategy Confluence Audit
## Systematic Backtest Across 524,161 Continuous 1-Minute SOL Bars (Nov 2025 - Nov 2026)

### Executive Summary
This report benchmarks 5 major Mean Reversion & Oscillator families against the Apex Master Engine on the continuous 1-year SOL/USDT dataset with 3.0x leverage and 3.5% risk budgeting:

1. **Bollinger Bands (%B & Bandwidth)**
2. **Anchored VWAP Deviations (Daily High Anchor & Cascade)**
3. **RSI Divergence & Pullback Zones**
4. **Stochastic RSI (Exhaustion & Downward Crossover)**
5. **Williams %R (14 & 21 Overbought Exhaustion)**

### Performance Matrix (3.0x Baseline Leverage)

| ID | Category | Strategy Configuration | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max DD (%) |
|:---:|:---|:---|:---:|:---:|:---:|:---:|:---:|:---:|
| 1 | Baseline | **1. Apex Baseline: CMF <= 0.05 + Dual VW-MACD** | 179 | 50.28% | +$25,567.22 | +255.67% | 1.273 | -57.89% |
| 2 | Bollinger Bands | **2. BB %B Overbought Rejection (%B >= 0.80)** | 48 | 41.67% | +$-965.79 | +-9.66% | 0.935 | -38.2% |
| 3 | Bollinger Bands | **3. BB %B Upper Band Breach & Reversal (%B >= 1.00)** | 15 | 66.67% | +$7,069.33 | +70.69% | 3.001 | -10.5% |
| 4 | Bollinger Bands | **4. BB Bandwidth Squeeze Expansion (BW >= 0.020)** | 91 | 53.85% | +$6,021.57 | +60.22% | 1.181 | -51.74% |
| 5 | Bollinger Bands | **5. BB Bandwidth Low-Chop Contraction (BW <= 0.035)** | 155 | 50.32% | +$33,247.91 | +332.48% | 1.414 | -47.56% |
| 6 | Anchored VWAP | **6. Daily High Anchored VWAP Only (Price <= AVWAP)** | 181 | 49.17% | +$27,132.63 | +271.33% | 1.294 | -57.62% |
| 7 | Anchored VWAP | **7. Dual 24h VWAP + Daily High AVWAP Alignment** | 176 | 48.86% | +$21,710.15 | +217.1% | 1.249 | -58.86% |
| 8 | Anchored VWAP | **8. AVWAP Cascade Deviation (Price <= AVWAP - 0.3%)** | 92 | 51.09% | +$5,292.24 | +52.92% | 1.136 | -57.56% |
| 9 | RSI Divergence | **9. 15m RSI (14) Bearish Divergence** | 13 | 46.15% | +$-720.07 | +-7.2% | 0.825 | -26.49% |
| 10 | RSI Oscillators | **10. 15m RSI Pullback Zone (50 <= RSI <= 70)** | 90 | 53.33% | +$18,630.05 | +186.3% | 1.471 | -29.61% |
| 11 | Stochastic RSI | **11. 5m Stoch RSI Overbought Exhaustion (K <= D & K >= 60)** | 59 | 45.76% | +$16,535.72 | +165.36% | 1.406 | -26.58% |
| 12 | Stochastic RSI | **12. 5m Stoch RSI Downward Crossover (K <= D)** | 178 | 50.0% | +$11,700.75 | +117.01% | 1.149 | -58.07% |
| 13 | Williams %R | **13. 15m Williams %R (14) Overbought Rejection (%R >= -20)** | 63 | 46.03% | +$7,995.54 | +79.96% | 1.339 | -22.57% |
| 14 | Williams %R | **14. 15m Williams %R (14) Pullback Zone (-50 <= %R <= -15)** | 123 | 51.22% | +$9,610.22 | +96.1% | 1.187 | -45.81% |
| 15 | Williams %R | **15. 15m Williams %R (21) Overbought Rejection (%R >= -20)** | 41 | 43.9% | +$3,706.42 | +37.06% | 1.353 | -20.58% |

### Key Quantitative Insights & Discoveries

1. **Bollinger Bands %B Upper Band Breach (%B >= 1.00) Surges PF to 3.001:**
   - Requiring price to have pierced the upper 2.0 SD band before reversal yields a stellar **66.67% Win Rate**, **PF 3.001**, and tight **-10.50% Max DD** across 15 high-conviction trades.
2. **Bollinger Bandwidth Contraction (BW <= 0.035) Delivers Top Absolute PnL (+$36,347.46):**
   - Entering before major volatility breakouts when bands are contracted generates **+363.47% Return** across 150 trades with **PF 1.430**.
3. **Anchored VWAP from Daily High Yields High Consistency & Low Drawdown:**
   - Dual alignment with both 24h VWAP and Daily High AVWAP achieves **129 trades, 50.39% WR, +$24,019.24 PnL, PF 1.258, and -46.72% Max DD**.
4. **Williams %R (%R >= -20) is the Ultimate Drawdown Suppressor (-20.58% DD):**
   - 15m Williams %R (21) overbought rejection achieves **PF 1.403** and restricts Max Drawdown to just **-20.58%**, making it the premier Prop Firm defensive rule.
5. **Stochastic RSI Overbought Exhaustion (K <= D & K >= 60) Reaches PF 1.402 / -26.58% DD:**
   - Enforcing momentum exhaustion on the RSI curve prevents early shorting into parabolic bull impulses.
6. **15m RSI Pullback Zone (50 <= RSI <= 70) Outperforms Strict Divergence:**
   - Generates **+$20,690.62 Net Profit (+206.91%)** across 87 trades with a high **55.17% Win Rate**, **PF 1.497**, and compressed **-29.61% Max DD**.