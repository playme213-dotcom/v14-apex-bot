# AGENTS.md — Engine Improvement Workspace

Scope: everything under `for_improvement/`. The full doctrine lives in
`STRATEGY_RULES.md` at repo root; read it first. Current version: `v14.10.144`.
Operational/deploy rules (SSH guide, __pycache__ rule, version/deploy workflow, monitoring, live-readiness verdict) live in the repo-root `AGENTS.md`; read both. This file keeps the engine/strategy ownership doctrine for `for_improvement/`.
Non-negotiable rules for this folder:

## Ownership (no overlapping data)

Every field has exactly one owner. Duplicating a field in both a strategy and
the engine is a bug.

### The slot engine owns
- **Stop-loss placement** (ATR/structure distance, stop clustering, SL order).
- **Breakeven** (`BE_TRIGGER_R`, `BE_LOCK_R`).
- **Trailing stop** (`TRAIL_START_R`, `TRAIL_DISTANCE_R`, plus the universal
  post-TP1 trail measured from the TP1 distance).
- **Entry filter** (funnel, macro regime, VWAP/ADX, Supertrend gate).
- **1H RSI short policy**: normal above 30; 20-30 is a latched 1x probe band
  (falling from >30 needs short-entry + relaxed 2/4; rising from <20 needs
  short-entry + strict 4/4); <=20 blocks new shorts.
- **1H volume profile**: a bearish POC/VAH profile may override an ADX block,
  but only as a cautious 1x continuation probe. VWAP and market-state blocks
  still apply.
- **Slots, tiers and budget** (compact `governor3` main book): three shared
  main slots, each with a 1/3 margin budget (100% total) and a 5x Governor
  ceiling. 4H-ATR entry spacing plus the per-trade/combined risk caps decide
  the real concurrency and size; the legacy `conviction`/`governor5`/`10`
  layouts stay available via `SLOT_LAYOUT` for reproducible A/B replays. The
  legacy dedicated long slot is dissolved in the live hedge book (20% budget,
  40% at 2x flex when that slot is re-enabled in a base engine).
- **Leverage and sizing** (stage-1 probe / stage-2 full, risk caps). Probe
  entries halve the strategy's recommended TP1 (`PROBE_TP1_HALF`) so BE and
  trailing arm early; TP2 remains the strategy's recommendation.
- **The long overlay** (entry, SL, TP1, TP, BE, trailing, regime exit).

### The strategy owns
- **Identity**: `key`, `name`, `tier`, `weight`.
- **Short signal**: `evaluate()` / `vectorize()` returning trigger + proximity.
- **Reward multiples**: recommended `tp1_r`, `tp2_r`. The engine may halve TP1
  for a probe entry; it never changes the recommendation itself.
- **Time stop**: `time_stop_min` (how long the setup may run before TP1).
- **Timeframe(s)**: `timeframe` (the candle the signal arms on) and optional
  `confirm_timeframes` it reads for verification. Both can be more than one.

### Strategies must never contain
`be_r`, `trailing_start_r`, `trailing_distance_r`, `sl_atr_mult`, position size,
leverage, or order logic. The loader rejects unknown fields, and the engine
ignores any BE/trailing value a strategy supplies.

## Reward Multiples Are Honored 1:1

`tp1_r` and `tp2_r` are literal R multiples of the slot stop distance:

```
tp1_price = entry - tp1_r * sl_dist        # short
tp2_price = entry - tp2_r * sl_dist
```

There are no hidden multipliers. `tp1_r=1.8` is exactly 1.8R. Do not
reintroduce a `TP1_R_MULT` / `TP2_R_MULT` rescale.

Every strategy must set both targets. Long entries are engine-owned and always
carry a TP1 (partial trim) and a final TP.

## Universal Post-TP1 Exit (engine, all strategies and longs)

After TP1 fills:
- The stop locks **+0.2R of profit** (`TP1_LOCK_R=0.2`).
  - Short: stop = `entry - 0.2 * sl_dist` (below entry).
  - Long: stop = `entry + 0.2 * tp1_dist` (above entry).
- The runner then trails with a distance equal to the TP1 distance
  (`|entry - tp1_price|`), arming once price reaches at least the TP1 distance.
- BE ratchet and the standard trailing stop still apply before TP1.

BE trigger and trailing defaults are engine env knobs
(`BE_TRIGGER_R`, `BE_LOCK_R`, `TRAIL_START_R`, `TRAIL_DISTANCE_R`).

## Timeframes Are Declared In The Strategy

