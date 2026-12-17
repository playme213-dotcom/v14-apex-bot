# Handoff — V14 bot + v21 legacy study (2026-12-17)

Workspace: `/home/local-ai/Desktop/vultr` (branch `main`, local ahead of origin)
Version: `v14.10.170`  •  Last commit: `8201d57`
Do **not** push or deploy to Vultr unless the user explicitly asks.
`DRY_RUN=false` in `.env` — **do not place live trades**. Paper/backtest only.

## State

- Tests: `python3 -m pytest tests/ -q --no-header --ignore=tests/test_board_status.py`
  → 190 pass. `tests/test_board_status.py` via `.venv-tui-local/bin/python` → 8 pass.
- Committed: 10x ATR default, Governor L6–L10 ladder (inert at default 5),
  9-strategy selection fix, sizing study (`docs/SIZING_STUDY.md`), `mybot/`.
- Uncommitted runtime writes (leave alone): `beta/strategy_pool/governor_state.json`,
  `beta/trade_data.csv`.
- New, uncommitted: `sim/port_v21_beartrap.py`, this handoff file.
- An interrupted sweep may still be running: `pgrep -af bt_sweep`
  (`/tmp/bt_sweep.py`, taker-fee quality variants). Kill it if it interferes.

## Current V14 evidence (SOL 1y, 2025-11-25 → 2026-11-24, SOL −48%)

9-strategy live book via Governor engine:

| 4h ATR stop | Return | PF | Max DD | Trades |
|---|---|---|---|---|
| 10x (default) | +25.59% | 1.371 | 13.59% | 2,727 |
| 12x | +24.61% | 1.394 | 11.18% | 2,639 |
| 14x | +19.24% | 1.343 | 9.58% | 2,590 |

Entry sizing study (`docs/SIZING_STUDY.md`): risk-scaled beats fixed and pure
compounding; cumulative/pyramid (2 adds) = +37.2% at 23.45% DD; 3 adds worse.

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
