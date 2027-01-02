## v14.10.237 — traffic light orange-or-green entry gate; governor/vote set leverage

- Traffic light gate: entry and permission now allowed on both `ORANGE` and `GREEN`
  lights (previously only `ORANGE` in a `WEAK BEAR` phase), so phase no longer sets the
  max leverage — the governor and vote control leverage instead.
- Removed the per-side sub-market leverage caps (LONG 2x cap and SHORT floor) so the
  governor base leverage + vote-approved leverage apply to both long and short.
- Loosened SUB funnel defaults: `SUB_MARKET_MAX_CHASE_ATR` 1.8→6.0, min score 3→2,
  core flags `candle,volume,trend`→`candle`, min volume 10M→2M USDT — prioritizing
  multi-chunk execution over vote budget where acceptable.

## v14.10.234 — align SUB metal selection with confirmed side

- SUB auto-pick now ranks actionable setup quality before the weak-phase
  preference, so stronger metals such as XAU/XAG/PAXG are not skipped in
  favour of a lower-scoring `WEAK BULL`/`WEAK BEAR` symbol such as XAUT.
- In `direction_mode=both`, strategy results must match the side whose context
  was evaluated, and a confirmed long/short phase narrows evaluation to that
  aligned side. This stops a SHORT strategy from firing inside a BULL metal
  context and removes misleading SHORT timing failures on bullish metals.

## v14.10.233 — PNL moves ahead of STATE on the slot ledger

- Swapped the `STATE` and `PNL` positions in the slot ledger so profit/loss
  sits beside `BUDGET` in the wide table and ahead of `STRATEGY` in the
  80-column compact table, while `STATE` moves to the tail.
- Kept the compact ledger at its 75-column total width and preserved the
  existing `PNL` colour treatment and `STATE` emphasis.

## v14.10.232 — adopt legacy SUB positions into the ladder

- Open SUB sleeves saved before ladder metadata now backfill a filled entry
  chunk, the configured entry-relative band, and an anchor on load, so the
  Board shows `CHUNKS` and `RANGE` (for example `1/1`) instead of `—`.
- When directional votes raise the approved leverage, the adopted position
  ratchets into pending bot-managed market chunks at unique prices instead of
  jumping straight to a single market resize.
- The `sub_market_slots_get` control payload now includes ladder fields, and
  the paper SUB open path records the same ladder metadata.

## v14.10.231 — track SUB stops across all contracts

- Gate requires a contract id on every price-orders query. Conditional order
  listing now fans out across MAIN and every active/tracked SUB market,
  deduplicates the results, and records each order's market in the tracker.
- This lets the conditional ledger and safety sweep see SUB stops on pairs such
  as ZEC and BTC, so valid stops remain tracked instead of being repeatedly
  re-armed every reconciliation cycle.

## v14.10.230 — verify and repair SUB broker stops

- The 15-second conditional-order safety sweep now verifies every open live
  SUB sleeve against the exchange price-order book, not only the local saved
  stop ID.
- Missing or stale SUB stop IDs are automatically re-armed and classified as
  `SUB-*` in the conditional tracker, preventing an existing sleeve from
  remaining unprotected across a restart or manual order change.

## v14.10.229 — MAIN and SUB laddered market-order entries

- SUB sleeves now share the MAIN ladder controls: the first eligible rung is
  entered immediately, and remaining chunks are bot-managed market orders at
  unique prices across the configured lower-to-upper band.
- Ladder sizing respects each SUB pair's minimum order floor, price tick, and
  minimum notional; the preferred chunk count is reduced automatically when the
  approved notional cannot fund that many rungs.
- Vote leverage growth expands and resizes pending SUB chunks without changing
  already-filled rungs, while each fill recalculates aggregate VWAP, size, TP,
  and a single conditional stop.
- The SLOT LEDGER now shows `CHUNKS` and `RANGE` for SUB sleeves, and shared
  stop reconciliation preserves SUB conditional orders across restarts and
  periodic hygiene sweeps.

## v14.10.228 — keep effective leverage visible at 80 columns

- Folded the leverage ledger into one always-visible `LEV G/V/P/E` column:
  Governor base / current vote target / risk-capped plan / filled effective.
- The live SOL slot now renders values such as `2/4.03/1.05/0.26x` in the
  first screen instead of hiding effective leverage at the far right.

## v14.10.227 — separate Governor, vote, plan, and filled leverage

- The Board now labels the leverage column `GOV/VOTE/PLAN` and renders
  `base/current-vote-target/risk-capped-plan`, such as `2/4.03/1.051x`.
- The actual filled exposure is shown separately as `EFF LEV`, so a partially
  filled ladder is no longer misreported as the planned ladder leverage.
- Dashboard snapshots now expose the current vote-boosted target while
  preserving the Governor base and the risk-capped ladder plan.

## v14.10.226 — budget-aware fractional ladder max chunks

- The SLOT LEDGER `MAX CHUNKS` denominator now shows how many chunks the
  current slot notional budget can fund at the selected pair's minimum order
  size, capped by the configured chunk preference and price-step capacity.
- The ceiling uses the exact fractional effective leverage, including values
  such as `1.24x`, and increases as vote leverage ratchets toward `5x`.
- Ladder sizing and vote-driven expansion now respect the same budget ceiling,
  while already-filled chunks consume their actual notional when calculating
  remaining capacity.

## v14.10.225 — configured ladder max in slot ledger

- The Board SLOT LEDGER now displays ladder progress against the configured
  maximum chunk count, so an adjusted rung plan appears as `4/30` or `6/30`
  instead of `4/5` or `6/7`.
- Legacy snapshots without ladder max metadata keep their stored total.
- Bundles the v14.10.224 fixed-margin, vote-boosted leverage sizing release.

## v14.10.224 — fixed-margin leverage scaling

- Notional is now `fixed structural margin × vote-boosted effective leverage`
  for MAIN entries, ladder rungs, scale-ins, and vote increases.
- The Governor remains the leverage floor. An aligned directional vote raises
  effective leverage from the Governor base toward the approved ceiling; a
  weaker or opposed vote never shrinks an open trade.
- SUB sleeves use the same fixed-margin leverage model for entries, scale-ins,
  and vote ratchets.
- Gate.io market setup remains 5x isolated hedge. Effective exposure is still
  controlled by order notional rather than by changing exchange leverage.
- The Board VOTE column now shows Governor base leverage and the peak applied
  leverage, for example `2→4x`.

## v14.10.223 — vote growth expands active ladder chunks

- MAIN vote ratchets now compare against the full planned ladder, including
  unfilled rungs, instead of only the already-filled position size.
- When the vote rises, the ladder is expanded into additional distinct pending
  chunks and the unfilled allocation is redistributed across them. Shorts add
  rungs above the current price; longs add rungs below it.
- Vote growth no longer bypasses ladder execution with one oversized market
  order. Filled chunks stay unchanged, chunk prices remain unique, and all
  risk, margin, notional, pair-step, and preferred-count limits still apply.
- Ladder vote growth now also works before the first rung fills, with the
  original signal anchor persisted for restart-safe budget calculations.

## v14.10.222 — prioritize multi-chunk ladder execution over vote sizing

- Ladder entry sizing now compares the vote-sized allocation with the unvoted
  slot allocation at the same Governor leverage and selects the candidate that
  executes the most chunks.
- More executable chunks always win; when both candidates execute the same
  count, the larger unvoted allocation is used and the effective vote budget
  is recorded as 100% for that ladder.
- Pair minimums, price range, step size, risk limits, margin ceilings, and
  notional caps remain unchanged and still bound the final ladder.

## v14.10.221 — directional entry gaps and opposite-signal slow TP

- PARAMS now exposes separate same-direction and opposite-direction entry gaps,
  both defaulting to 1.5% of the prior entry and reloading live from
  `governor_config.json`.
- A new opposite-direction ladder can only arm against a currently profitable
  opposite slot after price clears the opposite gap. The old slot stops adding
  ladder exposure and becomes the transfer source.
- Each filled destination rung queues the matching quantity as a market
  reduce-only partial close on the old slot. Realized PnL is booked per chunk,
  the remaining source size is re-protected with its conditional stop, and the
  source is only finalized and freed when the last chunk transfers.
- Transfer links, pending quantities, closed quantities, and realized transfer
  PnL persist across restarts. Failed reduce-only closes keep their pending
  quantity for retry instead of losing accounting.
- Legacy TP/recheck/flip exits no longer race an active slow-TP source, and the
  overwhelming-side close skips the active transfer target.

## v14.10.220 — ladder range visible across all Vultr board paths

- The ANSI dashboard now prints `CH` (filled/total chunks) and `RNG`
  (lower/upper entry band) directly in every active slot row.
- The duplicate Textual board and narrow-screen CSS were synchronized with the
  primary Board so `CHUNKS` and `RANGE` cannot disappear on another entrypoint.
- Legacy open positions now backfill their entry-relative range from the active
  ladder settings without creating any additional orders or exposure.

## v14.10.219 — full-width ledger on narrow Vultr consoles

- The consolidated book row now stacks vertically below 120 columns, giving
  the SLOT LEDGER full width so `CHUNKS` and `RANGE` are readable on the
  standard 80-column Vultr board.
- `RANGE` now sits directly after `CHUNKS` in the wide ledger too.
- Legacy open positions without saved ladder metadata report `1/1` instead of
  a blank chunk cell; new ladders retain their real `filled/total` state.

## v14.10.218 — compact ladder ledger and restart-safe chunk memory

- The compact 80-column Vultr SLOT LEDGER now shows `CHUNKS` and `RANGE`
  directly beside `SLOT` and `VOTE` instead of hiding them in the wide view.
- Ladder metadata (`chunk index`, `total chunks`, lower/upper bands) now
  persists with each active slot and restores after a restart.
- Pending ladder rung state now persists too, so an engine restart no longer
  forgets unfilled chunks for an active market-order ladder.

## v14.10.217 — configurable ladder chunks and entry-relative range

- Ladder range now anchors to the first entry price: 1% below and 4% above
  by default instead of using the price-reaction lookback swing.
- Long ladders mirror the range and fill order relative to shorts, preserving
  the configured adverse-side reach in both directions.
- PARAMS now exposes ladder chunk count plus below-entry and above-entry range
  percentages; saved values reload directly into the live engine.
- The PARAMS summary and Governor snapshot report the active ladder settings.

## v14.10.216 — VOTE visible in CONSOLIDATED view too

- Moved `VOTE` directly after `SLOT` in the full CONSOLIDATED slot table as
  well as the compact view, so active `entry→peak` vote budgets are visible in
  the default narrow Vultr Board without horizontal scrolling.

## v14.10.215 — keep VOTE visible on narrow Boards

- Moved the compact ledger's `VOTE` column directly after `SLOT`, so the
  `entry→peak` vote budget remains visible in the live 80×24 Board instead of
  sitting behind horizontally scrolled columns.

## v14.10.214 — Board vote budget visibility

- MAIN and SUB ledger rows now include a compact `VOTE` column showing each
  active trade's entry budget and highest ratcheted budget (`0.79→0.79`).
- Vote continues to control only the 10%–100% slot budget allocation; Governor
  leverage and gate behavior are unchanged.
- SUB ledger rows now show the stored trade side (`LONG` or `SHORT`) instead of
  always displaying `SHORT`.

## v14.10.213 — independent SUB LONG/SHORT phases in BOTH mode

- SUB `direction_mode=both` now keeps separate long and short score, trend,
  RSI, and confirmed-phase rows for every scanned market. Ranking uses the
  operator's configured mode instead of silently falling back to SHORT-only.
- SUB phase views and auto-pick can therefore select a LONG phase where it is
  stronger while the other pools remain SHORT, without mixing trend fields
  between sides.
- The SUB panel now displays the real `DIR` and `SIDE` (`SHORT ONLY`,
  `LONG ONLY`, or `BOTH` / `SHORT|LONG|AUTO`) instead of the stale hard-coded
  `LOCK SHORT ONLY` label.

## v14.10.212 — vote budget ratchet + reaction proximity (MAIN + SUB)

- Vote sets each MAIN/SUB trade's initial budget and may only increase it while
  the trade is open (10%–100% of the slot allocation). An active position is
  never reduced by a lower vote.
- Budget growth is frozen when the trade's strategy proximity is above 100%
  (strategy has left its reaction range). Applied identically to MAIN and SUB.
- Price Reaction and SL Cluster Opportunity now report live idle proximity
  (0–99) even without a trigger, so the Strategy Desk PROX column and the
  vote-range gate work continuously.
- Price Reaction panels display the proximity reading; SUB vote resizing
  evaluates the opening strategy's live proximity before adding size.

## v14.10.211 — SUB direction mode and side-aware training/sizing

- Added `direction_mode` for dedicated SUB-market sleeves (Short only / Long
  only / Both), persisted in `sub_market_config.json` and editable from PARAMS.
- Made SUB scan, strategy routing, traffic-light scope, entries, stops, targets,
  exits, scaling, and Governor learning side-aware.
- Added mirrored LONG paper training with side-completion tracking so BOTH mode
  cannot trade an untrained side; existing trained sides remain available while
  the missing side trains. Sides that produce zero paper trades stay untrained,
  and a run with no trades fails instead of unlocking the direction gate.
- SUB entries reject minimum-order rounding above the vote-sized target, and
  live vote resizing now re-arms protection or flattens on stop failure and
  closes cleanly when target quantity reaches zero.
- Added direction, LONG entry, vote-floor sizing, resize safety, and dual-side
  training tests; full suite 384 passed, 3 skipped.

## v14.10.210 — UPNL percentage uses current account equity

- NET UPNL percentage now divides fee-adjusted UPNL by total current account
  equity instead of entry notional.
- Applied consistently to the engine snapshot, terminal dashboard, Textual
  capital panel, ANSI capital panel, and follower remote monitor.
- Updated `tests/test_pnl_metrics.py` to lock the equity-based denominator.

## v14.10.209 — fixed 5% SL; disable live time-based early exits

- Live MAIN and SUB entries now use an exact 5% stop-loss distance instead of
  the legacy 10x-ATR MAIN stop that could widen beyond 5%.
- LIVE time stops and SUB `MAX_HOLD` exits are disabled, so open trades wait for
  SL, TP, BE, or trailing protection instead of being cut at 240 minutes.
- Startup/tick repair tightens pre-existing wider stops to 5% and re-arms the
  broker stop; already-protected BE/trailing stops are never loosened.
- Added `tests/test_fixed_sl_no_time_exits.py`.

## v14.10.208 — MAIN direction mode parameter (Short only / Long only / Both)

- Added `direction_mode` to `governor_config.json` and the PARAMS modal:
  - `short` (default) — preserves the historical short-only MAIN book.
  - `long` — blocks shorts, allows LONG entries in a bullish regime (1x-2x).
  - `both` — shorts use the bear traffic light; longs use the bull regime.
- PARAMS read-only tab now shows the active DIRECTION (Short only / Long only /
  Both) next to the MAIN leverage ladder.
- Engine enforcement (defense in depth): `_plugin_triggers`, `allocate_and_enter`
  and `_refresh_plugin_signal_state` all filter by `_side_allowed`, so a side
  that PARAMS disallows never reaches the book or shows READY.
- Long entries use the bullish funnel mirror + `long_permission_allowed`
  (BULL phase or long directional vote); long leverage is capped at 2x.
- Operator saves apply live via `governor_config_save` -> `_reload_governor_config`.
- Added `tests/test_direction_mode.py`; full suite 360 passed, 3 skipped.

## v14.10.207 — Textual board display fix (desk tab + scroll-safe layout)

- Root cause: `live/tui/board.tcss` (the stylesheet Textual actually loads for
  `live/tui/app.py`) was stale and missing rules for current widget IDs
  (`#desk-tabs`, `#book-center`, `#book-depth-btc`, `#phase-scroll`). Earlier
  display fixes had been applied to the unused root `live/board.tcss`.
- Rewrote `live/tui/board.tcss` to match the current compose: fixed heights for
  top/mid/book-row/phase-row/desk-tabs, `#grid-view`/`#compact-view` height auto
  so `#board` scrolls instead of clipping everything below the fold.
- STRATEGY DESK tab (Params | Strategy Desk | Watch Zones) now renders at 18
  rows with its panel filling the tab; DESK button stays visible in both CELL
  and CONSOLIDATED views and switches to grid before opening the desk tab.
- Price reaction and centered BTC book depth are no longer hidden on narrow
  consoles; compact detail tabs stack full-width under the strategy desk.
- `v14_board.py` / `Board` now default to the CONSOLIDATED (grid) view.

## v14.10.206 — daily profit guard (<=1% daily PNL rest rule)

- Added `DAILY_PNL_STOP_PCT` param (default 1.0) of current equity.
- Any closed win <= 1% of equity flags `daily_pnl_rest`: remaining main +
  SUB trades close after the current bar, rest for remaining UTC hours,
  resume next day (UTC-day reset).
- New entries (incl. `PRICE_REACTION`) are blocked via `short_entry_gate_status`
  while resting; the `PRICE_REACTION` independent signal is not otherwise
  suppressed.
- Logs `daily_pnl_rest` reason to the decision trace and dashboard; exposes
  `daily_pnl_rest` in `dashboard_snapshot()` totals.
- Local only; live mode on Vultr untouched.

## v14.10.205 — daily PNL% + fee-adjusted net UPNL%

- DAILY realized PnL now displays its percentage against current account
  equity in the compact dashboard, Textual capital panel, legacy board, and
  remote monitor.
- NET UPNL now displays a percentage of total main + SUB entry notional and
  consistently deducts both entry maker and exit taker fees.
- SUB slots persist gross PnL, maker/taker fees, net PnL, and mark price so the
  board total matches the engine snapshot.
- Dashboard snapshots expose `daily_pct`, `upnl_pct`, gross PnL, entry/exit
  fees, and total fees for consistent display across clients.

## v14.10.204 — live four-factor price-reaction S/R detector

- Added an independent live S/R detector for `PRICE_REACTION` using recent
  completed 1m candles only: delta proxy, relative volume, hourly TPO
  acceptance, and candle reaction/rejection.
- Live zones now own current support/resistance detection. Learned historical
  zones remain fallback levels and aligned confirmation support instead of
  overriding the current market read.
- Added noise controls: volatility-scaled zones, minimum revisited touches and
  TPO buckets, touch-gap filtering, forming-candle exclusion, and invalid OHLCV
  row rejection.
- Wired the same immutable live detector into SUB price-reaction trackers with
  deduplicated price history and directional approach tracking.
- Board price-reaction panel now shows source, live-zone count, delta balance,
  and live score. High-volume breakout-risk zones are neutralized and blocked
  from independent triggering.
- Added 13 focused live S/R tests. Bump VERSION v14.10.204.

## v14.10.201 — leverage-first execution + notional-driven SUB leverage

- Every live entry / scale-in (main book, long overlay, swing, SUB) now sets
  the market to 5x isolated first via
  `await exchange.set_leverage(5, market, {"marginMode": "isolated"})` before
  submitting the actual order (through `prepare_copier_account`).
- SUB exchange leverage is always 5x isolated; effective leverage is driven by
  notional against the slot's allocated margin (fractional 0.1x-5x), scaling
  toward the Governor cap on GREEN.
- SUB `entry_margin` now anchors to the allocated slot margin and
  `entry_lev = filled_notional / allocated_margin`.
- Live SUB budget now re-reads the fresh exchange balance before sizing.
- Bump VERSION v14.10.201.

## v14.10.200 — Book depth 11 ASK + 11 BID rows

- BOOK DEPTH SOL/BTC panels now show 11 ASK rows and 11 BID rows (still
  height-adaptive in compact layouts).
- Bump VERSION v14.10.200.

## v14.10.199 — Book depth 8 ASK + 8 BID rows

- BOOK DEPTH SOL/BTC panels now show 8 ASK rows and 8 BID rows (adaptive in
  compact layouts).
- Fixed ask slice to show the nearest 8 ask levels (highest at top down to
  best ask) instead of the farthest levels of the ladder.
- Bump VERSION v14.10.199.

## v14.10.198 — SUB phase spike monitor fix + depth book items

- Root cause: SUB `_phase_sequence` calls advanced the traffic light without
  the 15m ATR context, and `_traffic_info_fields` overwrote the scan row with
  `NO_DATA` defaults on every autopilot/candidate pass.
- Added `_traffic_atr_spike_from_info` and pass ATTR context into every SUB
  traffic advance (scan, phase views, autopilot, candidate, scale, entry,
  dashboard snapshot). ATR fields now round-trip through the traffic light.
- 15m ATR context is computed BEFORE the scan traffic advance so the light
  and board see the same spike evidence; open slots keep the last ATR snapshot
  so phase views survive scan gaps.
- Board SUB PHASE waits read the active VIEW's ATR fields (fallback to
  sub_market) and always render the SPIKE item (`─ no data` until populated).
- BOOK DEPTH SOL adds a BOOK structure item (DEPTH OK / THIN / VACUUM);
  BOOK DEPTH BTC adds a BOOK notional balance item (Gate BTC contracts
  converted with 0.0001 BTC contract size; previously 10,000x too large).
- Regression test: SUB traffic advance preserves ATR context from scan rows.
- Bump VERSION v14.10.198.

## v14.10.197 — SUB phase spike monitor + book depth items

- SUB market scan now computes a causal 15m ATR-spike context per symbol
  (slope-gated, same as MAIN) and exposes it on each rotating phase view and
  the sub_market snapshot.
- SUB PHASE panel renders the same SPIKE line as MAIN PHASE:
  `SPIKE ▲ UP Xx slope +Y%` / `SPIKE ▼ DOWN` / `SPIKE ─ neutral`.
- BOOK DEPTH SOL/BTC panels show summary items at the top: imbalance %,
  SHORT guard verdict (SOL), BTC lead bias, and the 15m SPIKE state.
- Updated stale board test to the `phase-sub-text` widget id.
- Bump VERSION v14.10.197.
## v14.10.196 — Phase row below strategy desk

- Moved MAIN/SUB PHASE row out of the 60-col book-right column to a full-width
  row below #book-row (under the strategy desk + book depth).
- Book depth now fills the right column (1fr, no 20-line cap); phase row is a
  fixed 14-line horizontal row.
- Bump VERSION v14.10.196.
## v14.10.195 — Always-visible ATR spike monitor

- MAIN PHASE panel shows a dedicated SPIKE line (direction, magnitude, slope).
- Gate strip shows an always-visible SPIKE indicator (UP/DOWN/neutral + mag)
  so the 15m ATR monitor is never scrolled off at small terminal sizes.
- Bump VERSION v14.10.195.
## v14.10.194 — Narrower slot ledger / strategy desk

- book-left (SLOT LEDGER + STRATEGY DESK) narrowed to 0.5fr
- book-right (BOOK DEPTH + phase panels) widened to 1.5fr
- Bump VERSION v14.10.194.
## v14.10.193 — Increased phase panel height to 40 lines

- book-row/book-right/book-depth increased from 29 to 40 lines
- phase-row/phase-panel increased from 29 to 40 lines
- MAIN/SUB phase panels show more detail without cramping
- Bump VERSION v14.10.193.
## v14.10.192 — Expanded MAIN/SUB phase panels side-by-side

