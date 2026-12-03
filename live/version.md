# Live Package Versions

This folder is the deployable live package. It contains the launcher, slot
engine, active strategies, catalog, and pool mirror. Tester-only
`for_improvement/` and `sim/` remain at the deployment root, outside `live/`.
## v14.9.7 - 2026-12-03

- Long overlay pure-runner: no TP1 trim, no hard TP; trailing stop arms early
  (+0.4R start, 0.75R distance) and rides to the stop. Non-runner legacy path
  (TP1 trim + TP1-distance trail) retained and now pinned in tests.
- Long overlay budget = 95% of equity notional at 1x (LONG_BULL_BUDGET_PCT),
  flexing to 2x only when bull_regime and 1H ADX >= 25. Reports X1/X2 correctly.
- Conviction cut points lowered/tunable (RISKY<60, BALANCED<63, NORMAL<67,
  HIGH>=67) so all slot classes (incl. 5x) are reachable; observed max ~90.
- 1H RSI oversold policy: <=20 extreme oversold pauses shorts; 21-30 probe-only
  1x; >30 normal.
- PnL% now measured against the run's starting capital (start_equity baseline),
  shown on the dashboard and persisted across restarts.
- Catalog: real isolated 1Y metrics (Ret%, WR, PF, DD, Freq, slot 5x..1x counts,
  max conviction) for all installed strategies; 17 fully-tested non-installed
  strategies recorded under tested_strategies for promotion review.
- Strategy menu: added [P] PnL% and [F] Frequency sorts plus [5]/[4] 5x/4x slot
  count sorts; rows now show PnL%, 5x and 4x counts.
- Fixes: TP1 profit double-count on full close, short TP1 lock direction,
  stale be_r in margin-gate test, data-driven live-bundle and frequency tests.

## v14.9.6 - 2026-12-03

- Single-strategy report rule: PnL%, WR%, Max DD%, 1yr trade frequency, then
  entry counts per slot class X5/X4/X3/X2/X1/LongX1/LongX2.
- Offline tester emits this via format_report() and stores slot_usage_by_tier.
- Engine exposes long_bull_leverage so the reporter can split LongX1/LongX2.

## v14.9.5 - 2026-12-03

- Remove leftover overlapping fields: dead TP1_R_MULT/TP2_R_MULT knobs and
  CLI flags, unused SLOT_TIME_STOP_MIN defaults, and menu BE display.
- Drop stale offline-tester backup that referenced removed strategy fields.
- Prune duplicate pool candidates; repair the unique MFI_EXHAUST candidate
  (TF + time_stop, no be_r).
- Re-sync root strategy mirrors to live/.

## v14.9.4 - 2026-12-03

- Time stop is strategy-owned: ``META.time_stop_min`` again flows into the
  engine profile and is applied to the leased slot. Every plugin declares it.
- BE, trailing, stop distance and filters remain engine-owned.

## v14.9.3 - 2026-12-03

- Enforce disjoint ownership: strategies own only signal, tp1/tp2 and
  timeframe(s). Breakeven, trailing, SL, filters, slots, budget, leverage and
  the long overlay are engine-owned. Removed strategy be_r/trailing/sl_atr/
  time_stop fields and their plumbing.
- Honor strategy tp1_r/tp2_r 1:1 (removed TP1_R_MULT/TP2_R_MULT rescale).
- Fix short post-TP1 profit lock: stop now sits below entry (+0.2R), not above.
- Every plugin now declares its own META.timeframe; root strategies/pool/
  strategy_pool mirrors re-synced to live/.

## v14.9.2 - 2026-12-03

- Fix the locked --no-entry-filters preset: only auto-enable the tight
  macro + VWAP/ADX + funnel gates when none of the three filter flags
  were explicitly passed on the CLI. Respect explicit True/False so
  callers can bypass individual gates (fixes
  test_no_entry_filters_with_macro_disabled_bypasses_macro_gate).
- Keep the engine version synchronized with VERSION (v14.9.2).


## v14.9.1 - 2026-12-02

- Correct the tier budget display unit: 5x slots show `20.0%` instead of
  `2000%`.
- Keep 1x tier allocation unchanged at 3% total, 1.5% per short slot.
- Keep the engine version synchronized with `VERSION`.

## v14.9.0 - 2026-12-02

- Promote the audited 11-strategy pool and five-tier budget allocator.
- Add long ATR overlay, breakeven, trailing stop, consensus override, and
  long/short exclusivity gates.
- Full-year replay `live11_promotion_v1`: +147.77%, 73.40% WR, PF 1.578,
  29.35% max drawdown.
- Synchronize every live module and both catalogs during updates.

## v14.8.2 - Earlier release

- Previous production package before the five-tier promotion.
