# 100% annual PnL — feasibility and levers

This note records what the one-year SOL replay actually supports. It exists so
the 100% target is pursued with measured risk, not wishful sizing.

## Verified full-year edge (isolated)

`SR_SWING_4H`, full year (`SOL_USDT_1m_1year.csv`, 2025-11-26 → 2026-11-24),
rule-free shadow book, 0.1 SOL (~6.2% of a $220 account) at 1x:

| Book | Trades | Net $ | Net % | WR | PF | Max DD |
|---|---|---|---|---|---|---|
| Short | 322 | +5.65 | +2.57% | 41.9% | 1.17 | 2.9% |
| Long | 292 | −3.77 | −1.71% | 41.4% | 0.88 | 2.8% |
| All | 614 | +1.88 | +0.85% | 41.7% | 1.03 | 2.8% |

SOL itself fell 48% over the same year, so a short book is the right side; the
long half is a net drag and is now skipped by default (`SR_LONG_SIDE_ENABLED`).

Short exit economics: SL 137 trades −$29.62, TIME_STOP 157 +$19.11, TP1 28
+$16.15. The edge is carried by time-stops and TP1; full stops are the leak.

## What 100% would require

Scaling is linear in notional and drawdown until slots collide:

- 100% ÷ 2.57% ≈ **38.9x** the shadow notional.
- 2.9% DD × 38.9 ≈ **113% drawdown** — i.e. ruin before the year ends.
- At the engine's 5x conviction ceiling (~25x shadow notional) the pro-rata
  expectation is ~64% return with ~72% DD; still not 100%, and beyond any sane
  risk budget.

So 100%/yr is **not reachable from this edge and this year without accepting
ruin-level drawdown**. The constraint is the edge (PF 1.17, 41.9% WR), not the
execution size.

## Levers that can actually move the number

1. **Raise PF / WR** — the only durable path. The SL book (avg MFE 0.51R) is the
   target: a first-15m rejection filter or an S/R room check would cut the 137
   full stops, which cost −$29.62 for +$5.65 net.
2. **More verified strategies** — only `SR_SWING_4H` short clears an isolated
   full-year positive. `SR_VWAP_1H` (+1.76 mid-window) and `SR_DONCHIAN_1H`
   (+0.68 mid-window) both turn negative over the full year (−0.48, −2.71).
   Do not promote from partial windows.
3. **Risk scaling** — explicit and capped. Set a DD budget (e.g. 20%) and size
   to `target_scale = min(DD_budget / observed_DD, hard_cap)`. For 20% DD that is
   ~6.9x shadow notional ≈ **+17.7% expected**, not 100%.
4. **Compounding** — sizing off equity already compounds; it does not change the
   edge or the DD ratio.

## Current decision

- Keep `SR_SWING_4H` as the only enabled live strategy.
- Trade the short side only by default; long setups are logged and skipped.
- Report the realistic band (~12–18%/yr at 5x conviction with a 15–20% DD cap)
  rather than promising 100%.

## Update — 9-strategy live set at 10x ATR (v14.10.170)

The edge is materially better than the single-SR study above. The filtered
9-strategy live set (`BB_UPPER_REJECT, CARTER_SQZ, CVD_ACCEL_SNIPER,
DONCHIAN_FAIL, OBI_ROUND_25, PROP_VWAS, TAKER_DELTA_BURST, FT_STOCH,
HILBERT_CREST`) was replayed full-year through the live Governor engine:

| 4h ATR stop | Return | PF | Max DD | Trades | Fees |
|---|---|---|---|---|---|
| 8x | +22.39% | 1.327 | 15.48% | 2,908 | $1,449 |
| **10x** | **+25.59%** | **1.371** | **13.59%** | 2,727 | $1,353 |

Widening the stop keeps cutting the documented SL leak: return rises while
drawdown *falls*. A 1h re-entry cooldown was tested and is worse
(+8.75%, PF 1.20, DD 22.16%); the 15m cooldown stays.

At the measured ~14% DD the return is ~+26%/yr — still well short of 100%.
The 100% figure remains reachable only by scaling notional into ruin-level
drawdown, which this repo declines to do. The remaining durable levers are the
same: raise PF/WR, add verified strategies, or size to an explicit DD budget.

### Stop-multiple extension (12x / 14x)

| 4h ATR stop | Return | PF | Max DD | Trades | Return/DD |
|---|---|---|---|---|---|
| **10x** | **+25.59%** | 1.371 | 13.59% | 2,727 | **1.88** |
| 12x | +24.61% | 1.394 | 11.18% | 2,639 | **2.20** |
| 14x | +19.24% | 1.343 | 9.58% | 2,590 | 2.01 |

10x stays the default because it maximises raw (cumulative) return, which is
the stated target. 12x is the better *risk-adjusted* setting (Calmar 2.20 vs
1.88) and can be selected when a tighter DD budget is required. Beyond 12x the
edge decays: fewer trades, lower win rate, lower return.
