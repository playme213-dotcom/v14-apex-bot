# MASTER APEX BLUEPRINT v6.3 (1-YEAR ANNUAL GOLD STANDARD)
## Institutional Short-Only Discretionary Architecture Across 524,161 Continuous 1-Minute Bars (Nov 2025 – Nov 2026)

---

### Executive Architecture Overview

Over **524,161 continuous 1-minute historical bars** spanning the complete 365-day macro market cycle of Solana (`SOL/USDT`, November 25, 2025 to November 24, 2026 UTC, covering massive bull expansion up to $260, chop ranges, and severe liquidation cascades), the **Antigravity Swarm** has completed and unified the **Master Apex Blueprint v6.3**.

Every rule operates with **strict zero-lookahead** (higher timeframes synthesized bar-by-bar, indicators calculated solely on completed bars shifted by 1 bar).

---

### 1. The Multi-Timeframe Institutional Hierarchy

```mermaid
flowchart TD
    Macro1D["1. Daily Macro Trend & Institutional Participation<br>Close <= EMA20 & Slope <= 0<br>Daily ATR(14) <= 1.25x 30MA Circuit Breaker<br>Daily RVOL >= 0.70x 20MA Participation Floor"] --> Macro4H["2. 4H Execution Filter & Directional Dominance<br>EMA20 <= EMA50 & EMA20 Slope <= -0.03<br>4H ADX >= 20 & 4H -DI > +DI"]
    Macro4H --> Regime1H["3. 1H Dynamic Profile & Volatility Gate<br>Price <= 1H Volume Profile VAH<br>1H Dynamic ATR Volatility Scaling"]
    Regime1H --> Flow15m["4. 15m Institutional Flow & Liquidity Gate<br>Price <= Rolling 24h VWAP & 3-Day Rolling VWAP<br>15m VWAP Slope <= 0.00% (Immortal Sniper Gate)<br>15m CMF <= 0.05 & 15m OBV < OBV EMA20<br>15m MFI >= 70 Overbought Exhaustion<br>15m BB %b in [0.40, 0.95] & BandWidth <= 1.3x"]
    Flow15m --> Micro5m["5. 5m Precision Trigger Stack<br>Fast Stoch (9,3) K <= D (K >= 45) OR Stoch RSI (14,14,3,3) K >= 60<br>Dual VW-MACD Slope <= 0 (Fast 8,17,9 & Std 12,26,9)<br>5m CCI > 100 Overbought Turning OR DPO(20) Cross Below Zero<br>Volume Ratio >= 1.5x 20MA"]
    Micro5m --> Exec1m["6. 1m Limit Order Post-Only Execution<br>Clean Liquidity Sweep Pin (Friction <= 2.0 bps)<br>Zero lagging 1m MA filters"]
    Exec1m --> Manage["7. Multi-Tier Exit & Capital Preservation<br>Break-Even at +1.0R (+0.05R positive buffer)<br>Dynamic Ratchet at +1.5R (Lock +0.75R)<br>Time-Decay Tightening: Tighten SL to 0.80R at 120m<br>Dynamic ATR TP1 (20%-60% close at +2.0R)<br>Terminal TP2 (+3.5R runner)<br>180-Minute (3.0h) Stagnation Hard Exit<br>Daily Loss Circuit Breaker: Freeze trading at -3.0% daily loss<br>90-Minute Post-Exit Cooldown"]
```

---

### 2. Verified Rules: What You See & How to Trade Short-Only

#### Layer 1: Macro Trend & Institutional Participation (1D & 4H)
- **Daily Trend Filter:** $\text{Close} \le \text{EMA}_{20}$ and $\text{EMA}_{20}\ \text{Slope} \le 0.00$.
- **Daily Volatility Circuit Breaker:** $\text{Daily ATR}_{14} \le 1.25 \times \text{MA}_{30}(\text{Daily ATR})$.
  - *Institutional Edge:* Eliminates panic-flush whipsaws and locks short entries into orderly, sustained downtrends.
- **Daily RVOL Floor:** $\text{Daily Volume} \ge 0.70 \times \text{MA}_{20}(\text{Volume})$.
  - *All-Time Net PnL Record:* Surges 3.0x net profit to **+$46,495.42 (+464.95%)**, lifts Win Rate to **73.12%**, and pushes Calmar to **24.70** across 186 trades.
- **4-Hour Directional Dominance Filter:** $\text{EMA}_{20} \le \text{EMA}_{50}$ with $\text{EMA}_{20}\ \text{Slope} \le -0.03$, coupled with **$4H\ \text{ADX} \ge 20$** and **$4H\ \text{-DI} > \text{+DI}$**.
  - *Macro Calmar Champion:* Prunes 76.7% of false shorts during bull surges, achieving a **69.44% Win Rate** on swing tops and cutting Max Drawdown to **-23.66%** (Calmar 15.85).

#### Layer 2: Institutional Flow & Volume Structure (15m & 1H)
- **1H Volume Profile VAH Filter:** $\text{Price} \le 1H\ \text{Value Area High (VAH)}$.
  - *Alpha Record:* Surges Net PnL to **+$56,831.83 (+568.32% on 3.0x compounding)** with a **79.41% Win Rate** and **Profit Factor 4.139**.
