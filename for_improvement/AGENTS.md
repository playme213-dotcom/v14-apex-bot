# AGENTS.md — Engine Improvement Workspace

Scope: everything under `for_improvement/`. The full doctrine lives in
`STRATEGY_RULES.md` at repo root; read it first. Current version: `v14.10.108`.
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
- **Slots, tiers and budget** (the 7-slot short book + dedicated slot 8 long):
  5x=30%, 4x=25%, 3x=20%, 2x=15% split across two slots, and 1x=10% split
  across two slots. The long slot is separate at 20% notional, 40% at 2x flex.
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

## Sub-Market Auto-Sniper (live behavior)

The current bot runs a dedicated bearish short sniper on alt/USDT sub-markets
while the trained main engine (SOL/USDT by default) keeps running. Sub-market
sleeves trade during idle main-market time and are **not** closed by a main
market regime change (no `MAIN_BEARISH_PRIORITY` close).

### Ownership & caps
- **Short-only.** No sub-market longs.
- **35% notional cap** across all sub-market sleeves (`portfolio_cap * 0.35`).
- **Scan interval:** 60s (default `SUB_MARKET_SCAN_INTERVAL=60`, up to 61 markets).
- **Volume filter:** `sub_market_min_volume_usdt` default `$50,000`; low-volume
  markets are skipped before strategy evaluation.
- **Leverage/sizing:** engine-owned (default 5x, 2% SL, 4% TP). Governor cells
  still apply per market once trained.

### 4/4 funnel confirmation (fresh transition required)
Entry fires only on a fresh transition from below 4/4 to exactly 4/4 on the
current bar -- never on a stale setup that has been 4/4 for several bars.
All four parts must pass:
1. **Candle** -- 1m rejection candle: bearish close, upper wick >= 25% of range,
   close in lower half of range.
2. **Sweep** -- price broke the prior 1m low (structure confirmation).
3. **Volume** -- entry 1m volume above the 20-candle average.
4. **Trend** -- 5m tape not bullish and 5m RSI not rising.
A stale 4/4 (previous bar already 4/4) does **not** trigger entry.

### Peak rejection scoring
Flags altcoins that topped out and are rolling over: within 5% of the 20-bar
high, peaked within the last 5 bars, and the last completed candle is bearish.
Peak rejection feeds the candidate score and the fallback entry.

### Fallback entry (1x probe)
When no SHORT strategy plugin fires but the market shows strong bearish
structure (peak rejection within 5% / 5 bars) **and** a fresh 4/4 funnel is met,
a `PEAK_REJECTION_PROBE` 1x probe entry may still open. This avoids blindly
entering on structure alone -- the funnel must confirm first.

### Training
- `train_enabled=false` / `train_require=false` on the live deployment: no
  per-market sub-market training; the engine uses SOL/USDT universal priors
  (`SOL_PRIOR` fallback) instead.
- Per-market training only runs for operator-selected custom markets when
  explicitly enabled.

### Logging / monitoring
- `tail -f sim/logs/portfolio_engine.log` -- `SUB OPEN`, `SUB FUNNEL`,
  `sniper loop error`, `SUB CANDIDATE`.
- `tail -f sim/logs/terminal_dashboard.log` -- sub-market slot opens/closes.
- Grep: `SUB CANDIDATE`, `SUB STRATEGY`, `SUB OPEN`, `peak rejection`.

### Known bug (fixed)
- `[SUB OPEN]` debug log referenced an out-of-scope `score` (`NameError`),
  crashing the peak-rejection fallback on open. Now reads
  `candidate.get("score", 0.0)`.

### In `for_improvement/` (base engine, not yet deployed to live)
- **Long funnel mirror** -- bullish 4/4 criteria (lower wick rejection, swept
  prior low, volume, 15m flow inflow).
- **Long funnel gate check** -- blocks long entries when the bullish funnel is
  incomplete.
These follow the standard change protocol: test in `for_improvement/` and the
offline tester, then promote to `live/` only after verification.






### Entry timing improvements (added v14.10.110)
- **Strategy-confirmed vs fallback entries:** When a SHORT strategy plugin fires, entry is "strategy" type with full size. When no plugin fires but peak rejection + 4/4 funnel met, entry is "fallback" (PEAK_REJECTION_PROBE) with reduced size.
- **Fallback min score:** `sub_market_fallback_min_score` (default 75). Fallback entries require a much higher bearish score than strategy entries (default 45).
- **Fallback size multiplier:** `sub_market_fallback_size_mult` (default 0.5). Fallback entries open at half notional.
- **Fallback volume confirmation:** `sub_market_fallback_volume_mult` (default 1.5). Fallback entries require 1.5x average 1m volume; strategy entries require 1.0x.
- **Entry timing logs size:** `[SUB OPEN]` now shows `strategy (size 1.0x)` or `fallback (size 0.5x)` for auditability.

### Risk controls (added v14.10.109)
- **RSI floor for shorts:** `sub_market_rsi_floor` (default 30). Blocks new short entries when RSI < floor — prevents shorting oversold assets (catching falling knives). AMD (RSI 19.55), AMAT (RSI 25.27), ANT (RSI 24.06) would all be blocked.
- **Cap enforcement on existing positions:** When total sub notional exceeds the 35% cap, the sniper trims open sleeves (worst unrealized PnL first) until under cap — not just blocking new entries.
- **Fallback entries remain 1x probe:** `PEAK_REJECTION_PROBE` entries require peak rejection + fresh 4/4 funnel; no strategy-plugin confirmation.

## Redeploy-to-test rule
Every change to `live/` must be redeployed to Vultr and tested in paper/Dry Run
before it is considered verified. Do not mark a fix or improvement as done based
on a local compile alone.

1. Patch `live/` (only after `for_improvement/` + offline tester pass).
2. Sync to Vultr via `connect.sh`, restart the tmux `v14bot` session
   (`--supervisor-only --dry`).
3. Confirm in logs: `SUB OPEN`, `SUB FUNNEL`, no `sniper loop error`,
   no `NameError`.
4. Only then commit + push and append a version entry in `live/version.md`.

## SSH / Vultr redeploy & test guide

Server: `root@45.76.202.148`, key `~/.ssh/id_ed25519`, app dir `/root/v14-bot`.

### Connect
```
ssh -i ~/.ssh/id_ed25519 root@45.76.202.148
```

### Deploy a single file (SCP)
```
scp -i ~/.ssh/id_ed25519 <local-path>/live/slot_engine.py \
    root@45.76.202.148:/root/v14-bot/live/slot_engine.py
```

### Validate on the server
```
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
code and the `NameError` will appear to persist. Always clear it after a deploy:

```
ssh -i ~/.ssh/id_ed25519 root@45.76.202.148     "rm -rf /root/v14-bot/live/__pycache__"
```

Then restart the tmux `v14bot` session (see "Restart the engine after a deploy"
above).

### Verify fix is live
After restart, confirm no `NameError` on `[SUB OPEN]` and that a peak-rejection fallback can open a SUB slot. Only then commit/push and append to `live/version.md`.