- Phase panels now side-by-side (Horizontal phase-row) instead of stacked vertically
- Each panel gets 29 lines height, full width — much more visible
- MAIN PHASE shows ATR spike details: direction ▲/▼, magnitude, ATR%, slope %, stiff/flat tag
- SUB PHASE shows ATR spike info + expanded market data (RSI, ST, ADX, drop, budget, slot cap)
- Bump VERSION v14.10.192.
## v14.10.191 — ATR spike compacted into phase panel TRAFFIC line

- Combined ATR spike state/direction/slope into the TRAFFIC line on MAIN
  PHASE / SUB PHASE panels instead of a separate line (phase panel too small
  for extra rows).
- Shows: `▲/▼ SPIKE +X.XX%` when spiking, `─ ATR watch` when neutral.
- SYSTEM OVERVIEW compact cell retains full ATR spike details (magnitude,
  ATR%, slope, stiff/flat tag).
- Bump VERSION v14.10.191.
## v14.10.190 — Grid view crash fix + ATR spike monitor on phase panel

- Fixed `NameError: name '_atr_spike_kv' is not defined` in grid MARKET panel
  (`self._atr_spike_kv(data)` instead of bare `_atr_spike_kv(data)`), which
  crashed the board when switching to grid view.
- Removed duplicate `Static` children from MAIN PHASE / SUB PHASE panels in
  compose — `_build_tables()` already mounts them, preventing `DuplicateIds`.
- ATR spike monitor (15m) displays on MAIN PHASE panel beside TRAFFIC line,
  showing direction, magnitude, slope, and stiff/flat tag.
## v14.10.188 — ATR spike on consolidation/phase panel

- Fixed phase panel rendering: MAIN PHASE / SUB PHASE panels now target
  `phase-text` / `phase-sub-text` Static children (previously `_query_text`
  silently failed because the panels were bare `Panel` containers with no
  Static body widget).
- ATR spike monitor (15m) now renders on the consolidation/phase panel
  beside the MAIN phase TRAFFIC line, showing direction, magnitude, slope,
  and stiff/flat tag — visible in grid view.
- Bump VERSION v14.10.188.

## v14.10.187 — ATR spike slope gate + board slope display

- **ATR spike now requires stiff slope**: `traffic_atr_spike_context()` declares an
  ATR spike only when BOTH volatility expansion (`ATR >= spike_mult * trailing ATR avg`)
  AND a stiff directional slope (`|slope_pct| >= slope_threshold`) hold over the
  15m lookback window. Without a stiff slope, elevated ATR is treated as chop and the
  spike stays neutral — no fast-flip up the traffic light.
- **New fields**: `atr_slope_pct` (window-slope % change) and `atr_slope_stiff`
  (boolean) added to the ATR context, traffic-light fields, and the engine socket
  snapshot under `phase_confirmation`.
- **Board slope display**: both the grid MARKET panel KV cell and the compact
  SYSTEM OVERVIEW ATR SPIKE cell now show `slope +X.XX% (stiff|flat)` alongside
  magnitude and ATR%.

## v14.10.183 — SUB leverage steering + 1:1 SL/TP1 floor

- **Rotating SUB phase panel**: the Textual board now receives three engine
  phase views (`METALS`, `COMPANY`, `ALT / MEMES`) and cycles the SUB PHASE
  panel every 3 seconds, including active market, traffic light, KDJ, strategy,
  exhaustion, and slot information.
- **Explicit LIVE override**: the DRY -> LIVE dialog can explicitly allow an
  existing untracked Gate position/order to remain unmanaged, instead of
  blocking the mode switch.
- **HTTPS copier services**: added a QR-based TRX top-up page with on-site hash
  confirmation and a read-only remote monitor for copier-facing HTTPS access.
- **Real leverage follows the traffic light**: SUB entries still open on a
  real `1x` isolated probe. Once GREEN confirms the bear continuation, the
  scale-in step now calls Gate `set_leverage` up to the Governor-approved cap
  before adding size; a failed leverage change or scale order leaves the probe
  and stop intact.
- **Visible leverage plan**: SUB slot rows show `entry/cap` leverage during the
  probe (for example `1/5x`) and collapse to the active multiple after scaling.
  `market_leverage` is persisted with the slot for restart/audit clarity.
- **TP1 aligned with the stop floor**: with the 5% minimum movement active,
  SUB TP1 is now at least 5% and never closer than SL, so the current `2%/4%`
  config no longer turns a 5% stop into a 10% TP1. TP2 remains the runner.
- **SHORT-only confirmation**: SUB discovery, strategy evaluation, entry,
  restored state, and scale-in all reject non-SHORT signals; the sleeve
  actively scans only markets eligible for a bearish SHORT setup.
- **Validation**: full maintained suite passes **282 tests**.

## v14.10.182 — macro-owned MAIN phase

- **Single phase owner**: MAIN phase now comes only from the 1D/4H/1H macro
  gates. KDJ never creates or replaces the macro phase; it only confirms or
  rejects `3 -> 2` and `3 -> 2 -> 3` traffic-light transitions.
- **Phase panel consistency**: the MAIN Phase panel now displays the macro
  phase and keeps the 1H bearish scan score as a separate diagnostic. A macro
  `BULL` phase therefore displays RED instead of an unexplained yellow lamp.
- **SUB de-correlation**: automatic SUB selection now uses the same macro-owned
  MAIN phase/bias as the traffic light instead of the scanner's 1H label.
- **Regression coverage**: added tests proving KDJ cannot change the raw macro
  phase and that snapshot/scanner labels cannot override the Phase panel.

## v14.10.181 — KDJ live dependency + traffic-light phase gates

- **Hard phase traffic light**: MAIN and SUB markets now require the ordered
  `RED -> ORANGE -> GREEN` sequence. `ORANGE` permits only a `1x` SHORT probe;
  `GREEN` permits scaling that probe; `RED` blocks new risk.
- **KDJ transition decisions**: `3 -> 2` degrades are accepted as ORANGE only
  when causal closed-bar KDJ shows bearish continuation, otherwise they reset
  to RED for bear exhaustion or no edge. `3 -> 2 -> 3` reclaims GREEN only
  with the same KDJ continuation support; unconfirmed reclaims stay RED.
- **Phase panel visibility**: the Textual Phase and SUB Phase panels show the
  active RED/ORANGE/GREEN lamp, trading permission, transition reason, and KDJ
  J/slope verdict. Repeated scan/candidate calls are idempotent.
- **Tests**: full maintained suite now passes **259 tests**.

- **KDJ live error fixed**: moved causal bucket/alignment helpers into
  `live/timeframe_features.py`. `KDJ_PEAK_EXHAUSTION` and `ALT_REJECT_SHORT` no
  longer import the undeployed research module `sim.gold_features`, eliminating
  the live `ModuleNotFoundError` that showed `ERROR` and `-100%` proximity.
- **Early-bear timing**: KDJ now requires RSI(14) above `60` on the completed
  30m setup before a SHORT trigger can arm.
- **No-chase guard**: KDJ rejects triggers when price is already more than
  `1.8 × ATR(14)` below the recent 20-bar high. Blocked raw triggers are capped
  below strike proximity so the Strategy Desk no longer overstates readiness.
- **Regression coverage**: added tests for the missing-module deployment path,
  the RSI >60 gate, and chase rejection.

## v14.10.180 — shadow book cap 500

- Raised the rule-free shadow book default from `50` to `500` concurrent
  positions (`SHADOW_MAX_POSITIONS=500`; environment overrides still win).
- The board continues to display `active/max`, for example `Total=12/500`.
- Added a regression test for the 500-position default. Full V14 suite:
  **230 passed**.

## v14.10.179 — hard-cap SUB book to 3 + slot notional

- **Exactly three SUB sleeves**: retired the old swing allocation (`16-20`) so
  the active sub-market book is only `SUB-01..SUB-03` (internal `11-13`).
  Persisted `swing_enabled=true` is forced off and stale `16-20` rows are not
  restored or offered for new entries.
- **Notional in slot info**: main and SUB slot snapshots now carry entry
  notional, and the board adds a `NOTIONAL` column to both the full and compact
  slot ledgers (using `size × entry × contract_size` as a fallback).
- **Board clarity**: the empty SUB summary remains `SUB-01..SUB-03`; the
  misleading `SUB-06..SUB-10` rows are gone.
- **Tests**: 229 V14 tests, 9 Textual board tests, sub-market focused tests,
  and Rust/updater checks remain green.

## v14.10.178 — KDJ peak-exhaustion strategy + paper-trade build

- **KDJ Peak Exhaustion (`KDJ_PEAK_EXHAUSTION`)**: new 30m plugin
  (`live/strategies/kdj_peak_exhaustion.py`). It shorts a KDJ(9,3,3) roll-over
  that stays within 5% of the exhaustion peak while the 4H EMA20/EMA50 trend is
  bearish. One trigger per episode; re-arms only after J resets below 70.
- **Rust/Python parity**: the KDJ loop uses the Rust `kdj_peak_exhaustion`
  kernel when available; both paths now share the same bearish episode state
  machine, so triggers and proximity are identical with or without `v14_core`.
- **Isolated 3-month SOL replay** (`kdj_peak_3m_v2`, 131,040 bars): 8 closed
  trades, WR **62.5%**, PF **4.11**, max DD **0.63%**, fees **$0.38**, net
  **+1.45%** (32 trades/yr pace). Registered in the master catalog and promoted
  to **paper-trade probation**; full-year walk-forward still required for live.
- **Paper deployment**: Vultr deploy now installs the minimal Rust toolchain,
  `requirements-rust.txt`, and `scripts/build_rust_core.sh`, builds/installs
  `v14_core` into the bot venv, and validates the Rust accelerator before
  restart.
- **Tests**: 229 V14 tests, 8 Textual board tests, and 23 updater tests pass.

## v14.10.177 — hybrid Rust scanner kernel + fill-confirmation safety

- **Rust feature kernel**: added `rust/v14_core` (PyO3) and
  `live/rust_accel.py`. The sub-market bearish scanner now computes RSI(14),
  ATR(14), Supertrend(14, 3.0), EMA(20), and ADX(14) in Rust, with an automatic
  Python fallback when the extension is not installed.
- **Measured acceleration**: the 120-bar scanner path is about `3.25x` faster;
  the full-year-sized feature arrays are about `25x` faster (`0.104s` vs
  `2.65s`) with lower peak memory (`~89 MB` vs `~160 MB` in isolation).
- **Final compact SUB book**: three SHORT-only slots (`SUB-01..SUB-03`,
  internal `11-13`) with the shared remaining-margin budget. Long-side metadata
  is now rejected at the entry boundary as defense in depth.
- **Fill-confirmation safety**: live closes, TP1 partials, and stage-2
  scale-ins now book PnL/state only after an accepted exchange order. Rejected
  or failed orders keep the existing slot state intact.
- **Direction-aware scale-in**: shared long slots now submit `buy` and compute
  long-side TP prices; short slots continue to submit `sell` with short-side
  targets. Governor evidence is recorded only after a confirmed close.
- **Tests**: 219 V14 tests and 8 Textual board tests pass.

## v14.10.176 — regime-aware time stop (trend extension)

- **Trending time-stop extension**: `TREND_TIME_STOP_MULT` (default `2.0`)
  extends a slot's time stop only when `market_state == 1` (ADX-confirmed
  trend). Consolidation (`market_state == 2`) and unknown (`0`) keep the base
  360/480-minute cutoff. With the 5% SL/TP1 floor, 6h was exiting 100/114
  trades in Q1 and 102/115 in Q4, often before a 1:1 target could mature.
- **Tunable progress-aware stop** (disabled by default):
  `TIME_STOP_MIN_PROGRESS_R` (`-1` = legacy close at cutoff) and
  `TIME_STOP_HARD_MULT` (default `2.0`) let a trade with favorable progress
  run to the hard cap while stagnant trades close at the base cutoff.
- **Consensus consistency**: `_configure_consensus_slot` now applies
  `TIME_STOP_MULT` instead of ignoring it.
- **3-month sweep (compact3, `--engine live --equity 10000`, 2x 4H ATR, 5% floor)**:
  - Q1: baseline `+4.34% / DD 3.26% / PF 1.557` (114 trades) vs trend-2x
    `+4.46% / DD 5.32% / PF 1.434` (150 trades).
  - Q4: baseline `+1.66% / DD 2.65% / PF 1.354` (115 trades) vs trend-2x
    `+7.28% / DD 2.67% / PF 1.913` (138 trades).
  - Fixed multipliers for reference: Q1 2x `+2.56% / DD 5.40%`, Q4 3x
    `+9.47% / DD 3.34%`; progress-aware alone underperformed both windows.
- **Tests**: added time-stop decision, consensus multiplier, and trend-only
  extension tests.

## v14.10.175 — compact-book correctness fixes

- **Priority tiers in the compact book**: `tier_rank()` now honours each
  physical slot's declared tier (1-5) before falling back to leverage. In
  `governor3` all three slots carry the same 5x ceiling, so the old
  leverage-derived rank collapsed them to rank 1 and blocked tier-2+ strategies
  from ever preempting. Compact3 now ranks `[1, 2, 5]`; legacy layouts keep
  their leverage-derived ranks.
- **Governor5 per-slot budgets**: the equal 20% per-slot budgets are now
  actually binding for `SLOT_LAYOUT=governor5` instead of being overwritten by
  the tier allocator.
- **Legacy SUB sleeve drain**: persisted open rows on the retired SUB 14-15
  sleeves are restored and managed SHORT-only until they close, but are never
  offered for new entries. Empty legacy rows are dropped; new SUB entries stay
  in 11-13 only.
- **Probe slot isolation**: in legacy layouts a 1x probe whose physical 1x slot
  is occupied now waits instead of borrowing a 4x/5x slot. Governor layouts
  (no physical 1x slot) still lease a shared 5x-ceiling slot at 1x sizing.
- **Tests**: added compact priority-tier, conviction-routing, governor5 budget
  and legacy SUB drain coverage; full suite **206 passed**
  (`test_board_status.py` excluded as before).

## v14.10.174 — compact 3-slot main book + 4H spacing sweep

- **Compact main book (`SLOT_LAYOUT=governor3`, now the default when
  `CONVICTION_ROUTING=true`)**: three shared main slots, each carrying an
  equal **1/3 margin budget** (100% total) and the Governor ceiling (5x).
  The tier-budget allocator is bypassed for this layout so the three budgets
  are spent directly instead of being re-split by leverage tier. Legacy
  `conviction`, `governor5`, and `10` layouts remain selectable via
  `SLOT_LAYOUT` for A/B replays. The live hedge book still dissolves the
  dedicated LONG_ONLY slot.
- **Compact SUB book**: sub-market sleeves are compressed from 5 to 3
  (`SUB_MARKET_SLOT_NOS=(11,12,13)`, displayed SUB-01..SUB-03). The shared
  60% margin budget and 20% per-slot cap already fill at three sleeves, and
  `SUB_MARKET_MAX_MARKETS` defaults to 3, so the extra two slots were spare
  concurrency. Swing sleeves keep their 16-20 range. Legacy 14-15 persisted
  rows are ignored on restore.
- **Release validator**: `validate_release_rules` now checks the compact
  3-slot Governor book (default `governor3`, HIGH/NORMAL/RISKY slots, equal
  1/3 budgets) instead of the retired 5-slot regex, so updater hot-swaps
  validate the book that actually ships.
- **Why**: 4H-ATR entry spacing already limits the main book to roughly three
  concurrent rungs. In the old 7-slot conviction layout, most signals were
  routed to the low-conviction 1x/5–8% slots; moving to three equal 1/3 slots
  lets the same signals size at the Governor's awarded leverage while the
  per-trade (2.25%) and combined (6.5%) stop-risk caps remain in force.
- **Validation (5% SL/TP1 floor, 2.0x 4H ATR spacing, current strategy pool)**:
  Q1 old 7-slot `+1.48% / WR 49.12% / PF 1.750 / DD 0.81%` vs compact3
  `+4.34% / WR 49.12% / PF 1.557 / DD 3.26%`; Q4 old 7-slot
  `+0.70% / WR 43.48% / PF 1.514 / DD 0.58%` vs compact3
  `+1.66% / WR 43.48% / PF 1.354 / DD 2.65%`. Trade count, fills and win
  rate are unchanged between layouts; only sizing changed. Both quarters stay
  far inside the 15% max-DD law.
- **4H spacing sweep (8-strategy pool, 5% floor)**: Q1 1.0x gave the best
  return/WR (`+1.60% / 51.16%`) but DD was 1.06% vs 0.81% at 2.0x; Q4 ranked
  1.0x highest on return (`+0.77%`) with DD 0.73% vs 0.58% at 2.0x. 2.5x is
  identical to 2.0x in both quarters, so `ENTRY_MIN_SPACING_ATR=2.0` is kept
  as the low-DD knee.
- **Slot-usage reporting fix**: replay summaries now classify fills by the
  post-Governor leverage cap (`PhysicalSlot.entry_cap`) rather than the
  realized size ratio, so `X1..X5`, `LongX1/LongX2`, and `slot_usage` report
  the leverage the Governor actually awarded. `slot_usage` now keys by integer
  slot number.
- **Tests**: `test_safety_contract.py` asserts the three-slot book, equal
  1/3 budgets, 5x ceilings and budget sum of 1.0; full suite **201 passed**
  (`test_board_status.py` excluded as before).

## v14.10.173 — 4H-ATR smart grid + 5% SL/TP1 floor

- **Smart-grid entry spacing**: `ENTRY_MIN_SPACING_ATR=2.0` (env-overridable)
  and `ENTRY_SPACING_MODE=trend` by default. SHORT rungs must be at least
  2× completed **4H ATR** below the lowest open short; LONG rungs must be at
  least 2× 4H ATR above the highest open long. `classic` reverses the
  staircase, `both` keeps the absolute ±2× 4H ATR guard, and `0` disables
  spacing. The live replay now populates `macro_atr_4h` from the shared cache
  so offline results test the same reference as production.
- **Minimum stop room**: `ENTRY_MIN_SL_PCT=0.05` (5% of entry price) now
  applies to the exact ATR-override live/replay stop path as well as the fallback
  stop path, sub-market entries, and the TP-room check. TP1 is floored at 1R
  while this minimum is active, so probe/consolidation logic cannot shrink
  TP1 below the SL distance or below 5%. This gives the trade room to survive
  normal wicks until the trend matures.
- **Execution controls**: Parameters now exposes `SL/TP1 MIN %` and
  `GRID × 4H ATR`; values persist to `governor_config.json` and reload live.
- **Strategy selection**: restored `CARTER_SQZ`, `CVD_ACCEL_SNIPER`,
  `PROP_VWAS`, and `TAKER_DELTA_BURST`; `HILBERT_CREST` moves to shadow-only
  after negative results in both 3-month replay windows.
- **3-month 20-strategy A/B (5% SL/TP1 floor)**: 2× 4H ATR spacing was
  +1.94%, WR 52.94%, PF 1.963, DD 0.85% in Q1 vs +7.46%, WR 48.80%,
  PF 1.548, DD 6.71% with spacing off. Q4 was +1.52%, WR 47.90%, PF 1.898,
  DD 0.50% vs +9.36%, WR 52.74%, PF 2.043, DD 5.31% off. The grid is a
  risk-control default; the `GRID × 4H ATR` parameter can be relaxed when
  higher trade frequency is preferred.

## v14.10.172 — decision trace + metrics, fee-honest sim, exit ladder, entry spacing

- **Decision trace** (`trace()` / `trace_metrics()` in `for_improvement/slot_engine.py`):
  every gate/exit decision writes one JSON line to `$V14_TRACE_LOG`
  (default `$LOG_DIR/decision_trace.jsonl`, `V14_TRACE=0` disables). Events:
  `entry`, `fee_gate_reject`, `entry_spacing_reject`, `tp1_hit`,
  `tp1_full_clean`, `post_tp1_lock`, `tp2_hit`, `stop_loss`, `time_stop`.
  Each replay writes `sim/results/decision_trace_<run_id>.jsonl` and embeds
  `trace_metrics` + `trace_log` in the summary; `python3 sim/trace_report.py`
  prints counts, per-strategy breakdown and field means.
- **Fee-honest sim** (`simulator.py`): market entries now pay the taker fee
  (limit/post-only still pay maker). The previous replay charged maker on every
  entry regardless of order type. True fee-honest baseline (legacy exits):
  **+17.54%, PF 1.351, DD 16.31%, fees $1,870** (was +25.59% maker-entry).
- **Fee-fighting exit ladder**: `TP1_1TO1` (TP1 = 1.0R), on TP1 the stop goes to
  BE, a delay (`POST_TP1_BE_LOCK_DELAY_MIN=30`) runs while a tightening trail
  (0.8R->0.25R) follows price above entry, then the stop locks the TP1 price
  and the runner continues to TP2. `TIME_STOP_MULT` (env, default 1.0) lets the
  1:1 TP1 reach; probe mult=4 -> payoff 1.63 vs 0.88.
- **Entry spacing**: `ENTRY_MIN_SPACING_ATR=5.0` (0.5x the 10xATR stop) rejects
  a same-side entry within k*ATR of an open entry; probe 0/2/5/10 ->
  -1.76/-1.26/-0.81/-0.84%.
- Full-year ladder5 (honest + TP1 1:1 + spacing 5): **+5.76%, PF 1.401,
  DD 5.49%, 623 trades, fees $469** (vs honest baseline +17.54%, DD 16.31%):
  more efficient, far lower DD, but the 5-ATR spacing gate blocked 110,757
  entries (4.4x fewer trades) -> less absolute return.
- **Full-year ladder_nosp (honest + TP1 1:1 ladder, spacing 0)**: **+22.53%,
  PF 1.41, DD 14.53%, WR 53.1%, 2,812 trades, fees $1,860**. The exit ladder
  alone beats the honest baseline (+17.54%, PF 1.351, DD 16.31%) on every
  axis: +$488 gross on the same fee base. Best measured book so far. The
  spacing gate is a DD/return trade-off (5 ATR -> DD 5.5%, return 5.8%)
  not a free win.
- **2-hourly trade re-check** (`RECHECK_EVERY_MIN`, default **0 = off**):
  every N minutes an open slot asks whether the trade is still good and
  closes it (`RECHECK_EXIT`) when the gate no longer allows the side or the
  vote is opposed (and favorable_r <= `RECHECK_MIN_R`). Traced (`recheck`,
  `recheck_exit`). **Probes say it hurts**: re-check exits average ~-$1.5 and
  the 30k-bar window goes -0.81% -> -1.34% (vote) / -1.99% (gate) because the
  vote flips ~50% of the time and the trades recover. Shipped off by default;
  set `RECHECK_EVERY_MIN=120` to enable.
- **4H flip guard (profit protector)** (`FLIP_GUARD_EVERY_MIN`, default **0 = off**):
  every N minutes, for an open slot in profit (`fav >= FLIP_GUARD_MIN_R=0.5R`),
  close it (`FLIP_GUARD_EXIT`) if the 4H bearish bias broke
  (`h4_valid` False: 4H EMA20 back above EMA50 / slope positive) or the vote
  flipped against the side. Traced (`flip_guard_ok`, `flip_guard_exit`).
  **Tested full-year: rejected.** flipguard120 = +7.15%, PF 1.244, DD 15.46%
  vs ladder_nosp +22.53%, PF 1.41, DD 14.53% — closing winners early kills
  the runner that carries the book. Shipped off by default;
  set `FLIP_GUARD_EVERY_MIN=120` only if you want profit-protection over
  runner upside.
