# Manual Cached-Data Replay — Lessons

Scope: discretionary SOL/USDT replay on `SOL_USDT_1m_1year.csv`, no bot engine
imports or order logic. Fees are modeled at 0.05% per side and risk at 1% of
equity per trade.

## First pass (12h decisions, 2026-11-15 to 2026-11-24)

Result: 3 meaningful trades, +0.54% net, PF ~1.30, max realized drawdown ~1.04%.
The sample is too small to infer an edge, but the failure modes were clear.

### Rules learned

1. **Wait for the relief rally to fail.** The profitable short came from a
   failed bounce near 75.78 with bearish 4h structure, not from chasing the
   initial crash.
2. **Oversold is not a short trigger.** Shorting near support after a
   capitulation candle has poor reward/risk; wait for a bounce into supply.
3. **Require 4h confirmation.** Prefer 4h price below EMA20/EMA50 with
   `-DI > +DI` and falling ADX or a confirmed lower high. Avoid shorting while
   `+DI` is rising and price is reclaiming EMA20.
4. **Respect higher-timeframe supply.** The spike to 78.48 was rejected at the
   daily EMA20, which produced the strongest continuation signal.
5. **Invalidation exits beat waiting for the hard stop.** Close or tighten when
   price reclaims the prior swing high or 4h EMA20; keep the hard stop for
   gap/disaster protection.
6. **Let the runner work.** TP1 at structure, move to break-even, and target a
   structural lower low. One ~2.3R winner covered two losses.
7. **Do not enter before rejection confirmation.** Being near resistance is not
   enough; require a failed reclaim or bearish 4h close.
8. **Use an event-driven cadence.** A fixed 12h decision interval misses the
   actual trigger and invalidation candles; replay on 4h closes or trigger
   events.
9. **Validate cache coverage.** `SOL_USDT_1m_1year.csv` ends at
   `2026-11-24 00:00 UTC`; any later replay window is truncated and must be
   flagged rather than silently reported as complete.

### Bot implications

- Add a relief-rally rejection gate: 4h bearish regime + lower high + failed
  reclaim of EMA20/EMA50.
- Add early thesis invalidation on a 4h close above the prior swing high or
  relevant EMA, separate from the hard stop.
- Keep TP1 → BE → structural runner exits; avoid chasing shorts at daily
  oversold support.

## Second pass (4h decisions, same cached window)

Applied the first-pass rules at 4h resolution: 0 wins, 4 losses, equity
`$10,000 -> $9,738.23` (`-2.62%`), max drawdown `2.62%`. Trades:

| Entry | Exit | Result | Main cause |
|---|---:|---:|---|
| 11-15 16:00 short 71.24 | 73.35 stop | -$92.31 | Shorted an early minor rejection while the larger relief rally was still unfolding |
| 11-17 16:00 short 72.47 | 74.65 stop | -$102.31 | Same issue: shorted before the final squeeze into major HTF supply |
| 11-18 16:00 short 73.49 | 74.24 manual | -$33.45 | Exited on a marginal 4h EMA20 reclaim; a structural stop above 75.78 would have survived and later reached target |
| 11-22 00:00 short 70.31 | 70.65 manual | -$33.70 | Choppy mid-range entry; exited on EMA20 reclaim, which was correct risk control |

### Revised rules after the second pass

1. **Short supply, not minor rejection.** Do not short a bounce that is still far
   below the 4h EMA50 and daily EMA20. Wait for price to reach a major HTF supply
   zone, then require a 4h bearish rejection/engulfing and a lower high.
2. **Daily oversold + strong bear ADX can precede a violent squeeze.** Extreme
   daily RSI plus `-DI` dominance is not continuation confirmation. Let the
   relief rally mature and normalize before shorting.
3. **Invalidation must be structural.** A 4h close above the prior major swing
   high or 4h EMA50 is thesis invalidation. A marginal 4h EMA20 reclaim is not
   enough to abandon a swing short; use the hard stop for protection instead.
4. **Do not enter mid-range.** Trade from the edge of a range or after a clear
   breakdown/retest, not while price oscillates around the 4h EMA20.
5. **Stops must respect volatility.** Keep the stop beyond the structural swing
   high and roughly at least 1x 4h ATR; tight stops create noise stops and
   oversized notional for the same dollar risk.
6. **Do not force a trade near the end of the data window.** The final 4h
   breakdown at 11-23 20:00 was a valid-looking reversal, but only one bar
   remained, so standing aside was correct.
7. **The first pass result was mostly luck of holding one winner.** The second
   pass shows the process was not yet robust. More historical windows and a
   rule that survives multiple regimes are required before promoting anything.

### Refined bot hypothesis

The bot should distinguish:

- **Setup context**: daily bearish, price at major HTF supply after a mature
  relief rally, daily RSI no longer at capitulation extremes.
- **Trigger**: 4h lower high plus bearish engulfing/rejection at supply.
- **Protection**: structural stop above the major swing high (≥1x 4h ATR).
- **Invalidation**: 4h close above the major swing high or 4h EMA50, not a minor
  EMA20 touch.
- **Exit ladder**: TP1 at structural support, move runner to BE, target the next
  lower structural low; do not micro-manage before the thesis actually breaks.

## Third pass — pre-registered rule set

The second pass showed that tightening the exit too far caused whipsaw exits,
while shorting every minor lower high caused early entries. The third pass uses
one stricter rule set before looking at outcomes:

1. **Only trade a major swing-high failure.** Wait for price to test a prior
   multi-day swing high or clear HTF supply. Minor lower highs inside a relief
   rally are ignored.
2. **Require bearish confirmation after the failure.** Prefer a 4h close back
   below 4h EMA20/EMA50 with `-DI > +DI` and ADX above ~25. Skip low-ADX chop.
3. **Use a structural stop.** Place it above the failed major swing high with
   at least ~1x 4h ATR of room; do not use a minor lower high as the stop.
4. **Invalidation is structural.** A 4h close above the failed major swing high
   or 4h EMA50 invalidates the trade. A marginal 4h EMA20 reclaim does not.
5. **No mid-range entries.** Enter near the edge after rejection or after a
   breakdown/retest, never while price chops around the 4h EMA20.
6. **No forced trades.** If fewer than ~8 hours remain in the cache, or there is
   no room to reach TP1, stand aside.
7. **One position at a time.** TP1 at structural support, move runner to BE,
   then target the next lower structural low.

Success in this pass is **process compliance**, not forcing PnL. A zero-trade or
single-trade result is acceptable if the setup is not present.

## Third pass result (frozen rules, same cached window)

Result: **1 trade, +2.00%**, equity `$10,000 -> $10,199.76`. Realized loss: 0.
The trade had a maximum unrealized excursion of roughly `-$59` before working.

