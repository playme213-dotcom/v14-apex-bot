# Sprint 31 Audit Report: 5m Normalized Vortex Oscillator (VI- - VI+ > 0.30) Audit

**Date:** 2026-11-24  
**Dataset:** `/home/local-ai/v21/SOL_USDT_1m_1year.csv` (524,161 continuous 1-minute bars; SOL price expansion $60.13 to $148.74)  
**Execution Rig:** Unified zero-lookahead backtester (`/home/local-ai/v21/run_sprint31_vortex.py`)  
**Results JSON:** `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_5M_VORTEX_OSCILLATOR_RESULTS.json`  

---

## 1. Executive Summary & Core Discovery

Sprint 31 tested the **5m Normalized Vortex Oscillator (VI- - VI+)**:
$$\text{VM}^+ = |\text{High}_t - \text{Low}_{t-1}|, \quad \text{VM}^- = |\text{Low}_t - \text{High}_{t-1}|$$
$$\text{VI}^+ = \frac{\sum_{14} \text{VM}^+}{\sum_{14} \text{TR}}, \quad \text{VI}^- = \frac{\sum_{14} \text{VM}^-}{\sum_{14} \text{TR}}, \quad \Delta\text{VI} = \text{VI}^- - \text{VI}^+$$
to determine if evaluating Vortex dynamics on the lower **5m timeframe** eliminates the severe exhaustion lag discovered on 15m (PR-101 / PR-121).

### Key Findings:
1. **Dynamic Crossing Above 0.30 and Extreme Filters (>0.40) Fail:**
   - Standalone `Vortex Cross Above 0.30 (Sniper)` lost money: **-$1,403.51 (-14.04%) at 3.0x**, PF **0.837**, WR **52.94%**.
   - Extreme disparity (`VI- - VI+ > 0.40`) collapsed into heavy loss: **-$2,485.90 (-24.86%) at 3.0x**, PF **0.718**, WR **45.00%**.
   - *Microstructure Proof:* When the 14-period 5m Vortex disparity exceeds $+0.40$, downward movement has already persisted for 70 continuous minutes. Entering here short trades directly into severe counter-trend mean-reverting relief wicks.
2. **5m Fast Stoch + Vortex Disparity (>0.30) Forms an Approved Drawdown Shield:**
   - When used as a **conditioning trend gate** (`VI- - VI+ > 0.30`) with Fast Stoch (9,3):
     - **Profit Factor:** Surges to **1.746** at 1.0x (**1.675** at 3.0x, **1.577** at 5.0x) vs Benchmark PF 1.326/1.140.
     - **Max Drawdown:** Compressed from **-22.65% down to strictly -10.14%** at 1.0x Spot Safe, and from **-59.23% down to -28.31%** at 3.0x!
     - **Net PnL:** **+$7,801.34** at 3.0x (+78.01%) and **+$11,190.89** at 5.0x across 33 trades (60.61% Win Rate).
3. **Zero-Line Cross (`VI- Cross Above VI+`):**
   - Crossing above 0.0 remains modestly profitable (**+$5,036 at 3.0x, PF 1.300/1.129, 64.44% WR**), but is far weaker than 5m CCI Zero Cross (PF 1.870, +$33.1k PnL) or 5m PPO Zero Cross (PF 2.362, +$58.5k PnL).

---

## 2. Quantitative Performance Matrix

