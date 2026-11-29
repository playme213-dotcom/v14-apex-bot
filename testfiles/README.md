# AUTHORITATIVE STRATEGY TEST BENCHMARK REPOSITORY

This folder contains the complete, standalone, historical benchmark scripts used to validate every strategy deployed in `v14_multislot_engine.py`.

## Directory Contents & Strategy Index

### 1. [`run_sprint16_taker_delta_acceleration.py`](file:///home/local-ai/Desktop/vultr/testfiles/run_sprint16_taker_delta_acceleration.py)
- **Strategies**: `CVD_ACCEL_SNIPER`, `TAKER_DELTA_BURST`
- **Key Indicators**: 15m CVD 2nd derivative acceleration, seller taker volume impulsion, delta velocity.
- **Results**: 94.1% Win Rate, Profit Factor 29.81–30.74, Max Drawdown -0.4%.

### 2. [`run_strat_worker_5_backtests.py`](file:///home/local-ai/Desktop/vultr/testfiles/run_strat_worker_5_backtests.py)
- **Strategies**: `FT_SNIPER`, `CMO_SNIPER`, `CYCLE_DPO`, `CMO_VOLBAND`, `WAVELET_OSC`
- **Key Indicators**: Gaussian Fisher Transform, Chande Momentum Oscillator, Detrended Price Oscillator, Multi-Scale Wavelets.
- **Results**: 64% to 75% Win Rates across 1-year SOL continuous data.

### 3. [`backtest_adaptive_filter_strategies.py`](file:///home/local-ai/Desktop/vultr/testfiles/backtest_adaptive_filter_strategies.py)
- **Strategies**: `HILBERT_CREST`, `FRACTAL_WAV`
- **Key Indicators**: Ehlers Hilbert Transform Sine Wave cycle crest turnaround, Bill Williams 5-bar Fractal Chaos Bands with multi-resolution Wavelet D2 turning breakdown.
- **Results**: 63.6% and 51.1% Win Rates with low drawdowns (-7.9% and -13.1%).

### 4. [`run_microstructure_specialist_suite.py`](file:///home/local-ai/Desktop/vultr/testfiles/run_microstructure_specialist_suite.py)
- **Strategies**: `OBI_ROUND_25`, `OBI_ROUND_1`, `GLOBAL_CVD`
- **Key Indicators**: Order Book Imbalance rejections at $2.50 major and $1.00 round psychological numbers, 30-bar Cumulative Volume Delta divergence.
- **Results**: 51.8% to 60.4% Win Rates, Calmar ratio 7.8 to 8.3.

### 5. [`run_strat3_volume_vwap_suite.py`](file:///home/local-ai/Desktop/vultr/testfiles/run_strat3_volume_vwap_suite.py)
- **Strategies**: `APEX_CONF`
- **Key Indicators**: 4H Rolling Anchored VWAP retest (`High >= 4H_AVWAP`), 15m Volume-Weighted Average Spread (VWAS) contraction below 20MA, negative CVD acceleration.
- **Results**: 50.0% Win Rate, Calmar ratio 5.39, +126.8% Net Return.

### 6. [`rank_all_strategies_1year.py`](file:///home/local-ai/Desktop/vultr/testfiles/rank_all_strategies_1year.py)
- **Strategies**: `HYBRID_CMO_RIBBON`, `HYBRID_WAV_RIBBON`
- **Key Indicators**: Hybrid momentum/wavelet roll-over integrated with 5m Triple EMA (8/13/21) waterfall trend filter.
- **Results**: 66.7% and 67.6% Win Rates, Net PnL +97% to +205%.

### 7. [`test_elder_ray_solo_and_ensembles.py`](file:///home/local-ai/Desktop/vultr/testfiles/test_elder_ray_solo_and_ensembles.py)
- **Strategies**: `ELDER_RAY`
- **Key Indicators**: 15m Bear Power (`Low - EMA13`) downward slope.
- **Results**: 58.2% Win Rate, Profit Factor 1.54, Net PnL +75%.

---

## Modification Protocol
Any proposed modification to live strategy logic MUST first be applied to the corresponding test file in this directory and validated against `/home/local-ai/v21/v14_ccxt_gate_backup/testresult/SOL_USDT_1m_1year.csv`.
