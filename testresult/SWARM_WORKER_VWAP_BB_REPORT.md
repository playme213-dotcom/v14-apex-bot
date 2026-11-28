# Worker Report: VWAP, Bollinger Bands & Volume Profiles Exploration

## 1. Executive Summary
- **Dataset Evaluated**: 264,926 continuous 1-minute bars (`SOL_USDT_1m_6months.csv` from May 2026 to Nov 2026).
- **Parameter Combinations Tested**: 252 full iterations systematically traversing:
  - **Dynamic Intraday VWAP Modes**: `none`, `below_vwap`, `below_vwap_02pct`, `reject_vwap`, `touch_vwap_sd15` (+1.5 SD), `touch_vwap_sd20` (+2.0 SD), `touch_vwap_sd25` (+2.5 SD).
  - **15m Bollinger Band Rejection Modes**: `none`, `touch_bb15` (1.5 SD test), `touch_bb20` (2.0 SD test), `touch_bb25` (2.5 SD test), `below_bb20` (expansion avoidance), `above_bb_mid` (upper band mean-reversion).
  - **Volume Breakout Multipliers**: `0.70x`, `0.85x`, `1.00x`, `1.25x`, `1.50x`, `2.00x` of 20-bar Volume Moving Average.
- **Audit Artifacts Saved**:
  - Full JSON metrics: `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_BB_RESULTS.json`
  - Optimization script: `/home/local-ai/v21/run_vwap_bb_specialist_optimization.py`

---

## 2. Quantitative Performance Comparison

| Configuration Mode | VWAP Filter | 15m BB Filter | Vol Factor | Trades | Win Rate | Net PnL ($10k Init) | Return % | Profit Factor | Max DD |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Global Unconstrained Best** | `none` | `none` | `0.70x` | 180 | 45.00% | +$12,019.76 | +120.20% | 1.824 | -8.42% |
| **Worker 3 Calibrated Baseline** | `none` | `none` | `0.85x` | 179 | 44.69% | +$11,929.19 | +119.29% | 1.877 | -7.03% |
| **BB Expansion Filter Best** | `none` | `below_bb20` | `0.70x` | 176 | 43.75% | +$10,612.54 | +106.13% | 1.794 | -8.42% |
| **BB Expansion Filter Safe** | `none` | `below_bb20` | `0.85x` | 177 | 42.94% | +$10,351.48 | +103.51% | 1.791 | -7.03% |
| **VWAP Baseline Trend Short** | `below_vwap_02pct`| `none` | `0.85x` | 149 | 40.27% | +$5,714.32 | +57.14% | 1.588 | -9.22% |
| **VWAP Strict Below** | `below_vwap` | `none` | `0.85x` | 129 | 40.31% | +$4,343.28 | +43.43% | 1.544 | -7.24% |
| **15m BB 1.5 SD Rejection** | `none` | `touch_bb15` | `0.85x` | 93 | 38.71% | +$3,400.73 | +34.01% | 1.481 | -8.71% |
| **15m BB 2.0 SD Rejection** | `none` | `touch_bb20` | `0.85x` | 73 | 36.99% | +$2,815.60 | +28.16% | 1.563 | -10.95% |
| **VWAP +1.5 SD Envelope** | `touch_vwap_sd15`| `none` | `0.85x` | 51 | 35.29% | +$1,945.04 | +19.45% | 1.610 | -5.87% |
| **VWAP +2.0 SD Envelope** | `touch_vwap_sd20`| `none` | `0.85x` | 34 | 38.24% | +$1,871.59 | +18.72% | 2.068 | -4.63% |
| **VWAP Exhaustion Sniper (+2.5 SD)**| `touch_vwap_sd25`| `none` | `0.85x` | 9 | 55.56% | +$1,113.32 | +11.13% | **4.618** | **-1.50%** |
| **VWAP Direct Retest/Reject** | `reject_vwap` | `none` | `0.85x` | 36 | 47.22% | +$1,023.67 | +10.24% | 1.596 | -4.89% |

---

## 3. Key Findings & Confluence Insights

1. **Intraday VWAP as a Restrictive Filter vs. Sniper Setup**:
   - Requiring price to be strictly below VWAP (`below_vwap`) prematurely blocks early breakdown shorts where price is executing a liquidity sweep wick just above VWAP before tumbling lower. This cut trade count from 179 to 129 and reduced Net PnL from +$11.9k to +$4.3k.
   - However, **Dynamic Standard Deviation Envelopes** serve as an elite sniper filter: trades that pierced **+2.0 SD** and **+2.5 SD** intraday VWAP envelopes yielded remarkable Profit Factors of **2.068** and **4.618** with drawdown capped at a mere **-1.50%**.

2. **15m Bollinger Band Rejection vs. Expansion Avoidance**:
   - `below_bb20` (requiring the 1m bar not to close above the 15m Upper BB) preserves 98.3% of baseline volume (177 trades vs 179) and delivers +$10,351.48 net profit, effectively filtering out false shorts during parabolic 15m explosive rallies.
   - Touching the outer 2.0/2.5 bands on 15m confirms strong resistance but reduces trade frequency drastically (73 and 32 trades respectively).

3. **Volume Breakout Confirmation**:
   - The optimal volume threshold remains **0.85x of the 20-period moving average**. Lowering to 0.70x slightly increases gross PnL (+$12,019 vs +$11,929) but worsens maximum drawdown from -7.03% to -8.42%. Increasing volume to >1.25x prematurely filters out high-R swing sweeps where volume dries up at the extreme wick before the drop.

---

## 4. Recommendation for Grand Unified Engine
- Retain the baseline 0.85x volume factor and swing-high liquidity sweep structure.
- Add `below_bb20` as a safety regime filter to block shorts during upper-band Bollinger breakouts.
- Utilize VWAP +2.0 SD and +2.5 SD envelope touches as **high-conviction position sizing multipliers** (e.g., scaling position size 1.5x on exhaustion wick confirmation).
