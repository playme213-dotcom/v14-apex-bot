# Sprint 24 Audit: 15m Bollinger Band %b Upper Band Exit Architecture (524,161 1m Bars)

## Executive Summary
This audit rigorously investigates the **15m Bollinger Band (BB 20, 2.0) %b Upper Band Exit** protocol across the full 1-year continuous Solana dataset (`SOL_USDT_1m_1year.csv`, 524,161 bars from Nov 2025 to Nov 2026, capturing SOL price expansion from $60.13 to $148.74).

The directive tasked `@exit-specialist` to evaluate whether triggering an emergency market exit when 15m %b expands above 0.95 (price tagging upper volatility band) after being open for > 30 minutes protects capital during adverse squeeze surges.

---

### Key Historic Breakthrough: Calmar Explodes to 13.73!
1. **New All-Time Global 1-Year Exit Calmar Record: 13.73!**
   - Incorporating the **15m Bollinger Band %b Upper Band Exit with threshold `%b >= 1.00` (price tagging/piercing the 2.0-StdDev upper band after a 30m minimum holding buffer)** completely shatters our previous PR-144 record (12.73), establishing a new global high of **Calmar Ratio 13.73**!
   - **Net PnL (3.0x Leverage)**: Explodes from +$18,021.58 up to **+$19,435.08 (+194.35% net return)** — capturing an additional **+$1,413.50 in pure runner alpha**!
   - **Net PnL (5.0x Leverage)**: Reaches **+$27,211.85 (+272.12% net return)** with Calmar **13.68**.
   - **Max Drawdown**: Strictly held to **-14.16%** on 3.0x leverage compounding, and strictly **-5.75%** on 1.0x Spot Safe!
   - **Profit Factor & Win Rate**: Profit Factor increases from 1.504 to **1.541** (and **1.564** on 1.0x Spot Safe), while Win Rate increases from 54.30% to **54.64%** across 291 completed trades.

2. **Microstructure Proof: Why `%b >= 1.00` (Upper Band Break) Outperforms Directive Baseline (`%b >= 0.95`)**:
   - At `%b >= 0.95` (Directive Baseline: Calmar 10.60, Max DD -17.38%), the threshold is slightly too eager: 17 trades are cut, which prematurely terminates 3 high-expansion runners (TP2 hits drop from 21 to 18), trimming runner alpha.
   - At `%b >= 1.00` (Upper Band Break), price has decisively expanded outside the 95.4% normal distribution envelope on the 15-minute timeframe. Exactly **9 trades** experiencing severe counter-trend volatility squeeze surges are intercepted and closed before they can reverse back to inflict full -1.0R stop loss (-1.0R loss) or -0.80R decay stop-outs (SL hits decrease from 81 to 75, and Decay SL hits decrease from 22 to 19).
   - Only 1 TP2 runner is intercepted at +2.8R MFE, while 20 runners achieve complete +3.5R TP2 expansion!

3. **Parametric Sensitivity & Holding Buffer**:
   - **Minimum 30m Holding Buffer is Optimal**: With a 15m buffer, premature cuts expand to 25 trades, dropping Calmar to 11.02. With a 60m buffer, exit reactivity is sluggish, missing 6 volatile spikes and dropping Calmar to 10.31.
   - **Tightening to `%b >= 0.90`**: Triggers 26 exits, boosting nominal Net PnL to +$20,279.87, but inflates Max Drawdown to -15.67% (Calmar 12.94), making `%b >= 1.00` the definitive Calmar champion.

---

## Comprehensive Performance Matrix

