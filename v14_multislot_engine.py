# ANSI Color Palette for Live Terminal Dashboard
C_RESET = "[0m"
C_BOLD = "[1m"
C_GREEN = "[92m"
C_RED = "[91m"
C_YELLOW = "[93m"
C_CYAN = "[96m"
C_BLUE = "[94m"
C_MAGENTA = "[95m"
C_GRAY = "[90m"
#!/usr/bin/env python3
"""
V14 Multi-Slot Concurrent Portfolio Engine (Gate.io / CCXT Real-Time)
--------------------------------------------------------------------
- Unrestricted CCXT architecture: Full multi-timeframe & live WebSocket streams
- Dynamic Multi-Slot Budget Management: 4 independent strategy slots with strict risk caps
- Weighted risk allocation per signal conviction (Elder Ray, Apex Confluence, DPO, MFI, Vol Spike)
- Independent lifecycle management (Entry, Breakeven, Partial TP1, Trailing SL, TP2) per slot
- Real-time terminal dashboard with color/formatting and live file logging
"""

import os
import sys
import time
import math
import asyncio
import logging
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd
import numpy as np
import ccxt.pro as ccxtpro
import ccxt
from dotenv import load_dotenv

# Load config
load_dotenv("/root/v14-bot/.env")

API_KEY = os.getenv("GATE_API_KEY", "")
API_SECRET = os.getenv("GATE_API_SECRET", "")
DRY_RUN = os.getenv("DRY_RUN", "true").lower() in ("true", "1", "yes")
MARKET = os.getenv("MARKET", "SOL/USDT:USDT")
SETTLE = os.getenv("SETTLE", "usdt")
BASE_LEVERAGE = int(os.getenv("LEVERAGE", "5"))

# Risk Budget Settings
MAX_PORTFOLIO_RISK_PCT = 0.14  # Max 14% total capital at risk across all slots
BASE_RISK_PER_SLOT = 0.035      # 3.5% default risk per slot

# Logging setup
LOG_DIR = "/root/v14-bot/logs"
os.makedirs(LOG_DIR, exist_ok=True)
ENGINE_LOG = os.path.join(LOG_DIR, "v14_engine.log")
DASHBOARD_LOG = os.path.join(LOG_DIR, "multislot_dashboard.log")

formatter = logging.Formatter("[%(asctime)s] %(message)s", datefmt="%H:%M:%S")

f_handler = logging.FileHandler(ENGINE_LOG)
f_handler.setFormatter(formatter)

d_handler = logging.FileHandler(DASHBOARD_LOG)
d_handler.setFormatter(formatter)

s_handler = logging.StreamHandler(sys.stdout)
s_handler.setFormatter(formatter)

logger = logging.getLogger("Engine")
logger.setLevel(logging.INFO)
logger.addHandler(f_handler)

dash_logger = logging.getLogger("Dashboard")
dash_logger.setLevel(logging.INFO)
dash_logger.addHandler(d_handler)
dash_logger.addHandler(s_handler)


class StrategySlot:
    def __init__(self, key: str, name: str, weight: int, tp1_r: float, tp2_r: float, be_r: float, risk_pct: float, max_lev: float, win_rate: float = 50.0, max_dd: float = 20.0):
        self.key = key
        self.name = name
        self.weight = weight
        self.tp1_r = tp1_r
        self.tp2_r = tp2_r
        self.be_r = be_r
        self.risk_pct = risk_pct
        self.max_lev = max_lev
        self.win_rate = win_rate
        self.max_dd = max_dd
        
        # Runtime State
        self.in_position = False
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.sl_dist = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.size = 0.0
        self.entry_time = 0.0
        self.tp1_hit = False
        self.be_active = False
        self.vol_locked = False
        self.last_exit_time = 0.0
        self.scale_stage = 0       # 0: None, 1: Probe (1x), 2: Full Scaled (dedicated leverage)
        self.order_id = None       # Gate.io Exchange Order/Position ID
        self.stop_order_id = None
        self.tp2_order_id = None
        self.proximity_pct = 0.0   # e.g. -15% away, or +100% (Triggered)
        self.proximity_desc = "Calibrating" 

    def reset(self):
        self.in_position = False
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.sl_dist = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.size = 0.0
        self.entry_time = 0.0
        self.tp1_hit = False
        self.be_active = False
        self.vol_locked = False
        self.last_exit_time = time.time()
        self.scale_stage = 0
        self.order_id = None       # Gate.io Exchange Order/Position ID
        self.stop_order_id = None
        self.tp2_order_id = None
        self.proximity_pct = 0.0   # e.g. -15% away, or +100% (Triggered)
        self.proximity_desc = "Calibrating" 


