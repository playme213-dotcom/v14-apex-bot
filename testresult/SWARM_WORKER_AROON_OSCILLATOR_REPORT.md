# SWARM WORKER SPRINT 24 AUDIT REPORT: 15m Aroon Oscillator (Aroon Down - Aroon Up > +50)

- **Worker:** `indicator-specialist`
- **Dataset:** `/home/local-ai/v21/STRATEGY_RESULTS/SOL_USDT_1m_1year.csv`
- **Data Extent:** 524,161 1m bars (Nov 2025 – Nov 2026, 365 days continuous)
- **JSON Results:** [`SWARM_WORKER_AROON_OSCILLATOR_RESULTS.json`](file:///home/local-ai/v21/STRATEGY_RESULTS/SWARM_WORKER_AROON_OSCILLATOR_RESULTS.json)
- **Target Analysis:** 15m Aroon Oscillator ($Aroon_{Down} - Aroon_{Up} > +50$) to determine if Aroon trend dominance provides cleaner entry timing than Vortex or incurs similar time-displacement lag.

---

## 1. Executive Summary & Benchmark Comparison

| Experiment Configuration | Trades | Win Rate | Net PnL (3.0x) | Return % (3.0x) | Profit Factor (3.0x) | Max DD (3.0x) | Profit Factor (1.0x) | Max DD (1.0x) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline Master (No Aroon Gate)** | 134 | 52.24% | +$18,462.88 | +184.63% | **1.287** | -48.05% | **1.392** | -18.66% |
| **2. Directive Model: Aroon Down - Up > +50 (14p)** | 67 | 46.27% | -$2,282.80 | -22.83% | 0.902 | -62.32% | 0.898 | -25.87% |
| **3. Aroon Dominance Only: Aroon Down > Up (> 0)** | 106 | **53.77%** | +$12,937.07 | +129.37% | 1.271 | **-42.37%** | 1.378 | **-16.10%** |
| **4. Aroon Down - Up > +70 (High Conviction)** | 52 | 44.23% | -$197.22 | -1.97% | 0.992 | -54.70% | 0.994 | -20.99% |
| **5. 15m Aroon Down $\ge$ 70 Alone (Recent Low)** | 66 | 46.97% | +$11,735.37 | +117.35% | **1.398** | **-34.36%** | **1.562** | **-12.60%** |
| **6. Aroon Down - Up > +50 (25p Standard Lookback)** | 65 | 46.15% | -$439.11 | -4.39% | 0.978 | -55.13% | 0.975 | -22.76% |

---

## 2. Key Audit Discoveries & Conclusive Proof

### A. Definitive Negative-Test Proof: Aroon Oscillator > +50 Turns Net Expectancy Negative
- Requiring the 14-period or 25-period Aroon Oscillator ($Aroon_{Down} - Aroon_{Up} > +50$) completely breaks strategy profitability:
  - **14-period Aroon > +50:** Loses **-$2,282.80** (-22.83% net return), collapses Win Rate to 46.27%, Profit Factor plummets to **0.902**, and Max Drawdown blows out to **-62.32%** (3.0x) and **-25.87%** (1.0x Spot Safe).
  - **25-period Aroon > +50:** Loses **-$439.11**, PF 0.978, Max DD -55.13%.
  - **Extreme > +70:** Loses -$197.22, PF 0.992, Max DD -54.70%.

### B. Microstructure Mechanism: The Same Exhaustion Lag Trap as Vortex
- **Time Displacement Flaw:**
  $Aroon_{Up} = \frac{Period - BarsSinceHigh}{Period} \times 100$ and $Aroon_{Down} = \frac{Period - BarsSinceLow}{Period} \times 100$.
  For $Aroon_{Down} - Aroon_{Up} > +50$, the lowest low must have occurred very recently while the highest high must have occurred $\ge 8\text{ to }10$ bars (2 to 2.5 hours) ago.
- **Selling into Relief Reversals:**
  When a 15m low was set within 1-2 bars and the high was 8+ bars ago, the downward momentum impulse has already fully extended. Counter-trend relief wicks and absorption pullbacks immediately follow, tagging stop losses before the runner can develop.
- **Contrast with Aroon Down $\ge$ 70 Alone:**
  When looking only at $Aroon_{Down} \ge 70$ without penalizing recent highs ($Aroon_{Up}$), the strategy remains profitable (+$11,735 PnL, PF 1.398, Max DD compressed to -34.36%). Subtracting $Aroon_{Up}$ is the fatal flaw because it forces setups into aged, late-stage trends.

---

## 3. Recommendation & Swarm Governance

1. **Formal Negative-Test Rejection:**
   - Formally **REJECT** 15m Aroon Oscillator ($Aroon_{Down} - Aroon_{Up} > +50$) from the Master Apex Architecture.
   - Like Vortex, it suffers from structural time-displacement lag that turns edge negative (-$2,282 loss, PF 0.902, -62.32% Max DD).
2. **Approved Micro-Alternative:**
   - If Aroon is used, only $Aroon_{Down} \ge 70$ alone (recent swing low) is viable (PF 1.398, -34.36% Max DD).
   - Core recommendation remains our established champions: PR-056 (15m MFI $\ge$ 70, PF 6.783), PR-109 (15m HMA 14 Slope $\le$ 0, +356.65% Net PnL), and PR-125 (5m PPO Zero-Line Cross, PF 2.362).
