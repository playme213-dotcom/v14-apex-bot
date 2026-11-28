# 🚀 V14 Next-Gen Engine Architecture & Staged Updates

This directory (`/home/local-ai/Desktop/vultr/updates/`) contains staged, audited improvements derived from the full 1-year multi-strategy benchmark across **524,161 1m SOL bars**.

---

## 📋 Strategy Slot Replacements & Audited Rationale

| Slot Key | Strategy Name | Type | Action | 1-Year Benchmark Justification |
| :--- | :--- | :---: | :---: | :--- |
| `BB_UPPER` | **BB %B Upper Breach Sniper** | Mean Reversion | **ADDED (Rank 2)** | **66.67% Win Rate**, **3.001 Profit Factor**, only -10.50% Max DD. Elite sniper entry on overbought exhaustion tops. |
| `SQUEEZE_MOM` | **Squeeze Momentum Breakout** | Volatility Breakout | **ADDED (Rank 3)** | **59.22% Win Rate**, **1.301 Profit Factor**, -15.49% Max DD, Calmar 5.41. Replaces standard chop breakouts. |
| `VORTEX_FLUSH` | Vortex Trend Flusher | Trend Flow | **REMOVED** | Sub-par performance (low PF, high chop sensitivity in consolidation). |
| `MOM_PPO` | Momentum PPO Pulse | Oscillator | **REMOVED** | Replaced by higher-expectancy BB Upper Breach and Squeeze momentum. |
| `APEX_CONF` | Apex Power Confluence | Multi-Factor | **KEPT (Rank 1)** | Highest weight (70), 5.0% budget @ 5.0x max leverage. |
| `ELDER_RAY` | Elder Ray Bear Thrust | Bearish Thrust | **KEPT (Rank 4)** | 60 weight, 4.5% budget @ 5.0x max leverage. |
| `GLOBAL_CVD` | Global Calmar CVD Delta | Volume Delta | **KEPT (Rank 5)** | 58 weight, 4.5% budget @ 4.8x max leverage. |
| `PROP_VWAS` | Prop Shield VWAS Session | Liquidity Flow | **KEPT (Rank 6)** | 56 weight, 4.0% budget @ 4.5x max leverage. |
| `ULTRA_VOL` | Ultra Volatility Spike | Volume Exhaustion | **KEPT (Rank 7)** | 55 weight, 4.0% budget @ 4.8x max leverage. |
| `CYCLE_DPO` | Cycle DPO Runner | Cycle Momentum | **KEPT (Rank 8)** | 50 weight, 3.5% budget @ 4.0x max leverage. |
| `TREND_KST` | Trend KST Surge | Trend Momentum | **KEPT (Rank 9)** | 46 weight, 3.5% budget @ 3.8x max leverage. |
| `MFI_FLOW` | MFI Money Flow Exhaustion | Money Flow | **KEPT (Rank 10)** | 45 weight, 3.0% budget @ 3.8x max leverage. |

---

## 🛡️ Safe Deployment Procedure via `connect.sh`

`connect.sh` now features an automated **Update Checker & Safe Deployer**:
1. Checks if the remote bot currently has open positions (`Active Slots > 0`).
2. If trades are running: **Blocks upgrade** to protect live capital and active exchange TP/SL orders.
3. When flat (`Active Slots: 0/10`): Performs one-click SCP deployment of `v14_multislot_engine_nextgen.py` directly into `/root/v14-bot/v14_multislot_engine.py` on the VPS.
