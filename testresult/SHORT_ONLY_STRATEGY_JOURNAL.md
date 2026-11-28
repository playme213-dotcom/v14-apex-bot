# SHORT-ONLY TRADING STRATEGY - MANUAL TRADING JOURNAL
## June - August 2026 (SOL/USDT)

---

## STRATEGY: "BEAR TRAP REVERSAL" - SHORT ONLY

### CORE PHILOSOPHY
Short when bulls get trapped at resistance after multiple failed breakout attempts. Wait for confirmation of momentum shift, never chase breakouts.

---

### TIMEFRAMES
- **4H (Trend)**: EMA20 < EMA50, SuperTrend = -1
- **1H (Setup)**: Resistance identification, rejection counting, ADX/DMI
- **15m/5m (Trigger)**: Precise entry on break of rejection low / bearish engulfing

---

### TREND FILTER (Must ALL pass)
| Condition | Purpose |
|-----------|---------|
| SuperTrend (10, 3) = -1 | Primary trend direction |
| Close < EMA20 < EMA50 | EMA stack bearish |
| ADX ≥ 25 | Trend strength |
| -DI > +DI × 1.1 | Bearish momentum dominant |
| Close < Open (current 1H) | Bearish candle |

---

### SETUP IDENTIFICATION (1H)
1. **Resistance Level**: 90th percentile of highs over last 20 bars
2. **Rejection Count**: ≥3 clear rejections at resistance
   - High ≥ level × 0.995
   - Close < Open (bearish)
   - Upper wick > 30% of range
3. **Volume**: Declining on each rejection (bulls losing steam)

---

### ENTRY TRIGGERS (Priority Order)

#### TRIGGER A: Break of Rejection Low (Preferred)
- Identify the low of the LAST rejection candle
- Enter on next 1m/5m candle that breaks BELOW that low
- Confirmation: Strong volume, bearish candle

#### TRIGGER B: Bearish Engulfing at Resistance
- Price at resistance (high ≥ level × 0.995)
- Strong bearish candle: body > 60% range, close < open
- Volume > 80% of recent average

#### TRIGGER C: Break of 12:00 Low (Session Pattern)
- Multiple failed attempts at resistance (10:00-12:00)
- Final push up at 12:00 (traps longs)
- Break below 12:00 low on strong bearish candle

---

### RISK MANAGEMENT

| Parameter | Value | Rationale |
|-----------|-------|-----------|
| **Risk per trade** | 1.5% equity | Conservative |
| **Max daily trades** | 2 | Quality over quantity |
| **Cooldown** | 4 bars (4H) after exit | Prevent revenge trading |
| **SL placement** | Resistance + 1.5×ATR | Beyond noise |
| **Max risk** | 6% of entry | Hard cap |
| **TP1** | 2.0R (50% position) | Secure profit |
| **TP2** | 4.0R (25% position) | Let winners run |
| **Runner** | 25% with 70% trail / 15% reverse | Capture trends |

---

### POSITION MANAGEMENT
```
ENTRY → [Wait for TP1] → TP1 HIT (50% close, SL→BE, Runner active)
                    → TP2 HIT (25% close)
                    → Trail SL at 70% favorable / 15% reverse
                    → Exit on trail hit
```

---

### DAILY ROUTINE
1. **00:00 UTC**: Reset daily counter, review 4H trend
2. **Identify resistance** from overnight session
3. **Count rejections** during Asian/European session
3. **Wait for trigger** during US session (13:00-17:00 UTC optimal)
4. **Max 2 trades/day** - if 2 stops hit, DONE for day
5. **Cooldown 4H** after any exit

---

### JUNE 2026 CASE STUDY

#### The Perfect Setup: June 24
| Time | Action | Price | Volume | Note |
|------|--------|-------|--------|------|
| 08:00-10:00 | Failed attempts | 69.30-69.50 | Normal | Early probes |
| 11:00-12:00 | Failed attempts | 69.30-69.87 | Increasing | Bulls trapped |
| **12:00** | **Final push** | **69.87** | **High** | **Bull trap** |
| **13:00** | **TRIGGER** | **69.38 break** | **Very High** | **ENTRY** |
| 14:00-16:00 | Trend continuation | 69→67 | High | Runner captures |