| Strategy Setup | Leverage | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max DD (%) | Trades |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Stoch (9,3) Benchmark** | 1.0x | $13,750.79 | +137.51% | 1.326 | 64.25% | -22.65% | 193 |
| Fast Stoch (9,3) Benchmark | 3.0x | $54,478.39 | +544.78% | 1.140 | 64.25% | -59.23% | 193 |
| Fast Stoch (9,3) Benchmark | 5.0x | $62,202.97 | +622.03% | 1.052 | 64.25% | -81.78% | 193 |
| **5m Vortex $\Delta\text{VI} > 0.30$ (State Filter)** | 1.0x | $1,515.46 | +15.15% | 1.289 | 55.00% | -12.01% | 40 |
| 5m Vortex $\Delta\text{VI} > 0.30$ (State Filter) | 3.0x | $3,019.41 | +30.19% | 1.176 | 55.00% | -33.89% | 40 |
| **5m Vortex Cross Above 0.30 (Sniper Trap)** | 1.0x | -$293.55 | -2.94% | 0.892 | 52.94% | -17.85% | 17 |
| 5m Vortex Cross Above 0.30 (Sniper Trap) | 3.0x | -$1,403.51 | -14.04% | 0.837 | 52.94% | -45.73% | 17 |
| **5m Vortex $\Delta\text{VI} > 0.20$ (Mild Filter)** | 1.0x | $2,344.87 | +23.45% | 1.226 | 58.57% | -19.36% | 70 |
| 5m Vortex $\Delta\text{VI} > 0.20$ (Mild Filter) | 3.0x | $4,511.89 | +45.12% | 1.103 | 58.57% | -51.94% | 70 |
| **5m Vortex $\Delta\text{VI} > 0.40$ (Exhaustion)** | 1.0x | -$650.37 | -6.50% | 0.795 | 45.00% | -11.05% | 20 |
| 5m Vortex $\Delta\text{VI} > 0.40$ (Exhaustion) | 3.0x | -$2,485.90 | -24.86% | 0.718 | 45.00% | -30.51% | 20 |
| **5m Vortex Cross Above 0.0 (Zero Cross)** | 1.0x | $2,213.19 | +22.13% | 1.300 | 64.44% | -21.83% | 45 |
| 5m Vortex Cross Above 0.0 (Zero Cross) | 3.0x | $5,036.25 | +50.36% | 1.129 | 64.44% | -54.46% | 45 |
| **Dual: Fast Stoch & 5m Vortex $> 0.30$** | **1.0x** | **$2,697.37** | **+26.97%** | **1.746** | **60.61%** | **-10.14%** | **33** |
| **Dual: Fast Stoch & 5m Vortex $> 0.30$** | **2.5x** | **$6,626.45** | **+66.26%** | **1.695** | **60.61%** | **-24.02%** | **33** |
| **Dual: Fast Stoch & 5m Vortex $> 0.30$** | **3.0x** | **$7,801.34** | **+78.01%** | **1.675** | **60.61%** | **-28.31%** | **33** |
| **Dual: Fast Stoch & 5m Vortex $> 0.30$** | **5.0x** | **$11,190.89** | **+111.91%** | **1.577** | **60.61%** | **-43.85%** | **33** |
| **Dual: Fast Stoch & 5m Vortex $> 0.20$** | 1.0x | $3,617.09 | +36.17% | 1.439 | 61.67% | -16.17% | 60 |
| Dual: Fast Stoch & 5m Vortex $> 0.20$ | 3.0x | $10,015.65 | +100.16% | 1.275 | 61.67% | -43.44% | 60 |

---

## 3. Architecture Verdict & Recommendation

1. **Resolution of 15m vs 5m Vortex Hypothesis:**
   - Shifting Vortex to 5m **does NOT** make standalone dynamic crossing viable (Cross > 0.30 loses -$1.4k, PF 0.837; Extreme > 0.40 loses -$2.4k, PF 0.718). Vortex by mathematical definition requires multi-bar directional accumulation, creating intrinsic lag.
2. **Approved Role as Low-Drawdown Prop Firm Shield:**
   - Fast Stoch (9,3) combined with `5m Vortex > 0.30` serves as an approved **Drawdown Shield**:
     - Compresses 1.0x Spot Safe Max DD from **-22.65% down to -10.14%** (a 55.2% reduction in drawdown risk!)
     - Lifts Profit Factor from **1.326 to 1.746**.
