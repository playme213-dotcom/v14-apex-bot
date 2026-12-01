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

Only this folder is loaded. The live `strategies/` folder is not touched.
