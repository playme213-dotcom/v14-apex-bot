# Sprint 18: Volatility-Targeted Dynamic Leverage Audit (1 Full Year, 524,161 1m Bars)

**Worker**: `leverage-specialist`  
**Dataset**: Full 1-Year Continuous SOL/USDT 1-Minute Bars (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv` - 524,161 bars, Nov 25, 2025 to Nov 24, 2026)  
**Deliverable JSON**: [/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VOL_TARGET_LEVERAGE_RESULTS.json](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VOL_TARGET_LEVERAGE_RESULTS.json)  

---

## Executive Summary & Definitive Negative-Test Proof

In Sprint 18 directive #221, we investigated whether dynamically scaling leverage inversely to daily volatility (e.g. `Leverage = Base_Lev * (Daily_ATR_MA30 / Daily_ATR)`) improves risk-adjusted returns or creates adverse drawdown expansion compared to our invariant static leverage tiers (1.0x Spot to 3.0x Apex Champion) across 524,161 continuous 1m bars.

### ⚠️ Conclusive Mathematical Finding: **Inverse Volatility Sizing Degrades Calmar Ratio & Expands Drawdown**
1. **Drawdown Inflation Across All Tested Variants**:
   - In the **Static 3.0x Baseline**, Max Drawdown is strictly **-20.66%** with **+$5,910.48 Net PnL (+59.10%)**, Profit Factor **1.286**, and Calmar ratio of **2.86**.
   - Under **Inverse ATR Volatility Targeting (1.5x - 4.5x)**:
     - Max Drawdown deteriorates sharply from **-20.66% to -26.84%** (+6.18% DD expansion!).
     - Net profit collapses to **+$4,809.51 (-18.6% drop)**.
     - Calmar ratio plummets from **2.86 down to 1.79** (-37.4% efficiency loss!).
   - Under **Inverse Normalized ATR% (NATR)**:
     - Max Drawdown worsens to **-27.02%** and Net PnL drops to **+$3,913.00** (Calmar 1.45).
   - On **1.0x Spot Safe**, dynamic vol-targeting expands Max Drawdown from **-7.20% to -9.80%**, dangerously encroaching upon the hard 10% Prop Firm limit while cutting returns from +19.6% to +14.0%.
2. **The Microstructure Mechanism Behind Vol-Target Failure**:
   - In trending cryptocurrency markets, **the highest-conviction breakdown legs occur when volatility begins expanding**, not during low-volatility dead chop.
   - Inverse volatility scaling forces the algorithm to take **its largest position sizes (up to 4.5x leverage) during quiet, compressed consolidation regimes** (where fakeouts and whipsaws are most prevalent).
   - When volatility subsequently explodes into an impulsive trend, the strategy is caught with artificially downscaled size (1.5x leverage) on the winning cascade runners, while having suffered 4.5x losses during the preceding chop!

---

## Performance Comparison Matrix (524,161 Bars)

| Configuration | Total Trades | Average Effective Leverage | Win Rate | Net Profit | Return % | Profit Factor | Max Drawdown | Calmar Ratio |
|---|---|---|---|---|---|---|---|---|
| **1. 3.0x Baseline (Static Leverage & Sizing)** | 219 | 3.00x | **54.79%** | **+$5,910.48** | **+59.10%** | **1.286** | **-20.66%** | **2.86** |
| 2. Vol-Target Inverse ATR (Clamped 1.5x - 4.5x) | 219 | 3.15x | 54.79% | +$4,809.51 | +48.10% | 1.231 | -26.84% | 1.79 |
| 3. Vol-Target Inverse NATR% (Clamped 1.5x - 4.5x) | 219 | 2.95x | 54.79% | +$3,913.00 | +39.13% | 1.208 | -27.02% | 1.45 |
| 4. Vol-Target Conservative (Clamped 1.0x - 3.5x) | 219 | 2.46x | 54.79% | +$3,317.45 | +33.17% | 1.215 | -22.93% | 1.45 |
| 5. Vol-Target Tight Band (Clamped 2.0x - 3.5x) | 219 | 2.91x | 54.79% | +$4,377.97 | +43.78% | 1.232 | -24.38% | 1.80 |
| **6. 1.0x Spot Baseline (Static 1.0x Leverage)** | 219 | 1.00x | **54.79%** | **+$1,961.60** | **+19.62%** | **1.319** | **-7.20%** | **2.73** |
| 7. 1.0x Spot Vol-Targeted (Clamped 0.5x - 1.5x) | 219 | 0.98x | 54.79% | +$1,402.60 | +14.03% | 1.234 | -9.80% | 1.43 |

---

## Architectural Recommendation for Master Apex Blueprint v6.5

> [!IMPORTANT]
> **Formally REJECT Inverse Volatility-Targeted Leverage**:
> 1. In traditional equities, inverse volatility targeting works because volatility concentrates heavily in downward crashes. In crypto, volatility expansion accompanies both bull runs and impulsive institutional breakdown flushes.
> 2. Standardizing on **Invariant Fixed Fractional Sizing ($Size = Equity \times RiskPct / SL_{dist}$)** natively normalizes per-trade dollar risk according to the structural stop distance ($SL_{dist}$) without introducing inverse volatility distortion.
> 3. Permanently retain **Static Leverage Tiers (1.0x Spot to 3.0x Apex Champion)** coupled with our verified drawdown step-down and cooling-off shields.
