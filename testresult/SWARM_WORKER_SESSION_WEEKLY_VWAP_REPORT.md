# Sprint 17 Report: Intraday Session VWAP (00:00 UTC) vs Weekly VWAP Confluence Audit
**Author**: `vwap-specialist`  
**Dataset**: Full 1-Year Continuous 1-Minute Dataset (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`, 524,161 bars)  
**Date**: November 24, 2026  

---

## 1. Executive Summary

In Sprint 17, `vwap-specialist` audited **Intraday Session VWAP (00:00 UTC Reset)** and **Weekly VWAP (Monday Reset)** confluence across the full 524,161 1m bars dataset.

We evaluated five structural configurations:
1. **Baseline**: Price $\le$ Continuous Rolling 24h VWAP (1,440-period).
2. **Intraday Session VWAP Only**: Price $\le$ Session VWAP (00:00 UTC anchor).
3. **Weekly VWAP Only**: Price $\le$ Weekly VWAP (Monday 00:00 UTC anchor).
4. **Session + Weekly Dual Confluence**: Price $\le$ Session VWAP **AND** Price $\le$ Weekly VWAP.
5. **Triple Confluence**: Session + Weekly Dual + 15m VWAP Slope $\le 0.00\%$.

All tests were executed under realistic institutional friction conditions (0.06% taker fees, 0.02% slippage, 3.0x leverage).

---

## 2. Quantitative Results Table

| Variant | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown (3x) | Max Drawdown (1x Spot) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Continuous Rolling 24h VWAP)** | 31 | 77.42% | +$38,662.18 | +386.62% | 3.421 | -19.90% | -6.63% |
| **Intraday Session VWAP Only (00:00 UTC)** | 26 | 73.08% | +$21,528.12 | +215.28% | 3.149 | **-15.95%** | **-5.32%** |
| **Weekly VWAP Only (Monday Reset)** | 31 | **80.65%** | **+$44,153.36** | **+441.53%** | **3.553** | -19.90% | -6.63% |
| **Session + Weekly Dual Confluence** | 25 | 72.00% | +$19,000.71 | +190.01% | 2.896 | **-15.95%** | **-5.32%** |
| **Triple Confluence (Dual + Slope $\le 0.0\%$)** | 19 | 73.68% | +$10,165.10 | +101.65% | 3.309 | -19.90% | -6.63% |

---

## 3. Key Findings & Market Mechanics

1. **Weekly VWAP Delivers Strongest 1-Year Alpha (+441.53% Net Return)**:
   - Requiring `Price <= Weekly VWAP` lifted Win Rate to **80.65%** and generated **+$44,153.36 Net Profit** (PF 3.553) across 31 trades, outperforming continuous 24h Rolling VWAP by +$5,491.
   - The Weekly VWAP serves as a macro institutional cost-basis anchor; when SOL trades beneath its weekly volume-weighted benchmark in a macro downtrend, short momentum experiences continuous follow-through.

2. **Session VWAP (00:00 UTC Reset) Cuts Max Drawdown to -15.95%**:
   - Gating by Session VWAP compressed Max Drawdown from -19.90% down to **-15.95% on 3.0x leverage** (and strictly **-5.32% on 1.0x Spot**).
   - However, daily resets introduce early-session low-volume noise, pruning 5 profitable trades and reducing total PnL from +$38,662 to +$21,528.

3. **Dual Session + Weekly Confluence Performance**:
   - Requiring price to be beneath both Session and Weekly VWAPs yields -15.95% Max DD, but slightly reduces Profit Factor to 2.896.
   - For pure profit maximization, Weekly VWAP is superior; for drawdown compression, Session VWAP provides tighter risk control.

---

## 4. Blueprint Recommendation

- **Apex Compounding Presets**: Crown `Price <= Weekly VWAP` as the premier macro volume benchmark (+441.53% return, 80.65% Win Rate).
- **Prop Firm Conservative Presets**: Integrate `Price <= Session VWAP` to keep 1-Year Max Drawdown strictly bounded under -16.0% on 3.0x leverage and sub-5.5% on 1.0x Spot Safe.