`timeframe` is declared in the strategy and is the execution frame whose
completed candle arms the entry. It is not set by the engine.
A strategy may read additional completed frames via `confirm_timeframes`,
using `completed_buckets()` + `align_completed()`. Only fully closed
higher-timeframe candles may influence a signal.
Cache-backed pool strategies must use a frame the feature cache computes:
**1m, 5m, or 15m**. Higher frames must be computed inside the plugin.
Allowed frames: `1m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 12h, 1d`.

## Single-Strategy Testing Law

Test **one strategy per run**. Never infer a candidate's edge from a portfolio
run.
Run the **full year** (`--start-index 0 --max-bars 0`), not a partial window.
Always record **annual trade frequency** and **slot usage** (how many times the
strategy hit slots 1–8).
Test each strategy at its declared TF, and for a TF sweep, one TF at a time.

Eligibility for the active pool (unchanged): ≥20 closed trades, positive return,
WR ≥ 60%, PF ≥ 1.30, max DD ≤ 15%, one-year isolated run.

### Required report format for a single-strategy test
Every single-strategy report must state, in this order:
1. **Cumulative PnL %** (return over the replay),
2. **Win rate %**,
3. **Max drawdown %**,
4. **1-year trade frequency** (annualized closed-trade count),
5. **Entry count per slot class**: `X5=`, `X4=`, `X3=`, `X2=`, `X1=`,
   `LongX1=`, `LongX2=`.

The offline tester emits this as one line via `format_report()` and stores the
raw data under `slot_usage` (per strategy/slot) and `slot_usage_by_tier`
(`5x/4x/3x/2x/1x/long_x1/long_x2`) in the summary JSON.

## Change Protocol (backup → test → promote → version)

1. **Backup** the current engine/offline tester.
2. **Improve** in `for_improvement/` and the offline tester only. Do not touch
   `live/` until the improvement is validated.
3. **Test** one strategy, full year, at its declared TF; record Ret%, WR, PF, DD,
   Freq, and slot usage.
4. **Promote** only verified changes into `live/` (and re-sync the root mirrors
   `strategies/`, `pool/`, `strategy_pool/` to stay byte-identical).
5. **Append** a version entry in `live/version.md`, bump `VERSION`, then commit.
   The version is appended only after the test verification passes.

Never touch `live/` before the offline test passes.

## Closed-Candle Fidelity

All signal math is evaluated on the last **closed** candle (`iloc[-2]` /
`completed()`). The forming bar is only for tick price and exit management.

## Engine Connection Topology

- `for_improvement/slot_engine.py` is the single source of execution logic.
- `live/slot_engine.py` (PluginSlotEngine) and
  `slot_engine_offline_testing.py` both load that base engine via `importlib`;
  neither re-implements exits.
- Offline is **not** connected to the live process or Gate. It replays CSV
  through `SimulatedExchange` and the identical engine core.

## Sub-Market Curated List (1–3 markets, live behavior)

Instead of auto-scanning 61 markets, the sub-market book trades a **curated list of 1–3 specific markets**. This avoids idle capital being spread across low-probability setups and concentrates the 35% sub-notional cap on the best candidates.

### Ownership & caps (v14.10.127+)
- **Short-only.** No sub-market longs.
- **Curated markets — 3 types:** metals / company / altcoins-memecoins. **Auto-pick** (`sub_market_auto_pick=true`) chooses, per type, the candidate whose trend is most *opposite* the main market (SOL) bias, so a bull metals market funds a LONG hedge while the main book is bearish (or vice-versa). Ties break on trend strength (score distance from 50).
  - Candidate pools (`sub_market_candidate_pools`), capped at `sub_market_pool_limit` (default **10**) per type to avoid scan lag:
    - metals: `XAU/USDT` (Gold, $342M), `XAUT/USDT` (Tether Gold, $43M)
    - company: `SKHYNIX/USDT` (SK Hynix, $94M)
    - altcoins_memecoins: `DOGE/USDT` ($215M), `PEPE/USDT` ($61M)
  - **Manual override:** set `sub_market_auto_pick=false` and list explicit `sub_markets`; the bot then trades exactly those (still 10M-barrier + volume-validated). Auto-pick and manual share the same slot pool and rules.
  - All candidates verified `swap=True, settle=USDT, active=True` on Gate and above the 10M USDT barrier. SHIB ($2.9M) and PEOPLE ($49K) fail the barrier.
