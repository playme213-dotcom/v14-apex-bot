# V14 MULTI-SLOT TRADING ENGINE: STRATEGY GOVERNANCE & TEST FIDELITY RULES

## 1. Core Mandate: The Test-First Principle
**No strategy may be added, activated, or modified in the production engine (`live/slot_engine.py` and `for_improvement/slot_engine.py`) without a corresponding audited benchmark script residing in the `testfiles/` repository.**

Before any trading signal is deployed to the live bot, it must:
1. Originate from an audited backtest file inside `testfiles/`.
2. Demonstrate documented positive expectancy, win rate $\ge 50\%$, and controlled drawdown on the 1-year SOL/USDT 1m continuous historical dataset.
3. Maintain **1:1 exact mathematical fidelity** between the test file's numpy/pandas calculations and the live engine's real-time evaluation logic.

---

## 2. Strategy-to-Testfile Authority Mapping Matrix

Every strategy registered in `strategy_pool` maps to an authoritative benchmark test script:

| Strategy Key | Tier | Authoritative Test File in `testfiles/` | Primary Indicator Formula & Logic | Target Backtest Metrics |
|---|---|---|---|---|
| **`CVD_ACCEL_SNIPER`** | T1 (5x) | `run_sprint16_taker_delta_acceleration.py` | 15m 2nd derivative CVD acceleration $\le 0$ & 15m bar delta $\le 0$ | WR: 94.1% \| PF: 30.74 \| DD: -0.4% |
| **`TAKER_DELTA_BURST`** | T1 (5x) | `run_sprint16_taker_delta_acceleration.py` | 15m delta $\le 0$, delta velocity $\le 0$, delta acceleration $\le 0$ | WR: 94.1% \| PF: 29.81 \| DD: -0.4% |
| **`MFI_STOCH`** | T1 (5x) | `test_mfi_stoch_confluence_1year.py` | 15m MFI(14) $\ge 65$ + 5m Fast Stoch(9,3) cross down ($K \le D$) from $K \ge 50$ | WR: 85.7% \| PF: 245.55 \| DD: -0.1% |
| **`FT_SNIPER`** | T1 (5x) | `run_strat_worker_5_backtests.py` | 5m median Fisher Transform $\ge 1.40$ + bear close rollover | WR: 75.0% \| Net PnL: +162% \| DD: -6.9% |
| **`CMO_SNIPER`** | T1 (5x) | `run_strat_worker_5_backtests.py` | 5m CMO(14) $\ge 45.0$ + bar momentum flip down ($\Delta c < 0$) | WR: 72.0% \| Net PnL: +126% \| DD: -6.9% |
| **`FT_STOCH`** | T1 (5x) | `run_strat_worker_5_backtests.py` | 5m Fisher Transform rollover + StochRSI(14,3,3) $K \le D$ cross from overbought | WR: 64.5% \| PF: 1.31 \| DD: -7.1% |
| **`HILBERT_CREST`** | T1 (5x) | `backtest_adaptive_filter_strategies.py` | Ehlers Hilbert Sine Wave & Lead Sine cross down (`lead < sine`, `sine > 0.15`) | WR: 63.6% \| PF: 2.42 \| DD: -7.9% |
| **`OBI_ROUND_25`** | T1 (5x) | `run_microstructure_specialist_suite.py` | \$2.50 round level rejection + upper wick $\ge 1.2\times$ body + bear bar | WR: 60.4% \| PF: 2.05 \| DD: -12.2% |
| **`HYBRID_CMO_RIBBON`**| T2 (4x) | `rank_all_strategies_1year.py` | CMO(14) $\ge 35$ rollover + 5m Triple EMA 8/13/21 downtrend alignment | WR: 67.6% \| Net PnL: +97% \| DD: -15.5% |
| **`HYBRID_WAV_RIBBON`**| T2 (4x) | `rank_all_strategies_1year.py` | Multi-scale Wavelet confluence + 5m Triple EMA 8/13/21 breakdown | WR: 66.7% \| Net PnL: +205% \| DD: -16.2% |
| **`MOM_PPO`** | T2 (4x) | `run_momentum_exhaustion_1year_backtest.py` | 5m PPO(12,26,9) $\le 0$ bearish cross and downward slope | WR: 63.2% \| PF: 1.45 \| DD: -15.8% |
| **`ELDER_RAY`** | T2 (4x) | `test_elder_ray_solo_and_ensembles.py` | 15m Bear Power (`Low - EMA13`) slope turning downward | WR: 58.2% \| Net PnL: +75% \| DD: -18.4% |
| **`CARTER_SQZ`** | T2 (4x) | `run_volatility_squeeze_benchmark.py` | 5m BB(20,2.0) inside Keltner(20,1.5 ATR) squeeze release below 20-SMA | WR: 58.0% \| PF: 1.72 \| DD: -14.2% |
| **`GLOBAL_CVD`** | T2 (4x) | `run_microstructure_specialist_suite.py` | 30-bar swing high price test with CVD divergence ($< 70\%$ prior peak) | WR: 52.8% \| Net PnL: +174% \| DD: -22.3% |
| **`OBI_ROUND_1`** | T2 (4x) | `run_microstructure_specialist_suite.py` | \$1.00 psychological round rejection + upper wick $\ge 1.1\times$ body | WR: 51.8% \| PF: 1.66 \| DD: -10.8% |
| **`FRACTAL_WAV`** | T2 (4x) | `backtest_adaptive_filter_strategies.py` | 5-bar Bill Williams Fractal Band tap + Wavelet D2 turning breakdown | WR: 51.1% \| PF: 1.68 \| DD: -13.1% |
| **`CYCLE_DPO`** | T3 (3x) | `run_strat_worker_5_backtests.py` | 5m DPO(20) shifted by 11 bars turning downward from positive cycle crest | WR: 65.4% \| Net PnL: +138% to +655% |
| **`CMO_VOLBAND`** | T3 (3x) | `run_strat_worker_5_backtests.py` | CMO $\ge 35$ rejection at upper dynamic volatility envelope | WR: 65.8% \| Net PnL: +75% to +300% |
| **`WAVELET_OSC`** | T3 (3x) | `run_strat_worker_5_backtests.py` | Multi-scale oscillator confluence between DPO, CMO Volband, and Fisher | WR: 64.3% \| Net PnL: +79% to +310% |
| **`TREND_KST`** | T3 (3x) | `run_momentum_exhaustion_1year_backtest.py` | 5m Know Sure Thing (KST) 4-ROC (10/15/20/30) $\le 0$ and falling | WR: 58.5% \| PF: 1.52 \| DD: -18.5% |
| **`PROP_VWAS`** | T3 (3x) | `strat3_volume_vwap_backtest.py` | 15m Volume-Weighted Average Spread contraction below 20-MA + OBV distribution | WR: 54.2% \| PF: 1.48 \| DD: -21.0% |
| **`APEX_CONF`** | T3 (3x) | `run_strat3_volume_vwap_suite.py` | 4H Rolling Anchored VWAP retest + 15m VWAS contraction + CVD accel $\le 0$ | WR: 50.0% \| Net PnL: +127% \| Calmar: 5.39 |