| Entry | Exits | Result | Process check |
|---|---:|---:|---|
| 11-18 16:00 short `73.49`, stop `76.00` | TP1 `69.80`, runner BE, TP2 `67.00` | `+$199.76` (+2.00%) | Entered after the major `75.78` swing-high failure; ignored minor EMA20 reclaims; skipped the late `11-23 20:00` reversal because less than 8h of data remained |

What the third pass did correctly:

- Skipped the `11-15` and `11-17` minor lower highs that caused the second-pass
  losses.
- Waited for the failed test of the major `75.78` high and a 4h close below
  EMA20 before entering.
- Held through the `11-19` 4h EMA20 reclaims instead of exiting early; the
  structural stop above `75.78` was never hit.
- Took 50% at TP1, moved the runner to break-even, and let it reach TP2.
- Did not force a trade on the final 4h breakdown because the cache ended only
  four hours later.

Caveat: this is still the same window used to refine the rules, with only one
trade. It is process evidence, not out-of-sample proof. The next loop must keep
these rules frozen and replay a separate cached window before changing anything.

## Loop protocol

1. State the rules before the replay.
2. Replay sequentially from cached snapshots with no bot/strategy engine.
3. Record every decision and the result.
4. Change at most one rule if the failure is repeatable.
5. Freeze the rules and validate on a separate cached window.
6. Only promote a rule to bot work after it survives multiple windows/regimes.

## Fourth pass — out-of-sample cached window

Window: `2026-08-15 00:00` → `2026-08-24 00:00 UTC`, 4h decisions. The third-pass
rules were kept frozen before starting this replay.

Result: **0 trades, 0.00%**, equity unchanged at `$10,000`. No stop or fee was
incurred.

What happened:

- The market broke out from the mid-70s and ran almost vertically from `77` to
  `102.74`, creating a sequence of higher highs and a strongly bullish 4h trend.
- The short-only process correctly refused to fade the advance while 4h closes
  stayed above the EMA20 and `+DI` dominated.
- After the `102.74` blow-off, price reversed sharply and made lower highs, but
  the lowest 4h close during the remaining window was `92.49` versus a 4h EMA20
  near `90.41`. The required 4h close below EMA20 and bearish DI confirmation
  never occurred.
- The `102.74 → 87.72` wick was violent, but entering before the frozen
  confirmation would have been a guess, not a rule-based trade.

Assessment:

- **Process passed:** standing aside avoided shorting a parabolic bull move and
  avoided chasing the first reversal candle.
- **Limitation observed:** a fast parabolic advance pushes the 4h EMA20 very far
  below price. Waiting for a 4h close below it can miss most of a violent
  reversal. This is a hypothesis for a future rule comparison, not a reason to
  alter the frozen rules from a single window.
- **No rule changed:** one window is insufficient evidence to relax
  confirmation. Keep the rules frozen for another non-overlapping window and
  compare whether the slow-confirmation issue repeats.

## Fifth pass — out-of-sample cached window

Window: `2026-05-10 00:00` → `2026-05-19 00:00 UTC`, 4h decisions. The same
third-pass rules were kept frozen before starting this replay.

Result: **2 positions taken, -0.09% net**, equity `$10,000.00 -> $9,991.18`.
The final runner was still open at the window boundary and was marked to market
at `85.38`; it had not reached TP2.

| Entry | Management | Result | Process check |
|---|---:|---:|---|
| 05-13 16:00 short `90.43`, SL `98.60`, TP1 `87.60`, TP2 `81.40` | 4h closed `93.16` above EMA50 on 05-14 16:00; closed manually | `-$34.43` (-0.34%) | Valid breakdown after the `98.41` high failed; small loss because structural invalidation happened well before the hard stop |
| 05-15 16:00 short `89.04`, same stop/targets | TP1 hit 05-16 07:11 at `87.60` (+`$7.03`), runner moved to BE; final mark `85.38` | runner `+$18.58`; total `+$25.61` | Re-entry after price closed back below both 4h EMAs with `-DI > +DI`; TP2 at `81.40` was not reached before the window ended |

What happened:

- The first entry worked immediately, but a sharp two-bar bounce reclaimed the
  4h EMA50 (`92.01`). The frozen structural invalidation closed the trade at
  `93.16` for a small loss rather than letting it run to the `98.60` hard stop.
- The second entry came only after the 4h close crossed back below both EMAs
  with bearish DI. Price declined to `83.50`, filled TP1 at `87.60`, and kept
  the runner above break-even, but the window ended before the `81.40` target.
- At `05-15 08:00`, price was already below both 4h EMAs with `-DI 27.0` vs
  `+DI 18.4`, but ADX was `24.5`. At `12:00` it was `24.1`. Waiting for ADX to
  reach `25.0` delayed entry from roughly `91.6` to `89.04`, worsening the
  stop-to-target distance.
- The structural stop at `98.60` remained far from the entry after the trend
  had already traveled; active 4h EMA50 invalidation was therefore the real
  risk control.

Assessment:

- **Process passed:** the invalidation rule prevented a large loss; TP1 and the
  break-even runner protected the second position while allowing it to trend.
- **Lesson 1:** a fixed hard stop above the major swing high can become too far
  away late in a move. Position sizing protects account risk, but active
  structural invalidation is essential for reasonable loss size.
- **Lesson 2:** using ADX `~25` as a hard entry gate delayed an otherwise valid
  EMA50 breakdown. Test an ADX regime requirement (for example, ADX above 20
  and not falling) rather than a single hard threshold on a future window.
- **Lesson 3:** a nine-day window can end before a multi-day runner reaches a
  deep target. Measure open-runner marks separately from completed trades.
- **No rule changed:** these are single-window observations. Keep the rules
  frozen until a second window repeats the ADX-delay or late-stop problem.

## Multi-block manual loop — 4 blocks × 3 passes

No V14 bot or strategy engine was used. Each pass used a causal 4h data
worksheet and an execution-only ledger for trades chosen manually. Protocol:
replay one 9-day block three times, changing at most one rule per pass, then
skip the next 9 days and move to the next block.

### Results

| 9-day block | Loop 1 | Loop 2 | Loop 3 | Best pass | Main change tested |
|---|---:|---:|---:|---:|---|
| `2026-05-10 -> 2026-05-19` | `-0.09%` | `+0.37%` | `+0.72%` | `+0.72%` | ADX `25 -> 20`; then TP1/risk `>=0.50` |
| `2026-05-28 -> 2026-06-06` | `+0.79%` | `+1.05%` | `+1.35%` | `+1.35%` | ADX `20 -> 15`; then wait for lower-high retest |
| `2026-06-15 -> 2026-06-24` | `0.00%` | `-0.06%` | `0.00%` | `0.00%` | TP1/risk `0.50 -> 0.25`; then add 24h window floor |
| `2026-07-03 -> 2026-07-12` | `0.00%` | `0.00%` | `+0.21%` | `+0.21%` | ADX `20 -> 15`; then TP1/risk `0.50 -> 0.25` |

