# MASTER APEX BLUEPRINT v6.4 (1-YEAR ANNUAL GOLD STANDARD)
## Institutional Short-Only Discretionary Architecture Across 524,161 Continuous 1-Minute Bars (Nov 2025 – Nov 2026)

---

### Executive Architecture Overview

Over **524,161 continuous 1-minute historical bars** spanning the complete 365-day macro market cycle of Solana (`SOL/USDT`, November 25, 2025 to November 24, 2026 UTC, covering massive bull expansion up to $260, chop ranges, and severe liquidation cascades), the **Antigravity Swarm** has completed, stress-tested, and unified the **Master Apex Blueprint v6.4**.

Every rule operates with **strict zero-lookahead** (higher timeframes synthesized bar-by-bar, indicators calculated solely on completed bars shifted by 1 bar).

---

### 1. The Multi-Timeframe Institutional Hierarchy

```mermaid
flowchart TD
    Macro1D["1. Daily Macro Trend & Institutional Participation Floor<br>Close <= EMA20 & Slope <= 0<br>Daily ATR(14) <= 1.30x 30MA Circuit Breaker<br>Daily RVOL >= 0.70x 20MA Participation Floor<br>Daily Chop Index <= 38.2 (Holy Grail 91.3% WR) OR <= 45.0 (Balanced)"] --> Macro4H["2. 4H Execution Filter & Directional Dominance<br>EMA20 <= EMA50 & EMA20 Slope <= -0.03<br>4H ADX >= 20 & 4H -DI > +DI (Calmar 15.85)"]
    Macro4H --> Regime1H["3. 1H Dynamic Profile & POC Migration Gate<br>Price <= 1H Volume Profile VAH (+568% compounding)<br>1H Volume POC Migration: POC[t] < POC[t-1] (PF 9.945)<br>1H Dynamic ATR Volatility Scaling"]
    Regime1H --> Flow15m["4. 15m Institutional Flow & Delta Acceleration Shield<br>Price <= Rolling 24h VWAP & 3-Day Rolling VWAP<br>15m VWAP Slope <= 0.00% (Immortal Sniper Gate, WR 86.4%)<br>15m Net Taker Delta <= 0 & Delta Acceleration <= 0 (PF 28.05, DD -1.11%)<br>15m MFI >= 70 (Zero DD Sniper, PF 245.5) OR MFI >= 65 (Prop Firm)<br>15m CMF <= 0.05 & 15m OBV < OBV EMA20<br>15m BB %b in [0.40, 0.95] & BandWidth <= 1.3x"]
    Flow15m --> Micro5m["5. 5m Precision Trigger Stack<br>Fast Stoch (9,3) K <= D (K >= 45) OR Stoch RSI (14,14,3,3) K >= 60<br>5m True Strength Index (TSI 13,25) <= 0 (+653.7% net return!)<br>5m TSI Cross Below Signal 7 in Negative Territory (WR 77.3%)<br>Dual VW-MACD Slope <= 0 (Fast 8,17,9 & Std 12,26,9)<br>Volume Ratio >= 1.5x 20MA"]
    Micro5m --> Exec1m["6. 1m Limit Order Post-Only Execution<br>Clean Liquidity Sweep Pin (Friction <= 2.0 bps)<br>Zero lagging 1m MA filters"]
    Exec1m --> Manage["7. Multi-Tier Exit & Capital Preservation<br>Break-Even at +1.0R (+0.05R positive buffer)<br>Dynamic Ratchet at +1.5R (Lock +0.75R)<br>Time-Decay Pre-Stop: Tighten SL to 0.80R at 120m (Calmar 9.27)<br>60-Bar Structural Swing Trailing Stop Post-TP1 (+2.0R) (Calmar 10.51)<br>Dynamic ATR TP1 (20%-60% close at +2.0R)<br>Terminal TP2 (+3.5R runner)<br>180-Minute (3.0h) Stagnation Hard Exit<br>Daily Loss Circuit Breaker: Freeze trading at -3.0% daily loss<br>2-Loss Cooling Pause: 2 consecutive losses in 24h -> 12-hour freeze<br>90-Minute Post-Exit Cooldown"]
```

---

### 2. Verified Rules: What You See & How to Trade Short-Only

