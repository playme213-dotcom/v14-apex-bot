"""
V14 APEX MULTI-SLOT PORTFOLIO ENGINE (REAL-TIME CONCURRENT PRODUCTION)
================================================================================
RELEASE: v14.5.1 (STRICT 4-4 FULL LEVERAGE & RELAXED 1x PROBE SCALE-IN ARCHITECTURE)
================================================================================
Architecture Principles:
1. FIXED SOVEREIGN PHYSICAL SLOTS (1 to 10):
   - Slots hold the money and leverage — NOT the strategies!
   - Tier 1 (Slots 1 to 3):  5.0x Dedicated Leverage | 5.0% Fixed Margin Budget Share
   - Tier 2 (Slots 4 to 6):  4.0x Dedicated Leverage | 4.0% Fixed Margin Budget Share
   - Tier 3 (Slots 7 to 10): 3.0x Dedicated Leverage | 3.5% Fixed Margin Budget Share
   - Total Portfolio Risk Ceiling: Strictly capped at 10 active concurrent trades (25-38% total margin).

2. PLUGGABLE HIGH-WIN-RATE STRATEGY POOL (22 Elite Audited Strategies):
   - Tier 1 Pool (8 Snipers | 5x): CVD_ACCEL_SNIPER (94%), TAKER_DELTA_BURST (94%), MFI_STOCH (86%),
                                   FT_SNIPER (75%), CMO_SNIPER (72%), FT_STOCH (65%), HILBERT_CREST (64%),
                                   OBI_ROUND_25 (60%)
   - Tier 2 Pool (8 Swings | 4x):  HYBRID_CMO_RIBBON (68%), HYBRID_WAV_RIBBON (67%), CARTER_SQZ (58%),
                                   ELDER_RAY (58%), MOM_PPO (63%), GLOBAL_CVD (53%), OBI_ROUND_1 (52%),
                                   FRACTAL_WAV (51%)
   - Tier 3 Pool (6 Runners | 3x): CYCLE_DPO (65%), CMO_VOLBAND (66%), WAVELET_OSC (64%),
                                   TREND_KST (58%), PROP_VWAS (54%), APEX_CONF (50%)

3. FIRST-COME FIRST-SERVED (FCFS) LEASING WITH WAITING LIST & STRIKE EXPIRY:
   - When a strategy fires a valid strike signal, it leases an available physical slot matching its tier.
   - If that tier or all 10 slots are occupied, the signal enters the Waiting List Queue.
   - When a slot frees up, the queue verifies: is the signal STILL in the fresh strike zone (0% to 90%)?
     If past (< 0%) or exhausted (> 90%), it is cancelled and denied.
   - 10th Slot 95% Remaining Margin Sweep: When 9 slots are active, slot 10 safely sweeps 95% free margin.
   - Dual-Trigger Fast Runner Scale-In: 1x Probe scales immediately into Full Leverage if momentum confirmed
     or if price violently spikes into profit (>= +0.40R).
"""

import os
import sys
import json
import time
import shutil
import asyncio
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field
import numpy as np
import pandas as pd
import ccxt.pro as ccxtpro
import ccxt
import socket
try:
    import termios
    import tty
except ImportError:
    termios = None
    tty = None
try:
    from dotenv import load_dotenv
    # load_dotenv()
except ImportError:
    pass

ENGINE_VERSION = "v14.8.1-beta"
STATS_FILE = os.getenv("STATS_FILE", "/root/v14-bot-beta/bot_statistics.json")

# Load config
# load_dotenv()
API_KEY = os.getenv("GATE_API_KEY", os.getenv("GATE_KEY", ""))
API_SECRET = os.getenv("GATE_API_SECRET", os.getenv("GATE_SECRET", ""))
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"
MARKET = os.getenv("MARKET", "SOL/USDT:USDT")
SETTLE = os.getenv("SETTLE", "usdt")
BASE_LEVERAGE = 5.0
MAX_PORTFOLIO_RISK_PCT = 0.95  # 95.0% Portfolio Margin Ceiling (5.0% Free Margin Cushion on Gate.io)

# ----------------------------------------------------------------------
# v14.8.0 SAFETY LAYER (every value can be overridden with an env var)
# ----------------------------------------------------------------------
# "Stop risk" = USD lost if a stop loss is hit (size x distance to SL). Not margin.
MAX_TRADE_RISK_PCT = float(os.getenv("MAX_TRADE_RISK_PCT", "1.5")) / 100.0        # per trade, % of equity
MAX_COMBINED_RISK_PCT = float(os.getenv("MAX_COMBINED_RISK_PCT", "5.0")) / 100.0  # all open SLs hit together
MAX_STOPS_PER_CLUSTER = int(os.getenv("MAX_STOPS_PER_CLUSTER", "3"))              # max slots with SLs bunched together
STOP_CLUSTER_ATR_FRAC = float(os.getenv("STOP_CLUSTER_ATR_FRAC", "0.25"))         # "bunched" = within 0.25 x 1H ATR
EXCHANGE_STOP_BUFFER = float(os.getenv("EXCHANGE_STOP_BUFFER", "0.05"))           # exchange SL sits $0.05 past software SL
POSITION_RECONCILE_SECS = 15.0
LOSS_STREAK_PAUSE_N = int(os.getenv("LOSS_STREAK_PAUSE_N", "3"))                  # pause strategy after N straight losses
LOSS_STREAK_PAUSE_HOURS = float(os.getenv("LOSS_STREAK_PAUSE_HOURS", "24"))
DAILY_LOSS_LIMIT_PCT = float(os.getenv("DAILY_LOSS_LIMIT_PCT", "4.0")) / 100.0    # halt new entries for the UTC day
CONFIRM_WINDOW_SECS = 3.0                                                         # keyboard: press twice to confirm
# Strategy pool configuration: rolled back to original (all 22 strategies active & unreduced)
DEFAULT_DISABLED_STRATS = ""
DEFAULT_REDUCED_STRATS = ""

DISABLED_STRATEGIES = set(filter(None, os.getenv("DISABLED_STRATEGIES", DEFAULT_DISABLED_STRATS).split(",")))
REDUCED_STRATEGIES = set(filter(None, os.getenv("REDUCED_STRATEGIES", DEFAULT_REDUCED_STRATS).split(",")))
# Manual exits are the user's decision, so they never count toward a strategy's losing streak.
MANUAL_EXIT_PREFIXES = ("SHORTCUT", "MANUAL")
# BETA: bullish longs (always 1x, never scale-in, never concurrent with shorts)
LONG_ENABLED = os.getenv("LONG_ENABLED", "true").lower() == "true"
LONG_STRAT_KEY = "BULL_LONG"

# Colors for Dashboard
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_RED = "\033[31m"
C_GREEN = "\033[32m"
C_YELLOW = "\033[33m"
C_BLUE = "\033[34m"
C_MAGENTA = "\033[35m"
C_CYAN = "\033[36m"
C_WHITE = "\033[37m"
C_GRAY = "\033[90m"

LOG_DIR = os.getenv("LOG_DIR", "/root/v14-bot-beta/logs")
os.makedirs(LOG_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
    handlers=[
        logging.FileHandler(f"{LOG_DIR}/portfolio_engine.log"),
    ],
)
logger = logging.getLogger("v14_engine")

dash_logger = logging.getLogger("v14_dashboard")
dash_logger.setLevel(logging.INFO)
d_handler = logging.FileHandler(f"{LOG_DIR}/terminal_dashboard.log")
d_handler.setFormatter(logging.Formatter("%(message)s"))
dash_logger.addHandler(d_handler)

s_handler = logging.StreamHandler(sys.stdout)
s_handler.setFormatter(logging.Formatter("%(message)s"))
dash_logger.addHandler(s_handler)


@dataclass
class PhysicalSlot:
    """Fixed Sovereign Physical Slot holding dedicated margin budget & leverage."""
    slot_no: int              # 1 to 10
    tier: int                 # 1 (5x), 2 (4x), 3 (3x)
    max_lev: float            # 5.0, 4.0, 3.0
    budget_pct: float         # 0.050 (5%), 0.040 (4%), 0.035 (3.5%)
    tier_label: str = ""
    
    # Live Occupancy
    occupied: bool = False
    active_strat_key: Optional[str] = None
    
    # Active Execution Ledger
    entry_price: float = 0.0
    sl_price: float = 0.0
    sl_dist: float = 0.0
    tp1_price: float = 0.0
    tp2_price: float = 0.0
    size: float = 0.0
    entry_time: float = 0.0
    tp1_hit: bool = False
    be_active: bool = False
    vol_locked: bool = False
    scale_stage: int = 0       # 1: 1x Probe, 2: Full Leverage
    order_id: Optional[str] = None
    stop_order_id: Optional[str] = None
    tp2_order_id: Optional[str] = None
    stop_armed_price: float = 0.0   # trigger price of this slot's own exchange stop order
    stop_armed_size: float = 0.0
    side: str = "short"             # BETA: "short" or "long"

    @property
    def d(self) -> float:
        """+1 for short, -1 for long. Profit = (entry - price) * size * d."""
        return -1.0 if self.side == "long" else 1.0

    @property
    def close_side(self) -> str:
        return "sell" if self.side == "long" else "buy"

    def __post_init__(self):
        self.tier_label = f"T{self.tier} ({self.max_lev:.0f}x)"

    def reset(self):
        self.occupied = False
        self.active_strat_key = None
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
        self.scale_stage = 0
        self.order_id = None
        self.stop_order_id = None
        self.tp2_order_id = None
        self.stop_armed_price = 0.0
        self.stop_armed_size = 0.0
        self.side = "short"


