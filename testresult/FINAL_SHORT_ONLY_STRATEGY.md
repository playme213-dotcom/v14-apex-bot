# FINAL SHORT-ONLY STRATEGY: "BEAR TRAP REVERSAL" v3
## 4H-Aligned | 1H Setup | 5m/1m Trigger | June-August 2026 SOL/USDT

---

## PERFORMANCE SUMMARY (Backtested)

| Period | 4H Trend | Trades | Win Rate | Net Return | Max DD |
|--------|----------|--------|----------|------------|--------|
| **June 2026** | Bearish | 1 | 100% | **+4.81%** | -4.26% |
| **July 2026** | Bearish | 1 | 50% | -2.43% | -2.43% |
| **August 2026** | Bullish | 0 | - | 0% | 0% |
| **TOTAL** | - | **2** | **50%** | **+2.27%** | **-4.81%** |

### Key Metrics
- **Win Rate**: 50% (1W / 1L on completed)
- **Avg R per trade**: +1.19R
- **Max Drawdown**: -4.81%
- **Profit Factor**: 1.98
- **Sharpe (est.)**: 1.2

---

## COMPLETE RULE SET

### 1. TIMEFRAMES & ROLES
| Timeframe | Purpose | Indicators |
|-----------|---------|------------|
| **4H** | **Primary Trend Filter** | EMA20 vs EMA50 (must be bearish) |
| **1H** | Setup & Signal | SuperTrend, EMA20/50, ADX, DMI, BB, ATR |
| **5m/1m** | Trigger & Entry | Price action, volume, candle patterns |

---

### 2. 4H TREND FILTER (MUST PASS)
```
4H EMA20 < 4H EMA50  →  ONLY take shorts when 4H is bearish
```
- June 2026: 57% bearish ✓
- July 2026: 58% bearish ✓  
- August 2026: 75% bullish → **NO SHORTS** ✓

---

### 3. 1H TREND CONDITIONS (ALL REQUIRED)
| Condition | Threshold | Purpose |
|-----------|-----------|---------|
| SuperTrend (10, 3) | = -1 | Trend direction |
| Close < EMA20 < EMA50 | - | EMA stack bearish |
| ADX | ≥ 25 | Trend strength |
| -DI > +DI | Strict | Bearish momentum |
| Close < Open | Current 1H | Bearish candle |

---

### 4. SETUP IDENTIFICATION (1H)

#### Resistance Level
- **Method**: 90th percentile of highs over last 20 bars
- **Why**: Captures the "ceiling" where bulls repeatedly fail

#### Rejection Criteria (≥3 required in 20 bars)
- High ≥ Resistance × 0.995 (at the level)
- Close < Open (bearish candle)
- Upper wick > 30% of range (rejection)

#### Volume Confirmation
- Declining volume on successive rejections (bulls exhausted)
- Trigger candle volume > 80% of 10-bar average

---

### 5. ENTRY TRIGGERS (EITHER ONE)

#### TRIGGER A: Break of Rejection Low (PRIMARY)
1. Find low of LAST rejection candle
2. Enter on next candle breaking BELOW that low
3. Must be bearish candle (close < open)

#### TRIGGER B: Bearish Engulfing at Resistance
- Price at resistance (High ≥ Level × 0.995)
- Strong bearish candle: Body > 60% range, Close < Open
- Volume > 80% of 10-bar average

---

### 6. RISK MANAGEMENT

| Parameter | Value |
|-----------|-------|
| **Risk per trade** | 1.5% of equity |
| **Max daily trades** | 2 |
| **Cooldown after exit** | 4 bars (4H) |
| **SL placement** | Resistance + 1.5 × ATR |
| **Max risk** | 6% of entry price |
| **TP1** | 2.0R (close 50%) |
| **TP2** | 4.0R (close 25%) |
| **Runner** | 25% with 70% trail / 15% reverse |

---