Skipped periods: `2026-05-19 -> 2026-05-28`, `2026-06-06 -> 2026-06-15`,
and `2026-06-24 -> 2026-07-03` (9 days each).

### Trade details

- **Block A, Loop 1:** `05-13 16:00` short `90.43`, invalidated above EMA50 at
  `93.16` for `-$34.43`; re-entered `05-15 16:00` at `89.04`, TP1 `87.60`, runner
  marked `85.38` for `+$25.61`.
- **Block A, Loop 2:** ADX `>=20` allowed `05-15 08:00` entry at `91.61`; TP1
  filled and runner marked `85.38`, net `+$71.44`.
- **Block A, Loop 3:** requiring TP1/risk `>=0.50` skipped the poor first entry;
  the `91.61` entry netted `+$71.94`.
- **Block B, Loop 1:** `05-29 16:00` short `82.58`, stop `86.40`, TP1 `80.00`,
  TP2 `78.96`; both targets filled for `+$78.80`.
- **Block B, Loop 2:** ADX `>=15` added a `05-28 00:00` entry at `82.43`; TP1
  filled, runner stopped at BE (`+$25.84`), then the `05-29 16:00` re-entry made
  `+$79.10`; net `+1.05%`.
- **Block B, Loop 3:** waiting for the lower-high retest produced a `05-31 16:00`
  entry at `81.88`, stop `83.60`, TP1 `80.00`, TP2 `78.96`; net `+$134.75`
  (`+1.35%`).
- **Block C:** short-only rules stood aside during a strong bullish rebound.
  Lowering TP1/risk to `0.25` allowed a late `06-23 12:00` short at `69.33` that
  was marked at `69.70` for `-$6.29`; the 24h floor removed that late entry.
- **Block D:** another strong bullish regime. Loop 1 and Loop 2 produced no
  qualifying shorts. Loop 3 allowed a late `07-10 16:00` short at `78.15`, marked
  at `76.79` for `+$21.16` without reaching TP1.

### What the 12 passes taught

1. **Wait for the retest.** In Block B, entering on the first EMA50 breakdown
   made `+0.79%`, while waiting for the lower-high rollover made `+1.35%`. The
   retest gave a tighter structural stop and better R:R.
2. **ADX `>=20` was the best compromise.** Lowering to `15` produced earlier
   entries, but also premature TP1 hits and BE stop-outs. ADX `25` delayed valid
   entries too much.
3. **TP1/risk `>=0.50` prevented poor trades.** When lowered to `0.25`, the system
   took late, marginal trades with little or no room to TP1.
4. **No-trade output is a valid result.** In Blocks C and D the market was in a
   strong bullish rebound. Short-only rules correctly stayed flat instead of
   forcing countertrend entries.
5. **Scan every 4h bar in sequence.** Missing an earlier qualifying close changed
   the entry by hours and materially changed the result. Manual review must check
   each decision row, not just obvious breakdown candles.
6. **4h EMA50 close invalidation is essential.** It kept the initial loss small
   even when the structural hard stop above the major high was far away.

### Consolidated manual rulebook after 12 passes

1. Trade **short only** for now; stand aside during confirmed bullish regimes.
2. Identify a failed multi-day swing high or clear HTF supply.
3. Prefer the **lower-high retest/rejection**, not the first EMA50 breakdown.
4. Entry requires a 4h close below both EMA20 and EMA50, `-DI > +DI`, and
   ADX `>= 20`.
5. Stop beyond the failed major swing high with at least ~1x 4h ATR of room.
6. Exit early on a **4h close above EMA50**, even if the hard stop is untouched.
7. TP1 at the nearest major prior support; require TP1 distance at least `0.5x`
   the stop distance. Move the runner to BE, then target the next lower
   structural low.
8. Skip entries with fewer than ~24h left in a finite test window, or when the
   nearest structural TP1 is too close relative to risk.
9. One position at a time; re-enter only after a fresh lower-high failure.

## Fixed 5% TP1/SL manual loop — 7 blocks × 3 passes

The user fixed the manual-learning bracket at **5% price change for TP1 and
5% for SL** (1:1), short-only. The runner may use a level already printed before
entry or a fixed 10% target after TP1 moves to break-even. A trade may also be
closed manually while positive even when TP1 has not printed. No V14 bot,
strategy engine, or live order path was used; each pass used the causal 4h
worksheet and execution-only ledger.

### Results

| 9-day block | Loop 1 | Loop 2 | Loop 3 | Best pass | Main change tested |
|---|---:|---:|---:|---:|---|
| `2026-07-21 -> 2026-07-30` | `+0.12%` | `+0.83%` | `+0.52%` | `+0.83%` | first breakdown vs lower-high retest vs confirmation |
| `2026-08-08 -> 2026-08-17` | `+0.19%` | `+0.06%` | `+0.09%` | `+0.19%` | confirmed retest vs first breakdown vs ADX-19 early retest |
| `2026-08-26 -> 2026-09-04` | `-1.02%` | `+0.06%` | `+0.08%` | `+0.08%` | hold bracket vs two-bar and one-bar positive exits |
| `2026-09-13 -> 2026-09-22` | `-1.02%` | `-1.02%` | `+0.58%` | `+0.58%` | initial trigger vs early positive exit vs one-bar confirmation |
| `2026-10-01 -> 2026-10-10` | `+1.48%` | `+1.09%` | `+1.48%` | `+1.48%` | first breakdown vs lower-high retest vs repeated first-entry bracket |
| `2026-10-19 -> 2026-10-28` | `+0.74%` | `+0.26%` | `+0.77%` | `+0.77%` | full bracket vs early positive exit vs lower-high retest |
| `2026-11-06 -> 2026-11-15` | `+1.47%` | `+1.48%` | `+1.47%` | `+1.48%` | first breakdown vs lower-high retest vs repeated fixed-10% runner |

Skipped 9-day periods: `07-30 -> 08-08`, `08-17 -> 08-26`,
`09-04 -> 09-13`, `09-22 -> 10-01`, `10-10 -> 10-19`, and
`10-28 -> 11-06`.

### Trade details

- **Jul 21 block:** Loop 1 waited for a lower-high retest at `74.21` and closed
  at the window mark for `+$12.00`; Loop 2 entered the first `76.39` breakdown
  and reached TP1 for `+$83.13`; Loop 3 waited one bar at `75.74` for
  `+$51.95`. The 5% target needed the earlier entry to have time to work.
- **Aug 8 block:** Loop 1 used the first confirmed retest at `75.40` for
  `+$18.68`; Loop 2 used the first `74.93` breakdown for `+$6.26`; Loop 3
  relaxed ADX to 19 and entered at `75.02` for `+$8.65`. All were positive
  window marks, but none reached the 5% TP1.