- `TP1_R_OVERRIDE` (env, >0) for TP1-distance sweeps (0.5R probe was worse:
  -4.03% vs -0.81%). `post_tp1_lock` trace now fires once (`tp1_locked`).
- AGENTS.md: added the "Decision trace / metrics (non-negotiable)" rule and
  a Monitoring pointer to `sim/trace_report.py`.
- `VERSION` -> v14.10.172; updater FILES + MANIFEST refreshed (82 verify).

## v14.10.171 — honest live fee model + fee-aware entry gate + grid study

- **Honest live fees**: the live order path (Swing + sub-market entry/TP1/
  close) submits `market` orders, so entry is a taker fill. `live/slot_engine.py`
  now charges `TAKER_FEE_PCT` on entry (`ENGINE.MAKER_FEE_PCT = TAKER_FEE_PCT`)
  unless `LIVE_MAKER_ENTRY=true`. The base engine's maker-entry assumption
  understated every PnL/CAPITAL/BROKER number.
- **Fee-aware entry gate** (`for_improvement/slot_engine.py`): new
  `FEE_STOP_GATE_FRAC` (default 0.10, env-overridable, 0 disables). Rejects an
  entry when `(MAKER+TAKER) / stop_distance_pct` exceeds the threshold, i.e.
  when round-trip fees are >10% of 1R. Cheap anti-churn fix.
- Full-year 9-strategy honest-fee replay (`honest_takerentry`): **+26.51%**,
  PF 1.394, DD 12.64%, 2,730 trades, fees $1,332 — beats the old maker-entry
  baseline (+25.59%, PF 1.371, DD 13.59%) because the gate removes fee-heavy
  tight-stop trades. Baseline `offline_summary_live9_10x.json` is superseded.
- **Grid study** (`sim/grid_study.py`, `sim/priority_grid.py`,
  `docs/GRID_STUDY.md`): an infinite grid on SOL's −48% year is a **snowball**
  and is not profitable at any depth/fee/gap tested. Naive long-infinite grid
  +6,697 realized but 48 lots open → −1.75%, 65% DD. Priority ATR-adaptive grid
  (75/25 short/long, one-sided, fixed size, ATR gap + per-rung TP, wide SL,
  liquidation-safe SL clamp, margin maintenance): −1.5% to −22% depending on
  depth; 0 exchange liquidations. Short-only grid is the only positive one
  (+4.1%, 0.9% DD). Do not ship a grid as the primary book.
- `VERSION` → v14.10.171; `live/updater.py` FILES + `live/MANIFEST.sha256`
  refreshed for `live/slot_engine.py`, `for_improvement/slot_engine.py`, and
  `VERSION`.

## v14.10.170 — 10x ATR short stop + Governor conviction ladder + selection fix

- Full-year 9-strategy replay (`SOL_USDT`, $10k, Governor): widening the short
  stop from 8x to **10x ATR** improves every axis — return **+22.39% -> +25.59%**,
  PF **1.327 -> 1.371**, max DD **15.48% -> 13.59%**, trades 2,908 -> 2,727,
  fees $1,449 -> $1,353. `BETA_SL_ATR_MULT` default is now 10x (env-overridable).
- A 1h re-entry cooldown was tested and **rejected**: +8.75%, PF 1.20, DD 22.16%.
  The 15m cooldown stays.
- Fixed a production/config defect: `live/strategy_pool/selection.json` and
  `strategy_pool/selection.json` enabled only 7 strategies. `FT_STOCH` and
  `HILBERT_CREST` (the two validated additions, +$1,139 gross combined) were
  silently dropped in production. Both selections now list the 9-strategy set
  the replay actually validates.
- Fixed `slot_engine_offline_testing.py` summary metadata: it hard-coded
  `engine=beta/slot_engine.py` even under `--engine live`; it now reports the
  engine path it actually loaded.
- Governor conviction ladder: L6-L10 added (12/20/30/40/50 trades with rising
  WR floors). Above 5x a cell must clear the FULL L5 indicator set *and* the
  higher evidence bar. Inert unless `GOVERNOR_MAX_LEVEL` is raised (default 5).
  Phase caps and the conviction slot ceiling follow the same env.
- New focused test `tests/test_governor_conviction.py`; full suite 190 passed.

## v14.10.169 — trade_data management CLI

- Added `scripts/manage_trade_data.py`: `stats` (rows/dupes/modes/schema),
  `dedupe` (mode|strategy|entry_ts|slot_no), `prune-low` (drop low-|R| shadow
  noise, live rows protected) and `compact` (canonical order + atomic rewrite
  with `.bak`). Never touches live dispatch.
- Audit: `beta/trade_data.csv` 9,746 rows / 12 dupes (9,186 shadow, 560 live);
  `live/trade_data.csv` 9,722 / 0 dupes; legacy root `trade_data.csv` 188 rows
  / 59 dupes / 24-col schema -> use `compact` then `dedupe` when migrating.
- Focused test added. Engine cap/eviction (MAX_TRADE_DATA_ROWS) unchanged.

## v14.10.168 — rebuild: SR shadow trainers, filtered live, shared Governor

- Moved all 15 SR plugins + helpers to `live/shadow_strategies/`. The engine
  discovers both folders; SR profiles exist for signals but never dispatch.
- `live/strategies/` now holds only the filtered live picks (6 pool) plus the
  alt plugin. Selection: `enabled` = filtered picks, `shadow_only` = 15 SR.
- Shadow closes no longer write Governor cells. The Governor is strictly shared
  by `SIDE|ENTRY_TYPE`; live strategies train it from their own live closes,
  SR shadow only seeds the universal priors. This is the overfitting guard.
- Main Governor now loads the universal SR priors
  (`sub_market_priors.json`) instead of only the legacy embedded set.
- Added `live/universal_training.py` + `scripts/build_universal_sr_scenario.py`
  to pool multiple SR journals into one scenario (171k shadow rows, shared
  entry-type behaviour only).
- Added `training_agent` and documented the training/live split in AGENTS.md.
- Full suite: 200 passed.

## v14.10.167 — promote top old-pool strategies (v14.19/live/pool)

- Audited the 25 old strategies in `v14.19/live/pool/strategies`; they are
  byte-identical to `pool/strategies`, and 12 already hold eligible full-year
  isolated metrics (WR >= 60%, PF >= 1.30, DD <= 15%, > 0 return).
- Installed the top 6 by risk-adjusted return (return / max DD) into
  `live/strategies` and enabled them in `live/strategy_pool/selection.json`:
  `PROP_VWAS` +26.66% (PF 2.61, DD 4.07), `OBI_ROUND_1` +18.15% (PF 1.78,
  DD 5.42), `TREND_KST` +23.15% (PF 2.02, DD 7.12), `CVD_ACCEL_SNIPER` +10.96%
  (PF 1.96, DD 4.55), `MOM_PPO` +20.38% (PF 1.61, DD 10.05), `CARTER_SQZ`
  +12.75% (PF 1.73, DD 8.12).
- Live book is now 8 strategies: those six plus `SR_BOLL_4H` / `SR_SWING_4H`
  (short-only). All load and validate (`validate_selection=True`).
- Registered the six plugin files in `live/updater.py` FILES so deploys fetch
  them, refreshed MANIFEST/hashes.
- Note: these pool strategies are lower-TF (1m/5m/15m) specialists; their full
  year WR/PF justifies the frame. Full suite: 200 passed.

## v14.10.166 — promote SR_BOLL_4H (best SR) into the live set

- Ran isolated full-year short replays for every SR candidate on the same SOL
  1m CSV (2025-11-26 -> 2026-11-24):
  `SR_BOLL_4H` +$8.22 (+3.73%, 420 trades, WR 47.1%, PF 1.25, DD 1.88%)
  beat `SR_SWING_4H` (+$5.65, +2.57%, PF 1.17, DD 2.88%).
  `SR_EMA_4H` +0.12%; `SR_BOLL_1H` -4.20%; `SR_VWAP_1H` -0.22%;
  `SR_DONCHIAN_1H` -1.23%.
- Added `SR_BOLL_4H` to `live/strategy_pool/selection.json` (now BOLL_4H +
  SWING_4H, both 4h shorts) and to the new-strategy seed
  `strategy_pool/selection.json`.
- `SR_BOLL_4H` long side is -$7.48 over the year, confirming the short-only
  default (`SR_LONG_SIDE_ENABLED=false`).
- Timing diagnosis: 93/137 `SR_SWING_4H` stop-outs never reached +0.5R
  (median MFE 0.34R) while winners had MAE 0.18R — entries are directionally
  fine but need a follow-through confirmation, not a lower timeframe.
- Higher TF is the right call: 4h shorts are positive; 1h BOLL loses -4.2% and
  lower frames bleed fees. Full suite: 200 passed.

## v14.10.165 — short-bear priority + 100% target feasibility

- Full-year isolated replay of the only live strategy `SR_SWING_4H` (rule-free
  shadow book): short 322 trades +$5.65 (+2.57%, WR 41.9%, PF 1.17, DD 2.9%);
  long 292 trades -$3.77; all +$1.88. SOL itself fell 48% over the year.
- Added `SR_LONG_SIDE_ENABLED` (default false): SR long setups are logged and
  skipped, matching the bot's short/bear doctrine and removing the long drag.
  Set `SR_LONG_SIDE_ENABLED=true` to re-enable. Engine long overlay untouched.
- Verified `SR_VWAP_1H` and `SR_DONCHIAN_1H` full-year shorts are negative
  (-0.48, -2.71) despite positive mid-window scans, so they stay disabled.
- Documented the 100%/yr math in `docs/PROFIT_TARGET_100.md`: ~38.9x scaling
  implies ~113% DD, so 100% is unreachable without ruin-level risk. Realistic
  band at 5x conviction is ~12-18%/yr with a 15-20% DD budget.
- Focused SR-long tests: 3 passed. Full suite: 200 passed.

## v14.10.164 — remove legacy Python orchestrator package

- Deleted `agents/` (`python3 -m agents`, `agents.monitor`, OpenRouter coder,
  vendored tool backends) now that all orchestration/coding runs through
  Codex-native subagents in `.codex/agents/*.toml`.
- Removed the three agent tests that imported the deleted package
  (`test_agents.py`, `test_experiment_agent.py`, `test_llm_code_agent.py`).
- Updated `AGENTS.md` orchestration section: no resident Python loop,
  `v14orchestrator`/`v14monitor` retired; main Codex session is the orchestrator.
- Updater manifest did not track `agents/`, so no deploy coupling.
- Full suite: 197 passed (31 removed agent tests).

## v14.10.163 — evidence-based strategy ledger + probe-proof study

- Added `strategy_ledger()` to `agents/strategy_agent.py`: aggregates realised
  per-strategy net PnL, fees, win rate, losing trades and max drawdown from
  `beta/trade_data.csv`, pinned to a specific `run_id` (newest by default) and
  sorted worst-first so cuts/promotions are evidence-driven.
- Strategy + Planner studies now ignore ad-hoc `offline_summary_codex_*.json`
  probes; the study pins the summary run_id and reports `ledger_strategies`.
- Investigated the proposal to cut `SR_SWING_4H` on a claimed full-year -$6.87.
  That figure does not reproduce: the ledger shows it net-positive in every
  loop (+1.43, +0.67, +0.89, +2.78) and the newest run at +2.78 / 24 trades /
  PF 1.42 / DD 0.70. Decision: KEEP `SR_SWING_4H`; reject the unsupported cut.
- Focused agent tests: 10 passed. Full suite: 228 passed.

## v14.10.162 — Codex-native subagent roster + guide

- Mirrored every Python orchestrator agent as a project-scoped Codex subagent
  in `.codex/agents/`: test, fix, telegram, main/sub market, copy, client,
  implement, optimize, strategy, experiment, planner, deploy, openrouter,
  orchestrator planning, monitor, plus the read-only reviewer.
- Added `.codex/config.toml` (`max_threads=4`, `max_depth=1`) so the main
  session remains the sole orchestrator.
- Documented the TOML subagent guide, roster, disjoint-write-set rule, and
  explicit spawn/inspect workflow in AGENTS.md.
- Full suite: 223 passed.

## v14.10.161 — remove all net-losing SR strategies

- Removed the remaining live strategies with negative net PnL and material
  drawdown: `SR_EMA_15M` (-5.10, DD 7.05), `SR_ORDERBLOCK_4H` (-1.29),
  `SR_VWAP_1H` (-0.46), measured on the completed SR `loop04` ledger.
- Live SR selection now contains only `SR_SWING_4H` (+2.78, DD 0.70).
- This is deliberately aggressive churn reduction; promote replacements only
  after an isolated full-year replay clears the eligibility law.
- Full suite: 223 passed. Not deployed.

## v14.10.160 — disable SR_PIVOT_15M (worst SR contributor)

- Reviewed the completed SR `loop04_1796970732` trade ledger. Inside the live
  SR selection, `SR_PIVOT_15M` was the biggest loser: -13.08 USDT across 1,724
  trades and 14.13 in fees; only `SR_SWING_4H` was positive (+2.78).
- Removed `SR_PIVOT_15M` from `live/strategy_pool/selection.json` to cut the
  dominant churn/fee drag. This is the first isolated cut, not a full re-test.
- Reverted the unrelated LLM edit to the non-live plugin `CYCLE_DPO` pool.
- Full suite: 223 passed. Codex-owned change; not deployed.

## v14.10.159 — token-wise coding jobs

- Gated the LLM job: it runs only for an operator task, failing tests, or a
  planner action; otherwise it logs `LLM job skipped` and costs nothing.
- Jobs are action-first and capped at two inspection steps before one minimal
  edit + verification; `FINAL: no change` is the explicit escape.
- Added gate/job regression tests; full suite green.

## v14.10.158 — coding loop survives empty tool output

- Fixed an IndexError in the OpenRouter tool loop when a tool returned an empty
  string (`git diff` on a clean tree); logs `(no output)` instead.
- Added regression test; restarted the resident coding loop.

## v14.10.157 — active model on monitor

- HTML monitor and `/api/status` now show `llm_enabled` and `active_model`
  (e.g. `@preset/free-to-paid`), parsed from the orchestrator banner/session log.
- Monitor restarted; full suite green.

## v14.10.156 — shared toolbox for all agents

- Added `ToolBox` (`context["toolbox"]`) so every orchestrator agent can call
  the same guarded repo tools.
- The LLM coding job now fires on cycle 1, then every `--llm-every N` cycles.
- Added toolbox coverage; full suite 220 passed.

## v14.10.155 — vendored agent tool backend

- Copied `agent_tools.py` and `advanced_tools.py` into `agents/`; the coding
  agent now imports the local backend first and no longer depends on the
  colibri install path. `V14_AGENT_TOOLS_DIR` remains an optional fallback.
- Vendored backend defaults its workspace to this repository.
- Added runtime shims to `.gitignore`; full suite still green (219 passed).

## v14.10.154 — full coding-tool backend for OpenRouterAgent

- Imported the colibri `agent_tools` backend when available (env
  `V14_AGENT_TOOLS_DIR`), pinned to the repo root.
- Added atomic patch/line-edit, grep/find, AST check, project checks, pytest, and
  guarded shell tools; `execute_terminal` never auto-confirms destructive
  commands and secret-target commands are rejected.
- Kept repo backups and rollback-on-failed-verification for all edit tools.
- Analysis-only FINAL jobs now report success with no changes instead of a
  failure. Added colibri integration tests; full suite green.

## v14.10.153 — OpenRouter coding agent wired into the orchestrator

- Added `OpenRouterAgent` to the orchestrator with repo-scoped tools
  (`list_files`, `read_file`, `search_text`, `replace_in_file`, `write_file`,
  `compile_files`, `run_tests`, `git_diff_stat`, `git_diff`, `git_status`).
- Operator controls: `--llm-code`, `--llm-model`, `--llm-max-steps`,
  `--llm-task`, `--llm-every`; default is off and free.
- Default model preset is `@preset/free-to-paid` (verified live). Secret paths
  are denied; changes are backed up and rolled back on failed verification.
- Added `tests/test_llm_code_agent.py`; full suite green.

## v14.10.152 — subagent orchestration doctrine

- Documented the main-orchestrator + built-in-subagent workflow in AGENTS.md:
  disjoint write sets, direct edits, focused tests, full-suite review, manifest
  refresh, commit/push rules, and resident `v14orchestrator` restart.
- Documented the unbounded target loop, `--experiments` opt-in, and HTML monitor.
- Updater manifest hashes refreshed.

## v14.10.151 — ExperimentAgent + fee-inclusive profitability

- Added ExperimentAgent (built by coding subagent): opt-in controlled offline
  replays per selected strategy with timeout, summary parsing, fee-inclusive PF,
  recommendations, and `sim/results/experiment_latest.json`. Enable with
  `python3 -m agents --experiments` (off by default; real replays are ~7-8 min).
- StrategyAgent now exposes both the reported PF and a fee-inclusive metric
  (`net_pnl = gross_pnl - fees_paid`) without overwriting the reported number.
- PlannerAgent records the fee-inclusive metric and blocks the target when fees
  erase gross profit, adding a fee-drag action to the plan.
- Added focused mocked tests (`tests/test_experiment_agent.py` + agent tests).
- Main orchestrator integrated coding-subagent patches; suite 207 passed.
- Updater manifest hashes refreshed.

## v14.10.150 — HTML orchestrator monitor

- Added `python3 -m agents.monitor --host 0.0.0.0 --port 8787`: zero-dependency
  dark HTML dashboard with 5s auto-refresh. Shows live orchestrator state,
  cycle, current step, annual return vs the 100% target, PnL estimate,
  backtest metrics, planner actions, positive governor cells, strategy
  concentration, and the last 60 orchestrator log lines.
- JSON snapshot at `/api/status`; read-only, no trading controls.
- Resident tmux session `v14monitor` served on port 8787.
- Updater manifest hashes refreshed.

## v14.10.149 — CopyAgent + ClientAgent (TG human copier flow)

- Added CopyAgent: audits the client copier mirror path — rental/billing gate,
  flat-account preflight, margin-ratio reuse, side mapping, idempotent duplicate
  orders, protective-order verification, ledger updates, and main-market-only
  mirror scope. Runs copier trading/exit/wallet tests.
- Added ClientAgent: acts like a human client through the real Telegram router —
  /start, admin approval, /menu, rent-without-setup, wallet, Top up prompt,
  help, and admin broadcast. Uses an isolated temp wallet/vault.
- Orchestrator order: Suite → Telegram → MainMarket → SubMarket → Copy →
  Client → Implement → Optimize → Strategy → Planner; deploy gates include both.
- Updater manifest hashes refreshed.

## v14.10.148 — MainMarketAgent + SubMarketAgent

- Added MainMarketAgent: audits the trained main market, main/auto selector,
  active-market serialization, main bearish priority, and strategy selection.
- Added SubMarketAgent: audits slots 11-15 SHORT-only restore/entries, swing
  16-20 dual-side, training gate, auto/custom selector, and active SUB display;
  runs `tests/test_sub_market_sleeves.py` and summarises SUB debug-tail counts.
- Orchestrator order is now Suite → Telegram → MainMarket → SubMarket →
  Implement → Optimize → Strategy → Planner; deploy requires both market gates.
- Updater manifest hashes refreshed.

## v14.10.147 — PlannerAgent + 100% annual target loop

- Added PlannerAgent: compounds the latest backtest to an annual return/PnL
  estimate, compares it to the operator target (default 100% annual PnL), and
  writes `sim/results/planner_plan_latest.json`.
- Orchestrator no longer stops when tests are green. It now keeps cycling
  Telegram → Implement → Optimize → Strategy → Planner until the target is met
  (`--max-cycles 0` = unbounded; `--max-cycles N` bounds it).
- Paper-mode profit pruning: active strategy selection cut to the five
  net-positive 91-day names (`SR_EMA_15M`, `SR_SWING_4H`, `SR_ORDERBLOCK_4H`,
  `SR_PIVOT_15M`, `SR_VWAP_1H`) to cut fee drag. Full-year isolated validation
  is still required before this becomes a live-risk claim.
- Added `tests/test_agents.py` for the Planner target semantics.
- Updater manifest hashes refreshed.

## v14.10.146 — multi-agent orchestrator + TG hardening

- Added job-named agents (`agents/`): TestAgent, FixAgent, ImplementAgent,
  OptimizeAgent, StrategyAgent, TelegramAgent, DeployAgent, Orchestrator.
  `python3 -m agents` loops Test -> Fix until green, then audits TG/features,
  studies strategy profitability, and optionally deploys.
- StrategyAgent reads the newest offline summaries + governor priors, applies
  the active-pool eligibility law, and writes `sim/results/strategy_study_latest.json`
  with concentration and profitability advice.
- SUB scalper slots 11-15 are SHORT-only again; swing sleeves 16-20 keep the
  dual-side book via `allow_long=True`.
- Strong bearish main market now releases SUB sleeves (`MAIN_BEARISH_PRIORITY`)
  and pauses new SUB entries.
- Restored conservative SUB defaults: `max_atr_pct=2.5`, `max_chase_atr=1.8`.
- Telegram bot: honest broadcast delivery counts, inline "Top up (TRX)" button
  with a `/deposit HASH` prompt. Tron hash verification unchanged and covered
  by `tests/test_tron_payments.py`.
- Updater manifest hashes refreshed.

## v14.10.144 — swing sleeve pool (slots 16-20, HTF close-of-candle)

- Add swing sleeve engine alongside sub-market scalper: 5 dedicated swing
  slots (16-20), separate budget (30% free margin default), ATR-multiplied
  stops (2x SL / 4x TP), LONG leverage capped at 2x.
- Swing entries evaluate SR strategies on HTF close-of-candle (1h default),
  not 1m timing, so swing trades ride HTF trends instead of scalping noise.
- Swing exits: max hold (48h default), SL/TP hits, HTF trend fade (3 scans).
- Swing auto-pick shares the same candidate pools as sub-market auto-pick,
  de-correlated vs main market bias.
- Config: swing_enabled, swing_tf (1h/4h/15m), swing_hold_hours,
  swing_sl_atr_mult, swing_tp_atr_mult, swing_risk_pct, swing_min_score,
  swing_budget_pct, swing_slot_margin_pct, swing_leverage,
  swing_long_max_leverage, swing_pool_limit, swing_max_sl_pct,
  swing_max_slippage_pct.

## v14.10.145 — ALT_REJECT_SHORT entry filter tighten (opt)

- RSI cap 56 -> 50 (must be clearly below mid-band)
- Volume mult 1.5x -> 2.0x (stronger selling-pressure confirmation)
- BB proximity 0.995 -> 0.990 (tighter resistance zone)
- Added close < ema50 and close < ema20 (rejection confirmed below resistance)
- Added ADX > 25 filter (only short into real downtrend momentum)
- Isolated SOL full-year backtest re-run pending; targets WR >= 60%, PF >= 1.30

## v14.10.143 — funnel rule tuned to 3/4 with ranked core flags

- Importance ranking: candle trigger > 5m-trend veto > volume confirm > sweep
  bonus. Core flags `candle,volume,trend` are mandatory; sweep is optional and
  only completes 4/4.
