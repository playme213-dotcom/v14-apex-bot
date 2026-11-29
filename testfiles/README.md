# AUTHORITATIVE STRATEGY TEST BENCHMARK REPOSITORY

This folder contains the complete, standalone, historical benchmark scripts used to validate every strategy deployed in `v14_multislot_engine.py`, alongside the comprehensive 394-test suite from the `v21` research archive.

---

## 1. Primary Mapping for the 16 Production Strategies

Every live strategy in `v14_multislot_engine.py` is directly linked to its primary test benchmark file in this directory:

| Strategy Key | Tier | Primary Benchmark Test File | Core Indicators & Logic | Target Backtest Metrics |
|---|---|---|---|---|
| **`CVD_ACCEL_SNIPER`** | T1 (5x) | [`run_sprint16_taker_delta_acceleration.py`](run_sprint16_taker_delta_acceleration.py) | 15m CVD 2nd derivative acceleration $\le 0$ & 15m bar delta $\le 0$ | WR: 94.1% \| PF: 30.74 \| DD: -0.4% |
| **`TAKER_DELTA_BURST`** | T1 (5x) | [`run_sprint16_taker_delta_acceleration.py`](run_sprint16_taker_delta_acceleration.py) | 15m delta $\le 0$, velocity $\le 0$, acceleration $\le 0$ | WR: 94.1% \| PF: 29.81 \| DD: -0.4% |
| **`FT_SNIPER`** | T1 (5x) | [`run_strat_worker_5_backtests.py`](run_strat_worker_5_backtests.py) | 5m median Fisher Transform $\ge 1.40$ + bear close rollover | WR: 75.0% \| Net PnL: +162% \| DD: -6.9% |
| **`CMO_SNIPER`** | T1 (5x) | [`run_strat_worker_5_backtests.py`](run_strat_worker_5_backtests.py) | 5m CMO(14) $\ge 45.0$ + bar momentum flip down ($\Delta c < 0$) | WR: 72.0% \| Net PnL: +126% \| DD: -6.9% |
| **`HILBERT_CREST`** | T1 (5x) | [`backtest_adaptive_filter_strategies.py`](backtest_adaptive_filter_strategies.py) | Ehlers Hilbert Sine Wave & Lead Sine cross down (`lead < sine`, `sine > 0.15`) | WR: 63.6% \| PF: 2.42 \| DD: -7.9% |
| **`OBI_ROUND_25`** | T1 (5x) | [`run_microstructure_specialist_suite.py`](run_microstructure_specialist_suite.py) | \$2.50 round level rejection + upper wick $\ge 1.2\times$ body + bear bar | WR: 60.4% \| PF: 2.05 \| DD: -12.2% |
| **`HYBRID_CMO_RIBBON`**| T2 (4x) | [`rank_all_strategies_1year.py`](rank_all_strategies_1year.py) | CMO(14) $\ge 35$ rollover + 5m Triple EMA 8/13/21 downtrend alignment | WR: 67.6% \| Net PnL: +97% \| DD: -15.5% |
| **`HYBRID_WAV_RIBBON`**| T2 (4x) | [`rank_all_strategies_1year.py`](rank_all_strategies_1year.py) | Multi-scale Wavelet confluence + 5m Triple EMA 8/13/21 breakdown | WR: 66.7% \| Net PnL: +205% \| DD: -16.2% |
| **`ELDER_RAY`** | T2 (4x) | [`test_elder_ray_solo_and_ensembles.py`](test_elder_ray_solo_and_ensembles.py) | 15m Bear Power (`Low - EMA13`) slope turning downward | WR: 58.2% \| Net PnL: +75% \| DD: -18.4% |
| **`GLOBAL_CVD`** | T2 (4x) | [`run_microstructure_specialist_suite.py`](run_microstructure_specialist_suite.py) | 30-bar swing high price test with CVD divergence ($< 70\%$ prior peak) | WR: 52.8% \| Net PnL: +174% \| DD: -22.3% |
| **`OBI_ROUND_1`** | T2 (4x) | [`run_microstructure_specialist_suite.py`](run_microstructure_specialist_suite.py) | \$1.00 psychological round rejection + upper wick $\ge 1.1\times$ body | WR: 51.8% \| PF: 1.66 \| DD: -10.8% |
| **`FRACTAL_WAV`** | T2 (4x) | [`backtest_adaptive_filter_strategies.py`](backtest_adaptive_filter_strategies.py) | 5-bar Bill Williams Fractal Band tap + Wavelet D2 turning breakdown | WR: 51.1% \| PF: 1.68 \| DD: -13.1% |
| **`CYCLE_DPO`** | T3 (3x) | [`run_strat_worker_5_backtests.py`](run_strat_worker_5_backtests.py) | 5m DPO(20) shifted by 11 bars turning downward from positive cycle crest | WR: 65.4% \| Net PnL: +138% to +655% |
| **`CMO_VOLBAND`** | T3 (3x) | [`run_strat_worker_5_backtests.py`](run_strat_worker_5_backtests.py) | CMO $\ge 35$ rejection at upper dynamic volatility envelope | WR: 65.8% \| Net PnL: +75% to +300% |
| **`WAVELET_OSC`** | T3 (3x) | [`run_strat_worker_5_backtests.py`](run_strat_worker_5_backtests.py) | Multi-scale oscillator confluence between DPO, CMO Volband, and Fisher | WR: 64.3% \| Net PnL: +79% to +310% |
| **`APEX_CONF`** | T3 (3x) | [`run_strat3_volume_vwap_suite.py`](run_strat3_volume_vwap_suite.py) | 4H Rolling Anchored VWAP retest + 15m VWAS contraction + CVD accel $\le 0$ | WR: 50.0% \| Net PnL: +127% \| Calmar: 5.39 |

---

## 2. Complete Archive Suite (394 Test Files)

In addition to the primary 16 strategy files, this directory preserves all 394 historical backtesting, evaluation, tuning, and diagnostic files generated during the V14 project lifecycle:

- **180 `run_*.py` backtest suites**: Full 1-year simulations across leverage (1.0x, 3.0x, 5.0x, 10.0x), fee stress testing, volatility filters, and multi-asset evaluations.
- **109 `test_*.py` scenario tests**: Dedicated micro-tests for indicators, order-book mechanics, slippage impact, and fill verification.
- **34 `evaluate_*.py` comparative scripts**: Cross-strategy correlation, drawdown heatmaps, and ensemble scoring matrices.
- **Diagnostics and Optimizers**: Includes adaptive filter benchmarks, Kalman filters, Wavelet decomposition suites, and microstructure delta analytics.

---

## 3. Modification Protocol

Any proposed modification to live strategy logic MUST first be applied to the corresponding test file in this directory and validated against `/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv`.