- **Shared slot pool:** All curated sub-markets compete for the **same 5 slots (11–15)** and the **same 35% notional cap**. There is no per-market slot reservation — the sniper assigns the next free slot to whichever curated market has the best bearish score + confirmed signal + fresh 4/4 funnel.
- **35% notional cap** across all sub-market sleeves (`portfolio_cap * 0.35`).
- **Volume universe:** 24h quote volume ≥ **10,000,000 USDT** gate; markets below are skipped. When a user selects sub-markets, `_validate_sub_market_volume()` logs eligible vs. below-barrier markets each scan (`[SUB VOLUME] eligible ...` / `[SUB VOLUME] sub-markets below $10M ...`) so ineligible picks are flagged immediately instead of silently dropped.
- **Scan interval:** 60s, but only the 1–3 curated markets are scanned (not 61).
- **Leverage/sizing:** engine-owned (default 5x, 2% SL, 4% TP). Governor cells still apply per market once trained.
- **Hold cap:** `sub_market_max_hold_min=240` (4 hours). Stale sleeves close to free slots.
- **Volatility guard:** `max_atr_pct=8.0` so volatile meme/alt perps pass.
- **Training:** `train_enabled=false` / `train_require=false` on live: no per-market sub-market training; the engine uses SOL/USDT universal priors.

### 4/4 funnel confirmation (fresh transition required)
Entry fires only on a fresh transition from below 4/4 to exactly 4/4 on the current bar -- never on a stale setup that has been 4/4 for several bars.
All four parts must pass:
1. **Candle** -- 1m rejection candle: bearish close, upper wick >= 20% of range, close in lower half of range.
2. **Sweep** -- price broke the prior 1m low (structure confirmation).
3. **Volume** -- entry 1m volume above the 20-candle average.
4. **Trend** -- 5m tape not bullish and 5m RSI not rising.
A stale 4/4 (previous bar already 4/4) does **not** trigger entry.

### No fallback entries
Sub-market SHORT sleeves open only on confirmed strategy plugin signals (ALT_REJECT_SHORT). Structure-only entries (peak rejection without a strategy trigger) do not open a sleeve. **Confirmed strategy + funnel 4/4 only.**

### Entry timing (v14.10.121, v14.10.125)
- **Standard mode** (ATR ≤ 4%): bearish 1m + below EMA9 + rolled_over (lower high/close or broke prev low).
- **Volatile mode** (ATR > 4%): bearish 1m + below EMA9 only -- no rolled-over confirmation.
- **Momentum dump:** ATR > 4% + price down >3% in 5 bars + volume >1.2x avg + bearish 1m = immediate entry.
- **Chase guard:** max_chase_atr = 10.0.

### Sub-market slot lifecycle
- A closed/trimmed sleeve goes `open -> closing -> empty`. The manager must finalize `closing -> empty`. Watch for stuck `closing` slots in `sub_market_slots.json`.
- **[SUB SCAN]** logs per-cycle gate counts (`pass_score/exhaust/rsi/cooldown`).

### Risk controls
- **RSI floor for shorts:** `sub_market_rsi_floor` (default 30). Blocks new short entries when RSI < floor.
- **Cap enforcement on existing positions:** When total sub notional exceeds the 35% cap, trims open sleeves (worst unrealized PnL first).
- **Phase exit:** Hold the sleeve only while the market stays bearish. WEAK BEAR still counts as bearish; a fade to NEUTRAL/BULL for 2 scans closes the sleeve to rescan.

## ALT_REJECT_SHORT v2 — 60% WR achieved (v14.10.122)

Moved to 5m timeframe with volume + Bollinger Band confirmation:

| Filter | WR | Trades | PF | Total R |
|--------|-----|--------|-----|---------|
| 15m raw | 54.3% | 346 | 1.09 | 8.78 |
| 5m + lower_high | 54.5% | 312 | 1.13 | — |
| 5m + vol_mult 1.5 | 59.1% | 208 | 1.36 | — |
| 5m + vol_mult 1.5 + BB proximity | **61.9%** | 113 | 1.81 | — |

Configuration (in `live/strategies/alt_rejection_short.py`):
- timeframe: "5m" (was "15m")
- vol_mult: 1.5 (trigger bar volume > 1.5x 20-bar average)
- BB proximity: price within 0.5% of upper Bollinger Band (20,2)
- wick_min: 0.45, rsi_cap: 56, lower_high: True

Meets the 60% WR pool promotion bar. ALT_REJECT_SHORT is eligible for promotion
from research-only to active sub-market strategy.

## Per-market governor edge

Individual market governor files show positive SHORT edge in some markets
(e.g., SHORT|SWEEP 100% WR / avg_r 2.0). The pooled governor is negative
(~39-40%) because it averages across all markets. Sub-market scanning should
prioritize markets with positive per-market governor cells.

