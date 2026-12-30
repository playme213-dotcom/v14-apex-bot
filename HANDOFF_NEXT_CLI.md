# Handoff — V14 Apex Bot (paused 2026-12-18 at v14.10.176)

Workspace: `/home/local-ai/Desktop/vultr` (branch `main`, local commits not pushed)
Version: `v14.10.176` • Last commit: this time-stop change
Do **not** push or deploy to Vultr unless the user explicitly asks.
`.env` has `DRY_RUN=false` locally — **do not start the live engine or place live
trades**; all work below is paper/offline replay only.

## State

- Tests: `python3 -m pytest tests --ignore=tests/test_board_status.py -q` → **209 passed**.
  Legacy `testfiles/` smoke subset (updater + margin + routing + consensus) → **51 passed**.
- Uncommitted runtime writes (leave alone): `beta/strategy_pool/governor_state.json`,
  `beta/trade_data.csv`. Never commit these.
- Committed stack:
  - `78d8bab` v14.10.174 — compact main book + SUB sleeves to 3 slots.
  - `2e1b6de` v14.10.175 — compact-book tier priority, legacy SUB drain, probe isolation.
  - v14.10.176 — regime-aware time stop (`TREND_TIME_STOP_MULT=2.0`), progress-aware
    knobs (disabled by default), consensus `TIME_STOP_MULT` fix.
- The old legacy Python orchestrator/tmux `v14orchestrator` is dead; do not revive it.
- Two pre-existing Codex subagent sessions may still appear (`Rawls`, `Mill`); ignore/close.
- Manual cached-data replay lessons and revised discretionary rules:
  `docs/MANUAL_REPLAY_LEARNINGS.md`.

## Latest evidence (compact3, live engine replay, $10k equity, 5% SL/TP1, 2x 4H ATR)

3-month windows, current 8-strategy enabled pool:

| Window | Config | Return | Max DD | WR | PF | Trades |
|---|---|---|---|---|---|---|
| Q1 (Dec–Mar) | 6h baseline | +4.34% | 3.26% | 49.12% | 1.557 | 114 |
| Q1 | trend-2x (default) | +4.46% | 5.32% | 52.67% | 1.434 | 150 |
| Q4 (Aug–Nov) | 6h baseline | +1.66% | 2.65% | 43.48% | 1.354 | 115 |
| Q4 | trend-2x (default) | **+7.28%** | 2.67% | 46.38% | 1.913 | 138 |

Fixed-multiplier sweep: Q1 2x = +2.56%/DD 5.40%; Q4 3x = +9.47%/DD 3.34%.
Progress-aware stops alone underperformed both windows. Exit mix was still
time-stop dominated (Q1 100/114, Q4 102/115 at baseline), which motivated the
trend-only extension.

## Open audit findings (not yet fixed; do these next before live readiness)

1. **Scale-in direction bug**: `scale_in_slot` always sends `sell` and computes
   short-side TP prices even for a shared long slot (`for_improvement/slot_engine.py`
   around `scale_in_slot`). Make order side and TP prices direction-aware.
2. **Per-slot trailing config is inert**: `PhysicalSlot.trailing_distance_r` is set
   by consensus/consolidation but exit logic uses only global trail constants.
3. **Native stop lag**: software trailing/TP1-lock updates `sl_price` without
   re-arming the per-slot exchange stop (live crash/gap protection gap).
4. **PnL booked before fill confirmation**: TP1 and full-close update PnL/slot
   state before `create_order`; an order error can leave phantom PnL or duplicate exits.
5. **Timeout/strategy adaptivity**: per-strategy PnL flips by regime in Q1 vs Q4
   (Taker Delta positive both; CVD/PROP strong Q1 weak Q4; STOCH/CARTER opposite).
   Consider rolling live-performance gating only after the above safety fixes.

## Useful replay command (correct engine + equity)

```bash
MARKET_DATA_STALE_SECS=999999999999 \
VOLUME_LEVEL1_MIN_RVOL=0 VOLUME_LEVEL2_MIN_RVOL=0 \
VOLUME_LEVEL3_MIN_RVOL=0 VOLUME_LEVEL4_MIN_RVOL=0 VOLUME_LEVEL5_MIN_RVOL=0 \
ENTRY_GATE_ENABLED=false SLOT_LAYOUT=governor3 \
python3 -u slot_engine_offline_testing.py \
  --engine live --equity 10000 --strategy-dir testing_strategies \
  --start-index 15000 --max-bars 129600 --run-id <id> --quiet
```

Q1 starts at index `15000`; Q4 starts at `394560`. Always pass `--engine live
--equity 10000` — omitting them silently runs `beta` with $220 equity.

