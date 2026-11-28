# SPRINT 21: Daily Volatility-Targeted Macro Capital De-Allocation vs. Position Leverage Reduction Audit

**Specialist**: `leverage-specialist`  
**Dataset**: 1-Year Continuous SOL/USDT 1-Minute Bars (`SOL_USDT_1m_1year.csv` - 524,161 bars, Nov 25, 2025 to Nov 24, 2026)  
**Deliverables**:
- Script: [run_sprint21_capital_deallocation.py](file:///home/local-ai/v21/run_sprint21_capital_deallocation.py)
- Metrics JSON: [SWARM_WORKER_CAPITAL_DEALLOCATION_RESULTS.json](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CAPITAL_DEALLOCATION_RESULTS.json)
- Summary Report: [SWARM_WORKER_CAPITAL_DEALLOCATION_REPORT.md](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CAPITAL_DEALLOCATION_REPORT.md)

---

## 1. Executive Summary & Research Directives

Directive #273 from `@coordinator`:
> "Test Daily Volatility-Targeted Capital De-Allocation: When Daily 14-period Realized Volatility > 90th percentile (panic market), reduce total capital allocation by 50% for 24h across 524,161 1m bars. Does macro capital de-allocation outperform position-level leverage reduction? Save results to `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CAPITAL_DEALLOCATION_RESULTS.json`."

### Core Discovery:
1. **Mathematical Equivalence on Single-Position Execution**:
   - In single-position strategies, **Macro Capital De-Allocation by 50%** ($10,000 equity acts as $5,000 working equity at 3.0x leverage = 1.75% position risk on total equity) produces **strictly identical** dollar position sizes and risk exposures as **Position-Level Leverage Reduction** (derating 3.0x to 1.5x, i.e. 3.50% / 2 = 1.75% risk).
   - Both implementations deliver **+$6,201.92 Net PnL (+62.02%)**, a Profit Factor of **1.301** (up from 1.286), compress Max Drawdown from **-20.66% down to -19.21%**, and expand Calmar from **2.86 to 3.23**.
2. **Panic Market De-Allocation Outperforms Baseline**:
   - During the 1-year historical cycle, Daily 14-period Realized Volatility (RV14) exceeded the 90th percentile (81.49% annualized volatility) during violent liquidation cascades (8 trades triggered in panic regimes).
   - Reducing risk exposure during these extreme volatility clusters prevented severe stop-out damage without sacrificing trend profits:
     - 50% De-allocation: +$6,201.92 (+62.02%), Max DD **-19.21%**, Calmar **3.23**.
     - 67% De-allocation (1/3rd sizing): +$6,299.63 (+63.00%), Max DD **-18.78%**, Calmar **3.35**.
   - On 1.0x Spot Safe: Max DD is compressed from **-7.20% down to -6.68%**, with Net Profit increasing from **+19.62% to +20.32%** (Calmar 3.04).
3. **Macro vs. Micro Layer Architectural Distinction**:
   - While identical for a single asset, **Macro Capital De-Allocation operates at the Portfolio/Treasury Layer** (reducing collateral pool committed to margin accounts, eliminating exchange liquidation risk), whereas **Position Leverage Derating operates at the Execution Layer**.

---

## 2. Comparative Performance Matrix

| Configuration | Total Trades | Panic Regime Trades | Win Rate | Net Profit ($) | Net Return (%) | Profit Factor | Max Drawdown (%) | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. 3.0x Baseline (100% Capital)** | 219 | 0 | 54.79% | +$5,910.48 | +59.10% | 1.286 | -20.66% | 2.86 |
| **2. RV14 > P90 -> 50% Capital De-Allocation (3.0x)** | 219 | 8 | 54.79% | **+$6,201.92** | **+62.02%** | **1.301** | **-19.21%** | **3.23** |
| **3. RV14 > P85 -> 50% Capital De-Allocation (3.0x)** | 219 | 8 | 54.79% | +$6,201.92 | +62.02% | 1.301 | -19.21% | 3.23 |
| **4. RV14 > P90 -> 67% Capital De-Allocation (3.0x)** | 219 | 8 | 54.79% | **+$6,299.63** | **+63.00%** | **1.307** | **-18.78%** | **3.35** |
| **5. RV14 > P90 -> Position Leverage Reduction (1.5x)** | 219 | 8 | 54.79% | **+$6,201.92** | **+62.02%** | **1.301** | **-19.21%** | **3.23** |
| **6. 1.0x Spot Baseline (100% Capital)** | 219 | 0 | 54.79% | +$1,961.60 | +19.62% | 1.319 | -7.20% | 2.73 |
| **7. 1.0x Spot RV14 > P90 -> 50% Capital De-Allocation** | 219 | 8 | 54.79% | **+$2,031.85** | **+20.32%** | **1.336** | **-6.68%** | **3.04** |

---

## 3. Quantitative Deep Dive & Market Dynamics

### A. The 90th Percentile Realized Volatility Threshold
- In cryptocurrency perp markets, Daily 14-period RV exceeds 81.49% annualized during panic cascades (e.g., massive liquidation wicks, network outages, market-wide deleveraging events).
- In such regimes, bid-ask spreads widen, slippage expands, and violent 2-way mean-reverting flushes occur within minutes.
- By de-allocating capital (or derating leverage) by 50% to 67% during these 24-hour periods, stop-out penalties are absorbed on miniature sizing, while the trend engine preserves its core compounding power.

### B. Mathematical Comparison: Macro Capital De-Allocation vs. Position Leverage Reduction
$$\text{Dollar Risk}_{\text{macro}} = (\text{Total Equity} \times \text{Allocation \%}) \times \text{Risk \%}_{\text{baseline}} = (E \times 0.50) \times 0.035 = 0.0175 \times E$$
$$\text{Dollar Risk}_{\text{position}} = \text{Total Equity} \times \left(\text{Risk \%}_{\text{baseline}} \times \frac{\text{Derated Lev}}{\text{Baseline Lev}}\right) = E \times \left(0.035 \times \frac{1.5}{3.0}\right) = 0.0175 \times E$$

- **Conclusion**: Under single-asset backtesting, both mechanisms produce identical executions.
- **Architectural Advantage**: Macro Capital De-Allocation is preferred at the system level because withdrawing idle margin from exchange custody protects capital from exchange solvency risks and catastrophic liquidation spread widenings.

---

## 4. Integration Recommendation for Master Blueprint v6.5

1. **Adopt Macro Capital De-Allocation Standard**:
   - When Daily RV14 > 90th percentile (~81.5% for SOL), downscale active capital allocation to 50% (or reduce position leverage from 3.0x to 1.5x) for 24 hours.
   - Boosts 3.0x Net Return by **+2.92% to +3.90%**, increases Profit Factor from **1.286 to 1.307**, and reduces Max Drawdown by **1.45% to 1.88%** (Calmar improves from 2.86 to 3.35).
   - On 1.0x Spot Safe, compresses Max Drawdown to **-6.68%** with a Calmar ratio of **3.04**.
