# V14 APEX — Learned Data & Findings (consolidated)

Sources analysed (read-only):
- `for_improvement/slot_engine.py` + `live/slot_engine.py` (current live engine, v14.9.124)
- `/home/local-ai/v21/v14 strategy/V14_P3_LOG_SHADOW_HANDOFF_FIXED.py.bak` (legacy monolith)
- `/home/local-ai/Documents/V14_MINI_TRADING_AI.py` (5-person consent branch)
- `/home/local-ai/Documents/V14_FVM_Governor_President_Execution_Adaptive_v12_AuditorVisible.py` (v12 research branch)
- Emulator artefacts under `/home/local-ai/v21/v14 strategy/LOCAL_GATE_RUNTIME_OUTPUT/` and `THIRTY_DAY_BUDGET_TEST/`
- `/home/local-ai/v21/STRATEGY_RESULTS/*`

This folder now contains the extracted evidence. Regenerate any time with the two scripts below.

## Files in this folder

| file | what it is |
|---|---|
| `decode_embedded_governor.py` | decodes the 2,468-sample prebuilt dataset embedded in the legacy `.bak` |
| `prebuilt_governor_samples.json` | **the learned data**: 2,468 completed trades with every indicator value at entry |
| `prebuilt_governor_samples.csv` | same rows, flat CSV for Excel/pandas |
| `prebuilt_governor_stats.json` | per-bucket win rate / avg R (by side, pattern, S/R level, RSI regime, ADX, ATR, MACD, Supertrend, trend, breakout, volatility) |
| `extract_learned_data.py` | parses the emulator runtime log into the rows below |
| `governor_decisions.jsonl` | 358 Governor FINAL ACTION rows (context + per-level N/WR/TOL audit) |
| `trade_outcomes.jsonl` | 242 P2 live trade outcome reviews (WIN/LOSS + reward_r) |
| `h1_impulse_origin.jsonl` | 5,672 P1 H1 impulse-origin assessments |
| `telemetry_events.jsonl` | 43,703 P4 supervisor + team trade-monitor events |
| `governor_aggregate.json` | per-pattern Governor entry count / leverage / outcome count |

### What each prebuilt row contains (the "trigger" inputs)
`entry_ts, exit_ts, side(+1/-1), pattern, sr_level, source(LIVE/SHADOW), reward_r,
adx, atr_ratio, rsi14, rsi14_delta3, rsi_regime, rsi_momentum, supertrend_direction,
macd_state, candle_structure, ema20_slope_pct, ema50_slope_pct, candle_body_pct,
upper_wick_pct, lower_wick_pct, recent_range_atr, market_trend, breakout_context,
volatility_state, normalized_features{price_sma_bin, ema_spread_bin, rsi_bin, macd_atr_bin, atr_regime_bin}`

Reward is in R (stop multiples). Distribution: mean +0.317R, 42% of trades land at
exactly -0.5R (the legacy half-stop), 112 at -1.0R (full stop), the rest trail out.
LIVE=265 rows, SHADOW=2,203 rows.

---

## 1. What the embedded dataset actually teaches

Sample is a ~50% WR, +0.32R book, so the **overall edge is thin**. What matters is the
conditional structure — a few cells carry most of the positive expectancy:

### Cells with a real edge (n ≥ 100)
| context | n | WR | avg R |
|---|---|---|---|
| LONG · S/R R2 · inside range | 136 | 58.8% | **+0.466** |
| LONG · S/R R2 · breakout up | 148 | 58.1% | +0.398 |
| LONG · RSI LOW | 349 | 55.0% | +0.373 |
| SHORT · Supertrend BEARISH · volatility LOW | 111 | 60.4% | +0.444 |
| LONG · MACD BEARISH · inside range | 455 | 55.8% | +0.381 |
| SHORT · MACD BULLISH · inside range | 427 | 56.7% | +0.405 |
| LONG · BB_BREAKOUT · inside range | 136 | 58.8% | +0.466 |
| SHORT · S1 · inside range | 724 | 51.8% | +0.318 (the workhorse short) |

### Cells that lose (avoid / downweight)
| context | n | WR | avg R |
|---|---|---|---|
| LONG · R1 · inside range | 705 | 48.2% | +0.258 |
| SHORT · MACD BEARISH · inside range | 433 | 45.3% | +0.215 |
| LONG · Supertrend BULLISH · volatility LOW | 131 | 42.0% | +0.105 |
| SHORT · BB_TREND_STRUCTURE · breakout up | 69 | 43.5% | +0.220 |
| R3 level (any) | 9 | 33.3% | +0.068 |

**Takeaways**
1. **R2 is the long edge, R1 is not.** Long entries at the -1σ/-2σ band (R2) clear
   ~59% vs 48% at R1. Our engine currently treats all 5m signals the same; this is a
   candidate tier bump for longs tagged R2.
2. **"MACD disagrees with side" is bullish for the trade** (mean-reversion), not
   bearish. Long on bearish MACD = 55.8% / +0.38R; short on bullish MACD = 56.7% /
   +0.41R. Don't gate out counter-MACD entries — they are the edge.