- **Aug 26 block:** Loop 1 entered `99.85` and was later stopped at `104.84`
  for `-$101.85`. Loop 2 exited positive after two rising 4h closes for
  `+$6.41`; Loop 3 exited after one rising close for `+$8.41`. The market
  reversed strongly after an initial 2.5% decline.
- **Sep 13 block:** Loop 1 entered `99.83` and stopped at `104.82` for
  `-$101.85`; the early positive exit never triggered before that stop. Loop 3
  waited one confirmation bar, entered at `100.26`, which placed the 5% stop at
  `105.27` just above the prior `104.82` high, then closed positive at `97.26`
  for `+$57.73`. Entry timing and the fixed-percent stop must align with the
  prior swing high.
- **Oct 1 block:** Loop 1 entered `118.25`, filled TP1 and the 10% runner for
  `+$147.89`; Loop 2 waited for the lower-high retest at `116.30`, filled TP1,
  and marked the remaining runner for `+$108.96`; Loop 3 repeated the first
  entry and fixed-10% runner for `+$147.89`.
- **Oct 19 block:** Loop 1 entered `104.11`, survived a `109.20` spike just
  below the `109.32` stop, filled TP1, and marked the runner for `+$74.26`.
  Loop 2 exited early positive at `102.67` for only `+$25.53`. Loop 3 entered
  the `104.43` retest and made `+$77.41`.
- **Nov 6 block:** First breakdown at `89.34` filled TP1 and the 10% runner for
  `+$147.49`; the `84.84` retest made `+$147.54`; repeating the first entry
  and fixed-10% runner produced the same `+$147.49`.

### New lessons under the fixed 5% bracket

1. **The 5% target increases the value of early, valid entries.** In the July
   block the first breakdown had enough time to reach 5%, while later retests
   did not.
2. **A 5% stop must be checked against the nearest swing high.** In September,
   the first entry's 5% stop sat just below the prior high and was hit; the
   confirmed entry raised the stop above that high and survived.
3. **Early positive exits are defensive, not a replacement for the bracket.**
   They saved the August reversal, but in October they left substantial profit
   on the table.
4. **Use an invalidation-rebound exit only when the thesis actually breaks.**
   Arbitrary small-profit exits weaken expectancy when the runner can work.
5. **Strong trends pay the full 5% bracket.** In October and November, clean
   breakdowns filled TP1 and the fixed 10% runner; ADX persistence was more
   useful than waiting for a tighter retest.
6. **Use causal targets only.** An earlier draft used future swing lows as
   “structural” runners in a few passes. Those were look-ahead errors and were
   replaced with the fixed 10% runner; no forward information is allowed.

## Full-year fixed-cadence sweep — 20 blocks × 3 passes

This sweep starts after the 4h indicator warm-up (`2025-12-02`) and follows the
same protocol to the end of the cached year: **9 days on, 9 days skipped**, with
three manual short-only passes per active block. Every pass used a causal 4h
worksheet, the fixed **5% SL / 5% TP1** bracket, and a fixed **10% TP2** runner
unless explicitly noted. No bot, live engine, or forward-looking level was used.

Each active block is a **three-loop self-learning cycle**, not three unrelated
tests:

1. **Loop 1** applies the rulebook carried in from the previous active block.
2. After the replay, write down the structural failure or confirmation. Apply
   at most one lesson to the same nine days.
3. **Loop 2** replays the same nine days with that lesson. Record whether the
   change improved entry timing, stop survival, or runner retention.
4. Apply the second lesson and run **Loop 3** on the same nine days.
5. Consolidate only a repeatable lesson into the carried-forward rulebook, then
   skip the next nine days. The next active block is the forward test.

When all three loops reach the same result, the correct conclusion is usually
**retain the rule**, not invent a parameter change. Learning within a block is
in-sample by design; the nine-day skip and the next block are the guard against
memorising one window.

### Results

| Active 9-day block | Pass 1 | Pass 2 | Pass 3 | Best |
|---|---:|---:|---:|---:|
| `2025-12-02 -> 2025-12-11` | `+0.48%` | `+0.48%` | `+0.48%` | `+0.48%` |
| `2025-12-20 -> 2025-12-29` | `0.00%` | `-0.43%` | `0.00%` | `0.00%` |
| `2026-01-07 -> 2026-01-16` | `0.00%` | `0.00%` | `0.00%` | `0.00%` |
| `2026-01-25 -> 2026-02-03` | `+0.48%` | `+0.48%` | `+1.48%` | `+1.48%` |
| `2026-02-12 -> 2026-02-21` | `-1.02%` | `+0.76%` | `-1.02%` | `+0.76%` |
| `2026-03-02 -> 2026-03-11` | `+0.48%` | `+0.48%` | `+0.48%` | `+0.48%` |
| `2026-03-20 -> 2026-03-29` | `-1.02%` | `+1.31%` | `+0.03%` | `+1.31%` |
| `2026-04-07 -> 2026-04-16` | `-1.02%` | `0.00%` | `-0.01%` | `0.00%` |
| `2026-04-25 -> 2026-05-04` | `-0.44%` | `-0.23%` | `0.00%` | `0.00%` |
| `2026-05-13 -> 2026-05-22` | `+0.82%` | `+0.87%` | `+0.67%` | `+0.87%` |
| `2026-05-31 -> 2026-06-09` | `+1.48%` | `+1.48%` | `+1.48%` | `+1.48%` |
| `2026-06-18 -> 2026-06-27` | `-1.02%` | `-1.02%` | `+0.48%` | `+0.48%` |
| `2026-07-06 -> 2026-07-15` | `+0.59%` | `+0.53%` | `-0.55%` | `+0.59%` |
| `2026-07-24 -> 2026-08-02` | `+1.00%` | `+0.99%` | `+0.59%` | `+1.00%` |
| `2026-08-11 -> 2026-08-20` | `-1.02%` | `-1.02%` | `+0.19%` | `+0.19%` |
| `2026-08-29 -> 2026-09-07` | `-1.02%` | `+0.08%` | `0.00%` | `+0.08%` |
| `2026-09-16 -> 2026-09-25` | `-1.02%` | `-1.02%` | `0.00%` | `0.00%` |
| `2026-10-04 -> 2026-10-13` | `+1.48%` | `+1.48%` | `+0.95%` | `+1.48%` |
| `2026-10-22 -> 2026-10-31` | `+1.48%` | `+1.48%` | `+0.18%` | `+1.48%` |
| `2026-11-09 -> 2026-11-18` | `+1.47%` | `+1.48%` | `+1.48%` | `+1.48%` |

