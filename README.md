# V14 Apex Multi-Slot CCXT Real-Time Trading Engine

**Production Institutional Trading System & High-Win-Rate Concurrent Execution Engine for Gate.io Perpetual Futures**

[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![CCXT Pro](https://img.shields.io/badge/ccxt.pro-WebSocket-green.svg)](https://github.com/ccxt/ccxt)
[![Exchange](https://img.shields.io/badge/exchange-Gate.io-red.svg)](https://www.gate.io)
[![Version](https://img.shields.io/badge/version-v14.9.48-brightgreen.svg)]()
[![Status](https://img.shields.io/badge/status-Live%20Production-brightgreen.svg)]()

---

> [!IMPORTANT]
> ### 🛡️ THE MANDATORY 1:1 TEST-FILE FIDELITY LAW
> **The live trading engine MUST use an exact 1:1 mathematical, structural, and parameter mirror of its authoritative test file in [`testfiles/`](testfiles/).**
> 
> - **Zero Approximations:** Under no circumstances may an indicator, rolling lookback period, threshold, or formula be simplified, approximated, or guessed in `live/slot_engine.py` or its base engine `for_improvement/slot_engine.py`.
> - **Authoritative Test Mapping:** Every strategy in the bot directly maps to a standalone benchmark script in [`testfiles/`](testfiles/) (e.g., `run_sprint16_taker_delta_acceleration.py`, `run_strat_worker_5_backtests.py`, `backtest_adaptive_filter_strategies.py`, `run_microstructure_specialist_suite.py`, `run_strat3_volume_vwap_suite.py`).
> - **Test-First Requirement:** Any new strategy or logic modification MUST first be written, backtested, and proven on the 1-year historical dataset inside `testfiles/` before any code is introduced into the live trading engine.

---

## 1. Project Overview & Institutional Benchmarks

The **V14 Apex Multi-Slot Engine** is an event-driven algorithmic trading engine designed for `SOL/USDT:USDT` perpetual futures. It runs on a dedicated Vultr cloud host using **Python + CCXT Pro WebSockets**, unlocking sub-second execution, multi-timeframe flow analysis (1D, 4H, 1H, 15m, 5m, 1m), sovereign decoupled margin slot allocation, and a strict 6-layer anti-chop institutional execution funnel.

### Audited Benchmark Highlights (1-Year Continuous / 524,161 1m Bars):
- **CVD Acceleration & Seller Taker Impulsion:** **94.1% Win Rate**, Profit Factor **29.81 – 30.74**, Max Drawdown **-0.4%**.
- **Gaussian Fisher & CMO Prop Snipers:** **72.0% – 75.0% Win Rate**, Net PnL **+126% to +162%**, Max Drawdown **-6.9%**.
- **Adaptive Filter & Hilbert Sine Wave Suite:** **63.6% Win Rate**, Profit Factor **2.42**, Max Drawdown **-7.9%**.
- **Apex Institutional AVWAP Master:** **Calmar Ratio 5.39**, Net PnL **+127%** at 5.0x isolated leverage.
- **Microstructure OBI Rejections:** **60.4% Win Rate**, Profit Factor **2.05**, Max Drawdown **-12.2%**.
- **Authoritative Test Repository:** All benchmark test files are preserved and mapped in [`testfiles/`](testfiles/).

---

## 2. Decoupled Sovereign Slot Architecture

The engine decouples **capital allocation & leverage** from **trading signals**:
- **Slots manage the funds and leverage — NOT the strategies!**
- **Strategies are pluggable signal generators** that lease available physical slots on a First-Come, First-Served (FCFS) basis.

```
                    ┌────────────────────────────────────────────────────────┐
                    │       22 Elite Pluggable Strategies (Pool)             │
                    │  (CVD_ACCEL, MFI_STOCH, FT_SNIPER, CARTER_SQZ, etc.)   │
                    └──────────────────────────┬─────────────────────────────┘
                                               │ FCFS Strike Lease
                                               ▼
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│                    7 FIXED SHORT SLOTS + 1 LONG SLOT                                      │
├──────────────┬──────────────┬──────────────┬──────────────┬───────────────────────────────┤
│ Slot 1 (5x)  │ Slot 2 (4x)  │ Slot 3 (3x)  │ Slots 4-5    │ Slots 6-7 (1x)   Slot 8 Long  │
│ 30% budget   │ 25% budget   │ 20% budget   │ (2x) 15%     │ 10% total        20% notional │
└──────────────┴──────────────┴──────────────┴──────────────┴───────────────────────────────┘
                                               │
                                  Max 15 enabled strategies
```

### Conviction-First Slot Allocation Rule
- **Conviction selects the slot class**: HIGH routes to 5x, NORMAL to 4x,
  BALANCED to 2x, and RISKY to 1x. Catalog tier is identity only; it no longer
  limits a high-conviction signal below 5x.
- **Fallback only moves down**: if the preferred class is full, the signal may
  lease a lower class permitted by its conviction. It can never move up.
- **Probes lease only physical 1x slots**: the 1H RSI 20-30 band and the 1H
  volume-profile override enter cautiously at 1x and cannot occupy or borrow a
  4x/5x slot. Scale-in and consensus cannot upgrade them.
- **Slot law still applies**: the leased physical slot keeps its own fixed
  margin budget and leverage, independent of the strategy's catalog tier.

### Broker Master Close All (Macro Gate & Execution Panel Guard)
- The Broker continuously monitors aggregate regime health:
  - If **Macro Gate Status is `FILTERED`** (Bullish Trend Reversal or Price above 24H VWAP ceiling) **AND** the **Execution Panel drops to `0/4`** (all 4 short criteria inactive), the Broker automatically executes `close_all_broker_positions(reason="BROKER_MACRO_GATE_FUNNEL_FILTERED")`.
  - All active slots are liquidated, Gate.io futures broker positions are flattened to $0.00$, master conditional stop-loss orders are cancelled, and full cash margin is preserved.

### Waiting List Queue & Strike Zone Verification
- When all slots in a tier (or all 7 short slots) are occupied, incoming valid signals are enqueued in the **Waiting List Queue**.
- When an active trade closes and a slot opens, the queue verifies the strategy's real-time **Proximity Score**:
  - If **$0\% \le \text{Proximity} \le 90\%$** (Fresh Strike Zone): Approved and entered immediately.
  - If **$\text{Proximity} > 90\%$** (Exhausted / Past Peak): Denied and cleared to prevent chasing tops.

---

## 3. The 22 Elite Audited Strategies Pool

## Remote desktop access

The desktop runs GNOME Remote Desktop on `127.0.0.1:3389`, and an auto-reconnecting
reverse tunnel exposes it only on the Vultr host's loopback at `127.0.0.1:33890`.
It is not published on the public internet.

From a laptop or phone, copy the Vultr private key to the device, then run:

```bash
./remote_desktop.sh
```

Leave that open and connect an RDP client (Windows Remote Desktop, Microsoft
Remote Desktop, or Remmina) to `127.0.0.1:13389`. The RDP username is `local-ai`;
the password is stored on the desktop at `~/.config/local-ai-remote/rdp_password`.
Open a terminal inside the remote desktop for local shell access.

For a terminal-only session, use normal SSH to the Vultr host:

```bash
ssh -i /path/to/id_rsa_key root@45.76.202.148
```

Every strategy is mapped 1:1 to an authoritative benchmark test file in [`testfiles/`](testfiles/):

| Tier | Strategy Key | Strategy Name | Benchmark Source Test File | 1Y Win Rate | Profit Factor | Targets |
|:---:|:---|:---|:---|:---:|:---:|:---:|
| **T1 (5x)** | `CVD_ACCEL_SNIPER` | CVD Acceleration Sniper | [`testfiles/run_sprint16_taker_delta_acceleration.py`](testfiles/run_sprint16_taker_delta_acceleration.py) | **94.1%** | 30.74 | +1.5R / +2.8R |
| **T1 (5x)** | `TAKER_DELTA_BURST`| Taker Delta Impulsion | [`testfiles/run_sprint16_taker_delta_acceleration.py`](testfiles/run_sprint16_taker_delta_acceleration.py) | **94.1%** | 29.81 | +1.5R / +2.8R |
| **T1 (5x)** | `MFI_STOCH` | Dual MFI + Stoch Sniper | [`testfiles/test_mfi_stoch_confluence_1year.py`](testfiles/test_mfi_stoch_confluence_1year.py) | **85.7%** | 245.55 | +1.5R / +2.8R |
| **T1 (5x)** | `FT_SNIPER` | Fisher Gaussian Sniper | [`testfiles/run_strat_worker_5_backtests.py`](testfiles/run_strat_worker_5_backtests.py) | **75.0%** | 2.50 | +1.5R / +2.5R |
| **T1 (5x)** | `CMO_SNIPER` | CMO 50 Prop Sniper | [`testfiles/run_strat_worker_5_backtests.py`](testfiles/run_strat_worker_5_backtests.py) | **72.0%** | 2.30 | +1.5R / +2.5R |
| **T1 (5x)** | `FT_STOCH` | Fisher StochRSI Confluence | [`testfiles/run_strat_worker_5_backtests.py`](testfiles/run_strat_worker_5_backtests.py) | **64.5%** | 1.31 | +1.5R / +2.5R |
| **T1 (5x)** | `HILBERT_CREST` | Hilbert Cycle Turnaround | [`testfiles/backtest_adaptive_filter_strategies.py`](testfiles/backtest_adaptive_filter_strategies.py) | **63.6%** | 2.42 | +1.8R / +3.2R |
| **T1 (5x)** | `OBI_ROUND_25` | OBI .50 Major Reject | [`testfiles/run_microstructure_specialist_suite.py`](testfiles/run_microstructure_specialist_suite.py) | **60.4%** | 2.05 | +1.8R / +3.0R |
| **T2 (4x)** | `HYBRID_CMO_RIBBON`| Hybrid CMO + Ribbon | [`testfiles/rank_all_strategies_1year.py`](testfiles/rank_all_strategies_1year.py) | **67.6%** | 1.85 | +2.0R / +3.5R |
| **T2 (4x)** | `HYBRID_WAV_RIBBON`| Hybrid Wavelet + Trend | [`testfiles/rank_all_strategies_1year.py`](testfiles/rank_all_strategies_1year.py) | **66.7%** | 1.90 | +2.0R / +3.5R |
| **T2 (4x)** | `MOM_PPO` | Momentum PPO Pulse | [`testfiles/run_momentum_exhaustion_1year_backtest.py`](testfiles/run_momentum_exhaustion_1year_backtest.py) | **63.2%** | 1.45 | +1.8R / +3.2R |
| **T2 (4x)** | `ELDER_RAY` | Elder Ray Bear Thrust | [`testfiles/test_elder_ray_solo_and_ensembles.py`](testfiles/test_elder_ray_solo_and_ensembles.py) | **58.2%** | 1.54 | +2.0R / +3.8R |
| **T2 (4x)** | `CARTER_SQZ` | Carter Squeeze Breakout | [`testfiles/run_volatility_squeeze_benchmark.py`](testfiles/run_volatility_squeeze_benchmark.py) | **58.0%** | 1.72 | +1.8R / +3.2R |
| **T2 (4x)** | `GLOBAL_CVD` | Global Calmar CVD Delta | [`testfiles/run_microstructure_specialist_suite.py`](testfiles/run_microstructure_specialist_suite.py) | **52.8%** | 1.66 | +2.0R / +4.0R |
| **T2 (4x)** | `OBI_ROUND_1` | OBI .00 Round Reject | [`testfiles/run_microstructure_specialist_suite.py`](testfiles/run_microstructure_specialist_suite.py) | **51.8%** | 1.55 | +1.8R / +3.0R |
| **T2 (4x)** | `FRACTAL_WAV` | Fractal Wavelet Confluence | [`testfiles/backtest_adaptive_filter_strategies.py`](testfiles/backtest_adaptive_filter_strategies.py) | **51.1%** | 1.68 | +1.8R / +3.2R |
| **T3 (3x)** | `CYCLE_DPO` | Cycle DPO Crest Runner | [`testfiles/run_strat_worker_5_backtests.py`](testfiles/run_strat_worker_5_backtests.py) | **65.4%** | 1.88 | +1.9R / +3.8R |
| **T3 (3x)** | `CMO_VOLBAND` | CMO Dynamic Vol Band | [`testfiles/run_strat_worker_5_backtests.py`](testfiles/run_strat_worker_5_backtests.py) | **65.8%** | 2.10 | +1.8R / +3.0R |
| **T3 (3x)** | `WAVELET_OSC` | Wavelet Multi-Scale | [`testfiles/run_strat_worker_5_backtests.py`](testfiles/run_strat_worker_5_backtests.py) | **64.3%** | 1.75 | +1.8R / +3.2R |
| **T3 (3x)** | `TREND_KST` | Trend KST Multi-ROC | [`testfiles/run_momentum_exhaustion_1year_backtest.py`](testfiles/run_momentum_exhaustion_1year_backtest.py) | **58.5%** | 1.52 | +1.8R / +3.5R |
| **T3 (3x)** | `PROP_VWAS` | Prop Shield VWAS Session | [`testfiles/strat3_volume_vwap_backtest.py`](testfiles/strat3_volume_vwap_backtest.py) | **54.2%** | 1.48 | +2.0R / +4.0R |
| **T3 (3x)** | `APEX_CONF` | Apex Power Confluence | [`testfiles/run_strat3_volume_vwap_suite.py`](testfiles/run_strat3_volume_vwap_suite.py) | **50.0%** | 1.93 | +2.2R / +11.0R |

---

## 4. 6-Layer Institutional Anti-Chop Execution Funnel (Strict 4/4 vs Relaxed 1x Probe)

To reproduce benchmark win rates and eliminate false entries in live trading, every signal (excluding standalone microstructure orderbook sweeps `OBI_ROUND`) passes through the **6-Layer Execution Funnel**:

1. **Closed Candle Validation (`.iloc[-2]`):** All indicator signals are computed exclusively on completed bars to eliminate intra-tick false alarms and repainting bias.
2. **HTF Macro Trend Gate:** 1D EMA20 slope must be downward or flat ($\le +0.05\%$), 4H EMAs in bearish distribution, and 1H market structure bearish.
3. **24H Rolling VWAP Ceiling:** Price must be at or below fair value ceiling ($\text{Price} \le 24\text{H VWAP} \times 1.002$). Prevents longing the top or shorting into extended counter-trend pumps.
4. **60m Liquidity Pullback Sweep:** Bar High must test within $0.8\%$ of the rolling 60-minute peak ($\text{High} \ge 60\text{m Peak} \times 0.992$).
5. **1m Candlestick Rejection Geometry:** Requires a confirmed upper rejection wick ($\ge 1.05\times$ candle body) OR bearish engulfing ($> 55\%$ candle range), backed by volume expansion ($\ge 85\%$ of 20MA).
6. **15m Intermediate Flow Confluence:** Bollinger %B $\le 0.95$ and Chaikin Money Flow (CMF 20) $\le +0.08$.

### Execution Funnel Modes & 2-Stage Leverage Law
- **Strict 4-of-4 Confluence (`4/4 STRICT FULL LEV`):** All 4 layers (Candle Shape, 60m Sweep, 1m Volume, 15m Flow) confirmed green.
  - Triggers **Full Dedicated Leverage** directly ($5\times$ T1, $4\times$ T2, $3\times$ T3) if strategy proximity is in the strike zone ($50\% \le \text{Proximity} \le 90\%$).
- **Relaxed Confluence (`RELAXED 1x PROBE`):** $\ge 2$ of the 4 conditions green.
  - Triggers **Stage 1 (1x Probe Only)** unleveraged scout position.
- **Scale-In to Full Leverage Mandate:**
  - An active 1x Probe position is allowed to scale to **Full Dedicated Leverage** **ONLY IF** it subsequently passes the **Strict 4-of-4 Funnel** **AND** the strategy proximity is **not above 90% and not below 50%** ($50\% \le \text{Proximity} \le 90\%$).

### Macro Gate Architecture: Regime Invalidation vs. Entry Timing Safeguards
The Macro Gate operates on two distinct layers to protect capital while maximizing trade capture:

1. **Macro Regime Invalidation (Broker-Wide Liquidation Guard):**
   - **Conditions:** 1D Trend Bullish (Above EMA20), 4H Trend Bullish (EMA20 > EMA50), 1H Trend Bullish (Close > EMA20), or Price breaking above 24H Rolling VWAP Ceiling (+0.2%).
   - **Broker Close All:** If the macro regime flips bullish **AND** the Execution Funnel drops to 0/4 (zero bearish confirmation), the broker automatically triggers an emergency flatten of all 7 short slots to protect capital from fighting higher timeframe trend reversals.

2. **Entry Timing Safeguards (e.g. 1H RSI Oversold < 32):**
   - **Why pause on 1H RSI Oversold when shorting?** In a short-only architecture, entering new short positions when 1H RSI is oversold ($< 32$) is "selling the bottom" / chasing exhausted dumps. Statistically, an oversold RSI on high-beta crypto like SOL precedes sharp mean-reversion bounces, short squeezes, and liquidity sweeps upwards.
   - **The Action:** The engine pauses **NEW short entries** (`⏸️ PULLBACK SAFEGUARD: 1H RSI Oversold (31.6 < 32)`) to safeguard against entering right before a counter-trend pullback. It waits for the relief bounce to cool off RSI ($\ge 32$) before allowing strategies to short again at higher, more favorable prices.
   - **Active Positions Protected:** This timing safeguard **NEVER force-closes open shorts**. Already open winning short positions continue running with trailing stops and harvesting profit at TP1/TP2.

---

## 5. Live Interactive Keyboard Shortcuts

Operators can manually close individual slots or trigger an emergency broker-wide liquidation directly from tmux or terminal:

| Shortcut | Action | Description |
|---|---|---|
| `Ctrl + Shift + 1` | **Close Slot 1** | Immediate market close of Slot 1 and cancels attached triggers |
| `Ctrl + Shift + 2` | **Close Slot 2** | Immediate market close of Slot 2 |
| `Ctrl + Shift + 3` | **Close Slot 3** | Immediate market close of Slot 3 |
| `Ctrl + Shift + 4` | **Close Slot 4** | Immediate market close of Slot 4 |
| `Ctrl + Shift + 5` | **Close Slot 5** | Immediate market close of Slot 5 |
| `Ctrl + Shift + 6` | **Close Slot 6** | Immediate market close of Slot 6 |
| `Ctrl + Shift + 7` | **Close Slot 7** | Immediate market close of Slot 7 |
| `Ctrl + Shift + Backspace` / `Backspace` / `B` / `X` | **Close Broker** | **Emergency Broker Close**: Closes all slots and purges all open triggers |
| `1` .. `7` | **Close Slot 1..7** | Immediate market close of a specific short slot |
| `L` | **Close Long** | Confirms and closes the dedicated Slot 8 long overlay |

> Shortcuts operate via Unix domain socket `/tmp/v14_engine.sock`, raw terminal stdin listener (Backspace / B / X / 1-7 / L), and tmux key bindings in `~/.tmux.conf`. You can also run `python3 cmd_close.py broker` from any shell.

### Live Strategy Menu (while the engine is running)
Press `G` in the engine terminal to open the built-in strategy manager. From tmux, press `Ctrl+b` then `G` to open the same live pool in a popup, or run:
```bash
python3 cmd_strategies.py
```
- Numbered rows toggle strategies on or off without restarting the engine; digits `4` and `5` always mean rows 4 and 5.
- `[E]` enables all eligible strategies and `[V]` disables all; strategies with open positions stay enabled.
- The hard cap is **15 enabled strategies**. A stale stats/selection file is trimmed to 15 at startup.
- Sort by `[S]` win rate, `[L]` drawdown, `[T]` reward/risk, `[P]` PnL%, `[F]` frequency, `[5X]` 5x usage, or `[4X]` 4x usage.
- The dashboard hides disabled strategies; the manager shows the complete pool so they can be re-enabled.
- A strategy with an open slot cannot be disabled until that slot is closed.
- Toggles are saved to `selection.json` and `bot_statistics.json`, and the dashboard refresh is immediate.

### Textual Board (full-screen view)

The Board is the default full-screen dashboard. It reads a display-only
snapshot from `/tmp/v14_engine.sock`; a crash or disconnect cannot stop the
trading engine. The engine stays headless while the Board owns the terminal.
Set `V14_ANSI_CONSOLE=1` when Textual is unavailable or you explicitly want the
ANSI dashboard and its stdin shortcuts.

Install or update it in the bot venv:
```bash
./venv/bin/pip install -r requirements-tui.txt
./venv/bin/python v14_board.py
```

Running `python3 slot_engine.py` starts the cell Board by default. From tmux,
`connect.sh` opens the Board in `v14bot` while the headless engine continues in
`v14engine`. Closing the Board never stops trading. You can also open it in a
second pane or attach over SSH and run the command above. Press `A` in the
Board to return to ANSI, or `T` in ANSI to reopen it; `--ansi` starts directly
in ANSI and `--textual` forces the Board.
Click a Strategy Desk header to sort it; click the same header again to reverse.
Click `ON`/`OFF` to toggle a strategy immediately, or select a row and press
`T`. The Board opens in the cell layout. The bottom control strip exposes
clickable `CELL`, `CONSOLIDATED`, `LIVE`, and `DRY` controls and highlights the
active view and run mode. From the keyboard, press `G` for the consolidated
layout, `C` to return to cells, or `V` to cycle. Use `L` for Live, `D` for Dry
Run, `R` refresh, `X` close broker, `1-7` close a short slot, `l` close the
long slot, and `Q` quit. Close/broker keys require the existing double-tap
confirmation inside 3 seconds; Live/Dry changes remain blocked while a position
is open and Live still requires valid Gate credentials.

After any slot closes, the same strategy waits
`STRATEGY_REENTRY_COOLDOWN_SECS` (default 900s) before it can enter again. The
reason for the exit and the remaining cooldown are saved with bot statistics
and shown in the Board snapshot.

If LIVE is requested without credentials, the engine replies
`needs_credentials`; the Board reopens its API-key/secret dialog. The ANSI
engine also prompts directly with `[M]` for LIVE and `[D]` for DRY. The API
secret input is hidden, and both paths keep the same flat-position guard.

The Strategy Desk shows `TRIGGERED` for a strategy whose signal actually fired,
separate from `ARMED` (in the proximity zone), `OPEN`, `PAUSED`, `IDLE`, and
`OFF`. Trigger timestamps are produced by the engine and exposed through the
read-only snapshot.

The Board keeps full gate reasons, all 7 short slots plus the long slot, every
strategy row, and the event stream in tabs rather than dropping content on short
terminals. For the best colors and glyphs use SSH with:
```bash
export TERM=xterm-256color
export COLORTERM=truecolor
export LANG=C.UTF-8
```
The Vultr browser console also works, but it may fall back to 256 colors and
simpler borders.

### Strategy Pool Management
Choose `[1] Manage strategies` from `start_bot.py` for the catalog view. Each strategy is shown on one line with its tier, WR, DD, and R targets.
- `[W]`, `[D]`, and `[R]` sort the catalog by win rate, drawdown, or TP2 reward/risk.
- `[S]` selects by the currently displayed numbers, `[A]` adds a pool strategy, and `[X]` removes one.
- `[F]` syncs the master catalog and downloads from `pool/strategies/`; legacy `strategies/` source links are normalized automatically.
- `[B]` returns to the main menu.

---

## 6. Remote Server Details & Deployment

### Offline Strategy Simulation
Test new strategy plugins without running the live engine:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --start-index 15000 --max-bars 20000
```

The runner loads the base execution engine, not `slot_engine.py`, and discovers
only plugins in `--strategy-dir`. It uses the `sim/` replay market and reuses a
full-CSV feature cache (`--cache`, optional `--build-cache`) so one-year tests
remain fast. Summaries go to `sim/results/offline_summary_<run-id>.json`.

#### Long ATR overlay (offline default)

The offline engine defaults to a two-stage long overlay:
- Initial stop: `1.5 x 4H ATR`.
- TP1: `2.2 x 4H ATR`, trimming `33%` and moving the runner's stop to breakeven.
- Final target: `1.0 x 1D ATR`.
- Entry filter: `06:00-12:00 UTC`, 1H ADX `>= 20`.
- BE/trailing: `1.0R` BE, `1.5R` trail start, `0.75R` trail distance.

Full-year Vultr 16-strategy result (`consensus_vultr16_filtered_v3`):
**+146.42%**, 1,227 trades, 70.50% win rate, PF **1.862**, max drawdown
**30.37%**. The prior baseline (`vultr16_fixed`) was +142.96%, PF 1.843, max
drawdown 30.19%.

Directional attribution for the same run:

| Side | Return | Unique trades | Win rate | Profit factor |
|---|---:|---:|---:|---:|
| Long overlay | +29.53% | 32 | 61.11% | 3.571 |
| Short book | +183.23% | 447 | 70.78% | 1.779 |

The run also confirmed long/short exclusivity: 4,172 short signals were held
while a long was open, and 400 shorts legitimately overrode a long through the
strict/consensus path. Consensus fallback entries were not needed in this run.

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --start-index 15000 --consensus-override \
  --run-id consensus_vultr16_filtered_v3 --quiet
```

The replay validates cache length/timestamps, rejects malformed or non-finite
plugin vectors, and writes separate long/short metrics to the summary. See
`STRATEGY_RULES.md` for the failure handling and exclusivity rules.

#### Supertrend trend filter (offline)

The Supertrend filter gates short entries on completed candles only. It is a
trend filter, not a stop mechanism. Keep the existing structural stop unless a
separate stop experiment beats the baseline without increasing time-stop
exits.

Test one timeframe per run across `15m`, `30m`, `1h`, `2h`, `4h`, `6h`, and
`12h`:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --start-index 15000 --filter-4h-supertrend \
  --filter-supertrend-timeframe 12h \
  --filter-4h-st-period 30 --filter-4h-st-multiplier 4 \
  --filter-supertrend-confirm-timeframe 4h \
  --run-id st_12h_p30_m4_4h_c --quiet
```

Full-year 16-strategy results (no 4H-ATR short stop):

| Filter | Return | Trades | WR | PF | Max DD |
|---|---:|---:|---:|---:|---:|
| Baseline, no filter | +124.61% | 1,083 | 74.33% | 1.914 | 24.47% |
| 12h(30,4) + 4h confirmation | **+220.55%** | 595 | **84.03%** | **3.591** | **11.62%** |
| 6h(30,4) + 4h confirmation | +146.66% | 787 | 77.26% | 2.399 | 18.61% |
| 15m(20,3), highest frequency | +149.56% | 1,027 | 75.75% | 2.089 | 14.75% |

The single-timeframe sweep found that higher timeframes produced the best
quality: `12h(20,3)` returned +176.81% at 79.13% WR, while `1h(20,3)` returned
only +70.65%. The `12h + 4h` dual confirmation is the best validated trend
filter; `6h + 4h` is the higher-frequency alternative. Filters block entries,
so lower trade count is expected and is not itself a regression.

Do not combine this filter with `--short-sl-4h-atr`. The wide 2x 4H ATR stop
reduced the baseline from +124.61% to +77.24% by converting stop-outs into
time stops.

#### Flex long slot and bullish trend gate

Physical slot 8 is the dedicated long slot outside the seven short slots. It
supports `1x-2x` investor exposure through `LONG_FLEX_SLOT_MIN_LEV`,
`LONG_FLEX_SLOT_MAX_LEV`, and `LONG_BULL_BUDGET_PCT`. The long budget is 20%
notional at 1x and 40% at the 2x flex. It never borrows from short-slot budgets
or opens alongside a short.

To require a completed bullish Supertrend before long entries:

```bash
python3 slot_engine_offline_testing.py --strategy-dir testing_strategies \
  --start-index 15000 --filter-4h-supertrend \
  --filter-supertrend-timeframe 12h \
  --filter-4h-st-period 30 --filter-4h-st-multiplier 4 \
  --filter-supertrend-confirm-timeframe 4h \
  --filter-long-supertrend \
  --long-supertrend-timeframe 4h --long-supertrend-confirm-timeframe 4h \
  --long-supertrend-period 20 --long-supertrend-multiplier 3 \
  --long-budget-pct 2 --long-max-leverage 2 \
  --run-id lf_4h_p20_m3 --quiet
```

Long-enabled full-year 16-strategy results:

| Short filter | Long filter | Long size | Return | Trades | WR | PF | Max DD | Long return |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 12h(30,4) + 4h | none | 1x | +220.55% | 595 | 84.03% | 3.591 | 11.62% | +42.62% |
| 12h(30,4) + 4h | none | 2x | +222.53% | 653 | 79.48% | 3.043 | 18.88% | +77.54% |
| 12h(30,4) + 4h | 4h(20,3) | 2x | **+231.50%** | 650 | 79.23% | 3.174 | 18.88% | **+82.42%** |
| 12h(30,4) + 4h | 12h(30,4) + 4h | 2x | +204.05% | 639 | 79.50% | 3.328 | 21.95% | +66.60% |

The `4h(20,3)` bullish gate is the best return variant. The slow `12h(30,4)`
gate is too restrictive for long entries even though it is excellent for
filtering shorts. If drawdown control is prioritized over absolute return, the
short-only `12h + 4h` setup remains the better choice.

The same profile is promoted to `live/slot_engine.py` in v14.9.0. The final
11-strategy full-year replay (`live11_promotion_v1`) produced **+147.77%**,
1,714 closed trades, **73.40%** win rate, PF **1.578**, and max drawdown
**29.35%**. Compared with the 16-strategy reference run, return, win rate, and
drawdown improved while profit factor declined, so the smaller pool is the
intentional release tradeoff.

The promoted selection is:

`CARTER_SQZ`, `CVD_ACCEL_SNIPER`, `PROP_VWAS`, `TAKER_DELTA_BURST`,
`TREND_KST`, `MOM_PPO`, `OBI_ROUND_1`, `ELDER_RAY`, `VOL_SPIKE_FADE`,
`DONCHIAN_FAIL`, and `CYCLE_DPO`.

The launcher now synchronizes every `live/*.py` module, bundled strategies,
catalogs, and selection for Git, direct-HTTP, and staged updates. HTTP releases
also include both catalog files and the root tester dependencies. This keeps
the live strategy overlay and measured `Freq` column from drifting behind the
remote catalog. Tester-only `for_improvement/` and `sim/` stay at the
deployment root; they are never copied inside `live/`.

v14.9.1 fixes the budget display unit: tier percentages are now stored as
fractions before rendering. The 5x tier therefore shows `20%` per slot rather
than the erroneous `2000%`. This changes display and intermediate margin
estimation only; entries remain governed by the tier notional allocator.

#### Mandatory single-strategy timeframe matrix

Every candidate strategy must be tested against **every supported strategy
timeframe, one timeframe per run**, in this order:

`15m`, `30m`, `1h`, `2h`, `4h`, `6h`, `12h`.

- Run only one strategy and one timeframe per replay. Do not combine a
  multi-timeframe sweep into a single portfolio result.
- Use a unique `--run-id` containing both the strategy key and timeframe, for
  example `single_supertrend_15m`.
- Compare the seven runs on return, closed trades, win rate, profit factor, and
  maximum drawdown. A strategy's production `META.timeframe` is the best
  validated timeframe, not a repository-wide fixed interval.
- Keep each run's `offline_summary_<run-id>.json` until the matrix is reviewed.
  Re-run the full matrix after changing signal math, exit geometry, or the
  replay feature cache.
- Runs using `--strategy-timeframe` are written to
  `sim/results/TF_base_test/`, keeping the full matrix separate from regular
  portfolio results.
- Generate the ranked table, including the `1y-Return%` column, with:

  ```bash
  python3 sim/tf_matrix_report.py --result-dir sim/results/TF_base_test
  ```

Example for one strategy:

```bash
for tf in 15m 30m 1h 2h 4h 6h 12h; do
  python3 slot_engine_offline_testing.py \
    --strategy-dir testing_strategies_single \
    --strategy ST_REVERSAL --strategy-timeframe "$tf" \
    --start-index 15000 --run-id "single_supertrend_${tf}" --quiet
done
```

- **Host IP:** `45.76.202.148`
- **Location:** Vultr Cloud (Ubuntu 24.04 LTS / Linux 6.8 kernel)
- **Directory:** `/root/v14-bot`
- **Environment:** Python 3.12 Virtualenv (`/root/v14-bot/venv`)
- **Process Supervisor:** headless `live/start.py` (Session: `v14engine`)
- **Dashboard:** Textual Board (Session: `v14bot`)

### One-Click Desktop Script: `connect.sh`
Run on your local desktop to manage the VPS:
```bash
~/Desktop/vultr/connect.sh
```
- **Option 1:** Connect to Interactive SSH Shell
- **Option 2:** Deploy/Update Bot Files to Server (SCP/SFTP)
- **Option 3:** Rebuild Server Environment
- **Option 4:** Launch Headless Engine and Textual Board
- **Option 5:** Attach to the Running Textual Board

---

## 7. Autonomous Hot-Reload Supervisor (`live/updater.py`)

`live/start.py` is the first and only persistent process. It supervises the
bot and checks the network for a newer embedded updater version every 60
seconds. When one appears, it downloads `live/updater.py` to a temporary path,
runs it exactly once, deletes it, and restarts the bot. `live/updater.py` is a
one-shot patcher, not a daemon.
1. **Release comparison and staging:**
   - Reads the remote `live/MANIFEST.sha256`.
   - Downloads only files whose SHA-256 differs from the deployed copy.
   - Verifies each file before replacing anything.
   - Preserves `strategy_pool/selection.json`, `.env`, statistics, and logs.
2. **Immediate Lossless Hot-Reload Even While Trading:**
   - **No Stalling for Zero Slots:** Unlike legacy updaters that held updates indefinitely when positions were open, v14.6.2 performs immediate hot-reloads without closing trades.
   - **State Persistence:** All 10 physical slot allocations, strategy leases, entry prices, leverage stages, sizes, SLs, and TPs are atomically saved to `bot_statistics.json`.
   - **Clean Engine Hand-Off:** Supervisor sends `SIGINT` to the running engine process, which flushes final state and exits cleanly.
   - **Hot Swap:** the one-shot updater atomically replaces verified files; the resident launcher then starts the new supervisor.
   - **Zero Memory Loss:** API credentials (`GATE_API_KEY`, `GATE_API_SECRET`, `DRY_RUN=false`) are preserved in process memory without terminal re-prompting.
   - **Sub-Second Position Restoration:** The upgraded engine boots in < 2 seconds, loads `bot_statistics.json`, reconciles contract amounts with Gate.io exchange via CCXT, rearms master stop losses, and resumes real-time execution uninterrupted.

---

## 8. Strategy Governance & Mandatory 1:1 Test-Fidelity Rules

Mandatory repository rules are codified in [`STRATEGY_RULES.md`](STRATEGY_RULES.md) and [`.gemini/rules/strategy_test_fidelity.md`](.gemini/rules/strategy_test_fidelity.md):

### 1. The 1:1 Test File Implementation Mandate
- **Exact Mathematical Matching:** Indicator algorithms in `live/slot_engine.py` and `for_improvement/slot_engine.py` must duplicate the mathematical expressions in the test file line-for-line (e.g., Ehlers Hilbert Sine Wave crossover, Bill Williams Fractal Chaos Bands, 30-bar rolling CVD divergence, 4H Anchored Rolling VWAP, and Gaussian Fisher Transform).
- **Zero Anti-Lookahead Compromise:** All strategy triggers must evaluate on closed bars (`.iloc[-2]`), exactly mimicking how `shift(1)` was used in the backtests.
- **No Untested Approximations:** If a strategy requires tuning or parameter adjustment, the change **MUST** be made in the corresponding file inside `testfiles/` first, verified via backtest simulation, and only then mirrored into the live engine.

### 2. Operational Constraints
- **Directional Bias:** Strictly Short-Only on `SOL/USDT:USDT` perpetual futures.
- **Margin Mode:** Strictly Isolated margin per slot.
- **Max Risk:** Strictly capped at 10 physical slots (up to 45% maximum portfolio margin).
- **Execution Funnel:** Standard pool strategies must satisfy the 6-layer anti-chop funnel (Closed bar, 24H VWAP ceiling, 60m sweep, candle rejection pin/engulf, volume expansion, 15m flow outflow) before slot dispatch.