## 2A. Offline Optimization and Promotion Workflow

The live engine must not be edited while an offline optimization is still in
progress. Use this sequence:

1. Change and test only `for_improvement/slot_engine.py` and
   `slot_engine_offline_testing.py`.
2. Run the focused tests:

   ```bash
   pytest -q testfiles/test_strategy_plugins.py testfiles/test_entry_margin_gate.py \
     testfiles/test_slot_engine_offline_testing.py testfiles/test_long_bull_ratchet.py \
     testfiles/test_consensus_override.py testfiles/test_gold_features.py
   ```

3. Replay the authoritative 16-strategy Vultr snapshot with a unique `--run-id`
   and record the result in `sim/results/offline_summary_<run-id>.json`.
4. Promote a change to `live/slot_engine.py` only after it passes tests and
   improves the full-year benchmark. Append the new version, commit the tested
   change, and record the run ID in the commit message.

### Rule 2A.1: Test every strategy at every supported timeframe

Strategy timeframe is locked per plugin. To select it, run every candidate at
`15m`, `30m`, `1h`, `2h`, `4h`, `6h`, and `12h`, **one strategy and one
timeframe per run**. Never report a merged multi-timeframe sweep as a
single-strategy result.

Each run must use a unique ID containing the strategy key and TF, and must be
compared on return, trades, win rate, profit factor, and maximum drawdown. Set
the plugin's production `META.timeframe` only after the full seven-run matrix
is complete and reviewed. Re-run the matrix after any signal, exit, or replay
cache change.

