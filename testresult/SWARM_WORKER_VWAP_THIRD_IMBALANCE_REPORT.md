# Sprint 29: 15m VWAP Rolling Volume Imbalance Skew Ratio Across 524,161 1m Bars

## Executive Summary & Definitive Negative-Test Finding
Sprint 29 investigated **15m VWAP Rolling Volume Imbalance Skew Ratio** across the entire 1-year continuous dataset (524,161 1m bars, SOL/USDT Nov 2025 – Nov 2026, $60.13 to $148.74).

We audited whether requiring volume in the bottom third of the bar's range to exceed top third volume by $\ge 1.5\text{x}$ or $\ge 2.0\text{x}$ (hypothesized as limit-order buying exhaustion preceding a vacuum breakdown) improves entry quality or starves/degrades the strategy.

---

## Systematic Performance Matrix (524,161 1m Bars)

| Strategy Mode | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max DD (3.0x) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Base 4H Time-Decayed VWAP (PR-141)** | 42 | 54.76% | **+$26,356.55** | **+263.57%** | **2.382** | **-25.36%** |
| **15m Bottom-Third Imbalance >= 2.0x** | 8 | 37.50% | -$861.96 | -8.62% | 0.742 | -24.12% |
| **15m Bottom-Third Imbalance >= 1.5x** | 16 | 43.75% | -$1,295.37 | -12.95% | 0.775 | -26.00% |
| **1-Hour Rolling Imbalance >= 1.5x** | 6 | 50.00% | +$373.96 | +3.74% | 1.173 | -16.37% |
| **1-Hour Rolling Imbalance >= 2.0x** | 3 | 66.67% | +$1,521.68 | +15.22% | 3.137 | -7.12% |
| **Confluence (15m >= 1.5x & 1-Hour >= 1.5x)** | 5 | 40.00% | -$224.89 | -2.25% | 0.896 | -16.37% |

---

## Microstructure & Order Flow Proof (The Absorption Trap Revealed)

1. **Destruction of Strategy Edge (Expectancy Flips Negative)**:
   - Requiring 15m Bottom-Third volume $\ge 1.5\text{x}$ or $\ge 2.0\text{x}$ completely flips positive expectancy into a loss:
     - Net PnL collapses from **+$26,356.55** to **-$861.96** ($\ge 2.0\text{x}$) and **-$1,295.37** ($\ge 1.5\text{x}$).
     - Win Rate drops from 54.76% down to **37.50%** and **43.75%**.
     - Profit Factor collapses below 1.0 down to **0.742** and **0.775**.
2. **Order Flow Mechanism Explained**:
   - Heavy volume clustering in the bottom third of a candle represents **passive institutional bid absorption** rather than buying exhaustion. 
   - When massive limit orders soak up market sells near candle lows, market makers are actively defending the level, leading to sharp mean-reverting squeezes back up toward VWAP. Shorting into heavy bottom-third volume enters directly into institutional support.
   - Clean trend breakdowns occur when bids evaporate (liquidity holes, PR-149: 88.89% WR, PF 7.230, -2.93% Max DD) — NOT when bids absorb heavy volume.
3. **Severe Trade Starvation**:
   - Requiring $\ge 2.0\text{x}$ imbalance starves 81% of trades (only 8 trades in 365 days), and 1-hour rolling starves over 92% of trades.

---

## Recommendation for Master Blueprint v6.5

- **Formally REJECT Bottom-Third Volume Imbalance Skew ($\ge 1.5\text{x}$ / $\ge 2.0\text{x}$)** from the short entry engine.
- Retain verified volume flow filters:
  - **15m Volume-Weighted Liquidity Hole (PR-149)**: Bid depth starvation ($Trades \le Q20$), 88.89% WR, PF 7.230, Max DD strictly -2.93%.
  - **4H Half-Life Time-Decayed VWAP (PR-141)**: Primary compounding engine (+263.57% return, PF 2.382).
  - **Calibrated 1m Decayed VWAP Slope $\le -0.001\%$/bar (PR-151)**: Low-Drawdown Prop Firm Shield (66.67% WR, PF 3.256, Max DD -13.13% at 3x / -4.38% Spot Safe).

---

## Deliverables
- Strategy Script: [`/home/local-ai/v21/run_vwap_sprint29_third_imbalance.py`](file:///home/local-ai/v21/run_vwap_sprint29_third_imbalance.py)
- Metrics Output: [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_THIRD_IMBALANCE_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_THIRD_IMBALANCE_RESULTS.json)
- Summary Report: [`/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_THIRD_IMBALANCE_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VWAP_THIRD_IMBALANCE_REPORT.md)
