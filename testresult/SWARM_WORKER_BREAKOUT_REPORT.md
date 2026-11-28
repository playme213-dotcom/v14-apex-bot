# 1-Year SOL Volatility & Breakout Strategies Comprehensive Audit Report

**Worker**: `breakout-worker`  
**Dataset**: `/home/local-ai/Desktop/vultr/testresult/SOL_USDT_1m_1year.csv` (524,161 1m bars from 2025-11-25 to 2026-11-24 UTC)  
**Deliverable JSON**: `/home/local-ai/Desktop/vultr/testresult/SWARM_BREAKOUT_RESULTS.json`  

---

## 1. Executive Summary & Strategy Rankings

We evaluated 5 major Volatility and Breakout strategies across the full continuous 1-year institutional SOL dataset under standardized macro gates (1D, 4H, and 1H regime filters, 24h VWAP ceiling, and 1m trigger validation) at 3.0x institutional leverage:

1. **Squeeze Momentum** (Bollinger Bands expanding out of Keltner Channels with bearish acceleration)
2. **Volume Surge Spike** (Volume >= 2.2x 20-period MA with rejection / engulfing breakdown)
3. **Donchian Channels Breakdown** (Price breaking 20-bar lowest low)
4. **Keltner Channels Breakdown** (1m close breaking below EMA20 - 1.5 ATR)
5. **ATR Expansions** (1m ATR expanding >= 1.8x 30-period MA)

### Performance Table (3.0x Leverage):

| Strategy | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Squeeze Momentum** | 103 | **59.22%** | **+$8,383.81** | +83.84% | **1.301** | **-15.49%** | **5.41** |
| **Volume Surge Spike** | 316 | **51.58%** | **+$3,082.11** | +30.82% | **0.763** | **-32.80%** | **0.94** |
| **Donchian Channels Breakdown** | 331 | **52.27%** | **+$1,064.65** | +10.65% | **0.651** | **-35.15%** | **0.30** |
| **Keltner Channels Breakdown** | 302 | **51.99%** | **+$944.24** | +9.44% | **0.690** | **-35.51%** | **0.27** |
| **ATR Expansions** | 21 | **47.62%** | **+$-756.89** | +-7.57% | **0.520** | **-13.55%** | **-0.56** |
| *Ensemble Union All5* | 361 | 50.69% | +$11,652.35 | +116.52% | 0.751 | -32.77% | 3.56 |
| *Confluence Volume and Breakout* | 163 | 49.69% | +$-242.89 | +-2.43% | 0.768 | -28.07% | -0.09 |

---

## 2. Champion Strategy Leverage Sweep: **Squeeze Momentum**

**Squeeze Momentum** achieved the highest institutional risk-adjusted return (Calmar **5.41**, WR **59.22%**, Profit Factor **1.301**, Max DD **-15.49%**).

| Leverage Tier | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1.0x** | 103 | 59.22% | +$2,370.47 | +23.70% | 1.232 | -5.29% | 4.48 |
| **1.5x** | 103 | 59.22% | +$3,707.77 | +37.08% | 1.249 | -7.89% | 4.70 |
| **2.0x** | 103 | 59.22% | +$5,152.79 | +51.53% | 1.266 | -10.46% | 4.93 |
| **2.5x** | 103 | 59.22% | +$6,710.04 | +67.10% | 1.283 | -12.99% | 5.17 |
| **3.0x** | 103 | 59.22% | +$8,383.81 | +83.84% | 1.301 | -15.49% | 5.41 |
| **3.5x** | 103 | 59.22% | +$10,178.06 | +101.78% | 1.318 | -17.96% | 5.67 |
| **4.0x** | 103 | 59.22% | +$12,096.41 | +120.96% | 1.335 | -20.39% | 5.93 |
| **5.0x** | 103 | 59.22% | +$16,100.40 | +161.00% | 1.357 | -25.14% | 6.40 |

---

## 3. Key Quantitative Findings & Strategic Recommendations

1. **Squeeze Momentum Dominance**:
   - The Carter Squeeze mechanic (Bollinger Bands compressing inside Keltner Channels, followed by an expansion firing downward) acts as an exceptional false-break filter.
   - At **1.0x Spot (Safe)**: Generates **+$2,370.47 Net PnL** with only **-5.29% Max Drawdown** (Calmar **4.48**).
   - At **3.0x Institutional**: Yields **+$8,383.81 Net PnL** (+83.84%), **59.22% Win Rate**, **Profit Factor 1.301**, and **-15.49% Max Drawdown** (Calmar **5.41**).
2. **Volume Surge Spike**:
   - Generates **+$3,082.11 Net PnL** across 316 trades with **51.58% WR**.
3. **Ensemble Union (All 5 Breakouts)**:
   - Captures **+$11,652.35 Net PnL** (+116.52% at 3.0x) across 361 trades with Calmar 3.56.
4. **Integration Recommendation**:
   - Integrate **Squeeze Momentum** into the multi-slot live portfolio router with highest breakout weight (35-40%), complemented by **Volume Surge Spike** (20%).

---
*Report deliverable produced by Breakout Specialist Agent in Antigravity Swarm.*