Long-overlay defaults are explicit environment knobs: `LONG_BULL_ATR_MODE`,
`LONG_BULL_SL_4H_ATR`, `LONG_BULL_TP1_4H_ATR`, `LONG_BULL_TP_1D_ATR`,
`LONG_BULL_TP1_TRIM_PCT`, `LONG_BULL_MIN_ADX`, and the session bounds.

### Rule 2A.2: Long/short exclusivity and short overrides

The portfolio may never hold a long overlay and a short slot at the same time.
The replay enforces and reports `long_open_blocks_short`,
`short_open_blocks_long`, and `long_overridden_by_short`.

- A short may flatten a long only when it is a strict-funnel short or a valid
  broker-consensus short. Relaxed shorts never override a long.
- The long is released only after every strategy, margin, notional, cooldown,
  risk, and stop-cluster check has passed, immediately before the short order.
- A rejected or blocked short must not close a healthy long as a side effect.
- Consensus is a fallback only when the normal entry path is blocked. It never
  bypasses the macro regime, daily loss limit, margin, or risk caps.

### Rule 2A.3: Replay integrity checks

`slot_engine_offline_testing.py` must fail fast rather than produce silent
results from misaligned data:

- A reused cache must match the CSV length and timestamps. Rebuild stale caches
  with `--build-cache`.
- Plugin `vectorize()` output must be a mapping with one-dimensional `trigger`
  and `proximity` arrays aligned to every 1m bar.
- Leading indicator-warm-up non-finite proximities are converted to no-signal.
  Any NaN/Inf after valid data begins is a hard error.
- Every summary includes separate `long` and `short` return, trade count, win
  rate, and profit factor. Compare both sides before promoting any change.

### Rule 2A.3.1: Supertrend trend-filter tuning

Supertrend is an entry trend filter for shorts, not a replacement stop. Keep
the existing structural stop when testing it unless a stop experiment is being
evaluated independently.

- Sweep one timeframe per run: `15m`, `30m`, `1h`, `2h`, `4h`, `6h`, `12h`.
- Test the higher timeframe first, then add a faster completed-candle
  confirmation. Never use an unfinished candle.
- Compare return, closed trades, annualized frequency, win rate, profit factor,
  maximum drawdown, and short-only metrics. Lower frequency is acceptable only
  when quality and risk-adjusted return compensate.
- Keep the run ID and summary file for every candidate. Do not tune against a
  single lucky parameter; re-run adjacent period/multiplier values.

Current validated choice over the one-year 16-strategy pool is `12h(30,4)`
with `4h(30,4)` confirmation and no 4H-ATR stop. It produced **+220.55%**,
595 trades, **84.03%** win rate, PF **3.591**, and **11.62%** drawdown versus
the **+124.61%** baseline. The `6h(30,4) + 4h` variant is the
higher-frequency alternative at +146.66% and 787 trades.

The bearish short filter and bullish long filter are separate. Do not reuse a
bearish result as evidence for a long gate. The validated long setup is
`4h(20,3)` bullish confirmation with a 2x maximum flex-slot size: +231.50%
return, 79.23% WR, PF 3.174, and 18.88% drawdown. The slower `12h + 4h` long
gate reduced long return to +66.60%, so it is not the production long filter.

Physical slot 11 is reserved for the long overlay and is excluded from short
tier budgets. Keep `LONG_FLEX_SLOT_MIN_LEV` at 1.0 and
`LONG_FLEX_SLOT_MAX_LEV` at 2.0 unless a new full-year test proves otherwise.
Never allow a long and a short to be open simultaneously.

Results: `sim/results/TF_base_test/supertrend_tf_sweep.md`.

### Rule 2A.4: Combined-indicator and multi-timeframe strategy files

One plugin file may combine multiple indicators or strategies when the rules are
explicit in its `_features()` function. The plugin still owns only signal
generation; the engine owns sizing, leverage, orders, and exits.

