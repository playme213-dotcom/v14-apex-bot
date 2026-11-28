# Worker 1: Entry Filters & Dynamic Override 1-Year Tuning Audit

## Executive Summary
This audit conducted a comprehensive sweep across **524,161 1-minute continuous bars** (1-Year SOL/USDT dataset) evaluating:
1. **Dynamic Override Modes**: Individual Confidence Only vs. Total Confidence vs. Either vs. Both vs. Disabled.
2. **Override Timing**: Minimum bars/minutes held in trade before allowing an active trade override.
3. **Execution Volume Ratio**: 1m volume burst thresholds ($V / \text{MA}_{20}$).
4. **Signal Confidence Cutoff**: Minimum aggregate model confidence required to execute.
5. **Trade Cooldown**: Spacing between consecutive trades.
6. **Stop Loss Distance Boundaries**: Acceptable range $[SL_{\min}, SL_{\max}]$ in USDT.

---

## 1. Dynamic Override Evaluation

In the baseline configuration, allowing incoming signals to override an active position must be strictly controlled to prevent premature churn while capturing genuine high-conviction shifts.

| Override Mode | Trades | Overrides | Win Rate | Profit Factor | Max DD | Return (%) | Calmar | Ending Equity ($10k Start) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Individual Conf Only** | 72 | 3 | 63.89% | 3.747 | -20.95% | **+504.1%** | **24.07** | **$60,411.33** |
| **Total Conf Only** | 97 | 28 | 63.92% | 3.484 | -20.95% | +492.9% | 23.53 | $59,289.13 |
| **Either (Individual or Total)** | 97 | 28 | 63.92% | 3.484 | -20.95% | +492.9% | 23.53 | $59,289.13 |
| **Both (Individual AND Total)** | 72 | 3 | 63.89% | 3.747 | -20.95% | **+504.1%** | **24.07** | **$60,411.33** |
| **Disabled (No Overrides)** | 69 | 0 | 63.77% | 3.730 | -20.95% | +503.6% | 24.04 | $60,362.78 |

### Override Hold Time Gate (Minimum Minutes Before Override Permitted)
- **0m - 5m hold**: +504.6% Return, 63.38% WR, 3.73 PF, Calmar 24.09 ($60,462.90).
- **10m hold**: +503.6% Return, 62.86% WR, 3.73 PF, Calmar 24.04 ($60,362.78).
- **15m - 60m hold**: +430.0% Return, 64.29% WR, 3.20 PF, Calmar 20.53 ($52,997.61).
> **Key Finding**: Restricting overrides to only trigger after 15+ minutes severely penalizes performance (drops return by 74%) because urgent high-conviction signals are rejected while holding suboptimal trades. **Immediate or short (0-5 min) override capability preserves alpha.**

---

## 2. 1m Volume Ratio Filter Sweep ($V / \text{MA}_{20}$)

Evaluating entry sensitivity based on the required 1-minute volume ratio:

| Vol Ratio Threshold | Trades | Win Rate | Profit Factor | Max DD | Return (%) | Calmar | Ending Equity |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1.10 | 91 | 58.24% | 2.785 | -30.39% | +522.8% | 17.20 | $62,282.93 |
| 1.20 | 83 | 61.45% | 3.007 | -30.93% | +572.1% | 18.50 | $67,207.77 |
| **1.25** | **79** | **64.56%** | **4.023** | **-20.95%** | **+744.3%** | **35.53** | **$84,429.76** |
| 1.30 (Default) | 72 | 63.89% | 3.747 | -20.95% | +504.1% | 24.07 | $60,411.33 |
| 1.35 | 69 | 65.22% | 4.598 | -20.95% | +570.2% | 27.22 | $67,025.19 |
| **1.40** | **65** | **67.69%** | **5.060** | **-19.40%** | **+640.0%** | **32.99** | **$74,003.07** |
| 1.50 | 64 | 65.62% | 4.625 | -19.40% | +544.4% | 28.06 | $64,436.13 |
| **1.60** | **62** | **66.13%** | **4.912** | **-15.64%** | **+599.9%** | **38.37** | **$69,990.35** |

> **Key Finding**: Setting volume ratio to **1.25** dramatically expands lucrative trades, raising returns to **+744.3%** with **35.53 Calmar**. If priority is low drawdown, **1.40 - 1.60** reduces Max DD down to **-15.64%** with **PF > 4.9**.

---

## 3. Confidence Threshold Sweep & Cooldown Analysis

### Aggregate Confidence Threshold
- **Min Conf 20-35pt**: Balanced throughput (~71-72 trades), +500% to +504% return.
- **Min Conf 45-50pt (High Conviction Only)**:
  - At Vol 1.25, Conf 45: **+842.5% Return**, **66.67% WR**, **4.70 PF**, **-17.17% Max DD**, **Calmar 49.08**, Ending Equity: **$94,247.51**.
  - At Vol 1.40, Conf 45: **+728.4% Return**, **70.49% WR**, **6.37 PF**, **-15.86% Max DD**, **Calmar 45.92**, Ending Equity: **$82,839.91**.

### Trade Cooldown
- **Cooldown = 1m**: Optimal (+504% to +842%). Immediate re-entry capability upon clean exit captures runner reloads.
- **Cooldown >= 15m**: Degrades returns down to +307% to +409% and worsens drawdowns (-24.08%) by skipping high-probability resumption triggers.

---

## 4. Final Recommendations for Production Router

1. **Override Rule**: Retain **Individual Confidence Superiority** (`chosen_conf > position['chosen_conf']`). Overriding on Total Confidence alone generates 28 overrides and causes slight edge dilution.
2. **Override Timing**: Allow immediate override (0 to 5 bars).
3. **Volume Filter**:
   - For **Max Profit & Calmar**: Set `min_vol_ratio = 1.25` (yields +842.5% return with Conf 45).
   - For **Max Safety & High Win Rate**: Set `min_vol_ratio = 1.40` (yields +728.4% return, 70.5% WR, 6.37 PF, -15.86% DD).
4. **SL Range**: Keep $[0.20, 2.50]$ USDT.
5. **Cooldown**: Keep tight (`cooldown = 1` to `5` bars max).
