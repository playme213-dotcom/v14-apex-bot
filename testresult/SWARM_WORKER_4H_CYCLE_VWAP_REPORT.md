# Sprint 16 Report: Prior 4H Cycle VWAP Step-Down Audit
**Author**: `vwap-specialist`  
**Dataset**: Full 1-Year Continuous 1-Minute Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 bars)  
**Date**: November 24, 2026  

---

## 1. Executive Summary

In Sprint 16, `vwap-specialist` evaluated **Prior 4H Cycle VWAP Step-Down Dynamics** across the continuous 524,161 1m bars dataset.

We audited five structural configurations:
1. **Baseline**: Price $\le$ Rolling 24h VWAP.
2. **Prior 4H Cycle VWAP Only**: Price $\le Prior\ 4H\ Cycle\ VWAP$.
3. **4H Cycle VWAP Step-Down Only**: $Cycle\ VWAP[t-1] < Cycle\ VWAP[t-2]$.
4. **Dual Cycle Alignment**: Price $\le$ 24h VWAP **AND** Cycle Step-Down True.
5. **Sniper Cycle Confluence**: Dual Alignment + 15m VWAP Slope $\le 0.00\%$.

All tests were executed under realistic institutional friction conditions (0.06% taker fees, 0.02% slippage, 3.0x leverage).

---

## 2. Quantitative Results Table

| Variant | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown (3x) | Max Drawdown (1x Spot) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Price $\le$ Rolling 24h VWAP)** | 31 | 77.42% | +$38,662.18 | +386.62% | 3.421 | -19.90% | -6.63% |
| **Price $\le$ Prior 4H Cycle VWAP Only** | 27 | 77.78% | **+$40,801.12** | **+408.01%** | **4.728** | **-19.90%** | **-6.63%** |
| **4H Cycle VWAP Step-Down Only ($Cycle[t-1] < Cycle[t-2]$)** | 23 | **78.26%** | +$22,936.83 | +229.37% | **4.460** | **-13.14%** | **-4.38%** |
| **Dual Cycle Alignment (24h VWAP + Step-Down)** | 16 | 75.00% | +$9,872.33 | +98.72% | 3.090 | -14.69% | -4.90% |
| **Sniper Cycle Confluence (Dual + Slope $\le 0.0\%$)** | 13 | 69.23% | +$3,932.71 | +39.33% | 1.837 | -14.69% | -4.90% |

---

## 3. Key Findings & Market Mechanics

1. **Prior 4H Cycle VWAP Outperforms 24h Rolling Anchor**:
   - Gating entries beneath the **Prior 4H Cycle VWAP** alone lifts Profit Factor from 3.421 to **4.728** and surges Net PnL from +$38,662 to **+$40,801.12**, maintaining a **77.78% Win Rate** across 27 trades.
   - The prior 4H cycle VWAP represents the completed volume-weighted benchmark of the immediate preceding block, making it a cleaner structural resistance anchor than the trailing 24h average.

2. **Cycle VWAP Step-Down Slashes Drawdown by -34.0%**:
   - Requiring the prior cycle VWAP to be stepping down from the cycle before it ($Cycle[t-1] < Cycle[t-2]$) compresses 1-Year Max Drawdown on 3.0x leverage from **-19.90% down to strictly -13.14%** (and strictly **-4.38% on 1.0x Spot**), with a strong **78.26% Win Rate** and **PF 4.460** across 23 trades.

3. **Confluence Tradeoff (Over-Filtering Trap)**:
   - Stacking both 24h VWAP and 4H Cycle Step-Down alongside a 15m VWAP slope cap drops trades to 13 and degrades Profit Factor to 1.837 due to multi-layer timing lag.
   - Using either `Price <= Prior 4H Cycle VWAP` (alpha expansion) OR `Cycle Step-Down` (drawdown reduction) is strictly optimal.

---

## 4. Blueprint Recommendation

- **Compounding Presets**: `Price <= Prior 4H Cycle VWAP` delivers superior capital efficiency (PF 4.728, +$40,801 Net PnL).
- **Prop Firm Preservation Presets**: `4H Cycle VWAP Step-Down` limits Max Drawdown to strictly -13.14% at 3.0x (-4.38% at 1x Spot) while maintaining 78.26% Win Rate.