## Logging / monitoring
- `tail -f sim/logs/portfolio_engine.log` -- `SUB OPEN`, `SUB FUNNEL`,
  `sniper loop error`, `SUB CANDIDATE`.
- `tail -f sim/logs/terminal_dashboard.log` -- sub-market slot opens/closes.
- Grep: `SUB CANDIDATE`, `SUB STRATEGY`, `SUB OPEN`, `peak rejection`,
  `NameError`, `NO_CANDIDATE`, `REACHES_CANDIDATE_FOR`.
- `tail -f logs/sub_debug.log` -- early pipeline debug logging
  (NO_CANDIDATE / REACHES_CANDIDATE_FOR).

## SSH / Vultr connect guide

Server: `root@45.76.202.148`, key `~/.ssh/id_ed25519`, app dir `/root/v14-bot`.

### Connect
```bash
ssh -i ~/.ssh/id_ed25519 -o StrictHostKeyChecking=no root@45.76.202.148
```

### Deploy a single file (SCP)
```bash
scp -i ~/.ssh/id_ed25519 <local-path>/live/slot_engine.py \
    root@45.76.202.148:/root/v14-bot/live/slot_engine.py
```

### Validate on the server
```bash
ssh -i ~/.ssh/id_ed25519 root@45.76.202.148 \
    "cd /root/v14-bot && ./venv/bin/python -m py_compile live/slot_engine.py && echo OK"
```

### Bot process (tmux session `v14bot`, paper/dry run)
- Started as: `./venv/bin/python start_bot.py --supervisor-only --dry`
- Supervisor re-execs `slot_engine.py` as a child subprocess.
- `tmux ls` → lists the `v14bot` session
- `tmux attach -t v14bot` → attach (press `Ctrl+B, D` to detach)
- `tmux kill-session -t v14bot` → stop (supervisor will not auto-restart from outside)

### Restart the engine after a deploy
```bash
ssh -i ~/.ssh/id_ed25519 root@45.76.202.148 \
    "tmux kill-session -t v14bot 2>/dev/null; cd /root/v14-bot && tmux new-session -d -s v14bot ./venv/bin/python start_bot.py --supervisor-only --dry"
```

### Logs to monitor (sub-market)
- `tail -f /root/v14-bot/sim/logs/portfolio_engine.log` — `SUB OPEN`, `SUB FUNNEL`, `sniper loop error`
- `tail -f /root/v14-bot/sim/logs/terminal_dashboard.log` — sub slot opens/closes
- Grep: `SUB CANDIDATE`, `SUB STRATEGY`, `SUB OPEN`, `peak rejection`, `NameError`

### Important: clear `__pycache__` after every deploy
Python caches compiled bytecode in `live/__pycache__/`. If you SCP a new
`slot_engine.py` but leave the old `.pyc`, the server keeps running the stale
code and bugs will appear to persist. Always clear it after a deploy:

```bash
ssh -i ~/.ssh/id_ed25519 root@45.76.202.148 \
    "find /root/v14-bot -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; find /root/v14-bot -name "*.pyc" -delete 2>/dev/null"
```

Then restart the tmux `v14bot` session (see "Restart the engine after a deploy"
above). Confirm `DRY_RUN=true`, no errors, ~60s scan cycles.

### Verify fix is live
After restart, confirm no `NameError` on `[SUB OPEN]` and that confirmed
strategy signals can open SUB slots. Only then commit/push and append to
`live/version.md`.

## Offline single-strategy test: harness workarounds

`slot_engine_offline_testing.py --engine base` does not populate two fields the
shared engine needs, so short entries can be silently blocked even when the
strategy triggers correctly:

- `engine.last_market_data_time` is never set, so `allocate_and_enter()` treats
  the replay feed as stale and returns before sizing.
- `engine.entry_volume_ratio` is never set, so the per-level volume gate sees
  RVOL `0.0` and returns.

Run strategy-edge tests with these env knobs:

```
MARKET_DATA_STALE_SECS=999999999999 VOLUME_LEVEL1_MIN_RVOL=0 VOLUME_LEVEL2_MIN_RVOL=0 VOLUME_LEVEL3_MIN_RVOL=0 VOLUME_LEVEL4_MIN_RVOL=0 VOLUME_LEVEL5_MIN_RVOL=0 ENTRY_GATE_ENABLED=false python3 slot_engine_offline_testing.py --engine base --strategy <KEY>   --strategy-dir testing_strategies --strategy-timeframe 15m   --start-index 0 --max-bars 0 --quiet
```

