# Sprint 26: Anchored VWAP from Monthly Peak High Across 524,161 1m Bars

## Executive Summary & Definitive Negative-Test Finding
Sprint 26 investigated **15m VWAP Anchored from the Monthly Peak High (MAVWAP)** across the full 1-year continuous dataset (524,161 1m bars, SOL/USDT Nov 2025 – Nov 2026, $60.13 to $148.74) to determine whether monthly peak anchoring provides superior multi-month overhead supply confirmation without trade starvation or momentum lag.

### Core Discoveries:
1. **Trade Starvation Is NOT the Failure Mode, but Over-Inclusiveness and Inertia Are**:
   - The Monthly High AVWAP does not starve trades (54 trades vs 49 baseline trades).
   - However, because the monthly peak is often set weeks prior during macro volatility, by mid-to-late month the Monthly AVWAP sits far above the current market price ($10 to $30 higher). 
   - Consequently, `Price <= Monthly High AVWAP` is almost always trivially `True` throughout entire bear months, providing **zero micro or meso-structural resistance filtering**.
2. **Degradation Across All Primary Edge Metrics**:
   - **Baseline (Rolling 24h VWAP)**: 49 trades, 46.94% Win Rate, +$14,874.62 Net PnL, Profit Factor 1.745, Max DD -34.99%.
   - **Monthly High AVWAP Alone**: 54 trades, 46.30% Win Rate, +$14,131.08 Net PnL (-5.0% profit decay), Profit Factor 1.657, Max DD -37.17% (worse drawdown!).
   - **Monthly High AVWAP Distance > 1.5%**: Cuts Net PnL in half to +$7,403.69 (+74.04%) with PF 1.447 and Max DD -37.17%.
3. **Contrast with Weekly High AVWAP (PR-128)**:
   - Weekly High AVWAP resets weekly, providing tight overhead supply structure that produced **+$52,185.35 Net PnL (PF 4.066, WR 79.41%)** and compressed Max DD to strictly **-10.50%** (Sniper PF 9.179).
   - In contrast, Monthly High AVWAP has too much inertia; monthly anchors span up to 43,200 bars, diluting recent volume flow dynamics.

---

## Systematic Performance Matrix (524,161 1m Bars)

| Strategy Mode | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max DD (3.0x) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Price <= Rolling 24h VWAP)** | 49 | 46.94% | +$14,874.62 | +148.75% | 1.745 | -34.99% |
| **Monthly High AVWAP Alone (`Price <= MAVWAP`)** | 54 | 46.30% | +$14,131.08 | +141.31% | 1.657 | -37.17% |
| **Dual 24h VWAP + Monthly High AVWAP** | 49 | 46.94% | +$14,874.62 | +148.75% | 1.745 | -34.99% |
| **Monthly High AVWAP Distance > 1.5%** | 49 | 44.90% | +$7,403.69 | +74.04% | 1.447 | -37.17% |
| **Sniper Monthly High AVWAP (MAVWAP + 15m Slope <= 0.0%)** | 42 | 50.00% | +$12,426.71 | +124.27% | 1.775 | -32.79% |

---

## Recommendation for Master Blueprint v6.5

- **Formally REJECT Monthly Peak High Anchored VWAP as an active entry gate**:
  - The monthly cycle length causes excessive inertia and fails to differentiate high-conviction bear breakdown regimes from late-stage exhausted chop.
- **Maintain Hierarchy of Tested Anchors**:
  - **Weekly High AVWAP (PR-128)**: Champion macro anchor (+$52,185 Net PnL, PF 4.066 / 9.179 sniper, Max DD -10.50%).
  - **Daily Swing High AVWAP (PR-118)**: Champion intraday anchor (PF 4.305, 0.000% ruin probability across 10,000 Monte Carlo runs).
  - **4H Block VWAP (PR-086)**: Champion multi-session filter (PF 4.948, Max DD -10.50%).

---

## Deliverables
- Strategy Script: [`/home/local-ai/v21/run_vwap_sprint26_monthly_avwap.py`](file:///home/local-ai/v21/run_vwap_sprint26_monthly_avwap.py)
- Metrics Output: [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTHLY_AVWAP_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTHLY_AVWAP_RESULTS.json)
- Summary Report: [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTHLY_AVWAP_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MONTHLY_AVWAP_REPORT.md)
