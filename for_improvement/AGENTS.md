# AGENTS.md — Engine Improvement Workspace

Scope: everything under `for_improvement/`. The full doctrine lives in
`../STRATEGY_RULES.md`; read it first. Non-negotiable rules for this folder:

## Ownership (no overlapping data)
- This base engine owns: stop-loss placement, breakeven, trailing stop, entry
  filters, slots/tiers/budget, leverage/sizing, and the long overlay.
- Strategy plugins own only: identity (`key/name/tier/weight`), the short signal,
  `tp1_r`/`tp2_r`, `time_stop_min`, and their timeframe(s).
- Strategies must NOT define or influence `be_r`, trailing stops, `sl_atr_mult`,
  size, or orders. Do not add those back into the engine as
  strategy inputs.

## Reward multiples
- `tp1_r`/`tp2_r` are honored 1:1 (`tp = entry ± r * sl_dist`). No rescale
  multipliers.

## Exit policy (engine, universal)
- After TP1: stop locks +0.2R (`TP1_LOCK_R`) and the runner trails by the TP1
  distance. Shorts lock below entry, longs above entry.
- BE trigger and trailing defaults are engine env knobs
  (`BE_TRIGGER_R`, `BE_LOCK_R`, `TRAIL_START_R`, `TRAIL_DISTANCE_R`).

## Change protocol
1. Backup, then edit ONLY here (and the offline tester) until validated.
2. Test one strategy per run, full year, at its declared TF. Report in this
   order: cumulative PnL%, WR%, max DD%, 1yr trade frequency, then entry counts
   per slot class X5/X4/X3/X2/X1/LongX1/LongX2.
3. Promote verified changes to `live/`, re-sync the root mirrors, append a
   version entry in `live/version.md`, bump `VERSION`, commit.
4. Never touch `live/` before the offline test passes.

## Fidelity
- Evaluate signals on completed candles only. Tests must reproduce the live
  math 1:1.
