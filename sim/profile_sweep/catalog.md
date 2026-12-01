# V14 Profile Catalog

Full-year SOL/USDT replay, 1m data, 2025-11-25 to 2026-11-24, start equity $1,100.
Fees: Gate taker 0.05% per side, market orders. Long-only slot is fixed 1x.

| Profile | Strategy pool | Risk per trade / combined | Return | WR | PF | Max DD | Peak notional |
|---|---|---:|---:|---:|---:|---:|---:|
| Conservative | CVD, TREND_KST | 2.00% / 6.0% | +104.85% | 66.23% | 2.530 | 7.65% | 67.9% |
| Balanced | CVD, TAKER, CARTER, PROP | 2.00% / 6.0% | +158.98% | 71.11% | 2.941 | 10.08% | 104.0% |
| **Growth (default)** | CVD, TAKER, CARTER, PROP | 2.25% / 6.5% | **+160.46%** | **72.57%** | **3.106** | **10.90%** | **104.0%** |
| Return-max | CVD, TAKER, CARTER, PROP, KST, CYCLE | 2.25% / 6.5% | +170.17% | 68.77% | 2.473 | 12.81% | 104.0% |
| Broad | All 22 strategies | 2.00% / 6.0% | +114.32% | 67.00% | 2.151 | 17.09% | 100.8% |

Strategy keys:
- CVD = CVD_ACCEL_SNIPER
- TAKER = TAKER_DELTA_BURST
- CARTER = CARTER_SQZ
- PROP = PROP_VWAS
- KST = TREND_KST
- CYCLE = CYCLE_DPO

Shared settings: SLOT_LAYOUT=10, STAGE2_PROX_MIN=25, STAGE2_PROX_MAX=90,
SHORT_MIN_VWAP_DIST_PCT=1.0, SHORT_ADX_MIN=22, SHORT_ADX_MAX=40,
MACRO_EMA_MAX=0.998,
LONG_BULL_TP_R=3.0, LONG_BULL_SL_ATR=1.5, LONG_REPLACE_SCORE_MARGIN=8.

## Default profile (saved in code)

### Standalone plugin engine (`live/slot_engine.py`)

The plugin engine defaults to the same four-strategy core plus a tighter,
full-year validated hold/risk/exit profile:

| Setting | Value |
|---|---:|
| `MAX_TRADE_RISK_PCT` | 1.75% |
| `MAX_COMBINED_RISK_PCT` | 5.5% |
| `MAX_PORTFOLIO_NOTIONAL_PCT` | 6.0% |
| `MAX_SLOT_NOTIONAL_PCT` | 6.0% |
| `SLOT_TIME_STOP_MIN` | 660 |
| `TP2_R_MULT` | 1.95 |

Result: **+213.72%**, 73.09% WR, **3.428 PF**, **9.72% max DD**, 223 trades,
`$1,100 -> $3,450.88`. Baseline before tuning was +160.46% / 3.106 PF / 10.90% DD.
The previous slot profile was +178.39% / 3.265 PF / 7.77% DD; longer holds
trade roughly two points of drawdown for a materially higher return.
The base engine keeps its own defaults and still reproduces +160.46%.

Reproduce:

```bash
python3 bot.py --engine live/slot_engine.py --equity 1100 \
  --run-id slot_final --cache sim/cache/sol_1y_ai_base_v2.npz --quiet
```

The engine and `bot.py` now default to exactly the Growth pool. No environment
overrides are required:

```bash
python3 bot.py --equity 1100 --run-id defaults_hybrid_v3 \
  --cache sim/cache/sol_1y_ai_base_v2.npz --quiet
```

Verified result: `sim/results/fast_replay_summary_defaults_hybrid_v3.json`
(+160.46%, 72.57% WR, 3.106 PF, 10.90% DD, 226 trades, $396.91 fees,
$1,100 -> $2,865.06). This is the validated four-strategy pool and long overlay
run against the historical `MACRO_EMA_MAX=0.998` bear band. The older
`+162.46%` baseline used a macro state that a later cache rebuild had widened;
it is no longer the reproducible default.

Machine-readable canonical config: `sim/profile_sweep/best_strategy_config.json`.

## Replacement sweep

All 18 unused strategies were tested as direct replacements for the weakest
winning-pool strategy, `PROP_VWAS`, holding risk, filters, layout, and the long
overlay constant. **No replacement beat the four-strategy incumbent.**

| Replacement | Return | WR | PF | Max DD |
|---|---:|---:|---:|---:|
| CYCLE_DPO | +122.79% | 70.68% | 3.034 | 10.76% |
| ELDER_RAY | +121.20% | 70.09% | 2.707 | 10.56% |
| OBI_ROUND_1 | +120.67% | 70.10% | 2.677 | 10.67% |
| TREND_KST | +116.89% | 66.96% | 2.412 | 10.13% |
| HYBRID_CMO_RIBBON | +113.42% | 69.18% | 3.169 | 8.23% |
| FT_SNIPER | +108.15% | 69.18% | 2.972 | 9.84% |
| Incumbent (PROP_VWAS) | +160.46% | 72.57% | 3.106 | 10.90% |

Decision: keep `CVD_ACCEL_SNIPER`, `TAKER_DELTA_BURST`, `CARTER_SQZ`,
`PROP_VWAS`, plus the fixed-1x `LONG_BULL` overlay. Full rows:
`sim/profile_sweep/profiles.json`.
