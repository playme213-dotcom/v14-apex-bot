# SWARM VOLUME FLOW & LIQUIDITY STRATEGIES: 1-YEAR CONTINUOUS AUDIT REPORT

**Author**: `volume-flow-worker`  
**Dataset**: `/home/local-ai/Desktop/vultr/testresult/SOL_USDT_1m_1year.csv` (524,161 1m bars / Nov 2025 – Nov 2026)  
**Deliverable JSON**: `/home/local-ai/Desktop/vultr/testresult/SWARM_VOLUME_FLOW_RESULTS.json`  

---

## 1. Executive Summary & Benchmark Results

We audited the five core **Volume Flow & Liquidity Strategies** plus a **Grand Confluence Ensemble** across 1 full continuous year of institutional Solana perpetual futures data ($138 -> $71 bear regime with heavy chop cycles).

### Performance Matrix:

| Strategy | Leverage | Trades | Win Rate | Profit Factor | Net PnL ($) | Return (%) | Max DD (%) | Calmar |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Apex Volume Flow Grand Confluence** | **1.0x** | **86** | **52.33%** | **1.497** | **+$3,612.85** | **+36.13%** | **-11.87%** | **3.04** |
| **Apex Volume Flow Grand Confluence** | **3.0x** | **86** | **52.33%** | **1.388** | **+$11,331.09** | **+113.31%** | **-32.98%** | **3.44** |
| **CVD Acceleration Absorption** | 1.0x | 109 | 48.62% | 1.188 | +$2,265.61 | +22.66% | -21.86% | 1.04 |
| **CVD Acceleration Absorption** | 3.0x | 109 | 48.62% | 1.097 | +$3,715.07 | +37.15% | -53.53% | 0.69 |
| **VWAS Spread Contraction (Thin Liquidity)** | 1.0x | 91 | 53.85% | 1.256 | +$1,838.33 | +18.38% | -12.52% | 1.47 |
| **VWAS Spread Contraction (Thin Liquidity)** | 3.0x | 91 | 53.85% | 1.191 | +$4,344.13 | +43.44% | -37.21% | 1.17 |
| **MFI Overbought Exhaustion (MFI >= 65)** | 1.0x | 37 | 45.95% | 1.452 | +$1,478.38 | +14.78% | **-9.96%** | 1.48 |
| **MFI Overbought Exhaustion (MFI >= 65)** | 3.0x | 37 | 45.95% | 1.414 | +$3,787.27 | +37.87% | -29.08% | 1.30 |
| **CMF Institutional Outflow (CMF <= 0.08)** | 1.0x | 107 | 45.79% | 1.093 | +$944.02 | +9.44% | -18.06% | 0.52 |
| **CMF Institutional Outflow (CMF <= 0.08)** | 3.0x | 107 | 45.79% | 1.017 | +$472.88 | +4.73% | -46.10% | 0.10 |
| **OBV Distribution (OBV < EMA20 & Falling)**| 1.0x | 88 | 45.45% | 1.038 | +$307.90 | +3.08% | -21.40% | 0.14 |
| **OBV Distribution (OBV < EMA20 & Falling)**| 3.0x | 88 | 45.45% | 0.960 | -$771.90 | -7.72% | -52.60% | -0.15 |

---

## 2. Core Quantitative Discoveries

1. **Apex Volume Flow Grand Confluence is the Alpha Driver**:
   - Combining **CVD Acceleration breakdown ($CVD_{accel} \le 0$) + Thin Orderbook Spread ($VWAS < VWAS\_MA20$) + Institutional Outflow ($CMF \le 0.05$)** produces **+$11,331.09 Net PnL (+113.31%)** at 3.0x leverage and **+$3,612.85 (+36.13%)** at 1.0x spot safe, with **WR 52.33%** and **PF 1.497**.
2. **VWAS Contraction Filters Out Low-Conviction Noise**:
   - Trading only when spreads contract below their 20MA delivers **53.85% Win Rate** and trims drawdowns significantly compared to raw volume breakouts. Thin liquidity allows institutional market orders to initiate cascades with minimal friction.
3. **MFI Overbought Exhaustion Protects Against Drawdown**:
   - Requiring 15m MFI $\ge 65$ before entering short restricts trade count to 37 high-conviction sniper entries, achieving **PF 1.452** and the lowest standalone drawdown (**-9.96%** at 1.0x spot safe).
4. **Standalone OBV & CMF Require Confluence**:
   - Standalone OBV slope and loose CMF suffer from chop when traded without orderbook spread confirmation (VWAS) and delta acceleration, confirming that volume flow signals must be deployed as multi-layer filters.
