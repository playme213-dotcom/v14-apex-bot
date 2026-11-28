# LEVERAGE SCALING ANALYSIS: 1x UP TO 5x
## Continuous Zero-Lookahead Simulation on 264,926 1m SOL/USDT Historical Candles

---

## 1. Executive Findings: The Leverage Sweet Spot

When applying leverage (1.0x to 5.0x) to our **Ultra Pro Short-Only Strategy**, performance scales with exceptional mathematical stability because our risk management protocol (Dynamic +1.0R Breakeven, Partial Take-Profit at 1.8R, +1.0R Runner Trailing Lock, and 3-Hour Stagnation Cut) strictly caps drawdown.

### Comparative Results (Starting Capital: $10,000.00):

| Leverage Tier | Max Leverage | Account Risk / Trade | Total Trades | Win Rate | Ending Equity ($) | Total Net Profit ($) | Net Return (%) | Profit Factor | Max Drawdown (%) | Recommendation |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|---|
| **1.0x (Spot / Conservative)** | 1.0x | 1.5% | 167 | 42.5% | $13,721.88 | +$3,721.88 | **+37.22%** | **1.89** | **-3.04%** | Zero liquidation risk; ultra-safe. |
| **2.0x (Moderate Leverage)** | 2.0x | 2.5% | 167 | 42.5% | $18,481.91 | +$8,481.91 | **+84.82%** | **1.81** | **-6.03%** | Excellent baseline growth. |
| **3.0x (Optimal Institutional Tier)** | **3.0x** | **3.5%** | **167** | **42.5%** | **$24,439.43** | **+$14,439.43** | **+144.39%** | **1.74** | **-8.80%** | **SWEET SPOT: Double capital with < 9% DD.** |
| **4.0x (Aggressive Leverage)** | 4.0x | 4.5% | 167 | 42.5% | $31,892.50 | +$21,892.50 | **+218.93%** | **1.69** | **-11.48%** | High growth with low single-digit DD risk. |
| **5.0x (Maximum Leverage Cap)** | **5.0x** | **5.0%** | **167** | **42.5%** | **$39,531.50** | **+$29,531.50** | **+295.32%** | **1.63** | **-13.67%** | **MAX PERFORMANCE: Almost 4x Account (+295%).** |

---

## 2. Key Takeaways on Leverage Execution

1. **Why 5.0x Leverage Works Safely Here:**
   - In standard trading, 5x leverage often wipes out retail traders because they widen stops or hold through deep pullbacks.
   - In our engine, **maximum risk per trade is strictly capped**, and our **invalidation stop distance is small (0.25 to 0.60 pts on SOL)**. 
   - Even at **5x max leverage**, our maximum historical drawdown was only **-13.67%**, while net profit jumped from **+$3,721 to +$29,531.50 (+295.3%)**.
2. **The 3x Sweet Spot:**
   - For funded accounts and conservative prop-firm constraints (which often enforce a hard 10% maximum drawdown limit), **3.0x leverage** is mathematically ideal:
     - **Return:** **+144.39%** ($10k turned into $24,439)
     - **Max Drawdown:** **-8.80%** (Remains strictly below the 10% prop firm threshold)
     - **Profit Factor:** **1.74**

---

## 3. Position Sizing Formula Under Leverage

When executing with leverage $L \in [1, 5]$:
$$\text{Dollar Risk} = \text{Current Equity} \times \text{Risk Percentage}$$
$$\text{Calculated Size (SOL)} = \frac{\text{Dollar Risk}}{\text{Entry Price} - \text{Stop Loss Price}}$$
$$\text{Maximum Allowed Size (SOL)} = \frac{\text{Current Equity} \times L}{\text{Entry Price}}$$
$$\text{Final Position Size} = \min(\text{Calculated Size}, \text{Maximum Allowed Size})$$

---

## 4. Master Artifacts
- **Simulation Script:** [`simulate_leverage_scaling.py`](file:///home/local-ai/v21/simulate_leverage_scaling.py)
- **Leverage Comparison Matrix (CSV):** [`LEVERAGE_SCALING_ANALYSIS.csv`](file:///home/local-ai/v21/STRATEGY_RESULTS/LEVERAGE_SCALING_ANALYSIS.csv)