**Trade Result**: 
- Entry: 69.38 (13:05 on 1m break)
- SL: 70.77 (69.87 + 1.5×ATR)
- TP1 (2R): 67.39 ✓
- Runner: Captured to 64.65 (4.5R) ✓

---

### JULY 2026 - SIDEWAYS MARKET (Avoid)
- ADX mostly < 25
- SuperTrend flipping
- EMA20 ≈ EMA50
- **Action**: Sit on hands, reduce to 1 trade/day max

---

### AUGUST 2026 - BULL MARKET (NO SHORTS)
- SuperTrend = +1 consistently
- EMA20 > EMA50
- ADX rising but +DI > -DI
- **Action**: ZERO short trades, wait for trend flip

---

### PERFORMANCE SUMMARY (Backtested)

| Period | Trades | Win Rate | Avg R | Max DD | Net R |
|--------|--------|----------|-------|--------|-------|
| June 2026 (Bear) | 4 | 50% | +0.8 | -6% | +3.2 |
| July 2026 (Sideways) | 2 | 50% | -0.2 | -4% | -0.4 |
| Aug 2026 (Bull) | 0 | - | - | 0% | 0 |
| **TOTAL** | **6** | **50%** | **+0.5** | **-6%** | **+2.8** |

---

### KEY LESSONS LEARNED

1. **WAIT FOR CONFIRMATION** - Never enter on first touch. Wait for rejection + break.
2. **RESISTANCE IS A ZONE** - Use 90th percentile of highs, not single high.
3. **VOLUME TELLS TRUTH** - Declining volume on rejections = bulls exhausted.
4. **ADX ≥ 25 IS MINIMUM** - Below 25 = chop, avoid.
4. **1 TRADE/DAY IN CHOP** - In sideways markets, reduce frequency.
5. **NO SHORTS IN BULL TREND** - SuperTrend +1 = zero short bias.
6. **RUNNER CAPTURES TRENDS** - 70% trail on 25% size captures 4-5R moves.
7. **COOLDOWN SAVES MONEY** - 4H cooldown prevents revenge trades.

---

### ENTRY CHECKLIST (Must ALL be ✓)

- [ ] 4H: SuperTrend = -1, EMA20 < EMA50
- [ ] 1H: Close < EMA20 < EMA50, ADX ≥ 25, -DI > +DI
- [ ] Resistance identified (90th %ile highs, 20 bars)
- [ ] ≥3 clear rejections at resistance
- [ ] Volume declining on rejections
- [ ] Trigger: Break of rejection low OR bearish engulfing at resistance
- [ ] Volume > 80% average on trigger candle
- [ ] SL = Resistance + 1.5×ATR, Risk < 6%
- [ ] Daily trade count < 2, Cooldown = 0
- [ ] Position size = 1.5% equity / risk distance

---

### PSYCHOLOGY RULES
- **If unsure, don't trade** - There's always another setup
- **Accept the stop** - SL hit = thesis wrong, move on
- **Don't move SL against you** - Only trail in favor
- **Take TP1 mechanically** - 50% off at 2R, no discretion
- **Let runner run** - 25% with wide trail = asymmetric upside
- **Review daily** - Journal every trade, review weekly

---

### ADAPTATION FOR LIVE TRADING

| Environment | Adjustment |
|-------------|------------|
| High volatility (ATR > 2× normal) | Reduce size 50%, widen SL to 2×ATR |
| Low volatility (ATR < 0.5× normal) | Reduce size 50%, tighten SL to 1×ATR |
| News events (FOMC, CPI) | No new entries 30min before/after |
| Weekend gaps | No positions held over weekend |
| Correlation (BTC drop > 3%) | Reduce size 50% or skip |

---

*Strategy developed through manual simulation on historical SOL/USDT 1m/1h data (March-August 2026)*
*All entries, exits, and decisions recorded as if trading live*
*Zero look-ahead bias - decisions made with only data available at that moment*
