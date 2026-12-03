# TradingView Strategy Research

These are short-side adaptations for the CSV replay engine. The slot engine
owns sizing, leverage, and exits, so each plugin only produces a causal signal
on completed candles. Pine source is not copied; the implementations below are
independent OHLCV versions of the published concepts.

| Plugin | Source concept | Implementation used here | Locked TF |
|---|---|---|---:|
| `TV_UTBOT_FLIP` | [UT Bot v2](https://docs.quantnomad.com/free-indicators/ut-bot-v2/introduction) | ATR(10, 3.0) trailing stop; bearish trend flip | `30m` |
| `TV_TTM_SQUEEZE` | [TTM Squeeze](https://school.stockcharts.com/doku.php?id=technical_indicators:ttm_squeeze), [Thinkorswim](https://toslc.thinkorswim.com/center/reference/Tech-Indicators/studies-library/T-U/TTM-Squeeze) | BB(20, 2) inside KC(20, 1.5 ATR); bearish release with negative regression momentum | `15m` |
| `TV_FIB_GOLDEN` | [Golden Ratio Fibonacci](https://www.tradingview.com/script/buSJAz8o-Golden-Ratio-Fibonacci-Trend-Confirmation-Strategy/), [TradingView Fibonacci tool](https://www.tradingview.com/support/solutions/43000518158-fibonacci-retracement-drawing-tool/) | Confirmed down leg; 50-61.8% retracement; RSI crosses below 50; 78.6% invalidation | `15m` |
| `TV_VCP_BREAK` | [Qullamaggie breakout](https://www.tradingview.com/script/BsdmGtMB-Quallamaggie-Breakout-with-Structural-Trend/), [VCP AGPro](https://www.tradingview.com/script/tLLz0piZ-Volatility-Contraction-Pattern-AGPro-Series/), [Minervini VCP scanner](https://www.tradingview.com/script/XKX8RJNc-VCP-Scanner-Minervini-Method/) | Contraction; failed 20-bar breakout or contraction-low breakdown; volume expansion | `4h` |

The locked timeframes above are the strongest observed timeframes in the
one-year native-short sweep, not a promotion decision. Run the full matrix
again after changing parameters before promoting a strategy to the live pool.

Reproduce the locked-timeframe runs without a timeframe override:

```bash
for key in TV_UTBOT_FLIP TV_TTM_SQUEEZE TV_FIB_GOLDEN TV_VCP_BREAK; do
  python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
    --strategy "$key" --run-id "tv_locked_${key,,}" --quiet
done
```

Sweep a research candidate across all supported timeframes by adding
`--strategy-timeframe 15m` (or `30m`, `1h`, `2h`, `4h`, `6h`, `12h`).

## Initial sweep results

These are native strategy shorts with the long overlay enabled. `Return` and
`WR` are from the `short` attribution block, so the long overlay cannot inflate
them. All four remain research candidates and none is eligible for the live
pool yet.

| Strategy | Best TF | Return | Trades | WR | PF | Eligible |
|---|---:|---:|---:|---:|---:|---|
| `TV_UTBOT_FLIP` | `30m` | +8.90% | 10 | 75.00% | 2.440 | No: fewer than 20 trades |
| `TV_TTM_SQUEEZE` | `15m` | +5.75% | 10 | 81.25% | 2.663 | No: fewer than 20 trades |
| `TV_FIB_GOLDEN` | `15m` | +5.88% | 4 | 85.71% | 4.593 | No: fewer than 20 trades |
| `TV_VCP_BREAK` | `4h` | +5.64% | 3 | 80.00% | 8.339 | No: fewer than 20 trades |

Promotion requires at least 20 trades, positive return, win rate at least 60%,
profit factor at least 1.30, and maximum drawdown at most 15%.

## Locked Filter Configuration (Validated)

The offline testing engine's `--no-entry-filters` flag is preset to a tight-filter
combination validated across all 18 testing strategies on the 1-year SOL CSV:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --no-entry-filters --run-id <run-id> --quiet
```

This resolves to: macro regime gate + VWAP/ADX entry gate + funnel proximity gate
with `--block-relaxed` consensus override.

| Config | Return | Trades | WR | PF | Max DD |
|---|---:|---:|---:|---:|---:|
| No filters | +111.3% | 2,857 | 69.06% | 1.414 | 38.59% |
| Macro+VWAP+Funnel | +129.99% | 1,102 | 74.23% | 1.876 | 24.98% |
| **Macro+VWAP+Funnel+Block-Relaxed (locked)** | **+200.74%** | **657** | **79.76%** | **3.062** | **13.28%** |

To bypass the preset and test raw signals without any gate, pass individual
`--enable-macro-filter`, `--enable-vwap-filter`, `--enable-funnel-filter` flags
without `--block-relaxed`.
