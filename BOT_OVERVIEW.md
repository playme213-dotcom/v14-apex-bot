# V14 Apex Bot — Full System Overview

**Version:** `v14.10.201` (see `VERSION`)
**Exchange:** Gate.io Perpetual Futures (isolated margin)
**Mode:** `DRY_RUN=true` (paper trading by default; live on Vultr)
**Deploy host:** Vultr `root@45.76.202.148:/root/v14-bot`

---

## 1. What the Bot Does

The V14 Apex Bot is an event-driven algorithmic trading engine for crypto perpetual futures. It:

1. **Scans** the market across multiple timeframes (1D, 4H, 1H, 15m, 5m, 1m) using pluggable strategy plugins.
2. **Scores** each signal through a 6-layer execution funnel (VWAP, liquidity flow, votes, ATR, Supertrend, volume).
3. **Allocates** capital via decoupled "slots" — each slot owns its own margin budget and leverage ceiling, independent of the strategy that leases it.
4. **Executes** orders on Gate.io via CCXT Pro WebSockets, setting 5x isolated leverage before each order.
5. **Manages** stops, take-profits, trailing, and scale-outs per position.
6. **Learns** from closed trades through a per-cell Governor that adjusts leverage and size based on win rate and sample count.

---

## 2. Architecture

```
Strategies (plug-in signal generators)
        │  FCFS strike lease
        ▼
Slots (own capital + leverage ceiling)
        │  notional = risk_pct × equity ÷ sl_pct
        ▼
Gate.io order (5x isolated leverage set first)
```

### Slots
- **Main book:** 7 short slots + 1 long slot (tiers 5x, 4x, 3x, 2x, 1x).
- **SUB (sub-market) book:** 3 short-only slots (SUB-01..SUB-03), shared 60% margin budget, 20% per-slot cap.
- Each slot has a fixed margin budget (`slot_margin_pct`, default 20% of free margin) and a notional cap (`allowed_margin × leverage`).
- Strategies lease slots on a first-come, first-served basis; conviction determines which tier a signal can use.

### Governor (per-cell evidence ledger)
- Cells are keyed `SIDE|ENTRY_TYPE` (e.g. `SHORT|BREAKOUT`), shared across strategies — never by strategy or timeframe.
- Each cell tracks trades, wins, avg_R, ATR, RSI, Supertrend, volume.
- `LEVEL_REQS` maps leverage tier → (min_trades, min_win_rate):
  - L1: 5 trades, 25% WR → 1x
  - L2: 5 trades, 30% WR → 2x
  - L3: 5 trades, 35% WR → 3x
  - L4: 5 trades, 40% WR → 4x
  - L5: 5 trades, 45% WR → 5x
  - L6–L10: conviction extension (12–50 trades, 50–58% WR), only active if `GOVERNOR_MAX_LEVEL > 5`.
- Final leverage tier = `max(1, min(max_leverage, evidence_level, filter_level))`.

### Vote Sizing
- The directional vote (`long_weight`, `short_weight`) sets the **budget fraction**
  of each slot's unvoted notional allocation, clamped to **10%–100%**.
- Vote sets the **initial** budget at entry (MAIN and SUB). While a trade is open
  it is an **increase-only ratchet**: a higher vote may grow the position, a lower
  vote never shrinks it. Applied only while the trade's strategy proximity is
  **not above 100%** (strategy still in range); beyond that budget growth is
  frozen without reducing the position.
- Vote resizing changes position quantity only — Governor leverage is untouched.
- Price Reaction and SL Cluster Opportunity publish live **idle proximity**
  (0–99) even when no trigger is armed, so the Strategy Desk `PROX` column and
  the vote range gate work continuously on both MAIN and SUB.

---

## 3. Leverage System (Recent Change — 1x Minimum)

**Before this change**, the bot could produce sub-1x effective leverage readings:
- Governor returned `0.0` ("do not trade") for cells below the L1 threshold.
- Slot effective leverage was floored at `0.0`, producing values like `0.1x` / `0.93x`.
- Vote leverage could interpolate below 1x.

**After this change**, leverage is floored at **1.0x everywhere**:

| Location | File | Change |
|----------|------|--------|
| Governor tier floor | `live/governor.py`, `beta/governor.py` | `best = 0` → `best = 1`; `level = max(0, ...)` → `level = max(1, ...)` |
| Slot dry-run effective lev | `live/slot_engine.py:4472` | `max(0.0, ...)` → `max(1.0, ...)` |
| Slot pre-order effective lev | `live/slot_engine.py:4551` | `max(0.0, ...)` → `max(1.0, ...)` |
| Slot post-fill effective lev | `live/slot_engine.py:4626` | `max(0.0, ...)` → `max(1.0, ...)` |
| Slot scale actual lev | `live/slot_engine.py:4175` | `max(0.0, ...)` → `max(1.0, ...)` |
| Vote leverage | `for_improvement/slot_engine.py` | all return paths wrapped in `max(1.0, ...)` |

**Two leverage layers:**

1. **Exchange leverage** (on Gate.io): fixed at **5x isolated**, set before every order via `prepare_copier_account()`. This is the margin *ceiling*, not the position size.

2. **Effective leverage** (what you see on a slot): `notional ÷ allocated_margin`. Floored at **1.0x**, capped at the governor-approved cap (up to 5x).

Example: $100 margin allocated, $150 notional opened = **1.5x effective leverage**. The exchange sees 5x isolated + $150 order; locally it's recorded as 1.5x.

**The Governor can still block trades** — its hard-gate veto (`_governor_gate`) is unchanged. Clearly broken cells (deep below win-rate floor + losing money + enough samples) are still vetoed. Only the sub-1x floor is removed.

---

## 4. Deployment (Vultr)

### connect.sh menu
Run `./connect.sh` from the repo root:

| Option | Action |
|--------|--------|
| `[1]` | SSH shell into Vultr |
| `[2]` | Deploy changed files to Vultr (sync + validate + show version) |
| `[5]` | Safe post-trade deploy (interlocks if positions open) |
| `[6]` | Attach Textual Board (`tmux attach -t v14bot`) |
| `[16]` | Clean live deploy (wipe `/root/v14-bot`, sync local `live/`, restart) |

### Deploy workflow (per AGENTS.md)
1. Edit code locally.
2. `py_compile` every edited `.py`.
3. Clear `__pycache__` (local and remote).
4. Commit locally (push only when told).
5. Deploy to Vultr: `./connect.sh` → `[2]`.
6. Restart engine: kill tmux `v14engine`/`v14bot`, start `live/start.py` in `v14engine` and `v14_board.py` in `v14bot`.
7. Confirm `DRY_RUN=true`, no errors, ~60s scan cycles.
8. Append release notes to `live/version.md` and bump `VERSION`.

### `connect.sh` deploy paths (`DEPLOY_PATHS`)
`connect.sh` itself is now included in `DEPLOY_PATHS`, so running option `[2]` syncs the deploy script to Vultr too.

**Preserved across deploys** (never overwritten): `bot_statistics.json`, `.env`, `live/trade_data.csv`, governor state, sub_market config.

---

## 5. Key Files

| File | Purpose |
|------|---------|
| `live/start.py` | Resident live launcher and release watcher; keeps the bot supervisor alive |
| `live/slot_engine.py` | Main slot engine — capital, leverage, margin, SL/TP, order execution |
| `live/governor.py` | Per-cell Governor — leverage/size modulator based on evidence |
| `for_improvement/slot_engine.py` | Base engine class (tester/backtest side) |
| `live/v14_board.py` | Textual Board UI (tmux `v14bot`) |
| `connect.sh` | Vultr deploy/management menu |
| `strategy_pool/selection.json` | Enabled strategy list |
| `strategy_pool/catalog.json` | Full strategy catalog |
| `strategy_pool/master.json` | Master strategy registry |
| `live/version.md` | Version changelog |
| `VERSION` | Current version string |
| `AGENTS.md` | Engineer/agent operating doctrine |
| `STRATEGY_RULES.md` | Strategy entry/exit rules |
| `testfiles/` | Authoritative 1:1 backtest mirrors for every strategy |
| `tests/` | Pytest suite |

---

## 6. Safety & Risk Controls