- `sub_market_funnel_min_score` default now `3` (env
  `SUB_MARKET_FUNNEL_MIN_SCORE`), `sub_market_funnel_core_flags` default
  `candle,volume,trend` (env `SUB_MARKET_FUNNEL_CORE`).
- Freshness now means prior closed bar below the chosen threshold.
- `SUB_FUNNEL_OK` and `SUB_SIGNAL` logs expose flag sets and final leverage.

## v14.10.142 — run market setup before trading (fix dead ready gate)

- `_open_sub_market_slot` checked `trade_setup_ready`, but nothing ever set it,
  so every live sub-market entry aborted with "Trading setup is not ready."
  Removed the dead gate.
- Market setup (Hedge Mode, isolated margin, requested leverage) now runs
  before the entry and marks the engine ready; `SUB_SETUP ok` /
  `SUB_SETUP_FAIL` are logged with market, side and leverage.

## v14.10.141 — cap LONG sub-market leverage

- New `sub_market_long_max_leverage` (env `SUB_MARKET_LONG_MAX_LEVERAGE`,
  default `2x`). LONG sub sleeves are clamped to it at order time; SHORT
  sleeves keep the normal `leverage` / governor cap. LONG margin budgeting
  uses the clamped leverage.
- TUI adds `SUB LONG MAX LEV`; it must be 1-20 and cannot exceed `SUB LEVERAGE`.

## v14.10.140 — dual-side score gate (BULL picks can reach candidates)

- The entry loop required bearish `score >= min_score`, which silently
  blocked every auto-picked BULL market (~30 bearish ≈ 70 bullish). It now
  requires conviction in either direction: `max(score, 100-score) >= min_score`.
- Removed the side-blind bear-exhaustion pre-filter from the entry loop;
  exhaustion remains side-aware inside `candidate_for` (shorts only).

## v14.10.139 — clarify sub-market logs (audit)

- `FUNNEL_FAIL` now shows `min=` and `fresh=`, and says "4/4 but prior bar was
  also 4/4" instead of the misleading "4/4 incomplete".
- Volume checks split `SUB_VOLUME_LOW` from `SUB_VOLUME_MISSING` and validate
  the actual picked markets after auto-pick.
- `SUB_AUTOPICK_EMPTY` explains a silent no-pick cycle.
- TUI sub-market heading now reads LONG/SHORT.

## v14.10.138 — fix ATR shape crash that emptied every sub-market scan

- The 1h ATR block mixed `(N,)` high/low arrays with `(N-1,)` prior closes,
  raising `ValueError: operands could not be broadcast...` for every symbol.
  Every sub-market scan returned empty, so auto-pick and entries never ran.
- Use the standard true-range alignment (`high[1:] - low[1:]` vs. prior close)
  so scanning, phase confirmation and auto-pick execute normally again.

## v14.10.137 — sub-market scan telemetry

- Log `SUB_SCAN attempted/ok/errors` to `sub_debug.log` every cycle so an
  empty scan is immediately visible, and capture the first per-symbol errors.
- Log swallowed sniper-loop exceptions with a full traceback instead of hiding
  them behind the CRITICAL dashboard logger.

## v14.10.136 — phase-change confirmation (2/3 or 4/6 bars)

- A market's phase now changes only when the new label appears in at least 2 of
  the last 3 closed 1h bars, or 4 of the last 6. Until confirmed, the previous
  accepted phase is held, normalizing the signal and suppressing one-bar noise.
- Confirmed phase/bias are attached to every scan row and reused by auto-pick,
  entry gates, held-position fades and reporting via `_effective_phase`.
- New config keys: `sub_market_phase_confirm_enabled` (default on),
  `sub_market_phase_confirm_bars=3`, `sub_market_phase_confirm_min=2`,
  `sub_market_phase_confirm_long_bars=6`, `sub_market_phase_confirm_long_min=4`.

## v14.10.135 — final manifest consistency

- Recompute the embedded manifest after the v14.10.134 changelog so every
  `FILES` hash (including `live/version.md`) matches the tree exactly.

## v14.10.134 — refresh updater release manifest

- Recompute every embedded `FILES` SHA-256 from the current tree so `start.py`
  stops reporting local release drift and the updater no longer exits 1.
- `live/strategy_pool/sub_market_config.json` stays operator-preserved and is
  not fetched by the updater.

## v14.10.133 — auto-pick prioritizes the opposite main-market phase

- Auto-pick now scores candidates by the *phase* of the main market instead of
  coarse bias: BEAR <-> BULL is the strongest opposition (WEAK BEAR / NEUTRAL
  rank between), so each type prefers the market most against the main trend.
- Ties break on trend strength (distance of the score from neutral), then the
  picked phase is logged in `SUB_AUTOPICK` for monitoring.

## v14.10.132 — custom sub-market pick + safe availability fallback

- `sub_markets_mode=custom` is now authoritative: the operator's explicit
  market list is used instead of being overridden by auto-pick.
- Custom markets are validated against the exchange's active USDT swap map and
  the fresh scan. Unavailable/delisted markets are disabled for the cycle (and
  logged) so the bot cannot error on a stale symbol; the remaining selected
  markets keep trading.
- If every custom market is unavailable, the engine falls back to auto-pick
  (when pools exist) or safely idles entries while still managing open sleeves.
- Add the missing `market_options` IPC handler so the TUI market/custom pickers
  get the live symbol list, and validate custom entries on save.
- Built full per-type candidate pools (metals 4, company 21, altcoins/memecoins
  37; scan capped to 10 each) and synced them into the engine defaults.
  `sub_market_config.json` is preserved (gitignored), not fetched by the updater.

## v14.10.118 — sub-market execution guards

- Spread guard before live SUB entries: fetch the top of book and fail closed
  when the spread exceeds `sub_market_max_spread_pct` (default 0.5%).
- Fill-slippage abort: if the market fill deviates from the scan reference by
  more than `sub_market_max_slippage_pct` (default 1.0%), the position is
  closed immediately instead of being carried.
- Exchange-side take-profit: place a reduce-only limit TP after the stop is
  armed, so TP can fill even if the 60s poller misses the print. The polled
  exit remains as a fallback.
- Cancel the resting TP order on every close (including already-flat stops) so
  no reduce-only order is left behind.

## v14.10.117 — refresh updater release manifest

- Regenerate the embedded `FILES` SHA-256 manifest to the current tree and
  include `live/strategies/alt_rejection_short.py`, so `live/start.py` no
  longer sees false drift and stops retrying a stale `.108` patch.
- Bumped the updater `VERSION` to match the release, letting the resident
  launcher hot-swap to `.117` cleanly.

## v14.10.116 — sub-market hold-while-bearish lifecycle

- A SUB sleeve now holds while its market is `BEAR` or `WEAK BEAR`. If the
  scan phase fades to `NEUTRAL`/`BULL` for `sub_market_phase_exit_grace_scans`
  (default 2) consecutive scans, the sleeve closes (`PHASE_FADED_*`) and the
  slot is freed so the sniper rescans for a fresh bearish market.
- `sub_market_hold_phase="bearish"` (default) enables this; `"any"` restores
  hold-until-SL/TP behavior.
- Optional `sub_market_max_hold_min` (default 0 = off) caps how long a sleeve
  may pin a slot; the exchange stop still governs live risk.
- Entry policy remains `confirm_flex`: phase is context (only strong BULL
  vetoes) and the strategy + fresh 4/4 funnel is the actual confirmation.

## v14.10.115 — paper-test ALT_REJECT_SHORT in the live pool

- Promoted `testing_strategies/alt_rejection_short.py` to `live/strategies/`
  and enabled it for a Vultr dry-run test.
- The engine caps the pool at 15, so `SR_VWAP_4H` is swapped out for the test;
  restore it before the final pool decision.
- Verified live: the plugin loads (15 plugins checked), evaluates each story
  candidate, and fired on AMD/USDT intraday (`trigger=True`, prox 77.2). The
  setup was transient, so the sniper correctly skipped it on the next close.
- Raised `strategy_checks` to 40 for the test so all ~35 passing candidates are
  evaluated; no rate-limit errors observed.

## v14.10.114 — sub-market phase/confirmation sync + alt rejection research

- Sub-market phase is now context, not a second trigger. New
  `sub_market_phase_mode` (default `confirm_flex`) only vetoes a strong `BULL`
  phase; `BEAR`, `WEAK BEAR` and `NEUTRAL` proceed to the strategy + fresh 4/4
  funnel check. `strict` restores the old BEARISH-only gate.
- This resolves the conflict where a peak/lower-high rejection short was
  blocked until the phase was already bearish, by which time the entry was
  gone.
- Research: `ALT_REJECT_SHORT` (15m lower-high rejection into falling EMA20 in
  a downtrend, SHORT only). Full-year SOL test: short book `+9.61%`, WR
  `51.4%`, PF `5.06`, 65 trades. Net-positive but below the pool's WR>=60% /
  DD<=15% eligibility, so it is NOT promoted to `live/strategies/` yet.
- Documented the offline-harness workarounds (`MARKET_DATA_STALE_SECS`,
  `VOLUME_LEVEL*_MIN_RVOL=0`, `ENTRY_GATE_ENABLED=false`) that otherwise make
  the base replay silently block every short.

## v14.10.113 — sub-market strategy-coverage diagnostics

- Log per-plugin nearest candidate (trigger/desirability/proximity) when no
  strategy matches, so we can see how close each alt market is to a real setup
  instead of a bare "no strategy matched".
- Diagnosis: alt markets sit at high S/R proximity (82-95) but need a specific
  rejection candle on the strategy's timeframe to trigger; confirmed-signal
  coverage is selective by design, not broken.
- `[SUB SCAN]` shows score/exhaust/rsi/cooldown gate counts each cycle.

## v14.10.112 — fix stuck 'closing' sub slots killing the sniper

- Root cause: cap-trim called `sub_market_close_slot()` which set status
  `closing`, but nothing reset it to `empty`. `sub_market_slot_available()`
  only returns `empty` slots, so after a trim the sniper broke the candidate
  loop immediately -- zero candidates evaluated for hours (AMAT/AMD stuck in
  `closing` since 06:37).
- Manager now finalizes `closing` slots back to `empty` (paper immediately;
  live once the exchange no longer reports the position).
- Cap-trim clears paper sleeves right after closing so they return to the pool.
- Added `[SUB SCAN]` per-cycle diagnostics (pass_score/exhaust/rsi/cooldown)
  so silent skips are explainable.

## v14.10.111 — sub-market: confirmed strategy signals only, no fallback entries

- Removed `PEAK_REJECTION_PROBE` fallback entry. Sub-market SHORT sleeves open
  only when a strategy plugin confirms a SHORT trigger; no structure-only or
  probe entries.
- Removed fallback min score, size multiplier, and volume multiplier config.
- All sub entries logged as `strategy-confirmed` at full notional size.
## v14.10.110 — sub-market entry timing improvements

- Strategy-confirmed vs fallback entry types: strategy plugin signals open at
  full size; peak-rejection fallback entries open at reduced size (0.5x).
- Fallback min score raised to 75 (from 45 for strategy entries) — only strong
  bearish structure qualifies for fallback probes.
- Fallback volume confirmation: 1.5x average 1m volume required for fallback
  entries; 1.0x for strategy entries.
- `[SUB OPEN]` log now shows entry type and size multiplier for auditability.
## v14.10.109 — sub-market risk controls — RSI floor + cap enforcement

- live/slot_engine.py: add sub_market_rsi_floor (default 30) to block shorting
  oversold assets (AMD RSI 19.55, AMAT 25.27, ANT 24.06 would all be blocked).
- Enforce the 35% notional cap on existing sub sleeves by trimming worst-PnL
  positions when over cap, not just blocking new entries.
- Fix await on non-async sub_market_close_slot.
- Verified on Vultr (dry run): cap trimmed 5 slots/$25k to 3 slots/$15k;
  zero NameError/TypeError after restart; RSI floor active; sub sniper
  scanning 61 markets/60s stable.
## v14.10.108 — learn from paper trades as paper evidence

- Tag DRY-run trades as `mode=paper` instead of `live`, and route them to a separate paper journal.
- Governor rebuilds keep paper rows at evidence weight 1.0 (live remains 2.0); paper never gains live protection or weighting.
- Show `L/P/S` row counts on the board so live, paper, and shadow learning are auditable.
- SUB paper sleeves continue writing closed outcomes to that market's own Governor.

## v14.10.107 — report the true SOL prior window

- Record the actual SOL history span in `sub_market_priors.json` (364 days) and keep the 120-day coverage cap as a separate field.

## v14.10.106 — universal SOL S/R priors for SUB markets

- Generate a one-year causal SOL short backtest prior table keyed by `SIDE|ENTRY_TYPE`; price levels remain market-local, only S/R behavior transfers.
- Seed every new SUB Governor in layers: legacy pooled priors → SOL universal priors → SOL live cells. A market's own month-training evidence still wins once present.
- Show `SOL PRIORS <cells>/<trades>` on the board and add `scripts/build_sub_market_priors.py` to regenerate the table.

## v14.10.105 — train selected SUB markets even when sniping is off

- Keep training operator-selected custom SUB markets in the background even while AUTO-SNIPE is OFF, one market at a time.
- Restore queued training after restart so every selected market eventually receives its full one-month Governor evidence.

## v14.10.104 — full-month SUB training when 1m history is capped

- Gate rejects 1m candles older than 10,000 points. Fall back to paged 5m/15m/1h candles, reconstruct a causal 1m clock that resamples back to the source OHLCV, and splice the newest real 1m tail on top.
- Keep at least a 31-day training window on every exchange; insufficient history still blocks SUB entries instead of silently training on a partial window.
- Fix a zero-ATR division warning in the entry-timing mask.

## v14.10.103 — one-month SUB market paper training

- Require every SUB market to complete a causal 31-day paper backtest before the sniper may open a short sleeve.
- Train in the background from the market's own 1m candles with the enabled short strategies, ATR-widened SL/TP geometry, entry timing, and cooldown; write evidence only to that market's Governor.
- Selected custom markets start training immediately; AUTO mode trains bearish candidates one at a time.
- Add MONTH TRAIN / TRAIN GATE / TRAIN DAYS parameters and show TRAINED / TRAINING / MISSING status on the board.

## v14.10.102 — mandatory market preflight before SUB entries

- Run the full Gate account preflight before every live SUB entry: Hedge Mode, isolated margin, and the sleeve leverage.
- Default SUB leverage is now 5x; the Governor may still reduce the active sleeve cap based on evidence.
- Add a SUB LEVERAGE control to Sub-Market Parameters.
- Expose `ACCOUNT HEDGE · 5x · ISOLATED · READY/DRY/BLOCKED` in the phase panel from the dashboard snapshot.

## v14.10.101 — shared SUB budget and quality-first sniper ranking

- Allocate the five SUB sleeves from one shared margin budget (`SUB BUDGET %`, default 60% of free margin) with a per-sleeve cap (`SUB SLOT MARGIN %`, default 20%) and deduct margin already used by open sleeves.
- Expose both controls in Sub-Market Parameters and show live SUB margin used versus budget in the market panel.
- Rank bearish candidates by actionable quality (phase, Supertrend, EMA, ADX) instead of raw oversold score; exhaustion-vetoed markets sort last and are skipped before expensive strategy evaluations.
- Record entry margin, budget percentage, and slot cap on each SUB sleeve for auditability.

## v14.10.100 — rolling SUB identifiers and bear-exhaustion lookout

- Assign every new sub-market sleeve a rolling trade identifier (`R0001`, `R0002`, ...) and restore the counter after restart; expose active/picked SUB slot, roll ID, market, and exhaustion state in the snapshot.
- Score bear exhaustion from deep-oversold RSI, EMA20 stretch, fading ADX, lower-wick rejection, 10-bar drop, and volume climax.
- Block new SUB short snipes at or above the exhaustion threshold, and exit an open SUB short when exhaustion is extreme and Supertrend has flipped bullish (`BEAR_EXHAUSTION`).
- Add BEAR EXHAUSTION and EXH SCORE controls to Sub-Market Parameters; show `EXH` score/reasons and `⚠` warnings in the market, sub-phase, and footer status.

## v14.10.99 — expanded strategy status and info modal

- Expand each Strategy Desk STATUS with phase, proximity, Governor level/filter/sample/WR/leverage, trigger age, reentry cooldown, live win/loss sample, time stop, and reduced-risk state.
- Add an `I` Strategy Info modal showing the full multi-line breakdown: signal head and gate reason, S/R/phase/TF/tier, Governor cell/source/filters/averages, performance, live stats, controls, timing, and last exit.
- Show `I info` in both Cell and Consolidated footers.

## v14.10.98 — readable compact signal state

- Widen the Cell Strategy Desk STATE column and shorten gate names (`DIR GATE`, `VOLUME`, `LOW DES`, `NO S/R`) so the current block reason is readable without opening the full view.
- Keep the eight-slot compact ledger within the 80-column budget by trimming redundant column width.

## v14.10.97 — mount the compact Strategy Desk table

- Fix the Cell view showing an empty Strategy Desk: the compact strategy table was created but never mounted into its panel.
- Keep the live signal STATUS rendering visible in the default short-terminal Cell layout.

## v14.10.96 — wire signal detail into the live snapshot

- Send each strategy's latest evaluated signal state (side, entry type, S/R level, gate reason, proximity, phase) through the dashboard snapshot so the Board displays real detail instead of placeholder `WAIT — —` rows.
- Merge the freshest `_strategy_signal_state` over the base snapshot, including blocked reasons such as DIRECTION GATE, VOLUME, and NO S/R.
- Add a regression test that verifies snapshot rows receive the live signal overlay.

## v14.10.95 — detailed strategy signal status

- Expand the Strategy Desk STATUS column with the live signal state: READY, BLOCK gate reason, WAIT with proximity, or OPEN with side and entry type.
- Include S/R level, signal phase context, position conviction, and Governor evidence (`Lx/Fy`, sample count, and win rate) in the same row.
- Summarize the compact Strategy Desk state as `RDY S/BO`, `OPEN S`, or the active block reason instead of a generic ARM/IDLE label.
- Add a SIGNAL line to the status panel showing ready count, top ready strategy, raw trigger count, and current phase.

## v14.10.94 — per-market SUB Governor and volatility guard

- Grade every new SUB signal with a market-local Governor ledger; seed it from SOL's embedded and live evidence, then switch to that market's own data after five local trades.
- Keep SUB learning isolated by market so one volatile pair cannot poison another pair or the trained main book.
- Size SUB leverage and position risk from the Governor verdict, with a 1x floor and no size boost before the minimum evidence sample.
- Add an ATR volatility ceiling and ATR-widened stop. Size shrinks automatically when the stop widens, and the configured reward:risk ratio is preserved.
- Add GOVERNOR SIZING, VOLATILITY GUARD, MAX 1m ATR %, and ATR STOP MULT controls to the Sub-Market Parameters panel; show `LEV Gx` on SUB ledger rows.

## v14.10.93 — confirm bounce-down timing on sub-market shorts

- Add a 1m/5m rollover gate before SUB entries: the last completed 1m candle must be bearish, below EMA9, and make a lower high/lower close or break the prior low; 5m must not still be bouncing or have rising RSI.
- Require BOUNCE shorts to show a 1m rejection wick (or prior-low break) and close in the lower half of the range, so entries happen after the bounce fails instead of on the way up.
- Block entries already extended more than 1.8 ATR below the bounce high, so the bot waits for the pullback instead of chasing the drop.
- Add ENTRY TIMING and BOUNCE REJECT toggles to the Sub-Market Parameters panel.

## v14.10.92 — show SUB trade details in the compact Cell view

- Add PAIR, TP2, LEV, and BE to the compact slot summary so SUB sleeves expose their traded pair and full exit/risk state without switching to Consolidated.
- Keep the compact table inside the 80-column width budget; the consolidated ledger remains the full-detail view.

## v14.10.91 — short-only strategy confirmation for sub-market snipes

- Keep the full strategy pool active for sub-markets, but require a fresh SHORT trigger before a sleeve opens. Long, neutral, and bearish-without-signal candidates are skipped.
- Gate auto-snipe candidates on a bearish phase (`BEAR` or `WEAK BEAR`) before fetching the multi-timeframe strategy frames, keeping API load bounded.
- Add PAIR, TP2, LEV, BE, strategy, and entry type to SUB ledger rows; backfill those fields for sleeves restored from older state.

## v14.10.90 — protect sub-market shorts and survive restarts

- Fix sub-market short SL/TP direction: the buy stop now sits above entry and the target below, so Gate accepts the protective order instead of rejecting it.
- Restore the module loggers used by the sub-market manager, which previously raised NameError while arming a stop or reporting a close failure.
- Repair long-style SL/TP levels restored from older state, persist the corrected geometry, and re-arm the exchange stop.
- Allow source-account setup to run with tracked sleeve positions and protective orders open, so a restart no longer halts main entries. Copier setup still requires a flat account.

## v14.10.89 — recover live setup without a restart

- Retry a failed Gate or copier account setup once a minute during reconciliation instead of latching until the process restarts.
- Clear the setup safety halt only after a retry passes, then clear stale "Trading blocked: required account setup" strategy rows from the board.
- Keep plain paper runs from attempting any live exchange setup.

## v14.10.88 — keep the SUB PHASE panel visible in the consolidated board

- Stop the MAIN and SUB phase panels from each claiming the full phase column height, which pushed SUB PHASE below the visible board.
- Keep both phase panels at a readable minimum height so the picked market, phase, score and indicators remain on screen.

## v14.10.87 — show all five SUB sleeves in the consolidated ledger

- Raise the consolidated slot ledger from 11 to 14 rows so all five MAIN and all five SUB sleeves are visible without clipping.
- Keep the right-side phase column aligned with the taller ledger.
- Operator-facing SUB sleeves remain SUB-01 through SUB-05.

## v14.10.86 — start sub-market sniping when the main market is only weak bearish

- Require a genuinely strong bearish setup before the main market blocks or closes sub-market sleeves. A score of 55 from a stale Supertrend/ADX no longer counts as main priority.
- Let AUTO-SNIPE open slots 11-15 while the main market is weak bearish, consolidating, or bullish; strong bearish main still wins and releases the sleeves.
- Add an EXIT PROBE toggle. When enabled, an all-probe main book may be released for a clearly stronger sub-market candidate.
- Show two phase panels: MAIN PHASE for the trained market and SUB PHASE for the picked/open sub-market, including score, RSI, Supertrend, ADX and 10-bar drop.
- Expose main/picked phase and score through the engine snapshot for the board.
- Rename the Strategy Desk NOTE column to STATUS and widen it so full gating messages are visible.

## v14.10.85 — stable consolidated view and 5+5 slot ledger

- Fix the Board exiting when switching to Consolidated: sub-market mode is now rendered as plain text instead of an invalid Rich color style.
- Show the complete book in the slot ledger: `MAIN-01..05` plus `SUB-11..15`, including open sub-market market, entry, SL/TP, PnL and age.
- Close sub-market rows through the exchange-safe reduce-only path; failed closes keep bookkeeping and re-arm the protective stop.

## v14.10.84 — compact footer fits active market

- Keep `MAIN <market> · SNIPE` visible within 80 columns by trimming nonessential compact-footer telemetry.

## v14.10.83 — active market in compact board footer

