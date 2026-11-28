# Vultr Trading Server & V14 CCXT Multi-Slot Bot Documentation

This directory contains the complete backup, SSH keys, launcher scripts, and instructions for controlling your remote Vultr trading server and running the **V14 Real-Time Multi-Slot CCXT Trading Bot**.

---

## 1. Remote Server Information

- **IP Address:** `45.76.202.148`
- **User:** `root`
- **Location / Host:** Vultr Cloud (Ubuntu 24.04 LTS / Linux 6.8 kernel)
- **Bot Working Directory:** `/root/v14-bot`
- **Dedicated Python Virtualenv:** `/root/v14-bot/venv` (Python 3.12 + CCXT + Pandas + NumPy + WebSockets)
- **Process Manager:** `tmux` (installed and ready)

---

## 2. How to Connect via SSH

Your private key is located in this directory (`id_rsa`), encrypted with your passphrase.

### Quick SSH Command:
```bash
ssh -i /home/local-ai/Desktop/vultr/id_rsa root@45.76.202.148
```

When prompted for the passphrase:
```text
Enter passphrase for key:
```
Enter your password:
```text
{5cT.M]5[aqbhs5]
```

---

## 3. How to Launch the Bot (Interactive API Key Prompt)

Once connected to the server, you have an interactive launcher that **asks for your Gate.io API credentials securely on live execution**:

```bash
# 1. Start or attach to a background tmux session
tmux new -A -s v14bot

# 2. Run the secure launcher
/root/v14-bot/venv/bin/python /root/v14-bot/start_bot.py
```

### Interactive Menu Options:
1. **Mode 1: DRY RUN (Paper Trading)**
   - Connects to Gate.io's live WebSocket ticker and multi-timeframe feeds.
   - Evaluates all 12 strategies and updates the terminal dashboard in real-time.
   - **Zero financial risk** (no real orders sent).
2. **Mode 2: LIVE EXECUTION**
   - Requires typing `LIVE` to confirm.
   - Prompts you for:
     - `Gate.io API Key`
     - `Gate.io API Secret` (masked / hidden as you type).
   - Keeps your API credentials **strictly in memory** (never written to plaintext config files).

### Tmux Cheatsheet (Leaving it running in the background):
- **Detach without stopping the bot:** Press `Ctrl + B`, then release and press `D`.
- **Reattach and check live logs anytime:**
  ```bash
  tmux attach -t v14bot
  ```

---

## 4. Multi-Slot Budget Architecture

Unlike Gate's standard interface which restricts you to 1 position at a time, this CCXT engine runs **4 independent strategy slots simultaneously**:

| Slot | Strategy Name | Weight | Risk Budget | Leverage | Exits |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **`ELDER_RAY`** | Elder Ray Bear Thrust | 60 pt | 4.5% | 5.0x | TP1: +2.0R \| TP2: +3.8R \| BE: +1.0R |
| **`ULTRA_VOL`** | Ultra Volatility Spike | 55 pt | 4.0% | 4.8x | TP1: +2.2R \| TP2: +3.5R \| BE: +1.0R |
| **`CYCLE_DPO`** | Cycle DPO Runner | 50 pt | 3.5% | 4.0x | TP1: +1.9R \| TP2: +3.2R \| BE: +0.9R |
| **`MFI_FLOW`** | MFI Money Flow Exhaustion | 45 pt | 3.0% | 3.8x | TP1: +1.8R \| TP2: +2.8R \| BE: +0.8R |

- **Portfolio Risk Cap:** Strictly capped at **14.0% total capital at risk**.
- **Execution Speed:** WebSocket ticker streams allow sub-second Breakeven ratchets, Trailing Stops, and Take Profits with zero 1-minute candle delay.

---

## 5. Live Logs & Monitoring Files

On the server, monitoring logs are saved continuously:
- **Dashboard & Slot Log:** `/root/v14-bot/logs/multislot_dashboard.log`
- **Raw Engine Execution Log:** `/root/v14-bot/logs/v14_engine.log`

To watch live logs from another terminal window:
```bash
tail -f /root/v14-bot/logs/multislot_dashboard.log
```

---

## 6. One-Click Management: `connect.sh`

A full-service interactive management script is available at `connect.sh`:

```bash
~/Desktop/vultr/connect.sh
```

### Menu Options Provided:
1. **Connect to Interactive SSH Shell** — Standard fast SSH access.
2. **Deploy/Update Bot Files to Server** — Automatically uploads all local changes to `/root/v14-bot/` on the server using `scp`.
3. **Prepare/Rebuild Server Python Environment** — Installs/verifies `python3-venv`, `pip`, `tmux`, and pip packages (`ccxt`, `pandas`, `numpy`, `websockets`, `dotenv`).
4. **Launch Bot in Tmux Session** — Connects and directly prompts mode / API keys inside a background `tmux` window.
5. **Attach to Running Bot Tmux Dashboard** — Quickly re-attaches to the live trading dashboard from your local desktop terminal.
