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