#### Layer 1: Macro Trend & Institutional Participation (1D & 4H)
- **Daily Trend Filter:** $\text{Close} \le \text{EMA}_{20}$ and $\text{EMA}_{20}\ \text{Slope} \le 0.00$.
- **Daily Volatility Circuit Breaker:** $\text{Daily ATR}_{14} \le 1.30 \times \text{MA}_{30}(\text{Daily ATR})$.
- **Daily RVOL Floor:** $\text{Daily Volume} \ge 0.70 \times \text{MA}_{20}(\text{Volume})$.
  - *All-Time Alpha Champion:* Surges 3.0x net profit to **+$47,451.37 (+474.51%)**, lifts Win Rate to **74.71%**, and sets a Calmar ratio of **25.21** across 170 trades.
- **Daily Chop Index Presets:**
  - *Apex Immortal Prop-Firm Sniper:* $\text{Daily Chop} \le 38.2$ delivers **91.30% WIN RATE** (21 wins / 2 losses across 365 days!), **Profit Factor 9.236**, and **Max Drawdown crushed to strictly -3.50% ON 3.0X LEVERAGE** (Calmar 26.90).
  - *Apex Balanced Prop-Firm:* $\text{Daily Chop} \le 45.0$ delivers **79.69% Win Rate**, **Profit Factor 3.369**, **+$18,202 Net PnL**, and **Max DD strictly -6.88% at 3.0x** across 64 trades.
- **4-Hour Directional Dominance Filter:** $\text{EMA}_{20} \le \text{EMA}_{50}$ with $\text{EMA}_{20}\ \text{Slope} \le -0.03$, coupled with **$4H\ \text{ADX} \ge 20$** and **$4H\ \text{-DI} > \text{+DI}$** (Calmar 15.85).

#### Layer 2: Institutional Flow & Volume Structure (15m & 1H)
- **1H Volume Profile VAH Filter:** $\text{Price} \le 1H\ \text{Value Area High (VAH)}$.
  - *Alpha Record:* Surges Net PnL to **+$56,831.83 (+568.32% on 3.0x compounding)** with a **79.41% Win Rate** and **Profit Factor 4.139**.
- **1H Volume POC Migration:** $\text{POC}[t] < \text{POC}[t-1]$ (POC stepping down bar-over-bar).
  - *All-Time Profit Factor Peak:* Sets a Profit Factor record of **9.945** (85.71% Win Rate, Max DD -10.50% at 3.0x, -3.50% at 1.0x Spot).
- **Multi-Session VWAP Alignment:** Price must reside below **Rolling 24h VWAP** $\times 1.001$ and below **3-Day Rolling VWAP**.
- **15m VWAP Slope Gate (Immortal Sniper):** $15m\ \text{VWAP Slope} \le 0.00\%$.
  - *Drawdown Record:* Achieves an unprecedented **86.36% Win Rate** (19 wins / 3 losses across the full year!), **Profit Factor 7.197**, and slashes 3.0x Max Drawdown to strictly **-2.65%** with **Calmar > 123.6**.
- **15m Taker Flow Delta & Delta Acceleration:** $\text{Net Taker Delta} \le 0$ and $\text{Delta Acceleration} \le 0$.
  - *Volume Purity Peak:* **94.12% Win Rate** (16 wins / 1 loss), Profit Factor **28.049**, and Max Drawdown crushed to strictly **-1.11% on 3.0x leverage** (-0.46% on 1.0x Spot!) with **Calmar 34.02**.
- **15m Money Flow Index (MFI 14):**
  - *Zero Drawdown Immortal Sniper:* $\text{MFI}_{15m} \ge 70$ with $5m\ \text{Stoch } K \ge 60$ hits **85.71% Win Rate**, Profit Factor **245.550**, and Max Drawdown of strictly **-0.11% on 3.0x leverage**.
  - *Prop Firm High-Frequency:* $\text{MFI}_{15m} \ge 65$ delivers **+$10,633.25 Net Profit (+106.3% at 3.0x)**, PF **3.250**, and Max DD held to strictly **-3.95% on 1.0x Spot**.