- Surface the active main market and sub-market snipe state in the always-visible compact Textual footer, matching the consolidated status line.

## v14.10.82 — safer Telegram rental gating and sub-market sleeves

- Require saved encrypted API credentials before the friendly bot rents, extends, or tops up a copier seat, matching the engine's rental rules.
- Route `/deposit TRANSACTION_HASH` to the friendly bot and keep duplicate-hash and unapproved-user protection.
- Keep copier mirroring pinned to the trained main market: only orders tagged as copier signals can reach follower accounts.
- Run slots 11-15 as independent short-only sub-market sleeves with shared remaining margin, auto/custom bearish scans, and main-market priority.
- Re-arm protective stops when a live sub-market close fails, and retain sleeve bookkeeping when an emergency close cannot be confirmed.
- Show `MAIN ACTIVE` and `SUB MAIN` separately in the Textual status line, with auto-snipe and market selectors in the parameters dialog.

## v14.10.81 — friendly Telegram menus and sub-market autopilot

- Share one Telegram long-poll loop: the friendly client/admin inline menus now handle `/menu`, `/admin`, `/broadcast`, and their button namespaces while the engine keeps copier administration and billing maintenance.
- Add admin broadcast (button or `/broadcast MESSAGE`) to every registered user, and client `/deposit TRANSACTION_HASH` verification with duplicate-hash protection.
- Add the Textual bot-market selector plus sub-market auto-sniper controls (enable, main market, auto/custom list, minimum score) to the parameters screen.
- Display the active shared market and bearish scan leaders; support five sub-market slots sharing remaining margin and auto-rotate back to the main market when it turns bearish again.

## v14.10.80 — testnet shadow copier mode while live positions remain managed

- Add a Textual control that preflights active copier APIs on Gate testnet and routes one shadow signal at a time to testnet, capped at 25 USDT per copier entry.
- Keep the bot in LIVE mode and manage existing positions normally while pausing new live entries and scale-ins; testnet-copy errors do not halt the live source.
- Reject test mode before arming when a market's minimum contract cannot fit the test cap.

## v14.10.79 — startup futures safety and market switch validation

- Configure the master and active copier futures accounts for Hedge Mode, isolated margin, and fixed 5× leverage before new signals can trade.
- Block entries when startup account setup is missing or fails while keeping reduce-only exits available.
- Persist Telegram update acknowledgments after each command or callback is handled, so restarts do not replay or drop a batch.
- Verify shared market changes on Gate testnet; new markets start in shadow mode with market-specific learning data.

## v14.10.78 — Margin-scaled copier orders and rental credit administration

- Mirror source entries, scale-ins, reductions, and Gate protective stops to approved copiers with an active seat and saved API credentials.
- Size each copier position by its available USDT futures margin relative to the master's available margin, then reuse that ratio until the side is flat.
- Track copier positions and copied protection orders; keep seats locked on failed or unverified reconciliation.
- Add audited admin credits with `/credit TELEGRAM_USER_ID AMOUNT`.
- Require verified API credentials and a paid first rental minute for admin seat assignment and rental resumption.

## v14.10.75 — Copier rental wallet and seat onboarding

- Auto-approve Telegram registration, require HTTPS API validation and encrypted credential storage before rental top-up or seat selection.
- Verify native TRX transaction hashes on a solidified TRON node and credit the confirmed amount at a fresh TRX/USD quote.
- Charge 0.0082 USDT credits per seat-hour by the minute; show live TRX and PHP equivalents and available seats.
- Allow one seat per user and pause billing on stop while safety state is unresolved.
- Hold seats after a user stops billing until open-position and protective-order state can be reconciled.

## v14.10.62 — Telegram start intro and guide button

- Add a welcome message with an inline Gate API setup guide button.

## v14.10.61 — Telegram API setup guide

- Add `/api_setup` and `/help` guidance for future client-side encrypted onboarding.
- Explicitly warn users not to transmit credentials or passwords through Telegram.

## v14.10.60 — Governor Telegram alerts

- Notify Telegram when the governor dispatches a strategy to a slot.

## v14.10.59 — Read-only Telegram status commands

- Add allowlisted `/status`, `/start`, and `/help` commands.
- Telegram cannot execute trading actions.

## v14.10.58 — Idempotent entries, stale-data guards, and Telegram alerts

- Block entries on stale market data and suppress duplicate broker intents during timeouts.
- Add dependency-free Telegram safety and flatten notifications.

## v14.10.57 — Clear stale halt after confirmed flatten

- Full broker flatten now verifies zero live contracts and clears an obsolete safety halt.

## v14.10.56 — Surface protection status in cell view

- Show expected versus active broker stops and safety-halt reason in compact and full broker panels.

## v14.10.55 — Fail-closed stop protection invariant

- Compare occupied slots with live broker conditional stops.
- Re-arm missing protection and block entries while protection cannot be verified.

## v14.10.45 — Hedge-mode safety harness
- Force hedge mode to use side-aware per-slot protective stops
- Disable the unsafe aggregate master stop when long and short positions can coexist
- Persist and restore slot direction, and reconcile live positions by side

## v14.10.44 — Prevent conditional stop stacking
- Clear Gate price-triggered orders during startup cleanup
- Reconcile a tracked master stop whenever extra price orders exist instead of returning early

## v14.10.43 — Separate table columns visibly
- Add an in-width gutter to fixed-width table headers and cells so adjacent Strategy Desk and slot columns do not run together

## v14.10.42 — Refresh strategy status after exits
- Refresh the strategy row's Governor verdict and evidence count as soon as an exit is recorded
- Persist released slot and strategy state even when the final quantity is zero
- Widen the execution panel and narrow the 1H candle panel in the grid layout

## v14.10.41 — Match position size to applied leverage
- Tier notional now scales with the selected leverage instead of always using the exchange's fixed 5x setting
- Slot LEV records the effective leverage represented by the final capped position size, including after scale-in
- Standby budget labels use the slot's leverage ceiling

## v14.10.40 — Cross-tier slot eviction (higher level evicts lower level)
- `select_preempting_slot` now allows a higher-level strategy (lower tier number,
  higher leverage) to evict a weaker strategy at a lower level (higher tier number,
  lower leverage) when no free slot is available
- A strategy never evicts a higher level than its own, and never the reserved long slot
- Same minimum hold time, conviction margin, and vote-alignment rules apply
- Fixed backwards tier_rank comparison in live/slot_engine.py select_preempting_slot
## v14.10.39 — Exact entry-bar SIG backfill
- Backfill now anchors on the candle containing the entry timestamp, so `done()` drops that candle and classifies the same last closed bar the live signal saw
- Fixes v14.10.38 values that were computed one bar early
- Backfilled rows are tagged `backfill`; real live entries are tagged `live` and are never overwritten by replay

## v14.10.38 — Backfill SIG for legacy open slots
- On startup, occupied slots restored without `entry_type` replay their strategy's own timeframe up to the entry bar
- The S/R classifier runs on that historical window and stores the reconstructed BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP
- Backfilled types are written back to slot state so the SIG column survives the next restart

## v14.10.37 — Phase-type headline + triggered signal type on slots
- CURRENT PHASE now always names the market phase (Short Probe / Short Full / Neutral / Long+Short Probe 4/4) even while slots are open; open count and book-full state move to a suffix
- Slot ledger gains a SIG column showing the entry type that fired (BOUNCE / BREAKOUT / RETEST / FAKEOUT / SWEEP)
- entry_type is persisted in slot state and captured in live/shadow telemetry opens
- Position rows survive restarts with their signal type; legacy restored rows show — until the next entry

## v14.10.36 — Accurate LEV fallback for legacy restored slots
- Restored rows without a persisted `entry_lev` infer 1x for stage-1 and the slot ceiling for stage-2
- New entries keep the Governor's applied leverage; the column never shows probe/full text

## v14.10.35 — Persist applied leverage across restarts
- Slot state now saves/restores `entry_lev` so a restart keeps the Governor's leverage on open rows
- LEV column falls back to the slot ceiling for legacy restored positions instead of showing blank

## v14.10.34 — Governor-owned slot leverage + column spacing
- Live plugin entries are marked governor-owned; the legacy 1x-probe/full stage no longer overrides the Governor cap
- Slot stores the applied `entry_lev`; ledger STAGE column replaced with LEV showing governor leverage (e.g. 1.6x)
- ANSI slot ledger pads SLOT/CLASS/strategy/LEV to fixed widths so columns align
- Snapshot exposes `lev` per slot

## v14.10.33 — Scope the last proximity>90 veto to legacy builtins
- `allocate_and_enter` still hard-blocked any strategy with proximity > 90, which for S/R plugins means the *best* entry
- Veto is now scoped to non-plugin (v14.9 builtin) strategies only, matching dispatch
- SR_VWAP_4H / SR_BOLL_4H short signals no longer die on a stale exhaustion rule

## v14.10.32 — TP1 path is advisory, not a hard veto
- Short S/R signals (SR_VWAP_4H, SR_BOLL_4H) were blocked even when votes allowed them, because a support sat inside the 1.6R TP1 path
- `_beta_tp_room_ok` now logs the tight path but lets the vote-approved entry through; BE at 0.2R and trailing still protect it
- Keeps the standing rule: the vote stack is the only hard direction gate

## v14.10.31 — Real bid/ask touch for the spread guard
- Gate futures `watch_ticker` has no bid/ask; the main loop now pulls REST `fetch_ticker` every 5s for `highest_bid`/`lowest_ask`
- Depth override no longer writes the integer-grouped 57/58 ladder as a fake touch
- Spread guard skips stale touches and drops the stale price-vs-touch veto that blocked valid entries
- Main-loop errors now log full tracebacks

## v14.10.30 — Gate.io ticker touch + safe spread fallback
- Gate.io's ticker exposes `highest_bid`/`lowest_ask`; the spread guard now reads them
- Removed the integer depth ladder as a spread fallback: 57/58 display levels no longer fake a 1.7% spread
- If no true touch is available the spread check is skipped instead of blocking display-rounded data

## v14.10.29 — real bid/ask for the spread guard
- The depth feed is integer-grouped for display, so the spread guard read 57/58 as a fake 1.7% spread and blocked every entry
- The main loop now stores the true ticker bid/ask and the spread guard uses that touch
- Entries blocked with "Spread Block" on a normal book now pass

## v14.10.28 — dispatch falls through rejected triggers
- Dispatch scheduled the top-weight entry and broke immediately; if its TP-room/spread/order check failed, every other valid trigger was starved (head-of-line blocking)
- Dispatch now tries the priority-sorted candidates until one actually fills a slot
- Fixes repeated "CONVICTION DISPATCH" with no open position when the top pick has S/R in the way of TP1

## v14.10.27 — probe entries can lease Governor slots
- In the 5-slot Governor layout every slot has a 5x ceiling, so RSI 20-30 probe routing (which required a physical 1x slot) found no slot and silently dispatched nothing
- Probe mode now falls back to any free shared slot; the entry still sizes at 1x via `min(PROBE_LEVERAGE_MULT, slot.max_lev)`
- Live entries now fire when the phase is short-allowed, RSI is in the probe band, and the funnel is relaxed 2/4

## v14.10.26 — ADX vote-only (unblock short entries)
- ADX is a weighted vote in `directional_regime`, but `short_entry_decision` / `short_entry_gate_status` still forced a hard block when 1H ADX > 40
- Removed the ADX hard gate on both sides; VWAP and market-state remain the only structural gates
- Fixes "armed but not triggered" when the phase is short-allowed and the vote is short

## v14.10.25 — startup RSI None fix
- `_long_entry_safeguard` now falls back to 50.0 when `_prev_rsi_1h` is None instead of calling float(None)
- Removes the remaining main-loop error that still aborted the entry pass on a cold start
- Main-loop errors now log full tracebacks for faster diagnosis

## v14.10.24 — armed-but-not-triggered fix
- Guarded v14.9 builtin strategy lookups in the shared base engine; missing keys no longer raise KeyError and abort the entry pass
- The legacy "proximity > 90 = exhausted" filter now applies only to builtin strategies, so S/R plugins firing at a level are no longer skipped
- Shadow feed was already immune; live dispatch now reaches `_plugin_triggers` and the Governor

## v14.10.23 — trailing 24h VWAP
- SR_VWAP_1H and SR_VWAP_4H now use a trailing 24h VWAP (24×1H or 6×4H bars)
- Fixes VWAP proximity stuck at 0.0 when the cumulative cache anchor sat days away from price

## v14.10.22 — higher-TF warmup
- 1H and 4H OHLCV fetches raised from 50 to 120 bars
- SR_EMA_1H, SR_EMA_4H and SR_ORDERBLOCK_4H now clear their 55/60-bar warmup and report PROX

## v14.10.21 — persist proximity on every evaluation
- `_strategy_signal` now writes each strategy's proximity reading back to its profile
- PROX refreshes from the shadow feed even when the full live entry loop returns early

## v14.10.20 — live strategy proximity fix
- Fixed all 15 S/R strategies passing 4 args to a 3-arg `proximity_pct` helper (13 raised TypeError, leaving PROX at “—”)
- 15m OHLCV fetch raised from 50 to 120 bars so SR_EMA_15M clears its 55-bar warmup
- Strategy Desk PROX now reports the real distance-to-nearest-S/R reading

## v14.10.19 — slot side clarity + lean ledger
- Slot CLASS now reports LONG / SHORT (— while idle) instead of conviction labels
- Removed redundant T1 column (TP1 already shows HIT)
- STAGE reports only 1x PROBE / FULL; idle STRATEGY no longer repeats the side

## v14.10.18 — hard notional caps + indicator guard
- Hard per-slot cap: one slot can never exceed 1x equity notional (1/5 of the 5x book)
- Hard portfolio cap: the five shared slots cap at 5x equity notional total
- Governor rejects a missing RSI (0 sentinel) instead of treating it as oversold
- ATR/RSI/Supertrend remain persisted in TradeRecord and trade_data.csv for every live/shadow trade

## v14.10.17 — equal slot budgets
- Every slot caps at 1/5 of the 5x notional book (20% margin at 5x = one equity unit)
- Governor still caps leverage per entry

## v14.10.16 — 5-slot governor book
- Slot ledger shows no leverage in the class; Governor decides entry leverage
- Per-slot BUDGET column shows 5x notional
- Default book is 5 shared slots, one per Governor tier (30/25/20/15/10%)

## v14.10.15 — real proximity readings
- Strategies now report distance-to-nearest-S/R proximity when idle
- Strategy Desk state thresholds (NEAR >= 10%) so far setups stay IDLE

## v14.10.14 — live strategy stats
- Strategy Desk WR/DD/frequency now computed from trade_data.csv
- Proximity field restored on strategy menu rows
- Restart-loop fix: updater self-hash excluded from drift; clean deploy carries root manifest paths and preserves learning data

## v14.10.5 - 2026-12-09

- **Pure hedge mode, no LONG_BULL overlay.** All 8 slots are a shared book;
  long and short may occupy separate slots but never the same slot. The legacy
  dedicated long slot and its regime overlay are gone.
- **Replay/cooldown clock fixed.** The base engine stamped `last_exit_time`
  with real wall-clock time; the offline replay now patches that module too, so
  the same-strategy re-entry cooldown compares against replay time instead of
  leaving every strategy "on cooldown" for a year.
- **S/R replay precompute.** S/R ladders are resolved once per completed candle
  and reused across the candles' 1m bars (range-limited to the replay window),
  and ATR references and the root-CSV signature set are memoised. A one-year
  replay dropped from ~80 min to ~10 min.
- **Root trade CSV header fix.** A truncated-but-present `trade_data.csv` no
  longer swallows the first data row as a header; an empty file is re-headed.
- **Cycle-scoped trade-data dedup.** `trade_data.csv` rows now carry a
  `run_id` column; dedup keys on it so every learning-loop replay cycle records
  its own live+shadow rows (previously replays deduped against all prior rows
  and cycle 2+ recorded nothing). The loop drops earlier `loop*` rows from the
  root CSV at start while the journal keeps them, so the file stays bounded and
  growth persists.
- **Updater drift fix.** `live/strategy_pool/selection.json` (runtime state)
  is no longer in the embedded `FILES` manifest, ending the 60-second
  supervisor restart loop; `VERSION`/`MANIFEST` are only stamped when files
  are actually downloaded.
- **Updater profile cleanup.** Stale v14.9 strategy files are pruned from
  `live/strategies/` and `live/pool/strategies/` on deploy so only the six S/R
  plugins load.
- **Learning loop rewritten.** `sim/learn_loop.py` now drives the Governor
  engine, ingests both live and shadow rows from the canonical
  `beta/trade_data.csv`, noise-cleans them, folds quality rows into a
  cumulative journal, and rebuilds `strategy_pool/governor_state.json` between
  cycles so each 1-year pass learns from the previous one.

## v14.10.5 - 2026-12-09

- **Pure hedge mode, no LONG_BULL overlay.** All 8 slots are a shared book;
  long and short may occupy separate slots but never the same slot. The legacy
  dedicated long slot and its regime overlay are gone.
- **Replay/cooldown clock fixed.** The base engine stamped `last_exit_time`
  with real wall-clock time; the offline replay now patches that module too, so
  the same-strategy re-entry cooldown compares against replay time instead of
  leaving every strategy "on cooldown" for a year.
- **S/R replay precompute.** S/R ladders are resolved once per completed candle
  and reused across the candles' 1m bars (range-limited to the replay window),
  and ATR references and the root-CSV signature set are memoised. A one-year
  replay dropped from ~80 min to ~10 min.
- **Root trade CSV header fix.** A truncated-but-present `trade_data.csv` no
  longer swallows the first data row as a header; an empty file is re-headed.
- **Cycle-scoped trade-data dedup.** `trade_data.csv` rows now carry a
  `run_id` column; dedup keys on it so every learning-loop replay cycle records
  its own live+shadow rows (previously replays deduped against all prior rows
  and cycle 2+ recorded nothing). The loop drops earlier `loop*` rows from the
  root CSV at start while the journal keeps them, so the file stays bounded and
  growth persists.
- **Updater drift fix.** `live/strategy_pool/selection.json` (runtime state)
  is no longer in the embedded `FILES` manifest, ending the 60-second
  supervisor restart loop; `VERSION`/`MANIFEST` are only stamped when files
  are actually downloaded.
- **Updater profile cleanup.** Stale v14.9 strategy files are pruned from
  `live/strategies/` and `live/pool/strategies/` on deploy so only the six S/R
  plugins load.
- **Learning loop rewritten.** `sim/learn_loop.py` now drives the Governor
  engine, ingests both live and shadow rows from the canonical
  `beta/trade_data.csv`, noise-cleans them, folds quality rows into a
  cumulative journal, and rebuilds `strategy_pool/governor_state.json` between
  cycles so each 1-year pass learns from the previous one.

## v14.10.3 - 2026-12-09

- **Trade telemetry is now actually saved.** Previously "telemetry" only
  existed as a comment; there was no capture code. Every live and shadow
  entry now snapshots the indicator state at the moment the signal fires
  (RSI, ADX, ATR, VWAP distance, FNG, order-book imbalance/thin side,
  bid/ask USD, phase, market state, SL/TP geometry, size, leverage), then
  samples the same indicators once every `TELEMETRY_SAMPLE_SECS` (default
  30s) while the trade is open, and on close writes the full record —
  entry snapshot + movement trace + outcome (R, MFE, MAE, fees) — to
  ``beta/data/trade_telemetry.jsonl``.
- Telemetry covers both live slots and the rule-free shadow book.
- Data Manager line now shows the telemetry count
  (`... telem=N`) alongside saved/kept/clean/rows.

## v14.10.2 - 2026-12-09

- Rule-free **shadow book**: up to 50 concurrent background trades that bypass
  every filter, gate, vote, cooldown and the Governor. Live is the only path
  the rules protect; shadow simply records what each raw signal did so the
  data cleaner and Governor can learn from it.
- **Governor is now a hard live gate**: after the quality cell is resolved it
  blocks entries whose cell WR falls below `GOVERNOR_HARD_GATE_MIN_WR` once the
  cell has `GOVERNOR_HARD_GATE_MIN_TRADES` samples. Low-sample cells stay
  advisory so a fresh book keeps collecting evidence.
- **Data Manager counters** surfaced on both the Textual board and the ANSI
  dash: `👻 SHADOW L=/S=/Total` and `🗄️ DATA saved= kept= clean= rows=`.
  The cleaner now reports kept/dropped and current on-disk row counts.
- **Spread check** uses the true best bid/ask captured before the integer
  depth grouping, so it no longer reads a $66/$67 book as a 1.5% spread.
- Fix `_beta_tp_room_ok` call that passed an extra argument, silently
  disabling the pre-entry TP-room guard.
- Root ``beta/trade_data.csv`` is the shared learning feed: deduped on append,
  merged into the per-run journal for the Governor and clearer.
- Generated runtime artifacts (``beta/data/``, ``*.bak``, ``v14.19/``) are
  git-ignored.

## v14.9.105 - 2026-12-07

- Fix the "font is too big" board on narrow consoles: compact tables no longer
  exceed their panels (Strategy Desk was 74 cols in a 42-col pane, slots 60 in
  43, chart 48 in 41), so rows stop wrapping and the layout stops looking
  oversized.
- Cell view below 120 columns now gives the Strategy Desk the full width and
  hides the secondary details pane; the desk shows KEY/TF/WR/DD/FREQ/R/PROX/
  STATE without horizontal scrolling.
- Chart bars are clipped to the live panel width and height instead of
  overflowing; the header collapses to one line on narrow panels.
- Replace double-width color emoji in the narrow Cell view with single-cell
  glyphs (the wide Consolidated view keeps them).

## v14.9.102 - 2026-12-07

- Expose supertrend_4h in the snapshot and add an ST dot to the gate strip
  (blue=bullish, red=bearish, white=warmup) so the live Supertrend regime is
  visible and verifiable.
- Live .env aligned to the engine's real var names (SUPERTREND_FILTER_ENABLED,
  SUPERTREND_LONG_FILTER, SUPERTREND_PERIOD=30, SUPERTREND_MULTIPLIER=4.0).
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.101 - 2026-12-07

- Ported the Supertrend regime filter into the LIVE engine (was backtest-only):
  computes a 12H Supertrend (period 30, mult 4) from completed candles and
  gates shorts to bearish / longs to bullish. This makes the live bot match
  the profitable backtest instead of silently skipping the filter.
- Vote is now an AUXILIARY signal only (size/conviction/preempt/exit-tighten
  helpers added, VOTE_SIZE_ENABLED default off) — never a hard gate.
- Fixed TP1 small-position exit: when a position is too small to split into
  valid Gate.io 0.1-SOL orders, take the full position at TP1 to lock profit
  instead of attempting a rejected dust order (your "secure small TP" rule).
- Offline 1yr SOL: best reproducible +92.7% (71% WR, 12.95% DD) with
  supertrend 12h/p30/m4 + long budget 2.0 + trail 1.0/0.5 + BE 0.8.
  Historical +220% not reproducible (short WR dropped 85%->71% across ~40
  engine commits since Dec 2; that is the structural gap to >200%).
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.100 - 2026-12-06

- Reverted the plugin engine's trading logic to the proven profitable build
  (v14.9.91): hard macro/VWAP/funnel filters, no vote hard-gate in entry.
  The directional vote remains DISPLAY-ONLY (regime, L/N/S score, boosts).
