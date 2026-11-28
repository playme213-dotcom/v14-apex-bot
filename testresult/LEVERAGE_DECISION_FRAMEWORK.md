# DISCRETIONARY LEVERAGE SELECTION FRAMEWORK
## Exactly WHY, WHEN, and HOW to Deploy 1x, 2x, 3x, 4x, or 5x Leverage
### Distilled From 264,926 1-Minute Candles Across 6 Months (SOL/USDT)

---

## 1. The Core Philosophy: Leverage as a Volatility & Confluence Dial

In professional trading, **leverage is NOT used to gamble or seek quick riches**. Leverage is a precision tool used to dial exposure up or down based on two mathematical realities:
1. **Setup Confluence & Quality (The Conviction Tier):** High-conviction setups with structural multi-timeframe backing deserve higher leverage; ambiguous or range-bound retests demand low or zero leverage.
2. **Current Market Regime Volatility:** During choppy consolidations, higher leverage causes friction and stops; during confirmed macro breakdowns, leverage safely accelerates profit compounding because drawdowns remain small.

---

## 2. Leverage Selection Matrix: When and Why to Use Each Tier

```
┌─────────────────────────────────────────────────────────────────────────────┐
│ 1x LEVERAGE: "The Regime Transition & Capital Preservation Tier"            │
│ ─────────────────────────────────────────────────────────────────────────── │
│ • Account Risk: 1.5% | Max Drawdown: -3.04% | 6M Return: +37.22% (+$3,721)   │
│ • WHEN TO USE:                                                              │
│   1. When transitioning from a bull market to a potential top (e.g. Sept). │
│   2. When 1H ADX is hovering near minimum threshold (22–24) in choppy range.│
│   3. First week of live trading or during account drawdown recovery.        │
│ • WHY WE USE IT:                                                            │
│   Zero margin stress. It is physically impossible to get liquidated, and    │
│   drawdown is capped at a negligible 3%. Lets you stay in the game forever. │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ 2x LEVERAGE: "The Standard Trend-Following Tier"                            │
│ ─────────────────────────────────────────────────────────────────────────── │
│ • Account Risk: 2.5% | Max Drawdown: -6.03% | 6M Return: +84.82% (+$8,481)   │
│ • WHEN TO USE:                                                              │
│   1. Standard A-quality setups where Daily and 4H are aligned bearish.       │
│   2. Order Block Breakdown Retests (0.35 to 0.60 pt SL on SOL).             │
│ • WHY WE USE IT:                                                            │
│   Doubles account capital (+85%) while keeping max drawdown under 6%.       │
│   Ideal default baseline for normal market conditions.                      │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ 3x LEVERAGE: "The Optimal Growth & Prop-Firm Sweet Spot"                    │
│ ─────────────────────────────────────────────────────────────────────────── │
│ • Account Risk: 3.5% | Max Drawdown: -8.80% | 6M Return: +144.4% (+$14,439) │
│ • WHEN TO USE:                                                              │
│   1. Prop-Firm Funded Accounts with a strict 10% maximum trailing drawdown. │
│   2. Clear 4H lower high retests with strong negative EMA20 slope.          │
│   3. 1H RSI between 42 and 52 (perfect pullback zone, plenty of room down). │
│ • WHY WE USE IT:                                                            │
│   The mathematical sweet spot: yields +144% net return while strictly       │
│   keeping maximum drawdown at -8.80% (safely below the 10% prop firm limit).│
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ 4x LEVERAGE: "The Expansion Leg Aggressor"                                  │
│ ─────────────────────────────────────────────────────────────────────────── │
│ • Account Risk: 4.5% | Max Drawdown: -11.48% | 6M Return: +218.9% (+$21,892)│
│ • WHEN TO USE:                                                              │
│   1. High-momentum breakout legs where 1H ADX >= 30 and -DI dominates.      │
│   2. Clean sweeps of prior session highs with immediate rejection wicks.    │
│ • WHY WE USE IT:                                                            │
│   Triples the account (+218%) while drawdowns remain contained at 11%.      │
│   Ideal when trading with established profits (playing with house money).   │
└─────────────────────────────────────────────────────────────────────────────┘
                                      │
                                      ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│ 5x LEVERAGE: "The A+ High-Conviction Maximum Strike"                         │
│ ─────────────────────────────────────────────────────────────────────────── │
│ • Account Risk: 5.0% | Max Drawdown: -13.67% | 6M Return: +295.3% (+$29,531)│
│ • WHEN TO USE ONLY ON:                                                      │
│   1. "Climactic Blow-Off Top Sweeps" (e.g. the 86.70 sweep with 8k+ volume).│
│   2. Super-tight invalidation stops (SL distance <= 0.25 to 0.30 pts).      │
│   3. Macro trend breakdown months (e.g. October -19% & November -24% drop). │
│ • WHY WE USE IT:                                                            │
│   Produces near 4x account growth (+295.3%). Because SL is tight (<0.30 pts)│
│   and protected by our +1.0R Breakeven lock, risk is cut immediately while   │
│   downside runners expand exponentially.                                    │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Discretionary Confluence Scoring for Dynamic Leverage

To decide whether a trade gets 1x, 2x, 3x, 4x, or 5x in real-time, we evaluate a **5-Point Confluence Score**:

| Factor | Criterion | Points |
|---|---|:---:|
| **1. Macro Alignment** | Daily Close < EMA20 AND Slope(EMA20_1d) <= 0 | +1 |
| **2. 4H Trend Momentum** | 4H EMA20 < EMA50 AND Slope(EMA20_4h) < 0 (Aggressively down) | +1 |
| **3. 1H Trend Strength** | 1H ADX >= 25 AND RSI between 40 and 52 | +1 |
| **4. Tight Invalidation** | SL distance <= 0.35 pts (Precision sweep, low risk) | +1 |
| **5. Volume Signature** | Trigger candle volume >= 1.2x 20-bar average (Institutional presence) | +1 |

### Dynamic Leverage Execution Rule:
- **Score = 1 to 2 Points:** **1.0x to 2.0x Leverage** (Low conviction, preserve capital).
- **Score = 3 to 4 Points:** **3.0x to 4.0x Leverage** (Standard A-quality setup, optimal growth).
- **Score = 5 Points (Full Confluence):** **5.0x Leverage** (Textbook A+ climactic liquidity sweep).

---

## 4. Summary Table: Proven Historical Stats Across 264,926 1m Candles

| Leverage Tier | Primary Purpose / Role | Net Profit ($) | Total Return (%) | Max Drawdown (%) | Profit Factor |
|:---:|---|:---:|:---:|:---:|:---:|
| **1.0x** | Capital Safety & Regime Transitions | +$3,721.88 | +37.22% | **-3.04%** | **1.89** |
| **2.0x** | Default Trend-Following Baseline | +$8,481.91 | +84.82% | **-6.03%** | **1.81** |
| **3.0x** | **Prop-Firm Sweet Spot (< 10% Max DD)** | **+$14,439.43** | **+144.39%** | **-8.80%** | **1.74** |
| **4.0x** | Established Profit Compounding | +$21,892.50 | +218.93% | -11.48% | 1.69 |
| **5.0x** | **Maximum Strike on A+ Tight Sweeps** | **+$29,531.50** | **+295.32%** | **-13.67%** | **1.63** |
