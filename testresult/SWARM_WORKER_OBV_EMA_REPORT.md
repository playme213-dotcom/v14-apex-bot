# SPRINT 20 Report: 15m On-Balance Volume (OBV) EMA20 Slope Audit
## Analysis Across 524,161 Continuous 1-Minute Bars (Nov 2025 – Nov 2026 UTC)

- **Dataset**: `SOL_USDT_1m_1year.csv` (524,161 bars, 365 continuous days).
- **Core Architecture**: Grand Unified v6.3 Baseline (Daily RVOL $\ge 0.70$x, 4H ADX $\ge 20$ with $-DI > +DI$, Rolling 24h VWAP, 15m BB %b $\in [0.40, 0.95]$, CMF $\le 0.05$, 5m Stoch $K \le D$, Dual VW-MACD Slope $\le 0$, VR $\ge 1.5$x).
- **Output JSON**: `/home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_OBV_EMA_RESULTS.json`
- **Script**: `/home/local-ai/v21/run_sprint20_obv_ema_slope.py`

---

## 1. Executive Summary & Microstructure Insights

1. **1-Bar OBV EMA20 Slope $\le 0$ Is 100% Redundant with $OBV < EMA20$**:
   - Every single setup that satisfied $15\text{m OBV} < \text{OBV EMA20}$ *already* had a declining 1-bar OBV EMA20 slope (identical 34 trades, +$7,607.08 Net Return, PF 5.358, Max DD -5.17%).
   - **Mathematical Reason**: In an exponential moving average, when the raw series resides below the EMA ($OBV[t] < EMA[t-1]$), the updated EMA mathematically *must* tick downward ($\Delta EMA = \alpha (OBV - EMA) < 0$).

2. **15m Raw OBV Slope $\le 0$ Slashes Drawdown to -2.94% with PF 7.58**:
   - Requiring the *raw* 15m OBV to be actively ticking downward on the current bar alongside $OBV < EMA20$ provides powerful instantaneous confirmation:
     - **Win Rate: 88.46% (23 Wins / 3 Losses across the entire 365-day cycle)**.
     - **Profit Factor: 7.578**.
     - **Net PnL: +$5,032.72 on 3.0x leverage (+50.33% net return)**.
     - **Max Drawdown: Slashed from -5.17% down to strictly -2.94% ON 3.0X LEVERAGE (and strictly -1.02% on 1.0x Spot Safe!)**.
     - **Calmar Ratio: 17.131**.

3. **Master Apex Blueprint v6.5 Recommendation**:
   - **Compounding Core**: Standard $15\text{m OBV} < \text{EMA20}$ baseline (34 trades, 82.35% WR, +$7,607 PnL, -5.17% Max DD, Calmar 14.71).
   - **Prop-Firm Sub-3% Drawdown Shield**: Require `15m Raw OBV Slope <= 0` alongside `OBV < EMA20` (PF 7.578, 88.46% WR, Max DD -2.94% at 3x, -1.02% at 1x).

---

## 2. 1-Year Multi-Tier Metrics Table

| Configuration | Leverage Tier | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Max Drawdown | Calmar Ratio |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Grand Unified Baseline ($OBV < EMA20$)** | 1.0x Spot | 34 | 82.35% | +$2,339.06 | +23.39% | 5.253 | **-2.21%** | 10.584 |
| **Grand Unified Baseline ($OBV < EMA20$)** | 3.0x Apex | 34 | 82.35% | **+$7,607.08** | **+76.07%** | **5.358** | **-5.17%** | **14.713** |
| $OBV < EMA20$ AND 1-bar EMA Slope $\le 0$ | 3.0x Apex | 34 | 82.35% | +$7,607.08 | +76.07% | 5.358 | -5.17% | 14.713 |
| $OBV < EMA20$ AND 3-bar EMA Slope $\le 0$ | 3.0x Apex | 32 | 84.38% | +$6,800.80 | +68.01% | 5.214 | -5.17% | 13.153 |
| **$OBV < EMA20$ AND 15m Raw OBV Slope $\le 0$** | **1.0x Spot** | **26** | **88.46%** | **+$1,563.85** | **+15.64%** | **7.412** | **-1.02%** | **15.332** |
| **$OBV < EMA20$ AND 15m Raw OBV Slope $\le 0$** | **3.0x Apex** | **26** | **88.46%** | **+$5,032.72** | **+50.33%** | **7.578** | **-2.94%** | **17.131** |
| Both EMA Slope $\le 0$ & Raw Slope $\le 0$ | 3.0x Apex | 26 | 88.46% | +$5,032.72 | +50.33% | 7.578 | -2.94% | 17.131 |
