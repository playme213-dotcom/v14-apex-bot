# SWARM WORKER SPRINT 22 AUDIT REPORT: 15m Hull Moving Average (HMA 21 & HMA 14 Slope <= 0)

- **Worker:** `indicator-specialist`
- **Dataset:** `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`
- **Data Extent:** 524,161 1m bars (Nov 2025 – Nov 2026, 365 days continuous)
- **JSON Results:** [`SWARM_WORKER_HULL_MA_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_HULL_MA_RESULTS.json)
- **Target Analysis:** 15m Hull Moving Average (HMA 21 slope $\le$ 0 vs HMA 14) zero-lag weighted smoothing performance.

---

## 1. Executive Summary & Benchmark Comparison

| Experiment Configuration | Trades | Win Rate | Net PnL (3.0x) | Return % (3.0x) | Profit Factor (3.0x) | Max DD (3.0x) | Profit Factor (1.0x) | Max DD (1.0x) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline Master (No HMA Gate)** | 134 | 52.24% | +$18,462.88 | +184.63% | 1.287 | -48.05% | 1.392 | -18.66% |
| **2. Directive: 15m HMA 21 Slope $\le$ 0** | 82 | 48.78% | +$11,885.56 | +118.86% | 1.308 | -45.56% | 1.488 | -17.44% |
| **3. 15m HMA 21 Slope $\le$ 0 $\land$ Price < HMA 21** | 75 | 45.33% | +$4,565.45 | +45.65% | 1.151 | -50.25% | 1.286 | -19.90% |
| **4. 15m HMA 14 Faster Smoothing (Slope $\le$ 0)** | 87 | **51.72%** | **+$35,665.18** | **+356.65%** | **1.498** | **-43.92%** | **1.621** | **-16.55%** |
| **5. 15m HMA 21 Momentum Acceleration (Slope < -0.05)** | 57 | 43.86% | +$16,939.85 | +169.40% | **1.538** | **-39.01%** | **1.688** | **-14.77%** |

---

## 2. Key Audit Discoveries & Comparative Evaluation

### A. The 15m HMA 14 Compounding Breakthrough (+356.65% Return, PF 1.498)
- While the standard 21-period HMA slope $\le$ 0 filters out profitable early reversals, **15m HMA 14 Faster Smoothing (Slope $\le$ 0)** achieves massive outperformance:
  - **Net Compounding Nearly Doubles Baseline:** Surges 3.0x Net PnL from +$18,462.88 to **+$35,665.18 (+356.65% return)** across 87 trades (+93.2% net dollar increase).
  - **Profit Factor Surges:** Lifts from 1.287 to **1.498** at 3.0x (and from 1.392 to **1.621** on 1.0x Spot Safe!).
  - **Drawdown Compressed:** Compresses 3.0x Max DD from -48.05% down to **-43.92%** (and down to **-16.55%** on 1.0x Spot Safe).
- **Mathematical Mechanism:** HMA 14 uses $\sqrt{14} \approx 3.7$ bar final WMA smoothing on the difference $(2 \cdot WMA_7 - WMA_{14})$, eliminating phase lag while filtering out micro-noise wicks.

### B. Negative-Test Finding: Dual Price < HMA 21 Filter Degrades Expectancy
- Forcing both HMA 21 slope $\le$ 0 AND 1m Price < HMA 21 collapses Net Return by -75% (from +$18,462 to +$4,565) and inflates Max DD to -50.25%, confirming that requiring price to already trade below the HMA curve induces entry lag.

---

## 3. Recommendation & Master Blueprint Integration

1. **Master Compounding Candidate:**
   - Crown **15m HMA 14 Slope $\le$ 0** as an approved high-alpha trend smoothing filter (+356.65% Net PnL, PF 1.498 / 1.621).
2. **Rejection:**
   - Formally reject dual HMA level gating (Price < HMA 21) due to entry lag.