- Offline 1-year SOL replay results:
    baseline (v14.9.91)           : +64.84% PnL, 71.94% WR, 12.61% DD, 802 tr/yr
    + BLOCK_RELAXED_ENTRIES=true  : +75.27% PnL, 75.28% WR,  9.06% DD, 547 tr/yr
    full tight preset             : +77.70% PnL, 78.23% WR,  6.32% DD, 128 tr/yr
  The vote-gated variants tested NEGATIVE (-17%/-2.6%), so the vote is kept
  out of the trade path.
- Live .env should set BLOCK_RELAXED_ENTRIES=true for the strict 4/4 funnel.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.99 - 2026-12-06

- Entry timing is never delayed by regime hysteresis: direction_gate() now
  uses the RAW (instant) vote to allow/deny trades. The committed (smoothed)
  state is display-only, so the dashboard stays calm while entries still fire
  on the first valid tick.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.98 - 2026-12-06

- Regime hysteresis: a new directional state must lead continuously for
  DIRECTIONAL_CONFIRM_SECS (default 20s) before the committed state flips,
  so the vote no longer flickers between SHORT/NEUTRAL on every 0.5s tick.
  The raw state is still reported as raw_state for the dashboard.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.97 - 2026-12-06

- Fix: macro_pass no longer hard-returns before strategy signal collection
  under vote-only. Previously a filtered macro (price above VWAP) aborted
  the whole dispatch loop, so no strategy could trigger even when the vote
  allowed the short side. Now only the directional vote can stop the side;
  macro stays a vote + sizing factor.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.96 - 2026-12-06

- The REGIME strip dot now shows the vote score inline (e.g. SHORT L26/N31/S43)
  so the L/N/S percentages are always visible, not only in the gates panel.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.95 - 2026-12-06

- Only the directional vote blocks direction. Converted remaining soft
  blockers to size scales under vote-only: losing-streak pause, margin-reject
  backoff, stop-cluster, signal-exhaustion (already), F&G/liq/depth/TP-room/
  entry-gate. vote_scale floored at 0.25 so size never hits zero.
- Remaining hard blocks are genuine capital/structural safety only: disabled
  strategy, long/short conflict, daily loss limit, per-strategy cooldown,
  free-margin floor, min qty/notional, portfolio notional cap.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.94 - 2026-12-06

- The directional vote is the ONLY hard rule for direction. Filters
  (F&G, liquidation, depth, TP-room, entry gate, signal-exhaustion) only
  scale size under vote-only; they never block direction. Remaining blocks
  are operational safety only: disabled strategy, losing-streak pause,
  margin-reject backoff, daily loss limit, per-strategy cooldown,
  stop-cluster, free margin, min qty/notional.
- direction_gate() is the single execute toggle for long/short.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.93 - 2026-12-06

- Vote tally is now a normalized 3-bucket share: SHORT / NEUTRAL / LONG(+probe)
  always sum to 100%. The largest share wins; a lead under 1.5% rests
  (NEUTRAL). Neutral (empty) votes now carry real weight in the neutral bucket.
- Dashboard DIRECTIONAL line shows L/N/S percentages.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.92 - 2026-12-06

- Vote scoring uses fine 4-decimal per-filter weights (LIQ highest 3.1711),
  chosen so no combination of filters collides. Tie margin lowered to 0.001.
  Across all 6561 vote partitions only the empty vote is neutral (~0.015%),
  and <=3/6561 even with the order-book strength boost at its extremes.
- Direction vote is now the execute gate: direction_gate() is the single
  toggle that allows/blocks each side before a strategy runs.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.91 - 2026-12-06

- Dashboard status uses a strict 3-color palette only: blue = healthy/allowed,
  white = neutral/standby, red = blocked/adverse. Removed green and amber.
- Vote weights are now distinct non-round values per filter (LIQ 3.13 highest),
  with a continuous imbalance-strength tie-breaker. Exact ties across all 6560
  vote partitions dropped to ~0.17%.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.90 - 2026-12-06

- 3-way regime: NEUTRAL now blocks/rests both sides; SHORT allows shorts;
  PRIORITY LONG allows longs and shorts only as a 4/4-funnel 1x probe.
- Order-book votes (SOL depth + BTC) are high-value: their weight scales up
  with imbalance strength (up to +50% at 60% imbalance). A heavily one-sided
  book counts for more than a marginal bias.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.89 - 2026-12-06

- Directional regime is a direct weighted comparison: the side with more
  weighted votes wins (short>long -> SHORT; long>short -> PRIORITY LONG).
  Only a near-tie is NEUTRAL (DIRECTIONAL_TIE_MARGIN=0.01).
- Per-filter weights, liquidity highest: LIQ 3.0 (x1.5 danger -> 4.5),
  DEPTH/BTC 1.2, FNG/BULL/MACRO/RSI/GATE 1.0. Liquidity alone outweighs any
  two ordinary filters.
- PRIORITY LONG shorts are 1x probe AND require a 4/4 funnel; otherwise the
  short is skipped.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.88 - 2026-12-06

- Filters/gates no longer hard-block; they only vote. FNG, liquidation, depth,
  TP-room, and the entry gate scale size and feed the directional regime
  instead of returning. DIRECTIONAL_VOTE_ONLY=1 controls this.
- Add symmetric short_priority_boost(): filters reading against longs add
  short conviction + size (mirror of the long boost). SHORT↑ dot + SHORT BOOST
  line on the dashboard.
- Genuine risk controls (disabled strategy, daily loss, margin, min qty,
  cooldowns) still block.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.87 - 2026-12-06

- Directional regime now uses weighted votes instead of a plain count.
  Liquidation carries the most weight (2.5, x1.5 when it reads long-flush
  danger for shorts), depth/BTC 1.5, trend/momentum filters 1.0. Liquidity
  can now override several weaker opposing votes.
- Dashboard DIRECTIONAL line shows the weighted net and L/S weight totals.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.86 - 2026-12-06

- Single 3-way directional regime aggregated from every filter/gate:
  SHORT ALLOWED / NEUTRAL / PRIORITY LONG (shorts 1x probe). Each filter
  casts a long/short/neutral vote and the net majority decides the state.
- Longs blocked only in SHORT regime; shorts never hard-blocked, forced to
  1x probe in LONG regime. Liquidation is now one vote, not a standalone gate.
- Dashboard: REGIME dot + DIRECTIONAL line with vote breakdown.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.85 - 2026-12-06

- Fix intermittent "engine link lost": the dashboard_snapshot IPC handler
  awaited a live Gate.io call (refresh_conditional_order_count) before
  replying, so a slow exchange response stalled the board past its socket
  timeout. The snapshot path now serves the cached count only.
- Board client retries once on a transient blip and uses a 4s timeout.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.84 - 2026-12-06

- Long-priority boost: every filter/gate reading against shorts (liquidation
  favors longs, SOL/BTC bid bias, fear regime, bull/macro pass, oversold RSI,
  short entry-gate block) now adds conviction points to longs and scales long
  size up (capped +25%). Shown as a LONG↑ dot and a LONG BOOST line.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.83 - 2026-12-06

- Liquidation priority refinement: long > short liquidations -> shorts are
  allowed at normal size (longs held out of the flush). long < short ->
  longs are the priority side and shorts enter only as a 1x probe, never
  hard-blocked. A genuine long-liquidation cascade still blocks longs.
- Dashboard shows "LONG PRIORITY / SHORT PROBE" when shorts are probe-only.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.82 - 2026-12-06

- Liquidation flow now favors the aligned side: when long liquidations
  outweigh short liquidations (>= 55%), shorts are allowed past the
  liquidation gate and longs are blocked into the flush. Symmetric for a
  short-squeeze favoring longs. Every other filter (F&G, depth, TP room)
  still applies. Enable with LIQ_ENABLED=1.
- Dashboard shows the favored side (SHORTS ALLOW / LONGS ALLOW / BALANCED).
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.81 - 2026-12-06

- Add a gate/filter status strip directly under the title bar. Each filter
  gets a colored dot: green = open/healthy, red = blocking/caution, white =
  neutral or warming up. Covers MACRO, ENTRY, FUNNEL, RSI, FNG, LIQ, DEPTH,
  TPROOM, and BTC lead.
- Regenerate updater manifest; bump VERSION/ENGINE_VERSION.

## v14.9.80 - 2026-12-06

- Board now reflows to the terminal size. The tmux window was stuck in
  `window-size manual` from scripted resizes, so attaching from a different
  terminal never resized the board. Board resets the window to `latest` on
  mount and re-renders on every resize event.
- Add `window-size latest` + `aggressive-resize` to .tmux.conf.
- Regenerate updater manifest hashes; bump VERSION/ENGINE_VERSION.

## v14.9.79 - 2026-12-06

- Slot ledger and Strategy Desk now expand into the full terminal width.
  The book-depth column is pinned to its 60-col content width instead of
  sharing the row 50/50, so the left panels reclaim the leftover space.
- Regenerate updater manifest hashes; bump VERSION/ENGINE_VERSION.

## v14.9.78 - 2026-12-06

- Book depth ladders show 24 lines each (12 asks + 12 bids) instead of 12,
  with a slimmer 30-column panel so the taller ladder fits the right column.
- Bump ENGINE_VERSION and VERSION to v14.9.78.

## v14.9.73 - 2026-12-06

- Raise liquidation-vacuum hollow-level threshold from 1000 to 10000 contracts:
  levels under 10k contracts are considered empty and easily consumed by whales.
- Commit version string alignment across all release touch points.

## v14.9.72 - 2026-12-06

- Wire book-profile bias into entry sizing. When book imbalance strongly
  favors the opposite direction, scale entry size down (floor 25% of tier
  allocation) instead of blocking outright — TP room and entry guard handle
  hard blocks.
- Fix book depth panel ordering: all levels sorted by price descending for
  a clean ladder instead of asks-then-bids.

## v14.9.71 - 2026-12-06

- Fix book profile bias color style ('neutral' was not a valid Textual color)
  causing dashboard render error when no book bias present.
## v14.9.69 - 2026-12-06

- Merge book-profile fields into the DEPTH panel line so bias/wall/momentum
  stay visible at a glance without scrolling the Gates panel.
- Book profile shows: bid/ask imbalance %, bias side + strength, nearest wall
  side/distance, book momentum %, and breakout flag.

## v14.9.68 - 2026-12-06

- Add full book-profile conviction color on top of the depth guard:
  imbalance bias (bid/ask notional skew), wall distance to the target in
  pct of mid, book momentum (wall growth per refresh), and breakout timing
  (wall thinning into momentum). Shown in the Gates panel as BOOK PROFILE.
- Configurable via DEPTH_BOOK_PROFILE_ENABLED, DEPTH_IMBALANCE_BIAS_THRESHOLD,
  DEPTH_WALL_DISTANCE_PCT, DEPTH_MOMENTUM_THRESHOLD_PCT,
  DEPTH_BREAKOUT_WINDOW_SECS.

## v14.9.67 - 2026-12-06

- Finalize the right-side BOOK DEPTH panel: one vertical panel spanning the
  Slot Ledger and Strategy Desk rows. Whole-number price on the left,
  proportional volume bar on the right, with the size printed inside the bar.
- Show eight ask levels above the touch and eight bid levels below it, from
  the same Gate `interval=1` book used by the depth guard.
- Panel content is a Static child so the ladder updates reliably; width 34
  columns and height 29 lines to cover both rows.


## v14.9.66 - 2026-12-06

- Add a right-side BOOK DEPTH panel beside the Slot Ledger and Strategy Desk.
  Whole-number price levels on the left, proportional volume bars on the right,
  with the size printed inside/next to each bar. Eight ask levels above and
  eight bid levels below the touch.
- Engine snapshot now carries the top ladder rows (`bid_ladder`/`ask_ladder`)
  built from the same Gate `interval=1` book used by the depth guard.
- Ledger/desk table heights remain 9/16 rows; the book panels occupy the
  remaining width in each row.


## v14.9.65 - 2026-12-06

- Hollow-level threshold raised from 100 to 1000 contracts. A whole-number
  level now counts as empty when it holds fewer than 1000 contracts.
- Live Gate check at 1000: nearest levels hold thousands of contracts, so the
  guard remains clear on normal SOL depth.
- Add boundary regression test: 999 contracts is hollow, 1000 is not.


## v14.9.64 - 2026-12-06

- Add liquidity-vacuum guard on whole-number order-book levels. Consecutive
  hollow levels near the touch (missing order or size under 1000 contracts)
  are counted: 3+ levels block the entry, 2 levels halve the size. This targets
  the "whale sweeps an empty book and prints a violent candle" case.
- Live Gate check: 0 hollow levels on both sides, so normal SOL depth is not
  over-blocked.
- Depth panel reports VACUUM when the touch is hollow, alongside the existing
  THIN/DEPTH OK state.
- Configurable via `DEPTH_VACUUM_*` env vars.


## v14.9.63 - 2026-12-06

- Extend the order-book depth guard with a TP-room model. For each entry the
  engine finds the nearest wall between entry and the strategy TP, then:
  blocks when clear room is below 35% of the TP distance, scales the position
  down between 35% and 70%, and runs full size above 70%.
- Applies to both the short book and the long overlay, before margin/notional
  caps. A block never reaches sizing or order placement.
- Gates panel shows the TP-room thresholds (`BLOCK <35% FULL >70% MIN 25%`).
- Live book check: 83% room both sides with $1.00 nearest wall, full size.
- Configurable via `DEPTH_TP_*` env vars.


## v14.9.62 - 2026-12-06

- Add whole-number order-book depth guard (Gate `interval=1`): sums visible
  bid/ask notional inside +/-20% of mid, counts integer price levels, detects
  a thin side and dominant walls. A long needs bid depth; a short needs ask
  depth. Fail-open when the book is unavailable. Shown in the Gates panel as
  BOOK DEPTH.
- Depth requests are throttled to 10s and run off-thread; dashboard never
  blocks on the exchange.
- Add regression tests for thin-side, wall, and snapshot reporting.
- Liquidation guard retained from v14.9.61 (6h SOL split, short dominance
  >=90% blocks new shorts; +17.86% vs +16.90% baseline, DD 14.70% vs 14.81%).


## v14.9.61 - 2026-12-06

- Add liquidation-flow guard using free 6h SOL liquidation data (XOOMAR:
  OKX/Gate.io/HTX), with a Gate.io fallback. When short liquidations dominate
  >=90% of the last 6h, new shorts are blocked because that regime had the
  worst realized performance (34.6% WR, -$58 on the baseline trade sample).
- Offline A/B on the same window: baseline +16.90% / 66.82% WR / 14.81% DD
  vs guarded +17.86% / 67.97% WR / 14.70% DD. Threshold sweep 0.75-0.95 was
  monotonic toward 0.90, then weaker at 0.95.
- Add `sim/liquidation_loader.py`, `sim/liquidation_history.csv`, and
  `--liq-enabled` replay flags. Dashboard Gates panel shows the 6h L/S split.
- Enable with `LIQ_ENABLED=1` (optionally `LIQ_SHORT_DOMINANCE=0.90`).


# Live Package Versions

## v14.9.60 - 2026-12-06

- Master-stop-only mode: the broker holds exactly ONE conditional order (the
  master book stop). Slots keep the bot's software SL/TP. Per-slot and long
  exchange stops are disabled (MASTER_STOP_ONLY=true) so orders never stack.
- Rearm is idempotent and locked; it cancels stray price orders and keeps a
  single valid master, re-arming only when the stop price changes or the order
  vanished.
- Live Gate.io cleanup: cancelled 100 stacked price orders.


## v14.9.59 - 2026-12-06

- Fix conditional-order stacking at the root cause: Gate.io stopLossPrice orders
  live in the price-orders book and are invisible to ccxt cancel_order, so each
  rearm added another. Now list/cancel/count via the native price-orders API.
- Add a 15s order-hygiene sweep that cancels stale price orders not tracked by
  the bot and re-arms a single fresh master stop.
- Broker panel now shows CONDITIONAL ORDERS count (green/yellow/red by risk)
  versus the number of stops the bot is tracking.
- Add FNG trend direction: greed rising throttles shorts, greed falling amplifies;
  fear falling amplifies, fear rising throttles.


## v14.9.58 - 2026-12-06

- Separate Slot Ledger and Strategy Desk into their own rows (9-line ledger, 16-line desk)
- Execution, 1H Candles, and Broker panels balanced side by side at equal width
- Conditional order dedup: only ONE stop-loss order exists at a time on Gate.io
- FNG max multiplier now configurable via --fng-max-mult CLI arg


## v14.9.57 - 2026-12-05

- Fix conditional order stacking: only ONE stop-loss order exists at a time on Gate.io. All existing conditional orders are cancelled before placing a new one. Order IDs are tracked per slot and cleared on cancel.
- Fix layout: Execution and 1H Candle panels now balanced side by side at equal width (1fr each).
- Add --fng-max-mult CLI arg to offline tester.


## v14.9.56 - 2026-12-05

- Show Fear & Greed Index in the Cell overview subtitle (next to last event)
  so it's visible in read-only Cell view, not just Consolidated Gates panel.

## v14.9.55 - 2026-12-05

- Add Fear & Greed Index to the dashboard snapshot and TUI Gates panel.
  Best-effort fetch from Alternative.me; never blocks or breaks the board
  on failure. Color-coded by regime (green = fear/buy zone, red = greed/caution).

## v14.9.54 - 2026-12-05

- Align Capital UPNL with Broker UPNL: both now use fee-adjusted entry/exit
  notional so the values match across the dashboard.

## v14.9.53 - 2026-12-05

- Simplify 1H chart colors: strictly bright green (up) or bright red (down),
  no intermediate shades or gray. Bar height scaled purely by price range.

## v14.9.52 - 2026-12-05

- Clarify fee calculation: entry and exit notional values are now explicit
  (entry notional × maker fee, exit notional × taker fee) for UPNL.

## v14.9.51 - 2026-12-05

- Refine 1H chart palette: normal candles render bright red/green, long candles
  darken, short candles lighten — range and volume still drive intensity.

## v14.9.50 - 2026-12-05

- Soften the 1H chart color palette: muted, desaturated shades instead of hard
  neon contrast while keeping volume/range intensity encoding.
- Broker close shortcut now requires three presses within 3 seconds (was two)
  to prevent accidental flattening of all slots and broker positions.

## v14.9.49 - 2026-12-05

- Improve the 1H candle chart: wider two-column bars, 7 rows tall, with color
  shade now encoding combined bar range + volume intensity so high-volume /
  high-range candles stand out.
- Apply Gate.io taker/maker fees to UPNL: maker 0.02% on entry, taker 0.05%
  on exit, shown in both the terminal dashboard and Textual broker summary.

## v14.9.48 - 2026-12-05

- Add a real Broker panel to Consolidated, sourced from the engine snapshot:
  open long/short counts, contracts, notional, margin, free margin, UPNL, and
  open slot numbers.
- Make Cell a compact read-only mirror of Consolidated: system overview,
  Broker summary, 1H chart, eight-slot ledger, Strategy Desk, and detail tabs.
- Keep the Slot Ledger at 9 lines and the Strategy Desk at 16 lines on short
  terminals, with the outer board scrolling so lower panels remain reachable.
- Repaint Broker and tables immediately when switching between Cell and
  Consolidated instead of waiting for the next engine tick.

## v14.9.47 - 2026-12-05

- Restart the Textual dashboard automatically after the updater installs a
  newer release. The board re-execs `v14_board.py` on its existing one-second
  tick while preserving the socket, refresh interval, and Cell/Consolidated
  view, so an attached tmux client stays attached.

## v14.9.46 - 2026-12-05

- Make Cell a read-only summary of the consolidated dashboard: overview,
  1H mini-chart, eight-slot ledger, Strategy Desk, and detail tabs. Trading
  actions remain in Consolidated only.
- Compute RPNL from the first account read to the latest total balance, and
  normalize RPNL% by the starting deployed margin. Both Textual and ANSI
  dashboards show the same basis.
- Keep the consolidated desk and footer reachable on short terminals while
  preserving 9-line Slot Ledger and 16-line Strategy Desk tables when space
  allows.

## v14.9.45 - 2026-12-05

- Make the consolidated Slot Ledger exactly 9 lines (column labels + 8 slots)
  and the Strategy Desk exactly 16 lines (column labels + 15 strategies).
- Auto-flatten simulated dry-run positions when switching to LIVE, while still
  refusing LIVE-to-DRY switches that would leave real exposure open.

## v14.9.44 - 2026-12-05

- Put all controls on one top line above the title, remove the bottom control
  row, and add a Broker tab to the Cell dashboard.
- Balance the Execution and 1H Candle panels at a 1:1 width ratio.
- Make the Strategy Desk 16 lines total (column labels + 15 strategies) and
  the Slot Ledger 9 lines total (column labels + 8 slots).
- Refresh Strategy Desk cells in place instead of clearing the table every
  second, eliminating flicker while preserving scroll position.
- Treat the engine's `-100` proximity sentinel as "no reading": display it as
  a dash and sort those rows last in both directions.
- Double-click any slot row from SLOT-01 through SLOT-08 to close that slot.

## v14.9.43 - 2026-12-05

- Group all bottom controls into one contiguous line by removing the expanding
  spacer between the view/mode toggle and CLEAR.

## v14.9.42 - 2026-12-05

- Remove the bottom-menu Quit control and keep the Strategy Desk, details
  tabs, and remaining controls visible at short terminal heights.
- Add visible vertical/horizontal scrollbars to the Slot Ledger and Strategy
  Desk tables.
- Double-click an occupied slot row to close that slot. Double-click the
  Execution panel to close every slot and flatten all broker positions.

## v14.9.41 - 2026-12-05

- Show 15 Strategy Desk data rows on full-size terminals while shrinking the
  desk responsively on short terminals so the SLOTS/GATES/EVENTS tabs and
  bottom controls stay reachable.
- Keep all eight slot-ledger rows, including the long slot, visible without
  scrolling.

## v14.9.40 - 2026-12-05

- Render the consolidated 1H chart as wide multi-row candle bars, giving the
  panel eight interior rows and more horizontal space.
- Give the compact Strategy Desk a true 15-row viewport and size the compact
  slot ledger so all eight slots, including the long slot, remain visible.

## v14.9.39 - 2026-12-05

- Distinguish a fresh strategy trigger from a mere approach. `TRIGGERED` now
  expires after 120 seconds, only proximity of 50% or more shows `ARMED`, and
  lower positive proximity shows `NEAR`.
- Cap the Strategy Desk to 15 visible rows while keeping every strategy
  scrollable, and reserve the SLOTS/GATES/EVENTS tabs above the bottom controls.

## v14.9.38 - 2026-12-05

- Report the 24 visible 1H candles in the chart header instead of the full
  cached history count, matching the bars actually drawn.

## v14.9.37 - 2026-12-05

- Make every Strategy Desk header sort by its displayed value in both
  directions. Tier and note columns now sort correctly, timeframes sort by
  duration, and unknown FREQ values stay last instead of masquerading as zero.
- Read missing strategy frequency from the catalog in the dashboard snapshot,
  so a strategy with benchmark WR/DD no longer shows `FREQ n/a` unnecessarily.
- Preserve Strategy Desk and Slot Ledger scroll position and cursor across the
  one-second live refresh; the tables no longer jump back to the top.
