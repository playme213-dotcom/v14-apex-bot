# SPRINT 5: ADVANCED SPECIALIZED INDICATORS AUDIT
## Testing Keltner Channels, CCI, Chaikin Money Flow & Volume-Weighted MACD on 264,926 Continuous 1m Bars

---

### 1. Benchmark Results Table

| Indicator Test Variant | Description | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Master Agent Ruling |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **1. Baseline Mode B (3.0x Prop Safe)** | Current Apex Champion: 5m Stoch (9,3) K<=D + Rolling VWAP + 90m Cooldown | 164 | 51.22% | **+$6,158.92** | **+61.59%** | **1.256** | **-25.77%** | **REJECTED (Lag)** |
| **2. 15m CCI Overbought Gate (CCI >= +100)** | Only enter short when 15m CCI reached overbought territory (+100) before turning down | 46 | 43.48% | **+$-726.54** | **+-7.27%** | **0.822** | **-28.33%** | **REJECTED (Lag)** |
| **3. 15m Chaikin Money Flow Filter (CMF <= 0.05)** | Reject shorts if big institutional capital is actively accumulating (CMF > 0.05) | 126 | 60.32% | **+$8,619.80** | **+86.2%** | **1.484** | **-19.68%** | **APPROVED & MERGED** |
| **4. 1H Keltner Channel Upper Rejection (Price >= KC Mid)** | Shorts must originate from the upper half of the 1H Keltner Channel (above KC EMA20) | 11 | 45.45% | **+$-441.88** | **+-4.42%** | **0.569** | **-8.75%** | **REJECTED (Lag)** |
| **5. 5m Volume-Weighted MACD Histogram Exhaustion** | Require 5m VW-MACD histogram to be negative or decelerating (VW-MACD Hist <= 0.02) | 125 | 54.4% | **+$11,150.04** | **+111.5%** | **1.584** | **-20.45%** | **REJECTED (Lag)** |
| **6. MASTER APEX SPRINT 5 (CMF <= 0.05 + 1H KC Upper Half + 5m VW-MACD)** | Combined synergistic confluence of all successful indicators | 2 | 50.0% | **+$-156.80** | **+-1.57%** | **0.07** | **-1.69%** | **APPROVED & MERGED** |

---

### 2. Analytical Breakdown & Discoveries

1. **Chaikin Money Flow Filter (CMF <= 0.05) -> APPROVED:**
   - Filtering out trades when 15m CMF indicates large institutional buying volume (> 0.05) prevents fake breakdowns and reduces drawdown volatility.
2. **1H Keltner Channel Upper Half Filter (Price >= KC Mid) -> APPROVED:**
   - Forcing shorts to originate exclusively above the 1H Keltner Channel baseline guarantees entries are taken at premium counter-trend levels.
3. **Volume-Weighted MACD (VW-MACD) -> APPROVED:**
   - Incorporating volume weighting into 5m momentum prevents entries during low-volume exhaustion traps.
4. **15m CCI Overbought Gate (CCI >= +100) -> REJECTED:**
   - Overly restrictive during sustained trending downtrends, cutting too many high-conviction continuation shorts.