3. **Low-volatility shorts in a bearish Supertrend are the single best short cell**
   (60.4% / +0.44R). High-vol bearish shorts are the worst (48.3%). Volatility
   regime should scale short size, not just arm a stop.
4. **Inside-range entries dominate the sample** (1,708/2,468). That is exactly the
   regime our `CONSOL_FILTER` blocks. The data says the *edge lives* inside range for
   the right S/R cell, so a blanket consolidation block throws away the best cells.

## 2. Legacy-vs-live exit model (measured on this repo's 1-year replay)

| run | return | maxDD | PF |
|---|---|---|---|
| live baseline v14.9.124 | **17.6%** | 30.8% | 1.30 |
| + `TRAIL_DISTANCE_START_R=2.0` | **47.7%** | 25.6% | 1.45 |
| + consol filter OFF | 24.7% | 31.1% | 1.35 |
| + short early-exit OFF | 6.8% | 30.2% | 1.21 |
| + no trailing (`TRAIL_DISTANCE_R=9`) | 41.2% | 27.4% | 1.41 |
| tier budget ×1.2 | 39.8% | 28.5% | 1.38 |
| tier budget ×1.6 + cap 9 | 33.6% | 31.9% | 1.35 |
| trade risk 4% | 32.7% | 38.4% | 1.33 |

- **Only one lever helps cleanly: trailing start at 2.0R.** Everything else either
  gives back return or adds drawdown. `SHORT_EARLY_EXIT` is *load-bearing* — disabling
  it collapses return to 6.8%, even though it prints -$221 of "losses" (it is cutting
  losers that would otherwise be worse).
- **Sizing is already saturated.** Peak effective leverage is 5.047× against the 6%
  notional cap and does not move when the cap is raised to 10/15/20%. Raising tier
  budgets beyond ×1.2 only adds drawdown. A Governor-style *allocation* change cannot
  beat this ceiling by itself; the constraint is trade selection and exit quality.

## 3. The 5-person consent protocol (MINI / v12) — worth reusing

`_p3_propose_entry → _p1/_p2/_p5 evaluate → _p4 consensus → _verify_approval_validity`.
The clever part is `_verify_approval_validity`: it freezes the approved parameters and
**rejects if a new bar arrived or any field mutated** (`APPROVAL_EXPIRED_NEW_BAR_ARRIVED`,
`*_MUTATION`). That is a genuine anti-parameter-drift guard we do not have. The v12
branch adds a **visible Auditor** that reports low-sample warnings without blocking
(`AUDITOR_BLOCKING=NO`), and tiered 1x-5x leverage keyed to per-level WR.

## 4. Legacy path/behaviour findings (from `.bak`)
- Structural consolidation detector needs 1.25-6×ATR range, 2+2 touches, 4 pivots,
  ADX<20, plus a confirmed-breakout escape.
- WFV direction + BE ratio selection: BE at 1.0R lifted the archive to 93.4% WR / 13.5DD.
- ATR-spike safety exit, daily trade budget, pattern-loss learning, BTC early warning
  (advisory only), Governor L1-L7 tiers, MTF M15/M30 phase, long downside guard.

## 5. Reproducible harness (this repo)
```
python3 bot.py --engine live/slot_engine.py --run-id NAME --equity 220 --quiet
```
Knobs confirmed live via env: `TRAIL_DISTANCE_START_R/_END_R`, `TRAIL_START_R`,
`TRAIL_TIGHTEN_AT_R`, `BE_AUTO_ARM_R`, `CONSOL_FILTER_ENABLED`, `CONSOL_ADX_MAX`,
`SHORT_EARLY_EXIT_ADV_PCT/_MINS`, `DAILY_LOSS_LIMIT_PCT`, `TP1_LOCK_R`,
`MAX_PORTFOLIO_NOTIONAL_PCT`, `MAX_SLOT_NOTIONAL_PCT`, `TIER_*X_BUDGET_PCT`,
`MAX_TRADE_RISK_PCT`, `MAX_COMBINED_RISK_PCT`.

## 6. Cross-candidate ranking from v21 (context, different strategy/harness)
- `MASTER_APEX_METRICS`: 5x max-strike = +115.6% / -27.6% DD (their numbers).
- `LEVERAGE_SCALING_REPORT`: 5x = +295% / -13.7% DD on a short-only 167-trade set.
- `LOOP_OPTIMIZER_LEADERBOARD`: best +610% / -12.6% DD at 5x, risk 5%, 175 trades.
These use a *different* strategy family (Ultra Pro Short / Master Apex) and a different
fee/slippage model — treat as a ceiling reference, not a drop-in.

---

## Bottom line for the next change
- Keep `SHORT_EARLY_EXIT`, keep the consolidation *sizing* path, add
  `TRAIL_DISTANCE_START_R=2.0`. That is the validated 17.6% → 47.7% step.
- To go past that, use the embedded data as a **selective gate**, not a blanket one:
  bump long size when `sr_level∈{R2}` (or RSI LOW / inside-range + R2), downweight
  long R1 and short bearish-breakout cells, and scale short size by volatility regime.
- Target set by user: **>120% return, do not commit below it.**