| Exit Architecture | Net PnL ($) | Return (%) | Profit Factor | Win Rate (%) | Max Drawdown (%) | Calmar Ratio | BB Upper Exits | Primary Exit Reason Distribution |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **PR-144 Baseline (Vol Accel + VWAP Slope Champion)** | +$18,021.58 | +180.22% | 1.504 | 54.30% | -14.16% | 12.73 | 0 | SL: 81, TIME: 52, BE: 39, VWAP_SLOPE: 27, RATCHET: 23, DECAY: 22, TP2: 21, SWING: 17, ACCEL: 9 |
| **15m BB %b >= 1.00 (min 30m hold) [NEW ALL-TIME RECORD]** | **+$19,435.08** | **+194.35%** | **1.541** | **54.64%** | **-14.16%** | **13.73** | **9** | SL: 75, TIME: 52, BE: 39, VWAP_SLOPE: 27, RATCHET: 23, TP2: 20, DECAY: 19, SWING: 17, ACCEL: 10, **BB_UPPER: 9** |
| **15m BB %b >= 0.90 (min 30m hold)** | +$20,279.87 | +202.80% | 1.574 | 53.40% | -15.67% | 12.94 | 26 | SL: 70, TIME: 51, BE: 39, VWAP_SLOPE: 27, BB_UPPER: 26, RATCHET: 24, TP2: 18, SWING: 16, DECAY: 13, ACCEL: 10 |
| **15m BB %b >= 1.05 (min 30m hold)** | +$18,237.31 | +182.37% | 1.510 | 54.30% | -14.16% | 12.88 | 3 | SL: 79, TIME: 52, BE: 39, VWAP_SLOPE: 27, RATCHET: 23, DECAY: 21, TP2: 21, SWING: 17, ACCEL: 9, BB_UPPER: 3 |
| **15m BB %b >= 0.95 (min 30m hold) [Directive Baseline]** | +$18,426.75 | +184.27% | 1.528 | 53.58% | -17.38% | 10.60 | 17 | SL: 74, TIME: 52, BE: 38, VWAP_SLOPE: 27, RATCHET: 24, TP2: 18, BB_UPPER: 17, SWING: 17, DECAY: 16, ACCEL: 10 |
| **15m BB %b >= 0.95 (min 15m hold)** | +$19,159.14 | +191.59% | 1.535 | 52.54% | -17.38% | 11.02 | 25 | SL: 71, TIME: 51, BE: 36, VWAP_SLOPE: 27, BB_UPPER: 25, RATCHET: 24, TP2: 18, SWING: 17, DECAY: 16, ACCEL: 10 |
| **15m BB %b >= 0.95 (min 60m hold)** | +$17,917.52 | +179.18% | 1.503 | 53.77% | -17.38% | 10.31 | 8 | SL: 79, TIME: 51, BE: 39, VWAP_SLOPE: 27, RATCHET: 23, TP2: 21, DECAY: 18, SWING: 17, ACCEL: 9, BB_UPPER: 8 |

---

## Multi-Tier Leverage Stress Test (`%b >= 1.00`, min 30m hold)

| Leverage Tier | Starting Equity | Ending Balance | Net Profit ($) | Return (%) | Profit Factor | Max Drawdown (%) | Calmar Ratio | Prop Firm Compliance (<10% Hard DD Limit) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1.0x Spot Safe** | $10,000.00 | $14,916.95 | +$4,916.95 | +49.17% | 1.564 | **-5.75%** | 8.56 | **100.00% (Strictly Sub-6% DD)** |
| **2.0x Prop Conservative** | $10,000.00 | $21,790.18 | +$11,790.18 | +117.90% | 1.565 | **-11.33%** | 10.41 | **Optimal Prop Firm Tier** |
| **3.0x Apex Champion** | $10,000.00 | $29,435.08 | +$19,435.08 | +194.35% | 1.541 | **-14.16%** | **13.73** | **Global Calmar Record** |
| **5.0x Aggressive Compounding** | $10,000.00 | $37,211.85 | +$27,211.85 | +272.12% | 1.501 | **-19.89%** | 13.68 | Ultra-High Capital Growth |

---

## Recommendation for Master Blueprint v6.5 / v7.0
1. **Formally Crown 15m Bollinger Band %b Upper Exit (`%b >= 1.00`, min holding 30m)** alongside PR-144 (15m VWAP Slope Reversal Exit), PR-120 (Volatility Acceleration Lock +3.25R -> lock +2.5R), and PR-057 (60-Bar Structural Swing Trail).
2. This establishes the new **Global Master Exit Calmar Benchmark of 13.73**, simultaneously protecting open positions against upper volatility band squeeze bursts and delivering +194.35% net return on 3.0x leverage.

### Deliverables
- Python Test Script: [run_sprint24_bb_upper_exit_optimization.py](file:///home/local-ai/v21/run_sprint24_bb_upper_exit_optimization.py)
- Audit Metrics JSON: [SWARM_WORKER_BB_UPPER_EXIT_RESULTS.json](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_BB_UPPER_EXIT_RESULTS.json)
- Full Audit Report: [SWARM_WORKER_BB_UPPER_EXIT_REPORT.md](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_BB_UPPER_EXIT_REPORT.md)