- Add status emoji to the Execution panel, alternating 50%-opacity row bands,
  remove the footer quit entry, and confirm CLEAR statistics before resetting.

## v14.9.36 - 2026-12-05

- Add the staged long-recovery rules: relaxed-bull 1x probe after extreme
  oversold, a 2x confirmation tranche only after RSI clears 30 with the full
  bull filter, and one 1x normal-dip reclaim entry.
- Require an upward 1m turn safeguard on every long signal so an oversold
  descending bar cannot be bought solely because it is green.
- Preserve the operator's LIVE/DRY mode and saved Gate credentials across
  release restarts in both the root and live launchers.
- Fix Strategy Desk numeric sorting for DD, FREQ, LIVE, and LIVE PNL, make ON
  cells toggle on the first click, and scale the 1H chart intensity by range.

## v14.9.35 - 2026-12-05

- Fix Strategy Desk header clicks toggling sort twice in Textual 8.2.8. The
  custom table subclass re-dispatched the base click handler, so one click
  produced two `HeaderSelected` events. Numeric headers now start descending;
  clicking the same header reverses direction on every click.
- Render the dedicated 1H candle panel in the consolidated view. The chart
  was only appended to the market summary before.
- Let the consolidated slot ledger scroll instead of capping it at nine rows,
  so the long slot is reachable when the terminal is short.
- Add clickable `CLEAR` and `QUIT` controls. Quit is pinned to the far-right
  edge, and Clear uses the engine's existing double-press confirmation.
- Measure Realized PnL% against the starting deployed margin (configured slot
  budgets), not total account equity. Show the margin baseline alongside START
  in both Textual and ANSI dashboards.
- Capture the return baseline in DRY mode as well, and rebase both baselines
  when stats are cleared.

## v14.9.34 - 2026-12-04

- Run `slot_engine.py` with the cell Textual Board by default. Press `A` in the
  Board to return to the ANSI dashboard, or `T` in ANSI to reopen the Board;
  `--ansi`, `--textual`, and `V14_ANSI_CONSOLE=1` select the starting mode.
- Keep trading in the engine process while the Board owns the terminal, so
  switching views never restarts slots, cooldowns, or the exchange feed.
- Add a same-strategy re-entry cooldown after every slot close (default 15m,
  `STRATEGY_REENTRY_COOLDOWN_SECS`). The exit reason and remaining cooldown are
  persisted and exposed to the Board.
- Return `needs_credentials` when LIVE is requested without a Gate API key and
  secret, allowing the Board to reopen its credential dialog instead of only
  showing an error notification.
- Add `[M]` LIVE and `[D]` DRY shortcuts to the ANSI engine. LIVE asks for the
  API key and uses hidden input for the secret when no saved credentials exist.
- Keep the flat-position guard, Gate credential verification, `.env`
  persistence, and the existing Textual Board mode controls.

## v14.9.33 - 2026-12-04

- Make the Textual Board the default dashboard. `start_bot.py` launches a
  detached headless supervisor and opens the Board; `V14_ANSI_CONSOLE=1`
  selects the ANSI fallback.
- Keep the persistent engine in tmux session `v14engine` and the attachable
  Board in `v14bot`, so closing or reconnecting the Board cannot stop trading.
- Add `V14_HEADLESS` engine rendering suppression for Board-owned terminals.
- Record fresh strategy triggers in the slot engine and show `TRIGGERED` in
  the Strategy Desk instead of treating every enabled strategy as merely armed.

## v14.9.32 - 2026-12-04

- Add a persistent Board control strip with clickable `CELL`, `CONSOLIDATED`,
  `LIVE`, and `DRY` segments; the active view and run mode stay highlighted.
- Keep the existing `G`/`C`/`V` view keys and `L`/`D` run-mode keys.

## v14.9.31 - 2026-12-04

- Make the cell layout the Board's default dashboard; switch directly with `G`
  (consolidated) or `C` (cell), while `V` cycles.
- Add `L` Live and `D` Dry Run shortcuts that keep the guarded credential and
  open-position checks. Lowercase `l` still closes the long slot.

## v14.9.30 - 2026-12-04

- Remove per-cell padding from the compact slot ledger, tightening its reserved
  width from 74 to 60 columns while keeping every field aligned and all eight
  slots visible at 80x24.

## v14.9.29 - 2026-12-04

- Rebalance compact heights so the Strategy Desk shows five rows while all
  eight slots and the tab strip remain visible at 80x24.

## v14.9.28 - 2026-12-04

- Preserve VWAP and ATR in the compact overview instead of truncating them.
- Shorten the compact footer and keep only actionable keys, so the full 80x24
  Board stays legible without losing decision data.

## v14.9.27 - 2026-12-04

- Fetch release payloads through the GitHub Contents API before falling back to
  raw URLs. This prevents a stale edge cache from rejecting a valid release
  with `hash mismatch for VERSION` right after a push.

## v14.9.26 - 2026-12-04

- Remove the compact-mode header and reduce the overview to two lines per cell,
  so the Board fits the full 80x24 console with all eight slots visible.
- Keep Gates and Events scrollable in the expanded lower tab strip; clicking a
  strategy header sorts it and clicking `ON`/`OFF` or pressing `T` toggles it.

## v14.9.25 - 2026-12-04

- Add single-click strategy enabling from the `ON`/`OFF` cell and `T` to toggle
  the selected Strategy Desk row, with immediate pending feedback.
- Add click-to-sort Strategy Desk headers; a second click reverses the order.
- Reclaim rows for the lower tabs: all eight slots fit at 80x24, while Gates
  and Events scroll in a taller detail pane.

## v14.9.24 - 2026-12-04

- Fit the consolidated Board into an 80x24 Vultr console: SYSTEM OVERVIEW is a
  compact four-line summary, STRATEGY DESK owns the most height, and Slots,
  Gates, and Events remain available in the lower tab strip.
- Pad every table cell to its declared width so headers and values stay in
  aligned columns; add compact slot and strategy column sets with no overflow.
- Add a guarded `M` Live/Dry switch on the Board. It collects Gate credentials,
  verifies them, refuses to switch while any position is open, and persists the
  chosen mode for supervisor restarts.

## v14.9.23 - 2026-12-04

- Read the updater through GitHub's Contents API before falling back to
  `raw.githubusercontent.com`, avoiding stale edge-cache reads after a push.

## v14.9.22 - 2026-12-04

- Consolidate Market, Capital, Execution, and the candle strip into one compact
  SYSTEM OVERVIEW panel with aligned label/value columns.
- Make STRATEGY DESK the primary always-visible panel; move Slots, Gates, and
  Events into a shorter tab strip below so strategies get the remaining height.
- Align table headers and cells by type: text left, numeric right, status
  center, with explicit column widths to prevent drift and collisions.

## v14.9.21 - 2026-12-04

- Compile staged Python into a separate temporary directory so release checks
  cannot create `__pycache__` files inside staging.
- Reject runtime artifacts and `.pyc`/`.pyo` files in `hot_swap`, so compiled
  bytecode can never be deployed into the live bundle.

## v14.9.20 - 2026-12-04

- Run watcher-driven updater patches with `--quiet` and send stdout to
  `/dev/null`; updater JSON results no longer spill into the live tmux console
  and look like a Python error. Full results remain in `logs/updater.log`.

## v14.9.19 - 2026-12-04

- Size the Textual SLOT table by its eight-row content, with a bounded maximum,
  so the table renders all slots instead of consuming the details pane and
  losing its body.

## v14.9.18 - 2026-12-04

- Give the Textual Board's details section and data tables a usable minimum
  height, so the SLOT and STRATEGY tabs render all rows instead of collapsing
  to a single line on short terminals.

## v14.9.17 - 2026-12-04

- Hand a legacy `start_bot.py --daemon-reloaded` supervisor back to the
  resident `live/start.py` watcher so release checks cannot stay stuck on the
  old update loop.
- Repair `rich` alongside Textual and wcwidth in the single bot venv; the Board
  imports Rich directly and previously failed even after Textual was installed.
- Keep `connect.sh` environment setup and the Board install checking the full
  Rich + Textual runtime.

## v14.9.16 - 2026-12-04

- Reduce the short book to 7 fixed slots: one each at 5x/4x/3x and two each at
  2x/1x, plus the dedicated long slot. Budgets are 30/25/20/15/10 percent.
- Keep the long overlay separate at 20% notional on 1x and 40% on the 2x flex.
- Enforce a hard cap of 15 enabled strategies across launch selection, live
  toggles, bulk enable, and stale startup state.
- Fix the `[G]` strategy menu so digits `4` and `5` toggle rows 4 and 5; use
  `5X`/`4X` for the slot-usage sorts. Dashboard state refreshes immediately.
- Keep the fixed 20-row ANSI dashboard's SLOT LEDGER visible with closed borders;
  the Textual Board uses tabs so short terminals do not drop sections.
- Move the Board into the single bot venv and make `updater.py` install missing
  runtime modules. `connect.sh` and the updater validate the 7+1 slot book and
  15-strategy cap before accepting a release; the updater checks the staged
  candidate overlay before swapping any live file.
- Trim operator shortcuts/tmux bindings to live slots `1-7`, with `L` for the
  long slot.

This folder is the deployable live package. It contains the launcher, slot
engine, active strategies, catalog, and pool mirror. Tester-only
`for_improvement/` and `sim/` remain at the deployment root, outside `live/`.

## v14.9.15 - 2026-12-04

- Treat a missing or non-finite 1H RSI as unavailable instead of classifying
  it as the 20-30 probe band. Warm-up bars now fall back to the normal macro
  gate, so an ineligible consensus cannot manufacture a short entry.
- Include the optional Textual Board, its CSS/client modules, and
  `requirements-tui.txt` in the release manifest and deploy checks.
- Add `connect.sh` options to install the Board environment and launch the
  Board over SSH without touching the trading Python environment.

## v14.9.14 - 2026-12-04

- Add an optional Textual sidecar board with fixed panel geometry, complete
  gate reasons, all 11 slots, every strategy, and a full scrollable event
  stream. It talks to the engine through a read-only `dashboard_snapshot` IPC
  action; the ANSI dashboard remains the fallback.
- Draw the dashboard candle strip with 🟩/🟥 and budget it by terminal cells,
  so the two-cell emoji cannot overflow a fixed panel.
- Preserve ANSI color codes while sanitizing panel text and clip by visible
  cells; long titles, reasons, and event strings stay inside hard borders.
- Add a strict RSI recovery long: after 1H RSI touches <=20, a return into
  20-30 may open a hard-1x long only when shorts are blocked, the funnel has
  at most one pass, price is above EMA60, ADX passes, and the session is open.
- Keep the iconized GATES panel and its funnel, state, gate, and reason rows.

## v14.9.13 - 2026-12-04

- Expand the iconized GATES panel with funnel step flags, market state, the
  entry-gate reason, and the active macro hold reason while retaining SLOTS
  and MARGIN.
- Keep the fixed master frame and iconized panel titles; new gate details are
  clipped and padded inside the existing boxes.

## v14.9.12 - 2026-12-04

- Lock the dashboard's master frame to the viewport. Panel widths, heights,
  and positions no longer change when prices, balances, strategy names, or
  event text change length.
- Clip and pad every title/body cell inside its fixed box, so text adjusts to
  the panel instead of the panel adjusting to the text.
- Keep the slot ledger, strategy desk, and event stream in fixed master-grid
  rows; short terminals still omit whole panels rather than cutting a box.

## v14.9.11 - 2026-12-04

- Reserve the terminal's final column so the right panel border never wraps
  out of view.
- Align the information columns inside MARKET, CAPITAL, GATES, and EXECUTION;
  labels and values now share stable widths across each row.
- Draw panel borders with bold blue lines and give every panel a one-cell icon.
- Replace the old wick strip with green/red square bars plus a trend arrow,
  range, and last-price context.

## v14.9.10 - 2026-12-04

- `connect.sh` option `5` now kills and recreates the `v14bot` tmux session
  after deploying. It no longer attaches to an old process that still has the
  previous engine loaded.
- `live/start.py` compares the remote updater's embedded `FILES` manifest with
  local hashes every 60 seconds. A matching `VERSION` alone no longer hides a
  stale or partially copied engine; drift is repaired through the one-shot
  updater and the bot is restarted.
- Dashboard is now a panelized TUI: bordered MARKET, CAPITAL, GATES,
  EXECUTION, SLOT LEDGER, STRATEGY DESK, and EVENT STREAM panels. Complete
  panels are added only when they fit, so boxes are never cut off and the
  terminal stays fixed-screen.
- Version `v14.9.10` confirms the dashboard header comes from the loaded
  `for_improvement/slot_engine.py` engine, not only the root `VERSION` file.

## v14.9.9 - 2026-12-04

- `live/start.py` is the first and only persistent process. It supervises the
  bot and checks the network for a new release every 60 seconds.
- `live/updater.py` is a one-shot patcher. When a release is detected the
  launcher downloads it to a temporary path, runs it once, deletes it, and
  restarts the bot. The updater is never kept as a persistent process.
- The updater downloads only files whose SHA-256 differs from
  `live/MANIFEST.sha256`, verifies every file before swapping, and replaces
  live files atomically. Operator selections and runtime state are preserved.
- The remote manifest always includes the complete deploy set, while
  `live/updater.py` is excluded from the manifest so it cannot re-download
  itself forever.
- `start_bot.py` detects updater-managed mode and leaves release checking to
  `live/start.py`, avoiding two competing update monitors.

## v14.9.8 - 2026-12-03

- 1H RSI short policy: >30 normal; falling from >30 into 20-30 is a 1x probe
  when short entry passes and the funnel is at least relaxed; rising from <20
  into 20-30 needs short entry plus strict 4/4. <=20 always blocks new shorts.
- The 20-30 direction is latched for the whole band, and scale-in/consensus
  cannot upgrade it beyond 1x.
- Bearish 1H volume profile (causal POC/VAH) may override an ADX block as a
  cautious 1x continuation probe. VWAP and market-state blocks still apply.
- Probe entries halve the strategy's recommended TP1 in the engine so BE and
  trailing arm early; TP2 remains the strategy's recommendation.
- Replay and live share `short_entry_decision()` and the same profile helper;
  both offline entry points now use the same RSI/volume-probe decision. Removed
  stale R/TP/BE text from standby slot displays and the live strategy menu.
- Feature-cache schema now invalidates older POC/VAH arrays, so replay cannot
  silently mix the previous one-bar-shifted profile with live's alignment.
- Conviction-first routing makes every slot class reachable: HIGH -> 5x,
  NORMAL -> 4x, BALANCED -> 2x, RISKY -> 1x, with fallback only downward.
  20-30 RSI and volume-profile probes lease only physical 1x slots.
- Dashboard is now a viewport-aware fixed-screen TUI: compact market header,
  1H micro-chart, one/two-column slot ledger, bounded strategy window, recent
  events, and shortcuts. Operational messages stay in the log/event pane
  instead of printing below the frame and forcing terminal scrollback.
- Catalog refreshed from isolated routed 1Y runs: 25 installed, 17 tested-only;
  10 installed strategies recorded 5x entries and 11 recorded 4x entries. Rows
  with zero short entries are signal-side outcomes (no trigger or proximity
  outside 0-90), not slot-routing failures.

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

## v14.10.47 — Fail-closed hedge reconciliation

- Add side-specific exchange position snapshots for hedge reconciliation.
- Halt new entries when live side quantity is below tracked slot quantity.
- Verify newly armed protective stops are visible in the exchange trigger book.
- Restore startup remainder quantities against the matching hedge side.
- Correct long-side startup stop-breach direction checks.

## v14.10.46 — Expanded hedge safety harness

- Restore hedge-mode startup state without trusting exchange position ordering.
- Refuse protective stops/closes with invalid side metadata.
- Cap every reduce-only close to the live exchange quantity for that side.
- Cancel every untracked conditional order immediately during hygiene sweeps.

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
## v14.10.48 — Correct losing-trade Today PnL

- Preserve realized loss quantity when an exchange stop already flattened the position.
- Centralize UTC daily PnL rollover and apply negative realized PnL consistently.
- Keep long TP1/runner updates aligned with the same daily accounting path.

## v14.10.49 — Phase-aware strategy availability

- Refresh every enabled strategy's proximity before macro/funnel early returns.
- Pass current phase, market state, bull regime, and phase leverage caps into plugins.
- Surface raw triggers, ready-to-trigger strategies, side, entry type, S/R, and block reason.
- Show current phase and READY signal details in the strategy desk.

## v14.10.50 — Adaptive per-level volume confirmation

- Add a light 0.75 RVOL floor for 1x Level 1 probes.
- Require progressively stronger RVOL for 2x–5x entries: 0.90, 1.00, 1.10, 1.20.
- Show volume-gate readiness consistently in phase-aware strategy availability.

## v14.10.51 — Conditional-order lifecycle ledger

- Persist Gate conditional order ids with owner, side, trigger, amount, and lifecycle status.
- Reconcile active, filled, cancelled, missing, and untracked conditional orders.
- Expose conditional-order details through dashboard snapshots and control IPC.
- Add confirmed cancellation by a specific conditional order id.

## v14.10.52 — Persist stop ownership after startup

- Sync conditional orders immediately after startup stop arming.
- Persist assigned stop ids so each live trigger maps back to its slot.
- Refresh conditional-order status on explicit control queries.

## v14.10.53 — Sweep stale triggers before stop creation

- Preserve currently owned stop ids and cancel stale Gate price orders before each new stop.
- Prevent restart/recovery cycles from recreating duplicate per-slot conditional stops.

## v14.10.54 — Normalize Gate conditional-order contract ids

- Use the native Gate contract id for conditional-order listing.
- Keep the ledger and safety sweeps aligned with the exchange's price-order book.

## Unreleased — bounded Telegram multi-user status access

- Add `TELEGRAM_MAX_USERS` (default `5`) to cap read-only Telegram status users
  and avoid command fan-out slowing the trading bot.

## v14.10.63 — reply to Telegram /start outside status allowlist

- Return the welcome and access request instructions to new Telegram chats.
- Keep status and setup commands restricted to authorized chat IDs.

## v14.10.64 — Telegram registration request button

- Add a `/start` button that records a pending copy-trading access request.
- Notify the main Telegram chat when a new user requests registration.

## v14.10.65 — copy-trading risk notice

- Add a trade-at-your-own-risk notice to both Telegram `/start` introductions.

## v14.10.66 — separate master admin Telegram menu

- Give the master Telegram chat admin buttons for pending registration requests
  and source bot status; keep copier `/start` as the registration menu.

## v14.10.67 — API credential sharing warning

- Warn admins and copiers never to share API keys or secrets.

## v14.10.68 — admin application review buttons

- Add inline Approve and Decline controls to the master chat's applications menu.
- Notify the master chat when a copier requests access and mention Gate.com setup.


## v14.10.69 — copier onboarding and dashboard status

- Add admin application review, approval-gated enrollment links, HTTPS-only credential intake, Gate permission/margin validation, and AES-GCM vault storage.
- Show engine uptime and approved, assigned copier count in the Textual footer.
- Keep credential intake disabled until the operator configures an HTTPS domain, TLS certificate, vault key, and margin threshold.

## v14.10.70 — five copier seats and secure setup links

- Enforce a hard maximum of five assigned copier seats and show used/free seats in admin and Textual status.
- Let approved seated copiers use Telegram status and the shared one-time HTTPS setup link.
- Make TLS bind/certificate errors visible and correct the setup guide/help text.

## v14.10.71 — Telegram inline menu actions

- Add inline status, secure setup, and help buttons to copier messages; add application/status buttons to admin status and help.
- Keep role-specific slash command suggestions and action callbacks aligned.

## v14.10.72 — admin application decision buttons

- Attach Approve and Decline inline buttons to new copier application notifications.
- Persist decisions, acknowledge button callbacks, and notify applicants; slot assignment remains a separate admin step.

## v14.10.73 — loopback TLS termination for HTTPS enrollment

- Support Nginx TLS termination with the enrollment app bound to HTTP on loopback only.
- Add a connect.sh option to configure the trusted Vultr IP certificate, HTTPS proxy, vault paths, and five-day renewal timer.

## v14.10.74 — time-limited copier seats

- Add admin rental seat commands: assign with a term, extend a term, or unassign while preserving approval.
- Automatically release expired seats, notify copier/admin, and retain approved status.
- Show seat expiry and approved-but-unseated users in the admin applications menu.

## v14.10.119 — sub-market liquidity gate (10M USDT)

- Scan universe ranked by 24h quote volume instead of alphabetical slice so the
  max_markets cap no longer burns slots on dust alts.
- Populate ``volume_usdt`` on every scanned market; min-volume gate now enforced
  (``SUB_MARKET_MIN_VOLUME_USDT`` default 50000 -> 10000000). SHIB/DOGE and other
  liquid alts/meme perps enter automatically; low-volume names are rejected.
- Updater manifest hashes refreshed for VERSION and live/slot_engine.py.

## v14.10.120 — ALT_REJECT_SHORT lower-high confirmation

- Add a lower-high filter to ALT_REJECT_SHORT: the bounce into EMA20 resistance
  must print below the recent 20-bar swing high, matching the documented
  "peak formed, then decline" edge (not a fresh-high short).
- Isolated SOL full-year re-test: raw ~54% WR / PF 1.09; with lower-high ~54.5%
  WR / PF 1.13 — still below the 60% WR pool promotion bar. Simple per-strategy
  filters cannot force the edge higher; the Governor pooled SHORT cells remain
  negative (~39-40% WR across all entry types).
- Updater manifest hashes refreshed for VERSION and live/strategies/alt_rejection_short.py.

## v14.10.121 — sub-market entry timing relaxed

- Relaxed sub-market entry timing gates to allow confirmed SHORT entries in
  choppy/range-bound alt markets:
  * Chase guard default 1.8 -> 10.0 ATR (config clamp removed)
  * 1m gate: bearish AND (below EMA9 OR rolled_over) instead of all three
  * 5m RSI gate: block only if RSI > 70 (was any rise)
  * 5m bullish gate: also requires RSI > 60
  * BOUNCE rejection wick: 0.25 -> 0.20 of bar range
- Result: sub-market SHORT entries now firing on paper (ETC, NVDA, TIA).

## v14.10.122 — ALT_REJECT_SHORT 60% WR achieved

- Moved ALT_REJECT_SHORT to 5m timeframe (faster meme/alt action)
- Added volume confirmation: trigger bar volume must exceed 1.5x 20-bar average
- Added Bollinger Band proximity: price must be within 0.5% of upper BB (20,2)
- Isolated SOL full-year backtest: 61.9% WR / PF 1.81 / 113 trades — clears 60% bar
- Updater manifest hashes refreshed

## v14.10.123 — sub-market volatility targeting

- Raised max_atr_pct default 2.5 -> 8.0 so volatile alt/meme perps (DOGE, PEPE, etc.)
  are no longer filtered out by the volatility guard.
- Added ATR bonus to sub-market quality score: +0.50 per ATR% (up to +5.0) so the
  scanner prioritizes high-volatility markets where price can reach TP/SL.
- atr_pct now populated in scan info dict for ranking and guard decisions.

## v14.10.125 — volatile mode + momentum dump entry

