# Infinite grid study — SOL/USDT perpetual, 1m, 1 year

Data: `SOL_USDT_1m_1year.csv` (2025-11-25 → 2026-11-24, 524k bars,
SOL −48%, range $60–$149). Harness: `sim/grid_study.py` (naive grid) and
`sim/priority_grid.py` (priority ATR-adaptive grid). All rows are fee-inclusive.

## What an "infinite grid" actually does here

A grid is a **snowball**: every level price moves against the book adds a
fixed-size lot, so inventory grows linearly with the adverse move and the
average entry drifts toward the far rungs. The closed rungs win small
(`gap − 2·fee` each); the deep rungs hold unrealized loss until price recovers
or the basket stop fires.

### Naive grid (`sim/grid_study.py`, $500/level, 1% steps, $10k start)

| Grid | Fee/side | Cycles | Open at end | Realized | Unrealized | Return | Max DD |
|---|---|---|---|---|---|---|---|
| **long, infinite** | 0.02% | 1,367 | 48 | +$6,697 | −$6,872 | **−1.75%** | **65.4%** |
| long, bounded 20 | 0.02% | 320 | 20 | +$1,568 | −$4,164 | −25.96% | 44.5% |
| short, infinite | 0.02% | 83 | 0 | +$407 | $0 | +4.07% | 0.93% |
| short, infinite | 0.05% | 83 | 0 | +$394 | $0 | +3.94% | 0.93% |

**100% of closed cycles win** (a grid's sell always sits above its buy), yet the
long infinite grid still loses money and draws down 65% because 48 lots are
open under the year's −48% trend. This is the textbook failure of the retail
"infinite grid".

### Priority ATR-adaptive grid (`sim/priority_grid.py`)

Operator spec encoded: one-sided per market; **75% short / 25% long** capacity
budget; infinite levels but **fixed size per rung** (no martingale); each rung's
gap and TP = `k·ATR/price` at placement (**ATR-adaptive ladder**); wide basket
SL on the average entry, **clamped to stay inside the exchange liquidation
distance**; **margin maintenance** (pause adds near maintenance, keep a free
margin reserve); bot picks direction (EMA20/EMA50 + 24h VWAP) and anchor
(recent swing extreme).

| Config | Fee | Baskets | Stops | Cycles | Return | Max DD | Liq events |
|---|---|---|---|---|---|---|---|
| gap 0.5 ATR, SL 10 ATR, ∞ | 0.02% | 21 | 20 | 273 | −21.85% | 21.9% | 0 |
| gap 0.5 ATR, SL 6 ATR, ∞ | 0.02% | 15 | 14 | 80 | −14.96% | 15.0% | 0 |
| gap 1.0 ATR, SL 10 ATR, ∞ | 0.02% | 15 | 14 | 36 | −21.29% | 22.1% | 0 |
| gap 0.5 ATR, SL 10 ATR, ∞ | 0.05% | 21 | 20 | 273 | −22.79% | 22.8% | 0 |
| bounded ladder (3/5/8/10 levels) | 0.02% | — | — | — | −1.5% / −2.8% / −5.7% / −7.1% | — | 0 |
| **no SL, ∞ (pure snowball)** | 0.02% | 1 | — | 84 | **−25.59%** | 29.7% | 0 |

- Margin maintenance worked: `min_margin_ratio` never dropped below ~3.2 and
  **zero exchange liquidations** — the SL was always inside the liquidation
  distance.
- The SL is the killer: one stop (~10 ATR on the average over the whole basket
  notional ≈ 2% of equity) wipes out ~20 small `0.5 ATR` rung cycles. Every
  grid-with-SL configuration lost.
- The pure snowball (no SL, infinite) opened a **long** basket on the first
  signal (2025-11-25, price $139.60, regime trend-up), filled as SOL fell to
  $72, and ended **−25.6% with 10 lots still open**.

### Liquidation-distance table (the leverage/SL constraint)

| Leverage | Liquidation at | Safe SL cap (0.5×liq) |
|---|---|---|
| 2x | −49.5% | −24.75% |
| 5x | −19.5% | −9.75% |
| 10x | −9.5% | −4.75% |
| 20x | −4.5% | −2.25% |

A wide 10×ATR SL (~1.4% of price on SOL) is inside the liquidation distance at
5–10x but would be **outside** it at 20x. The harness clamps the SL to
0.5×liq and reports `sl_clamped_bars`.

## Verdict

On a trending market (SOL −48%) an infinite grid is **not profitable** as a
stand-alone book, at any depth, fee rate or gap tested. The snowball's
unrealized inventory (long) or stop-outs (with a basket SL) dominate the small
rung profits. Shortening the ladder reduces the loss monotonically
(∞ → −22%, 10 → −7%, 5 → −3%, 3 → −1.5%) but never turns profitable.

The **short** grid is the only positive one (+4.1%, 0.9% DD) — consistent with
the book's short/bear doctrine — but it only cycles 83 times a year at this
size and earns little without the leverage that makes the snowball dangerous.

Do not ship a grid as the primary book. If a grid is wanted as a small
diversifier, use only the **short-priority** side, a **bounded ladder**, and
no basket SL wider than the liquidation distance.