@dataclass
class StrategyProfile:
    """Strategy Definition evaluated in background, leasing physical slots on strike."""
    key: str
    name: str
    tier: int                  # Preferred Tier (1=5x, 2=4x, 3=3x)
    weight: int                # Higher weight gets precedence in FCFS dispatch
    tp1_r: float
    tp2_r: float
    be_r: float
    win_rate: float            # 1-Year Historical Benchmark Win Rate (%)
    max_dd: float              # 1-Year Benchmark Max DD (%)
    domain: str = ""           # Strategy mathematical domain
    
    # Runtime Proximity & Signal Tracking
    proximity_pct: float = 0.0
    proximity_desc: str = "Calibrating"
    last_exit_time: float = 0.0
    current_slot_no: Optional[int] = None
    
    # Persistent Live Session Performance
    live_closed_trades: int = 0
    live_win_trades: int = 0
    live_realized_pnl: float = 0.0

    # Safety layer
    consec_losses: int = 0          # automated exits only (manual closes are ignored)
    paused_until: float = 0.0       # epoch seconds; strategy cannot enter before this
    enabled: bool = True            # False = disabled by walk-forward audit
    reduced: bool = False           # True = 1x probe only, never scales in

    @property
    def is_paused(self) -> bool:
        return time.time() < self.paused_until

    @property
    def live_win_rate(self) -> float:
        if self.live_closed_trades > 0:
            return (self.live_win_trades / self.live_closed_trades) * 100.0
        return 0.0

    @property
    def in_position(self) -> bool:
        return self.current_slot_no is not None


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

        # ----------------------------------------------------------------------
        # 1. 10 FIXED SOVEREIGN PHYSICAL EXECUTION SLOTS (Holds Budget & Leverage)
        # ----------------------------------------------------------------------
        # 95.0% Target Margin Utilization (Max 5.0% Free Margin Cushion on Gate.io)
        # Tier 1 (3 slots @ 15.5% budget | 5x = 46.5% margin)
        # Tier 2 (3 slots @ 12.0% budget | 4x = 28.8% margin)
        # Tier 3 (4 slots @ 8.2% budget  | 3x = 19.68% margin)
        # Total Full Dedicated Leverage Margin: 46.5% + 28.8% + 19.68% = 94.98% (~95.0% Max Risk, 5.0% Cushion)
        self.slots: Dict[int, PhysicalSlot] = {
            # TIER 1 (5x Isolated | 15.5% Margin Budget): Slots 1, 2, 3
            1: PhysicalSlot(slot_no=1, tier=1, max_lev=5.0, budget_pct=0.155),
            2: PhysicalSlot(slot_no=2, tier=1, max_lev=5.0, budget_pct=0.155),
            3: PhysicalSlot(slot_no=3, tier=1, max_lev=5.0, budget_pct=0.155),
            # TIER 2 (4x Isolated | 12.0% Margin Budget): Slots 4, 5, 6
            4: PhysicalSlot(slot_no=4, tier=2, max_lev=4.0, budget_pct=0.120),
            5: PhysicalSlot(slot_no=5, tier=2, max_lev=4.0, budget_pct=0.120),
            6: PhysicalSlot(slot_no=6, tier=2, max_lev=4.0, budget_pct=0.120),
            # TIER 3 (3x Isolated | 8.2% Margin Budget): Slots 7, 8, 9, 10
            7: PhysicalSlot(slot_no=7, tier=3, max_lev=3.0, budget_pct=0.082),
            8: PhysicalSlot(slot_no=8, tier=3, max_lev=3.0, budget_pct=0.082),
            9: PhysicalSlot(slot_no=9, tier=3, max_lev=3.0, budget_pct=0.082),
            10: PhysicalSlot(slot_no=10, tier=3, max_lev=3.0, budget_pct=0.082),
        }

        # ----------------------------------------------------------------------
        # 2. 22 ELITE AUDITED STRATEGY POOL (Pluggable Signals Leasing Slots)
        # ----------------------------------------------------------------------
        self.strategy_pool: Dict[str, StrategyProfile] = {
            # === TIER 1 (5x ISOLATED | 5.0% BUDGET) - Ultra-Purity Snipers (64%+ to 94% WR, DD < 8%) ===
            "CVD_ACCEL_SNIPER": StrategyProfile("CVD_ACCEL_SNIPER", "CVD Acceleration Sniper", tier=1, weight=95, tp1_r=1.5, tp2_r=2.8, be_r=0.8, win_rate=94.1, max_dd=0.4, domain="2nd Deriv CVD Accel (PF 30.74, DD -0.4%)"),
            "TAKER_DELTA_BURST": StrategyProfile("TAKER_DELTA_BURST", "Taker Delta Impulsion", tier=1, weight=92, tp1_r=1.5, tp2_r=2.8, be_r=0.8, win_rate=94.1, max_dd=0.4, domain="Seller Taker Impulsion (PF 29.81, DD -0.4%)"),
            "MFI_STOCH": StrategyProfile("MFI_STOCH", "Dual MFI + Stoch Sniper", tier=1, weight=90, tp1_r=1.5, tp2_r=2.8, be_r=0.8, win_rate=85.7, max_dd=0.1, domain="Dual Overbought Exhaustion (PF 245.5, DD -0.11%)"),
            "FT_SNIPER": StrategyProfile("FT_SNIPER", "Fisher Gaussian Sniper", tier=1, weight=88, tp1_r=1.5, tp2_r=2.5, be_r=0.8, win_rate=75.0, max_dd=6.9, domain="Gaussian Dist (+162% PnL, DD -6.9% at 1x)"),
            "CMO_SNIPER": StrategyProfile("CMO_SNIPER", "CMO 50 Prop Sniper", tier=1, weight=85, tp1_r=1.5, tp2_r=2.5, be_r=0.8, win_rate=72.0, max_dd=6.9, domain="Velocity Exhaust (+126% PnL, DD -6.9% at 1x)"),
            "FT_STOCH": StrategyProfile("FT_STOCH", "Fisher StochRSI Confluence", tier=1, weight=83, tp1_r=1.5, tp2_r=2.5, be_r=0.8, win_rate=64.5, max_dd=7.1, domain="Gaussian StochRSI Confluence (PF 1.31)"),
            "HILBERT_CREST": StrategyProfile("HILBERT_CREST", "Hilbert Cycle Turnaround", tier=1, weight=82, tp1_r=1.8, tp2_r=3.2, be_r=0.9, win_rate=63.6, max_dd=7.9, domain="DSP Phase Crest (PF 2.42, DD -7.9%)"),
            "OBI_ROUND_25": StrategyProfile("OBI_ROUND_25", "OBI .50 Major Reject", tier=1, weight=78, tp1_r=1.8, tp2_r=3.0, be_r=0.9, win_rate=60.4, max_dd=12.2, domain="Microstructure .50 Sweep (PF 2.05)"),

            # === TIER 2 (4x ISOLATED | 4.0% BUDGET) - Microstructure Delta & Trend Breakouts (51% to 68% WR) ===
            "HYBRID_CMO_RIBBON": StrategyProfile("HYBRID_CMO_RIBBON", "Hybrid CMO + Ribbon", tier=2, weight=75, tp1_r=2.0, tp2_r=3.5, be_r=1.0, win_rate=67.6, max_dd=15.5, domain="Velocity Trend Waterfall (+97% PnL)"),
            "HYBRID_WAV_RIBBON": StrategyProfile("HYBRID_WAV_RIBBON", "Hybrid Wavelet + Trend", tier=2, weight=72, tp1_r=2.0, tp2_r=3.5, be_r=1.0, win_rate=66.7, max_dd=16.2, domain="Wavelet Trend Confluence (+205% PnL)"),
            "ELDER_RAY": StrategyProfile("ELDER_RAY", "Elder Ray Bear Thrust", tier=2, weight=68, tp1_r=2.0, tp2_r=3.8, be_r=1.0, win_rate=58.2, max_dd=18.4, domain="Bear Power Slope (+75% PnL, DD -18.4%)"),
            "GLOBAL_CVD": StrategyProfile("GLOBAL_CVD", "Global Calmar CVD Delta", tier=2, weight=65, tp1_r=2.0, tp2_r=4.0, be_r=1.0, win_rate=52.8, max_dd=22.3, domain="30m CVD Divergence (+174% PnL, Calmar 7.8)"),
            "CARTER_SQZ": StrategyProfile("CARTER_SQZ", "Carter Squeeze Breakout", tier=2, weight=64, tp1_r=1.8, tp2_r=3.2, be_r=0.9, win_rate=58.0, max_dd=14.2, domain="Keltner BB Squeeze Release (PF 1.72)"),
            "MOM_PPO": StrategyProfile("MOM_PPO", "Momentum PPO Pulse", tier=2, weight=63, tp1_r=1.8, tp2_r=3.2, be_r=0.9, win_rate=63.2, max_dd=15.8, domain="PPO 12/26 Bearish Cross (+145% PnL)"),
            "OBI_ROUND_1": StrategyProfile("OBI_ROUND_1", "OBI .00 Round Reject", tier=2, weight=62, tp1_r=1.8, tp2_r=3.0, be_r=0.9, win_rate=51.8, max_dd=10.8, domain="Psychological .00 Sweep (DD -10.8%)"),
            "FRACTAL_WAV": StrategyProfile("FRACTAL_WAV", "Fractal Wavelet Confluence", tier=2, weight=60, tp1_r=1.8, tp2_r=3.2, be_r=0.9, win_rate=51.1, max_dd=13.1, domain="Fractal Band Reversal (PF 1.68, DD -13.1%)"),

            # === TIER 3 (3x ISOLATED | 3.5% BUDGET) - High-Yield Compounding Titans & Fair-Value Anchors ===
            "CYCLE_DPO": StrategyProfile("CYCLE_DPO", "Cycle DPO Crest Runner", tier=3, weight=58, tp1_r=1.9, tp2_r=3.8, be_r=0.9, win_rate=65.4, max_dd=25.7, domain="Cyclic Displace (+138% to +655% PnL Champion)"),
            "CMO_VOLBAND": StrategyProfile("CMO_VOLBAND", "CMO Dynamic Vol Band", tier=3, weight=56, tp1_r=1.8, tp2_r=3.0, be_r=0.9, win_rate=65.8, max_dd=12.0, domain="Vol Envelope (+75% to +300% PnL, Calmar 10.7)"),
            "WAVELET_OSC": StrategyProfile("WAVELET_OSC", "Wavelet Multi-Scale", tier=3, weight=54, tp1_r=1.8, tp2_r=3.2, be_r=0.9, win_rate=64.3, max_dd=16.6, domain="Multi-Spectral Fusion (+79% to +310% PnL)"),
            "TREND_KST": StrategyProfile("TREND_KST", "Trend KST Multi-ROC", tier=3, weight=52, tp1_r=1.8, tp2_r=3.5, be_r=0.9, win_rate=58.5, max_dd=18.5, domain="Know Sure Thing 4-ROC Runner (+120% PnL)"),
            "APEX_CONF": StrategyProfile("APEX_CONF", "Apex Power Confluence", tier=3, weight=50, tp1_r=2.2, tp2_r=11.0, be_r=1.2, win_rate=50.0, max_dd=23.5, domain="4H AVWAP + Volume Confluence (+127% PnL)"),
            "PROP_VWAS": StrategyProfile("PROP_VWAS", "Prop Shield VWAS Session", tier=3, weight=48, tp1_r=2.0, tp2_r=4.0, be_r=1.0, win_rate=54.2, max_dd=21.0, domain="VWAS Spread Compression + OBV Flow"),
            # === BETA Long (always 1x) ===
            "BULL_LONG": StrategyProfile("BULL_LONG", "Bull Funnel Long (BETA)", tier=3, weight=40, tp1_r=1.5, tp2_r=2.5, be_r=0.8, win_rate=0.0, max_dd=0.0, domain="BETA mirrored bullish funnel, 1x only")
        }
        self.waiting_queue: List[Dict[str, Any]] = []  # Waiting queue when slots of a tier are full

        self.current_price = 0.0
        self.account_equity = 10000.0
        self.free_margin = 10000.0
        self.macro_pass = False
        self.macro_atr_1h = 0.50
        self.macro_hold_reasons = []
        
        # Multi-Timeframe & 6-Stage Institutional Backtest Funnel State
        self.rolling_vwap_24h = 0.0
        self.last_htf_update_time = 0.0
        self.cached_df_1d = None
        self.cached_df_4h = None
        self.cached_df_1h = None
        self.cached_df_5m_24h = None
        self.d1_valid = True
        self.h4_valid = True
        self.h1_valid = True
        self.funnel_candle_ok = False
        self.funnel_sweep_ok = False
        self.funnel_volume_ok = False
        self.funnel_m15_ok = False
        self.funnel_pass_strict = False
        self.funnel_pass_relaxed = False
        self.total_realized_pnl = 0.0
        self.total_closed_trades = 0
        self.total_win_trades = 0
        self.last_dash_time = 0.0
        self.engine_version = ENGINE_VERSION
        self.stats_file = STATS_FILE
        self.master_stop_order_id = None
        self.master_stop_price = 0.0
        
        # Manual Shortcut & IPC Control Setup
        self.sock_path = "/tmp/v14_beta_engine.sock"
        self.cmd_server = None
        self.orig_term_attr = None
        
        # v14.8.0 Safety Tracking
        self.daily_pnl_date = time.strftime("%Y-%m-%d", time.gmtime())
        self.daily_realized_pnl = 0.0
        self.last_reconcile_time = 0.0
        self.last_confirm_action = None
        self.last_confirm_time = 0.0

        for strat_k, strat_obj in self.strategy_pool.items():
            if strat_k in DISABLED_STRATEGIES:
                strat_obj.enabled = False
            if strat_k in REDUCED_STRATEGIES:
                strat_obj.reduced = True
        # BETA: long is ALWAYS 1x — reduced flag forces stage 1 and blocks scale-in
        self.strategy_pool[LONG_STRAT_KEY].reduced = True
        self.strategy_pool[LONG_STRAT_KEY].enabled = LONG_ENABLED
        self.macro_bull_pass = False
        self.macro_bull_reasons = []
        self.funnel_long_score = 0

        try:
            self.file_path = os.path.abspath(__file__)
            mtime = os.path.getmtime(self.file_path)
            self.file_date_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
            self.file_basename = os.path.basename(self.file_path)
        except Exception:
            self.file_date_str = "Unknown"
            self.file_basename = "v14_engine.py"
        
        self.load_statistics()

    def load_statistics(self):
        """Loads cumulative bot and per-strategy statistics from persistent storage."""
        self._saved_active_slots = {}
        if not os.path.exists(self.stats_file):
            return
        try:
            with open(self.stats_file, "r") as f:
                data = json.load(f)
            self.total_realized_pnl = float(data.get("total_realized_pnl", 0.0))
            self.total_closed_trades = int(data.get("total_closed_trades", 0))
            self.total_win_trades = int(data.get("total_win_trades", 0))
            self.daily_pnl_date = str(data.get("daily_pnl_date", time.strftime("%Y-%m-%d", time.gmtime())))
            self.daily_realized_pnl = float(data.get("daily_realized_pnl", 0.0))
            if self.daily_pnl_date != time.strftime("%Y-%m-%d", time.gmtime()):
                self.daily_pnl_date = time.strftime("%Y-%m-%d", time.gmtime())
                self.daily_realized_pnl = 0.0
            self._saved_active_slots = data.get("active_slots", {})
            strat_stats = data.get("strategies", {})
            for key, strat in self.strategy_pool.items():
                if key in strat_stats:
                    strat.live_closed_trades = int(strat_stats[key].get("closed_trades", 0))
                    strat.live_win_trades = int(strat_stats[key].get("win_trades", 0))
                    strat.live_realized_pnl = float(strat_stats[key].get("realized_pnl", 0.0))
                    strat.consec_losses = int(strat_stats[key].get("consec_losses", 0))
                    strat.paused_until = float(strat_stats[key].get("paused_until", 0.0))
            restored_slots_count = len(self._saved_active_slots)
            dash_logger.info(f"💾 [STATE PERSISTENCE] Loaded persistent statistics: {self.total_closed_trades} trades, {self.total_win_trades} wins, ${self.total_realized_pnl:+.2f} PnL ({restored_slots_count} active slots tracked, Today PnL: ${self.daily_realized_pnl:+.2f})")
        except Exception as e:
            logger.warning(f"Could not load statistics from {self.stats_file}: {e}")

    def save_statistics(self):
        """Saves cumulative bot and per-strategy statistics to persistent storage."""
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.stats_file)), exist_ok=True)
            strat_dict = {}
            for key, strat in self.strategy_pool.items():
                strat_dict[key] = {
                    "closed_trades": strat.live_closed_trades,
                    "win_trades": strat.live_win_trades,
                    "win_rate": round(strat.live_win_rate, 2),
                    "realized_pnl": round(strat.live_realized_pnl, 2),
                    "consec_losses": strat.consec_losses,
                    "paused_until": strat.paused_until,
                    "enabled": strat.enabled,
                    "reduced": strat.reduced,
                }
            occupied_slots = [s for s in self.slots.values() if s.occupied]
            slots_data = {}
            for s in occupied_slots:
                slots_data[str(s.slot_no)] = {
                    "slot_no": s.slot_no,
                    "tier": s.tier,
                    "max_lev": s.max_lev,
                    "budget_pct": s.budget_pct,
                    "active_strat_key": s.active_strat_key,
                    "entry_price": s.entry_price,
                    "sl_price": s.sl_price,
                    "sl_dist": s.sl_dist,
                    "tp1_price": s.tp1_price,
                    "tp2_price": s.tp2_price,
                    "size": s.size,
                    "entry_time": s.entry_time,
                    "tp1_hit": s.tp1_hit,
                    "be_active": s.be_active,
                    "vol_locked": s.vol_locked,
                    "scale_stage": s.scale_stage,
                    "stop_order_id": s.stop_order_id,
                    "stop_armed_price": s.stop_armed_price,
                    "stop_armed_size": s.stop_armed_size,
                    "side": s.side,
                }
            payload = {
                "version": self.engine_version,
                "timestamp": time.time(),
                "daily_pnl_date": self.daily_pnl_date,
                "daily_realized_pnl": round(self.daily_realized_pnl, 2),
                "total_realized_pnl": round(self.total_realized_pnl, 2),
                "total_closed_trades": self.total_closed_trades,
                "total_win_trades": self.total_win_trades,
                "win_rate": round((self.total_win_trades / self.total_closed_trades * 100.0) if self.total_closed_trades > 0 else 0.0, 2),
                "active_slots_count": len(occupied_slots),
                "active_slots": slots_data,
                "strategies": strat_dict,
            }
            tmp_file = f"{self.stats_file}.tmp"
            with open(tmp_file, "w") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_file, self.stats_file)
        except Exception as e:
            logger.warning(f"Could not save statistics to {self.stats_file}: {e}")

    async def init(self):
        dash_logger.info("Initializing Gate.io Exchange Connection...")
        await self.exchange.load_markets()
        dash_logger.info("==========================================================================")
        dash_logger.info(f"🚀 V14 APEX MULTI-SLOT ENGINE ({self.engine_version}) LOADED!")
        dash_logger.info("   ARCHITECTURE: 10 Sovereign Sovereign Physical Slots (Fixed Budget & Leverage)")
        dash_logger.info(f"   POOL: {len(self.strategy_pool)} Elite Audited Strategies Leased on FCFS Strike")
        dash_logger.info("   TIER 1 (Slots 1-3):  5.0x Isolated | 13.0% Margin Budget Share (39.0% total)")
        dash_logger.info("   TIER 2 (Slots 4-6):  4.0x Isolated | 10.0% Margin Budget Share (30.0% total)")
        dash_logger.info("   TIER 3 (Slots 7-10): 3.0x Isolated |  7.0% Margin Budget Share (28.0% total)")
        dash_logger.info("==========================================================================")

        # Ensure leverage and isolated margin on broker
        if not self.dry_run:
            try:
                await self.exchange.set_leverage(int(self.base_leverage), self.market)
                dash_logger.info(f"🔧 Leverage calibrated to {self.base_leverage}x on Gate.io.")
            except Exception as e:
                logger.warning(f"Could not calibrate leverage via API: {e}")

        # Initialize Unix Socket Server for external control / tmux shortcuts
        if os.path.exists(self.sock_path):
            try:
                os.remove(self.sock_path)
            except Exception:
                pass
        try:
            self.cmd_server = await asyncio.start_unix_server(self.handle_socket_client, path=self.sock_path)
            dash_logger.info(f"🔌 [CONTROL IPC] Active on {self.sock_path}")
        except Exception as e:
            logger.warning(f"Could not bind control socket {self.sock_path}: {e}")

        await self.cleanup_all_exchange_triggers()
        await self.sync_existing_positions_on_startup()

    async def cleanup_all_exchange_triggers(self, keep_order_id: str = None):
        """Purges orphan open conditional stop-loss orders on Gate.io."""
        if self.dry_run:
            return
        try:
            open_triggers = await self.exchange.fetch_open_orders(self.market)
            for o in open_triggers:
                o_id = o.get("id")
                if keep_order_id and str(o_id) == str(keep_order_id):
                    continue
                try:
                    await self.exchange.cancel_order(o_id, self.market)
                    dash_logger.info(f"🧹 Cleaned up stale conditional order {o_id} on Gate.io.")
                except Exception:
                    pass
        except Exception as e:
            logger.warning(f"Exchange cleanup scan: {e}")

    async def sync_existing_positions_on_startup(self):
        """Scan Gate.io on startup for already-open positions and restore slot state losslessly."""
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
                dash_logger.info(f"   Position Size: {contracts:.2f} SOL | Average Entry: ${entry_price:.2f}")

                # Check if we have persistent slot data
                saved_slots = getattr(self, "_saved_active_slots", {})
                restored_size = 0.0
                if saved_slots:
                    for s_no_str, s_info in saved_slots.items():
                        s_no = int(s_no_str)
                        if s_no in self.slots:
                            slot = self.slots[s_no]
                            strat_key = s_info.get("active_strat_key")
                            if strat_key and strat_key in self.strategy_pool:
                                strat = self.strategy_pool[strat_key]
                                slot.occupied = True
                                slot.active_strat_key = strat_key
                                slot.entry_price = float(s_info.get("entry_price", entry_price))
                                slot.size = float(s_info.get("size", 0.0))
                                slot.entry_time = float(s_info.get("entry_time", time.time()))
                                slot.sl_dist = float(s_info.get("sl_dist", 0.60))
                                slot.sl_price = float(s_info.get("sl_price", round(entry_price + slot.sl_dist, 2)))
                                slot.tp1_price = float(s_info.get("tp1_price", round(entry_price - (strat.tp1_r * slot.sl_dist), 2)))
                                slot.tp2_price = float(s_info.get("tp2_price", round(entry_price - (strat.tp2_r * slot.sl_dist), 2)))
                                slot.tp1_hit = bool(s_info.get("tp1_hit", False))
                                slot.be_active = bool(s_info.get("be_active", False))
                                slot.vol_locked = bool(s_info.get("vol_locked", False))
                                slot.scale_stage = int(s_info.get("scale_stage", 2))
                                slot.side = str(s_info.get("side", "long" if side == "long" else "short"))
                                strat.current_slot_no = s_no
                                restored_size += slot.size
                                stage_label = "1x PROBE" if slot.scale_stage == 1 else f"{slot.max_lev:.0f}x FULL"
                                dash_logger.info(f"   Restored [SLOT-{s_no:02d} | T{slot.tier} {slot.max_lev:.0f}x] -> [{strat.key}] | Stage: {stage_label} | Size: {slot.size:.2f} SOL | SL: ${slot.sl_price:.2f}")

                # If no saved slots or mismatch between restored size and exchange contracts, adopt remainder
                diff = round(contracts - restored_size, 2)
                if diff > 0.01:
                    slot_target = 1 if not self.slots[1].occupied else next((i for i in range(1, 11) if not self.slots[i].occupied), 1)
                    slot = self.slots[slot_target]
                    strat = self.strategy_pool.get("FT_SNIPER", list(self.strategy_pool.values())[0])
                    slot.occupied = True
                    slot.active_strat_key = strat.key
                    slot.entry_price = entry_price
                    slot.size = diff if restored_size > 0 else contracts
                    slot.entry_time = time.time()
                    slot.sl_dist = max(0.60, round(self.macro_atr_1h * 1.5, 2))
                    if side == "long":
                        strat = self.strategy_pool[LONG_STRAT_KEY]
                        slot.active_strat_key = strat.key
                    slot.side = "long" if side == "long" else "short"
                    dd = slot.d
                    slot.sl_price = round(entry_price + dd * slot.sl_dist, 2)
                    slot.tp1_price = round(entry_price - dd * (strat.tp1_r * slot.sl_dist), 2)
                    slot.tp2_price = round(entry_price - dd * (strat.tp2_r * slot.sl_dist), 2)
                    slot.scale_stage = 1 if slot.side == "long" else 2
                    strat.current_slot_no = slot_target
                    dash_logger.info(f"   Adopted remaining position ({slot.size:.2f} SOL) into [SLOT-{slot_target:02d}] -> Strategy [{strat.key}]!")

                # Startup integrity check: has price breached SL while bot was restarting?
                try:
                    ticker = await self.exchange.fetch_ticker(self.market)
                    cur_price = float(ticker.get("last", 0.0) or ticker.get("close", 0.0) or entry_price)
                    if cur_price > 0:
                        self.current_price = cur_price
                        for s in list(self.slots.values()):
                            if s.occupied and s.sl_price > 0 and (cur_price - s.sl_price) * s.d >= 0:
                                dash_logger.info(f"🛑 [STARTUP BREACH EXIT] Restored [SLOT-{s.slot_no:02d} | {s.active_strat_key}] price ${cur_price:.2f} >= SL ${s.sl_price:.2f}. Liquidating immediately to prevent runaway loss!")
                                await self.close_slot(s, reason="STARTUP_BREACHED_SL")
                except Exception as e:
                    logger.warning(f"Startup price check error: {e}")

                # Arm individual exchange stops for surviving slots
                for s in self.slots.values():
                    if s.occupied and s.size >= 0.1:
                        await self.arm_slot_exchange_stop(s)
                dash_logger.info("**************************************************************************")
                await self.rearm_exchange_master_stop_loss()
            else:
                dash_logger.info("✅ Startup position check: 0 open contracts on Gate.io (100% Cash Margin Liquid).")
        except Exception as e:
            logger.error(f"Error checking existing positions on startup: {e}")

    async def update_account_balance(self):
        """Fetches total balance & free margin from Gate.io."""
        if self.dry_run:
            self.account_equity = 10000.0
            self.free_margin = 10000.0
            return
        try:
            balance = await self.exchange.fetch_balance({"settle": self.settle})
            usdt_bal = balance.get(self.settle.upper(), {})
            self.account_equity = float(usdt_bal.get("total", 0.0) or 10000.0)
            self.free_margin = float(usdt_bal.get("free", 0.0) or self.account_equity)
        except Exception as e:
            logger.error(f"Error updating balance: {e}")

    async def update_macro_gates(self):
        """Macro Filter: 1D, 4H, 1H Trend, 24H Rolling VWAP, ADX >= 18, and ATR volatility checks."""
        now = time.time()
        # Fetch HTF data periodically (1D & 4H every 300s, 1H & 5m every 60s)
        if (now - self.last_htf_update_time) >= 60.0 or self.cached_df_1d is None:
            try:
                # 1. 1D Daily OHLCV (every 300s)
                if self.cached_df_1d is None or (now - self.last_htf_update_time) >= 300.0:
                    ohlcv_1d = await self.exchange.fetch_ohlcv(self.market, "1d", limit=40)
                    self.cached_df_1d = pd.DataFrame(ohlcv_1d, columns=["timestamp", "open", "high", "low", "close", "volume"])
                
                # 2. 4H OHLCV (every 300s)
                if self.cached_df_4h is None or (now - self.last_htf_update_time) >= 300.0:
                    ohlcv_4h = await self.exchange.fetch_ohlcv(self.market, "4h", limit=50)
                    self.cached_df_4h = pd.DataFrame(ohlcv_4h, columns=["timestamp", "open", "high", "low", "close", "volume"])

                # 3. 1H OHLCV (every 60s)
                ohlcv_1h = await self.exchange.fetch_ohlcv(self.market, "1h", limit=50)
                self.cached_df_1h = pd.DataFrame(ohlcv_1h, columns=["timestamp", "open", "high", "low", "close", "volume"])

                # 4. 5m OHLCV for 24H Rolling VWAP (288 bars = 24h)
                ohlcv_5m_24h = await self.exchange.fetch_ohlcv(self.market, "5m", limit=288)
                self.cached_df_5m_24h = pd.DataFrame(ohlcv_5m_24h, columns=["timestamp", "open", "high", "low", "close", "volume"])

                self.last_htf_update_time = now
            except Exception as e:
                logger.error(f"Error fetching HTF OHLCV: {e}")

        if self.cached_df_1h is None or len(self.cached_df_1h) < 20:
            return

        try:
            df_1d = self.cached_df_1d
            df_4h = self.cached_df_4h
            df_1h = self.cached_df_1h
            df_5m = self.cached_df_5m_24h

            # --- 1D DAILY MACRO REGIME ---
            ema20_1d = df_1d["close"].ewm(span=20, adjust=False).mean()
            ema20_slope_1d = float(ema20_1d.iloc[-1] - ema20_1d.iloc[-2]) if len(ema20_1d) >= 2 else 0.0
            tr_1d = pd.concat([df_1d["high"] - df_1d["low"], (df_1d["high"] - df_1d["close"].shift(1)).abs(), (df_1d["low"] - df_1d["close"].shift(1)).abs()], axis=1).max(axis=1)
            atr14_1d = tr_1d.rolling(14).mean()
            atr14_ma30_1d = atr14_1d.rolling(30).mean()
            atr_breaker_ok = bool(atr14_1d.iloc[-1] <= 1.25 * atr14_ma30_1d.iloc[-1]) if len(atr14_1d) >= 30 and not pd.isna(atr14_ma30_1d.iloc[-1]) else True
            self.d1_valid = bool(df_1d["close"].iloc[-1] <= ema20_1d.iloc[-1] * 1.015 and ema20_slope_1d <= 0.05 and atr_breaker_ok)

            # --- 4H INTERMEDIATE TREND ---
            ema20_4h = df_4h["close"].ewm(span=20, adjust=False).mean()
            ema50_4h = df_4h["close"].ewm(span=50, adjust=False).mean()
            ema20_slope_4h = float(ema20_4h.iloc[-1] - ema20_4h.iloc[-2]) if len(ema20_4h) >= 2 else 0.0
            self.h4_valid = bool(ema20_4h.iloc[-1] <= ema50_4h.iloc[-1] * 1.015 and ema20_slope_4h <= 0.02)

            # --- 1H STRUCTURE & VOLATILITY ---
            ema20_1h = df_1h["close"].ewm(span=20, adjust=False).mean()
            ema50_1h = df_1h["close"].ewm(span=50, adjust=False).mean()
            self.h1_valid = bool(df_1h["close"].iloc[-1] <= ema20_1h.iloc[-1] * 1.015 and ema20_1h.iloc[-1] <= ema50_1h.iloc[-1] * 1.015)
            
            # 1H ATR
            high_1h = df_1h["high"]
            low_1h = df_1h["low"]
            close_1h = df_1h["close"]
            tr1 = high_1h - low_1h
            tr2 = (high_1h - close_1h.shift(1)).abs()
            tr3 = (low_1h - close_1h.shift(1)).abs()
            tr_1h_series = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
            atr_series = tr_1h_series.rolling(14).mean()
            self.macro_atr_1h = float(atr_series.iloc[-1]) if not pd.isna(atr_series.iloc[-1]) else 0.50

            # 1H ADX
            up_move = high_1h - high_1h.shift(1)
            down_move = low_1h.shift(1) - low_1h
            pos_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
            neg_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
            tr_smooth = tr_1h_series.rolling(14).sum()
            plus_di = 100.0 * (pd.Series(pos_dm).rolling(14).sum() / (tr_smooth + 1e-9))
            minus_di = 100.0 * (pd.Series(neg_dm).rolling(14).sum() / (tr_smooth + 1e-9))
            dx = 100.0 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-9))
            adx_val = float(dx.rolling(14).mean().iloc[-1]) if not pd.isna(dx.rolling(14).mean().iloc[-1]) else 25.0

            # 1H RSI
            delta_1h = close_1h.diff()
            gain_1h = delta_1h.where(delta_1h > 0, 0.0).rolling(14).mean()
            loss_1h = (-delta_1h.where(delta_1h < 0, 0.0)).rolling(14).mean()
            rs_1h = gain_1h / (loss_1h + 1e-9)
            rsi_val = float((100.0 - (100.0 / (1.0 + rs_1h))).iloc[-1]) if len(rs_1h) >= 14 else 50.0

            # --- 24H ROLLING VWAP CEILING ---
            if df_5m is not None and len(df_5m) >= 20:
                tp_5m = (df_5m["high"] + df_5m["low"] + df_5m["close"]) / 3.0
                vol_5m = df_5m["volume"]
                self.rolling_vwap_24h = float((tp_5m * vol_5m).sum() / (vol_5m.sum() + 1e-9))

            regime_reasons = []
            if not self.d1_valid:
                regime_reasons.append("1D Trend Bullish/Above EMA20")
            if not self.h4_valid:
                regime_reasons.append("4H Trend Bullish/EMA20>EMA50")
            if not self.h1_valid:
                regime_reasons.append("1H Close > EMA20")
            if self.rolling_vwap_24h > 0 and self.current_price > (self.rolling_vwap_24h * 1.002):
                regime_reasons.append(f"Price > 24H VWAP (${self.rolling_vwap_24h:.2f})")

            safeguard_reasons = []
            if rsi_val < 32.0:
                safeguard_reasons.append(f"1H RSI Oversold ({rsi_val:.1f} < 32) [Pullback Safeguard]")
            if adx_val < 18.0:
                safeguard_reasons.append(f"ADX Low ({adx_val:.1f} < 18)")
            if self.macro_atr_1h < 0.20:
                safeguard_reasons.append(f"ATR Compressed (${self.macro_atr_1h:.2f})")

            self.macro_regime_invalidation_reasons = regime_reasons
            self.macro_timing_safeguard_reasons = safeguard_reasons
            self.macro_hold_reasons = regime_reasons + safeguard_reasons
            self.macro_pass = len(self.macro_hold_reasons) == 0

            # --- BETA: BULLISH REGIME GATE (mirror of bearish gate) ---
            bull = []
            if not (df_1d["close"].iloc[-1] >= ema20_1d.iloc[-1] * 0.985 and ema20_slope_1d >= -0.05):
                bull.append("1D Not Bullish")
            if not (ema20_4h.iloc[-1] >= ema50_4h.iloc[-1] * 0.985 and ema20_slope_4h >= -0.02):
                bull.append("4H Not Bullish")
            if not (df_1h["close"].iloc[-1] >= ema20_1h.iloc[-1] * 0.985 and ema20_1h.iloc[-1] >= ema50_1h.iloc[-1] * 0.985):
                bull.append("1H Not Bullish")
            if self.rolling_vwap_24h > 0 and self.current_price < (self.rolling_vwap_24h * 0.998):
                bull.append("Price < 24H VWAP")
            if rsi_val > 68.0:
                bull.append(f"1H RSI Overbought ({rsi_val:.1f})")
            if adx_val < 18.0:
                bull.append(f"ADX Low ({adx_val:.1f})")
            if self.macro_atr_1h < 0.20:
                bull.append("ATR Compressed")
            if not atr_breaker_ok:
                bull.append("1D ATR Breaker")
            self.macro_bull_reasons = bull
            self.macro_bull_pass = LONG_ENABLED and len(bull) == 0 and not self.macro_pass
        except Exception as e:
            logger.error(f"Error evaluating macro gates: {e}")
            self.macro_pass = False
            self.macro_bull_pass = False

    def render_terminal_dashboard(self):
        """Renders live terminal dashboard showing 10 Sovereign Physical Slots and Pluggable Pool."""
        now = time.time()
        if (now - self.last_dash_time) < 1.0:
            return
        self.last_dash_time = now

        occupied_slots = [s for s in self.slots.values() if s.occupied]
        total_risk_in_play = sum(s.budget_pct * ((1.0 if s.scale_stage == 1 else s.max_lev) / self.base_leverage) for s in occupied_slots)

        update_notice = ""
        status_file = os.path.join(LOG_DIR, "pending_update.txt")
        if os.path.exists(status_file):
            try:
                with open(status_file, "r") as sf:
                    pending_ver = sf.read().strip()
                if pending_ver and pending_ver != self.engine_version:
                    update_notice = f" {C_YELLOW}> {C_BOLD}(waiting) {pending_ver}{C_RESET}"
                elif pending_ver == self.engine_version:
                    try:
                        os.remove(status_file)
                    except Exception:
                        pass
            except Exception:
                pass

        # Clear screen so terminal stays clean on every refresh
        sys.stdout.write("[2J[H")
        sys.stdout.flush()
        dash_logger.info(f"{C_BOLD}{C_CYAN}=== [SOVEREIGN 10-SLOT DASHBOARD] {time.strftime('%Y-%m-%d %H:%M:%S')} | Version: {self.engine_version}{update_notice}{C_CYAN} | Build Date: {self.file_date_str} ==={C_RESET}")
        if self.macro_pass:
            macro_status_str = f"{C_GREEN}🟢 OPEN (1D, 4H, 1H Bearish & VWAP Ceiling OK){C_RESET}"
        elif getattr(self, "macro_timing_safeguard_reasons", []) and not getattr(self, "macro_regime_invalidation_reasons", []):
            macro_status_str = f"{C_YELLOW}⏸️ PULLBACK SAFEGUARD: {', '.join(self.macro_timing_safeguard_reasons[:2])}{C_RESET}"
        else:
            macro_status_str = f"{C_YELLOW}⏸️ FILTERED: {', '.join(self.macro_hold_reasons[:2])}{C_RESET}"
        vwap_diff_pct = ((self.current_price / self.rolling_vwap_24h - 1.0) * 100.0) if self.rolling_vwap_24h > 0 else 0.0
        vwap_col = C_GREEN if vwap_diff_pct <= 0.2 else C_YELLOW

        dash_logger.info(f"Asset: {self.market} | Price: ${self.current_price:.2f} | 24H VWAP: {vwap_col}${self.rolling_vwap_24h:.2f} ({vwap_diff_pct:+.2f}%){C_RESET} | 1H ATR: ${self.macro_atr_1h:.2f}")
        dash_logger.info(f"Macro Gate Status: {macro_status_str}")
        if self.macro_bull_pass:
            dash_logger.info(f"🐂 BETA Long Gate: {C_GREEN}OPEN (1x only){C_RESET} | Long Funnel: {self.funnel_long_score}/4")
        else:
            dash_logger.info(f"🐂 BETA Long Gate: {C_GRAY}CLOSED: {', '.join(self.macro_bull_reasons[:3]) or ('Bearish regime' if self.macro_pass else 'n/a')}{C_RESET}")

        # Execution Funnel
        c_sym = f"{C_GREEN}🟢 Rejection Pin/Engulf{C_RESET}" if self.funnel_candle_ok else f"{C_GRAY}⚪ Candle Shape{C_RESET}"
        s_sym = f"{C_GREEN}🟢 Swept 60m High{C_RESET}" if self.funnel_sweep_ok else f"{C_GRAY}⚪ 60m Pullback Sweep{C_RESET}"
        v_sym = f"{C_GREEN}🟢 1m Vol Active{C_RESET}" if self.funnel_volume_ok else f"{C_GRAY}⚪ 1m Vol Confirm{C_RESET}"
        f_sym = f"{C_GREEN}🟢 15m Flow Outflow{C_RESET}" if self.funnel_m15_ok else f"{C_GRAY}⚪ 15m Flow CMF/BB{C_RESET}"
        funnel_score = sum([self.funnel_candle_ok, self.funnel_sweep_ok, self.funnel_volume_ok, self.funnel_m15_ok])
        if funnel_score == 4:
            funnel_tag = f" [{C_GREEN}4/4 STRICT FULL LEV{C_RESET}]"
        elif funnel_score >= 2:
            funnel_tag = f" [{C_CYAN}{funnel_score}/4 RELAXED 1x PROBE{C_RESET}]"
        else:
            funnel_tag = f" [{C_GRAY}{funnel_score}/4 PAUSED{C_RESET}]"
        dash_logger.info(f"Execution Funnel{funnel_tag}: {c_sym} | {s_sym} | {v_sym} | {f_sym}")

        # Live Realized PnL & Cumulative WR
        current_utc_date = time.strftime("%Y-%m-%d", time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0

        bot_wr_str = f"{(self.total_win_trades / self.total_closed_trades * 100.0):.1f}%" if self.total_closed_trades > 0 else "0.0%"
        realized_col = C_GREEN if self.total_realized_pnl >= 0 else C_RED
        daily_col = C_GREEN if self.daily_realized_pnl >= 0 else C_RED

        # Broker Master Position
        total_sol_contracts = round(sum(s.size for s in occupied_slots), 2)
        # Margin computed using 5x market leverage (self.base_leverage) of Gate.io
        total_used_margin = sum((s.size * s.entry_price) / self.base_leverage for s in occupied_slots)
        avg_entry_price = (sum(s.entry_price * s.size for s in occupied_slots) / (total_sol_contracts + 1e-9)) if total_sol_contracts > 0 else 0.0
        upnl_usd = sum((s.entry_price - self.current_price) * s.size * s.d for s in occupied_slots)
        upnl_pct = (upnl_usd / (self.account_equity + 1e-9)) * 100.0
        upnl_col = C_GREEN if upnl_usd >= 0 else C_RED

        dash_logger.info(
            f"Capital: ${self.account_equity:,.2f} | Realized PnL: {realized_col}${self.total_realized_pnl:+,.2f}{C_RESET} (Today: {daily_col}${self.daily_realized_pnl:+,.2f}{C_RESET}) | "
            f"UPnL: {upnl_col}${upnl_usd:+,.2f} ({upnl_pct:+.2f}%){C_RESET} | Win Rate: {C_GREEN}{bot_wr_str}{C_RESET} ({self.total_win_trades}/{self.total_closed_trades})"
        )
        dash_logger.info(
            f"Risk In Play: {C_YELLOW}{total_risk_in_play*100:.1f}%{C_RESET} / {MAX_PORTFOLIO_RISK_PCT*100:.1f}% Max | "
            f"Active Slots: [{C_BOLD}{len(occupied_slots)} / 10{C_RESET}]"
        )
        dash_logger.info("--------------------------------------------------------------------------")

        # MASTER POSITION MONITOR
        if total_sol_contracts > 0:
            sl_notice = f"MASTER SL: ${self.master_stop_price:.2f} [Broker Soft]" if self.master_stop_price > 0 else "MASTER SL: Dynamic Safe"
            dash_logger.info(f"{C_BOLD}{C_YELLOW}------------------- [BROKER MASTER POSITION & SL MONITOR] ------------------{C_RESET}")
            dash_logger.info(
                f"  🛡️  BROKER TOTAL POSITION: {C_BOLD}{total_sol_contracts:.2f} SOL (${total_sol_contracts*self.current_price:,.2f}){C_RESET} | "
                f"Margin Used: ${total_used_margin:,.2f} ({(total_used_margin/(self.account_equity+1e-9))*100:.1f}% Equity) | "
                f"Avg Entry: ${avg_entry_price:.2f} | Mark: ${self.current_price:.2f} | PnL: {upnl_col}{upnl_pct:+.2f}% (${upnl_usd:+,.2f}){C_RESET} | {C_RED}{sl_notice}{C_RESET}"
            )

        # 10 PHYSICAL SLOTS LEDGER
        dash_logger.info(f"{C_BOLD}{C_CYAN}----------------------- [10 PHYSICAL SLOTS STATUS] ----------------------{C_RESET}")
        for slot_no in range(1, 11):
            s = self.slots[slot_no]
            slot_badge = f"[SLOT-{s.slot_no:02d} | T{s.tier} {s.max_lev:.0f}x]"
            if s.occupied and s.active_strat_key:
                strat = self.strategy_pool[s.active_strat_key]
                elapsed = (now - s.entry_time) / 60.0
                unrealized = (s.entry_price - self.current_price) * s.size * s.d
                # Exchange margin on Gate.io is divided by 5x market leverage (self.base_leverage)
                investor_margin = (s.size * s.entry_price) / self.base_leverage
                margin_pct = (investor_margin / (self.account_equity + 1e-9)) * 100.0
                pnl_pct = ((s.entry_price - self.current_price) * s.d / s.entry_price) * self.base_leverage * 100.0
                r_mult = (s.entry_price - self.current_price) * s.d / (s.sl_dist + 1e-9)
                item_pnl_col = C_GREEN if unrealized >= 0 else C_RED
                stage_str = f"{C_GREEN}🐂 LONG 1x{C_RESET}" if s.side == "long" else f"{C_CYAN}1x PROBE{C_RESET}" if s.scale_stage == 1 else f"{C_BOLD}{C_MAGENTA}{s.max_lev:.0f}x FULL{C_RESET}"
                tp1_status = f"{C_GREEN}HIT{C_RESET}" if s.tp1_hit else f"${s.tp1_price:.2f}"

                dash_logger.info(
                    f"  🟢 {C_MAGENTA}{slot_badge}{C_RESET} -> [{strat.key:<14}] {C_BOLD}{strat.name:<21}{C_RESET} | {stage_str} | "
                    f"Share: {s.size:.2f} SOL (${s.size*self.current_price:,.1f}) | Margin: ${investor_margin:,.2f} ({margin_pct:.1f}%) | "
                    f"PnL: {item_pnl_col}{pnl_pct:+.2f}% ({r_mult:+.2f}R){C_RESET} | SL: {C_RED}${s.sl_price:.2f}{C_RESET} | TP1: {tp1_status} | TP2: {C_GREEN}${s.tp2_price:.2f}{C_RESET} | "
                    f"Live: {C_GREEN}WR {strat.live_win_rate:.1f}%{C_RESET} ({strat.live_win_trades}/{strat.live_closed_trades}) | 1Y: {C_CYAN}WR {strat.win_rate:.1f}%{C_RESET} | Age: {elapsed:.1f}m"
                )
            else:
                dash_logger.info(
                    f"  ⚪ {C_GRAY}{slot_badge}{C_RESET} -> {C_GRAY}STANDBY LIQUID (Fixed Budget: {s.budget_pct*100:.1f}% @ {s.max_lev:.0f}x Dedicated Leverage){C_RESET}"
                )

        # STRATEGY POOL PROXIMITY & SPECTRUM
        dash_logger.info(f"{C_BOLD}{C_BLUE}--------------------- [STRATEGY POOL SPECTRUM & WAITING] -------------------{C_RESET}")
        for key, strat in self.strategy_pool.items():
            if strat.in_position:
                continue
            if not strat.enabled:
                safety_tag = f" {C_RED}[🚫 DISABLED]{C_RESET}"
            elif strat.is_paused:
                rem_h = max(0.1, (strat.paused_until - now) / 3600.0)
                safety_tag = f" {C_YELLOW}[⏸️ PAUSED {rem_h:.1f}h]{C_RESET}"
            elif strat.reduced:
                safety_tag = f" {C_CYAN}[🛡️ 1x PROBE]{C_RESET}"
            else:
                safety_tag = ""

            if strat.proximity_pct > 90.0:
                prox_str = f"{C_RED}⚠️ EXHAUST ({strat.proximity_pct:+.0f}%){C_RESET}"
            elif strat.proximity_pct >= 0.0:
                prox_str = f"{C_GREEN}{C_BOLD}🔥 STRIKE ({strat.proximity_pct:+.0f}%){C_RESET}"
            else:
                prox_str = f"{C_GRAY}⏳ {strat.proximity_pct:+.1f}% to Zone{C_RESET}"

            live_wr_str = f"{C_GREEN}Live WR: {strat.live_win_rate:.0f}% ({strat.live_win_trades}/{strat.live_closed_trades}){C_RESET}" if strat.live_closed_trades > 0 else f"{C_GRAY}Live WR: 0.0% (0/0){C_RESET}"
            wr_col = C_GREEN if strat.win_rate >= 60.0 else (C_CYAN if strat.win_rate >= 50.0 else C_WHITE)
            tier_tag = f"[T{strat.tier} Pool]"
            dash_logger.info(
                f"  ⚪ {C_GRAY}{tier_tag:<10}{C_RESET} [{key:<17}] {strat.name:<24}{safety_tag} | {prox_str:<32} | "
                f"{live_wr_str} | 1Y: {wr_col}WR {strat.win_rate:.1f}%{C_RESET} (DD -{strat.max_dd:.1f}%) | Targets: +{strat.tp1_r}R/+{strat.tp2_r}R"
            )

        if self.waiting_queue:
            q_strats = [item['strat'] for item in self.waiting_queue]
            dash_logger.info(f"📋 {C_YELLOW}[WAITING LIST QUEUE ({len(self.waiting_queue)})]{C_RESET}: {', '.join(q_strats)}")

        dash_logger.info("----------------------- [INTERACTIVE SHORTCUTS] -----------------------")
        dash_logger.info(f"  ⌨️  Close Slot: {C_CYAN}[1-9, 0]{C_RESET}  |  Close Broker: {C_RED}{C_BOLD}[B] / [X]{C_RESET} (press 2x)  |  Clear Stats: {C_GREEN}{C_BOLD}[R]{C_RESET} / {C_GREEN}{C_BOLD}Ctrl+R{C_RESET} (press 2x)")
        dash_logger.info("==========================================================================")
        dash_logger.info("   V14 APEX SOVEREIGN MULTI-SLOT PORTFOLIO (REAL-TIME CONCURRENT ENGINE)  ")
        dash_logger.info(f"   Target: {self.market} | Mode: {'DRY RUN (Paper)' if self.dry_run else 'LIVE PRODUCTION'}")
        dash_logger.info(f"   Slots: 10 Sovereign Physical Slots | Pool: {len(self.strategy_pool)} High-WR Strategies | Max Risk: {MAX_PORTFOLIO_RISK_PCT*100:.1f}%")
        dash_logger.info("==========================================================================")

    async def arm_slot_exchange_stop(self, slot: PhysicalSlot):
        """Places or updates an individual protective stop order on Gate.io for this slot."""
        if self.dry_run or slot.size < 0.1:
            return
        target_sl = round(slot.sl_price, 2)
        target_qty = round(slot.size, 1)
        if slot.stop_order_id and abs(slot.stop_armed_price - target_sl) < 0.02 and abs(slot.stop_armed_size - target_qty) < 0.05:
            return

        await self.cancel_slot_exchange_stop(slot)
        try:
            order = await self.exchange.create_order(
                self.market,
                "market",
                slot.close_side,
                target_qty,
                params={"stopLossPrice": target_sl, "reduceOnly": True}
            )
            slot.stop_order_id = str(order.get("id"))
            slot.stop_armed_price = target_sl
            slot.stop_armed_size = target_qty
            dash_logger.info(f"🛡️ [SLOT-{slot.slot_no:02d} EXCHANGE SL ARMED] Order {slot.stop_order_id} Trigger: ${target_sl:.2f} for {target_qty:.1f} SOL")
        except Exception as e:
            logger.warning(f"Could not arm exchange SL for SLOT-{slot.slot_no:02d}: {e}")

    async def cancel_slot_exchange_stop(self, slot: PhysicalSlot):
        """Cancels this slot's individual exchange stop order."""
        if self.dry_run or not slot.stop_order_id:
            slot.stop_order_id = None
            slot.stop_armed_price = 0.0
            slot.stop_armed_size = 0.0
            return
        try:
            await self.exchange.cancel_order(slot.stop_order_id, self.market, params={"trigger": True})
        except Exception:
            pass
        slot.stop_order_id = None
        slot.stop_armed_price = 0.0
        slot.stop_armed_size = 0.0

    async def reconcile_active_order_status(self):
        """Polls Gate.io to verify if conditional Master or Slot SL fired on exchange, and reconciles positions."""
        if self.dry_run:
            return
        now = time.time()
        # 1. Master Stop Loss check
        if self.master_stop_order_id:
            try:
                o = await self.exchange.privateFuturesGetSettlePriceOrdersOrderId({
                    'settle': self.settle,
                    'order_id': str(self.master_stop_order_id)
                })
                order_status = o.get('status')
                if order_status in ('finished', 'triggered'):
                    dash_logger.info(f"🚨 [MASTER SL TRIGGERED] Exchange Master Stop Loss Order {self.master_stop_order_id} TRIGGERED on Gate.io! Liquidating all slots.")
                    self.master_stop_order_id = None
                    for s in list(self.slots.values()):
                        if s.occupied and s.active_strat_key:
                            await self.close_slot(s, reason="EXCHANGE_MASTER_SL")
                    return
            except Exception:
                pass

        # 2. Check individual slot exchange stops
        for s in list(self.slots.values()):
            if s.occupied and s.stop_order_id:
                try:
                    o = await self.exchange.privateFuturesGetSettlePriceOrdersOrderId({
                        'settle': self.settle,
                        'order_id': str(s.stop_order_id)
                    })
                    if o.get('status') in ('finished', 'triggered'):
                        dash_logger.info(f"🛑 [EXCHANGE SL FIRED: SLOT-{s.slot_no:02d} | {s.active_strat_key}] Gate.io stop order {s.stop_order_id} filled!")
                        await self.close_slot(s, reason="EXCHANGE_SL")
                except Exception:
                    pass

        # 3. Position Reconciliation (every 15 seconds)
        if (now - self.last_reconcile_time) >= POSITION_RECONCILE_SECS:
            self.last_reconcile_time = now
            occupied_slots = [s for s in self.slots.values() if s.occupied and s.size > 0]
            if occupied_slots:
                try:
                    positions = await self.exchange.fetch_positions([self.market])
                    live_contracts = 0.0
                    for p in positions:
                        if p.get("symbol") == self.market:
                            live_contracts = abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0))
                            break
                    if live_contracts == 0:
                        dash_logger.info("ℹ️  [POSITION RECONCILIATION] Gate.io has 0 open contracts. Clearing finished slots...")
                        for s in list(occupied_slots):
                            await self.close_slot(s, reason="EXCHANGE_FLATTENED")
                        await self.rearm_exchange_master_stop_loss()
                except Exception as e:
                    logger.warning(f"Position reconciliation check: {e}")

    async def rearm_exchange_master_stop_loss(self):
        """Maintains native exchange-side conditional Stop Loss order on Gate.io."""
        # BETA: master ceiling only protects shorts; longs rely on their per-slot exchange stop
        occupied_slots = [s for s in self.slots.values() if s.occupied and s.size > 0 and s.side == "short"]
        if len(occupied_slots) == 0:
            if self.master_stop_order_id and not self.dry_run:
                try:
                    await self.exchange.cancel_order(self.master_stop_order_id, self.market, params={"trigger": True})
                except Exception:
                    pass
                self.master_stop_order_id = None
                self.master_stop_price = 0.0
            return

        total_position_size = round(sum(s.size for s in occupied_slots), 1)
        highest_sl = max(s.sl_price for s in occupied_slots)
        emergency_ceiling = round(highest_sl + 0.30, 2)

        if self.master_stop_price > 0 and abs(emergency_ceiling - self.master_stop_price) < 0.05:
            return

        self.master_stop_price = emergency_ceiling
        if self.dry_run or total_position_size < 0.1:
            return

        try:
            if self.master_stop_order_id:
                try:
                    await self.exchange.cancel_order(self.master_stop_order_id, self.market, params={"trigger": True})
                except Exception:
                    pass

            order = await self.exchange.create_order(
                self.market,
                "market",
                "buy",
                total_position_size,
                params={"stopLossPrice": self.master_stop_price, "reduceOnly": True}
            )
            self.master_stop_order_id = order.get("id")
            dash_logger.info(f"🛡️ [GATE.IO CONDITIONAL SL ARMED] Order {self.master_stop_order_id} Trigger: ${self.master_stop_price:.2f} for {total_position_size:.1f} SOL")
        except Exception as e:
            logger.error(f"Failed to arm exchange Master Stop Loss: {e}")

    async def manage_slot_exits(self, tick_price: float):
        """Evaluates exits on occupied physical slots, releasing slots immediately upon trade finish."""
        occupied_slots = [s for s in self.slots.values() if s.occupied]
        if not occupied_slots:
            return

        # 1. Check Master Stop Loss Ceiling
        cur_time = time.time()
        latest_entry_time = max(s.entry_time for s in occupied_slots)
        short_slots = [s for s in occupied_slots if s.side == "short"]
        if short_slots and (cur_time - latest_entry_time >= 30.0) and (self.master_stop_price > 0 and tick_price >= self.master_stop_price):
            dash_logger.info(f"🛑 [MASTER STOP LOSS TRIGGERED] Tick ${tick_price:.2f} breached Master SL ${self.master_stop_price:.2f}!")
            for s in list(short_slots):
                await self.close_slot(s, reason="MASTER_SL")
            await self.rearm_exchange_master_stop_loss()
            return

        # 2. Check Each Occupied Slot Independently
        need_master_rearm = False
        for s in list(occupied_slots):
            if not s.occupied or not s.active_strat_key:
                continue

            strat = self.strategy_pool[s.active_strat_key]
            elapsed_secs = cur_time - s.entry_time
            elapsed_mins = elapsed_secs / 60.0

            if elapsed_secs < 30.0:
                continue

            # Breakeven Ratchet
            d = s.d
            if not s.be_active and (s.entry_price - tick_price) * d >= (strat.be_r * s.sl_dist):
                s.sl_price = min(s.sl_price, s.entry_price) if d > 0 else max(s.sl_price, s.entry_price)
                s.be_active = True
                dash_logger.info(f"🎯 [SLOT-{s.slot_no:02d} | {strat.key}] INVESTOR BE RATCHET: Share {s.size:.2f} SOL locked at ${s.sl_price:.2f} (Reached +{strat.be_r}R)")
                await self.arm_slot_exchange_stop(s)
                need_master_rearm = True

            # Individual Stop Loss
            if (tick_price - s.sl_price) * d >= 0:
                dash_logger.info(f"🛑 [SLOT-{s.slot_no:02d} | {strat.key}] STOP LOSS HIT: Price ${tick_price:.2f} vs SL ${s.sl_price:.2f}. Liquidating share of {s.size:.2f} SOL.")
                await self.close_slot(s, reason="SL")
                need_master_rearm = True
                continue

            # TP1 Partial Scale Out (50% trim with Gate.io 0.1 SOL minimum rule)
            if not s.tp1_hit and (s.tp1_price - tick_price) * d >= 0:
                scale_qty = round(s.size * 0.50, 1)
                rem_size = round(s.size - scale_qty, 1)
                # Gate.io futures requires order amount >= 0.1 SOL and 0.1 SOL increments.
                # If position <= 0.2 SOL, 50% trim leaves sub-0.1 dust that Gate.io rejects.
                # Clean full exit on TP1 for small positions to lock 100% profit without ghost positions.
                if scale_qty < 0.1 or rem_size < 0.1:
                    dash_logger.info(f"💰 [SLOT-{s.slot_no:02d} | {strat.key}] TP1 HIT! Clean full exit ({s.size:.1f} SOL) at ${tick_price:.2f} (position <= 0.2 SOL).")
                    await self.close_slot(s, reason="TP1_FULL_CLEAN")
                    need_master_rearm = True
                    continue

                partial_realized_usd = (s.entry_price - tick_price) * scale_qty * d
                self.total_realized_pnl += partial_realized_usd
                current_utc_date = time.strftime("%Y-%m-%d", time.gmtime())
                if self.daily_pnl_date != current_utc_date:
                    self.daily_pnl_date = current_utc_date
                    self.daily_realized_pnl = 0.0
                self.daily_realized_pnl += partial_realized_usd
                strat.live_realized_pnl += partial_realized_usd
                self.save_statistics()
                dash_logger.info(f"💰 [SLOT-{s.slot_no:02d} | {strat.key}] TP1 HIT! Scaling out 50% ({scale_qty:.1f} SOL) at ${tick_price:.2f} | Realized: +${partial_realized_usd:.2f}")
                if not self.dry_run:
                    try:
                        await self.exchange.create_order(self.market, "market", s.close_side, scale_qty, params={"reduceOnly": True})
                    except Exception as e:
                        logger.error(f"[{strat.key}] TP1 order error: {e}")
                s.size = rem_size
                s.tp1_hit = True
                s.be_active = True
                # Lock in +0.75R guaranteed profit on the remaining 50% runner!
                s.sl_price = round(s.entry_price - d * 0.75 * s.sl_dist, 2)
                await self.arm_slot_exchange_stop(s)
                need_master_rearm = True

            # TP2 Full Target Runner
            elif (s.tp2_price - tick_price) * d >= 0:
                dash_logger.info(f"🏆 [SLOT-{s.slot_no:02d} | {strat.key}] TP2 RUNNER HIT! Full target reached at ${tick_price:.2f} <= ${s.tp2_price:.2f}. Liquidating remaining share.")
                await self.close_slot(s, reason="TP2")
                need_master_rearm = True
                continue

            # Stagnation Time Stop (90 mins early exit if negative R, 180 mins hard stop)
            elif not s.tp1_hit and ((elapsed_mins >= 90.0 and (tick_price - s.entry_price) * d >= (0.30 * s.sl_dist)) or elapsed_mins >= 180.0):
                dash_logger.info(f"⏰ [SLOT-{s.slot_no:02d} | {strat.key}] STAGNATION TIME STOP: {elapsed_mins:.0f} mins elapsed without TP1. Closing trade.")
                await self.close_slot(s, reason="TIME_STOP")
                need_master_rearm = True
                continue

        if need_master_rearm:
            await self.rearm_exchange_master_stop_loss()

    async def close_slot(self, slot: PhysicalSlot, reason: str = "MANUAL"):
        """Liquidates dedicated position of this physical slot and immediately frees it up."""
        if not slot.occupied or not slot.active_strat_key:
            await self.cancel_slot_exchange_stop(slot)
            slot.reset()
            return

        strat = self.strategy_pool[slot.active_strat_key]
        exec_qty = round(slot.size, 1)
        if exec_qty <= 0:
            await self.cancel_slot_exchange_stop(slot)
            strat.current_slot_no = None
            strat.last_exit_time = time.time()
            slot.reset()
            return

        peer_slots = [s for s in self.slots.values() if s.occupied and s.slot_no != slot.slot_no]
        is_last_standing = (len(peer_slots) == 0)

        # Micro dust wipeout on final position
        if is_last_standing and not self.dry_run:
            try:
                live_positions = await self.exchange.fetch_positions([self.market])
                for p in live_positions:
                    if p.get("symbol") == self.market:
                        live_contracts = abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0))
                        if live_contracts > 0:
                            exec_qty = round(live_contracts, 1)
                            break
            except Exception:
                pass

        realized_usd = (slot.entry_price - self.current_price) * exec_qty * slot.d
        self.total_realized_pnl += realized_usd
        self.total_closed_trades += 1
        if realized_usd > 0:
            self.total_win_trades += 1

        # Track daily PnL
        current_utc_date = time.strftime("%Y-%m-%d", time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0
        self.daily_realized_pnl += realized_usd

        strat.live_closed_trades += 1
        strat.live_realized_pnl += realized_usd
        if realized_usd > 0:
            strat.live_win_trades += 1

        # Losing-streak auto-pause tracking (automated exits only; manual closes ignored)
        if not any(reason.startswith(p) for p in MANUAL_EXIT_PREFIXES):
            if realized_usd < 0:
                strat.consec_losses += 1
                if strat.consec_losses >= LOSS_STREAK_PAUSE_N:
                    strat.paused_until = time.time() + (LOSS_STREAK_PAUSE_HOURS * 3600.0)
                    dash_logger.info(
                        f"⏸️  [LOSING STREAK PAUSE] Strategy [{strat.key}] reached {strat.consec_losses} consecutive losses. "
                        f"Paused for {LOSS_STREAK_PAUSE_HOURS:.0f}h until {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(strat.paused_until))} UTC."
                    )
            elif realized_usd > 0:
                strat.consec_losses = 0

        dash_logger.info(
            f"  🚪 [SLOT FREED: SLOT-{slot.slot_no:02d}] Closed [{strat.key}] | Realized: ${realized_usd:+,.2f} | "
            f"Strategy Live WR: {strat.live_win_rate:.1f}% ({strat.live_win_trades}/{strat.live_closed_trades}) | Reason: {reason}"
        )

        # Cancel this slot's individual protective stop on Gate.io
        await self.cancel_slot_exchange_stop(slot)

        if not self.dry_run:
            try:
                await self.exchange.create_order(self.market, "market", slot.close_side, exec_qty, params={"reduceOnly": True})
            except Exception as e:
                logger.error(f"Error executing close order for SLOT-{slot.slot_no:02d}: {e}")

        # Free the slot and release strategy
        strat.current_slot_no = None
        strat.last_exit_time = time.time()
        slot.reset()
        self.save_statistics()

    def evaluate_and_route_signals(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame, df_15m: pd.DataFrame):
        """Multi-Timeframe Evaluation across 18 Pluggable Strategies & Sovereign Slot Dispatch."""
        if len(df_1m) < 65 or len(df_5m) < 45 or len(df_15m) < 25:
            return

        current_price = float(df_1m["close"].iloc[-1]) if self.current_price <= 0 else self.current_price
        lookback_high = float(df_1m["high"].iloc[-62:-2].max())

        # -------------------------------------------------------------
        # 1. 1m CLOSED CANDLE REJECTION & LIQUIDITY SWEEP FUNNEL
        # -------------------------------------------------------------
        # In the institutional backtest, signals require:
        # a) Closed bar validation (.iloc[-2]) to prevent intra-tick false alarms
        # b) Candle rejection (upper wick >= 1.05x body) OR bear engulfing
        # c) Liquidity sweep into recent 60m high (high >= 99.2% of 60m peak)
        # d) 1m Volume expansion (>= 85% of 20MA)
        bar_closed = df_1m.iloc[-2]
        bar_open = float(bar_closed['open'])
        bar_high = float(bar_closed['high'])
        bar_low = float(bar_closed['low'])
        bar_close = float(bar_closed['close'])
        bar_volume = float(bar_closed['volume'])
        prev_close = float(df_1m.iloc[-3]['close'])
        
        bar_body = abs(bar_close - bar_open)
        bar_range = bar_high - bar_low
        upper_wick = bar_high - max(bar_open, bar_close)

        is_rejection = bool((upper_wick >= bar_body * 1.05) and (bar_close < bar_open))
        is_bear_engulf = bool((bar_close < bar_open) and ((bar_body / (bar_range + 1e-9)) > 0.55) and (bar_close < prev_close))
        self.funnel_candle_ok = bool(is_rejection or is_bear_engulf)

        self.funnel_sweep_ok = bool(bar_high >= (lookback_high * 0.992) or bar_close >= (lookback_high * 0.990))

        vol_ma20 = float(df_1m['volume'].iloc[-22:-2].mean())
        self.funnel_volume_ok = bool(bar_volume >= 0.85 * vol_ma20)

        # -------------------------------------------------------------
        # 2. 15m INTERMEDIATE FLOW CONFLUENCE
        # -------------------------------------------------------------
        mid_15m = df_15m['close'].rolling(20).mean()
        std_15m = df_15m['close'].rolling(20).std()
        bb_pct_b = (df_15m['close'] - (mid_15m - 2*std_15m)) / (4*std_15m + 1e-9)
        m15_pct_b_ok = bool(bb_pct_b.iloc[-2] <= 0.95)

        mfv_15m = (((df_15m['close'] - df_15m['low']) - (df_15m['high'] - df_15m['close'])) / (df_15m['high'] - df_15m['low'] + 1e-9)) * df_15m['volume']
        cmf_15m = mfv_15m.rolling(20).sum() / (df_15m['volume'].rolling(20).sum() + 1e-9)
        m15_cmf_ok = bool(cmf_15m.iloc[-2] <= 0.08)
        self.funnel_m15_ok = bool(m15_pct_b_ok and m15_cmf_ok)

        # Unified Institutional Funnel Gate: Strict (4/4) vs Relaxed (>= 2/4)
        funnel_score = sum([self.funnel_candle_ok, self.funnel_sweep_ok, self.funnel_volume_ok, self.funnel_m15_ok])
        self.funnel_pass_strict = bool(funnel_score == 4)
        self.funnel_pass_relaxed = bool(funnel_score >= 2)
        funnel_pass = bool(self.funnel_pass_strict or self.funnel_pass_relaxed)

        # -------------------------------------------------------------
        # 3. 1m MICROSTRUCTURE & 4H AVWAP (GLOBAL_CVD & APEX_CONF)
        # -------------------------------------------------------------
        # 3a. 1m Tick Delta & 30-Bar Cumulative Volume Delta Divergence (STRAT4_2_CVD_DIV)
        # Exact math from run_microstructure_specialist_suite.py:
        # Price pushes to a fresh 30-bar swing high, but CVD fails to confirm (< 70% of peak)
        r_1m = df_1m['high'] - df_1m['low']
        r_1m = r_1m.replace(0, 1e-8)
        delta_1m = df_1m['volume'] * ((df_1m['close'] - df_1m['open']) / r_1m)
        cvd_30_1m = delta_1m.rolling(30, min_periods=5).sum()
        
        prev_h_30 = float(df_1m['high'].iloc[-32:-7].max()) if len(df_1m) >= 35 else bar_high
        prev_cvd_30 = float(cvd_30_1m.iloc[-32:-7].max()) if len(cvd_30_1m) >= 35 else float(cvd_30_1m.iloc[-2])
        curr_cvd_30 = float(cvd_30_1m.iloc[-2])

        sig_global_cvd = bool((bar_high > prev_h_30) and (curr_cvd_30 < prev_cvd_30 * 0.70) and (bar_close < bar_open) and (upper_wick >= 0.20))

        # 3b. 4H Rolling Anchored VWAP (240 1m bars) for APEX_CONF
        # Exact math from run_strat3_volume_vwap_suite.py:
        tp_1m = (df_1m['high'] + df_1m['low'] + df_1m['close']) / 3.0
        roll_vp_4h = (tp_1m * df_1m['volume']).rolling(240, min_periods=25).sum()
        roll_v_4h = df_1m['volume'].rolling(240, min_periods=25).sum()
        vwap_4h_series = roll_vp_4h / (roll_v_4h + 1e-9)
        vwap_4h_val = float(vwap_4h_series.iloc[-2]) if not pd.isna(vwap_4h_series.iloc[-2]) else self.rolling_vwap_24h
        high_tested_vwap_4h = bool(bar_high >= vwap_4h_val * 0.999)

        # -------------------------------------------------------------
        # 4. 15m INDICATORS (Evaluated on Completed Bars)
        # -------------------------------------------------------------
        closes_15 = df_15m['close'].values
        vols_15 = df_15m['volume'].values
        opens_15 = df_15m['open'].values
        highs_15 = df_15m['high'].values
        lows_15 = df_15m['low'].values

        # VWAS Spread
        spread = (df_15m['high'] - df_15m['low']) * df_15m['volume']
        vwas_20ma = spread.rolling(20).mean()
        vwas_contracting = spread.iloc[-2] < vwas_20ma.iloc[-2] if not pd.isna(vwas_20ma.iloc[-2]) else False
        direction = np.where(closes_15[1:] > closes_15[:-1], 1.0, np.where(closes_15[1:] < closes_15[:-1], -1.0, 0.0))
        obv = np.concatenate([[0.0], np.cumsum(direction * vols_15[1:])])
        obv_falling = bool(obv[-2] <= obv[-3]) if len(obv) >= 3 else False
        sig_vwas = bool(vwas_contracting and obv_falling)

        # Money Flow Index (MFI 14) on 15m for MFI_STOCH
        tp_15m = (highs_15 + lows_15 + closes_15) / 3.0
        raw_mf_15 = tp_15m * vols_15
        tp_diff_15 = np.diff(tp_15m)
        pos_mf = np.where(tp_diff_15 > 0, raw_mf_15[1:], 0.0)
        neg_mf = np.where(tp_diff_15 < 0, raw_mf_15[1:], 0.0)
        pos_sum_14 = np.sum(pos_mf[-15:-1])
        neg_sum_14 = np.sum(neg_mf[-15:-1])
        mfr_15 = pos_sum_14 / (neg_sum_14 + 1e-9)
        mfi_15m_val = float(100.0 - (100.0 / (1.0 + mfr_15)))

        # CVD Delta Acceleration & Taker Flow Impulsion
        ranges_15 = highs_15 - lows_15
        ranges_15[ranges_15 == 0] = 1e-8
        delta = vols_15 * ((closes_15 - opens_15) / ranges_15)
        accel = delta[-2] - (2.0 * delta[-3]) + delta[-4]
        delta_velocity = delta[-2] - delta[-3]

        sig_cvd_accel = bool(accel <= 0.0 and delta[-2] <= 0.0)
        sig_taker_delta = bool(delta[-2] <= 0.0 and delta_velocity <= 0.0 and accel <= 0.0)

        # Apex AVWAP Confluence Master (4H AVWAP retest + VWAS contraction + Negative CVD accel)
        # Exact match to run_strat3_volume_vwap_suite.py:
        # lambda t: cvd_accel_neg_arr[t] and vwas_contracting_arr[t] and (highs[t] >= vwap_4h_arr[t])
        sig_apex_conf = bool(sig_cvd_accel and vwas_contracting and high_tested_vwap_4h)

        # Elder Ray Bear Thrust (15m low - EMA13 turning down)
        ema13_15m = df_15m["close"].ewm(span=13, adjust=False).mean()
        bear_p = df_15m["low"] - ema13_15m
        sig_elder = bool(bear_p.iloc[-2] < bear_p.iloc[-3])

        # -------------------------------------------------------------
        # 5. 5m INDICATORS (Evaluated on Completed Bars)
        # -------------------------------------------------------------
        closes_5m = df_5m["close"]
        c5 = closes_5m.values
        h5 = df_5m['high'].values
        l5 = df_5m['low'].values

        # DPO
        dpo_5m = closes_5m - closes_5m.rolling(20).mean().shift(11)
        sig_dpo = bool(len(dpo_5m) >= 4 and dpo_5m.iloc[-2] < dpo_5m.iloc[-3] and dpo_5m.iloc[-3] > 0)

        # PPO
        ema12 = closes_5m.ewm(span=12, adjust=False).mean()
        ema26 = closes_5m.ewm(span=26, adjust=False).mean()
        ppo = ((ema12 - ema26) / ema26.replace(0, 1e-8)) * 100.0
        sig_ppo = bool(ppo.iloc[-2] <= 0 and ppo.iloc[-2] <= ppo.iloc[-3])

        # KST
        roc1 = closes_5m.diff(10) / closes_5m.shift(10).replace(0, 1e-8)
        roc2 = closes_5m.diff(15) / closes_5m.shift(15).replace(0, 1e-8)
        roc3 = closes_5m.diff(20) / closes_5m.shift(20).replace(0, 1e-8)
        roc4 = closes_5m.diff(30) / closes_5m.shift(30).replace(0, 1e-8)
        kst = (roc1.rolling(10).mean()*1.0) + (roc2.rolling(10).mean()*2.0) + (roc3.rolling(10).mean()*3.0) + (roc4.rolling(15).mean()*4.0)
        sig_kst = bool(kst.iloc[-2] <= 0 and kst.iloc[-2] <= kst.iloc[-3])

        # Fisher Transform
        med_5m = (h5 + l5) / 2.0
        min_l10 = np.min(l5[-11:-1])
        max_h10 = np.max(h5[-11:-1])
        raw_v = 2.0 * ((med_5m[-2] - min_l10) / (max_h10 - min_l10 + 1e-9) - 0.5)
        raw_v = max(-0.999, min(0.999, raw_v))
        ft_val = 0.5 * np.log((1.0 + raw_v) / (1.0 - raw_v))
        sig_ft = bool(ft_val >= 1.40 and c5[-2] < c5[-3])

        min_l10_prev = np.min(l5[-12:-2])
        max_h10_prev = np.max(h5[-12:-2])
        raw_v_prev = 2.0 * ((med_5m[-3] - min_l10_prev) / (max_h10_prev - min_l10_prev + 1e-9) - 0.5)
        raw_v_prev = max(-0.999, min(0.999, raw_v_prev))
        ft_prev = 0.5 * np.log((1.0 + raw_v_prev) / (1.0 - raw_v_prev))

        # 5m Fast Stochastic (9, 3) for MFI_STOCH
        s_l9 = df_5m['low'].rolling(9).min()
        s_h9 = df_5m['high'].rolling(9).max()
        stoch_k_series = 100.0 * (closes_5m - s_l9) / (s_h9 - s_l9 + 1e-9)
        stoch_d_series = stoch_k_series.rolling(3).mean()
        stoch_k_5m = float(stoch_k_series.iloc[-2]) if len(stoch_k_series) >= 2 else 50.0
        stoch_d_5m = float(stoch_d_series.iloc[-2]) if len(stoch_d_series) >= 2 else 50.0
        sig_mfi_stoch = bool(mfi_15m_val >= 65.0 and stoch_k_5m <= stoch_d_5m and stoch_k_5m >= 50.0)

        # 5m Stochastic RSI (14, 3, 3) for FT_STOCH
        delta_5m = closes_5m.diff()
        gain_5m = delta_5m.where(delta_5m > 0, 0.0).rolling(14).mean()
        loss_5m = (-delta_5m.where(delta_5m < 0, 0.0)).rolling(14).mean()
        rs_5m = gain_5m / (loss_5m + 1e-9)
        rsi_5m = 100.0 - (100.0 / (1.0 + rs_5m))
        rsi_min_14 = rsi_5m.rolling(14).min()
        rsi_max_14 = rsi_5m.rolling(14).max()
        stoch_rsi = 100.0 * (rsi_5m - rsi_min_14) / (rsi_max_14 - rsi_min_14 + 1e-9)
        stoch_rsi_k = stoch_rsi.rolling(3).mean()
        stoch_rsi_d = stoch_rsi_k.rolling(3).mean()
        stoch_rsi_k_val = float(stoch_rsi_k.iloc[-2]) if len(stoch_rsi_k) >= 2 else 50.0
        stoch_rsi_d_val = float(stoch_rsi_d.iloc[-2]) if len(stoch_rsi_d) >= 2 else 50.0
        sig_ft_stoch = bool(((ft_val >= 1.20 and ft_val <= ft_prev) or (ft_val <= 0.0 and ft_prev > 0.0)) and (stoch_rsi_k_val <= stoch_rsi_d_val))

        # CMO + Vol Envelope
        diffs = np.diff(c5[-16:-1])
        sum_g = np.sum(diffs[diffs > 0])
        sum_l = abs(np.sum(diffs[diffs < 0]))
        cmo_val = 100.0 * (sum_g - sum_l) / (sum_g + sum_l + 1e-9)
        sig_cmo = bool(cmo_val >= 45.0 and diffs[-1] < 0)
        sig_cmo_vol = bool(cmo_val >= 35.0 and diffs[-1] < 0)

        # Carter Squeeze
        bb_mid = np.mean(c5[-21:-1])
        bb_std = np.std(c5[-21:-1])
        kc_atr = np.mean(h5[-21:-1] - l5[-21:-1])
        is_squeezed = (bb_mid + 2.0 * bb_std) <= (bb_mid + 1.5 * kc_atr)
        sig_sqz = bool(is_squeezed and c5[-2] < bb_mid)

        # Triple EMA Ribbon
        e8 = closes_5m.ewm(span=8, adjust=False).mean().iloc[-2]
        e13 = closes_5m.ewm(span=13, adjust=False).mean().iloc[-2]
        e21 = closes_5m.ewm(span=21, adjust=False).mean().iloc[-2]
        sig_ribbon = bool(e8 < e13 < e21 and closes_5m.iloc[-2] < e8)

        # Ehlers Hilbert Transform Sine Wave Cycle Crest Turnaround
        # Exact match to backtest_adaptive_filter_strategies.py:
        detrended = closes_5m - closes_5m.rolling(20).mean().bfill().fillna(closes_5m.iloc[0])
        q_hilbert = (detrended - detrended.shift(6)) * 0.25 + (detrended.shift(2) - detrended.shift(4)) * 0.75
        i_hilbert = detrended.shift(3)
        phase = np.arctan2(q_hilbert, i_hilbert + 1e-9)
        sine_wave = np.sin(phase)
        lead_sine = np.sin(phase + np.pi / 4.0)

        sine_curr = float(sine_wave.iloc[-2])
        lead_curr = float(lead_sine.iloc[-2])
        sine_prev = float(sine_wave.iloc[-3])
        lead_prev = float(lead_sine.iloc[-3])

        crest_flip = bool(lead_curr < sine_curr and lead_prev >= sine_prev and sine_curr > 0.15)
        sig_hilbert = crest_flip

        # Bill Williams 5-bar Fractal Chaos Bands (FCB) & Wavelet D2 Turning Breakdown
        # Exact match to backtest_adaptive_filter_strategies.py:
        s_h5 = df_5m['high']
        s_l5 = df_5m['low']
        f_top = (s_h5.shift(2) > s_h5.shift(4)) & (s_h5.shift(2) > s_h5.shift(3)) & (s_h5.shift(2) > s_h5.shift(1)) & (s_h5.shift(2) > s_h5)
        f_bot = (s_l5.shift(2) < s_l5.shift(4)) & (s_l5.shift(2) < s_l5.shift(3)) & (s_l5.shift(2) < s_l5.shift(1)) & (s_l5.shift(2) < s_l5)

        fcb_upper = s_h5.shift(2).where(f_top).ffill().fillna(s_h5)
        fcb_lower = s_l5.shift(2).where(f_bot).ffill().fillna(s_l5)
        fcb_mid = (fcb_upper + fcb_lower) / 2.0
        fcb_width = fcb_upper - fcb_lower
        rolling_high_10 = s_h5.rolling(10).max()

        sig_fcb = bool(
            (rolling_high_10.iloc[-2] >= fcb_upper.iloc[-2] * 0.998) and
            (closes_5m.iloc[-2] < fcb_mid.iloc[-2]) and
            (fcb_width.iloc[-2] >= 0.30)
        )

        ema4 = closes_5m.ewm(span=4, adjust=False).mean()
        ema16 = closes_5m.ewm(span=16, adjust=False).mean()
        ema64 = closes_5m.ewm(span=64, adjust=False).mean()
        d2 = ema4 - ema16
        d3 = ema16 - ema64

        d2_turning = bool((d2.iloc[-2] < d2.iloc[-3]) and (d2.iloc[-5:-2].max() > 0))
        d3_bear = bool(d3.iloc[-2] <= 0)
        sig_wavelet_turn = bool(d2_turning and d3_bear and (closes_5m.iloc[-2] < ema4.iloc[-2]))

        sig_fractal_wav = bool(sig_fcb and sig_wavelet_turn)

        # Multi-Scale Wavelet Confluence
        sig_wavelet = bool((sig_dpo and sig_cmo_vol) or (sig_ft and sig_dpo) or (sig_ft and sig_cmo_vol))

        # --- UPDATE PROXIMITY SPECTRUM FOR ALL 22 STRATEGIES ---
        if len(df_5m) >= 45:
            # FT Sniper & FT Stoch
            ft_prox = (ft_val / 1.50) * 100.0 if 'ft_val' in locals() else -20.0
            self.strategy_pool["FT_SNIPER"].proximity_pct = round(max(-100.0, min(120.0, ft_prox)), 1)
            ft_stoch_prox = ft_prox * 0.9 if ('stoch_rsi_k_val' in locals() and stoch_rsi_k_val <= stoch_rsi_d_val) else ft_prox * 0.5
            self.strategy_pool["FT_STOCH"].proximity_pct = round(max(-100.0, min(120.0, ft_stoch_prox)), 1)
            # MFI Stoch Confluence
            mfi_prox = ((mfi_15m_val - 50.0) / 15.0) * 100.0 if 'mfi_15m_val' in locals() else -20.0
            self.strategy_pool["MFI_STOCH"].proximity_pct = round(max(-100.0, min(120.0, mfi_prox)), 1)
            # CMO Sniper & CMO Volband
            cmo_prox = (cmo_val / 50.0) * 100.0 if 'cmo_val' in locals() else -20.0
            self.strategy_pool["CMO_SNIPER"].proximity_pct = round(max(-100.0, min(120.0, cmo_prox)), 1)
            self.strategy_pool["CMO_VOLBAND"].proximity_pct = round(max(-100.0, min(120.0, (cmo_val / 35.0) * 100.0)), 1)
            # Cycle DPO
            dpo_val = dpo_5m.iloc[-2] if len(dpo_5m) >= 2 else 0.0
            self.strategy_pool["CYCLE_DPO"].proximity_pct = round(-dpo_val * 60.0, 1)
            # Hilbert Cycle Crest (Ehlers Sine Wave)
            if crest_flip:
                self.strategy_pool["HILBERT_CREST"].proximity_pct = round(100.0 + (sine_curr * 20.0), 1)
            elif sine_curr > 0.15:
                lead_gap = lead_curr - sine_curr
                self.strategy_pool["HILBERT_CREST"].proximity_pct = round(max(-50.0, min(95.0, (1.0 - lead_gap / 0.60) * 100.0)), 1)
            else:
                self.strategy_pool["HILBERT_CREST"].proximity_pct = round(max(-100.0, sine_curr * 100.0), 1)
            # Carter Squeeze Breakout
            self.strategy_pool["CARTER_SQZ"].proximity_pct = round(85.0 if is_squeezed else -30.0, 1)
            # Momentum PPO Pulse & Trend KST
            self.strategy_pool["MOM_PPO"].proximity_pct = round(max(-100.0, min(120.0, -float(ppo.iloc[-2]) * 150.0)), 1)
            self.strategy_pool["TREND_KST"].proximity_pct = round(max(-100.0, min(120.0, -float(kst.iloc[-2]) * 100.0)), 1)
            # Fractal Wavelet Confluence
            if sig_fractal_wav:
                self.strategy_pool["FRACTAL_WAV"].proximity_pct = 100.0
            else:
                fcb_prox = (rolling_high_10.iloc[-2] / (fcb_upper.iloc[-2] + 1e-9) - 0.990) / 0.010 * 50.0
                wav_prox = 50.0 if d2_turning else -20.0
                self.strategy_pool["FRACTAL_WAV"].proximity_pct = round(max(-100.0, min(95.0, fcb_prox + wav_prox)), 1)
            # Wavelet Confluence
            self.strategy_pool["WAVELET_OSC"].proximity_pct = 100.0 if sig_wavelet else -25.0
            # Hybrids
            self.strategy_pool["HYBRID_CMO_RIBBON"].proximity_pct = round((cmo_prox + (100.0 if sig_ribbon else -15.0)) / 2.0, 1)
            self.strategy_pool["HYBRID_WAV_RIBBON"].proximity_pct = 100.0 if (sig_wavelet and sig_ribbon) else -20.0

        if len(df_15m) >= 25:
            # Elder Ray
            d_bear = bear_p.iloc[-2] - bear_p.iloc[-3]
            scale = abs(bear_p.iloc[-3]) + 1e-6
            self.strategy_pool["ELDER_RAY"].proximity_pct = round((-d_bear / scale) * 100.0, 1)
            # CVD Acceleration Sniper & Taker Delta Burst (PF 30.74 & PF 29.81 Titans)
            mean_vol_15 = np.mean(vols_15[-11:-1]) + 1e-9
            norm_accel = accel / mean_vol_15
            norm_vel = delta_velocity / mean_vol_15
            self.strategy_pool["CVD_ACCEL_SNIPER"].proximity_pct = round(max(-100.0, min(120.0, -norm_accel * 120.0)), 1)
            self.strategy_pool["TAKER_DELTA_BURST"].proximity_pct = round(max(-100.0, min(120.0, (-norm_vel - norm_accel) * 60.0)), 1)
            # Prop Shield VWAS Session
            vwas_diff_pct = ((vwas_20ma.iloc[-2] - spread.iloc[-2]) / (vwas_20ma.iloc[-2] + 1e-9)) * 100.0 if not pd.isna(vwas_20ma.iloc[-2]) else 0.0
            self.strategy_pool["PROP_VWAS"].proximity_pct = round(max(-100.0, min(120.0, vwas_diff_pct)), 1)
            # Global CVD Divergence (30-bar swing high failure)
            if bar_high > prev_h_30:
                cvd_ratio = curr_cvd_30 / (prev_cvd_30 + 1e-9) if prev_cvd_30 > 0 else 1.0
                if cvd_ratio < 0.70:
                    self.strategy_pool["GLOBAL_CVD"].proximity_pct = round(100.0 + (0.70 - cvd_ratio) * 100.0, 1)
                else:
                    self.strategy_pool["GLOBAL_CVD"].proximity_pct = round((1.0 - cvd_ratio) * 100.0, 1)
            else:
                dist_to_peak = (bar_high / (prev_h_30 + 1e-9) - 1.0) * 100.0
                self.strategy_pool["GLOBAL_CVD"].proximity_pct = round(max(-100.0, min(90.0, dist_to_peak * 20.0)), 1)
            # Apex AVWAP Confluence Master
            vwap_4h_dist_pct = ((bar_high / (vwap_4h_val + 1e-9) - 1.0) * 100.0)
            prox_avwap = max(0.0, min(100.0, (1.0 - abs(vwap_4h_dist_pct) / 0.50) * 100.0))
            if sig_apex_conf:
                self.strategy_pool["APEX_CONF"].proximity_pct = 100.0
            else:
                self.strategy_pool["APEX_CONF"].proximity_pct = round(min(prox_avwap, max(-50.0, vwas_diff_pct)), 1)

        # OBI Round Number Sweep ($2.50 Major vs $1.00 Round)
        dist_25 = abs(current_price - round(current_price / 2.5) * 2.5)
        dist_10 = abs(current_price - round(current_price / 1.0) * 1.0)
        obi_prox_25 = (0.25 - dist_25) / 0.25 * 100.0 if upper_wick > bar_body else -20.0
        obi_prox_10 = (0.20 - dist_10) / 0.20 * 100.0 if upper_wick > bar_body else -20.0
        self.strategy_pool["OBI_ROUND_25"].proximity_pct = round(max(-100.0, min(120.0, obi_prox_25)), 1)
        self.strategy_pool["OBI_ROUND_1"].proximity_pct = round(max(-100.0, min(120.0, obi_prox_10)), 1)

        sig_obi_25 = bool(dist_25 <= 0.20 and upper_wick >= bar_body * 1.2 and bar_close < bar_open)
        sig_obi_1 = bool(dist_10 <= 0.15 and upper_wick >= bar_body * 1.1 and bar_close < bar_open)

        # --- BETA: LONG FUNNEL (mirror of short funnel) ---
        lower_wick = min(bar_open, bar_close) - bar_low
        lookback_low = float(df_1m["low"].iloc[-62:-2].min())
        is_bull_reject = bool((lower_wick >= bar_body * 1.05) and (bar_close > bar_open))
        is_bull_engulf = bool((bar_close > bar_open) and ((bar_body / (bar_range + 1e-9)) > 0.55) and (bar_close > prev_close))
        l_candle = bool(is_bull_reject or is_bull_engulf)
        l_sweep = bool(bar_low <= (lookback_low * 1.008) or bar_close <= (lookback_low * 1.010))
        l_volume = bool(self.funnel_volume_ok)
        l_flow = bool(bb_pct_b.iloc[-2] >= 0.05 and cmf_15m.iloc[-2] >= -0.08)
        self.funnel_long_score = int(sum([l_candle, l_sweep, l_volume, l_flow]))
        long_strat = self.strategy_pool[LONG_STRAT_KEY]
        long_strat.proximity_pct = float(self.funnel_long_score * 25.0) if self.macro_bull_pass else -100.0

        if self.macro_bull_pass:
            any_short_open = any(s.occupied and s.side == "short" for s in self.slots.values())
            now_l = time.time()
            last_entry_l = max([s.entry_time for s in self.slots.values() if s.occupied] or [0.0])
            if (self.funnel_long_score >= 2 and not any_short_open and not long_strat.in_position
                    and long_strat.enabled and not long_strat.is_paused
                    and (now_l - long_strat.last_exit_time) >= 900 and (now_l - last_entry_l) >= 10.0):
                free = [s for s in self.slots.values() if not s.occupied]
                if free:
                    free.sort(key=lambda s: -s.tier)  # prefer smallest-budget (T3) slot for beta longs
                    tgt = free[0]
                    recent_low = float(df_1m["low"].iloc[-15:].min())
                    anchor_low = min(lookback_low, bar_low, recent_low)
                    dash_logger.info(f"🐂 [BETA LONG DISPATCH {self.funnel_long_score}/4] Leasing [SLOT-{tgt.slot_no:02d}] to [{LONG_STRAT_KEY}] @ 1x")
                    asyncio.create_task(self.allocate_and_enter_long(tgt.slot_no, current_price, anchor_low))
            return  # bullish regime: never open shorts

        # --- DISPATCH TO SOVEREIGN SLOTS ---
        if not self.macro_pass:
            return

        recent_15m_high = df_1m["high"].iloc[-15:].max() if len(df_1m) >= 15 else lookback_high
        anchor_high = max(lookback_high, bar_high) if not pd.isna(lookback_high) else recent_15m_high

        # 1. Check Scale-In for Stage 1 Probes across active slots
        # Mandatory Rule: "only if it pass strict allow full if not above 90 and not below 50"
        for s in self.slots.values():
            if s.occupied and s.scale_stage == 1 and s.active_strat_key:
                strat = self.strategy_pool[s.active_strat_key]
                if self.funnel_pass_strict and (50.0 <= strat.proximity_pct <= 90.0):
                    dash_logger.info(f"🚀 [SCALE-IN TRIGGERED: SLOT-{s.slot_no:02d} | {strat.key}] Strict 4-4 confirmed & Proximity +{strat.proximity_pct:.0f}% in [50%, 90%]. Upgrading from 1x Probe to Full {s.max_lev:.0f}x Leverage!")
                    asyncio.create_task(self.scale_in_slot(s.slot_no, current_price, anchor_high))

        # 2. Collect Valid Strategy Triggers: Strict 4-4 (Full Lev Eligible) or Relaxed >= 2/4 (1x Probe Only)
        triggers = []
        # Microstructure Round-Number sweeps (self-contained order-book sweeps)
        if not self.strategy_pool["OBI_ROUND_25"].in_position and sig_obi_25:
            triggers.append("OBI_ROUND_25")
        if not self.strategy_pool["OBI_ROUND_1"].in_position and sig_obi_1:
            triggers.append("OBI_ROUND_1")

        # All other strategies trigger if strict 4-4 OR relaxed (>= 2/4) passes
        if self.funnel_pass_strict or self.funnel_pass_relaxed:
            # === Tier 1 Snipers (5x Dedicated Leverage | 5.0% Budget) ===
            if not self.strategy_pool["CVD_ACCEL_SNIPER"].in_position and sig_cvd_accel:
                triggers.append("CVD_ACCEL_SNIPER")
            if not self.strategy_pool["TAKER_DELTA_BURST"].in_position and sig_taker_delta:
                triggers.append("TAKER_DELTA_BURST")
            if not self.strategy_pool["MFI_STOCH"].in_position and sig_mfi_stoch:
                triggers.append("MFI_STOCH")
            if not self.strategy_pool["FT_SNIPER"].in_position and sig_ft:
                triggers.append("FT_SNIPER")
            if not self.strategy_pool["CMO_SNIPER"].in_position and sig_cmo:
                triggers.append("CMO_SNIPER")
            if not self.strategy_pool["FT_STOCH"].in_position and sig_ft_stoch:
                triggers.append("FT_STOCH")
            if not self.strategy_pool["HILBERT_CREST"].in_position and sig_hilbert:
                triggers.append("HILBERT_CREST")

            # === Tier 2 Swings (4x Dedicated Leverage | 4.0% Budget) ===
            if not self.strategy_pool["HYBRID_CMO_RIBBON"].in_position and (sig_cmo_vol and sig_ribbon):
                triggers.append("HYBRID_CMO_RIBBON")
            if not self.strategy_pool["HYBRID_WAV_RIBBON"].in_position and (sig_wavelet and sig_ribbon):
                triggers.append("HYBRID_WAV_RIBBON")
            if not self.strategy_pool["CARTER_SQZ"].in_position and sig_sqz:
                triggers.append("CARTER_SQZ")
            if not self.strategy_pool["ELDER_RAY"].in_position and sig_elder:
                triggers.append("ELDER_RAY")
            if not self.strategy_pool["MOM_PPO"].in_position and sig_ppo:
                triggers.append("MOM_PPO")
            if not self.strategy_pool["GLOBAL_CVD"].in_position and sig_global_cvd:
                triggers.append("GLOBAL_CVD")
            if not self.strategy_pool["FRACTAL_WAV"].in_position and sig_fractal_wav:
                triggers.append("FRACTAL_WAV")

            # === Tier 3 Runners (3x Dedicated Leverage | 3.5% Budget) ===
            if not self.strategy_pool["CYCLE_DPO"].in_position and sig_dpo:
                triggers.append("CYCLE_DPO")
            if not self.strategy_pool["CMO_VOLBAND"].in_position and sig_cmo_vol:
                triggers.append("CMO_VOLBAND")
            if not self.strategy_pool["WAVELET_OSC"].in_position and sig_wavelet:
                triggers.append("WAVELET_OSC")
            if not self.strategy_pool["TREND_KST"].in_position and sig_kst:
                triggers.append("TREND_KST")
            if not self.strategy_pool["PROP_VWAS"].in_position and sig_vwas:
                triggers.append("PROP_VWAS")
            if not self.strategy_pool["APEX_CONF"].in_position and sig_apex_conf:
                triggers.append("APEX_CONF")

        now = time.time()
        occupied_count = len([s for s in self.slots.values() if s.occupied])
        last_any_entry = max([s.entry_time for s in self.slots.values() if s.occupied] or [0.0])
        entry_pacing_active = (now - last_any_entry) < 10.0

        # Enforce 10-Slot Hard Ceiling -> Queue in Waiting List
        if occupied_count >= 10:
            for strat_key in triggers:
                if not any(item['strat'] == strat_key for item in self.waiting_queue):
                    self.waiting_queue.append({'strat': strat_key, 'time': now, 'price': current_price})
                    dash_logger.info(f"📋 [WAITING LIST] All 10 Sovereign Slots Occupied! Strategy [{strat_key}] queued.")
            return

        # Check Waiting Queue if a slot is free
        if self.waiting_queue and occupied_count < 10 and not entry_pacing_active:
            queued_item = self.waiting_queue.pop(0)
            q_key = queued_item['strat']
            q_strat = self.strategy_pool[q_key]
            if 0.0 <= q_strat.proximity_pct <= 90.0:
                dash_logger.info(f"✨ [WAITING QUEUE APPROVED] Slot free! Queued [{q_key}] verified in Strike Zone (+{q_strat.proximity_pct:.0f}%). Entering!")
                triggers = [q_key]
            else:
                dash_logger.info(f"🚫 [WAITING QUEUE DENIED] Queued [{q_key}] expired/exhausted (Proximity: {q_strat.proximity_pct:+.1f}%). Cancelled.")
                triggers = [k for k in triggers if k != q_key]

        # Dispatch highest conviction strategy to available slot matching tier (Loop to prevent Head-of-Line Blocking)
        if triggers and not entry_pacing_active and occupied_count < 10:
            triggers.sort(key=lambda k: self.strategy_pool[k].weight, reverse=True)
            for chosen_strat_key in triggers:
                chosen_strat = self.strategy_pool[chosen_strat_key]
                # Pre-filter to avoid picking exhausted signals or strategies currently in cooldown
                if chosen_strat.in_position or (now - chosen_strat.last_exit_time < 900):
                    continue
                if chosen_strat.proximity_pct > 90.0 or chosen_strat.proximity_pct < 0.0:
                    continue

                # Tier Waterfall Selection Rule (User Mandate):
                # High tier if full slot can use lower tier, but lower tier cant use higher tier slot.
                # If higher tier uses lower tier they need to follow the budget and leverage there.
                # - Tier 1: checks Tier 1 (Slots 1-3), then Tier 2 (Slots 4-6), then Tier 3 (Slots 7-10).
                # - Tier 2: checks Tier 2 (Slots 4-6), then Tier 3 (Slots 7-10). (Never Tier 1).
                # - Tier 3: checks Tier 3 (Slots 7-10) only. (Never Tier 1 or Tier 2).
                target_slot = None
                eligible_tiers = [t for t in [1, 2, 3] if t >= chosen_strat.tier]
                for t in eligible_tiers:
                    free_in_tier = [s for s in self.slots.values() if not s.occupied and s.tier == t]
                    if free_in_tier:
                        target_slot = free_in_tier[0]
                        break

                if target_slot:
                    funnel_mode_str = "STRICT 4-4 (Full Lev Eligible)" if self.funnel_pass_strict else "RELAXED (1x Probe Only)"
                    tier_note = ""
                    if target_slot.tier > chosen_strat.tier:
                        tier_note = f" (Spillover from T{chosen_strat.tier} -> T{target_slot.tier} slot: using dedicated {target_slot.budget_pct*100:.1f}% budget @ {target_slot.max_lev:.0f}x lev)"
                    dash_logger.info(f"🎯 [SOVEREIGN DISPATCH: {funnel_mode_str}] Leasing [SLOT-{target_slot.slot_no:02d} | T{target_slot.tier} {target_slot.max_lev:.0f}x] to Strategy [{chosen_strat_key}] (Weight: {chosen_strat.weight}, 1Y WR: {chosen_strat.win_rate}%){tier_note}.")
                    asyncio.create_task(self.allocate_and_enter(target_slot.slot_no, chosen_strat_key, current_price, anchor_high, is_strict=self.funnel_pass_strict))
                    break
        elif triggers and entry_pacing_active:
            dash_logger.info(f"⏳ [ENTRY PACING] {len(triggers)} strike signals ready, pacing entry ({10.0 - (now - last_any_entry):.1f}s left).")

    async def scale_in_slot(self, slot_no: int, current_price: float, lookback_high: float):
        """Expands 1x probe position of physical slot to full dedicated leverage (3x, 4x, or 5x)."""
        slot = self.slots[slot_no]
        if not slot.occupied or slot.scale_stage != 1 or not slot.active_strat_key:
            return

        strat = self.strategy_pool[slot.active_strat_key]

        if strat.reduced:
            dash_logger.info(f"🛡️  [SCALE-IN BLOCKED: SLOT-{slot.slot_no:02d} | {strat.key}] Strategy in REDUCED 1x probe mode. Scale-in disallowed.")
            return

        # Enforce Rule: "only if it pass strict allow full if not above 90 and not below 50"
        if not self.funnel_pass_strict:
            dash_logger.info(f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] Waiting for Strict 4-4 Funnel confirmation.")
            return
        if not (50.0 <= strat.proximity_pct <= 90.0):
            dash_logger.info(f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] Proximity ({strat.proximity_pct:+.1f}%) outside [50%, 90%].")
            return

        now = time.time()

        # Dedicated Slot Margin Budget (10.0% fixed per slot)
        allocated_margin = round(self.account_equity * slot.budget_pct, 2)

        usable_margin = allocated_margin if self.dry_run else min(allocated_margin, max(0.0, self.free_margin - 1.0))
        full_target_notional = round(usable_margin * slot.max_lev, 2)
        full_target_qty = max(0.1, round(full_target_notional / (current_price + 1e-9), 1))

        additional_qty = round(full_target_qty - slot.size, 1)
        if additional_qty <= 0:
            slot.scale_stage = 2
            return

        # Portfolio Risk Cap on Scale-In
        current_combined_risk = sum(s.size * s.sl_dist for s in self.slots.values() if s.occupied)
        max_combined_risk = self.account_equity * MAX_COMBINED_RISK_PCT
        if (current_combined_risk + (additional_qty * slot.sl_dist)) > max_combined_risk:
            dash_logger.info(f"🛑 [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] Combined stop risk would exceed {MAX_COMBINED_RISK_PCT*100:.1f}% cap (${max_combined_risk:.2f}).")
            return

        add_notional = round(additional_qty * current_price, 2)
        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🚀 [STAGE 2 SCALE-IN: SLOT-{slot.slot_no:02d}] >>> [{strat.key}] ({strat.name}) <<<")
        dash_logger.info(f"   Adding +{additional_qty} SOL (${add_notional:,.2f}) -> Total {full_target_qty} SOL ({slot.max_lev:.0f}x Dedicated Leverage)")
        dash_logger.info("**************************************************************************")

        if not self.dry_run:
            try:
                await self.exchange.create_order(self.market, "market", "sell", additional_qty, params={"reduceOnly": False})
            except Exception as e:
                logger.error(f"Stage 2 scale-in order error: {e}")
                return

        slot.entry_price = round(((slot.entry_price * slot.size) + (current_price * additional_qty)) / full_target_qty, 2)
        slot.size = full_target_qty
        slot.scale_stage = 2
        slot.tp1_price = round(slot.entry_price - (strat.tp1_r * slot.sl_dist), 2)
        slot.tp2_price = round(slot.entry_price - (strat.tp2_r * slot.sl_dist), 2)
        await self.arm_slot_exchange_stop(slot)
        await self.rearm_exchange_master_stop_loss()
        self.save_statistics()

    async def allocate_and_enter(self, slot_no: int, strat_key: str, current_price: float, lookback_high: float, is_strict: bool = False):
        """Leases physical slot to strategy, setting isolated position size by slot's budget & leverage."""
        slot = self.slots[slot_no]
        strat = self.strategy_pool[strat_key]
        now = time.time()

        if slot.occupied or strat.in_position:
            return
        if strat_key == LONG_STRAT_KEY:
            return
        if any(s.occupied and s.side == "long" for s in self.slots.values()):
            dash_logger.info(f"🐂 [{strat_key}] Short blocked: BETA long position open (no hedged netting).")
            return

        # 1. Strategy Disabled / Pause Check
        if not strat.enabled:
            dash_logger.info(f"🚫 [{strat_key}] Entry Blocked: Strategy is DISABLED by walk-forward safety audit.")
            return
        if strat.is_paused:
            rem_pause = max(0.0, strat.paused_until - now)
            dash_logger.info(f"⏸️  [{strat_key}] Entry Blocked: Strategy in LOSING STREAK PAUSE ({rem_pause/3600.0:.1f}h remaining).")
            return

        # 2. Daily Loss Limit Check
        current_utc_date = time.strftime("%Y-%m-%d", time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0

        daily_loss_limit = self.account_equity * DAILY_LOSS_LIMIT_PCT
        if self.daily_realized_pnl <= -daily_loss_limit:
            dash_logger.info(f"🛑 [DAILY LOSS LIMIT HIT] Today's loss (${self.daily_realized_pnl:+.2f}) reached -{DAILY_LOSS_LIMIT_PCT*100:.1f}% equity limit (-${daily_loss_limit:.2f}). Blocking entry for [{strat_key}].")
            return

        if strat.proximity_pct > 90.0:
            dash_logger.info(f"🛑 [{strat_key}] Entry Blocked: Signal exhausted (+{strat.proximity_pct:.0f}% > 90%).")
            return
        if now - strat.last_exit_time < 900:
            return

        # Dedicated Slot Margin Budget (10.0% fixed per slot)
        allocated_margin = round(self.account_equity * slot.budget_pct, 2)
        budget_share = slot.budget_pct

        min_breathing_room = max(0.60, 1.2 * self.macro_atr_1h)
        raw_sl_dist = max(min_breathing_room, lookback_high - current_price + (0.25 * self.macro_atr_1h))
        safe_sl_dist = round(min(raw_sl_dist, 3.0 * self.macro_atr_1h), 2)
        sl_price = round(current_price + safe_sl_dist, 2)

        # 3. Stop Clustering Check (Domino Stop Prevention)
        cluster_band = STOP_CLUSTER_ATR_FRAC * self.macro_atr_1h
        clustered_slots = [s for s in self.slots.values() if s.occupied and abs(s.sl_price - sl_price) <= cluster_band]
        if len(clustered_slots) >= MAX_STOPS_PER_CLUSTER:
            dash_logger.info(f"🛑 [STOP CLUSTER REJECT] {len(clustered_slots)} slots already have stops clustered within +/-${cluster_band:.2f} of ${sl_price:.2f}. Blocking [{strat_key}] to prevent domino stops.")
            return

        # Sizing determination:
        # If strategy is reduced: probe 1x only (never scale in)
        # Strict 4-4: stage 2 (full dedicated leverage)
        # Relaxed: stage 1 (1x probe)
        if strat.reduced:
            effective_lev = 1.0
            stage_num = 1
            stage_name = "Stage 1 (1x Reduced Risk Probe)"
        elif is_strict and (50.0 <= strat.proximity_pct <= 90.0):
            effective_lev = slot.max_lev
            stage_num = 2
            stage_name = f"Stage 2 ({slot.max_lev:.0f}x Full Dedicated Leverage)"
        else:
            effective_lev = 1.0
            stage_num = 1
            stage_name = "Stage 1 (1x Real Sizing)"

        # Available margin safety check: Never exceed real free margin on exchange
        if not self.dry_run and self.free_margin < 2.0:
            dash_logger.info(f"⏸️ [INSUFFICIENT FREE MARGIN] Free margin on exchange (${self.free_margin:.2f}) < $2.00 buffer. Holding [{strat_key}] for open trades to exit/TP.")
            return

        usable_margin = allocated_margin if self.dry_run else min(allocated_margin, max(0.0, self.free_margin - 1.0))
        target_notional = round(usable_margin * effective_lev, 2)
        target_qty = max(0.1, round(target_notional / (current_price + 1e-9), 1))

        if target_qty <= 0:
            return

        # 4. Per-Trade Stop Risk Cap (<= 1.5% equity)
        max_trade_risk = self.account_equity * MAX_TRADE_RISK_PCT
        if (target_qty * safe_sl_dist) > max_trade_risk:
            capped_qty = max(0.1, round(max_trade_risk / (safe_sl_dist + 1e-9), 1))
            if capped_qty < target_qty:
                dash_logger.info(f"🛡️  [TRADE RISK CAP: {strat_key}] Downsizing {target_qty} -> {capped_qty} SOL to cap stop risk to ${max_trade_risk:.2f} ({MAX_TRADE_RISK_PCT*100:.1f}% equity).")
                target_qty = capped_qty

        # 5. Combined Portfolio Stop Risk Cap (<= 5.0% equity)
        current_combined_risk = sum(s.size * s.sl_dist for s in self.slots.values() if s.occupied)
        trade_stop_risk = target_qty * safe_sl_dist
        max_combined_risk = self.account_equity * MAX_COMBINED_RISK_PCT
        if (current_combined_risk + trade_stop_risk) > max_combined_risk:
            remaining_risk_budget = max_combined_risk - current_combined_risk
            if remaining_risk_budget < (0.1 * safe_sl_dist):
                dash_logger.info(f"🛑 [PORTFOLIO RISK CAP] Combined stop risk (${current_combined_risk + trade_stop_risk:.2f}) exceeds {MAX_COMBINED_RISK_PCT*100:.1f}% equity cap (${max_combined_risk:.2f}). Holding [{strat_key}].")
                return
            capped_qty = round(remaining_risk_budget / (safe_sl_dist + 1e-9), 1)
            if capped_qty >= 0.1:
                dash_logger.info(f"🛡️  [PORTFOLIO RISK CAP: {strat_key}] Downsizing {target_qty} -> {capped_qty} SOL to fit under combined stop risk cap (${max_combined_risk:.2f}).")
                target_qty = capped_qty
            else:
                dash_logger.info(f"🛑 [PORTFOLIO RISK CAP] Insufficient risk budget for min 0.1 SOL order. Holding [{strat_key}].")
                return

        target_notional = round(target_qty * current_price, 2)
        # 1x margin computed using 5x leverage of the market (self.base_leverage)
        effective_margin_lev = self.base_leverage if stage_num == 1 else effective_lev
        margin_required = round(target_notional / effective_margin_lev, 2)

        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🚨 [ENTRY TRIGGERED: {stage_name}] >>> [SLOT-{slot.slot_no:02d} | T{slot.tier} {slot.max_lev:.0f}x] -> [{strat_key}] ({strat.name}) <<<")
        dash_logger.info(f"   Size: {target_qty} SOL (${target_notional:,.2f} Notional | ${margin_required:,.2f} Margin @ {effective_margin_lev:.0f}x Market Lev) | Entry: ${current_price:.2f}")
        dash_logger.info(f"   Slot Budget: {budget_share*100:.1f}% (${allocated_margin:,.2f}) | SL: ${sl_price:.2f} (-${safe_sl_dist:.2f})")
        dash_logger.info(f"   Targets: TP1 (+{strat.tp1_r}R) | TP2 (+{strat.tp2_r}R) | BE Trigger (+{strat.be_r}R)")
        dash_logger.info("**************************************************************************")

        order_id = f"paper-{int(now)}"
        if not self.dry_run:
            try:
                order = await self.exchange.create_order(self.market, "market", "sell", target_qty, params={"reduceOnly": False})
                order_id = order.get("id")
            except Exception as e:
                logger.error(f"Error executing entry order for [SLOT-{slot.slot_no:02d} | {strat_key}]: {e}")
                return

        # Occupy physical slot
        slot.occupied = True
        slot.active_strat_key = strat_key
        slot.entry_price = current_price
        slot.sl_price = sl_price
        slot.sl_dist = safe_sl_dist
        slot.tp1_price = round(current_price - (strat.tp1_r * safe_sl_dist), 2)
        slot.tp2_price = round(current_price - (strat.tp2_r * safe_sl_dist), 2)
        slot.size = target_qty
        slot.entry_time = now
        slot.tp1_hit = False
        slot.be_active = False
        slot.scale_stage = stage_num
        slot.order_id = order_id

        # Mark strategy as active in this slot
        strat.current_slot_no = slot.slot_no
        await self.arm_slot_exchange_stop(slot)
        await self.rearm_exchange_master_stop_loss()
        self.save_statistics()

    async def allocate_and_enter_long(self, slot_no: int, current_price: float, lookback_low: float):
        """BETA: open a LONG in this slot. Always 1x notional (= slot budget), never scales in."""
        slot = self.slots[slot_no]
        strat = self.strategy_pool[LONG_STRAT_KEY]
        now = time.time()
        if slot.occupied or strat.in_position or not strat.enabled or strat.is_paused:
            return
        if any(s.occupied and s.side == "short" for s in self.slots.values()):
            return

        utc_d = time.strftime("%Y-%m-%d", time.gmtime())
        if self.daily_pnl_date != utc_d:
            self.daily_pnl_date = utc_d
            self.daily_realized_pnl = 0.0
        if self.daily_realized_pnl <= -(self.account_equity * DAILY_LOSS_LIMIT_PCT):
            dash_logger.info(f"🛑 [DAILY LOSS LIMIT] Blocking BETA long.")
            return
        if not self.dry_run and self.free_margin < 2.0:
            return

        min_breathing_room = max(0.60, 1.2 * self.macro_atr_1h)
        raw_sl_dist = max(min_breathing_room, current_price - lookback_low + (0.25 * self.macro_atr_1h))
        safe_sl_dist = round(min(raw_sl_dist, 3.0 * self.macro_atr_1h), 2)
        sl_price = round(current_price - safe_sl_dist, 2)

        cluster_band = STOP_CLUSTER_ATR_FRAC * self.macro_atr_1h
        if len([s for s in self.slots.values() if s.occupied and abs(s.sl_price - sl_price) <= cluster_band]) >= MAX_STOPS_PER_CLUSTER:
            dash_logger.info(f"🛑 [STOP CLUSTER REJECT] BETA long blocked near SL ${sl_price:.2f}.")
            return

        allocated_margin = round(self.account_equity * slot.budget_pct, 2)
        usable_margin = allocated_margin if self.dry_run else min(allocated_margin, max(0.0, self.free_margin - 1.0))
        target_qty = max(0.1, round((usable_margin * 1.0) / (current_price + 1e-9), 1))   # ALWAYS 1x

        max_trade_risk = self.account_equity * MAX_TRADE_RISK_PCT
        if target_qty * safe_sl_dist > max_trade_risk:
            target_qty = max(0.1, round(max_trade_risk / (safe_sl_dist + 1e-9), 1))
        cur_risk = sum(s.size * s.sl_dist for s in self.slots.values() if s.occupied)
        max_comb = self.account_equity * MAX_COMBINED_RISK_PCT
        if cur_risk + target_qty * safe_sl_dist > max_comb:
            target_qty = round((max_comb - cur_risk) / (safe_sl_dist + 1e-9), 1)
            if target_qty < 0.1:
                dash_logger.info("🛑 [PORTFOLIO RISK CAP] BETA long blocked.")
                return

        notional = round(target_qty * current_price, 2)
        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🐂 [BETA LONG ENTRY 1x] >>> [SLOT-{slot.slot_no:02d}] -> [{LONG_STRAT_KEY}] <<<")
        dash_logger.info(f"   Size: {target_qty} SOL (${notional:,.2f} Notional, 1x) | Entry: ${current_price:.2f} | SL: ${sl_price:.2f} (-${safe_sl_dist:.2f})")
        dash_logger.info(f"   Targets: TP1 (+{strat.tp1_r}R) ${current_price + strat.tp1_r*safe_sl_dist:.2f} | TP2 (+{strat.tp2_r}R) ${current_price + strat.tp2_r*safe_sl_dist:.2f}")
        dash_logger.info("**************************************************************************")

        order_id = f"paper-long-{int(now)}"
        if not self.dry_run:
            try:
                order = await self.exchange.create_order(self.market, "market", "buy", target_qty, params={"reduceOnly": False})
                order_id = order.get("id")
            except Exception as e:
                logger.error(f"Error executing BETA long entry [SLOT-{slot.slot_no:02d}]: {e}")
                return

        slot.occupied = True
        slot.side = "long"
        slot.active_strat_key = LONG_STRAT_KEY
        slot.entry_price = current_price
        slot.sl_price = sl_price
        slot.sl_dist = safe_sl_dist
        slot.tp1_price = round(current_price + strat.tp1_r * safe_sl_dist, 2)
        slot.tp2_price = round(current_price + strat.tp2_r * safe_sl_dist, 2)
        slot.size = target_qty
        slot.entry_time = now
        slot.tp1_hit = False
        slot.be_active = False
        slot.scale_stage = 1
        slot.order_id = order_id
        strat.current_slot_no = slot.slot_no
        await self.arm_slot_exchange_stop(slot)
        self.save_statistics()

    async def handle_socket_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        """Handles incoming IPC control commands from cmd_close.py / tmux shortcuts."""
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=3.0)
            if line:
                action_data = json.loads(line.decode("utf-8").strip())
                resp = await self.process_control_action(action_data)
                writer.write(json.dumps(resp).encode("utf-8") + b"\n")
                await writer.drain()
        except Exception as e:
            logger.error(f"Error handling control socket client: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def process_control_action(self, action_data: dict) -> dict:
        """Executes manual trade close actions (slot 1-10 or full broker flatten)."""
        action = action_data.get("action")
        force = bool(action_data.get("force", False))

        # Destructive actions require double-tap confirmation within 3.0s
        if action in ("close_broker", "clear_stats", "reset_stats", "clear"):
            now = time.time()
            if not force:
                if self.last_confirm_action != action or (now - self.last_confirm_time) > CONFIRM_WINDOW_SECS:
                    self.last_confirm_action = action
                    self.last_confirm_time = now
                    action_desc = "CLOSE ALL BROKER POSITIONS" if action == "close_broker" else "RESET ALL BOT STATISTICS"
                    key_hint = "[B] / [X]" if action == "close_broker" else "[R]"
                    dash_logger.info(f"⚠️  [CONFIRMATION REQUIRED] Press {key_hint} again within {CONFIRM_WINDOW_SECS:.0f}s to confirm {action_desc}!")
                    return {"status": "pending_confirmation", "message": f"Press {key_hint} again within {CONFIRM_WINDOW_SECS:.0f}s to confirm"}
            self.last_confirm_action = None
            self.last_confirm_time = 0.0

        if action == "close_slot":
            slot_no = action_data.get("slot")
            if slot_no not in self.slots:
                return {"status": "error", "message": f"Slot {slot_no} does not exist (valid 1-10)"}
            slot = self.slots[slot_no]
            if not slot.occupied or not slot.active_strat_key:
                dash_logger.info(f"ℹ️  [SHORTCUT] Slot {slot_no} is already empty / STANDBY LIQUID.")
                return {"status": "noop", "message": f"Slot {slot_no} is already empty"}
            strat_key = slot.active_strat_key
            dash_logger.info(f"⌨️  [SHORTCUT TRIGGERED] Closing [SLOT-{slot_no:02d} | {strat_key}] via shortcut...")
            await self.close_slot(slot, reason=f"SHORTCUT_CLOSE_SLOT_{slot_no}")
            await self.rearm_exchange_master_stop_loss()
            return {"status": "ok", "message": f"Slot {slot_no} ({strat_key}) closed successfully"}

        elif action == "close_broker":
            dash_logger.info("🚨 [SHORTCUT TRIGGERED] Closing ALL slots & broker positions via shortcut...")
            await self.close_all_broker_positions(reason="SHORTCUT_BROKER_CLOSE")
            return {"status": "ok", "message": "All slots and broker positions closed successfully"}

        elif action in ("clear_stats", "reset_stats", "clear"):
            dash_logger.info("✨ [SHORTCUT TRIGGERED] Resetting all bot & strategy statistics...")
            await self.clear_statistics()
            return {"status": "ok", "message": "All bot and strategy statistics reset to zero successfully"}

        return {"status": "error", "message": f"Unknown action {action}"}

    async def clear_statistics(self):
        """Clears/resets all cumulative bot and per-strategy statistics to zero."""
        try:
            if os.path.exists(self.stats_file):
                bak_file = f"{self.stats_file}.bak.{int(time.time())}"
                shutil.copy2(self.stats_file, bak_file)
                dash_logger.info(f"💾 [STATS BACKUP] Created timestamped backup: {bak_file}")
        except Exception as e:
            logger.warning(f"Failed to create stats backup: {e}")

        self.total_realized_pnl = 0.0
        self.total_closed_trades = 0
        self.total_win_trades = 0
        self.daily_realized_pnl = 0.0
        for strat in self.strategy_pool.values():
            strat.live_closed_trades = 0
            strat.live_win_trades = 0
            strat.live_realized_pnl = 0.0
            strat.consec_losses = 0
            strat.paused_until = 0.0
        self.save_statistics()
        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info("✨ [STATISTICS CLEARED] Realized PnL ($0.00), Win Rate (0.0%), and All Strategy Stats Reset!")
        dash_logger.info("**************************************************************************")
        self.last_dash_time = 0.0
        self.render_terminal_dashboard()

    async def close_all_broker_positions(self, reason: str = "MANUAL_BROKER_CLOSE"):
        """Liquidates all active slots and eliminates any open broker contracts on Gate.io."""
        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info("🛑 [EMERGENCY CLOSE ALL] Closing all active slots and broker positions...")
        dash_logger.info("**************************************************************************")

        # 1. Close all occupied physical slots
        occupied_slots = [s for s in self.slots.values() if s.occupied]
        for s in occupied_slots:
            try:
                await self.close_slot(s, reason=reason)
            except Exception as e:
                logger.error(f"Error closing slot {s.slot_no}: {e}")

        # 2. Check for any remaining broker contracts (dust / manual / orphan)
        if not self.dry_run:
            try:
                live_positions = await self.exchange.fetch_positions([self.market])
                for p in live_positions:
                    if p.get("symbol") == self.market:
                        live_contracts = abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0))
                        if live_contracts > 0:
                            flat_side = "sell" if p.get("side") == "long" else "buy"
                            dash_logger.info(f"🧹 [BROKER FLATTEN] Market closing {live_contracts} residual {p.get('side')} contracts on Gate.io...")
                            await self.exchange.create_order(self.market, "market", flat_side, round(live_contracts, 1), params={"reduceOnly": True})
            except Exception as e:
                logger.error(f"Error flattening broker contracts: {e}")

            # 3. Cancel any pending conditional/master stop orders
            try:
                if self.master_stop_order_id:
                    await self.exchange.cancel_order(self.master_stop_order_id, self.market)
                await self.exchange.cancel_all_orders(self.market)
            except Exception as e:
                logger.warning(f"Error cancelling orders during broker close: {e}")

        self.master_stop_order_id = None
        self.master_stop_price = 0.0
        self.save_statistics()
        dash_logger.info("✅ [EMERGENCY CLOSE ALL] All slots & broker positions successfully closed!")

    async def check_cmd_file_queue(self):
        """Polls file-based command queue for CLI / external triggers."""
        cmd_file = "/root/v14-bot-beta/cmd_trigger.txt"
        if not os.path.exists(cmd_file):
            return
        try:
            with open(cmd_file, "r") as f:
                lines = f.readlines()
            os.remove(cmd_file)
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    await self.process_control_action(data)
                except Exception:
                    clean_line = line.lower().strip()
                    parts = clean_line.split()
                    if clean_line in ("clear", "reset", "stats", "cs", "clear stats", "reset stats", "clear_stats", "reset_stats"):
                        await self.process_control_action({"action": "clear_stats"})
                    elif len(parts) >= 2 and parts[0] == "close":
                        if parts[1] == "broker":
                            await self.process_control_action({"action": "close_broker"})
                        elif parts[1].isdigit():
                            await self.process_control_action({"action": "close_slot", "slot": int(parts[1])})
        except Exception as e:
            logger.error(f"Error checking command file queue: {e}")

    def setup_stdin_listener(self):
        """Sets up non-blocking terminal keyboard listener for Ctrl+Shift shortcuts."""
        if not sys.stdin.isatty() or termios is None or tty is None:
            return
        try:
            fd = sys.stdin.fileno()
            self.orig_term_attr = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            loop = asyncio.get_running_loop()
            loop.add_reader(fd, self.on_stdin_data)
            dash_logger.info("⌨️  [KEYBOARD SHORTCUTS ACTIVE] Listening on stdin (1-0: Close Slot | B/X x2: Close Broker | R x2/Ctrl+R: Clear Stats).")
        except Exception as e:
            logger.warning(f"Could not initialize raw stdin listener: {e}")

    def cleanup_stdin_listener(self):
        """Restores normal terminal canonical mode on exit."""
        if self.orig_term_attr is not None and termios is not None:
            try:
                loop = asyncio.get_running_loop()
                loop.remove_reader(sys.stdin.fileno())
            except Exception:
                pass
            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self.orig_term_attr)
                self.orig_term_attr = None
            except Exception:
                pass

    def on_stdin_data(self):
        """Callback when raw key bytes arrive on stdin."""
        try:
            raw_bytes = os.read(sys.stdin.fileno(), 1024)
            if not raw_bytes:
                return

            # Special terminal key codes for Ctrl+Shift+Number:
            # Ctrl+Shift+2 / Ctrl+@ / Ctrl+Space -> sends 0x00 (NUL)
            # Ctrl+Shift+6 / Ctrl+^ -> sends 0x1e (RS)
            # Ctrl+Shift+4 / Ctrl+$ -> sends 0x1c (FS)
            # Ctrl+Shift+5 / Ctrl+% -> sends 0x1d (GS)
            if bytes([0]) in raw_bytes:
                dash_logger.info("⌨️  [KEY TRIGGER] Ctrl+Shift+2 (0x00 NUL) -> Closing Slot 2")
                asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": 2}))
                return
            if bytes([30]) in raw_bytes:
                dash_logger.info("⌨️  [KEY TRIGGER] Ctrl+Shift+6 (0x1e RS) -> Closing Slot 6")
                asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": 6}))
                return
            if bytes([28]) in raw_bytes:
                dash_logger.info("⌨️  [KEY TRIGGER] Ctrl+Shift+4 (0x1c FS) -> Closing Slot 4")
                asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": 4}))
                return
            if bytes([29]) in raw_bytes:
                dash_logger.info("⌨️  [KEY TRIGGER] Ctrl+Shift+5 (0x1d GS) -> Closing Slot 5")
                asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": 5}))
                return

            # Special terminal key codes for Clear/Reset Statistics:
            # Ctrl+R -> sends 0x12 (18)
            # Ctrl+Shift+R or terminal CSI sequences
            CLEAR_STATS_SEQS = [
                bytes([18]),       # 0x12 Ctrl+R
                b"\x1b[114;5u",    # CSI u Ctrl+r
                b"\x1b[27;5;114~", # xterm Ctrl+r
                b"\x1b[114;6u",    # CSI u Ctrl+Shift+R
                b"\x1b[27;6;114~", # xterm Ctrl+Shift+R
            ]
            for seq in CLEAR_STATS_SEQS:
                if seq in raw_bytes:
                    dash_logger.info(f"⌨️  [KEY TRIGGER] Clear Stats Shortcut Detected ({seq!r})")
                    asyncio.create_task(self.process_control_action({"action": "clear_stats"}))
                    return

            # 1. CSI u & modifyOtherKeys escape sequences for closing individual slots 1-10
            CSI_SLOT_MAP = {
                b"[49;6u": 1, b"[50;6u": 2, b"[51;6u": 3, b"[52;6u": 4, b"[53;6u": 5,
                b"[54;6u": 6, b"[55;6u": 7, b"[56;6u": 8, b"[57;6u": 9, b"[48;6u": 10,
                b"[27;6;49~": 1, b"[27;6;50~": 2, b"[27;6;51~": 3, b"[27;6;52~": 4, b"[27;6;53~": 5,
                b"[27;6;54~": 6, b"[27;6;55~": 7, b"[27;6;56~": 8, b"[27;6;57~": 9, b"[27;6;48~": 10,
            }
            for seq, s_num in CSI_SLOT_MAP.items():
                if seq in raw_bytes:
                    dash_logger.info(f"⌨️  [KEY TRIGGER] CSI Slot Close: Slot {s_num}")
                    asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                    return

            # 2. Comprehensive Broker Close sequences across all terminal emulators:
            # - CSI u & xterm modifyOtherKeys: Ctrl+Shift+Backspace, Ctrl+Backspace, Shift+Backspace
            # - Windows Terminal / PuTTY / Linux: 0x17 (^W), 0x7f (DEL), 0x08 (^H), 0x1f (^_), , 
            # - Delete key: [3~, [3;5~ (Ctrl+Del), [3;6~ (Ctrl+Shift+Del), [3;2~ (Shift+Del)
            # - Control keys: 0x18 (^X), 0x0b (^K)
            BROKER_CLOSE_SEQS = [
                b"[127;6u", b"[8;6u",
                b"[27;6;127~", b"[27;6;8~",
                b"[127;5u", b"[8;5u",
                b"[27;5;127~", b"[27;5;8~",
                b"[127;2u", b"[8;2u",
                b"[27;2;127~", b"[27;2;8~",
                b"[3;6~", b"[3;5~", b"[3;2~", b"[3~",
                b"", b"",
                b"",  # Ctrl+Backspace on Windows Terminal, PuTTY, xterm, bash
                b"",  # Backspace (DEL)
                b"",  # Backspace (^H)
                b"",  # Ctrl+_ / Ctrl+/
                b"",  # Ctrl+X
                b"",  # Ctrl+K
            ]
            for seq in BROKER_CLOSE_SEQS:
                if seq in raw_bytes:
                    dash_logger.info(f"⌨️  [KEY TRIGGER] Broker Close Shortcut Detected (Byte sequence: {seq!r})")
                    asyncio.create_task(self.process_control_action({"action": "close_broker"}))
                    return

            # 3. Single-key shortcuts for quick emergency action:
            # 'b' or 'B' -> Close Broker
            # 'x' or 'X' -> Close Broker (Emergency Exit)
            # 'k' or 'K' -> Close Broker (Kill)
            if raw_bytes in (b"b", b"B", b"x", b"X", b"k", b"K"):
                dash_logger.info(f"⌨️  [KEY TRIGGER] Broker Close Single-Key: '{raw_bytes.decode('utf-8', errors='ignore')}'")
                asyncio.create_task(self.process_control_action({"action": "close_broker"}))
                return

            # 3b. Single-key shortcuts for Clear / Reset Statistics:
            # 'r' or 'R' -> Reset Stats (double-tap confirmed)
            if raw_bytes in (b"r", b"R"):
                key_char = raw_bytes.decode('utf-8', errors='ignore')
                dash_logger.info(f"⌨️  [KEY TRIGGER] Clear Stats Single-Key: '{key_char}'")
                asyncio.create_task(self.process_control_action({"action": "clear_stats"}))
                return

            # 4. Shifted number symbols fallback (! to ), Shift+1..Shift+0
            SHIFT_MAP = {
                b"!": 1, b"@": 2, b"#": 3, b"$": 4, b"%": 5,
                b"^": 6, b"&": 7, b"*": 8, b"(": 9, b")": 10
            }
            for sym, s_num in SHIFT_MAP.items():
                if sym in raw_bytes:
                    dash_logger.info(f"⌨️  [KEY TRIGGER] Shift-Number Slot Close: Slot {s_num}")
                    asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                    return

            # 5. Direct number keys (1-9, 0) for instant slot close
            DIRECT_NUM_MAP = {
                b"1": 1, b"2": 2, b"3": 3, b"4": 4, b"5": 5,
                b"6": 6, b"7": 7, b"8": 8, b"9": 9, b"0": 10
            }
            if raw_bytes in DIRECT_NUM_MAP:
                s_num = DIRECT_NUM_MAP[raw_bytes]
                dash_logger.info(f"⌨️  [KEY TRIGGER] Direct Number Slot Close: Slot {s_num}")
                asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                return

            # 6. Text command fallback (c1-c10, cb, close 1-10, close broker, panic, flat, kill, exit)
            try:
                text_in = raw_bytes.decode("utf-8", errors="ignore").strip().lower()
                if text_in in ("clear", "reset", "stats", "cs", "clear stats", "reset stats", "clear_stats", "reset_stats", "cls"):
                    dash_logger.info(f"⌨️  [KEY TRIGGER] Text Command Clear Stats: '{text_in}'")
                    asyncio.create_task(self.process_control_action({"action": "clear_stats"}))
                    return
                elif text_in in ("cb", "close broker", "panic", "flat", "kill", "exit"):
                    dash_logger.info(f"⌨️  [KEY TRIGGER] Text Command Broker Close: '{text_in}'")
                    asyncio.create_task(self.process_control_action({"action": "close_broker"}))
                elif text_in.startswith("c") and text_in[1:].isdigit():
                    s_num = int(text_in[1:])
                    if 1 <= s_num <= 10:
                        dash_logger.info(f"⌨️  [KEY TRIGGER] Text Command Slot Close: Slot {s_num}")
                        asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                elif text_in.startswith("close ") and text_in[6:].isdigit():
                    s_num = int(text_in[6:])
                    if 1 <= s_num <= 10:
                        dash_logger.info(f"⌨️  [KEY TRIGGER] Text Command Slot Close: Slot {s_num}")
                        asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
            except Exception:
                pass
        except Exception as e:
            logger.error(f"Error processing stdin keyboard input: {e}")

    async def run(self):
        dash_logger.info("Starting Multi-Timeframe WebSocket Feed on Gate.io...")
        self.setup_stdin_listener()
        last_1m_poll = 0.0

        try:
            while True:
                try:
                    await self.check_cmd_file_queue()
                    now = time.time()
                    # 1. Poll Multi-Timeframe Candlestick Data every 5s
                    if (now - last_1m_poll) >= 5.0:
                        last_1m_poll = now
                        ohlcv_1m = await self.exchange.fetch_ohlcv(self.market, "1m", limit=250)
                        df_1m = pd.DataFrame(ohlcv_1m, columns=["timestamp", "open", "high", "low", "close", "volume"])
                        ohlcv_5m = await self.exchange.fetch_ohlcv(self.market, "5m", limit=80)
                        df_5m = pd.DataFrame(ohlcv_5m, columns=["timestamp", "open", "high", "low", "close", "volume"])
                        ohlcv_15m = await self.exchange.fetch_ohlcv(self.market, "15m", limit=50)
                        df_15m = pd.DataFrame(ohlcv_15m, columns=["timestamp", "open", "high", "low", "close", "volume"])

                        self.current_price = float(df_1m["close"].iloc[-1])
                        await self.update_account_balance()
                        await self.update_macro_gates()
                        self.evaluate_and_route_signals(df_1m, df_5m, df_15m)
                        await self.reconcile_active_order_status()

                    # 2. WebSocket Real-Time Ticker for Tick Exits
                    ticker = await self.exchange.watch_ticker(self.market)
                    last_price = float(ticker.get("last", 0.0) or ticker.get("close", 0.0) or self.current_price)
                    if last_price > 0:
                        self.current_price = last_price

                    await self.manage_slot_exits(self.current_price)
                    self.render_terminal_dashboard()
                    await asyncio.sleep(0.5)

                except Exception as e:
                    logger.error(f"Main loop error: {e}")
                    await asyncio.sleep(2.0)
        finally:
            self.cleanup_stdin_listener()
            if self.cmd_server:
                try:
                    self.cmd_server.close()
                    await self.cmd_server.wait_closed()
                except Exception:
                    pass
            if os.path.exists(self.sock_path):
                try:
                    os.remove(self.sock_path)
                except Exception:
                    pass
            try:
                await self.exchange.close()
            except Exception:
                pass


async def main():
    engine = V14MultiSlotPortfolioEngine()
    try:
        await engine.init()
        await engine.run()
    except KeyboardInterrupt:
        dash_logger.info("Bot stopped by user.")
        engine.save_statistics()
    except Exception as e:
        logger.critical(f"Fatal error: {e}")
        engine.save_statistics()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