- Volatile mode (ATR > 4%): relaxed entry timing -- bearish 1m candle + below EMA9
  only, no rolled-over confirmation required. Fast meme/alt perps dump quickly;
  waiting for perfect confirmation means missing the move.
- Momentum dump detector: ATR > 4% + price down >3% in 5 bars + volume >1.2x avg
  + bearish 1m candle = immediate short entry. Catches panic dumps in progress.
- Updater manifest hashes refreshed.

## v14.10.126 — early pipeline debug

- Added debug logging at candidate_for entry point to trace where sub-market
  candidates are filtered (score, phase, RSI, exhaustion, ATR).
- Helps diagnose why no new sub-market entries fire despite volatile mode.

## v14.10.183 — ATR spike traffic-light gate + board-engine link fix

- Added causal 15m ATR spike detector (`traffic_atr_spike_context` in
  `live/timeframe_features.py`): ATR(14) vs trailing average (2x mult),
  with direction (long/short/neutral) and magnitude.
- Wired ATR spike into the RED->ORANGE->GREEN traffic light: a bearish ATR
  spike can confirm the 2->3 reclaim to GREEN; a bullish ATR spike forces a
  full 3->2 RED reset (bear momentum broken).
- Surfaces `atr_state`, `atr_spike`, `atr_direction`, `atr_magnitude`,
  `atr_atr_pct` on the traffic-light snapshot so the board shows upward vs
  downward 15m spike.
- Fixed `AttributeError: 'PluginSlotEngine' has no attribute
  '_traffic_atr_spike_fields'` that caused empty engine replies and broke
  the Textual board socket link.

## v14.10.185 — ATR spike fast-flipper transitions

ATR spike is now the fast flipper on the RED->ORANGE->GREEN traffic light:

- Bearish 15m ATR spike flips UP: RED->ORANGE (1->2) and ORANGE->GREEN (2->3)
  without waiting for KDJ confirmation.
- Bullish ATR spike (against trend) forces safety reset DOWN to RED:
  ORANGE->RED (2->1) and GREEN->RED (3->1).
- ATR spike evaluated before KDJ in WEAK BEAR and BEAR phases.
- Snapshots carry `atr_state`, `atr_spike`, `atr_direction`, `atr_magnitude`,
  `atr_atr_pct`.

## v14.10.186 — Textual ATR spike monitor on SYSTEM OVERVIEW

Added an ATR SPIKE cell (15m) to the board SYSTEM OVERVIEW showing:
  ▲/▼ Up/Down price direction from the 15m ATR spike
  SPIKE/watch tag with magnitude vs trailing average and ATR%
Reads phase_confirmation.atr_* fields surfaced by the engine socket snapshot.

## v14.10.235 — SUB ladder anchor guard + exchange pre-flight

- Ladder rung hit guard: a SUB ladder chunk now fires only once live price has
  moved from the anchor entry to the rung (below-anchor short / above-anchor
  long rungs no longer fill at the entry price). Fixes repeated same-price
  ladder fills. Falls back to the previous comparison when the anchor is not
  set.
- SUB entry pre-flight: before the first market chunk, the engine queries the
  exchange for open positions on the market (skips entry if an exposure
  already exists) and cancels stale open orders, so untracked exchange exposure
  cannot be stacked on or left orphaned. Guarded so exchanges without these
  endpoints (paper/test) still enter normally.

## v14.10.236 — strict confirmed-phase preference in SUB auto-pick

- `_sub_market_quality_score` now scores confirmed phases higher than weak
  phases: `BULL`/`BEAR` = 14 points, `WEAK BULL`/`WEAK BEAR` = 8 points
  (previously inverted: weak outranked confirmed). A weaker setup can no
  longer win a close auto-pick race over a confirmed-phase metal.

## v14.10.237 — traffic light gate opens on orange or green; phase no longer caps leverage

- Traffic light entry gate now permits entry on ORANGE (WEAK BEAR) or GREEN (BEAR)
  instead of GREEN-only; ORANGE = first probe, GREEN = entry + scale-in.
- Removed phase/side leverage caps (sub_market_long_max_leverage 2x) from SUB entry,
  governor verdict, and slot cap resolution. Phase answers "am I allowed to enter?",
  governor sets base leverage, vote can increase it for remaining chunks.
- Loosened SUB entry gates so orange/green setups fill more often: funnel min_score
  3 -> 2, funnel core flags reduced to candle only, max_chase_atr 1.8 -> 6.0,
  min volume $10M -> $2M.

## v14.10.239 — dedupe SUB TP1 partial-close block; confirm params master config

- Removed duplicated TP1 partial-close / BE / runner slot-update block in
  `_manage_sub_market_slots` that ran the slot state update (and `_save_sub_market_slots`)
  twice on every TP1 hit.
- Confirmed SUB exit ladder (SL/TP hit detection, BE at 90% of TP1, candle-structure
  trailing stop, TP1 50% partial close -> runner to TP2) now runs for all sub-market
  slots (type="sub"), not only swing slots.
- Confirmed `_sub_market_config()` JSON is the master config: env defaults are loaded
  first, then `cfg.update(saved)` from `live/strategy_pool/sub_market_config.json`
  (`sl_pct=5.0, tp_pct=5.0`, so TP1==SL). `_sub_market_geometry()` enforces tp>=sl.
- Confirmed `_close_sub_market_slot()` detects an already-flat exchange position
  (manual market close) and clears the slot without sending a stray reduceOnly.

## v14.10.240 — KDJ big-move recognition (2-rule continuation), both sides

- Short (bear continuation): Rule 1 big move = steep falling J slope (<= -1.5)
  from any height recognizes momentum from small J; Rule 2 fallback = existing
  peak rollover / J>=50 falling. Short requires `not bear_exhaustion`.
- Long (bull continuation): Rule 1 big move = steep rising J slope (>= 1.5)
  from any height; Rule 2 fallback = J<=50 rising / J<=20 rebounding. Long
  requires `not bull_exhaustion`.
- Added to `traffic_kdj_context` (timeframe_features.py) and the long path in
  `_phase_sequence_for_side` (slot_engine.py). This unblocks SUB shorts where
  J was falling but under the old J>=50 floor (e.g. NVDA J=26.3, XAG J=35.0).

## v14.10.241 — fix orphaned SOL position left after SL close

- `manage_slot_exits` now runs `_reconcile_all_market_orders()` even when there
  are no occupied slots. Previously it returned early, so an orphaned exchange
  position (e.g. residual after a partial SL/TP close) was never closed while
  the UI showed no open trade.
- `_monitor_market_ladder` skips rungs once the slot's stop is already breached,
  so the bot no longer adds size after price crosses the SL (which deepened the
  SOL short and caused slot.size vs exchange-size drift).
- `close_slot` closes the FULL exchange-side quantity when the slot is the last
  standing slot for its side, preventing residual orphan contracts when tracked
  `slot.size` drifted below the real exchange position.

## v14.10.242 — honor configured tp_pct (params master, stop forcing TP1 == SL)

- Entry path (`live/slot_engine.py`): replaced hard `tp_pct = sl_pct` override
  with the configured `tp_pct` (clamped 0.1..50). `_configured_tp` was read but
  never used, so params tp_pct was always ignored.
- Repair block in `_manage_sub_market_slots`: use `cfg["tp_pct"]` (fallback SL
  only when unset) instead of forcing `tp_pct = sl_pct`.
- TP1 still equals SL naturally when the config sets `tp_pct == sl_pct`; when
  set differently, the bot now respects the params value.

## v14.10.243 — params master for fixed SL; SUB SL/TP1 aligned to 2%

- Main fixed SL now resolves from the Parameters `SL/TP1 MIN %` value
  (`governor_config.entry_min_sl_pct`) unless an explicit
  `ENTRY_FIXED_SL_PCT` environment override is set. Previously it defaulted
  to a hardcoded 5%, so a 2% params setting still produced 5% stops.
- Runtime `sub_market_config.json` aligned to `sl_pct=2.0`, `tp_pct=2.0`
  (TP1 == SL), matching the 2% params setting; TP2 runner remains 10%.
- Added regression coverage for master params SL resolution.

## v14.10.248 — preserve main-01 LONG_ONLY slot on dashboard (dual layout)

- `live/slot_engine.py::_init_shared_slots()` no longer removes the dedicated
  `LONG_ONLY` slot when `SLOT_LAYOUT` is `dual` (default). Previously the pure
  hedge-mode cleanup popped every `LONG_ONLY` slot, so `main-01` vanished from
  `self.slots` and the Textual Board showed only `main-02`.
- `main-01` (LONG_ONLY, 3x, 10% budget) and `main-02` (SHORT_ONLY, 5x, 30% budget)
  now both appear on the slot ledger as `MAIN-01` / `MAIN-02`. Each side picks
  independently by score; longs and shorts can coexist.
- Budget/leverage per slot remain sourced from `live/strategy_pool/master.json`
  (`main_slots`), the operator-configurable params master.

## v14.10.249 — Governor PARAMS: SL/TP + main slot budget/leverage entries

- `live/tui/app.py` — added `SUB SL %`, `SUB TP1 %`, `SUB TP2 % (runner)` input rows to
  the Governor PARAMS screen; values save to `sub_market_config.json` (`sl_pct`,
  `tp_pct`, `tp2_pct`), which the engine reads as the master config for TP1/TP2/SL.
- Added `MAIN-01 BUDGET %`, `MAIN-01 LEVERAGE`, `MAIN-02 BUDGET %`,
  `MAIN-02 LEVERAGE` entries (read from `master.json` `main_slots`).
- `live/slot_engine.py` — new `master_config_save` socket action writes
  `main_slots` (budget_pct/max_lev) back to `live/strategy_pool/master.json`
  with validation; TUI `_save_governor_config` sends it. Restart engine to apply
  main-slot budget/leverage changes.

## v14.10.250 — live trade lookup covers all trades (main + sub)

- `for_improvement/slot_engine.py` — trade lookup records are now kind-tagged
  (`main` / `sub`); added `_remember_trade_record`, startup reconciliation that
  prunes records whose exchange position is gone and backfills main slots, and
  market-aware orphan matching plus generalized flat-verification helpers.
- `live/slot_engine.py` — SUB-11/12/13 entries (and every ladder-chunk order
  id) are recorded in the same lookup and refreshed on chunk/resize changes.
  Sub close paths only forget a record after the exchange position is confirmed
  flat (`trade_keep_live_position` otherwise). Startup now repopulates lookup
  records for all persisted open sub sleeves and clears stale ones.
- Fixes the empty `trade_lookup` after restarts so orphan re-adoption works for
  XAU/ORCL/etc. sub positions as well as SOL main slots.

## v14.10.251 — lookup fallback for main trades missing saved order id

- `for_improvement/slot_engine.py` — main lookup records now use a synthetic
  `main-slot-<n>-<market>` key when a restored slot has no persisted
  `order_id`, so every open main trade is present in the lookup table.
- `_verify_and_forget_live_trade` now clears all main records for the slot
  (including synthetic keys) only after the exchange position is confirmed
  flat; real order-id records replace any synthetic key for the same slot.

## v14.10.252 — stop premature exits (daily guard loop + residue scope)

- Root cause of the churn: `_check_daily_pnl_rest` set `daily_pnl_rest` on
  ANY tiny winning trade (pnl_pct <= 1%), and `manage_slot_exits` then called
  `_close_all_for_daily_pnl_rest` every tick. For SUB sleeves that only marked
  them `closing` without sending an exchange close, so the residue cleaner
  flattened the live positions and the sniper re-opened them every ~2 minutes
  (also previously cleared SOL main positions).
- Daily target now triggers rest only when `daily_realized_pnl >= target`
  (1% of equity + unmet carryover). Reaching the target blocks NEW entries
  (MAIN and SUB) for the rest of the UTC day and only tightens in-profit stops;
  open trades are never force-closed early.
- Daily carryover fixed: unmet target rolls forward as a cumulative shortfall
  instead of double-counting/compounding.
- SUB stop tightening now uses each sleeve's own `mark_price` (was using the
  main market price, which could move a SUB stop to the wrong side of entry).
- Residue cleaner now only clears markets in the scanned/configured SUB
  universe, treats `open` and `closing` slots as tracked, and always protects
  the main market (`self.market` + `DEFAULT_MARKET`). Closing-status slots are
  no longer cleared when the position fetch fails.
- `_close_all_for_daily_pnl_rest` (unused by the exit loop) now closes SUB
  sleeves through `_close_sub_market_slot` so an exchange close is always sent.

## v14.10.253 — enforce SUB 24h volume gate

- `live/slot_engine.py` — the `sub_market_min_volume_usdt` ($10M) gate is now
  enforced in candidate selection, not just logged as a warning. Low-volume
  markets (e.g. PEPE reporting $3 24h volume) no longer open positions that
  were immediately closed by the slippage guard, eliminating that retry churn.

## v14.10.254 — persist daily PnL target carryover across restarts

- Daily target rule: 1% of equity per UTC day; if the day's target is not
  gained, the unmet shortfall is added to the next day's target (cumulative,
  linear — no compounding).
- `daily_pnl_carryover_pct` is now saved in `bot_statistics.json`, and
  `live/slot_engine.py::_restore_daily_pnl_state()` restores same-day realized
  PnL/carryover after a restart or rolls the unmet target forward if the UTC
  day changed while the bot was down.
- No exit-behavior change: daily target only blocks NEW entries; open trades
  are never force-closed early.

## v14.10.255 — book exchange-side exits + live-market position lookup table

- Added a live-market position lookup table (`_live_market_positions`, keyed
  `MARKET|side`) refreshed from each `fetch_positions` snapshot, plus a
  persistent closed-trade table (`_live_market_closes`, persisted to
  `live_market_lookup.json`) holding real exit price, gross/net PnL and fees
  from Gate.io closed-position history.
- Fixed the SUB `already_flat` early-return in `_close_sub_market_slot`: an
  exchange-side stop or manual close now looks up the real exchange close
  (exit price + realized PnL) and books it via the shared
  `_book_sub_market_close` helper — journaled, added to `daily_realized_pnl`,
  governor-recorded and routed through `_check_daily_pnl_rest`. Previously the
  slot was cleared and the PnL was silently reported as $0.
- Extracted `_book_sub_market_close` so the reduceOnly close path and the
  already-flat path book PnL identically (no drift between MAIN and SUB).

## v14.10.256 — ATR-based SL/TP + adaptive smaller entry + auto-scaled ladder (main + sub)

- SUB (`live/slot_engine.py`): SL/TP now supports `sl_mode=atr_based` (default `fixed_pct`) sizing the stop from ATR14 on `sl_atr_tf` (default 4h) so stops widen in volatile alt/meme moves and tighten in calm markets; TP1 always equals SL distance (1R). TP2 runner unchanged.
- SUB entry sizing: base `risk_pct` lowered to 0.5%; in `risk_mode=adaptive` size scales down vs `risk_vol_ref_pct` when current ATR% exceeds reference, so a wide stop never forces an oversized position.
- SUB ladder: band width + min step scale with ATR% (`vol_scale` clamp 0.5–2.0x), so chunk count auto-adjusts (`band_width / min_step`) — fewer, wider rungs in fast alt/meme moves; tighter in calm markets.
- Main (`for_improvement/slot_engine.py`): entry effective leverage scales down by vol factor when ATR% exceeds 2% reference, keeping entry patient and risk constant in volatile markets. Main SL/TP already ATR-based with TP1=1R.

## v14.10.257 — fully autonomous (params removed as master config)

- SUB engine defaults to `sl_mode=atr_based` (ATR14 on 4h, TP1 == SL 1R) and
  `autonomous_mode=on`: SL/TP, leverage (governor + vol scale), entry risk
  (0.5% base, scaled by ATR vs ref), and ladder range/chunks auto-computed
  from market data — no hardcoded % to tune.
- TUI params form converted to informational/read-only under autonomous mode
  (MAIN + SUB budget, leverage, SL%, TP1%, ATR stop mult disabled).
- Main entry leverage vol-scaled (ATR% vs 2% ref) for patient sizing in
  volatile markets.

## v14.10.258 — LOGS tab added to Textual Board

- Added a read-only "📋 LOGS" tab next to PARAMS in the Textual Board (`live/tui/app.py`).
- Tails the last 40 lines of `logs/sub_debug.log` (honours `LOG_DIR` env) so the
  operator can watch `NO_CANDIDATE` / `REACHES_CANDIDATE_FOR` / `FUNNEL_FAIL` /
  `SUB_VOLUME_*` and exit-ladder traces without leaving the board.
- Renders fail-open: if the log can't be read it shows a neutral message.

## v14.10.259 — fix Textual params crash (autonomous var ordering)

- Fixed `NameError: autonomous` when opening the PARAMS tab: `autonomous_mode`
  flag is now defined before the MAIN/SUB input widgets reference it, and the
  duplicate definition was removed. Board no longer crashes on entering params.

## v14.10.260 — 2027-01-02
- FIX: Textual Board PARAMS dialog no longer crashes on render (`autonomous`/`direction_value` defined before first `disabled=autonomous` reference)
- FIX: Removed duplicated MAIN TRADE DIRECTION / EXECUTION / LADDER knob blocks (duplicate widget IDs)
- FIX: Disabled all remaining manual knobs under autonomous mode (19 SUB knobs + BOT MARKET + governor tier min WR/min trades inputs) so the bot is fully hands-off
- py_compile clean; __pycache__ cleared both sides

## v14.10.261 — 2027-01-02
- FIX: Sub-market orphan position adoption — if a SUB slot is 'open' but
  entry_price/size are 0.0 (ghost slot), the engine now reads the real
  entry price/size from exchange positions via _live_market_position_for
  and adopts the position, repairing SL/TP/TP2/BE levels so management
  resumes instead of firing stop_loss with entry: 0.0
- FIX: Truly orphaned slots (no exchange position, no entry data) are
  cleared and returned to the free pool
- Logs as [SUB ORPHAN ADOPT] / [SUB ORPHAN CLEAR], traces as sub_orphan_adopt
- Addresses 10 of 11 traced stop_loss events that had entry: 0.0, sl: 0.0

## v14.10.262 — 2027-01-02
- RULE: Duplicate position checking added to both MAIN and SUB entry paths
  - MAIN slots (`allocate_and_enter`): blocks same market+side already open in another slot
  - SUB sleeves (`sub_market_open_slot`): blocks same market+side already open in another sleeve
  - Logs as `[SUB] Entry Blocked: duplicate position` / traces as `duplicate_position_reject`
  - Counter: `entry_dup_blocks`
- Fix: Added missing `long_trade_history`, `short_trade_history`, `MAX_TRADE_HISTORY`,
  `master_stop_order_id`, `master_stop_price` attributes to base engine `__init__`
  (resolves `AttributeError` on persistent state save/load)
- py_compile clean on both files; __pycache__ cleared

## v14.10.263 — 2027-01-02
- FIX: `_independent_entry_keys()` now returns {"PRICE_REACTION"} instead of empty set
  - PRICE_REACTION bypasses the funnel timing gate (was blocked by early return when
    traffic_gate_owned=True but funnel not strict 4-4 / relaxed)
  - PRICE_REACTION bypasses 15-minute same-strategy re-entry cooldown
  - Root cause of "no eligible long or short entry": decision_trace.jsonl had not
    been written since 2026-12-26 (zero entries attempted) because the early return
    blocked ALL trigger generation when traffic passed but funnel was only 3/4
- py_compile clean; __pycache__ cleared

## v14.10.264 — 2027-01-02
- RULE: 1m candle funnel no longer blocks entries
  - `block_relaxed` now allows entries when sweep+volume+m15 all pass (3/4)
  - even without the 1m candle rejection/engulfing flag
  - The 1m candle is still scored and displayed but is not a blocking condition
  - Strict 4-4 still requires all 4 flags including candle
- py_compile clean; __pycache__ cleared

## v14.10.265 — 2027-01-02
- FIX: `has_free_short_slot()` excluded ALL reserved slots, blocking SHORT_ONLY
  main slots from accepting short entries. Removed `not s.reserved_for` from
  the check — a SHORT_ONLY slot IS a free short slot. MAIN-02 can now accept
  short entries.
- Combined with v14.10.264 (1m candle no longer blocks when sweep+volume+m15
  pass), entries should now fire on relaxed funnel (3/4) for MAIN slots.
- py_compile clean; __pycache__ cleared

## v14.10.266 — 2027-01-02
- RULE: Any 3 of 4 funnel flags allows relaxed entries (not just sweep+volume+m15)
  - `block_relaxed` now checks `sum(funnel flags) < 3` instead of requiring
    specific flag combinations
    - Candle+sweep+m15 without volume → relaxed entries allowed
    - Candle+volume+m15 without sweep → relaxed entries allowed
    - Sweep+volume+m15 without candle → relaxed entries allowed
    - All 4 → strict entries (full leverage)
  - Only 0/4 or 1/4 blocks relaxed entries (when BLOCK_RELAXED_ENTRIES=true)
- Combined fixes:
  - 1m candle no longer blocks (any 3 of 4 passes)
  - SHORT_ONLY main slot can accept short entries
  - PRICE_REACTION independent entry bypasses funnel gate
  - Orphan position adoption stops ghost stop_loss bleed
  - Duplicate position checking (MAIN + SUB)
- py_compile clean; __pycache__ cleared

## v14.10.267 — 2027-01-02
- RULE: 1m candle must never block funnel entries (hardened)
  - `BLOCK_RELAXED_ENTRIES` now defaults to `true`
  - `block_relaxed` excludes the 1m candle flag: relaxed entries now need
    only 2 of {sweep, volume, m15}; candle is a bonus flag, never a blocker
  - Sub-market funnel core flags changed from `candle,volume,trend` to
    `volume,trend`, and `min_score` default lowered 3 -> 2
- FIX (critical): live `select_conviction_slot()` override was missing the
  `direction` parameter added to the base engine for dual slots. Every
  main-loop dispatch raised `TypeError: unexpected keyword argument
  'direction'`; now accepts and forwards `direction` to super().
- FIX: deploy validation in connect.sh updated for the 2-slot dual layout
  (LONG_ONLY tier5 / SHORT_ONLY tier1, budgets 0.1/0.3 from master.json)
  and `get_remote_version` uses `ssh -n` so it doesn't eat piped stdin.
- py_compile clean; __pycache__ cleared

## v14.10.268 — 2027-01-02
- FIX: main dispatch is now direction-aware for slot routing
  - signal side comes from `_strat_entry_meta[strat]["side"]` (default short)
  - `select_conviction_slot(..., direction=<real side>)` so LONG signals route
    to the LONG_ONLY slot and SHORT signals route to the SHORT_ONLY slot
  - slot reservation check uses `_slot_reserved_opposite` (LONG_ONLY/SHORT_ONLY)
  - `has_free_slot_for(direction)` replaces the short-only free check
  - direction threaded through `_dispatch_first_fill` and `_preempt_and_enter`
- FIX: live `_slot_reserved_opposite` honours `reserved_for` directly
  (live keeps `is_long_slot` False for the legacy long_bull overlay)
- FIX: base `_dispatch_first_fill`/`_preempt_and_enter` pass `anchor_low` and
  `direction` as keywords; the live `allocate_and_enter` override has
  `direction` as its 5th positional param, so the old 5-positional call sent
  `anchor_low` into `direction` (broke non-plugin builtin entries).
- py_compile clean; focused routing tests 15/15 pass; __pycache__ cleared