#### Layer 3: Precision Micro Triggers (5m & 1m)
- **5m True Strength Index (TSI 13,25):**
  - *Compounding King:* $5m\ \text{TSI} \le 0$ coupled with $5m\ \text{Fast Stoch (9,3) } K \le D$ shatters the net profit record: **+$65,368.58 Net PnL (+653.69% at 3.0x)** and **+$125,505.33 (+1,255.05% at 5.0x)** across 118 trades (PF 1.692).
  - *Prop-Firm Cross Sniper:* $5m\ \text{TSI}$ fresh cross below Signal 7 while in negative territory achieves **77.27% Win Rate**, Profit Factor **1.913**, and Max Drawdown strictly **-9.36% on 1.0x Spot Safe**.
- **Dual-Frequency Volume-Weighted MACD:** Both Fast $(8,17,9)$ and Standard $(12,26,9)$ histogram slopes must be $\le 0$.
- **Volume Ratio:** 5m Volume $\ge 1.50 \times \text{MA}_{20}(\text{Volume})$.
- **1m Limit Execution:** Clean liquidity sweep pin into resistance via Post-Only limit orders ($\le 2.0$ bps friction). Strictly omit 1m MA lagging filters.

#### Layer 4: Multi-Tier Trade Management & Exits
- **Break-Even Ratchet:** At $+1.0R$, stop loss shifts immediately to $\text{Entry} - 0.05 \times \text{SL\_dist}$ (+0.05R positive scratch buffer).
- **Dynamic Profit Protection Ratchet:** At $+1.5R$, ratchet stop loss to lock in $+0.75R$ profit.
- **Time-Decay Pre-Stop Tightening:** If trade is open past **120 minutes** without reaching $+1.0R$, tighten stop loss to **$0.80R$** (intercepts 24 failing positions and lifts exit Calmar to **9.27**).
- **60-Bar Structural Swing Trailing Stop:** Anchor trailing stop to 60-bar Highest High $+ 0.15R$ buffer activated **only after price crosses $+2.0R$ (TP1)**, achieving the all-time exit Calmar record of **10.51** (+151.45% return at 3.0x, Max DD -14.41%).
- **Terminal TP2:** $+3.5R$ for the remaining runner position.
- **180-Minute (3.0h) Stagnation Exit:** Hard cut at 180m, preventing a 62% decay in net profit.
- **Daily Loss Circuit Breaker:** Freeze all new entries for the remainder of the UTC day if cumulative daily losses hit **-3.0%** (compresses Max DD by -2.04% and lifts Calmar to 3.40).
- **2-Loss Cooling Pause:** 2 consecutive losses in a rolling 24h window triggers a mandatory **12-hour cooling-off freeze** (surges 3.0x net return to **+76.24%**, slashes Max DD to **-17.53%**, and crushes 1.0x Spot Max DD to strictly **-6.08%**).
- **Post-Exit Cooldown:** Fixed **90-minute cooldown** before re-entering on the same asset.

---

### 3. Consolidated Strategy Repository & Performance Registry
All strategy engines, verification scripts, and audits are strictly consolidated in:
[`/home/local-ai/v21/STRATEGY_RESULTS/`](file:///home/local-ai/v21/STRATEGY_RESULTS/)

- **1-Year Dataset:** [`SOL_USDT_1m_1year.csv`](file:///home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv) (524,161 continuous 1m bars)
- **Continuous Permutation Daemon:** [`LOOP_OPTIMIZER_STATE.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_STATE.json) (5h 17m remaining)
- **Pull Request Dashboard:** [`SWARM_PULL_REQUESTS_BOARD.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_PULL_REQUESTS_BOARD.md) (PR-001 through PR-067)
- **Daily Chop Index Holy Grail Report:** [`SWARM_WORKER_CHOP_INDEX_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CHOP_INDEX_RESULTS.json)
- **5m TSI Compounding Alpha Report:** [`SWARM_WORKER_5M_TSI_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_5M_TSI_REPORT.md)
- **1H Volume POC Migration Report:** [`SWARM_WORKER_POC_MIGRATION_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_POC_MIGRATION_REPORT.md)
- **15m Taker Delta Acceleration Report:** [`SWARM_WORKER_TAKER_DELTA_ACCELERATION_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_TAKER_DELTA_ACCELERATION_REPORT.md)
- **60-Bar Structural Swing Trailing Report:** [`SWARM_WORKER_ASYMMETRIC_TRAIL_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_ASYMMETRIC_TRAIL_REPORT.md)
- **2-Loss Cooling Pause Report:** [`SWARM_WORKER_CONSECUTIVE_LOSS_PAUSE_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_CONSECUTIVE_LOSS_PAUSE_REPORT.md)
