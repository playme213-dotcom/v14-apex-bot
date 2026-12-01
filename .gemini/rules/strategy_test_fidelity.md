---
description: Mandatory 1:1 fidelity rule between trading strategies and their authoritative benchmark test files in testfiles/
globs: ["**/slot_engine.py", "**/v14_multislot_engine_nextgen.py", "**/testfiles/*.py"]
---

# STRATEGY TEST FIDELITY MANDATE

When implementing, modifying, tuning, or refactoring any trading strategy in `live/slot_engine.py` or `for_improvement/v14_multislot_engine_nextgen.py`:

1. **Mandatory Benchmark Test File Association**:
   Every strategy MUST have an authoritative standalone benchmark test file located inside the `testfiles/` folder (e.g., `run_strat_worker_5_backtests.py`, `run_microstructure_specialist_suite.py`, `backtest_adaptive_filter_strategies.py`, `run_strat3_volume_vwap_suite.py`, etc.).

2. **1:1 Exact Mathematical Fidelity**:
   The live bot's signal evaluation code in `evaluate_and_route_signals()` must strictly mirror the mathematical calculations, indicator parameters, rolling periods, and logic from the corresponding benchmark test script. Never introduce arbitrary or untested indicator simplifications.

3. **Closed Candle Validation (.iloc[-2])**:
   All strategy indicators and execution conditions must be evaluated on the closed bar (`.iloc[-2]`) to match backtest physics and avoid intra-candle repainting.

4. **Preserve Sovereign Decoupled Architecture**:
   Strategies are decoupled signal generators that only output directional strike triggers. Slots manage the capital and leverage. Do not hardcode leverage or order execution into the strategy profiles.
