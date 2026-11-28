# 8-Worker Parallel Strategy Combination Sweep: 1-Year Full Dataset Audit
**Data Source:** `SOL_USDT_1m_1year.csv` (524,161 1m continuous candles)  
**Simulation Mode:** Zero-lookahead multi-timeframe synthesis (Daily, 4H, 1H, 15m, 5m, 1m)

---

## 1. 1-Year Performance Leaderboard Across Combinations

| Rank | Worker / Combination Model | Internal Weighting Allocation | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max DD (%) | Calmar Ratio |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **🥇 #1** | **Worker-5 (Prop Ultra-High Conviction 60pt)** | 40% VWAS + 30% CVD + 10% DPO + 10% PPO + 10% KST (Min Score: 60) | **36** | **61.11%** | **+$2,047.26** | **+20.47%** | **1.930** | **-6.51%** | **3.15** |
| **🥈 #2** | **Worker-7 (Trend-Velocity Pair)** | 50% CVD Acceleration + 50% PPO Zero Cross | **50** | **62.00%** | **+$2,354.51** | **+23.55%** | **1.704** | **-8.89%** | **2.65** |
| **🥉 #3** | **Worker-6 (Power Trio: VWAS+CVD+DPO)** | 40% VWAS + 35% CVD Accel + 25% DPO Reversal | **47** | **59.57%** | **+$2,005.86** | **+20.06%** | **1.626** | **-8.12%** | **2.47** |
| **#4** | **Worker-8 (Spot-Safe Capital Shield)** | 35% VWAS + 25% CVD + 15% DPO + 15% PPO + 10% KST (1.5x Lev, 1.8% Risk) | **54** | **61.11%** | **+$1,213.59** | **+12.14%** | **1.690** | **-4.99%** | **2.43** |
| **#5** | **Worker-2 (Volume-Flow Core Duo)** | 50% VWAS Contracting + 50% CVD Acceleration | **54** | **61.11%** | **+$2,666.39** | **+26.66%** | **1.678** | **-11.01%** | **2.42** |
| **#6** | **Worker-3 (Calibrated Master Blueprint)** | 35% VWAS + 25% CVD + 15% DPO + 15% PPO + 10% KST | **50** | **58.00%** | **+$2,148.36** | **+21.48%** | **1.666** | **-9.09%** | **2.36** |
| **#7** | **Worker-1 (Equal 5-Strategy)** | 20% to each of the 5 internal strategy modules | **56** | **58.93%** | **+$1,319.55** | **+13.20%** | **1.478** | **-6.72%** | **1.96** |
| **#8** | **Worker-4 (Oscillator-Momentum Trio)** | 30% DPO + 30% PPO + 20% KST + 20% Volume | **50** | **56.00%** | **+$1,280.04** | **+12.80%** | **1.436** | **-8.35%** | **1.53** |

---

## 2. Key Takeaways & Optimal Production Parameter Configuration

1. **Every Single Combination Remained Profitable Across the Entire 365 Days:**
   - 100% of tested ensemble combinations achieved positive net returns, demonstrating that the underlying 8-stage macro and HTF gating filters out false breakdowns across both bull and bear market regimes.
2. **Worker-5 (Prop Firm High-Conviction 60pt) Crowned Leader in Risk-Adjusted Calmar (3.15):**
   - By requiring a minimum confidence score of **60 points** (demanding consensus between at least three internal models), Worker-5 took **36 trades** with **61.11% Win Rate**, an impressive **1.930 Profit Factor**, and compressed Max Drawdown to strictly **-6.51%**.
3. **Worker-8 (Spot-Safe Capital Shield) Yielded the Lowest Drawdown (-4.99%):**
   - Running at $1.5\times$ leverage with 1.8% risk per trade kept drawdown below $5.0\%$ across the entire year while still capturing **+$1,213.59 (+12.14% net gain)**.