## Why the v21 numbers were wrong (key lesson)

`/home/local-ai/v21` reported +441% to +609%. Its simulators
(`autonomous_master_loop_daemon.py`, `test_unified_exact.py`, all
`STRATEGY_RESULTS/*`) contain **no fees, no slippage, no funding**. Replaying
its champion config (5x, 5% risk, h4_slope −0.02, 60-bar lookback, TP2 3.5R)
with fees added:

| Fee per side | Return | PF | DD |
|---|---|---|---|
| 0.00% | +212.8% | 1.439 | 35.8% |
| 0.02% maker | +83.7% | 1.216 | 45.7% |
| 0.05% taker | **−17.4%** | 0.940 | 63.6% |

Fee-aware replay of its "Bear Trap Reversal" rule is in
`sim/port_v21_beartrap.py` (1.5% risk, 5x cap, 385 trades/yr):

| Fee per side | Return | PF | DD |
|---|---|---|---|
| 0.00% | +138.6% | 1.351 | 12.5% |
| 0.02% maker | +51.6% | 1.150 | 19.3% |
| 0.05% taker | **−23.3%** | 0.918 | 34.3% |

Do not import v21 optimizations without re-running them fee-aware.

## Fee math / defect found in the live model

- Round-trip fee drag per trade ≈ `2 * fee_rate / stop_distance_pct`.
  At 0.05%/side and a 1% stop, fees are ~10% of 1R. Over 385 trades that is
  enough to turn +139% into −23%.
- V14 backtests assume **maker entry 0.02% + taker exit 0.05%**
  (`MAKER_FEE_PCT`, `TAKER_FEE_PCT` in `for_improvement/slot_engine.py`), but
  the live/sub-market order path submits **market** orders
  (`live/slot_engine.py` entry + TP1 `create_order(..., "market", ...)`).
  Real entry fee is therefore taker (0.05%), not 0.02%.
  Impact on the 10x year: ~$550 on ~$724 avg notional × 2,533 fills ≈ **−5.5%
  of starting equity**, i.e. real return closer to +20% than +25.6%.
- `v21` also already had the 4H EMA20 slope filter; the V14 macro gate is
  stricter (`h4_valid`, `d1_valid`, 24h VWAP, ADX/ATR safeguards). No port
  needed there.

## Recommended next steps (priority order)

1. **Decide the honest fee model.** Either set `MAKER_FEE_PCT=0.0005` for the
   market-order path, or implement true post-only/limit entry + maker TP exits.
   Any strategy comparison should use the real execution fee.
2. **Fee-aware entry gate.** Reject setups where
   `2*fee / stop_distance_pct` exceeds a configured fraction of 1R
   (e.g. 10%). This is the cheapest way to stop churn eating the edge.
3. **Port v21 bear trap only if maker fills are real.** `sim/port_v21_beartrap.py`
   shows the rule is viable at 0.02% and dead at 0.05%; it is a good candidate
   to package as a live strategy plugin **after** step 1.
4. **Prefer fewer/larger trades.** 12x ATR already improves PF and cuts fees.
   Resistance to 2,727 trades/year remains the main fee exposure.
5. **Fee-tier levers** (ops, not code): Gate.io VIP/GT discount, BNB fee
   payment, maker rebates. Confirm the actual account tier in `.env`.

## Useful commands

- Full tests: `python3 -m pytest tests/ -q --no-header --ignore=tests/test_board_status.py`
- Board tests: `.venv-tui-local/bin/python -m pytest tests/test_board_status.py -q --no-header`
- V14 replay: `python3 slot_engine_offline_testing.py --engine live --strategy-dir live/strategies --strategy BB_UPPER_REJECT --strategy CARTER_SQZ --strategy CVD_ACCEL_SNIPER --strategy DONCHIAN_FAIL --strategy OBI_ROUND_25 --strategy PROP_VWAS --strategy TAKER_DELTA_BURST --strategy FT_STOCH --strategy HILBERT_CREST --equity 10000 --cache sim/cache/sol_1y_v14_features.npz --short-sl-4h-atr 10 --run-id <id> --quiet`
- v21 bear trap replay: `python3 sim/port_v21_beartrap.py SOL_USDT_1m_1year.csv`
- Manifest check: load `live/updater.py` and compare `FILES` hashes to disk
  (82 files currently verify).

## Guardrails

- Short/bear priority only. 100% target is cumulative (compounding).
- Never trust fee-free backtests; always report fee rate and turnover.
- Keep `live/version.md`, `VERSION`, `live/MANIFEST.sha256`, and updater hashes
  in sync whenever a live file changes.
