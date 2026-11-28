# CONSOLIDATED STRATEGY PERFORMANCE & TRADE AUDIT
## Comprehensive Comparison Across All Strategy Iterations (Manual, Automated & Swarm)

All historical and current backtest logs, equity curves, and trade journals have been consolidated into [`/home/local-ai/v21/STRATEGY_RESULTS/`](file:///home/local-ai/v21/STRATEGY_RESULTS/).

---

## 1. Master Performance Audit Table

| # | Strategy / Run Name | Trades | Win Rate | Net PnL ($) | Return (%) | Profit Factor | Status / Evaluation |
|---|---|:---:|:---:|:---:|:---:|:---:|---|
| **1** | 1. Baseline Discretionary Bot | 599 | 57.4% | $-1,031.26 | -10.31% | 0.96 | Historical Loss |
| **2** | 2. Selective Indicator Bot | 644 | 63.5% | $-1,644.69 | -16.45% | 0.91 | Historical Loss |
| **3** | 3. Manual June Log v1 | 6 | 50.0% | $-850.96 | -8.51% | 0.78 | Historical Loss |
| **4** | 4. Manual June Log v2 | 3 | 33.3% | $-225.31 | -2.25% | 0.94 | Historical Loss |
| **5** | 5. Elite Pro Model v1 (Original Dataset) | 73 | 35.6% | +$2,882.12 | +28.82% | 1.56 | Profitable |
| **6** | 6. Master Pro Engine Baseline (6M) | 144 | 36.1% | +$7,904.43 | +79.04% | 1.64 | Profitable Benchmark |
| **7** | 7. Grand Unified Swarm (1.0x Spot (Safe)) | 175 | 44.6% | +$5,772.51 | +57.73% | 2.24 | Apex Production (1.0x, DD: -2.72%) |
| **8** | 7. Grand Unified Swarm (3.0x Prop Sweet Spot) | 175 | 44.6% | +$26,048.91 | +260.49% | 2.21 | Apex Production (3.0x, DD: -8.13%) |
| **9** | 7. Grand Unified Swarm (5.0x Max Strike) | 175 | 44.6% | +$60,998.84 | +609.99% | 2.20 | Apex Production (5.0x, DD: -12.58%) |

---

## 2. Directory Contents in `/home/local-ai/v21/STRATEGY_RESULTS/`

- [`SWARM_GRAND_UNIFIED_METRICS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_METRICS.json): Comprehensive summary of the Grand Unified Swarm model across 1x, 3x, and 5x leverage tiers.
- [`SWARM_GRAND_UNIFIED_TRADES_3X.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_TRADES_3X.json): Full 175-trade log for the recommended 3x leverage model (+260.5% return, -8.13% DD).
- [`SWARM_GRAND_UNIFIED_TRADES_1X.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_TRADES_1X.json): 175-trade log for 1x spot preservation tier (+57.7% return, -2.72% DD).
- [`SWARM_GRAND_UNIFIED_TRADES_5X.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_GRAND_UNIFIED_TRADES_5X.json): 175-trade log for 5x max strike tier (+610.0% return, -12.58% DD).
- [`pro_strategy_master_log_6m.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/pro_strategy_master_log_6m.json): Full 144-trade journal for the baseline pro 6-month model.
- [`pro_strategy_master_log.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/pro_strategy_master_log.json): Full 73-trade journal for the initial +28.8% model.
- [`trades_discretionary.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/trades_discretionary.json): 599 historical baseline bot trades.
- [`trades_selective.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/trades_selective.json): 644 historical selective indicator trades.
- [`manual_trades_jun.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/manual_trades_jun.json) & [`manual_equity_jun.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/manual_equity_jun.json): Historical June manual discretionary logs v1.
- [`manual_trades_jun_v2.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/manual_trades_jun_v2.json) & [`manual_equity_jun_v2.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/manual_equity_jun_v2.json): Historical June manual discretionary logs v2.
- [`CONSOLIDATED_PERFORMANCE_AUDIT.csv`](file:///home/local-ai/v21/STRATEGY_RESULTS/CONSOLIDATED_PERFORMANCE_AUDIT.csv): Exported comparison metrics in tabular CSV format.
