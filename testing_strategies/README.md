# Testing Strategy Plugins

Drop strategy plugin files here to simulate them offline against the CSV.
Each file must export `META` and a strategy class with `evaluate()` and
`vectorize()`, matching the contract in `live/strategy_api.py`.

Run:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies
```

For a clean one-year run that builds or reuses the vector cache:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --cache sim/cache/offline_testing_features.npz --build-cache
```

Each `vectorize()` must return trigger and proximity arrays aligned to every
1m CSV row. Results are written under `sim/results/offline_summary_<run-id>.json`.
Generated caches, logs, state, and results are ignored by Git.

Every plugin declares a locked `META.timeframe`. For timeframe sweeps, override
it with `--strategy-timeframe` using `15m`, `30m`, `1h`, `2h`, `4h`, `6h`, or
`12h`.

A single plugin may combine several indicators and may read a higher timeframe
for confirmation. Keep the entry timeframe in `META.timeframe`, build the
confirmation frame with `sim.gold_features.completed_buckets()`, and align it
with `align_completed()`. This keeps multi-timeframe logic causal and inside one
strategy file. See `bb_kdj_trend_confluence.py` and
`sr_bb_trend_confluence.py` in `testing_strategies_single/`.

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies_single \
  --strategy ST_REVERSAL --strategy-timeframe 15m --run-id st_15m --quiet
```

Only this folder is loaded. The live `strategies/` folder is not touched.