Skipped periods: `12-11 -> 12-20`, `12-29 -> 01-07`, `01-16 -> 01-25`,
`02-03 -> 02-12`, `02-21 -> 03-02`, `03-11 -> 03-20`, `03-29 -> 04-07`,
`04-16 -> 04-25`, `05-04 -> 05-13`, `05-22 -> 05-31`, `06-09 -> 06-18`,
`06-27 -> 07-06`, `07-15 -> 07-24`, `08-02 -> 08-11`, `08-20 -> 08-29`,
`09-07 -> 09-16`, `09-25 -> 10-04`, `10-13 -> 10-22`, `10-31 -> 11-09`, and
`11-18 -> 11-27` (the cache ends on `11-24`).

### Aggregate comparison

| Pass | Sum of 20 blocks | Average | Positive | Negative | Flat |
|---|---:|---:|---:|---:|---:|
| Pass 1 | `+2.18%` | `+0.11%` | 10 | 8 | 2 |
| Pass 2 | `+8.18%` | `+0.41%` | 13 | 5 | 2 |
| Pass 3 | `+6.91%` | `+0.35%` | 12 | 3 | 5 |

These are sums of isolated 9-day tests, not a compounded annual return. The
important result is the loss profile: pass 2 (one-bar confirmation) reduced the
negative-block count from 8 to 5, while pass 3 (late retest or no-chase rule)
reduced it to 3 but also missed more moves.

### Three-loop self-learning ledger

The recorded passes are organised below as the required learning sequence. The
triple in the first column is `Loop 1 / Loop 2 / Loop 3` net return.

| Active block | Market structure observed | Loop 1 → lesson | Loop 2 → lesson | Loop 3 → carried forward |
|---|---|---|---|---|
| `2025-12-02` (`+0.48/+0.48/+0.48`) | Spike to `146.91`, then failed supply and bear expansion | First post-spike breakdown reached TP1; the setup was valid | Replay confirmed the same target; small timing changes did not matter | Trade the failed supply test, not the vertical spike |
| `2025-12-20` (`0.00/-0.43/0.00`) | Low-ADX contracting range, `119.24–128.78` | Strict filter stayed flat; the range had no 5% edge | Relaxing ADX took a chop entry and lost; do not lower the regime gate in compression | No short below ADX 20 inside a narrow range |
| `2026-01-07` (`0.00/0.00/0.00`) | Choppy bullish recovery, higher-low base above `132.67` | Short filter refused to fade the base | A sharp wick did not create a lower high; wick alone is not reversal | Require a confirmed lower high and close below EMA50 before shorting |
| `2026-01-25` (`+0.48/+0.48/+1.48`) | Persistent bear trend, `128.34 → 95.95`, with normal counter-bounces | TP1 filled, then exact break-even lost the runner to a routine bounce | A retest variation repeated the same TP1-then-BE outcome; timing was not the defect | In a strong bear, give the post-TP1 counter-bounce a causal ATR buffer |
| `2026-02-12` (`-1.02/+0.76/-1.02`) | V-recovery from `76.60` to `91.26`, then fade | Shorting the first rebound hit the 5% stop; a rebound is not supply | Waiting for a lower high produced `+0.76%`; confirmation improves entry | Keep lower-high confirmation mandatory; do not fade the first V-bounce |
| `2026-03-02` (`+0.48/+0.48/+0.48`) | Failed high at `94.05`, drop to `80.26`, then V-reclaim | Breakdown after the failed high reached TP1 | Retest produced the same result; the main risk was the later V-reclaim | Take the first valid breakdown and protect the runner before a fast reclaim |
| `2026-03-20` (`-1.02/+1.31/+0.03`) | Distribution at `93.47`, then decline to `81.69` | First impulse hit the 5% stop; the initial breakdown was a stop-run | One-bar confirmation and a cleaner lower high improved the block to `+1.31%` | Require one-bar confirmation, but do not wait for a late retest |
| `2026-04-07` (`-1.02/0.00/0.00`) | Bullish recovery from `78.38` toward `87.67` | Early countertrend short was stopped | Stricter regime filter stood aside; avoiding the rebound protected capital | Stay flat while higher lows and EMA50 recovery remain intact |
| `2026-04-25` (`-0.44/-0.23/0.00`) | Slow overlapping decline, only `86.18 → 83.91` | Slow grind produced a small loss; the 5% bracket needs an impulse | Better timing reduced the loss but still had insufficient range | Skip low-volatility, overlapping-candle drifts; do not force a 5% target |
| `2026-05-13` (`+0.82/+0.87/+0.67`) | Failed peak at `95.99`, orderly lower highs to `83.50` | First lower-high failure worked and marked positive | Confirmation added a little edge without losing the move | Enter the first confirmed lower high; late retests capture less |
| `2026-05-31` (`+1.48/+1.48/+1.48`) | Clean bear expansion, `83.42 → 60.13` | First breakdown filled TP1 and the 10% runner | Retest repeated the full bracket; timing was insensitive in a persistent trend | In a strong bear expansion, do not over-filter the first valid breakdown |
| `2026-06-18` (`-1.02/-1.02/+0.48`) | V-shape: `75.00 → 64.04 → 72` | Initial breakdowns were stopped before the reversal | More early-entry evidence still lost; the structure was V-prone | Wait for follow-through before entry when the prior swing was a sharp V |
| `2026-07-06` (`+0.59/+0.53/-0.55`) | Choppy decline, `83.74 → 74.10`, with weak follow-through | Earlier failure entry captured `+0.59%` | Similar entry confirmed modest edge | A late retest lost `-0.55%`; never chase after most of the move is spent |
| `2026-07-24` (`+1.00/+0.99/+0.59`) | Failed relief rally at `77.50`, then drop to `70.58` | First breakdown worked and kept a positive runner | Replay confirmed the same structure | Late entry cut the result to `+0.59%`; enter early after the failed bounce |
| `2026-08-11` (`-1.02/-1.02/+0.19`) | Base at `74.10`, then strong recovery to `87.21` | Shorting the early decline was stopped by the recovery | A second early entry also failed; the macro turn mattered more than the trigger | Stop shorting after higher lows and EMA50 reclaim; only a confirmed lower high has value |
| `2026-08-29` (`-1.02/+0.08/0.00`) | Wide range, `107.48 → 97.38 → 106.55` | Swing short hit the range high stop | One-bar confirmation plus a quick positive exit scratched out `+0.08%` | No swing short in a choppy 10% range; if already short, take positive evidence quickly |
| `2026-09-16` (`-1.02/-1.02/0.00`) | Strong bull expansion, `96.09 → 119.99` | Early countertrend short was stopped | Even local confirmation lost; the higher-timeframe trend dominated | Never short strong higher-high/higher-low expansion, regardless of a local trigger |
| `2026-10-04` (`+1.48/+1.48/+0.95`) | Clean monotonic bear, `122.29 → 105.41` | First breakdown filled both targets | Confirmation repeated the full bracket; structure was robust | In a clean impulse, enter the first valid breakdown; waiting reduces capture |
| `2026-10-22` (`+1.48/+1.48/+0.18`) | Mature bear, `107.50 → 92.34` | First breakdown filled the full bracket | An early retest also filled the bracket | A late retest made only `+0.18%`; stop chasing once target distance shrinks |
| `2026-11-09` (`+1.47/+1.48/+1.48`) | Violent bear `88.46 → 67.41`, then sharp bounce to `75.19` | Failed bounce produced the full bracket | Confirmation produced the same outcome | Take the full bracket, then stand aside during the sharp counter-bounce |