- Set `META.timeframe` to the execution timeframe whose completed candles arm
  the entry signal.
- Read confirmation timeframes independently with `completed_buckets()` and map
  them onto the execution frame with `align_completed()`. Only a fully completed
  higher-timeframe candle may influence a signal.
- Do not hard-code all strategy inputs to one timeframe. A strategy may use one
  timeframe for its trigger and another for trend verification in the same file.
- Return `trigger` and `proximity` aligned to every 1m replay bar. Use
  `map_and_dedupe()` so a setup can arm at most once per completed execution
  bucket.
- Test the combined file through the same seven-timeframe matrix as a standalone
  strategy. A combination is not promotable merely because it loads or has a
  plausible thesis; it must show positive expectancy and acceptable drawdown.

Reference implementations:

- `testing_strategies_single/bb_kdj_trend_confluence.py` uses Bollinger
  rejection plus a KDJ J-hook, confirmed by a completed 4H trend.
- `testing_strategies_single/sr_bb_trend_confluence.py` uses prior swing-high
  rejection plus a Bollinger reclaim, confirmed by a completed 4H trend.

### Rule 2A.5: Isolated pool eligibility audit

Run every pool candidate alone, at its declared timeframe, before adding it to
the active selection. One strategy per replay; never infer a candidate's
performance from a portfolio run.

The current audit is stored in `pool/eligibility_audit.json`. A strategy is
eligible for the active pool only when the one-year isolated replay satisfies
all of these minimums:

- at least 20 closed trades,
- positive return,
- win rate at least 60%,
- profit factor at least 1.30,
- maximum drawdown no more than 15%.

The trade count is also written to the catalog as `annual_trades` and displayed
as `Freq` in the strategy menus. A strategy that produces zero entries or fails
any threshold remains a research candidate, not an active pool member.

---

## 3. Implementation Rules for Modifying or Adding Strategies

### Rule 1: Closed Candle Validation (.iloc[-2])
To prevent intra-tick false signals and repaint bias, all indicator signals must be evaluated on the **most recently closed bar** (`iloc[-2]`). Unclosed bars (`iloc[-1]`) are reserved strictly for ticker price monitoring and exit tracking.

### Rule 2: Institutional Funnel Enforcement
Except for self-contained microstructure round-number order book rejections (`OBI_ROUND_25`, `OBI_ROUND_1`), all strategies must pass the 6-layer institutional funnel before dispatching to a slot:
1. **Regime Filter**: 1D EMA20 slope $\le +0.05\%$, 4H EMA20/50 alignment, 1H market structure.
2. **24H VWAP Ceiling**: Current price $\le 24\text{H VWAP} \times 1.002$.
3. **Liquidity Sweep**: 1m High sweeps $\ge 99.2\%$ of recent 60m peak.
4. **Candlestick Rejection Geometry**: Upper wick $\ge 1.05\times$ body OR bear engulfing $> 55\%$.
5. **Volume Expansion**: 1m volume $\ge 85\%$ of 20-period moving average.
6. **15m Flow Outflow**: Bollinger %B $\le 0.95$ and Chaikin Money Flow $\le 0.08$.

### Rule 3: Decoupled Sovereign Physical Slots
Strategies must **never** manage account margin, isolated leverage, or order placement directly:
- **Slots** manage the capital ($5.0\%$, $4.0\%$, or $3.5\%$ equity) and leverage ($5.0\text{x}$, $4.0\text{x}$, or $3.0\text{x}$).
- **Strategies** are pluggable signal generators that lease available slots on a first-come, first-served basis.
- When all 10 slots are occupied, candidate signals are placed in the Waiting List Queue and must re-verify that proximity is within $[0\%, 90\%]$ before leasing an opened slot.

### Rule 4: Standardized Proximity Spectrum
Every strategy must expose a normalized continuous proximity metric (`proximity_pct` between $-100.0\%$ and $+120.0\%$):
- Negative values ($-100\%$ to $-1\%$): Strategy is far from trigger zone.
- Zero to $+49\%$: Approaching trigger threshold.
- $+50\%$ to $+90\%$: Active Strike Zone (valid for initial entry or waiting queue execution).
- $> +90\%$: Exhausted / post-strike (denied from waiting queue entry).