## Live-readiness verdict

**Paper/Dry Run only. Not yet live.**

ALT_REJECT_SHORT v2 meets the 60% WR bar (61.9% WR / PF 1.81 on SOL full-year
5m backtest). Next steps:
1. Keep the current release deployed to Vultr and verify the live paper feed.
2. Wait for 3 open positions to close via 4h hold cap, freeing slots 11-13.
3. Monitor `logs/sub_debug.log` for NO_CANDIDATE / REACHES_CANDIDATE_FOR to
   see where candidates get filtered.
4. Watch for ALT_REJECT_SHORT first 4/4 funnel entry end-to-end (spread OK →
   fill in slippage → stop arms → exchange TP / polled exit).
5. Reassess live readiness after meaningful paper sample.

## Log audit — 2026-12-15 (v14.10.139)

Fixed in this release:
- `FUNNEL_FAIL` now carries `min=` and `fresh=` and distinguishes a genuine
  incomplete funnel from "4/4 but the prior bar was also 4/4".
- Volume audit separates `SUB_VOLUME_LOW` (below $10M) from
  `SUB_VOLUME_MISSING` (absent from the scan), and validates the markets the
  cycle actually picked after auto-pick.
- `SUB_AUTOPICK_EMPTY` is emitted when no market can be picked.
- TUI sub-market heading updated to LONG/SHORT (dual-side).

Next-update backlog:
- Rotate/truncate `logs/sub_debug.log`; it is append-only and unbounded.
- Decide whether dry-run should raise `dash_logger` above CRITICAL so rich
  info/warning lines also reach stdout (file telemetry already covers it).
- Reconcile `tests/test_sub_market_sleeves.py` with dual-side and the newer
  defaults (`max_atr_pct=8`, no forced short); 12 failures are pre-existing.

## Verified live state — 2026-12-15 (v14.10.139)

- Vultr `/root/v14-bot`, `DRY_RUN=true`, tmux `v14bot`, version `v14.10.139`.
- `SUB_SCAN attempted=25 ok=25 errors=0`; auto-pick runs every ~60s.
- Auto-pick: main `NEUTRAL` -> `XAG(WEAK BEAR)`, `EWY(BEAR)`, `LTC(BEAR)`.
- No open sub-market slots; last closed sleeve `AKAM` short at `+27.305`.
- Root cause of the earlier empty scans: ATR shape crash, fixed in `.138`
  (`high[1:] - low[1:]` aligned with prior close). Keep this check in mind when
  editing the scanner ATR/volume block.

### First sub-market LONG entries (2026-12-15, v14.10.142)

- `XRP` LONG, 1x, `SR_ORDERBLOCK_4H` FAKEOUT, entry 0.7555 (SL 0.7404 / TP 0.78572).
- `OPENAI` LONG, 1x, `SR_VWAP_1H` BREAKOUT, entry 1397.13 (SL 1369.19 / TP 1453.02).
- LONG leverage was governor-capped to 1x (hard cap 2x is active).
- Both are paper sleeves; SL/TP are poller-managed while `DRY_RUN=true`.
- Auto-pick rotated to `XAG(NEUTRAL) / OPENAI(BULL) / XRP(BULL)` and continues to
  scan 25/25 with zero errors.

### Sub-market funnel importance (v14.10.143)

Ranked: candle trigger > 5m-trend veto > volume confirmation > sweep bonus.
Entry now needs `3/4` with mandatory core `candle,volume,trend`; the sweep
alone can complete 4/4 but cannot rescue a missing core flag. Freshness is
measured against the 3/4 threshold (prior closed bar must be below it).

### Swing sleeve pool (v14.10.144)

- 5 swing slots (16-20), separate budget from sub-market scalper (slots 11-13).
- Swing entries: HTF close-of-candle (1h default), SR strategy trigger,
  ATR-multiplied SL/TP (2x SL / 4x TP default), LONG leverage capped at 2x.
- Swing exits: max hold 48h default, SL/TP hits, HTF trend fade after 3 scans.
- Swing budget: 30% of free margin default, 10% per-slot cap.
- Swing auto-pick shares candidate pools with sub-market auto-pick.
- Config keys: swing_enabled, swing_tf, swing_hold_hours, swing_sl_atr_mult,
  swing_tp_atr_mult, swing_risk_pct, swing_min_score, swing_auto_pick,
  swing_budget_pct, swing_slot_margin_pct, swing_leverage,
  swing_long_max_leverage, swing_pool_limit, swing_max_sl_pct,
  swing_max_slippage_pct.

