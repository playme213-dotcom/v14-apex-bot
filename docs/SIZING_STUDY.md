# Entry-sizing study — fixed vs compounding vs cumulative (v14)

Harness: `python3 -m mybot.sizing` on `SOL_USDT_1m_1year.csv`
(2025-11-25 → 2026-11-24, 509k bars, SOL −48% over the year). Same SHORT-only
signals and ATR chandelier exit for every row, so **the only variable is
sizing**. Start equity $10,000, 0.05% taker fee.

| Config | Return | PF | Max DD | Trades | Avg tranches |
|---|---|---|---|---|---|
| risk_only (risk 1.2%) | +22.65% | 1.432 | 15.2% | 133 | 1.00 |
| risk_aggressive (1.8%) | +33.04% | 1.415 | 21.95% | 133 | 1.00 |
| fixed_$1000 | +5.31% | 1.274 | 6.4% | 133 | 1.00 |
| fixed_$2000 | +10.61% | 1.274 | 12.28% | 133 | 1.00 |
| compound_10pct | +5.15% | 1.264 | 6.47% | 133 | 1.00 |
| compound_15pct | +7.60% | 1.258 | 9.54% | 133 | 1.00 |
| cumulative_risk (2 adds) | +37.20% | 1.450 | 23.45% | 133 | 2.35 |
| cumulative_compound | +8.36% | 1.274 | 10.10% | 133 | 2.35 |
| cumulative_3adds | +28.11% | 1.385 | 23.07% | 133 | 2.91 |

## Findings

- **Fixed size is the worst sizing.** A static $1000 yields 4x less return than
  risk scaling at the same signal set, because the stop distance (volatility)
  is exactly what should set notional. Fixed $2000 doubles return and doubles
  DD but still trails risk sizing by 2x.
- **Pure compounding ("bet 10–15% of equity") also underperforms.** It caps
  notional regardless of stop width and leaves most risk budget unused.
- **Risk scaling (`notional = equity * risk / stop_distance`) is the winner.**
  It normalises every trade to the same dollar risk and is the only mode that
  converts the edge efficiently.
- **Cumulative / pyramid entries increase return and PF** (risk_only +22.7% →
  cumulative_risk +37.2%, PF 1.432 → 1.450) but raise DD 15.2% → 23.5%. The
  extra adds are the second/third tranche of an already-winning short, so they
  improve PF rather than diluting it. Three adds are worse than two (DD 23.1%,
  return 28.1%) — **two adds is the sweet spot.**
- **Matched-DD head-to-head** (~13.6% DD): V14 9-strategy 10x = +25.59% at PF
  1.371 / 2,727 trades; my risk_only = +19.93% at PF 1.436 / 133 trades;
  my cumulative_risk = +24.43% at PF 1.477 / 15.9% DD. V14 still wins on raw
  return through trade breadth; the ensemble wins on efficiency.

## Recommendation

Keep the Governor's **risk-scaled** sizing as the base. If a cumulative option
is added to the live engine, cap it at **two adds**, gate each add on the trade
already being in profit by ≥1 ATR, and reserve the extra margin from the
shared pool so the DD budget is explicit (~15–20% at 10x conviction).