### Market structure model learned manually

The year of short-only replay reduces to seven recurring structures. They matter
more than any single indicator threshold:

1. **Supply failure in a bear trend.** A multi-day high is tested and rejected,
   then price closes back below the short-term structure. This is the highest
   quality context. The first valid breakdown often has the most room; late
   retests are worse because the 5% target is already closer to price.
2. **Impulse versus grind.** A clean expansion with expanding range and
   persistent `-DI` can pay the full 5% TP1 plus 10% runner immediately. A slow
   overlap with tiny candles rarely travels 5% before the stop; the correct
   action is no trade, not a tighter stop.
3. **Relief rally into lower high.** After a decline, the first counter-bounce
   is usually noise or short-covering. Shorting it early gets stopped in a
   V-recovery. Wait until the bounce loses momentum, prints a lower high, and
   closes back below the short-term trend.
4. **V-recovery and regime invalidation.** When a prior low holds, higher lows
   form, and price reclaims the 4h EMA50 with `+DI` rising, the short thesis is
   gone. Local bearish candles inside that recovery are traps. The best trade
   is often no trade until a fresh multi-day high fails.
5. **Range compression.** Inside a contracting or wide choppy range, a 5% hard
   stop can sit beyond the range and still be hit by a routine sweep. Low ADX
   plus overlapping candles is a filter, not a parameter to relax.
6. **Trend maturity.** Strong bear moves eventually become parabolic, oversold,
   and prone to sharp counter-bounces. Early entries in those moves are paid;
   late retests are not. If most of the move has already printed, skip it even
   when the chart still looks bearish.
7. **Post-TP1 behaviour is a separate structure.** After 5% is banked, a normal
   counter-bounce should not automatically end the runner at exact break-even.
   In volatile bears, a causal ATR buffer above entry is more realistic; in
   quiet regimes, a faster exit is better. This remains the least settled rule
   and needs forward validation on fresh data.

The operational hierarchy learned from the loops is therefore:

**higher-timeframe regime → location at a failed swing/supply → confirmation
that the relief move failed → impulse quality/remaining room → 5% bracket and
causal runner management → no-trade when any earlier condition is absent.**

### My manual strategy — Supply-Failure Continuation (short-only)

This is my discretionary entry playbook, not a bot rule set. The bracket is
still fixed at **5% SL / 5% TP1**, but I decide whether the market structure is
worth trading by reading the 4h candles in sequence.

#### 1. Regime: only short where bears already own the 4h structure

- Prefer price below the 4h EMA50, or a failed reclaim of EMA50 after a relief
  rally.
- Require `-DI >= +DI` and ADX at least around `20`, and ADX should not be
  collapsing.
- Do **not** short when price is making higher highs and higher lows above the
  4h EMA50 with `+DI` dominant. A local red candle inside a strong bull trend is
  not a short signal.
- In a tight range or overlapping-candle grind, stand aside. The 5% target
  needs an impulse; low ADX is a no-trade condition, not a reason to lower the
  entry standard.

#### 2. Location: wait for a failed supply test or a lower high

- Identify a prior 4h swing high, a 20x4h high, or a broken support that has
  become resistance.
- Prefer a second test or lower high after a counter-trend bounce. Do not short
  the first vertical drop or a market already sitting at an extreme low.
- The failed high is my invalidation reference. I want the 5% stop to sit above
  that high, or at least above the rejection candle's high. If the obvious
  swing high is already more than 5% above my entry, the fixed stop is too
  vulnerable to a routine retest and I skip the trade.

#### 3. Trigger: wait for the relief move to actually fail

I enter only after one of these appears at the supply zone **and** the KDJ
overlay below agrees:

- A 4h rejection candle: price trades into the prior supply, then closes back
  below EMA20 and near/below the candle's midpoint.
- A bearish engulfing or strong close below the prior 4h bar's low while below
  the failed high.
- One confirmation candle: the next 4h close stays below the rejection candle's
  high and below EMA20, with `-DI > +DI`.

The confirmation must not be a late chase. If the move has already travelled
most of the distance to the nearest printed support, or the 5% TP1 target would
land far below that support, I stand aside. The entry is taken at the next 4h
open, not at an imagined wick price.

#### 4. KDJ overlay: exhaustion versus continuation

Use **KDJ(9,3,3) on closed 4h bars**. KDJ is a timing/context filter, not a
standalone signal. Price structure and the failed supply level still decide
whether a short is allowed.

- **Exhaustion at supply:** a relief rally reaches a real supply zone with
  `K` and `D` above roughly `80`, or `J > 100`. A bearish divergence—price
  prints a higher high while KDJ makes a lower high—is stronger evidence. The
  entry trigger is `K` crossing below `D` or `J` rolling down sharply, followed
  by the price rejection/confirmation candle above.
- **Bear continuation after a reset:** after a decline, KDJ resets out of
  oversold toward roughly `30–55` during a weak bounce, but cannot make a
  durable bullish cross above `D` or fails near `50`. A fresh bearish cross
  (`K < D`) together with a 4h close below the bounce low is continuation.
  This is the preferred entry when the first exhaustion short was missed.
- **Bear exhaustion / no-chase filter:** do not open a new short when `J < 0`
  or `K` and `D` are below roughly `20` and turning up, especially if price makes
  a lower low while KDJ makes a higher low. That is bear exhaustion and raises
  the risk of a violent counter-bounce. Wait for a relief rally to reset KDJ and
  form a lower high before shorting again.
- **Strong-trend caveat:** KDJ can remain oversold for a long time in a genuine
  bear expansion. Do not short merely because KDJ is low, and do not skip every
  continuation trade just because `J` is low if price is still expanding and the
  5% stop/target fit. The no-chase filter applies mainly at obvious printed
  support or after a vertical extension.
- **Runner context:** if already short and KDJ turns up from oversold with a
  bullish cross while price reclaims EMA20, protect the runner or take a
  positive discretionary exit. KDJ never overrides the hard +5% stop.

In short: **overbought KDJ rolling down at supply = exhaustion entry; oversold
KDJ resetting and failing below 50 at a lower high = continuation entry;
oversold KDJ curling up at support = do not start a new short.**