class V14MultiSlotPortfolioEngine:
    def __init__(self):
        self.market = MARKET
        self.settle = SETTLE
        self.dry_run = DRY_RUN
        self.base_leverage = BASE_LEVERAGE

        # CCXT Setup
        exchange_config = {
            "apiKey": API_KEY,
            "secret": API_SECRET,
            "enableRateLimit": True,
            "options": {"defaultType": "swap"},
        }
        self.exchange = ccxtpro.gate(exchange_config)

        # 10 Elite Audited Strategy Slots (Calibrated from 1-Year Continuous Backtest Suite)
        # Sizing & Leverage: Allocated according to Calmar Ratio, Win Rate, and Max Drawdown safety!
        self.slots: Dict[str, StrategySlot] = {
            # 1. Apex Confluence: AVWAP + Negative CVD Acceleration (Highest Net PnL +126.8%, Calmar 5.39)
            "APEX_CONF": StrategySlot(
                "APEX_CONF", "Apex Power Confluence", weight=75, tp1_r=2.2, tp2_r=11.0, be_r=1.2, risk_pct=0.060, max_lev=5, win_rate=50.0, max_dd=23.5
            ),
            # 2. Cycle DPO Runner: Top Cycle Peak Momentum Compounding (+1,106% Alpha, 65.4% Win Rate)
            "CYCLE_DPO": StrategySlot(
                "CYCLE_DPO", "Cycle DPO Runner", weight=70, tp1_r=1.9, tp2_r=3.8, be_r=0.9, risk_pct=0.055, max_lev=5, win_rate=65.4, max_dd=25.7
            ),
            # 3. Elder Ray Bear Thrust: EMA-13 Bear Power Slope (Fast Reactive Trend Breakdown)
            "ELDER_RAY": StrategySlot(
                "ELDER_RAY", "Elder Ray Bear Thrust", weight=65, tp1_r=2.0, tp2_r=3.8, be_r=1.0, risk_pct=0.050, max_lev=5, win_rate=58.2, max_dd=18.4
            ),
            # 4. Global Calmar CVD Delta: 30m Order Flow Divergence (+174% Yield, 7.81 Calmar, 52.8% WR)
            "GLOBAL_CVD": StrategySlot(
                "GLOBAL_CVD", "Global Calmar CVD Delta", weight=62, tp1_r=2.0, tp2_r=4.0, be_r=1.0, risk_pct=0.045, max_lev=5, win_rate=52.8, max_dd=22.3
            ),
            # 5. Momentum PPO Pulse: Dynamic Zero-Center Exhaustion Cross (Calmar 4.68, 64.3% WR)
            "MOM_PPO": StrategySlot(
                "MOM_PPO", "Momentum PPO Pulse", weight=55, tp1_r=1.8, tp2_r=3.2, be_r=0.9, risk_pct=0.040, max_lev=4, win_rate=64.3, max_dd=16.6
            ),
            # 6. Prop Shield VWAS: Volume Weighted Spread Contraction (Institutional Fair Value Anchor)
            "PROP_VWAS": StrategySlot(
                "PROP_VWAS", "Prop Shield VWAS Session", weight=52, tp1_r=2.0, tp2_r=3.5, be_r=1.0, risk_pct=0.040, max_lev=4, win_rate=48.5, max_dd=19.5
            ),
            # 7. Ultra Volatility Spike: Climactic Volume Climax Exhaustion Fade (Super-Low DD -12.0%)
            "ULTRA_VOL": StrategySlot(
                "ULTRA_VOL", "Ultra Volatility Spike", weight=50, tp1_r=2.2, tp2_r=3.5, be_r=1.0, risk_pct=0.035, max_lev=4, win_rate=45.6, max_dd=12.0
            ),
            # 8. Trend KST Surge: Multi-Horizon Martin Pring Momentum (53.4% WR, -21.2% DD at 3x)
            "TREND_KST": StrategySlot(
                "TREND_KST", "Trend KST Surge", weight=48, tp1_r=1.8, tp2_r=3.0, be_r=0.9, risk_pct=0.035, max_lev=3, win_rate=53.4, max_dd=21.2
            ),
            # 9. MFI Flow: Money Flow Index Climax Exhaustion (< 45 oversold dump)
            "MFI_FLOW": StrategySlot(
                "MFI_FLOW", "MFI Money Flow Exhaustion", weight=45, tp1_r=1.8, tp2_r=2.8, be_r=0.8, risk_pct=0.030, max_lev=3, win_rate=44.7, max_dd=19.5
            ),
            # 10. Vortex Trend Flusher: VI- / VI+ Trend Spread Flush
            "VORTEX_FLUSH": StrategySlot(
                "VORTEX_FLUSH", "Vortex Trend Flusher", weight=42, tp1_r=1.8, tp2_r=3.0, be_r=0.8, risk_pct=0.030, max_lev=3, win_rate=47.5, max_dd=24.1
            )
        }

        self.current_price = 0.0
        self.account_equity = 10000.0
        self.free_margin = 10000.0
        self.macro_pass = False
        self.macro_atr_1h = 0.50
        self.macro_hold_reasons = []
        self.total_realized_pnl = 0.0  # Cumulative Realized PnL ($)
        self.total_closed_trades = 0
        self.total_win_trades = 0
        self.last_dash_time = 0.0
        # Master Position Protection (Exchange-Side Safety Umbrella)
        self.master_stop_order_id = None
        self.master_stop_price = 0.0
        # Engine build / file modification timestamp
        try:
            self.file_path = os.path.abspath(__file__)
            mtime = os.path.getmtime(self.file_path)
            self.file_date_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
            self.file_basename = os.path.basename(self.file_path)
        except Exception:
            self.file_date_str = "Unknown"
            self.file_basename = "v14_engine.py" 

    async def init(self):
        dash_logger.info("==========================================================================")
        dash_logger.info("   V14 MULTI-SLOT CONCURRENT PORTFOLIO ENGINE (CCXT REAL-TIME)            ")
        dash_logger.info(f"   Target: {self.market} | Mode: {'DRY RUN (Paper)' if self.dry_run else 'LIVE PRODUCTION'}")
        dash_logger.info(f"   Slots: {len(self.slots)} Concurrent Independent Engines | Max Budget Risk: {MAX_PORTFOLIO_RISK_PCT*100:.1f}%")
        dash_logger.info("==========================================================================")
        await self.exchange.load_markets()
        
        # Explicitly configure 5x ISOLATED leverage on Gate.io
        try:
            await self.exchange.set_leverage(self.base_leverage, self.market, params={"marginMode": "isolated"})
            dash_logger.info(f"🛡️ [EXCHANGE MARGIN CONFIG] Successfully configured {self.base_leverage}x ISOLATED leverage on Gate.io!")
        except Exception as e:
            dash_logger.warning(f"⚠️ [EXCHANGE MARGIN CONFIG] Could not set 5x isolated on exchange: {e}")
        await self.update_account_balance()
        await self.update_macro_gates()
        await self.cleanup_all_exchange_triggers()
        await self.sync_existing_positions_on_startup()

    async def cleanup_all_exchange_triggers(self, keep_order_id: str = None):
        """Cancel all unauthorized, stale, or orphan conditional trigger orders on Gate.io.
        Ensures NO stray orders can ever interfere with active or closing trades."""
        if self.dry_run:
            return
        try:
            open_triggers = await self.exchange.fetch_open_orders(self.market, params={"trigger": True})
            for o in open_triggers:
                oid = str(o.get("id", ""))
                # If keep_order_id is specified (the active Broker Emergency Stop), preserve it; cancel everything else
                if oid and (keep_order_id is None or oid != str(keep_order_id)):
                    try:
                        await self.exchange.cancel_order(oid, self.market, params={"trigger": True})
                        dash_logger.info(f"🧹 [EXCHANGE ORDER SWEEPER] Cancelled stale/orphan trigger order on Gate.io (ID: {oid})")
                    except Exception:
                        pass
        except Exception as e:
            logger.warning(f"Error sweeping exchange trigger orders: {e}")

    async def sync_existing_positions_on_startup(self):
        """Scan Gate.io on startup for already-open positions and adopt them into the slot manager."""
        if self.dry_run:
            return
        try:
            positions = await self.exchange.fetch_positions([self.market])
            active_pos = None
            for p in positions:
                contracts = float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0)
                if abs(contracts) > 0 and p.get("symbol") == self.market:
                    active_pos = p
                    break

            if active_pos:
                contracts = abs(float(active_pos.get("contracts", 0.0) or active_pos.get("size", 0.0)))
                entry_price = float(active_pos.get("entryPrice", 0.0))
                side = active_pos.get("side", "short")
                dash_logger.info("**************************************************************************")
                dash_logger.info(f"⚡ [STARTUP SYNC] Detected pre-existing open {side.upper()} position on Gate.io!")
                dash_logger.info(f"   Position Size: {contracts} SOL | Average Entry: ${entry_price:.2f}")
                
                # Adopt position into Primary Slot (ELDER_RAY)
                primary_slot = self.slots["ELDER_RAY"]
                primary_slot.in_position = True
                primary_slot.entry_price = entry_price
                primary_slot.size = contracts
                primary_slot.entry_time = time.time()
                # Ensure adopted position has full 1.2x 1H ATR ($0.60+) safe breathing room
                safe_sl_dist = round(max(0.60, 1.2 * self.macro_atr_1h), 2)
                primary_slot.sl_price = round(entry_price + safe_sl_dist, 2)
                primary_slot.sl_dist = safe_sl_dist
                primary_slot.tp1_price = round(entry_price - (primary_slot.tp1_r * primary_slot.sl_dist), 2)
                primary_slot.tp2_price = round(entry_price - (primary_slot.tp2_r * primary_slot.sl_dist), 2)
                
                dash_logger.info(f"   Adopted by Slot: [ELDER_RAY] | Managed SL: ${primary_slot.sl_price:.2f} | TP1: ${primary_slot.tp1_price:.2f} | TP2: ${primary_slot.tp2_price:.2f}")
                dash_logger.info("**************************************************************************\n")
                
                # Place backup protective orders on Gate for this existing position
                await self.rearm_exchange_master_stop_loss()
            else:
                dash_logger.info("ℹ️ [STARTUP SYNC] No existing open positions found on Gate.io. Clean start.")
        except Exception as e:
            logger.warning(f"Error checking existing positions on startup: {e}")

    async def update_account_balance(self):
        """Fetch live account equity and margin."""
        if self.dry_run:
            return
        try:
            # Explicitly query Gate.io USDT futures settlement balance
            bal = await self.exchange.fetch_balance(params={"settle": self.settle})
            su = self.settle.upper()
            total_equity = bal.get("total", {}).get(su)
            free_margin = bal.get("free", {}).get(su)
            if total_equity is None and su in bal:
                total_equity = bal[su].get("total", 0.0)
                free_margin = bal[su].get("free", 0.0)
            self.account_equity = float(total_equity) if total_equity is not None else 0.0
            self.free_margin = float(free_margin) if free_margin is not None else 0.0
            dash_logger.info(f"[LIVE BALANCE SYNC] USDT Futures Equity: ${self.account_equity:,.2f} | Free: ${self.free_margin:,.2f}")
        except Exception as e:
            logger.warning(f"Failed to fetch live balance: {e}")

    async def update_macro_gates(self):
        """Fetch 1D, 4H, 1H Macro Gates in background."""
        try:
            d1 = await self.exchange.fetch_ohlcv(self.market, "1d", limit=35)
            h4 = await self.exchange.fetch_ohlcv(self.market, "4h", limit=65)
            h1 = await self.exchange.fetch_ohlcv(self.market, "1h", limit=65)

            df_1d = pd.DataFrame(d1, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_4h = pd.DataFrame(h4, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_1h = pd.DataFrame(h1, columns=["timestamp", "open", "high", "low", "close", "volume"])

            if len(df_1d) < 22 or len(df_4h) < 55 or len(df_1h) < 55:
                return

            # 1D EMA20 Slope and RVOL
            ema20_1d = df_1d["close"].ewm(span=20, adjust=False).mean()
            vol_ma20_1d = df_1d["volume"].rolling(20).mean()
            rvol_1d = df_1d["volume"].iloc[-1] / (vol_ma20_1d.iloc[-1] + 1e-9)
            d1_bear = (ema20_1d.iloc[-1] < ema20_1d.iloc[-2]) or (rvol_1d >= 1.20)

            # 4H EMA Alignment & ADX
            ema20_4h = df_4h["close"].ewm(span=20, adjust=False).mean()
            ema50_4h = df_4h["close"].ewm(span=50, adjust=False).mean()
            h4_bear = (ema20_4h.iloc[-1] <= ema50_4h.iloc[-1]) and (ema20_4h.iloc[-1] < ema20_4h.iloc[-2])

            highs_4h = df_4h["high"].values
            lows_4h = df_4h["low"].values
            closes_4h = df_4h["close"].values
            up = highs_4h[1:] - highs_4h[:-1]
            dn = lows_4h[:-1] - lows_4h[1:]
            p_dm = np.where((up > dn) & (up > 0), up, 0.0)
            m_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
            tr = np.maximum(highs_4h[1:] - lows_4h[1:], np.maximum(abs(highs_4h[1:] - closes_4h[:-1]), abs(lows_4h[1:] - closes_4h[:-1])))
            tr_smooth = pd.Series(tr).rolling(14).mean().values
            p_di = 100.0 * (pd.Series(p_dm).rolling(14).mean().values / (tr_smooth + 1e-9))
            m_di = 100.0 * (pd.Series(m_dm).rolling(14).mean().values / (tr_smooth + 1e-9))
            dx = 100.0 * (abs(p_di - m_di) / (p_di + m_di + 1e-9))
            adx_4h = pd.Series(dx).rolling(14).mean().iloc[-1]
            adx_bear = pd.isna(adx_4h) or (adx_4h >= 17.5 and m_di[-1] > p_di[-1])

            # 1H EMA20/50 & ATR
            ema20_1h = df_1h["close"].ewm(span=20, adjust=False).mean()
            ema50_1h = df_1h["close"].ewm(span=50, adjust=False).mean()
            h1_bear = (df_1h["close"].iloc[-1] <= ema20_1h.iloc[-1]) and (ema20_1h.iloc[-1] <= ema50_1h.iloc[-1])
            atr_1h = (df_1h["high"] - df_1h["low"]).rolling(14).mean().iloc[-1]

            reasons = []
            if not d1_bear:
                reasons.append("1D EMA20/RVOL not bearish")
            if not h4_bear:
                reasons.append("4H EMA20 > EMA50 (Awaiting 4H Bear Cross)")
            if not adx_bear:
                reasons.append(f"4H ADX ({adx_4h:.1f}) DI+ > DI- (Weak Bear Trend)")
            if not h1_bear:
                reasons.append("1H Price > EMA20/50 (1H Pullback in progress)")

            self.macro_hold_reasons = reasons
            self.macro_pass = bool(len(reasons) == 0)
            self.macro_atr_1h = float(atr_1h) if not pd.isna(atr_1h) else 0.50
        except Exception as e:
            logger.warning(f"Macro gate fetch error: {e}")

    async def render_terminal_dashboard(self):
        """Render multi-slot budget & position monitoring dashboard to terminal and log file."""
        now = time.time()
        if now - self.last_dash_time < 5.0:
            return
        self.last_dash_time = now

        active_slots = [s for s in self.slots.values() if s.in_position]
        total_risk_in_play = sum(s.risk_pct for s in active_slots)

        # Clear screen on terminal to keep a clean, persistent live UI (while log files keep full history)
        if sys.stdout.isatty() or os.getenv("TERM"):
            sys.stdout.write("\033[H\033[J")
            sys.stdout.flush()

        dash_logger.info(f"{C_BOLD}{C_CYAN}=== [MULTI-SLOT BUDGET DASHBOARD] {time.strftime('%Y-%m-%d %H:%M:%S')} | Build Date: {self.file_date_str} ({self.file_basename}) ==={C_RESET}")
        macro_status_str = f"{C_GREEN}🟢 OPEN (BEARISH CONFIRMED){C_RESET}" if self.macro_pass else f"{C_YELLOW}⏸️ FILTERED: {', '.join(self.macro_hold_reasons[:2])}{C_RESET}"
        dash_logger.info(
            f"Asset: {C_BOLD}{self.market}{C_RESET} | Price: {C_BOLD}${self.current_price:.2f}{C_RESET} | 1H ATR: ${self.macro_atr_1h:.2f}"
        )
        dash_logger.info(f"Macro Gate Status: {macro_status_str}")
        # Total Unrealized PnL (UPNL)
        total_open_qty = sum(s.size for s in active_slots)
        if total_open_qty > 0:
            avg_entry = sum(s.entry_price * s.size for s in active_slots) / total_open_qty
            total_upnl_usd = (avg_entry - self.current_price) * total_open_qty
            total_upnl_pct = ((avg_entry - self.current_price) / avg_entry) * 100.0
        else:
            total_upnl_usd = 0.0
            total_upnl_pct = 0.0

        pnl_col = C_GREEN if total_upnl_usd >= 0 else C_RED
        realized_col = C_GREEN if self.total_realized_pnl >= 0 else C_RED
        wr_pct = (self.total_win_trades / self.total_closed_trades * 100.0) if self.total_closed_trades > 0 else 0.0
        dash_logger.info(
            f"Capital: {C_BOLD}${self.account_equity:,.2f}{C_RESET} | "
            f"Realized PnL: {realized_col}{C_BOLD}${self.total_realized_pnl:+.2f}{C_RESET} | "
            f"UPnL: {pnl_col}{C_BOLD}${total_upnl_usd:+.2f} ({total_upnl_pct:+.2f}%){C_RESET} | "
            f"Win Rate: {C_BOLD}{wr_pct:.1f}%{C_RESET} ({self.total_win_trades}/{self.total_closed_trades})"
        )
        dash_logger.info(
            f"Risk In Play: {C_YELLOW}{total_risk_in_play*100:.1f}%{C_RESET} / {MAX_PORTFOLIO_RISK_PCT*100:.1f}% Max | Active Slots: [{C_BOLD}{len(active_slots)} / {len(self.slots)}{C_RESET}]"
        )
        dash_logger.info(f"{C_GRAY}--------------------------------------------------------------------------{C_RESET}")

        # Broker Master Position & Risk Umbrella
        total_open_qty = round(sum(s.size for s in active_slots), 2)
        dash_logger.info(f"{C_BOLD}{C_BLUE}------------------- [BROKER MASTER POSITION & SL MONITOR] ------------------{C_RESET}")
        if total_open_qty > 0:
            avg_entry = sum(s.entry_price * s.size for s in active_slots) / total_open_qty
            total_unrealized_usd = (avg_entry - self.current_price) * total_open_qty
            tot_pnl_pct = ((avg_entry - self.current_price) / avg_entry) * 100.0
            master_sl_label = f"{C_YELLOW}${self.master_stop_price:.2f} [Soft]{C_RESET} | {C_GREEN}Gate ID: {self.master_stop_order_id} [24/7 Shield]{C_RESET}" if self.master_stop_order_id else f"{C_YELLOW}${self.master_stop_price:.2f} [Broker Soft]{C_RESET}" if self.master_stop_price > 0 else f"{C_GRAY}STANDBY{C_RESET}"
            total_margin_used = sum((s.size * s.entry_price) / s.max_lev for s in active_slots)
            total_margin_pct = (total_margin_used / (self.account_equity + 1e-9)) * 100.0
            dash_logger.info(
                f"  🛡️ {C_BOLD}BROKER TOTAL POSITION: {total_open_qty:.2f} SOL (${total_open_qty*self.current_price:,.2f}){C_RESET} | "
                f"Margin Used: {C_BOLD}{C_YELLOW}${total_margin_used:,.2f} ({total_margin_pct:.1f}% Equity){C_RESET} | "
                f"Avg Entry: ${avg_entry:.2f} | Mark: ${self.current_price:.2f} | "
                f"PnL: {pnl_col}{C_BOLD}{tot_pnl_pct:+.2f}% (${total_unrealized_usd:+.2f}){C_RESET} | "
                f"MASTER SL: {master_sl_label}"
            )
        else:
            dash_logger.info(f"  🛡️ {C_GRAY}BROKER TOTAL POSITION: 0.00 SOL | MASTER SL: STANDBY (100% Cash Margin Liquid){C_RESET}")

        dash_logger.info(f"{C_BOLD}{C_BLUE}-------------------------- [ACTIVE POSITIONS CHECKLIST] -------------------------{C_RESET}")
        if len(active_slots) > 0:
            for key, s in self.slots.items():
                if s.in_position:
                    unrealized = s.entry_price - self.current_price
                    r_mult = unrealized / (s.sl_dist + 1e-9)
                    pnl_pct = (unrealized / s.entry_price) * s.max_lev * 100.0
                    elapsed = (now - s.entry_time) / 60.0
                    pos_notional = s.size * self.current_price
                    item_pnl_col = C_GREEN if unrealized >= 0 else C_RED
                    
                    # Investor Share & TP/SL Target Display
                    tp1_status = f"{C_GREEN}HIT{C_RESET}" if s.tp1_hit else f"${s.tp1_price:.2f}"
                    id_str = f"ID: {s.order_id}" if s.order_id else "ID: Pending"
                    stage_str = f"{C_CYAN}1x PROBE{C_RESET}" if s.scale_stage == 1 else f"{C_BOLD}{C_MAGENTA}{s.max_lev}x FULL{C_RESET}"
                    investor_margin = (s.size * s.entry_price) / s.max_lev
                    margin_pct = (investor_margin / (self.account_equity + 1e-9)) * 100.0
                    dash_logger.info(
                        f"  🟢 [{key}] {C_BOLD}{s.name:<22}{C_RESET} | {stage_str} | "
                        f"Share: {C_BOLD}{s.size:.2f} SOL (${pos_notional:,.1f}){C_RESET} | Margin: {C_YELLOW}${investor_margin:,.2f} ({margin_pct:.1f}%){C_RESET} | "
                        f"PnL: {item_pnl_col}{C_BOLD}{pnl_pct:+.2f}% ({r_mult:+.2f}R){C_RESET} | SL: {C_RED}${s.sl_price:.2f}{C_RESET} | TP1: {tp1_status} | TP2: {C_GREEN}${s.tp2_price:.2f}{C_RESET} | "
                        f"Stat: {C_CYAN}WR {s.win_rate:.1f}%{C_RESET} (DD -{s.max_dd:.1f}%) | Age: {elapsed:.1f}m"
                    )
        else:
            dash_logger.info(f"  🛡️ {C_GRAY}NO ACTIVE POSITIONS (All 10 slots standby, cash margin 100% liquid){C_RESET}")

        dash_logger.info(f"{C_BOLD}{C_BLUE}-------------------------- [SLOT PROXIMITY & SPECTRUM] -------------------------{C_RESET}")
        for key, s in self.slots.items():
            if s.in_position:
                pass  # Already detailed above in active checklist
            else:
                if s.proximity_pct > 90.0:
                    prox_str = f"{C_RED}⚠️ EXHAUST ({s.proximity_pct:+.0f}%){C_RESET}"
                elif s.proximity_pct >= 0.0:
                    prox_str = f"{C_GREEN}{C_BOLD}🔥 STRIKE ({s.proximity_pct:+.0f}%){C_RESET}"
                else:
                    prox_str = f"{C_GRAY}⏳ {s.proximity_pct:+.1f}% to Zone{C_RESET}"

                wr_col = C_GREEN if s.win_rate >= 55.0 else C_CYAN
                dash_logger.info(
                    f"  ⚪ [{key}] {s.name:<23} | {prox_str:<32} | "
                    f"1Y: {wr_col}WR {s.win_rate:.1f}%{C_RESET} (DD -{s.max_dd:.1f}%) | "
                    f"Budget: {C_YELLOW}{s.risk_pct*100:.1f}% @ {s.max_lev}x{C_RESET} | Target: +{s.tp1_r}R/+{s.tp2_r}R"
                )
        dash_logger.info("==========================================================================")
        dash_logger.info("   V14 MULTI-SLOT CONCURRENT PORTFOLIO ENGINE (CCXT REAL-TIME)            ")
        dash_logger.info(f"   Target: {self.market} | Mode: {'DRY RUN (Paper)' if self.dry_run else 'LIVE PRODUCTION'}")
        dash_logger.info(f"   Slots: {len(self.slots)} Concurrent Independent Engines | Max Budget Risk: {MAX_PORTFOLIO_RISK_PCT*100:.1f}%")
        dash_logger.info("==========================================================================")
        await self.exchange.load_markets()
        
        # Explicitly configure 5x ISOLATED leverage on Gate.io
        try:
            await self.exchange.set_leverage(self.base_leverage, self.market, params={"marginMode": "isolated"})
            dash_logger.info(f"🛡️ [EXCHANGE MARGIN CONFIG] Successfully configured {self.base_leverage}x ISOLATED leverage on Gate.io!")
        except Exception as e:
            dash_logger.warning(f"⚠️ [EXCHANGE MARGIN CONFIG] Could not set 5x isolated on exchange: {e}")
        await self.update_account_balance()
        await self.update_macro_gates()
        await self.cleanup_all_exchange_triggers()
        await self.sync_existing_positions_on_startup()

    async def cleanup_all_exchange_triggers(self, keep_order_id: str = None):
        """Cancel all unauthorized, stale, or orphan conditional trigger orders on Gate.io.
        Ensures NO stray orders can ever interfere with active or closing trades."""
        if self.dry_run:
            return
        try:
            open_triggers = await self.exchange.fetch_open_orders(self.market, params={"trigger": True})
            for o in open_triggers:
                oid = str(o.get("id", ""))
                # If keep_order_id is specified (the active Broker Emergency Stop), preserve it; cancel everything else
                if oid and (keep_order_id is None or oid != str(keep_order_id)):
                    try:
                        await self.exchange.cancel_order(oid, self.market, params={"trigger": True})
                        dash_logger.info(f"🧹 [EXCHANGE ORDER SWEEPER] Cancelled stale/orphan trigger order on Gate.io (ID: {oid})")
                    except Exception:
                        pass
        except Exception as e:
            logger.warning(f"Error sweeping exchange trigger orders: {e}")

    async def sync_existing_positions_on_startup(self):
        """Scan Gate.io on startup for already-open positions and adopt them into the slot manager."""
        if self.dry_run:
            return
        try:
            positions = await self.exchange.fetch_positions([self.market])
            active_pos = None
            for p in positions:
                contracts = float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0)
                if abs(contracts) > 0 and p.get("symbol") == self.market:
                    active_pos = p
                    break

            if active_pos:
                contracts = abs(float(active_pos.get("contracts", 0.0) or active_pos.get("size", 0.0)))
                entry_price = float(active_pos.get("entryPrice", 0.0))
                side = active_pos.get("side", "short")
                dash_logger.info("**************************************************************************")
                dash_logger.info(f"⚡ [STARTUP SYNC] Detected pre-existing open {side.upper()} position on Gate.io!")
                dash_logger.info(f"   Position Size: {contracts} SOL | Average Entry: ${entry_price:.2f}")
                
                # Adopt position into Primary Slot (ELDER_RAY)
                primary_slot = self.slots["ELDER_RAY"]
                primary_slot.in_position = True
                primary_slot.entry_price = entry_price
                primary_slot.size = contracts
                primary_slot.entry_time = time.time()
                # Ensure adopted position has full 1.2x 1H ATR ($0.60+) safe breathing room
                safe_sl_dist = round(max(0.60, 1.2 * self.macro_atr_1h), 2)
                primary_slot.sl_price = round(entry_price + safe_sl_dist, 2)
                primary_slot.sl_dist = safe_sl_dist
                primary_slot.tp1_price = round(entry_price - (primary_slot.tp1_r * primary_slot.sl_dist), 2)
                primary_slot.tp2_price = round(entry_price - (primary_slot.tp2_r * primary_slot.sl_dist), 2)
                
                dash_logger.info(f"   Adopted by Slot: [ELDER_RAY] | Managed SL: ${primary_slot.sl_price:.2f} | TP1: ${primary_slot.tp1_price:.2f} | TP2: ${primary_slot.tp2_price:.2f}")
                dash_logger.info("**************************************************************************\n")
                
                # Place backup protective orders on Gate for this existing position
                await self.rearm_exchange_master_stop_loss()
            else:
                dash_logger.info("ℹ️ [STARTUP SYNC] No existing open positions found on Gate.io. Clean start.")
        except Exception as e:
            logger.warning(f"Error checking existing positions on startup: {e}")

    async def update_account_balance(self):
        """Fetch live account equity and margin."""
        if self.dry_run:
            return
        try:
            # Explicitly query Gate.io USDT futures settlement balance
            bal = await self.exchange.fetch_balance(params={"settle": self.settle})
            su = self.settle.upper()
            total_equity = bal.get("total", {}).get(su)
            free_margin = bal.get("free", {}).get(su)
            if total_equity is None and su in bal:
                total_equity = bal[su].get("total", 0.0)
                free_margin = bal[su].get("free", 0.0)
            self.account_equity = float(total_equity) if total_equity is not None else 0.0
            self.free_margin = float(free_margin) if free_margin is not None else 0.0
            dash_logger.info(f"[LIVE BALANCE SYNC] USDT Futures Equity: ${self.account_equity:,.2f} | Free: ${self.free_margin:,.2f}")
        except Exception as e:
            logger.warning(f"Failed to fetch live balance: {e}")

    async def update_macro_gates(self):
        """Fetch 1D, 4H, 1H Macro Gates in background."""
        try:
            d1 = await self.exchange.fetch_ohlcv(self.market, "1d", limit=35)
            h4 = await self.exchange.fetch_ohlcv(self.market, "4h", limit=65)
            h1 = await self.exchange.fetch_ohlcv(self.market, "1h", limit=65)

            df_1d = pd.DataFrame(d1, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_4h = pd.DataFrame(h4, columns=["timestamp", "open", "high", "low", "close", "volume"])
            df_1h = pd.DataFrame(h1, columns=["timestamp", "open", "high", "low", "close", "volume"])

            if len(df_1d) < 22 or len(df_4h) < 55 or len(df_1h) < 55:
                return

            # 1D EMA20 Slope and RVOL
            ema20_1d = df_1d["close"].ewm(span=20, adjust=False).mean()
            vol_ma20_1d = df_1d["volume"].rolling(20).mean()
            rvol_1d = df_1d["volume"].iloc[-1] / (vol_ma20_1d.iloc[-1] + 1e-9)
            d1_bear = (ema20_1d.iloc[-1] < ema20_1d.iloc[-2]) or (rvol_1d >= 1.20)

            # 4H EMA Alignment & ADX
            ema20_4h = df_4h["close"].ewm(span=20, adjust=False).mean()
            ema50_4h = df_4h["close"].ewm(span=50, adjust=False).mean()
            h4_bear = (ema20_4h.iloc[-1] <= ema50_4h.iloc[-1]) and (ema20_4h.iloc[-1] < ema20_4h.iloc[-2])

            highs_4h = df_4h["high"].values
            lows_4h = df_4h["low"].values
            closes_4h = df_4h["close"].values
            up = highs_4h[1:] - highs_4h[:-1]
            dn = lows_4h[:-1] - lows_4h[1:]
            p_dm = np.where((up > dn) & (up > 0), up, 0.0)
            m_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
            tr = np.maximum(highs_4h[1:] - lows_4h[1:], np.maximum(abs(highs_4h[1:] - closes_4h[:-1]), abs(lows_4h[1:] - closes_4h[:-1])))
            tr_smooth = pd.Series(tr).rolling(14).mean().values
            p_di = 100.0 * (pd.Series(p_dm).rolling(14).mean().values / (tr_smooth + 1e-9))
            m_di = 100.0 * (pd.Series(m_dm).rolling(14).mean().values / (tr_smooth + 1e-9))
            dx = 100.0 * (abs(p_di - m_di) / (p_di + m_di + 1e-9))
            adx_4h = pd.Series(dx).rolling(14).mean().iloc[-1]
            adx_bear = pd.isna(adx_4h) or (adx_4h >= 17.5 and m_di[-1] > p_di[-1])

            # 1H EMA20/50 & ATR
            ema20_1h = df_1h["close"].ewm(span=20, adjust=False).mean()
            ema50_1h = df_1h["close"].ewm(span=50, adjust=False).mean()
            h1_bear = (df_1h["close"].iloc[-1] <= ema20_1h.iloc[-1]) and (ema20_1h.iloc[-1] <= ema50_1h.iloc[-1])
            atr_1h = (df_1h["high"] - df_1h["low"]).rolling(14).mean().iloc[-1]

            reasons = []
            if not d1_bear:
                reasons.append("1D EMA20/RVOL not bearish")
            if not h4_bear:
                reasons.append("4H EMA20 > EMA50 (Awaiting 4H Bear Cross)")
            if not adx_bear:
                reasons.append(f"4H ADX ({adx_4h:.1f}) DI+ > DI- (Weak Bear Trend)")
            if not h1_bear:
                reasons.append("1H Price > EMA20/50 (1H Pullback in progress)")

            self.macro_hold_reasons = reasons
            self.macro_pass = bool(len(reasons) == 0)
            self.macro_atr_1h = float(atr_1h) if not pd.isna(atr_1h) else 0.50
        except Exception as e:
            logger.warning(f"Macro gate fetch error: {e}")

    async def render_terminal_dashboard(self):
        """Render multi-slot budget & position monitoring dashboard to terminal and log file."""
        now = time.time()
        if now - self.last_dash_time < 5.0:
            return
        self.last_dash_time = now

        active_slots = [s for s in self.slots.values() if s.in_position]
        total_risk_in_play = sum(s.risk_pct for s in active_slots)

        # Clear screen on terminal to keep a clean, persistent live UI (while log files keep full history)
        if sys.stdout.isatty() or os.getenv("TERM"):
            sys.stdout.write("\033[H\033[J")
            sys.stdout.flush()

        dash_logger.info(f"=== [MULTI-SLOT BUDGET DASHBOARD] {time.strftime('%Y-%m-%d %H:%M:%S')} | Build Date: {self.file_date_str} ({self.file_basename}) ===")
        macro_status_str = "🟢 OPEN (BEARISH CONFIRMED)" if self.macro_pass else f"⏸️ FILTERED: {', '.join(self.macro_hold_reasons[:2])}"
        dash_logger.info(
            f"Asset: {self.market} | Price: ${self.current_price:.2f} | 1H ATR: ${self.macro_atr_1h:.2f}"
        )
        dash_logger.info(f"Macro Gate Status: {macro_status_str}")
        # Total Unrealized PnL (UPNL)
        total_open_qty = sum(s.size for s in active_slots)
        if total_open_qty > 0:
            avg_entry = sum(s.entry_price * s.size for s in active_slots) / total_open_qty
            total_upnl_usd = (avg_entry - self.current_price) * total_open_qty
            total_upnl_pct = ((avg_entry - self.current_price) / avg_entry) * 100.0
        else:
            total_upnl_usd = 0.0
            total_upnl_pct = 0.0

        wr_pct = (self.total_win_trades / self.total_closed_trades * 100.0) if self.total_closed_trades > 0 else 0.0
        dash_logger.info(
            f"Capital: ${self.account_equity:,.2f} | "
            f"Realized PnL: ${self.total_realized_pnl:+.2f} | "
            f"UPnL: ${total_upnl_usd:+.2f} ({total_upnl_pct:+.2f}%) | "
            f"Win Rate: {wr_pct:.1f}% ({self.total_win_trades}/{self.total_closed_trades})"
        )
        dash_logger.info(
            f"Risk In Play: {total_risk_in_play*100:.1f}% / {MAX_PORTFOLIO_RISK_PCT*100:.1f}% Max | Active Slots: [{len(active_slots)} / {len(self.slots)}]"
        )
        dash_logger.info("--------------------------------------------------------------------------")

        # Broker Master Position & Risk Umbrella
        total_open_qty = round(sum(s.size for s in active_slots), 2)
        dash_logger.info("------------------- [BROKER MASTER POSITION & SL MONITOR] ------------------")
        if total_open_qty > 0:
            avg_entry = sum(s.entry_price * s.size for s in active_slots) / total_open_qty
            total_unrealized_usd = (avg_entry - self.current_price) * total_open_qty
            tot_pnl_pct = ((avg_entry - self.current_price) / avg_entry) * 100.0
            master_sl_label = f"${self.master_stop_price:.2f} [Soft] | Gate ID: {self.master_stop_order_id} [24/7 Shield]" if self.master_stop_order_id else f"${self.master_stop_price:.2f} [Broker Soft]" if self.master_stop_price > 0 else "STANDBY"
            total_margin_used = sum((s.size * s.entry_price) / s.max_lev for s in active_slots)
            total_margin_pct = (total_margin_used / (self.account_equity + 1e-9)) * 100.0
            dash_logger.info(
                f"  🛡️ BROKER TOTAL POSITION: {total_open_qty:.2f} SOL (${total_open_qty*self.current_price:,.2f}) | "
                f"Margin Used: ${total_margin_used:,.2f} ({total_margin_pct:.1f}% Equity) | "
                f"Avg Entry: ${avg_entry:.2f} | Mark: ${self.current_price:.2f} | "
                f"PnL: {tot_pnl_pct:+.2f}% (${total_unrealized_usd:+.2f}) | "
                f"MASTER SL: {master_sl_label}"
            )
        else:
            dash_logger.info("  🛡️ BROKER TOTAL POSITION: 0.00 SOL | MASTER SL: STANDBY (100% Cash Margin Liquid)")

        dash_logger.info("-------------------------- [ACTIVE POSITIONS CHECKLIST] -------------------------")
        if len(active_slots) > 0:
            for key, s in self.slots.items():
                if s.in_position:
                    unrealized = s.entry_price - self.current_price
                    r_mult = unrealized / (s.sl_dist + 1e-9)
                    pnl_pct = (unrealized / s.entry_price) * s.max_lev * 100.0
                    elapsed = (now - s.entry_time) / 60.0
                    pos_notional = s.size * self.current_price
                    
                    # Investor Share & TP/SL Target Display
                    master_check = f"🛡️ Master SL: ${self.master_stop_price:.2f}" if self.master_stop_order_id else "⏳ Arming SL"
                    tp1_status = "HIT" if s.tp1_hit else f"${s.tp1_price:.2f}"
                    id_str = f"ID: {s.order_id}" if s.order_id else "ID: Pending"
                    stage_str = "1x PROBE" if s.scale_stage == 1 else f"{s.max_lev}x FULL"
                    investor_margin = (s.size * s.entry_price) / s.max_lev
                    margin_pct = (investor_margin / (self.account_equity + 1e-9)) * 100.0
                    dash_logger.info(
                        f"  🟢 [{key}] {s.name:<20} | {id_str} | Stage: {stage_str} | "
                        f"Share: {s.size:.2f} SOL (${pos_notional:,.1f}) | Margin: ${investor_margin:,.2f} ({margin_pct:.1f}%) | "
                        f"PnL: {pnl_pct:+.2f}% ({r_mult:+.2f}R) | SL: ${s.sl_price:.2f} | TP1: {tp1_status} | TP2: ${s.tp2_price:.2f} | Age: {elapsed:.1f}m"
                    )
        else:
            dash_logger.info("  🛡️ NO ACTIVE POSITIONS (All 10 slots standby, cash margin 100% liquid)")

        dash_logger.info("-------------------------- [SLOT PROXIMITY & SPECTRUM] -------------------------")
        for key, s in self.slots.items():
            if s.in_position:
                pass  # Already detailed above in active checklist
            else:
                # Uncapped Spectrum Display:
                # < 0%: Developing (-100% to -1%)
                # 0% to +90%: Ultra-Safe Sniper Trigger Zone (Early to Mid Entry Window)
                # > +90%: Over-extended / Stale Exhaustion (BLOCKED from entry to avoid chasing)
                if s.proximity_pct > 90.0:
                    prox_str = f"⚠️ EXHAUST ({s.proximity_pct:+.0f}%)"
                elif s.proximity_pct >= 0.0:
                    prox_str = f"🔥 STRIKE ({s.proximity_pct:+.0f}%)"
                else:
                    prox_str = f"⏳ {s.proximity_pct:+.1f}% to Zone"

                dash_logger.info(
                    f"  ⚪ [{key}] {s.name:<24} | {prox_str:<21} | Budget: {s.risk_pct*100:.1f}% @ {s.max_lev}x | "
                    f"Target: +{s.tp1_r}R/+{s.tp2_r}R"
                )
        dash_logger.info("==========================================================================")

    async def reconcile_active_order_status(self):
        """ID-based order tracking: Polls Gate.io to verify if conditional Master SL fired on exchange."""
        if self.dry_run or not self.master_stop_order_id:
            return
        try:
            o = await self.exchange.privateFuturesGetSettlePriceOrdersOrderId({
                'settle': self.settle,
                'order_id': str(self.master_stop_order_id)
            })
            order_status = o.get('status')
            if order_status in ('finished', 'triggered'):
                dash_logger.info(f"🚨 [MASTER SL TRIGGERED] Exchange Master Stop Loss Order {self.master_stop_order_id} TRIGGERED on Gate.io! Liquidating all slots.")
                self.master_stop_order_id = None
                for key, s in self.slots.items():
                    if s.in_position:
                        s.reset()
        except Exception:
            pass

    async def rearm_exchange_master_stop_loss(self):
        """HYBRID DUAL-LAYER STOP LOSS ARCHITECTURE:
        Layer 1 (Software Master Stop): Tracks individual investor stops (+0.60 to +1.2x ATR) with 
                zero-latency tick execution on WebSocket without premature exchange wicks.
        Layer 2 (Exchange-Side Emergency Shield on Gate.io): Arms a native conditional order directly
                on Gate.io matching engine using Mark Price (price_type=1) with a wide emergency buffer 
                (+2.0x 1H ATR). Protects 100% of your capital 24/7 even if the bot or internet goes offline!"""
        active_slots = [s for s in self.slots.values() if s.in_position and s.size > 0]
        
        # When all positions close: Run complete sweep to ensure 100% clean slate on Gate.io
        if not active_slots:
            await self.cleanup_all_exchange_triggers()
            self.master_stop_order_id = None
            self.master_stop_price = 0.0
            dash_logger.info("🧹 [BROKER LEDGER] All slots flat. Exchange order book swept clean.")
            return

        total_open_qty = round(sum(s.size for s in active_slots), 2)
        highest_sl = round(max(s.sl_price for s in active_slots), 2)
        
        # Layer 1: Software Master Stop price (tight tick protection)
        min_safe_master_sl = round(self.current_price + max(0.60, 1.2 * self.macro_atr_1h), 2)
        effective_master_sl = max(highest_sl, min_safe_master_sl)
        self.master_stop_price = effective_master_sl

        # Layer 2: Exchange-Side Emergency Shield (Wide Mark-Price Fallback: +2.0x ATR)
        emergency_shield_sl = round(self.current_price + max(1.00, 2.0 * self.macro_atr_1h), 2)
        
        if not self.dry_run:
            # Full Sweep: Purge ALL trigger orders before arming the new single authorized emergency shield
            await self.cleanup_all_exchange_triggers()
            self.master_stop_order_id = None

            # Brief delay to guarantee entry order is fully matched in Gate.io book
            await asyncio.sleep(2.0)

            try:
                sl_params = {
                    "stopLossPrice": emergency_shield_sl,
                    "close": True,
                    "price_type": 1  # Mark Price: immune to single deal wicks and bid/ask bounce
                }
                sl_res = await self.exchange.create_order(
                    self.market, "market", "buy", total_open_qty, params=sl_params
                )
                self.master_stop_order_id = sl_res.get("id")
                dash_logger.info(f"🛡️ [HYBRID SHIELD ACTIVE] Software SL: ${effective_master_sl:.2f} | Gate.io 24/7 Emergency SL: ${emergency_shield_sl:.2f} [Mark Price] (ID: {self.master_stop_order_id})")
            except Exception as e:
                logger.warning(f"Could not arm Gate.io emergency shield stop: {e}")

    async def manage_slot_exits(self, tick_price: float):
        """Zero-latency tick monitor: Each signal acts as an independent investor in the merged trade.
        When an individual signal hits its TP1, TP2, BE, or SL, it removes ONLY its own allocated share."""
        active_slots = [s for s in self.slots.values() if s.in_position]
        if not active_slots:
            return

        # 1. Check Master Stop Loss Ceiling across total position (only after 15s grace period from latest entry)
        latest_entry_time = max(s.entry_time for s in active_slots)
        cur_time = time.time()
        if (cur_time - latest_entry_time >= 30.0) and (self.master_stop_price > 0 and tick_price >= self.master_stop_price):
            dash_logger.info(f"🛑 [MASTER STOP LOSS TRIGGERED] Tick ${tick_price:.2f} breached Master SL ${self.master_stop_price:.2f}!")
            for key, s in list(self.slots.items()):
                if s.in_position:
                    await self.close_slot(s, reason="MASTER_SL")
            await self.rearm_exchange_master_stop_loss()
            return

        # 2. Check Each Investor Signal's Independent Exits
        need_master_rearm = False
        for key, s in list(self.slots.items()):
            if not s.in_position:
                continue

            cur_time = time.time()
            elapsed_secs = cur_time - s.entry_time
            elapsed_mins = elapsed_secs / 60.0
            unrealized = s.entry_price - tick_price

            # Grace Period (15 seconds): Prevents instant execution fill jitter or spread noise from triggering SL immediately
            if elapsed_secs < 30.0:
                continue

            # Breakeven Ratchet for this specific investor share
            if not s.be_active and tick_price <= (s.entry_price - (s.be_r * s.sl_dist)):
                s.sl_price = min(s.sl_price, s.entry_price)
                s.be_active = True
                dash_logger.info(f"🎯 [{key}] INVESTOR BE RATCHET: Share {s.size:.2f} SOL locked at ${s.sl_price:.2f} (Reached +{s.be_r}R)")
                need_master_rearm = True

            # Individual Investor Stop Loss (Removes ONLY its own size)
            if tick_price >= s.sl_price:
                dash_logger.info(f"🛑 [{key}] INVESTOR STOP LOSS HIT: Price ${tick_price:.2f} >= SL ${s.sl_price:.2f}. Liquidating share of {s.size:.2f} SOL.")
                await self.close_slot(s, reason="SL")
                need_master_rearm = True
                continue

            # Individual Investor TP1 Partial Scale Out (25% of this investor's share)
            if not s.tp1_hit and tick_price <= s.tp1_price:
                scale_qty = round(s.size * 0.25, 2)
                if scale_qty > 0:
                    partial_realized_usd = (s.entry_price - tick_price) * scale_qty
                    self.total_realized_pnl += partial_realized_usd
                    dash_logger.info(f"💰 [{key}] INVESTOR TP1 HIT! Scaling out 25% of share ({scale_qty} SOL) at ${tick_price:.2f} | Realized: +${partial_realized_usd:.2f}")
                    if not self.dry_run:
                        try:
                            await self.exchange.create_order(self.market, "market", "buy", scale_qty, params={"reduceOnly": True})
                        except Exception as e:
                            logger.error(f"[{key}] TP1 order error: {e}")
                    s.size = round(s.size - scale_qty, 2)
                    s.tp1_hit = True
                    s.be_active = True
                    s.sl_price = round(s.entry_price - 0.50 * s.sl_dist, 2)
                    need_master_rearm = True

            # Individual Investor TP2 Full Target Runner (Removes remainder of this investor's share)
            elif tick_price <= s.tp2_price:
                dash_logger.info(f"🏆 [{key}] INVESTOR TP2 RUNNER HIT! Full target reached at ${tick_price:.2f} <= ${s.tp2_price:.2f}. Liquidating remaining share.")
                await self.close_slot(s, reason="TP2")
                need_master_rearm = True
                continue

            # Stagnation Time Stop (4 hours without TP1)
            elif elapsed_mins >= 240.0 and not s.tp1_hit:
                dash_logger.info(f"⏰ [{key}] INVESTOR TIME STOP: 240 mins elapsed without TP1. Closing investor share.")
                await self.close_slot(s, reason="TIME_STOP")
                need_master_rearm = True
                continue

        if need_master_rearm:
            await self.rearm_exchange_master_stop_loss()

    async def close_slot(self, slot: StrategySlot, reason: str = "MANUAL"):
        """Liquidates ONLY this signal's dedicated investor share from the merged position.
        Enforces strict Broker Ledger Isolation: an investor is strictly forbidden from selling
        more than its recorded share, protecting the shares of all other 9 active investors."""
        investor_share = round(slot.size, 2)
        if investor_share <= 0:
            slot.reset()
            return

        # Ledger Protection Check: Verify against total active ledger
        active_investors = [s for s in self.slots.values() if s.in_position and s.key != slot.key]
        protected_shares_sum = round(sum(s.size for s in active_investors), 2)
        is_last_investor = (len(active_investors) == 0)

        # FINAL INVESTOR RECONCILIATION:
        # If this is the last investor standing, query the live exchange position directly
        # to wipe out any 0.01 fractional rounding dust so no micro-residue is left open!
        exec_qty = investor_share
        if is_last_investor and not self.dry_run:
            try:
                live_positions = await self.exchange.fetch_positions([self.market])
                for p in live_positions:
                    if p.get("symbol") == self.market:
                        live_contracts = abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0))
                        if live_contracts > 0:
                            exec_qty = round(live_contracts, 2)
                            break
            except Exception:
                pass

        realized_usd = (slot.entry_price - self.current_price) * exec_qty
        realized_pct = ((slot.entry_price - self.current_price) / slot.entry_price) * slot.max_lev * 100.0
        self.total_realized_pnl += realized_usd
        self.total_closed_trades += 1
        if realized_usd > 0:
            self.total_win_trades += 1

        last_tag = " (FINAL INVESTOR - FLUSHING COMPLETE POSITION)" if is_last_investor else f" | Protected Peer Shares: {protected_shares_sum:.2f} SOL"
        dash_logger.info(
            f"💵 [BROKER LEDGER] Investor [{slot.key}] Exiting ({reason}){last_tag} | "
            f"Liquidating Share: {exec_qty:.2f} SOL | "
            f"Realized PnL: {realized_pct:+.2f}% (${realized_usd:+.2f}) | Cumulative: ${self.total_realized_pnl:+.2f}"
        )

        if not self.dry_run:
            try:
                # Strictly exit this investor's share (or exact live position if last investor)
                await self.exchange.create_order(self.market, "market", "buy", exec_qty, params={"reduceOnly": True})
            except Exception as e:
                logger.error(f"Broker error liquidating investor share [{slot.key}]: {e}")
        
        slot.reset()

    async def evaluate_and_route_signals(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame, df_15m: pd.DataFrame):
        """Multi-Timeframe 12-Strategy Signal Detection & Budget Routing."""
        if len(df_1m) < 65:
            return

        current_price = df_1m["close"].iloc[-1]
        lookback_high = df_1m["high"].iloc[-61:-1].max()

        # Check budget ceiling before computing entries
        active_slots = [s for s in self.slots.values() if s.in_position]
        current_risk = sum(s.risk_pct for s in active_slots)

        # 15m Indicator Engine
        sig_vwas = False
        sig_cvd = False
        sig_mfi = False
        sig_elder = False
        
        # Calculate Proximity % to Trigger:
        # 100% means condition is fully satisfied and firing
        # Negative % (e.g. -25%) represents how far away the price/indicator is from trigger threshold

        if len(df_15m) >= 25:
            # VWAS Spread & OBV Distribution
            spread = (df_15m['high'] - df_15m['low']) * df_15m['volume']
            vwas_20ma = spread.rolling(20).mean()
            vwas_contracting = spread.iloc[-1] < vwas_20ma.iloc[-1] if not pd.isna(vwas_20ma.iloc[-1]) else False
            closes_15 = df_15m['close'].values
            vols_15 = df_15m['volume'].values
            direction = np.where(closes_15[1:] > closes_15[:-1], 1.0, np.where(closes_15[1:] < closes_15[:-1], -1.0, 0.0))
            obv = np.concatenate([[0.0], np.cumsum(direction * vols_15[1:])])
            obv_falling = bool(obv[-1] <= obv[-2]) if len(obv) >= 2 else False
            sig_vwas = bool(vwas_contracting and obv_falling)

            # Cumulative Volume Delta (CVD) Acceleration
            opens_15 = df_15m['open'].values
            highs_15 = df_15m['high'].values
            lows_15 = df_15m['low'].values
            ranges = highs_15 - lows_15
            ranges[ranges == 0] = 1e-8
            delta = vols_15 * ((closes_15 - opens_15) / ranges)
            accel = delta[-1] - (2.0 * delta[-2]) + delta[-3]
            sig_cvd = bool(accel <= 0.0 and delta[-1] <= 0.0)

            # Elder Ray
            ema13_15m = df_15m["close"].ewm(span=13, adjust=False).mean()
            bear_p = df_15m["low"] - ema13_15m
            sig_elder = bool(bear_p.iloc[-1] < bear_p.iloc[-2])

            # MFI
            tp = (df_15m["high"] + df_15m["low"] + df_15m["close"]) / 3.0
            raw_mf = tp * df_15m["volume"]
            mf_sign = np.where(tp > tp.shift(1), 1.0, -1.0)
            pos_mf = pd.Series(np.where(mf_sign > 0, raw_mf, 0.0)).rolling(14).sum()
            neg_mf = pd.Series(np.where(mf_sign < 0, raw_mf, 0.0)).rolling(14).sum()
            mfi = 100.0 - (100.0 / (1.0 + (pos_mf / (neg_mf + 1e-9))))
            sig_mfi = bool(mfi.iloc[-1] < 45.0)

        # 5m Indicator Engine
        sig_dpo = False
        sig_ppo = False
        sig_kst = False
        sig_vortex = False

        if len(df_5m) >= 45:
            closes_5m = df_5m["close"]
            # DPO
            dpo_5m = closes_5m - closes_5m.rolling(20).mean().shift(11)
            sig_dpo = bool(len(dpo_5m) >= 3 and dpo_5m.iloc[-1] < dpo_5m.iloc[-2] and dpo_5m.iloc[-2] > 0)

            # PPO
            ema12 = closes_5m.ewm(span=12, adjust=False).mean()
            ema26 = closes_5m.ewm(span=26, adjust=False).mean()
            ppo = ((ema12 - ema26) / ema26.replace(0, 1e-8)) * 100.0
            sig_ppo = bool(ppo.iloc[-1] <= 0)

            # KST
            roc1 = closes_5m.diff(10) / closes_5m.shift(10).replace(0, 1e-8)
            roc2 = closes_5m.diff(15) / closes_5m.shift(15).replace(0, 1e-8)
            roc3 = closes_5m.diff(20) / closes_5m.shift(20).replace(0, 1e-8)
            roc4 = closes_5m.diff(30) / closes_5m.shift(30).replace(0, 1e-8)
            kst = (roc1.rolling(10).mean()*1.0) + (roc2.rolling(10).mean()*2.0) + (roc3.rolling(10).mean()*3.0) + (roc4.rolling(15).mean()*4.0)
            sig_kst = bool(kst.iloc[-1] <= 0)

            # Vortex
            tr_5m = pd.concat([df_5m['high'] - df_5m['low'], (df_5m['high'] - df_5m['close'].shift(1)).abs(), (df_5m['low'] - df_5m['close'].shift(1)).abs()], axis=1).max(axis=1)
            atr_v = tr_5m.rolling(14).sum()
            vm_p = (df_5m['high'] - df_5m['low'].shift(1)).abs().rolling(14).sum()
            vm_m = (df_5m['low'] - df_5m['high'].shift(1)).abs().rolling(14).sum()
            vi_plus = vm_p / (atr_v + 1e-9)
            vi_minus = vm_m / (atr_v + 1e-9)
            sig_vortex = bool(vi_minus.iloc[-1] > vi_plus.iloc[-1] * 1.15)

        # 1m Volatility Spike
        mean_vol = df_1m["volume"].iloc[-21:-1].mean()
        cur_v_rat = df_1m["volume"].iloc[-1] / (mean_vol + 1e-9)
        cur = df_1m.iloc[-1]
        body = abs(cur["close"] - cur["open"])
        upper_wick = cur["high"] - max(cur["open"], cur["close"])
        sig_vol = bool(cur_v_rat >= 1.60 and (upper_wick >= body * 1.1) and (cur["close"] < cur["open"]))

        # --- CALCULATE CONTINUOUS UNCAPPED SPECTRUM (-100% -> 0% -> +100% -> +200%) ---
        # 1. Elder Ray: continuous acceleration below threshold
        if len(df_15m) >= 25:
            d_bear = bear_p.iloc[-1] - bear_p.iloc[-2]
            scale = abs(bear_p.iloc[-2]) + 1e-6
            raw_elder_prog = (-d_bear / scale) * 100.0
            self.slots["ELDER_RAY"].proximity_pct = round(raw_elder_prog, 1)

        # 2. Ultra Vol: volume ratio (0% at 1.0x, +100% at 1.6x, > +100% if climactic)
        v_prog = ((cur_v_rat - 1.0) / 0.60) * 100.0
        self.slots["ULTRA_VOL"].proximity_pct = round(v_prog, 1)

        # 3. Cycle DPO: DPO oscillation around zero line
        if len(df_5m) >= 45:
            dpo_val = dpo_5m.iloc[-1] if len(dpo_5m) >= 1 else 0.0
            self.slots["CYCLE_DPO"].proximity_pct = round(-dpo_val * 60.0, 1)

        # 4. MFI: 0% at 50, +100% at 45, > +100% if deeply oversold (< 40)
        if len(df_15m) >= 25:
            mfi_curr = mfi.iloc[-1] if not pd.isna(mfi.iloc[-1]) else 50.0
            raw_mfi_prog = ((50.0 - mfi_curr) / 5.0) * 100.0
            self.slots["MFI_FLOW"].proximity_pct = round(raw_mfi_prog, 1)

        # 5. Momentum PPO: continuous momentum below zero
        if len(df_5m) >= 45:
            ppo_curr = ppo.iloc[-1] if not pd.isna(ppo.iloc[-1]) else 0.0
            self.slots["MOM_PPO"].proximity_pct = round(-ppo_curr * 150.0, 1)

        # 6. Trend KST: continuous momentum below zero
        if len(df_5m) >= 45:
            kst_curr = kst.iloc[-1] if not pd.isna(kst.iloc[-1]) else 0.0
            self.slots["TREND_KST"].proximity_pct = round(-kst_curr * 100.0, 1)

        # 7. Global CVD: Normalized Acceleration Delta (scaled nicely between -100% and +200%)
        if len(df_15m) >= 25:
            mean_vol_15 = np.mean(vols_15[-10:]) + 1e-9
            norm_accel = accel / mean_vol_15
            self.slots["GLOBAL_CVD"].proximity_pct = round(-norm_accel * 100.0, 1)

        # 8. Prop VWAS: Spread vs 20MA
        if len(df_15m) >= 25:
            vwas_diff = ((vwas_20ma.iloc[-1] - spread.iloc[-1]) / (vwas_20ma.iloc[-1] + 1e-9)) * 100.0 if not pd.isna(vwas_20ma.iloc[-1]) else -20.0
            self.slots["PROP_VWAS"].proximity_pct = round(vwas_diff, 1)

        # 9. Vortex Flush: VI- minus VI+ ratio
        if len(df_5m) >= 45:
            v_ratio = ((vi_minus.iloc[-1] - vi_plus.iloc[-1] * 1.15) / (vi_plus.iloc[-1] + 1e-9)) * 100.0
            self.slots["VORTEX_FLUSH"].proximity_pct = round(v_ratio, 1)

        # 10. Apex Confluence: min of VWAS and CVD
        if len(df_15m) >= 25:
            self.slots["APEX_CONF"].proximity_pct = round(min(self.slots["PROP_VWAS"].proximity_pct, self.slots["GLOBAL_CVD"].proximity_pct), 1)

        # --- ROUTE TO SLOTS BY AUDITED PRIORITY & CONCURRENT BATCH SIZING ---
        if not self.macro_pass:
            return

        # Dynamic Stop Reference Anchor: Use recent 15m high if 60m lookback is too distant
        recent_15m_high = df_1m["high"].iloc[-15:].max() if len(df_1m) >= 15 else lookback_high
        anchor_high = lookback_high if not pd.isna(lookback_high) else recent_15m_high

        # Check for Scale-In triggers on active Stage 1 positions first:
        for k, s in self.slots.items():
            if s.in_position and s.scale_stage == 1 and 50.0 <= s.proximity_pct <= 90.0:
                await self.scale_in_slot(k, current_price, anchor_high)

        # 1. Collect all valid candidates triggering in this cycle
        candidates = []
        if (not self.slots["APEX_CONF"].in_position or self.slots["APEX_CONF"].scale_stage == 1) and sig_vwas and sig_cvd:
            candidates.append("APEX_CONF")
        if (not self.slots["ELDER_RAY"].in_position or self.slots["ELDER_RAY"].scale_stage == 1) and sig_elder:
            candidates.append("ELDER_RAY")
        if (not self.slots["GLOBAL_CVD"].in_position or self.slots["GLOBAL_CVD"].scale_stage == 1) and sig_cvd:
            candidates.append("GLOBAL_CVD")
        if (not self.slots["PROP_VWAS"].in_position or self.slots["PROP_VWAS"].scale_stage == 1) and sig_vwas:
            candidates.append("PROP_VWAS")
        if (not self.slots["ULTRA_VOL"].in_position or self.slots["ULTRA_VOL"].scale_stage == 1) and sig_vol:
            candidates.append("ULTRA_VOL")
        if (not self.slots["CYCLE_DPO"].in_position or self.slots["CYCLE_DPO"].scale_stage == 1) and sig_dpo:
            candidates.append("CYCLE_DPO")
        if (not self.slots["MOM_PPO"].in_position or self.slots["MOM_PPO"].scale_stage == 1) and sig_ppo:
            candidates.append("MOM_PPO")
        if (not self.slots["TREND_KST"].in_position or self.slots["TREND_KST"].scale_stage == 1) and sig_kst:
            candidates.append("TREND_KST")
        if (not self.slots["MFI_FLOW"].in_position or self.slots["MFI_FLOW"].scale_stage == 1) and sig_mfi:
            candidates.append("MFI_FLOW")
        if (not self.slots["VORTEX_FLUSH"].in_position or self.slots["VORTEX_FLUSH"].scale_stage == 1) and sig_vortex:
            candidates.append("VORTEX_FLUSH")

        # 2. STAGGERED SINGLE-INVESTOR ENTRY DISPATCH:
        # Instead of firing all triggering signals simultaneously into the order book,
        # pick ONLY the single highest-priority / highest-weight signal to enter this cycle.
        # Other signals wait for subsequent cycles or price levels. This guarantees zero execution collision.
        
        # Responsive 10-Second Pacing Window:
        # Ensures orders settle on Gate.io (typically ~1.5s) without missing quick 1m/5m impulse moves.
        now = time.time()
        last_any_entry = max([s.entry_time for s in self.slots.values() if s.in_position] or [0.0])
        entry_cooldown_active = (now - last_any_entry) < 10.0

        new_candidates = [k for k in candidates if not self.slots[k].in_position]
        if new_candidates and not entry_cooldown_active:
            # Sort by weight (highest priority first: APEX_CONF: 70, ELDER_RAY: 60, etc.)
            new_candidates.sort(key=lambda k: self.slots[k].weight, reverse=True)
            chosen_slot = new_candidates[0]
            
            # Slot Dedicated Equity Share:
            # Each investor is assigned its own dedicated portion of the total equity (e.g. 10% to 15%)
            # to guarantee that other concurrent signals always have their reserved capital available!
            slot_config = self.slots[chosen_slot]
            # Max 20% equity per investor slot allows up to 5 concurrent investors to trade simultaneously
            investor_equity_share = round(min(0.20, max(0.10, slot_config.risk_pct * 3.0)), 2)
            
            dash_logger.info(f"🎯 [STAGGERED DISPATCH] {len(new_candidates)} signals in Strike Zone. Selected highest-tier: [{chosen_slot}] (Weight: {slot_config.weight}, Dedicated Share: {investor_equity_share*100:.0f}%).")
            await self.allocate_and_enter(chosen_slot, current_price, anchor_high, assigned_budget_pct=investor_equity_share)
        elif new_candidates and entry_cooldown_active:
            dash_logger.info(f"⏳ [ENTRY PACING] {len(new_candidates)} signals ready ({', '.join(new_candidates[:3])}), pacing entry (10s window: {10.0 - (now - last_any_entry):.1f}s left).")

    async def scale_in_slot(self, slot_key: str, current_price: float, lookback_high: float):
        """Stage 2 Scale-In: Expands 1x probe position to full dedicated slot leverage (3x, 4x, or 5x)."""
        slot = self.slots[slot_key]
        if not slot.in_position or slot.scale_stage != 1:
            return
        if slot.proximity_pct < 50.0 or slot.proximity_pct > 90.0:
            return

        now = time.time()
        # Investor Dedicated Scale-In: Clamped strictly to investor share
        assigned_budget_pct = round(min(0.20, max(0.10, slot.risk_pct * 3.0)), 2)
        allocated_margin = self.account_equity * assigned_budget_pct
        
        # Calculate full position size at dedicated slot leverage
        max_safe_notional = allocated_margin * slot.max_lev * 0.90
        risk_dollars = allocated_margin * slot.risk_pct
        risk_based_qty = risk_dollars / (slot.sl_dist + 1e-9)
        max_notional_qty = max_safe_notional / current_price
        full_target_qty = round(min(risk_based_qty, max_notional_qty), 2)
        
        additional_qty = round(full_target_qty - slot.size, 2)
        if additional_qty <= 0:
            slot.scale_stage = 2
            return

        add_notional = round(additional_qty * current_price, 2)
        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🚀 [STAGE 2 SCALE-IN] >>> {slot_key} ({slot.name}) <<<")
        dash_logger.info(f"   Confirmed Momentum: Proximity +{slot.proximity_pct:.0f}% reached >= 50%!")
        dash_logger.info(f"   Adding +{additional_qty} SOL (${add_notional:,.2f}) -> Total {full_target_qty} SOL ({slot.max_lev}x Dedicated Leverage)")
        dash_logger.info("**************************************************************************\n")

        if not self.dry_run:
            try:
                await self.exchange.create_order(self.market, "market", "sell", additional_qty, params={"reduceOnly": False})
                dash_logger.info(f"📝 [{slot_key}] Stage 2 Market Scale-In Executed on Gate.io!")
            except Exception as e:
                logger.error(f"Stage 2 scale-in failed: {e}")
                return

        # Weighted average entry price
        slot.entry_price = round(((slot.entry_price * slot.size) + (current_price * additional_qty)) / full_target_qty, 2)
        slot.size = full_target_qty
        slot.scale_stage = 2
        # Adjust TP targets based on new weighted entry
        slot.tp1_price = round(slot.entry_price - (slot.tp1_r * slot.sl_dist), 2)
        slot.tp2_price = round(slot.entry_price - (slot.tp2_r * slot.sl_dist), 2)
        
        # Re-arm exchange-side Master Stop Loss with updated total merged position size
        await self.rearm_exchange_master_stop_loss()

    async def allocate_and_enter(self, slot_key: str, current_price: float, lookback_high: float, assigned_budget_pct: float = None):
        slot = self.slots[slot_key]
        now = time.time()
        
        # 🛡️ STRICT SINGLE-SIGNAL RE-TRIGGER INTERLOCK:
        # 1. Never re-trigger if slot is ALREADY ACTIVE (prevents double entry on same signal)
        if slot.in_position:
            return

        # 2. Strict exhaustion gate: block entries if signal is over-extended (> +90%)
        if slot.proximity_pct > 90.0:
            dash_logger.info(f"🛑 [{slot_key}] Entry Blocked: Signal exhausted (+{slot.proximity_pct:.0f}% > 90% limit). Waiting for fresh cycle.")
            return
            
        # 2. Strict 15-minute post-exit cooldown before this specific signal can fire again
        if now - slot.last_exit_time < 900:  # 15m post-exit safety lockout
            return

        active_slots = [s for s in self.slots.values() if s.in_position]
        
        # STRICT INVESTOR BUDGET PARTITIONING:
        # Each investor gets strictly its own dedicated share (default 15% of equity).
        # It is strictly prohibited from consuming 100% of capital, leaving cash for all other 9 investors!
        if assigned_budget_pct is None:
            assigned_budget_pct = round(min(0.20, max(0.10, slot.risk_pct * 3.0)), 2)
            dash_logger.info(f"⚡ [INVESTOR ALLOCATION] Signal {slot_key} assigned dedicated {assigned_budget_pct*100:.0f}% share of equity.")
        else:
            dash_logger.info(f"⚡ [INVESTOR ALLOCATION] Signal {slot_key} assigned dedicated {assigned_budget_pct*100:.1f}% share of equity.")

        # Dynamic Stop Loss Anchor: Minimum 1.2x 1H ATR ($0.60+) breathing room to prevent instant fill slippage stop outs
        min_breathing_room = max(0.60, 1.2 * self.macro_atr_1h)
        raw_sl_dist = max(min_breathing_room, lookback_high - current_price + (0.25 * self.macro_atr_1h))
        safe_sl_dist = round(min(raw_sl_dist, 3.0 * self.macro_atr_1h), 2)
        sl_price = round(current_price + safe_sl_dist, 2)
        sl_dist = safe_sl_dist

        # 2-STAGE SCALE-IN ARCHITECTURE:
        # If proximity is 0% to 50%: Enter with 1x PROBE size (unleveraged safe scout).
        # If proximity is >= 50%: Enter immediately with full dedicated leverage (3x, 4x, 5x).
        if slot.proximity_pct < 50.0:
            effective_lev = 1
            stage_num = 1
            stage_name = "Stage 1 (1x Probe)"
        else:
            effective_lev = slot.max_lev
            stage_num = 2
            stage_name = f"Stage 2 ({slot.max_lev}x Full Conviction)"

        # EXACT NOTIONAL & RISK SIZING (5x Isolated Math):
        # 1. Allocated margin from portfolio equity
        allocated_margin = self.account_equity * assigned_budget_pct
        # 2. Maximum safe notional at effective leverage (clamped to 90% to guarantee isolated margin buffer)
        max_safe_notional = allocated_margin * effective_lev * 0.90
        # 3. Dollar risk at Stop Loss (e.g. slot.risk_pct on allocated margin)
        risk_dollars = allocated_margin * slot.risk_pct
        # 4. Quantity derived strictly from Stop Loss distance: Size = Risk$ / SL_Dist$
        risk_based_qty = risk_dollars / sl_dist
        # 5. Cap quantity to isolated leverage notional ceiling:
        max_notional_qty = max_safe_notional / current_price
        target_qty = round(min(risk_based_qty, max_notional_qty), 2)
        
        target_notional = round(target_qty * current_price, 2)
        margin_required = round(target_notional / effective_lev, 2)
        
        if target_qty <= 0:
            return

        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🚨 [SLOT ENTRY TRIGGERED: {stage_name}] >>> {slot_key} ({slot.name}) <<<")
        dash_logger.info(f"   Size: {target_qty} SOL (${target_notional:,.2f} Notional | ${margin_required:,.2f} Margin) | Entry: ${current_price:.2f} | Leverage: {effective_lev}x (Exchange: 5x Isolated)")
        dash_logger.info(f"   Budget Share: {assigned_budget_pct*100:.0f}% (${allocated_margin:,.2f}) | SL: ${sl_price:.2f} (-${sl_dist:.2f})")
        dash_logger.info(f"   Targets: TP1 (+{slot.tp1_r}R) | TP2 (+{slot.tp2_r}R) | BE Trigger (+{slot.be_r}R)")
        dash_logger.info("**************************************************************************\n")

        entry_order_id = f"paper-{int(now)}"
        if not self.dry_run:
            try:
                order_res = await self.exchange.create_order(self.market, "market", "sell", target_qty, params={"reduceOnly": False})
                entry_order_id = str(order_res.get("id", ""))
                dash_logger.info(f"📝 [{slot_key}] Gate.io Market Order Executed! Position Order ID: {entry_order_id}")
            except Exception as e:
                logger.error(f"Live entry failed: {e}")
                return

        slot.in_position = True
        slot.scale_stage = stage_num
        slot.entry_price = current_price
        slot.sl_price = sl_price
        slot.sl_dist = sl_dist
        slot.tp1_price = round(current_price - (slot.tp1_r * sl_dist), 2)
        slot.tp2_price = round(current_price - (slot.tp2_r * sl_dist), 2)
        slot.order_id = entry_order_id
        slot.size = target_qty
        slot.entry_time = now
        slot.tp1_hit = False
        slot.be_active = False
        await self.rearm_exchange_master_stop_loss()

    async def run(self):
        await self.init()
        dash_logger.info("Starting live WebSocket ticker connection...")

        last_macro_time = time.time()
        last_mtf_time = time.time()

        while True:
            try:
                now = time.time()
                # 1. Real-time Ticker via WebSocket
                ticker = await self.exchange.watch_ticker(self.market)
                self.current_price = float(ticker["last"])

                # 2. Instant tick evaluation for all active slot exits & ratchets
                await self.manage_slot_exits(self.current_price)

                # 2b. ID-based exchange order tracking reconciliation (every 10s)
                if now - getattr(self, '_last_reconcile_time', 0.0) >= 10.0:
                    self._last_reconcile_time = now
                    asyncio.create_task(self.reconcile_active_order_status())

                # 3. Live Dashboard display on terminal
                await self.render_terminal_dashboard()

                # 4. Multi-Timeframe bar checks (every 5 seconds)
                if now - last_mtf_time >= 5.0:
                    last_mtf_time = now
                    d1m = await self.exchange.fetch_ohlcv(self.market, "1m", limit=75)
                    d5m = await self.exchange.fetch_ohlcv(self.market, "5m", limit=55)
                    d15m = await self.exchange.fetch_ohlcv(self.market, "15m", limit=45)

                    df_1m = pd.DataFrame(d1m, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    df_5m = pd.DataFrame(d5m, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    df_15m = pd.DataFrame(d15m, columns=["timestamp", "open", "high", "low", "close", "volume"])

                    await self.evaluate_and_route_signals(df_1m, df_5m, df_15m)

                # 5. Background Macro Gate & Balance Update (every 300s)
                if now - last_macro_time >= 300.0:
                    last_macro_time = now
                    asyncio.create_task(self.update_macro_gates())
                    asyncio.create_task(self.update_account_balance())

            except Exception as e:
                logger.error(f"[STREAM ERROR] {type(e).__name__}: {e}")
                await asyncio.sleep(2)


if __name__ == "__main__":
    engine = V14MultiSlotPortfolioEngine()
    try:
        asyncio.run(engine.run())
    except KeyboardInterrupt:
        dash_logger.info("Engine stopped by user.")