- **DRY_RUN default:** `true` — paper trading unless explicitly overridden.
- **Governor hard gate:** vetoes clearly broken cells (low WR + losing + enough samples).
- **Broker Master Close All:** flattens all positions if Macro Gate is `FILTERED` AND Execution Panel is `0/4`.
- **Consolidation filter:** blocks entries in choppy sideways markets (ADX below threshold).
- **Spread guard:** blocks entries across wide/inverted books.
- **Slippage abort:** closes immediately if fill slippage exceeds `sub_market_max_slippage_pct` (default 1%).
- **Minimum order notional:** rejects trades below Gate.io minimums.
- **Shared SUB budget:** 60% of free margin, 20% per-slot cap — prevents one market from consuming the whole budget.
- **ATR minimum stop room:** 5% floor on both SL and TP1 legs.

---

## 7. Testing

- `pytest` suite in `tests/` — covers governor conviction, safety contracts, sub-market sleeves, copier trading, telegram, etc.
- `testfiles/` — 1:1 backtest mirrors; every strategy change must be proven on the 1-year dataset before reaching the live engine.
- `py_compile` required on every edited `.py` before deploy.

---

## 8. Operational Notes

- **Sub-1x leverage eliminated:** all new entries now print `≥1.0x` effective leverage. The already-open position at `0.9342x` (slot 11, XAUT short) keeps its old leverage until it closes — only *new* entries are affected.
- **Tiny trade size ($18.20 notional observed)** is a *capital* issue, not leverage: with ~$195 free margin and a 20% slot cap, each slot gets ~$19.48 margin, capping notional at ~$19.48 at 1x. Larger notional requires more free margin (a deposit) or a higher `slot_margin_pct`/`budget_pct`.
- **Restart required for changes:** after deploying new code, kill and restart `v14engine`/`v14bot` tmux sessions for the new leverage floors to take effect on new entries.
- **Restart-safe traffic light:** each scope's `RED → ORANGE → GREEN` sequence is saved atomically to `live/market_data/<market>/phase_sequences.json` and restored at startup, so a restart no longer discards a confirmed `WEAK BEAR`/`BEAR` sequence. `V14_PHASE_SEQUENCE_STATE_PATH` can override the path; a missing or corrupt file starts safely at `RED`.
- **Never commit secrets:** `.env`, `id_rsa*`, and `bot_statistics.json` are excluded from deploys and zips.

---

## 9. Repository State

- **Branch:** `main` (local ahead of origin; pushed after changes)
- **Current version:** `v14.10.201`
- **DRY_RUN:** `true`
- **Last deploy:** `v14.10.201` — 1x minimum leverage across governor, vote, and slot sizing; `connect.sh` added to `DEPLOY_PATHS`.

---

## 10. Price Reaction Learning (NEW)

**File:** `live/price_reaction_learner.py`

Learns how price actually reacts at specific zones based on *how it got there*
(approach direction, sweep vs clean test, velocity), not just the level itself.
This complements the indicator-based S/R system with pure market-reaction evidence.

### How it works

1. **Scans** historical OHLCV data (1-year 1m SOL/USDT CSV)
2. **Zones** price into 0.5% bands around each touch price
3. **Classifies** every touch into one of four reactions:
   - **BOUNCE** — price touched zone, then reversed strongly (favorable move ≥0.3%)
   - **REJECT** — price pierced zone slightly, then reversed
   - **CONTINUE** — price broke through zone and kept going
   - **CHOP** — price oscillated around zone, no clear direction
4. **Tracks approach context** — direction (UP/DOWN), sweep vs clean test, velocity (ATR-normalized), volume ratio
5. **Aggregates** per-zone statistics: reversal rate, bounce rate, reject rate, continue rate
6. **Outputs** the top-ranked zones by reversal probability × confidence **plus**
   the 15 learned zones nearest the latest price, so a new lower price range is
   still covered when older high-price zones dominate the global ranking.
7. **Annotates every learned zone with its next lower reaction** — the nearest
   lower learned band whose upper edge is below the current band's lower edge.
   Overlapping/duplicate bands are skipped.
8. **Measures empirical reach probability** — among past touches of the current
   zone with a complete forward window, how often did price trade down to the
   next lower zone's upper edge? The default horizon is 240 one-minute bars
   (4 hours). When there are no complete historical samples, the result is
   `None`/`N/A`; the bot never invents a probability.

### Output files

| File | Purpose |
|------|---------|
| `live/learning_data/price_reaction_map.json` | Full zone map with all statistics and events |
| `live/learning_data/price_watchlist.json` | Top N ranked zones plus the nearest zones around the latest price |
| `live/learning_data/price_reaction_summary.json` | Compact runtime summary of the same watchlist for fast live loading |