The liquidation overlay below is a separate causal aid: it can confirm or veto
a KDJ/structure decision, but it never replaces the 5% bracket or the trend
filter. The liquidation cache starts on `2026-07-03`, so the replay is limited
to the eight active 9-day blocks that have liquidation data; earlier blocks
remain liquidation-`NA` rather than being back-filled by assumption.

#### 5. Remaining-room and volatility checks

- There must be a plausible 5% path before the next major printed support.
- If 4h ATR is extremely small relative to price, the market is unlikely to
  travel 5% before time runs out.
- If 4h ATR is larger than roughly the 5% stop itself, the bracket is too tight
  for the current volatility; skip rather than widen the user's fixed rule.
- Avoid opening a new trade with less than about 24 hours left in a finite
  replay window.

#### 6. Execution and management

- Short at the next 4h open after confirmation.
- Hard stop: **+5%** from entry.
- Take half at **-5%** (TP1).
- After TP1, move the runner stop to a causal buffer: normally `entry + 0.5x to
  1x 4h ATR`, or exact break-even only in a quiet regime. Never use a future
  swing level.
- Runner target: a fixed **-10%** or a support level already printed before
  entry.
- If the thesis invalidates before TP1—4h closes back above the failed high or
  reclaims EMA50 with `+DI` rising—I may close manually, including at a small
  profit or controlled loss, instead of waiting for the hard stop.
- If price is positive but the trend stalls, I may close the whole position
  before TP1 when two consecutive 4h closes rise or the recovery reclaims
  EMA20. I do not use this as an excuse to cut a healthy trend early.
- One position at a time. After a stop, wait for a fresh lower high; do not
  immediately re-enter the same failed move.

#### 7. Entry sentence I will use in the manual replay

> I am short only when a relief rally has failed at a real supply level, the
> 4h structure has turned bearish below EMA50, one confirmation close has
> rejected the failed high, KDJ confirms either overbought exhaustion rolling
> down or a failed oversold reset below 50, there is at least a 5% path to the
> next support, and the fixed 5% stop fits above that failed high.

If any part of that sentence is false, the manual decision is **no trade**.

### Cross-year lessons

1. **The regime filter did most of the work.** Blocks with price above the 4h
   EMA50 (`01-07`, parts of `04-07`) produced no trades and avoided fighting a
   bull market. Low-ADX chop (`12-20`) lost `-0.43%` only when ADX was relaxed.
2. **One-bar confirmation was the best robust default.** It improved the
   aggregate from `+2.18%` to `+8.18%` and avoided entering the first marginal
   impulse in several reversals, while still allowing the large November and
   October moves.
3. **A first valid breakdown is still preferred in a clean trend.** May 31 and
   November 9 showed that immediate and delayed entries all filled both targets
   at almost the same `+1.48%`; waiting did not add edge once the trend was
   already confirmed.
4. **Do not chase a late retest after most of the move is gone.** The late
   entries in `07-06` (`-0.55%`) and `10-31` (`+0.18%`) had little room to the
   5% target, while the earlier entries in those same blocks earned `+0.59%` and
   `+1.48%`.
5. **Take a positive discretionary exit only on evidence of reversal.** Early
   positive exits saved `08-29` (`+0.08%` instead of `-1.02%`) and `08-11`
   (`+0.19%` instead of `-1.02%`), but cutting a working short early reduced
   return in `10-19`.
6. **5% TP1 plus exact break-even is too tight when the pullback is volatile.**
   In `01-25`, TP1 filled, then a normal counter-bounce stopped the runner at
   exact break-even before the trend continued. Replacing exact BE with a
   causal 1x 4h ATR buffer above entry kept the runner alive and raised the block
   from `+0.48%` to `+1.48%`. This needs one more forward check before becoming
   a default.
7. **Fixed percentage exits make strong-trend outcomes repeatable.** When both
   TP1 and TP2 filled, the result clustered around `+1.48%` regardless of small
   entry differences. Entry quality mattered mainly for whether the `-1.02%`
   stop was touched first.
8. **No-trade is a first-class result.** Five of the best-pass blocks were
   flat, and the passive strict filter outperformed forced entries in
   low-ADX or bullish regimes.
9. **Never use a future swing low as a runner target.** The corrected passes
   use only fixed targets or levels already printed before entry. This prevents
   the manual study from teaching the bot look-ahead habits.

## KDJ + liquidation overlay replay — 8 blocks × 3 loops

This is the liquidation-backed continuation of the manual study. It covers the
eight active 9-day blocks from `2026-07-06` onward, where
`sim/liquidation_history.csv` has closed hourly data. The earlier 20-block
fixed-cadence study remains separate; no liquidation value was inferred for
dates before `2026-07-03`.

Every decision below used the prior closed 4h bar, the next 4h open for entry,
the fixed **5% SL / 5% TP1** bracket, a fixed **10% TP2** runner, `1%` equity
risk per isolated trade, and `0.05%` fee per side. A trade could be closed
positively before TP1 when price/KDJ/liquidation showed exhaustion. Returns are
isolated block returns, not compounded.

### Causal liquidation rules used

- **Long-liquidation dominance** (`long_usd` share of 6h/24h liquidations above
  roughly `60%`) means forced long selling. It supports bear continuation, but
  only after the price structure already permits a short.
- **Short-liquidation dominance** means forced short covering and squeeze risk.
  It vetoes new shorts, especially when price is reclaiming EMA20/EMA50.
- **6h and 24h agreement matters.** A `100%` 6h long-liquidation spike with a
  mixed 24h share can be one cascade, not a durable trend. Conversely, sustained
  long-liquidation dominance with persistent `-DI > +DI` is useful confirmation.
- **A 100% long-liquidation spike at a fresh extended low can be capitulation.**
  In `08-29`, it marked the downside climax; the correct action was to bank the
  positive short, not assume continuation into a squeeze.
- Liquidation never overrides a higher-timeframe bull expansion, the fixed 5%
  stop, or the no-chase rule after most of a move has already printed.

### Results

