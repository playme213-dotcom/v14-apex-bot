# V14 ENGINE & STRATEGY RULE BOOK

This is the canonical doctrine for the slot engine, strategy plugins, and the
offline tester. If code and this document disagree, the code is wrong. Read this
before touching any strategy or engine file.

---

## 1. Ownership Law (non-overlapping data)

Every field has exactly one owner. Duplicating a field in both a strategy and the
engine is a bug.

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
leverage, or order logic. The loader rejects
unknown fields, and the engine ignores any BE/trailing value a strategy supplies.

---

## 2. Reward Multiples Are Honored 1:1

`tp1_r` and `tp2_r` are literal R multiples of the slot stop distance:

```
tp1_price = entry - tp1_r * sl_dist        # short
tp2_price = entry - tp2_r * sl_dist
```

There are **no** hidden multipliers. `tp1_r=1.8` is exactly 1.8R. Do not
reintroduce a `TP1_R_MULT` / `TP2_R_MULT` rescale.

Every strategy must set both targets. Long entries are engine-owned and always
carry a TP1 (partial trim) and a final TP.

---

## 3. Universal Post-TP1 Exit (engine, all strategies and longs)

After TP1 fills:
- The stop locks **+0.2R of profit** (`TP1_LOCK_R=0.2`).
  - Short: stop = `entry - 0.2 * sl_dist` (below entry).
  - Long: stop = `entry + 0.2 * tp1_dist` (above entry).
- The runner then trails with a distance equal to the TP1 distance
  (`|entry - tp1_price|`), arming once price reaches at least the TP1 distance.
- BE ratchet and the standard trailing stop still apply before TP1.

---

## 4. Timeframes Are Declared In The Strategy

- `META.timeframe` is the execution frame whose **completed** candle arms the
  entry. It is not set by the engine.
- A strategy may read additional completed frames via `confirm_timeframes`,
  using `completed_buckets()` + `align_completed()`. Only fully closed
  higher-timeframe candles may influence a signal.
- The cache-backed pool strategies must use a frame the feature cache computes:
  **1m, 5m, or 15m**. Higher frames must be computed inside the plugin.
- Allowed frames: `1m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 12h, 1d`.

---

## 5. Single-Strategy Testing Law

- Test **one strategy per run**. Never infer a candidate's edge from a portfolio
  run.
- Run the **full year** (`--start-index 0 --max-bars 0`), not a partial window.
- Always record **annual trade frequency** and **slot usage** (how many times the
  strategy hit slots 1–8).
- Test each strategy at its declared TF, and for a TF sweep, one TF at a time.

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

---

## 6. Engine Connection Topology

- `for_improvement/slot_engine.py` is the single source of execution logic.
- `live/slot_engine.py` (PluginSlotEngine) and `slot_engine_offline_testing.py`
  both load that base engine via `importlib`; neither re-implements exits.
- Offline is **not** connected to the live process or Gate. It replays CSV
  through `SimulatedExchange` and the identical engine core.
- Strategy sources-of-truth now live under `live/`. The root `strategies/`,
  `pool/`, and `strategy_pool/` mirrors are kept byte-identical to `live/`.
  Edit `live/`, then re-sync the mirrors; never edit a mirror directly.

---

## 7. Change Protocol (backup → test → promote → version)

1. **Backup** the current engine/offline tester.
2. **Improve** in `for_improvement/` and the offline tester only. Do not touch
   `live/` until the improvement is validated.
3. **Test** one strategy, full year, at its declared TF; record Ret%, WR, PF, DD,
   Freq, and slot usage.
4. **Promote** only verified changes into `live/` (and re-sync mirrors).
5. **Append** a version entry in `live/version.md` and bump `VERSION`, then
   commit. The version is appended only after the test verification passes.

---

## 8. Closed-Candle Fidelity

All signal math is evaluated on the last **closed** candle (`iloc[-2]` /
`completed()`). The forming bar is only for tick price and exit management.
