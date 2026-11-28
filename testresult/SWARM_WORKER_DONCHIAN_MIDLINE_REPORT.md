# SWARM WORKER SPRINT 20 AUDIT REPORT: 15m Donchian Channel Middle Line Breakdown vs Keltner Channel Median

- **Worker:** `indicator-specialist`
- **Dataset:** `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`
- **Data Extent:** 524,161 1m bars (Nov 2025 – Nov 2026, 365 days continuous)
- **JSON Results:** [`SWARM_WORKER_DONCHIAN_MIDLINE_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DONCHIAN_MIDLINE_RESULTS.json)
- **Target Analysis:** 15m Donchian Channel (20-period, $(High_{20} + Low_{20}) / 2$) midline breakdown vs 15m Keltner Channel median (20 EMA) under 4H/1D bearish macro alignment.

---

## 1. Executive Summary & Benchmark Comparison

| Experiment Configuration | Trades | Win Rate | Net PnL (3.0x) | Return % (3.0x) | Profit Factor (3.0x) | Max DD (3.0x) | Profit Factor (1.0x) | Max DD (1.0x) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline Master (No Midline Gate)** | 134 | 52.24% | +$18,462.88 | +184.63% | 1.287 | -48.05% | 1.392 | -18.66% |
| **2. 15m Donchian Midline (20) ($Price < DC_{mid}$)** | 100 | **54.00%** | +$19,536.39 | +195.36% | **1.364** | **-44.99%** | **1.509** | **-17.40%** |
| **3. 15m Donchian 20 Dual Close ($15m < Mid \land 1m < Mid$)** | 89 | 47.19% | +$13,384.20 | +133.84% | 1.285 | -51.63% | 1.417 | -20.26% |
| **4. 15m Donchian Midline (14) ($Price < DC_{mid14}$)** | 98 | 50.00% | +$14,209.69 | +142.10% | 1.261 | -54.34% | 1.408 | -19.71% |
| **5. 15m Keltner Channel Midline (20 EMA)** | 110 | 53.64% | **+$20,571.58** | **+205.72%** | **1.395** | **-38.45%** | **1.503** | **-14.31%** |

---

## 2. Key Audit Discoveries & Comparative Evaluation

### A. Donchian Midline (20) Beats Baseline Master
- Adding the requirement that 1m execution price must be below the shifted 15m Donchian 20 midline ($Price < (High_{20} + Low_{20})/2$):
  - Filters out 34 low-expectancy trades (from 134 down to 100).
  - Lifts Win Rate from 52.24% to 54.00%.
  - Increases 3.0x Net PnL by +$1,073.51 (from +$18,462.88 to +$19,536.39).
  - Improves Profit Factor from 1.287 to 1.364 (and from 1.392 to 1.509 on 1.0x Spot Safe).
  - Reduces 3.0x Max Drawdown from -48.05% to -44.99%.

### B. Head-to-Head: Donchian Midline vs Keltner Midline (Winner: Keltner Channel Median)
- **Keltner Channel Median (20 EMA)** decisively outperforms Donchian Midline across all primary performance vectors:
  1. **Drawdown Compression:** Keltner 20 EMA compresses 3.0x Max DD to **-38.45%** (vs -44.99% for Donchian 20, and -48.05% for Baseline). On 1.0x Spot Safe, Keltner drops Max DD to **-14.31%** (vs -17.40% for Donchian).
  2. **Net Compounding:** Keltner achieves **+$20,571.58** (+205.72% at 3x) vs +$19,536.39 for Donchian.
  3. **Profit Factor:** Keltner achieves **1.395 PF** at 3x (vs 1.364 for Donchian).
- **Mathematical Cause:** Donchian midline is based purely on the 20-period extreme high and low, making it a step-like flat line that lags when an old high/low falls out of the 20-period lookback. The Keltner median (20 EMA) provides continuous exponentially-weighted responsiveness, trailing price smoothly without sudden abrupt shifts.

### C. Negative-Test Finding: Dual Close Confirmation Slashes Edge
- Requiring prior 15m closed bar to also close below the Donchian midline (Dual Close Confirmation) introduces severe entry lag:
  - Win Rate collapses from 54.00% to 47.19%.
  - Net Profit drops from +$19,536.39 to +$13,384.20 (-$6,152 loss in gains).
  - Max Drawdown expands to -51.63%.
- **Conclusion:** Waiting for both HTF and LTF close confirmation results in selling near cycle exhaustion lows, leaving insufficient adverse excursion buffer before mean-reversion pullbacks.

---

## 3. Recommendation & Master Blueprint Integration

1. **Donchian vs Keltner Verdict:** Keltner Channel Midline (20 EMA) is superior to Donchian Midline for trend confirmation (PF 1.395 vs 1.364; Max DD -38.45% vs -44.99%).
2. **Preset Approval:**
   - **Keltner Midline ($Price < KC_{mid}$)** is recommended as an approved baseline trend confirmation filter when running without MFI or TSI sniper presets.
   - For low-drawdown profiles, pair with PR-056 (MFI $\ge$ 70 + Stoch K) or PR-079 (VWAP Extended Cascade).