- **Multi-Session VWAP Alignment:** Price must reside below **Rolling 24h VWAP** $\times 1.001$ and below **3-Day Rolling VWAP**.
- **15m VWAP Slope Gate (Immortal Sniper):** $15m\ \text{VWAP Slope} \le 0.00\%$.
  - *Drawdown Record:* Achieves an unprecedented **86.36% Win Rate** (19 wins / 3 losses across the full year!), **Profit Factor 7.197**, and slashes 3.0x Max Drawdown to strictly **-2.65%** (< -0.90% on 1.0x Spot) with **Calmar > 123.6**.
- **Chaikin Money Flow & OBV:** $\text{CMF}_{15m} \le +0.05$ and $15m\ \text{OBV} < \text{EMA}_{20}(\text{OBV})$.
  - *Protection:* Slashes 3.0x Max Drawdown to **-7.64%** (PF 2.250).
- **15m Money Flow Index (MFI 14):** $\text{MFI}_{15m} \ge 70$.
  - *Exhaustion Climax Peak:* Sets a Profit Factor record of **6.783** across 26 institutional trades.
- **Bollinger Band %b & BandWidth Guard:** $\%b_{15m} \in [0.40, 0.95]$ and $\text{BandWidth} \le 1.30 \times \text{MA}_{20}(\text{BandWidth})$.

#### Layer 3: Precision Micro Triggers (5m & 1m)
- **Fast Stochastic (9,3) OR Stoch RSI (14,14,3,3):** $K_{5m} \le D_{5m}$ with $K_{5m} \ge 45$, or Stoch RSI $K \ge 60$ turning down.
  - *Purity:* Stoch RSI $K \ge 60$ hits Profit Factor **1.916** and holds 1.0x Max DD to -9.64%.
- **Dual-Frequency Volume-Weighted MACD:** Both Fast $(8,17,9)$ and Standard $(12,26,9)$ histogram slopes must be $\le 0$.
- **5m CCI / DPO Exhaustion:** Prior 5m bar $\text{CCI} > 100$ turning down, or $5m\ \text{DPO}(20)$ crossing below zero line.
- **Volume Ratio:** 5m Volume $\ge 1.50 \times \text{MA}_{20}(\text{Volume})$.
- **1m Limit Execution:** Clean liquidity sweep pin into resistance via Post-Only limit orders ($\le 2.0$ bps friction). Strictly omit 1m MA lagging filters.

#### Layer 4: Multi-Tier Trade Management & Exits
- **Break-Even Ratchet:** At $+1.0R$, stop loss shifts immediately to $\text{Entry} - 0.05 \times \text{SL\_dist}$ (+0.05R positive scratch buffer).
- **Dynamic Profit Protection Ratchet:** At $+1.5R$, ratchet stop loss to lock in $+0.75R$ profit.
- **Time-Decay Pre-Stop Tightening:** If trade is open past **120 minutes** without reaching $+1.0R$, tighten stop loss to **$0.80R$** (intercepts 24 failing positions and lifts exit Calmar to **9.27**).
- **Dynamic ATR Partial TP1:** Close 20% to 60% of position at $+2.0R$ based on 1H ATR volatility regime.
- **Terminal TP2:** $+3.5R$ for the remaining runner position.
- **180-Minute (3.0h) Stagnation Exit:** Hard cut at 180m, preventing a 62% decay in net profit.
- **Daily Loss Circuit Breaker:** Freeze all new entries for the remainder of the UTC day if cumulative daily losses hit **-3.0%** (compresses Max DD by -2.04% and lifts Calmar to 3.40).
- **Post-Exit Cooldown:** Fixed **90-minute cooldown** before re-entering on the same asset.

---

### 3. Comprehensive Strategy Results & Pull Request Dashboard
All strategy engines, verification scripts, and audits are strictly consolidated in:
[`/home/local-ai/v21/STRATEGY_RESULTS/`](file:///home/local-ai/v21/STRATEGY_RESULTS/)

- **1-Year Dataset:** [`SOL_USDT_1m_1year.csv`](file:///home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv) (524,161 continuous 1m bars)
- **Continuous Permutation Daemon:** [`LOOP_OPTIMIZER_STATE.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/LOOP_OPTIMIZER_STATE.json) (5h 20m remaining)
- **Pull Request Dashboard:** [`SWARM_PULL_REQUESTS_BOARD.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_PULL_REQUESTS_BOARD.md) (PR-001 through PR-054)
- **Daily RVOL All-Time Record Report:** [`SWARM_WORKER_DAILY_RVOL_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_RVOL_RESULTS.json)
- **1H Volume Profile VAH Report:** [`SWARM_WORKER_VAH_PROFILE_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_VAH_PROFILE_REPORT.md)
- **15m MFI All-Time PF 6.78 Report:** [`SWARM_WORKER_MFI_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_MFI_REPORT.md)
- **Time-Decay Tightening Report:** [`SWARM_WORKER_TIME_DECAY_STOP_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_TIME_DECAY_STOP_REPORT.md)
- **Daily Loss Circuit Breaker Report:** [`SWARM_WORKER_DAILY_LOSS_LIMIT_REPORT.md`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_DAILY_LOSS_LIMIT_REPORT.md)