| Active 9-day block | Loop 1 | Loop 2 | Loop 3 | Best | Liquidation read at entry / exit |
|---|---:|---:|---:|---:|---|
| `2026-07-06 -> 2026-07-15` | `+0.82%` | `+0.59%` | `-0.30%` | `+0.82%` | `98%/65%` long -> `86%/70%` long; late retest `96%/90%` long but too late |
| `2026-07-24 -> 2026-08-02` | `+1.00%` | `+0.92%` | `+0.45%` | `+1.00%` | `89%/97%` long; later `91%/45%` then `100%/24%` long |
| `2026-08-11 -> 2026-08-20` | `-1.02%` | `-1.02%` | `0.00%` | `0.00%` | Long-liq dominance persisted, but repeated failure to break `74.10` preceded a squeeze |
| `2026-08-29 -> 2026-09-07` | `-1.02%` | `+0.69%` | `+0.69%` | `+0.69%` | `93%/68%` long at entry; `100%/97%` long and `J=10` at positive exit |
| `2026-09-16 -> 2026-09-25` | `-1.02%` | `-1.02%` | `0.00%` | `0.00%` | Long-liq spikes were overridden by higher highs and strong `+DI` expansion |
| `2026-10-04 -> 2026-10-13` | `+1.48%` | `+1.48%` | `+1.48%` | `+1.48%` | `76%/61%` -> `95%/82%` -> `99%/95%` long as the breakdown confirmed |
| `2026-10-22 -> 2026-10-31` | `+1.48%` | `+1.48%` | `-0.17%` | `+1.48%` | `100%/21%` long (6h spike, mixed 24h), then `99%/90%` long too late |
| `2026-11-09 -> 2026-11-18` | `+1.48%` | `+1.48%` | `0.00%` | `+1.48%` | `98%/97%` long at first entry; `100%/72%` on confirmation; 24h long share fell to `40–46%` during the late bounce |

### Aggregate

| Pass | Sum of 8 blocks | Average | Positive | Negative | Flat |
|---|---:|---:|---:|---:|---:|
| Loop 1 | `+3.20%` | `+0.40%` | 5 | 3 | 0 |
| Loop 2 | `+4.60%` | `+0.58%` | 6 | 2 | 0 |
| Loop 3 | `+2.15%` | `+0.27%` | 3 | 2 | 3 |

Best-pass sum: **`+6.95%`** across the eight isolated blocks, with **six positive
and two flat blocks and no negative best-pass block**. This is not a compounded
annual return.

### Three-loop ledger

| Block | Loop 1 → lesson | Loop 2 → lesson | Loop 3 → carried forward |
|---|---|---|---|
| `2026-07-06` (`+0.82/+0.59/-0.30`) | Entered the first KDJ bear cross at `80.58` with `98%` 6h long liquidations; TP1 filled and the runner marked positive | Waiting for the EMA50 break entered lower at `78.73`; same direction, less capture (`+0.59%`) | A late `76.79` retest with `96%` 6h long liquidations still lost because the move was mature; do not chase |
| `2026-07-24` (`+1.00/+0.92/+0.45`) | First continuation short at `75.88` with `89%/97%` long liquidations worked despite low KDJ | A textbook KDJ reset/lower high at `75.29` still worked, but captured less | Waiting for a late low-ADX entry at `73.68` cut the result; when liquidation and structure agree, the first valid continuation is better |
| `2026-08-11` (`-1.02/-1.02/0.00`) | A local bear cross at `75.75` with `88%` 6h long liquidations was stopped by the squeeze | A second `98%/98%` long-liquidation setup at `75.02` also failed | Repeated failure to break `74.10` plus an EMA reclaim overrides liquidation; stand aside |
| `2026-08-29` (`-1.02/+0.69/+0.69`) | Entered `101.75` with `93%/68%` long liquidations and held the bracket; the later squeeze stopped it | Exited positively when `100%` 6h long liquidations and `J=10` marked a cascade climax; `+0.69%` | Keep the liquidation-climax positive exit; a `100%` long-liquidation spike at an extended low is not automatically continuation |
| `2026-09-16` (`-1.02/-1.02/0.00`) | A `92%/90%` long-liquidation breakdown at `96.88` was stopped by the V-recovery | A later local lower high at `108.90` lost against strong `+DI` expansion | No trade while price makes higher highs; liquidation cannot justify fighting a bull regime |
| `2026-10-04` (`+1.48/+1.48/+1.48`) | Early KDJ cross at `120.43` with `76%/61%` long liquidations filled both targets | EMA50 confirmation at `118.25` with `95%/82%` long liquidations repeated the full bracket | One-bar confirmation at `117.35` with `99%/95%` long liquidations also filled both; in a clean bear, do not over-filter |
| `2026-10-22` (`+1.48/+1.48/-0.17`) | First breakdown at `105.53` with `100%` 6h long liquidations filled both targets | One-bar confirmation at `104.43` with `99%/27%` long liquidations repeated the full bracket | A late `95.65` entry with `99%/90%` long liquidations had no room and lost; long-liq dominance does not fix late location |
| `2026-11-09` (`+1.48/+1.48/0.00`) | First breakdown at `86.54` with `98%/97%` long liquidations filled both targets | Confirmation at `84.71` with `100%/72%` long liquidations repeated the full bracket | The later bounce raised short-liquidations and pulled 24h long share to `40–46%`; no late re-entry |

### Trade verification notes

- `07-06`: Loop 1 short `80.58`, Loop 2 short `78.73`, Loop 3 short `76.79`;
  the first two banked TP1 and marked the runner at `77.87`; the last entry never
  reached TP1.
- `07-24`: Loop entries `75.88`, `75.29`, `73.68`; the first two reached TP1 and
  marked the runner at `71.95`; the late entry only marked positive.
- `08-11` and `09-16`: the first two loops each hit the fixed `+5%` stop; the
  third loop correctly stood aside.
- `08-29`: Loop 1 hit the `+5%` stop at `106.84`; Loops 2 and 3 exited at
  `98.11` after the long-liquidation/KDJ climax for `+0.69%`.
- `10-04` and `10-22`: the first two loops filled TP1 and the `10%` runner;
  the late loop in `10-22` lost `-0.17%` and was not carried forward.
- `11-09`: first two loops filled both targets; the third loop was no-trade
  because the late short-liquidation share and bounce removed the edge.

### What liquidation added

1. **It improved confidence, not signal generation.** The profitable blocks
   already had a valid KDJ/structure breakdown; long-liquidation dominance made
   the continuation more credible, especially in `07-06`, `10-04`, `10-22`, and
   `11-09`.
2. **It saved a trade in the Aug 29 reversal.** The `100%` long-liquidation
   spike at the extended low was a climax warning; taking the positive exit
   changed `-1.02%` into `+0.69%`.
3. **It did not rescue countertrend entries.** In `08-11` and `09-16`, strong
   long-liquidation readings were overwhelmed by higher lows and `+DI`
   expansion. Price structure had veto power.
4. **A 6h liquidation spike alone is noisy.** `10-22` had `100%` 6h long
   liquidations but only `21%` 24h; waiting for confirmation still worked,
   while a late retest after the move failed.
5. **Short-liquidation share is a useful late-trade veto.** In `11-09`, the
   late bounce raised short-liquidations and reduced 24h long share to `40–46%`;
   standing aside avoided a squeeze.
6. **The 5% bracket remains the risk anchor.** Liquidation changed entry and
   positive-exit decisions, but never widened the stop or replaced the fixed
   TP1/runner structure.