### CLI usage

```bash
# Run backtest on 1-year data
python3 live/price_reaction_learner.py \
    --csv SOL_USDT_1m_1year.csv \
    --zone-pct 0.005 \
    --min-touches 5 \
    --top-n 30 \
    --near-n 15 \
    --reach-horizon-bars 240
```

`--near-n` adds nearest learned zones on both sides of the latest dataset price
without removing the global top-ranked zones. `--reach-horizon-bars` sets the
forward window used for the next-lower reach statistic. The generated watchlist
records `current_price`, `near_n`, and the next-lower fields for auditability.

### Sample watchlist output

| Center | Touches | Reversal | Bounce | Reject | Continue | Bias |
|--------|---------|----------|--------|--------|----------|------|
| $108.12 | 25 | 96.0% | 40.0% | 56.0% | 4.0% | SUPPORT |
| $144.34 | 22 | 95.5% | 22.7% | 72.7% | 4.5% | RESISTANCE |
| $131.17 | 20 | 95.0% | 45.0% | 50.0% | 5.0% | SUPPORT |
| $120.57 | 38 | 94.7% | 18.4% | 76.3% | 5.3% | RESISTANCE |
| $142.66 | 44 | 93.2% | 29.5% | 63.6% | 4.5% | RESISTANCE |

Zones with the same price level can show different biases depending on approach
direction — e.g., $144 trades as RESISTANCE when approached from above and
SUPPORT when approached from below.

### Integration

The reaction map is intended to be consulted by the operator when setting
watch levels. Future versions will feed zone reversal probabilities into the
Governor's size-mult and entry-filter decisions.

---

## 11. Realtime Price Reaction Filter (LIVE)

**Files:** `live/price_reaction_tracker.py` + `live/slot_engine.py` (integration)

The historical price reaction map from Section 10 is loaded into the live engine
and used as an **entry filter / confirmation** on every trade.

### How it works live

1. **Loads** `live/learning_data/price_watchlist.json` on engine start
2. **Auto-reloads** when the watchlist file changes (new backtest scan)
3. **Tracks** every price tick to determine approach direction (UP/DOWN/FLAT)
4. **Matches** current price against learned zones before each entry
5. **Adjusts** entry size via a confirmation score (0.0 = bad zone, 1.0 = strong reversal zone)
6. **Optionally blocks** entries into strong continuation zones (`PRICE_REACTION_BLOCK=true`)
7. **Records** live reactions when trades close (append-only JSONL for online learning)

### Confirmation score → size multiplier

| Score | Size Mult | Meaning |
|-------|-----------|---------|
| 0.0 - 0.25 | 0.5x | Strong continuation zone — avoid or halve size |
| 0.25 - 0.50 | 0.5-0.75x | Weak reversal zone |
| 0.50 - 0.75 | 1.0-1.25x | Neutral / moderate reversal |
| 0.75 - 1.0 | 1.25-1.5x | Strong reversal zone — increase size |

### Environment variables

| Var | Default | Effect |
|-----|---------|--------|
| `PRICE_REACTION_ENABLED` | `1` | Turn the tracker on/off |
| `PRICE_REACTION_BLOCK` | `false` | Hard-block entries into bad zones |
| `PRICE_REACTION_WATCHLIST` | `live/learning_data/price_watchlist.json` | Path to watchlist JSON |
| `PRICE_REACTION_LOG` | `live/learning_data/live_reactions.jsonl` | Path to live reaction log |
| `PRICE_REACTION_MIN_REVERSAL` | `0.50` | Min reversal rate for confirmation |

### Dashboard

Price reaction context is exposed in the strategy context (`price_reaction` key)
and visible on the Textual Board: current zone, reversal rate, approach
direction, confirmation score, size multiplier, next lower reaction, and its
historical reach chance.

When the current zone is a learned SUPPORT zone containing price (at least 5
touches and reversal rate at or above `PRICE_REACTION_MIN_REVERSAL`), the board
also marks it **BOTTOM CANDIDATE** with a confidence derived from the fixed
zone rating and touch count. This is advisory bottom evidence only. Since the
MAIN book is SHORT-only, it does not create a long entry and does not bypass
the traffic light or Governor.

