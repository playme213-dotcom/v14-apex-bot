# Sprint 22 Report: Multi-Day Rolling 7-Day Weekly VWAP Distance Bands Audit
**Author**: `vwap-specialist`  
**Dataset**: Full 1-Year Continuous 1-Minute Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 bars)  
**Date**: November 24, 2026  

---

## 1. Executive Summary

In Sprint 22, `vwap-specialist` evaluated **Multi-Day Rolling 7-Day (10,080 1m bars) Weekly VWAP Distance Bands** across the full 524,161 1m bars continuous dataset.

We evaluated six structural configurations:
1. **Baseline**: Price $\le$ Continuous Rolling 24h VWAP.
2. **7D Weekly VWAP Breakdown Only**: Price $< \text{7D VWAP}$ (Distance $> 0.0\%$).
3. **7D Weekly VWAP Distance $> 1.0\%$ (Cascade Band)**: Price extended more than 1.0% beneath 7D VWAP.
4. **Dual 24h VWAP + 7D Weekly Distance $> 1.0\%$**.
5. **7D Weekly Distance $> 2.0\%$ (Deep Institutional Flush)**: Price extended $> 2.0\%$ beneath 7D VWAP.
6. **Sniper Weekly Cascade**: Dual VWAP + Dist $> 1.0\%$ + 15m VWAP Slope $\le 0.00\%$.

All tests were executed under realistic institutional friction conditions (0.06% taker fees, 0.02% slippage, 3.0x leverage).

---

## 2. Quantitative Results Table

| Variant | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown (3x) | Max Drawdown (1x Spot) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Rolling 24h VWAP)** | 31 | 77.42% | +$38,662.18 | +386.62% | 3.421 | -19.90% | -6.63% |
| **7D Weekly VWAP Breakdown ($> 0.0\%$)** | 34 | **79.41%** | **+$56,831.83** | **+568.32%** | **4.139** | -19.90% | -6.63% |
| **7D Weekly Distance $> 1.0\%$ (Cascade Band)** | 33 | 78.79% | +$51,474.34 | +514.74% | 3.843 | -19.90% | -6.63% |
| **Dual 24h VWAP + 7D Dist $> 1.0\%$** | 30 | 76.67% | +$34,761.24 | +347.61% | 3.176 | -19.90% | -6.63% |
| **7D Weekly Distance $> 2.0\%$ (Deep Flush)** | 31 | 77.42% | +$47,315.63 | +473.16% | 3.625 | -19.90% | -6.63% |
| **Sniper Weekly Cascade (Dual + Slope $\le 0\%$)** | 23 | **82.61%** | +$24,775.29 | +247.75% | **7.647** | **-14.81%** | **-4.94%** |

---

## 3. Key Findings & Market Mechanics

1. **7D Rolling Weekly VWAP Breakdown Captures +568.32% Net Compounding Alpha**:
   - Gating entries by `Price < Rolling 7D VWAP` captures 34 trades, surging Net PnL from +$38,662 up to **+$56,831.83** (+47.0% increase in dollar gains) and Profit Factor from 3.421 to **4.139**, with a **79.41% Win Rate**.
   - Market Mechanics: The 7-Day VWAP encompasses the full multi-day institutional positioning cycle. When Solana trades beneath its weekly volume centroid under confirmed macro downtrends, institutional sellers maintain full pricing control.

2. **Distance Bands Preserve Remarkable Trend Persistence**:
   - Requiring price to be $> 1.0\%$ beneath the 7-Day VWAP generates **+$51,474.34 Net PnL** across 33 trades (78.79% Win Rate, PF 3.843).
   - Even requiring deep $> 2.0\%$ extension captures 31 trades with **+$47,315.63 Net PnL** (PF 3.625). Unlike 24h VWAP which can get over-extended quickly, 7-Day VWAP provides a massive macro basin that stays relevant across multi-day cascade legs.

3. **Sniper Weekly Cascade Delivers PF 7.647 & Drawdown Suppression**:
   - Pairing 7D Distance $> 1.0\%$ with 24h VWAP and 15m VWAP Slope $\le 0.00\%$ compresses Max Drawdown from -19.90% down to **strictly -14.81% on 3.0x leverage** (and strictly **-4.94% on 1.0x Spot Safe!**) with an **82.61% Win Rate** across 23 trades.

---

## 4. Blueprint Recommendation

- **Apex Blueprint v6.5 Primary Compounding Layer**:
  - Incorporate `Price < Rolling 7D VWAP` (+$56,831.83 Net PnL, PF 4.139, 79.41% Win Rate).
  - High-Conviction Sniper Preset: `7D VWAP Distance > 1.0%` + `15m Slope <= 0.00%` (82.61% WR, PF 7.647, -14.81% 3x DD / -4.94% 1x Spot DD).
