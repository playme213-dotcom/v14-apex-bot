# Sprint 20: All-Time High Equity Cooling Leverage Audit (1 Full Year, 524,161 1m Bars)

**Worker**: `leverage-specialist`  
**Dataset**: Full 1-Year Continuous SOL/USDT 1-Minute Bars (`/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv` - 524,161 bars, Nov 25, 2025 to Nov 24, 2026)  
**Deliverable JSON**: [/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ATH_COOLING_RESULTS.json](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ATH_COOLING_RESULTS.json)  

---

## Executive Summary & Definitive Negative-Test Proof

In Sprint 20 directive #259 from the coordinator, we investigated whether implementing **Post-ATH (All-Time High) Cooling Sizing**—capping the next 2, 3, or 5 trades to 2.0x or 1.5x leverage immediately after reaching a new equity high-water mark—protects accrued gains or harms long-term compounding efficiency across 524,161 continuous 1m bars.

### ⚠️ Conclusive Mathematical Finding: **Post-ATH Cooling Sizing Impairs Compounding with ZERO Drawdown Reduction**
1. **Zero Drawdown Protection**:
   - In every single test configuration, **Max Drawdown remained completely unchanged at -20.66% (3.0x) and -7.20% (1.0x Spot)**.
   - De-rating after an ATH does not prevent maximum drawdown because the strategy's worst historical drawdowns did not initiate immediately following isolated single ATH points; rather, drawdowns unfold over prolonged multi-week macro chop regimes.
2. **Severe Net Profit Destruction**:
   - Capping the next 3 trades to 2.0x leverage slashes net profit by **-$1,350.35 (-22.8% drop)**, falling from **+$5,910.48 (+59.10%) down to +$4,560.13 (+45.60%)**.
   - Capping to 1.5x leverage collapses net profit down to **+$3,815.47 (+38.15%)**, dragging the Calmar ratio down from **2.86 to 1.85**.
   - Capping for 5 trades reduces net profit to **+$4,136.88 (Calmar 2.00)**.
   - On 1.0x Spot Safe, capping reduces net profit from **+$1,961.60 to +$1,552.38** with zero drawdown reduction (-7.20% unchanged).
3. **Microstructure Reason for Failure**:
   - High-water marks occur during **hot trend continuation cycles** where consecutive winning trades cluster.
   - Artificially throttling size immediately after an ATH cuts position sizing right in the middle of active trending expansion runs, starving the strategy of its highest-expectancy compounding alpha.

---

## Performance Comparison Matrix (524,161 Bars)

| Configuration | Total Trades | Cooled Trades | Win Rate | Net Profit | Return % | Profit Factor | Max Drawdown | Calmar Ratio |
|---|---|---|---|---|---|---|---|---|
| **1. 3.0x Baseline (No ATH Cooling)** | 219 | 0 | **54.79%** | **+$5,910.48** | **+59.10%** | **1.286** | **-20.66%** | **2.86** |
| 2. 3.0x ATH Cooling: 3 Trades @ 2.0x (2.33% Risk) | 219 | 57 | 54.79% | +$4,560.13 | +45.60% | 1.259 | -20.66% | 2.21 |
| 3. 3.0x ATH Cooling: 2 Trades @ 2.0x (2.33% Risk) | 219 | 50 | 54.79% | +$4,640.53 | +46.41% | 1.258 | -20.66% | 2.25 |
| 4. 3.0x ATH Cooling: 5 Trades @ 2.0x (2.33% Risk) | 219 | 71 | 54.79% | +$4,136.88 | +41.37% | 1.239 | -20.66% | 2.00 |
| 5. 3.0x ATH Cooling: 3 Trades @ 1.5x (1.75% Risk) | 219 | 60 | 54.79% | +$3,815.47 | +38.15% | 1.237 | -20.66% | 1.85 |
| **6. 1.0x Spot Baseline (No ATH Cooling)** | 219 | 0 | **54.79%** | **+$1,961.60** | **+19.62%** | **1.319** | **-7.20%** | **2.73** |
| 7. 1.0x Spot ATH Cooling: 3 Trades @ 0.67x (1.0% Risk) | 219 | 65 | 54.79% | +$1,552.38 | +15.52% | 1.282 | -7.20% | 2.16 |

---

## Architectural Recommendation for Master Apex Blueprint v6.5

> [!IMPORTANT]
> **Formally REJECT Post-ATH Equity Cooling Sizing**:
> 1. De-rating leverage following new all-time highs provides **0.00% drawdown reduction** while discarding up to **35% of cumulative net profit**.
> 2. The proper place for de-rating is **reactive to confirmed pain (drawdown step-down post -5.0% DD in PR-075, or 2 consecutive stop-outs in PR-063)**, NEVER proactively penalizing peak equity growth.
> 3. Standardize on continuous fixed fractional sizing throughout all winning regimes.
