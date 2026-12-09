# V14.10 Governor — findings from the hedge-mode + 30-cycle work (2026-12-09)

## What was fixed this session (uncommitted, on top of v14.10.3 -> v14.10.5)
1. **Direction bug** — base engine called `allocate_and_enter(...)` without a
   `direction`, so every entry defaulted to short. `_resolve_side()` now reads
   the signal's `side` from `_strat_entry_meta` and is authoritative. Both long
   and short now record in live and shadow books.
2. **Cooldown clock bug** — `for_improvement/slot_engine.py` stamped
   `last_exit_time` with real `time.time()`. Offline replay now patches that
   module's clock too, so the 900s same-strategy cooldown uses replay time.
   Before: 465k cooldown blocks and 8 trades/year. After: real trade flow.
3. **Replay performance** — S/R ladders precomputed once per completed candle
   (range-limited), ATR-14 memoised by `(tf, len)`, root-CSV signature set
   cached in memory, `trade_data.csv` slices memoised. One-year replay:
   ~80 min -> ~10 min.
4. **Root CSV header** — an empty-but-present `trade_data.csv` now gets a fresh
   header instead of eating the first data row as its schema.
5. **Learning loop** — `sim/learn_loop.py` drives `--engine governor`, ingests
   live+shadow rows from `beta/trade_data.csv`, noise-cleans, folds quality
   rows into `sim/state/learn_trades.csv`, and rebuilds
   `beta/strategy_pool/governor_state.json` between cycles.

## Verified working
- Pure hedge mode: 8 shared slots, no `LONG_BULL` overlay, `long_short_conflict`
  returns False; long+short coexist in separate slots.
- 4 logical agents present: Gate/Filter, Entry, Exit, Data Manager.
- Spread check `_spread_ok`, TP-room check `_beta_tp_room_ok` on entry.
- Both books append to `beta/trade_data.csv` (portable, beside slot_engine).
- Governor learns real cells (e.g. SHORT|1d|R1 WR 75.8%, LONG|1d|S1 WR 79.7%).

## The hard finding: the edge is thin
One-year baseline (524k 1m bars, $220 equity):
- **+1.15% return, WR 69%, PF 1.22, DD 10%, ~316 live trades.**
- Average realized `reward_r` per live trade is only **~0.18R**.
- 212/229 exits are tagged "SL" but 116 are BE-stop *wins*: the auto-BE arms
  early and locks a small positive, so winners average ~+0.1R while losers run
  to ~-1R. Classic thin-edge / BE-cut profile.
- Sizing: median notional ~$108 on $220 equity (1.75% per-trade risk cap +
  stage-1 probe halving). But scaling risk 4.5x (8%/trade, 30% combined) did
  NOT raise return (~1.0%) — because the per-trade edge is near zero. Bigger
  size only magnifies a flat expectancy.

## What it would take to beat 120%
This is a *strategy edge* problem, not a code bug. Options, in order of impact:
1. Raise average R per winner: let winners run past the early BE (arm BE later,
   e.g. 1.0-1.5R, or trail-only without the 0.05R lock) so the right-tail R
   distribution widens. Trade-off: lower WR.
2. Improve the entry edge: require confluence (e.g. only trade cells the
   Governor has already proven >55-60% WR with n>=30), skip the rest. This
   raises average R by trading less but better.
3. Regime gating: the S/R signals are firing in both trending and choppy tape;
   filtering to high-conviction regimes should lift average R.
4. Only then raise sizing — a flat edge doesn't scale.

A 30-cycle loop over *identical* full-year windows does not add information
(same bars -> same trade IDs -> deduped). The loop is only useful with rolling
windows or additional data. For genuine learning, run chunked windows
(`--window chunks`) that cover different parts of the year, or feed new data.

## Status
- The hedge-mode conversion, spread check, root CSV, 4-agent structure, and the
  loop are complete and verified. **Not committed** — the "don't commit if
  <120%" gate is not met (+1.15%).