The next-lower reach calculation counts a hit when a future 1-minute low reaches
the target zone's upper edge within the configured horizon. The board displays
`REACH 42% (n/N) 4h`; `n/N` is the historical hit/attempt count. This lets the
operator see both sides of a support test: the zone's own reaction history and
the data-backed chance that the next lower reaction will be tested.

### Online learning

When a trade closes, the engine records what actually happened at the entry
zone (bounce / reject / continue / chop) to `live_reactions.jsonl`. This
builds a live evidence set that complements the historical backtest scan.

## 12. Price Reaction Independent Trigger (LIVE)

**File:** `live/strategies/price_reaction.py` (strategy plugin) — opt-in via `PRICE_REACTION_TRIGGER=1` (default off).

A standalone entry path where a learned price-reaction zone touch itself
triggers a trade — no strategy-plugin technical signal required. It is an
additional entry origin, independent of the indicator-based plugins.

### How it works

1. **Loads** `live/learning_data/price_watchlist.json` (same watchlist as the
   realtime filter in Section 11).
2. **Watches** the current price against learned zones each scan cycle.
3. **Triggers SHORT** when price is inside a learned **RESISTANCE** zone,
   approached from above (**DOWN**), with `touches >= 5` and
   `confirmation_score >= 0.60` (tunable via env vars).
4. **Size** scales with confirmation score: 0.0 → 0.5x ... 1.0 → 1.5x.
5. **Routes through full safety**: phase traffic light, funnel confirmation,
   spread check, Governor leverage cap + size multiplier, slot cap, and the
   Governor hard gate (which can veto the entry entirely).
6. **MAIN book is SHORT-only**: support zones approached UP would imply LONG
   and are blocked; only RESISTANCE approached DOWN fires.

### Environment variables

| Var | Default | Effect |
|-----|---------|--------|
| `PRICE_REACTION_TRIGGER` | `0` | Turn the independent trigger on/off |
| `PRICE_REACTION_MIN_TOUCHES` | `5` | Min zone touches required to fire |
| `PRICE_REACTION_MIN_CONFIRM` | `0.60` | Min confirmation score to fire |
| `PRICE_REACTION_BLOCK` | `false` | Governor hard-block into bad zones |
| `PRICE_REACTION_ENABLED` | `1` | Master switch for the reaction tracker |

### Trust rating (fixed vs dynamic)

Unlike indicator strategies whose trust rating is dynamic (recalculated each
cycle from live governor cell win rate), `PRICE_REACTION` carries a **fixed**
trust rating equal to the zone's historical backtested reversal rate. This is
passed to the engine as `desirability` (the trust score that scales conviction
at entry), so a 96% reversal zone enters with high fixed trust while the
Governor still owns veto/size/leverage.

### Auto re-learning (fresh past data)

The engine runs a background task (`_price_reaction_relearn_loop`) that
periodically refetches recent 1m history from the exchange, rescans it with
`PriceReactionLearner`, and rewrites `price_watchlist.json` +
`price_reaction_summary.json`. The scan also refreshes each zone's next-lower
target, empirical reach chance, and bottom-candidate context. The learner
selects the top 30 ranked zones plus the 15 zones nearest the latest price (for example, zones in the $50s when SOL
is trading there), so lower price ranges are learned and surfaced whenever the
fetched history contains them. The engine logs the latest price, nearest zone,
watchlist count, and covered range after each relearn. The tracker auto-reloads
on the file change, so zone levels and fixed trust ratings refresh without a
restart.

| Var | Default | Effect |
|-----|---------|--------|
| `PRICE_REACTION_RELEARN_ENABLED` | `1` | Turn auto re-learn on/off |
| `PRICE_REACTION_RELEARN_HOURS` | `6` | Hours between re-learn scans |
| `PRICE_REACTION_RELEARN_DAYS` | `30` | Days of 1m history to refetch |

The engine also records live reactions on trade close to
`live/learning_data/live_reactions.jsonl` (append-only) for future blending.

### Safety contract

The Governor can both **filter (veto)** and **scale** this signal — it is not
leverage-only. `_governor_gate()` may veto the entry (WR floor,
`PRICE_REACTION_BLOCK`), and `_governor_verdict()` caps leverage and scales
size by the confirmation score. The trigger only decides *whether to propose*
an entry; risk still decides *whether to execute*.

