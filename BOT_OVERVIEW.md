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
- The directional vote (`long_weight`, `short_weight`) scales leverage between `min_lev` and `max_lev` based on the winning side's share of the directional vote.
- 50% share → min leverage; 100% share → max leverage.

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
- **Never commit secrets:** `.env`, `id_rsa*`, and `bot_statistics.json` are excluded from deploys and zips.

---

## 9. Repository State

- **Branch:** `main` (local ahead of origin; pushed after changes)
- **Current version:** `v14.10.201`
- **DRY_RUN:** `true`
- **Last deploy:** `v14.10.201` — 1x minimum leverage across governor, vote, and slot sizing; `connect.sh` added to `DEPLOY_PATHS`.