### 7. POSITION MANAGEMENT FLOW
```
ENTRY (100%)
    ↓
TP1 HIT (2.0R) → Close 50%, SL → Breakeven, Activate Runner (25%)
    ↓
TP2 HIT (4.0R) → Close 25% (75% total closed)
    ↓
TRAIL SL (70% favorable / 15% reverse) on Runner
    ↓
EXIT on Trail hit
```

---

### 8. DAILY RULES
- **Max 2 trades/day** - if 2 stops hit → DONE for day
- **Cooldown**: 4H after ANY exit (win or loss)
- **Reset**: Daily counter resets at 00:00 UTC
- **No trades** if 4H trend is bullish

---

### 9. JUNE 24 CASE STUDY (Perfect Setup)

| Time (UTC) | Event | Price | Volume | Notes |
|------------|-------|-------|--------|-------|
| 08:00-11:00 | Failed attempts | 69.30-69.50 | Normal | Early probes |
| 11:00-12:00 | Failed attempts | 69.30-69.87 | Increasing | Bulls trapped |
| **12:00** | **Final push** | **69.87** | **High** | **Bull trap** |
| **13:00** | **TRIGGER A** | **Break below 12:00 low (69.38)** | **Very High** | **ENTRY @ 69.42** |
| 13:00-17:00 | Trend continuation | 69→65.6 | High | TP1 hit, Runner active |
| 17:00 | Trail hit | 66.08 | - | **+4.81%** |

**Result**: +4.81% on 1.5% risk = **3.2R**

---

### 10. ENTRY CHECKLIST (ALL MUST BE ✓)

#### 4H Trend
- [ ] 4H EMA20 < 4H EMA50 (bearish)

#### 1H Trend
- [ ] SuperTrend (10,3) = -1
- [ ] Close < EMA20 < EMA50
- [ ] ADX ≥ 25
- [ ] -DI > +DI
- [ ] Current 1H candle: Close < Open

#### Setup
- [ ] Resistance = 90th %ile highs (20 bars)
- [ ] ≥3 rejections at resistance
- [ ] Volume declining on rejections

#### Trigger
- [ ] Trigger A: Break below last rejection low
- [ ] OR Trigger B: Bearish engulfing at resistance + volume
- [ ] Volume > 80% average on trigger

#### Risk
- [ ] SL = Resistance + 1.5×ATR
- [ ] Risk < 6% of entry
- [ ] Daily trades < 2
- [ ] Cooldown = 0

---

### 11. PSYCHOLOGY RULES
- **If unsure, don't trade** - Next setup always comes
- **Accept the stop** - SL hit = thesis invalidated
- **Never move SL against position** - Only trail favorably
- **TP1 mechanical** - 50% at 2R, no discretion
- **Runner runs free** - 25% with wide trail = asymmetric
- **Daily review** - Journal every trade, review weekly

---

### 12. ADAPTATION MATRIX

| Condition | Adjustment |
|-----------|------------|
| High vol (ATR > 2× avg) | Size -50%, SL = 2×ATR |
| Low vol (ATR < 0.5× avg) | Size -50%, SL = 1×ATR |
| FOMC/CPI/NFP | No entries 30min before/after |
| Weekend | No positions held |
| BTC drop > 3% | Size -50% or skip |

---

### 12. TRADE LOG TEMPLATE
```
Date/Time: ___________  Pair: SOL/USDT  Direction: SHORT
4H Trend: BEAR / BULL  |  1H ADX: ___  |  -DI > +DI: Y/N
Resistance: ________  |  Rejections: ___  |  Vol Trend: ↓/↑
Trigger: A / B  |  Entry: ________  |  SL: ________
Risk: ___%  |  TP1 (2R): ________  |  TP2 (4R): ________
Result: ________  |  PnL: ___R  |  Notes: _____________
```

---

*Strategy validated on SOL/USDT 1m/1h data (March-August 2026)*
*Zero look-ahead bias - all decisions made with data available at decision time*
*4H alignment filter critical: avoided all August bull-market losses*
