# V14 Apex Multi-Slot CCXT Real-Time Trading Engine

**Production Trading System & Multi-Strategy Concurrency Suite for Gate.io Perpetual Futures**

[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![CCXT Pro](https://img.shields.io/badge/ccxt.pro-WebSocket-green.svg)](https://github.com/ccxt/ccxt)
[![Exchange](https://img.shields.io/badge/exchange-Gate.io-red.svg)](https://www.gate.io)
[![Status](https://img.shields.io/badge/status-Live%20Production-brightgreen.svg)]()

---

## 1. Project Overview & Milestones

The **V14 Apex Engine** is a high-performance, event-driven algorithmic trading bot that trades USDT-margined perpetual futures (`SOL/USDT:USDT`). It breaks free from the restrictions of exchange-hosted AI strategy runtimes by using **Python + CCXT Pro WebSockets**, unlocking sub-second execution, multi-timeframe analysis (1D, 4H, 1H, 15m, 5m, 1m), and dynamic multi-slot portfolio management.

### Audited Benchmark Highlights (1-Year Continuous / 524,161 1m Bars):
- **Apex Alpha 100-Cycles Milestone:** **+1,537.87% Net Return** (Profit Factor: 6.000, Win Rate: 67.11%, Max Drawdown: -17.17%).
- **Grand Zenith Milestone:** **+504.1% Net Return** (Profit Factor: 3.75, Calmar Ratio: 24.07).
- **All 440 detailed test files, benchmarks, and trade journals** are preserved in the [`testresult/`](testresult/) directory.

---

## 2. Architecture & Core Innovations

### A. 10-Strategy Positive-Return Cohort
Rather than taking isolated, low-conviction trades, the engine monitors **10 audited positive-return strategies** concurrently:

| # | Slot Key | Strategy Name | Timeframe / Primary Indicators | Weight |
|:---:|:---|:---|:---|:---:|
| 1 | `APEX_CONF` | **Apex Power Confluence** | Dual Confluence: VWAS spread contraction + CVD acceleration | 70 pt |
| 2 | `ELDER_RAY` | **Elder Ray Bear Thrust** | 15m Bear Power impulse below EMA13 | 60 pt |
| 3 | `GLOBAL_CVD` | **Global Calmar CVD Delta** | 15m Cumulative Volume Delta breakdown | 58 pt |
| 4 | `PROP_VWAS` | **Prop Shield VWAS Session** | 15m Spread contraction + OBV distribution | 56 pt |
| 5 | `ULTRA_VOL` | **Ultra Volatility Spike** | 1m 1.6x Volume ratio + Upper-wick candle rejection | 55 pt |
| 6 | `CYCLE_DPO` | **Cycle DPO Runner** | 5m Detrended Price Oscillator roll | 50 pt |
| 7 | `MOM_PPO` | **Momentum PPO Pulse** | 5m Percentage Price Oscillator zero-cross | 48 pt |
| 8 | `TREND_KST` | **Trend KST Surge** | 5m Know Sure Thing 4-ROC momentum surge | 46 pt |
| 9 | `MFI_FLOW` | **MFI Money Flow Exhaustion** | 15m Money Flow Index (< 45) exhaustion | 45 pt |
| 10 | `VORTEX_FLUSH`| **Vortex Trend Flusher** | 5m Negative Vortex dominance ($VI^- > 1.15 \times VI^+$) | 42 pt |

### B. 100% Dynamic Capital Rebalancing & Trimming
- **Solo Signal:** If only one signal fires, it utilizes **100% of the active trading budget**, maximizing return potential.
- **Concurrent Signal (Partial Trim):** When a new signal fires while trades are already active, the engine **automatically trims a 35% slice** of the existing trade via `reduceOnly` market order to free margin and lock in profit, immediately funding the new opportunity.

### C. Exchange-Side Disconnection Safety
Every position immediately arms **native exchange-side conditional orders** on Gate.io:
- **Conditional Stop Loss:** Instant Market Buy triggers if mark price reaches $\ge \text{SL}$.
- **Conditional Take Profit:** Instant Market Buy triggers if mark price reaches $\le \text{TP2}$.
- *Protection Guarantee:* Full safety against liquidations or missed targets even if the VPS or internet completely disconnects.

### D. Startup Position Adoption
When the bot launches (or recovers from a reboot), it queries Gate.io via `fetch_positions()`. If an existing open position is detected, it **automatically adopts and manages it**, setting appropriate SL/TP levels and re-arming protective orders.

---

## 3. Remote Server Details & Deployment

- **Server IP:** `45.76.202.148`
- **Location:** Vultr Cloud (Ubuntu 24.04 LTS / Linux 6.8 kernel)
- **Directory:** `/root/v14-bot`
- **Virtual Environment:** `/root/v14-bot/venv` (Python 3.12 + CCXT Pro + Pandas + NumPy + WebSockets)
- **Process Manager:** `tmux` (Session name: `v14bot`)

---

## 4. One-Click Management: `connect.sh`

You can control the entire deployment, environment, and trading session locally using:

```bash
~/Desktop/vultr/connect.sh
```

### Menu Options:
```text
1) Connect to Interactive SSH Shell
2) Deploy/Update Bot Files to Server (Syncs code via SCP)
3) Prepare/Rebuild Server Python Environment (Venv + Dependencies)
4) Launch Bot in Tmux Session (Connect & Run)
5) Attach to Running Bot Tmux Dashboard
```

### Tmux Shortcuts (While viewing dashboard):
- **Detach (Leave bot running 24/7):** Press `Ctrl + B`, release, then press `D`.
- **Reattach from terminal:** `tmux attach -t v14bot` (or Option 5 in `connect.sh`).

---

## 5. Security Architecture

1. **In-Memory API Keys:** The interactive launcher (`start_bot.py`) prompts for your API secret masked using `getpass`, keeping credentials strictly in RAM.
2. **IP Whitelisting:** The Gate.io API key is hard-bound exclusively to Vultr IP `45.76.202.148`.
3. **Withdrawals Disabled:** API permissions are restricted to `Perpetual Futures (Read & Write)` and `Wallets (Read Only)`.
4. **Git Security:** `.gitignore` actively prevents private keys (`id_rsa`, `id_rsa_key`) and `.env` files from ever being committed to GitHub.

---

## 6. Progress & Future Roadmap (TODO)

### Current Progress (Completed ✅):
- [x] Server deployment on Vultr with automated setup and SSH authentication.
- [x] WebSocket real-time ticker stream via CCXT Pro.
- [x] Full 10-Strategy positive-return cohort ported from 1-year backtests.
- [x] Multi-timeframe caching (1D, 4H, 1H, 15m, 5m, 1m) without rate-limit throttling.
- [x] 100% budget dynamic capital rebalancer with 35% partial position trimming.
- [x] Native Gate.io exchange-side conditional Stop-Market and TP orders for disconnection backup.
- [x] Startup position adoption on reboot/restart.
- [x] Real-time, in-place ANSI terminal dashboard.
- [x] Complete project and 440 benchmark files archived to GitHub.

### Future Roadmap / Next Phases 🚀:
- [ ] **Phase 1: Dynamic Rolling Feedback (Kelly Multiplier):**
  - Implement a 15-trade rolling window tracker for live Win Rate (WR) and Profit Factor (PF) to automatically scale up leverage on win streaks and de-risk during chop.
- [ ] **Phase 2: Telegram / Discord Live Trade Alerts:**
  - Send instant push notifications for Signal Triggers, Partial Trims, Breakeven Locks, and TP/SL Exits with current PnL screenshots.
- [ ] **Phase 3: Multi-Asset Expansion:**
  - Extend the 10-slot multi-slot engine to scan both `SOL/USDT` and `BTC/USDT` or `ETH/USDT` concurrently while sharing the master risk budget.
- [ ] **Phase 4: SQLite Trade Journaling & Web UI:**
  - Automatically log all executed fills, slippage, and hold durations to a local SQLite database with a lightweight local web dashboard.

---

## 7. Vultr Cheapest Deployment Guide ($3.50 – $6.00 / month)

To run this bot 24/7 with 99.99% uptime for the absolute lowest cost, follow these exact settings when launching an instance on [Vultr](https://www.vultr.com):

### Recommended Server Specs:
| Option | Setting | Details / Reason |
| :--- | :--- | :--- |
| **Server Type** | **Cloud Compute - Shared CPU** | High performance shared vCPU is more than enough for CCXT WebSocket streaming. |
| **CPU Plan** | **Regular Cloud Compute ($3.50 - $6.00/mo)** | Select the 1 vCPU, 1 GB RAM, 25-32 GB NVMe SSD tier. |
| **Location** | **Tokyo, Singapore, or Frankfurt** | Choose Tokyo/Singapore for lowest network latency to Gate.io trading servers. |
| **Operating System** | **Ubuntu 24.04 LTS (x64)** | Clean, modern Linux kernel compatible with all libraries. |
| **Additional Features** | **IPv4 Only (Default)** | Disable Auto Backups to save $1.20/mo (since your code & tests are already saved to GitHub). |

### 3-Step Setup on a Brand-New Vultr Server:

1. **Copy your SSH Public Key to the Server:**
   ```bash
   ssh-copy-id -i ~/Desktop/vultr/id_rsa_key root@<YOUR_NEW_VULTR_IP>
   ```

2. **Run One-Click Environment Setup:**
   Run `connect.sh` on your desktop:
   ```bash
   ~/Desktop/vultr/connect.sh
   ```
   - Select **Option 3** (Prepare/Rebuild Server Python Environment).
   - Select **Option 2** (Deploy Bot Files).

3. **Launch & Detach (24/7 Autonomous Running):**
   - Select **Option 4** (Launch Bot in Tmux Session).
   - Enter your Gate.io API keys when prompted.
   - Press `Ctrl + B`, release, then press `D` to detach.

---

## 📌 Release & Versioning Rules (Mandatory for Every Update)

To ensure the **Autonomous Hot-Reload Supervisor (`start_bot.py`)** and **Live Dashboard** accurately detect, display, and apply updates without dropping open trades, follow these strict rules on every code change:

### 1. Mandatory Version Bump Rule
Every update (whether an engine fix, strategy tune, or new feature) **MUST** increment the semantic version number in two files:
1. `VERSION` (in repository root, e.g., `v14.2.2`)
2. `updates/VERSION` (in the updates directory)

### 2. Live Dashboard Notification Behavior
The engine automatically reads the version state:
- **Normal Status:**
  ```text
  === [MULTI-SLOT BUDGET DASHBOARD] ... | Version: v14.2.1 | Build Date: ... ===
  ```
- **Update Pending (Positions Open):**
  When a new version tag or commit is staged while trades are active, the dashboard displays:
  ```text
  === [MULTI-SLOT BUDGET DASHBOARD] ... | Version: v14.2.1 > (waiting) v14.2.2 | Build Date: ... ===
  ```

### 3. Safe Hot-Reload Lifecycle
- `start_bot.py` checks for updates every 60 seconds.
- It **never** interrupts active trades. It holds the update safely until `Active Slots: [0 / 10]`.
- Once all slots are flat, it hot-reloads via `os.execv`, keeping your API keys and execution mode intact in memory without prompting.
