"""
V14 APEX MULTI-SLOT PORTFOLIO ENGINE (REAL-TIME CONCURRENT PRODUCTION)
================================================================================
RELEASE: v14.5.1 (STRICT 4-4 FULL LEVERAGE & RELAXED 1x PROBE SCALE-IN ARCHITECTURE)
================================================================================
Architecture Principles:
1. FIXED SOVEREIGN PHYSICAL SLOTS (7 short + 1 long):
   - Slots hold the money and leverage — NOT the strategies!
   - Tier 1: Slot 1 = 5.0x | 30.0% tier budget
   - Tier 2: Slot 2 = 4.0x | 25.0% tier budget
   - Tier 3: Slot 3 = 3.0x | 20.0% tier budget
   - Tier 4: Slots 4-5 = 2.0x | 15.0% total (7.5% each)
   - Tier 5: Slots 6-7 = 1.0x | 10.0% total (5.0% each)
   - Long overlay: Slot 8 = 1x-2x | 20.0% notional, separate from shorts.
   - Strategy cap: at most 15 enabled strategies may lease the book.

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
   - If that tier or all slots are occupied, the signal enters the Waiting List Queue.
   - When a slot frees up, the queue verifies: is the signal STILL in the fresh strike zone (0% to 90%)?
     If past (< 0%) or exhausted (> 90%), it is cancelled and denied.
   - Dual-Trigger Fast Runner Scale-In: 1x Probe scales immediately into Full Leverage if momentum confirmed
     or if price violently spikes into profit (>= +0.40R).
"""

import os
import sys
import json
import time
import shutil
import asyncio
import inspect
import logging
import math
import re
from collections import deque
from pathlib import Path
from typing import Dict, Any, Iterable, List, Mapping, Optional
from dataclasses import dataclass, field
import numpy as np
import pandas as pd
import ccxt.pro as ccxtpro
import ccxt
import socket
import urllib.request
try:
    from live.telegram_alerts import TelegramAlerter
except Exception:
    TelegramAlerter = None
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

def _read_engine_version() -> str:
    """Read the release version from the repo's VERSION file.

    Keeping the banner tied to VERSION means the engine can never report a
    stale release after an updater hot-swap.
    """
    try:
        from pathlib import Path
        for candidate in (Path(__file__).resolve().parents[1] / "VERSION",
                          Path("/root/v14-bot/VERSION")):
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if value:
                    return value
    except Exception:
        pass
    return "v14.9.0"


def order_rejected(order: Any) -> bool:
    """Return True when an exchange order response indicates rejection."""
    if not isinstance(order, Mapping):
        return True
    status = str(order.get("status") or "").strip().lower()
    finish_as = str(
        order.get("finish_as") or order.get("finishAs") or ""
    ).strip().lower()
    if status in {"rejected", "canceled", "cancelled", "expired", "failed"}:
        return True
    if finish_as in {
        "rejected", "canceled", "cancelled", "failed",
        "reduce_only", "position_closed",
    }:
        return True
    if status in {"closed", "finished", "filled"}:
        return False
    error = order.get("error") or order.get("err_msg") or order.get("message")
    if error:
        return True
    code = order.get("code")
    if code is not None:
        try:
            return int(code) != 0
        except (TypeError, ValueError):
            return True
    return False


ENGINE_VERSION = _read_engine_version()
STATS_FILE = os.getenv("STATS_FILE", "/root/v14-bot/bot_statistics.json")

# Persistent trade lookup: exchange entry order_id -> slot trade record.
# Survives restarts so an orphaned exchange position can be re-associated
# with the slot that opened it.
TRADE_LOOKUP_FILE = os.getenv(
    "V14_TRADE_LOOKUP_FILE",
    str(Path(__file__).resolve().parent.parent / "trade_lookup.json"),
)

# Master config for main-slot budget/leverage (single source of truth per AGENTS.md).
# Falls back to hardcoded defaults if the file is missing or keys are absent.
MASTER_CONFIG_FILE = Path(__file__).resolve().parent.parent / "live" / "strategy_pool" / "master.json"


def _load_main_slot_config() -> dict:
    """Return {slot_no: {budget_pct, max_lev}} from master.json, with safe defaults."""
    defaults = {
        1: {"budget_pct": 10.0, "max_lev": 3.0},
        2: {"budget_pct": 30.0, "max_lev": 5.0},
    }
    try:
        if MASTER_CONFIG_FILE.is_file():
            data = json.loads(MASTER_CONFIG_FILE.read_text(encoding="utf-8"))
            slots = data.get("main_slots", {}) if isinstance(data, dict) else {}
            out = {}
            for key in ("slot_1", "slot_2"):
                entry = slots.get(key, {}) if isinstance(slots, dict) else {}
                if isinstance(entry, dict):
                    slot_no = 1 if key == "slot_1" else 2
                    out[slot_no] = {
                        "budget_pct": float(entry.get("budget_pct", defaults[slot_no]["budget_pct"])),
                        "max_lev": float(entry.get("max_lev", defaults[slot_no]["max_lev"])),
                    }
            if out:
                return out
    except (OSError, ValueError, TypeError):
        pass
    return defaults

MAIN_SLOT_CONFIG = _load_main_slot_config()

# Load config
# load_dotenv()
API_KEY = os.getenv("GATE_API_KEY", os.getenv("GATE_KEY", ""))
API_SECRET = os.getenv("GATE_API_SECRET", os.getenv("GATE_SECRET", ""))
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"
MARKET = os.getenv("MARKET", "SOL/USDT:USDT")
SETTLE = os.getenv("SETTLE", "usdt")
BASE_LEVERAGE = 5.0
# Investor-facing leverage is expressed against the fixed 5x Gate market.
# 1x investor exposure = 1/5 market notional; 5x = 5/5.
LEVERAGE_BASIS = BASE_LEVERAGE
MAX_PORTFOLIO_RISK_PCT = 0.95  # 95.0% Portfolio Margin Ceiling (5.0% Free Margin Cushion on Gate.io)
# Notional ceiling, expressed as a multiple of account equity.
# 5.0 = the account may hold at most 5x equity in market notional.
MAX_PORTFOLIO_NOTIONAL_PCT = float(os.getenv("MAX_PORTFOLIO_NOTIONAL_PCT", "5.0"))
MAX_SLOT_NOTIONAL_PCT = float(os.getenv("MAX_SLOT_NOTIONAL_PCT", "5.0"))
# Tier budget allocator. A tier pools the full notional capacity of its slots.
# Concurrent signals in the same tier split that pool equally; higher tiers may
# reclaim budget from lower tiers, never the reverse.
TIER_BUDGET_ENABLED = os.getenv("TIER_BUDGET_ENABLED", "true").lower() == "true"
TIER_BUDGET_TOLERANCE_USD = float(os.getenv("TIER_BUDGET_TOLERANCE_USD", "5.0"))
# Total margin budget for each leverage tier, as a percentage of account
# equity: 5x=30%, 4x=25%, 3x=20%, 2x=15%, 1x=10%. The short book has one
# 5x, 4x, and 3x slot, and two
# each at 2x/1x. The long-only slot is outside all five short-tier pools.
TIER_5X_BUDGET_PCT = max(0.0, float(os.getenv("TIER_5X_BUDGET_PCT", "30.0")))
TIER_4X_BUDGET_PCT = max(0.0, float(os.getenv("TIER_4X_BUDGET_PCT", "25.0")))
TIER_3X_BUDGET_PCT = max(0.0, float(os.getenv("TIER_3X_BUDGET_PCT", "20.0")))
TIER_2X_BUDGET_PCT = max(0.0, float(os.getenv("TIER_2X_BUDGET_PCT", "15.0")))
TIER_1X_BUDGET_PCT = max(0.0, float(os.getenv("TIER_1X_BUDGET_PCT", "10.0")))
TIER_TOTAL_BUDGET_PCT = {
    1: TIER_5X_BUDGET_PCT,
    2: TIER_4X_BUDGET_PCT,
    3: TIER_3X_BUDGET_PCT,
    4: TIER_2X_BUDGET_PCT,
    5: TIER_1X_BUDGET_PCT,
}
# The per-slot budget is fixed by the tier's total and physical slot count.
# It is not redivided as slots fill, so an empty slot never inflates another.
TIER_TOTAL_BUDGET_COUNTS = {
    1: 1,  # 5x slot 1
    2: 1,  # 4x slot 2
    3: 1,  # 3x slot 3
    4: 2,  # 2x slots 4-5
    5: 2,  # 1x slots 6-7
}
TIER_LEVERAGE = {1: 5.0, 2: 4.0, 3: 3.0, 4: 2.0, 5: 1.0}
# Optional hard ceiling on stop risk attributable to one tier. 0 disables it.
TIER_RISK_CAP_PCT = float(os.getenv("TIER_RISK_CAP_PCT", "0.0")) / 100.0

# ----------------------------------------------------------------------
# v14.8.0 SAFETY LAYER (every value can be overridden with an env var)
# ----------------------------------------------------------------------
# "Stop risk" = USD lost if a stop loss is hit (size x distance to SL). Not margin.
MAX_TRADE_RISK_PCT = float(os.getenv("MAX_TRADE_RISK_PCT", "2.25")) / 100.0       # per trade, % of equity
MAX_COMBINED_RISK_PCT = float(os.getenv("MAX_COMBINED_RISK_PCT", "6.5")) / 100.0  # all open SLs hit together
MAX_STOPS_PER_CLUSTER = int(os.getenv("MAX_STOPS_PER_CLUSTER", "3"))              # max slots with SLs bunched together
STOP_CLUSTER_ATR_FRAC = float(os.getenv("STOP_CLUSTER_ATR_FRAC", "0.25"))         # "bunched" = within 0.25 x 1H ATR
# Entry spacing: give each trade room. Reject a new entry when an open
# position on the same side entered within ENTRY_MIN_SPACING_ATR x ATR of the
# current price — avoid piling several entries at nearly the same price
# (all-in in one spot). The ATR is the same reference the stop uses. DEFAULT
# 2.0 with a trend staircase: SHORT rungs must be >= 2x 4H ATR below the
# lowest open short (bearish pyramiding); LONG rungs must be >= 2x 4H ATR
# above the highest open long. Set ENTRY_SPACING_MODE=both for an absolute
# ±ATR guard, classic for the opposite directional grid, or 0 ATR to disable.
ENTRY_MIN_SPACING_ATR = float(os.getenv("ENTRY_MIN_SPACING_ATR", "2.0"))
ENTRY_SPACING_MODE = os.getenv("ENTRY_SPACING_MODE", "trend").strip().lower()

# Entry-to-entry price gaps, expressed as a percentage of the prior entry.
# Same-direction ladders must be separated from existing entries on their own
# side. An opposite-direction entry may only be armed against a profitable
# opposite slot once price has moved at least this far beyond that slot's
# entry; that slot then becomes the transfer source for the new ladder.
ENTRY_SAME_DIRECTION_GAP_PCT = max(0.0, min(50.0, float(os.getenv(
    "ENTRY_SAME_DIRECTION_GAP_PCT", "1.5"))))
ENTRY_OPPOSITE_DIRECTION_GAP_PCT = max(0.0, min(50.0, float(os.getenv(
    "ENTRY_OPPOSITE_DIRECTION_GAP_PCT", "1.5"))))


def entry_spacing_check(current_price: float, entries: list[float],
                        spacing: float, direction: str,
                        mode: str = "trend") -> tuple[bool, float, float]:
    """Return (blocked, reference_entry, grid_limit) for same-side rung spacing."""
    entries = [float(ep) for ep in entries if float(ep) > 0]
    if not entries or spacing <= 0:
        return False, 0.0, 0.0
    side = str(direction or "short").lower()
    mode = str(mode or "trend").lower()
    if mode == "both":
        too_close = [ep for ep in entries if abs(current_price - ep) < spacing]
        if not too_close:
            return False, 0.0, 0.0
        ref = min(too_close, key=lambda ep: abs(current_price - ep))
        return True, ref, 0.0
    if mode == "classic":
        if side == "short":
            ref = max(entries)
            limit = ref + spacing
            return current_price < limit, ref, limit
        ref = min(entries)
        limit = ref - spacing
        return current_price > limit, ref, limit
    if side == "short":
        ref = min(entries)
        limit = ref - spacing
        return current_price > limit, ref, limit
    ref = max(entries)
    limit = ref + spacing
    return current_price < limit, ref, limit


def directional_entry_gap_check(current_price: float, entries: list[float],
                                gap_pct: float, direction: str
                                ) -> tuple[bool, float, float]:
    """Return (blocked, reference_entry, limit) for an entry-relative gap."""
    refs = [float(ep) for ep in entries if float(ep) > 0]
    gap_pct = max(0.0, float(gap_pct or 0.0))
    if not refs or gap_pct <= 0:
        return False, 0.0, 0.0
    side = str(direction or "short").lower()
    if side == "long":
        ref = max(refs)
        limit = ref * (1.0 + gap_pct / 100.0)
        return current_price < limit, ref, limit
    ref = min(refs)
    limit = ref * (1.0 - gap_pct / 100.0)
    return current_price > limit, ref, limit


EXCHANGE_STOP_BUFFER = float(os.getenv("EXCHANGE_STOP_BUFFER", "0.05"))           # exchange SL sits $0.05 past software SL
# Hedge mode requires side-specific protective orders: one aggregate buy stop
# cannot protect shorts and longs at the same time. The live plugin enables
# HEDGE_MODE, which forces per-slot stops and disables the master stop.
HEDGE_MODE = os.getenv("HEDGE_MODE", "false").lower() == "true"
COPIER_SHADOW_TEST_CAP_USDT = 25.0
MASTER_STOP_ONLY = (os.getenv("MASTER_STOP_ONLY", "true").lower() == "true"
                    and not HEDGE_MODE)
POSITION_RECONCILE_SECS = 15.0
MARKET_DATA_STALE_SECS = max(5.0, float(os.getenv("MARKET_DATA_STALE_SECS", "30")))
LOSS_STREAK_PAUSE_N = int(os.getenv("LOSS_STREAK_PAUSE_N", "3"))                  # pause strategy after N straight losses
LOSS_STREAK_PAUSE_HOURS = float(os.getenv("LOSS_STREAK_PAUSE_HOURS", "24"))
DAILY_LOSS_LIMIT_PCT = float(os.getenv("DAILY_LOSS_LIMIT_PCT", "4.0")) / 100.0    # halt new entries for the UTC day
MIN_FREE_MARGIN_USD = float(os.getenv("MIN_FREE_MARGIN_USD", "2.0"))              # never spend the last $2 of free margin
ENTRY_MARGIN_BUFFER_PCT = float(os.getenv("ENTRY_MARGIN_BUFFER_PCT", "5.0"))      # keep 5% of required margin unused
ENTRY_REJECT_BACKOFF_SECS = float(os.getenv("ENTRY_REJECT_BACKOFF_SECS", "300"))  # skip a strategy after a broker reject
# After a slot exits, its strategy cannot immediately re-enter on the next
# signal tick. Manual closes and destructive broker flattening obey the same
# cooldown; this is the primary anti-churn control.
STRATEGY_REENTRY_COOLDOWN_SECS = max(
    0.0, float(os.getenv("STRATEGY_REENTRY_COOLDOWN_SECS", "900")))
CONFIRM_WINDOW_SECS = 3.0                                                     # keyboard: press twice to confirm
# Gate.io taker/maker fee schedule applied to UPNL so the dashboard shows
# net proceeds after paying maker on entry and taker on exit.
MAKER_FEE_PCT = float(os.getenv("MAKER_FEE_PCT", "0.0002"))   # 0.02% entry
TAKER_FEE_PCT = float(os.getenv("TAKER_FEE_PCT", "0.0005"))   # 0.05% exit
# Fee-aware entry gate. Round-trip fee drag on a trade is
# ``2 * fee_rate / stop_distance_pct``; once that exceeds a fraction of 1R the
# setup is too noisy for the edge. Reject entries where the round-trip fee
# exceeds FEE_STOP_GATE_FRAC of the stop distance. 0 disables the gate.
FEE_STOP_GATE_FRAC = float(os.getenv("FEE_STOP_GATE_FRAC", "0.10"))

# Fear & Greed conviction/size throttle (offline tester & dashboard)
FNG_ENABLED = os.getenv("FNG_ENABLED", "false").lower() in ("1", "true", "yes", "on")
FNG_MAX_MULT = float(os.getenv("FNG_MAX_MULT", "1.25"))       # max size/conviction boost in aligned zone
FNG_MIN_MULT = float(os.getenv("FNG_MIN_MULT", "0.75"))       # floor when F&G opposes direction
FNG_GREED_THRESHOLD = int(os.getenv("FNG_GREED_THRESHOLD", "70"))
FNG_FEAR_THRESHOLD = int(os.getenv("FNG_FEAR_THRESHOLD", "30"))
FNG_CSV_PATH = os.getenv("FNG_CSV_PATH", "sim/fear_greed_history.csv")

# Liquidation flow guard (XOOMAR/CoinMarketCap-style 24h long/short totals).
# Liquidations are a risk signal, not a standalone entry: a long-liquidation
# cascade means leverage is being flushed, while a short-squeeze spike means
# crowded shorts are being forced out. Both are used only as an entry-quality
# throttle on top of the existing strategy signal.
LIQ_ENABLED = os.getenv("LIQ_ENABLED", "false").lower() in ("1", "true", "yes", "on")
LIQ_LONG_DOMINANCE = float(os.getenv("LIQ_LONG_DOMINANCE", "0.80"))
LIQ_SHORT_DOMINANCE = float(os.getenv("LIQ_SHORT_DOMINANCE", "0.90"))
LIQ_LONG_SPIKE = float(os.getenv("LIQ_LONG_SPIKE", "3.0"))
LIQ_SHORT_SPIKE = float(os.getenv("LIQ_SHORT_SPIKE", "1.0"))
LIQ_BLOCK_LONGS_ON_CASCADE = os.getenv("LIQ_BLOCK_LONGS_ON_CASCADE", "false").lower() in ("1", "true", "yes", "on")
LIQ_BLOCK_SHORTS_ON_SQUEEZE = os.getenv("LIQ_BLOCK_SHORTS_ON_SQUEEZE", "true").lower() in ("1", "true", "yes", "on")
LIQ_TREND_LOOKBACK_HOURS = int(os.getenv("LIQ_TREND_LOOKBACK_HOURS", "6"))
# Long-flush favors shorts: when long liquidations outweigh short liquidations
# (longs being force-sold), shorts are the aligned side. Shorts stay gated by
# every other filter (F&G, depth, TP room); this only lifts the liquidation
# block for the aligned side.
LIQ_FAVOR_ALIGNED_SIDE = os.getenv("LIQ_FAVOR_ALIGNED_SIDE", "true").lower() in ("1", "true", "yes", "on")
LIQ_FAVOR_LONG_SHARE = float(os.getenv("LIQ_FAVOR_LONG_SHARE", "0.55"))

# Order-book depth guard. Gate's ``interval=1`` book aggregates liquidity at
# whole-number price levels, which is the view this filter uses: how much
# buyer/seller liquidity sits within +/-20% of the mid, and whether either side
# is unusually thin. Live-only: the replay CSV has no order-book history.
DEPTH_GUARD_ENABLED = os.getenv("DEPTH_GUARD_ENABLED", "true").lower() in ("1", "true", "yes", "on")
DEPTH_BAND_PCT = float(os.getenv("DEPTH_BAND_PCT", "0.20"))
DEPTH_THIN_RATIO = float(os.getenv("DEPTH_THIN_RATIO", "0.35"))
DEPTH_WALL_RATIO = float(os.getenv("DEPTH_WALL_RATIO", "2.50"))
DEPTH_MIN_LEVELS = int(os.getenv("DEPTH_MIN_LEVELS", "5"))
# TP-room model. The visible book is used as a range map: a wall between entry
# and the strategy's target means price has to absorb that liquidity before the
# TP can fill. ``clear_pct`` is the distance to the nearest wall divided by the
# TP distance. Below the block floor the trade is rejected; between the block
# and full floors it is downsized proportionally.
DEPTH_TP_ROOM_ENABLED = os.getenv("DEPTH_TP_ROOM_ENABLED", "true").lower() in ("1", "true", "yes", "on")
DEPTH_TP_MIN_CLEAR_PCT = float(os.getenv("DEPTH_TP_MIN_CLEAR_PCT", "0.35"))
DEPTH_TP_FULL_CLEAR_PCT = float(os.getenv("DEPTH_TP_FULL_CLEAR_PCT", "0.70"))
DEPTH_TP_MIN_SCALE = float(os.getenv("DEPTH_TP_MIN_SCALE", "0.25"))
# Gate's interval=1 ladder groups thousands of orders into one integer level,
# so most levels near SOL's touch clear $250k. A wall must be material at book
# scale; $2M is roughly a 5% share of one side inside the 20% band.
DEPTH_TP_WALL_MIN_USD = float(os.getenv("DEPTH_TP_WALL_MIN_USD", "2000000"))
# Liquidity-vacuum guard. A whole-number level is hollow when it holds less
# than 10,000 contracts (or no order at all). A whale can sweep a run of those
# and print a violent candle. Count consecutive hollow levels from the touch
# and block/scale. SOL's touch level routinely holds 100k+ contracts, so the
# former 1,000,000 default marked every level hollow and pinned entries to the
# 0.1 SOL minimum size.
DEPTH_VACUUM_ENABLED = os.getenv("DEPTH_VACUUM_ENABLED", "true").lower() in ("1", "true", "yes", "on")
DEPTH_VACUUM_BAND_PCT = float(os.getenv("DEPTH_VACUUM_BAND_PCT", "0.02"))
DEPTH_VACUUM_MIN_SIZE = float(os.getenv("DEPTH_VACUUM_MIN_SIZE", "10000"))
DEPTH_VACUUM_SCALE_LEVELS = int(os.getenv("DEPTH_VACUUM_SCALE_LEVELS", "2"))
DEPTH_VACUUM_BLOCK_LEVELS = int(os.getenv("DEPTH_VACUUM_BLOCK_LEVELS", "3"))
DEPTH_VACUUM_SCALE = float(os.getenv("DEPTH_VACUUM_SCALE", "0.50"))
# Visible ladder rows per side for the board's book-depth panel.
DEPTH_LADDER_ROWS = int(os.getenv("DEPTH_LADDER_ROWS", "24"))


# BTC book-depth profile. BTC leads SOL; its order book is used as an
# independent conviction modifier for SOL entries.
DEPTH_BTC_ENABLED = os.getenv("DEPTH_BTC_ENABLED", "true").lower() in ("1", "true", "yes", "on")
DEPTH_BTC_SYMBOL = os.getenv("DEPTH_BTC_SYMBOL", "BTC_USDT")
# Gate BTC_USDT futures quote sizes in contracts of 0.0001 BTC.
DEPTH_BTC_CONTRACT_SIZE = float(os.getenv("DEPTH_BTC_CONTRACT_SIZE", "0.0001") or 0.0001)
DEPTH_BTC_IMBALANCE_THRESHOLD = float(os.getenv("DEPTH_BTC_IMBALANCE_THRESHOLD", "0.20"))
DEPTH_BTC_IMPACT_MAX = float(os.getenv("DEPTH_BTC_IMPACT_MAX", "0.30"))  # max scale on strong signal


# Book-profile reads. The same visible book feeds conviction color:
# imbalance bias, wall distance to the target, book momentum (wall growth
# per refresh), and breakout timing (wall absorption vs printing).
DEPTH_BOOK_PROFILE_ENABLED = os.getenv("DEPTH_BOOK_PROFILE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
DEPTH_IMBALANCE_BIAS_THRESHOLD = float(os.getenv("DEPTH_IMBALANCE_BIAS_THRESHOLD", "0.20"))
DEPTH_WALL_DISTANCE_PCT = float(os.getenv("DEPTH_WALL_DISTANCE_PCT", "0.05"))
DEPTH_MOMENTUM_THRESHOLD_PCT = float(os.getenv("DEPTH_MOMENTUM_THRESHOLD_PCT", "0.10"))
DEPTH_BREAKOUT_WINDOW_SECS = int(os.getenv("DEPTH_BREAKOUT_WINDOW_SECS", "300"))

# ----------------------------------------------------------------------
# for_improvement experiment knobs (safe defaults match the original)
# ----------------------------------------------------------------------
MIN_ENTRY_QTY = float(os.getenv("MIN_ENTRY_QTY", "0.1"))
MIN_ENTRY_NOTIONAL = float(os.getenv("MIN_ENTRY_NOTIONAL", "0.0"))
TIME_STOP_MINUTES = float(os.getenv("TIME_STOP_MINUTES", "360"))
EARLY_TIME_STOP_MINUTES = float(os.getenv("EARLY_TIME_STOP_MINUTES", "100000"))
TIME_STOPS_ENABLED = os.getenv(
    "TIME_STOPS_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
BLOCK_RELAXED_ENTRIES = os.getenv("BLOCK_RELAXED_ENTRIES", "true").lower() == "true"
MAX_SL_ATR_MULT = float(os.getenv("MAX_SL_ATR_MULT", "3.0"))
# Adaptive relative-volume confirmation by effective leverage. Level 1 is a
# light liquidity floor; larger leverage requires progressively stronger
# participation so a quiet candle cannot receive full risk.
VOLUME_LEVEL1_MIN_RVOL = float(os.getenv("VOLUME_LEVEL1_MIN_RVOL", "0.75"))
VOLUME_LEVEL2_MIN_RVOL = float(os.getenv("VOLUME_LEVEL2_MIN_RVOL", "0.90"))
VOLUME_LEVEL3_MIN_RVOL = float(os.getenv("VOLUME_LEVEL3_MIN_RVOL", "1.00"))
VOLUME_LEVEL4_MIN_RVOL = float(os.getenv("VOLUME_LEVEL4_MIN_RVOL", "1.10"))
VOLUME_LEVEL5_MIN_RVOL = float(os.getenv("VOLUME_LEVEL5_MIN_RVOL", "1.20"))
# Supertrend regime filter (ported from the offline harness so the live bot
# matches the backtest). Computed on completed 4H candles.
SUPERTREND_FILTER_ENABLED = os.getenv("SUPERTREND_FILTER_ENABLED", "true").lower() in ("1", "true", "yes", "on")
SUPERTREND_PERIOD = int(os.getenv("SUPERTREND_PERIOD", "30"))
SUPERTREND_MULTIPLIER = float(os.getenv("SUPERTREND_MULTIPLIER", "4.0"))
SUPERTREND_LONG_FILTER = os.getenv("SUPERTREND_LONG_FILTER", "true").lower() in ("1", "true", "yes", "on")
SKIP_TP1_SMALL = os.getenv("SKIP_TP1_SMALL", "true").lower() == "true"
ENABLE_LONG_BULL = os.getenv("ENABLE_LONG_BULL", "true").lower() == "true"
# Pure-runner long: no TP1 trim, no hard TP. Trailing stop arms early and
# manages the whole position. Exit = trailing stop, protective SL, or time stop.
LONG_BULL_PURE_RUNNER = os.getenv("LONG_BULL_PURE_RUNNER", "true").lower() == "true"
LONG_BULL_RUNNER_TRAIL_START_R = float(os.getenv("LONG_BULL_RUNNER_TRAIL_START_R", "0.4"))
LONG_BULL_RUNNER_TRAIL_DISTANCE_R = max(0.0, float(
    os.getenv("LONG_BULL_RUNNER_TRAIL_DISTANCE_R", "0.75")))
# Long overlay budget as a fraction of account equity notional. The fixed
# 20% budget is independent of the short-tier pools; the 2x long flex doubles
# that same allocation to 40% notional while keeping one dedicated slot.
LONG_BULL_BUDGET_PCT = float(os.getenv("LONG_BULL_BUDGET_PCT", "0.20"))
LONG_BULL_BUDGET_UNITS = "notional"
LONG_BULL_MAX_LEVERAGE = max(0.0, float(os.getenv("LONG_BULL_MAX_LEVERAGE", "2.0")))
# The extreme-oversold recovery starts at 1x. Once RSI has left the 20-30 band
# (above 30) and the full bull filter confirms, that same position may add up
# to the 2x allocation. All other long rules stay at 1x.
LONG_RECOVERY_STAGE2 = os.getenv("LONG_RECOVERY_STAGE2", "true").lower() == "true"
# Every long entry must show a completed upward turn before it is allowed. This
# is deliberately stricter than a raw 1m green bar: at an extreme-oversold low
# a green candle can still be a falling-knife pause.
LONG_ENTRY_SAFEGUARD = os.getenv(
    "LONG_ENTRY_SAFEGUARD", "true").lower() == "true"
# A normal-RSI dip into 20-30 may produce one 1x long when RSI returns above 30
# and the bull filter confirms. The dip memory expires so a stale signal cannot
# sit armed indefinitely.
LONG_RECOVERY_MAX_AGE_SECS = max(
    0.0, float(os.getenv("LONG_RECOVERY_MAX_AGE_SECS", "14400")))
LONG_FLEX_SLOT_MIN_LEV = max(0.0, float(os.getenv("LONG_FLEX_SLOT_MIN_LEV", "1.0")))
LONG_FLEX_SLOT_MAX_LEV = max(LONG_FLEX_SLOT_MIN_LEV,
                             float(os.getenv("LONG_FLEX_SLOT_MAX_LEV", "2.0")))
LONG_FLEX_SLOT_BUDGET_PCT = max(0.0, float(os.getenv("LONG_FLEX_SLOT_BUDGET_PCT", "20.0")))
LONG_BULL_SL_ATR = float(os.getenv("LONG_BULL_SL_ATR", "1.5"))
LONG_BULL_TP_R = float(os.getenv("LONG_BULL_TP_R", "3.0"))
LONG_BULL_TP_ATR = max(0.0, float(os.getenv("LONG_BULL_TP_ATR", "10.0")))
# ``atr_base`` uses the 4H ATR for the initial stop and TP1, then the 1D ATR
# for the final runner target. ``legacy`` keeps the original 1H-ATR overlay.
LONG_BULL_ATR_MODE = os.getenv("LONG_BULL_ATR_MODE", "atr_base").strip().lower()
LONG_BULL_SL_4H_ATR = max(0.0, float(os.getenv("LONG_BULL_SL_4H_ATR", "1.5")))
LONG_BULL_TP1_4H_ATR = max(0.0, float(os.getenv("LONG_BULL_TP1_4H_ATR", "2.2")))
LONG_BULL_TP_1D_ATR = max(0.0, float(os.getenv("LONG_BULL_TP_1D_ATR", "1.0")))
LONG_BULL_TP1_TRIM_PCT = min(1.0, max(0.0, float(os.getenv("LONG_BULL_TP1_TRIM_PCT", "0.33"))))
# ``atr_base`` = ATR stop/TP1/final target; ``structure`` = stop below the
# recent swing low; ``chandelier`` = max(ATR stop, high - ATR trail multiple).
LONG_BULL_METHOD = os.getenv("LONG_BULL_METHOD", "atr_base").strip().lower()
LONG_BULL_SWING_LOOKBACK = max(2, int(os.getenv("LONG_BULL_SWING_LOOKBACK", "20")))
LONG_BULL_SWING_BUFFER_4H_ATR = max(0.0, float(os.getenv("LONG_BULL_SWING_BUFFER_4H_ATR", "0.25")))
LONG_BULL_CHANDELIER_1H_ATR = max(0.0, float(os.getenv("LONG_BULL_CHANDELIER_1H_ATR", "3.0")))
LONG_BULL_BE_R = max(0.0, float(os.getenv("LONG_BULL_BE_R", "1.0")))
LONG_BULL_BE_LOCK_R = float(os.getenv("LONG_BULL_BE_LOCK_R", "0.0"))
LONG_BULL_TRAIL_START_R = max(0.0, float(os.getenv("LONG_BULL_TRAIL_START_R", "1.5")))
LONG_BULL_TRAIL_DISTANCE_R = max(0.0, float(os.getenv("LONG_BULL_TRAIL_DISTANCE_R", "0.75")))
LONG_BULL_TIME_STOP_MIN = float(os.getenv("LONG_BULL_TIME_STOP_MIN", "720"))
LONG_BULL_MIN_HOLD_MIN = float(os.getenv("LONG_BULL_MIN_HOLD_MIN", "120"))
LONG_BULL_REGIME_CONFIRM_BARS = int(os.getenv("LONG_BULL_REGIME_CONFIRM_BARS", "30"))
LONG_BULL_COOLDOWN_MIN = float(os.getenv("LONG_BULL_COOLDOWN_MIN", "5760"))
LONG_BULL_MIN_ADX = float(os.getenv("LONG_BULL_MIN_ADX", "20"))
LONG_BULL_SESSION_START = int(os.getenv("LONG_BULL_SESSION_START_UTC", "6"))
LONG_BULL_SESSION_END = int(os.getenv("LONG_BULL_SESSION_END_UTC", "12"))
LONG_BULL_MAX_BARS = 300
# Telemetry early-exit: cut losing trades before they bleed. These guards only
# fire on the adverse (losing) side — they never exit a winning trade early.
# Longs: exit if price falls more than this pct below entry within the first
# minutes of the trade (adverse excursion before regime-exit can bleed).
# Shorts: exit if price rises more than this pct above entry within the first
# minutes of the trade (adverse excursion before stop/time-stop can bleed).
LONG_EARLY_EXIT_ADV_PCT = float(os.getenv("LONG_EARLY_EXIT_ADV_PCT", "0.5"))
LONG_EARLY_EXIT_MINS = float(os.getenv("LONG_EARLY_EXIT_MINS", "30"))
SHORT_EARLY_EXIT_ADV_PCT = float(os.getenv("SHORT_EARLY_EXIT_ADV_PCT", "0.6"))
SHORT_EARLY_EXIT_MINS = float(os.getenv("SHORT_EARLY_EXIT_MINS", "30"))
LONG_CONVICTION_REPLACE = os.getenv("LONG_CONVICTION_REPLACE", "true").lower() == "true"
LONG_REPLACE_MIN_HOLD_MIN = float(os.getenv("LONG_REPLACE_MIN_HOLD_MIN", "30"))
LONG_REPLACE_SCORE_MARGIN = float(os.getenv("LONG_REPLACE_SCORE_MARGIN", "8.0"))
CONVICTION_PREEMPTION = os.getenv("CONVICTION_PREEMPTION", "true").lower() == "true"
CONVICTION_PREEMPT_MARGIN = float(os.getenv("CONVICTION_PREEMPT_MARGIN", "3.0"))
CONVICTION_PREEMPT_MIN_HOLD_MIN = float(os.getenv("CONVICTION_PREEMPT_MIN_HOLD_MIN", "30"))
# Strategy-declared TP1/TP2 reward multiples are honored 1:1. The engine does
# not rescale them, so ``tp1_r=1.8`` is exactly 1.8R in execution.
# Consolidation / ranging phase detection: low ADX means price is chopping
# sideways with no clear trend. In consolidation, entries are stricter and
# exits are tightened (early BE + early TP) so a quick reversal does not
# give back gains.
CONSOL_ADX_MAX = float(os.getenv("CONSOL_ADX_MAX", "20.0"))   # below this = consolidating
CONSOL_ADX_MIN = float(os.getenv("CONSOL_ADX_MIN", "12.0"))   # below this = dead zone, no entries
# Consolidation FILTER: when 1H ADX shows no clear trend (below
# CONSOL_ADX_MAX) the market is ranging. By default entries are blocked on
# both sides to avoid chop whipsaws; set CONSOL_FILTER_ENABLED=false to let
# the old tighter-exit-only behaviour run instead.
CONSOL_FILTER_ENABLED = os.getenv("CONSOL_FILTER_ENABLED", "true").lower() in (
    "1", "true", "yes", "on")
CONSOL_BE_R = max(0.0, float(os.getenv("CONSOL_BE_R", "0.2")))    # tight BE at +0.2R
CONSOL_TP1_R = max(0.0, float(os.getenv("CONSOL_TP1_R", "0.8")))  # early TP1 at +0.8R
CONSOL_TP2_R = max(0.0, float(os.getenv("CONSOL_TP2_R", "1.5")))  # early TP2 at +1.5R

# Breakeven, trailing stop, stop-loss placement and the filter are engine-owned
# and identical for every strategy.
BE_LOCK_R = float(os.getenv("BE_LOCK_R", "0.2"))   # locked profit at BE trigger
BE_TRIGGER_R = float(os.getenv("BE_TRIGGER_R", "1.0"))       # default BE trigger
# Automatic early breakeven: arm BE at +0.2R without waiting for TP1. The lock
# is kept small (0.05R) so the trade secures a little profit yet still has room
# to run; strategies are active and can re-enter after an early exit.
BE_AUTO_ARM_R = max(0.0, float(os.getenv("BE_AUTO_ARM_R", "0.8")))
BE_ARM_OFFSET_R = max(0.0, float(os.getenv("BE_ARM_OFFSET_R", "0.1")))
BE_OFFSET_LOCK_R = max(0.0, float(os.getenv("BE_OFFSET_LOCK_R", "0.05")))
BE_AUTO_LOCK_R = max(0.0, float(os.getenv("BE_AUTO_LOCK_R", "0.05")))
# Exit model: BE at +0.2R (auto, before TP1), then trail with a 1R distance
# armed once price reaches +1R. TP1/TP2 still run, so the max target (TP2) is
# taken on the runner while the trailing stop protects it.
TRAIL_START_R = float(os.getenv("TRAIL_START_R", "1.0"))     # trail arms at +1R
TRAIL_DISTANCE_R = float(os.getenv("TRAIL_DISTANCE_R", "0.5"))  # 0.5R trail distance
# Dynamic trail: BE and trailing arm at the same trigger (BE_AUTO_ARM_R). The
# trail starts wide (TRAIL_DISTANCE_START_R) and tightens linearly to
# TRAIL_DISTANCE_END_R as profit grows to TRAIL_TIGHTEN_AT_R, so a runner keeps
# room early and locks the move once it is extended.
TRAIL_DISTANCE_START_R = max(0.0, float(os.getenv("TRAIL_DISTANCE_START_R", "1.0")))
TRAIL_DISTANCE_END_R = max(0.0, float(os.getenv("TRAIL_DISTANCE_END_R", "0.5")))
TRAIL_TIGHTEN_AT_R = max(0.0, float(os.getenv("TRAIL_TIGHTEN_AT_R", "3.0")))
TRAIL_ARM_WITH_BE = os.getenv("TRAIL_ARM_WITH_BE", "false").lower() in ("1", "true", "yes", "on")
# After TP1 the stop locks in +0.2R of profit for every strategy.
TP1_LOCK_R = float(os.getenv("TP1_LOCK_R", "0.2"))
# --- Fee-fighting exit ladder (post-TP1) --------------------------------
# TP1 is taken at 1:1 with the wide ATR stop (tp1_r = 1.0) when this is on,
# so the first target is as wide as the risk and fees are paid on far fewer
# round trips. After TP1 the trade is NOT closed: the stop moves to BE and
# waits a delay (time to breathe), while a tightening trailing stop follows
# the price above entry. When the delay expires the stop snaps up to the TP1
# price (a full 1R is locked even if the runner then fails) and the runner
# keeps going to TP2 with the tightening trail.
TP1_1TO1 = os.getenv("TP1_1TO1", "true").lower() in ("1", "true", "yes", "on")
# Time-stop multiplier applied to each strategy's time_stop_min when the slot
# is configured. With a 10x-ATR stop, 1R is a wide move; the 360-min default
# often expires before TP1 (the median exit is the time stop). Raise this so
# the trade has time to reach a 1:1 TP1. 1.0 = unchanged.
TIME_STOP_MULT = max(0.0, float(os.getenv("TIME_STOP_MULT", "1.0")))
# Progress-aware time stop. A negative threshold keeps the legacy behavior
# (close exactly at time_stop_min). At >= 0, a trade that is making at least
# this much favorable R at time_stop_min is allowed to continue up to
# time_stop_min * TIME_STOP_HARD_MULT before the absolute cap closes it.
TIME_STOP_MIN_PROGRESS_R = float(os.getenv("TIME_STOP_MIN_PROGRESS_R", "-1.0"))
TIME_STOP_HARD_MULT = max(1.0, float(os.getenv("TIME_STOP_HARD_MULT", "2.0")))
# Trending markets (market_state == 1) give a runner room to reach TP1;
# consolidation (state 2) keeps the base cutoff to avoid holding chop.
TREND_TIME_STOP_MULT = max(1.0, float(os.getenv("TREND_TIME_STOP_MULT", "2.0")))


def time_stop_due(elapsed_mins: float, time_stop_min: float,
                  favorable_r: float) -> bool:
    """Return True when a trade without TP1 should be closed by time."""
    if not TIME_STOPS_ENABLED:
        return False
    if TIME_STOP_MIN_PROGRESS_R < 0:
        return elapsed_mins >= time_stop_min
    if elapsed_mins >= time_stop_min * TIME_STOP_HARD_MULT:
        return True
    return (elapsed_mins >= time_stop_min
            and favorable_r < TIME_STOP_MIN_PROGRESS_R)


def effective_time_stop_min(time_stop_min: float, market_state: int) -> float:
    """Trending regimes may extend the slot's time stop; chop keeps it."""
    if int(market_state) == 1:
        return float(time_stop_min) * TREND_TIME_STOP_MULT
    return float(time_stop_min)


# ----------------------------------------------------------------------
# Ladder Entry: multiple limit entries split between a lower band and
# upper band around the signal price.
# A signal at price P creates N limit rungs evenly spaced from
# lower_band_price = P * (1 - lower_band_pct) to
# upper_band_price = P * (1 + upper_band_pct).
# Shorts: rungs ascend from lower band to upper band (price must fall to fill).
# Longs:  rungs descend from upper band to lower band (price must rise to fill).
# Each rung reserves a fixed margin slice; pending (unfilled) rungs reduce the
# available budget so the book never over-commits. No two rungs share a price.
# ----------------------------------------------------------------------
LADDER_ENTRY_ENABLED = os.getenv("LADDER_ENTRY_ENABLED", "false").lower() in (
    "1", "true", "yes", "on")
LADDER_ENTRY_COUNT = max(1, int(os.getenv("LADDER_ENTRY_COUNT", "30")))
LADDER_ENTRY_LOWER_BAND_PCT = max(0.0, float(os.getenv(
    "LADDER_ENTRY_LOWER_BAND_PCT", "1.0")))   # short below; long mirrors; 0 = lookback
LADDER_ENTRY_UPPER_BAND_PCT = max(0.0, float(os.getenv(
    "LADDER_ENTRY_UPPER_BAND_PCT", "4.0")))   # short above; long mirrors; 0 = lookback
LADDER_ENTRY_FIXED_MARGIN_PCT = max(0.0, float(os.getenv(
    "LADDER_ENTRY_FIXED_MARGIN_PCT", "0.0")))  # 0 = split slot budget evenly across rungs
LADDER_ENTRY_ORDER_TYPE = os.getenv("LADDER_ENTRY_ORDER_TYPE", "limit").strip().lower()

# Minimum price step between adjacent ladder rungs as a fraction of price.
# Prevents rungs from collapsing onto the same tick when bands are tight.
LADDER_ENTRY_MIN_STEP_PCT = max(0.0, float(os.getenv(
    "LADDER_ENTRY_MIN_STEP_PCT", "0.05")))


def entry_ladder_band_prices(entry_price: float, direction: str,
                             lower_band_pct: float,
                             upper_band_pct: float) -> tuple[float, float]:
    """Return entry-relative lower/upper prices with long-side mirroring."""
    lower_pct = max(0.0, float(lower_band_pct or 0.0))
    upper_pct = max(0.0, float(upper_band_pct or 0.0))
    if str(direction or "short").lower() == "long":
        lower_pct, upper_pct = upper_pct, lower_pct
    entry = float(entry_price or 0.0)
    return (round(entry * (1.0 - lower_pct / 100.0), 8),
            round(entry * (1.0 + upper_pct / 100.0), 8))

# Minimum SL/TP1 movement as a fraction of price. TP1 is 1R (same distance
# as SL) when TP1_1TO1 is on, so a 5% floor means SL >= 5% and TP1 >= 5%.
# Runner TP2 remains protected by BE + trailing stop after TP1 fills.
ENTRY_MIN_SL_PCT = max(0.0, float(os.getenv("ENTRY_MIN_SL_PCT", "0.05")))  # 5% default

# Minimum SL/TP1 movement as a fraction of price. TP1 is 1R (same distance
# as SL) when TP1_1TO1 is on, so a 5% floor means SL >= 5% and TP1 >= 5%.
# Runner TP2 remains protected by BE + trailing stop after TP1 fills.
ENTRY_MIN_SL_PCT = max(0.0, float(os.getenv("ENTRY_MIN_SL_PCT", "0.05")))  # 5% default


def enforce_entry_min_sl(sl_dist: float, price: float) -> float:
    """Apply the minimum stop room (5% of price) to every entry path."""
    return round(max(float(sl_dist), 0.60, float(price) * ENTRY_MIN_SL_PCT), 2)


def fixed_entry_sl_distance(price: float, pct: float) -> float:
    """Return an exact percentage stop distance for live SL/TP geometry."""
    price = float(price or 0.0)
    pct = float(pct or 0.0)
    if price <= 0 or pct <= 0:
        return 0.0
    return round(price * pct / 100.0, 8)
# Dual-signal entry timing: the 4H regime sets the DIRECTION (slow, doesn't
# flip), then a lower-TF strategy signal times the ENTRY. Require the 4H
# bias to agree with the trade side before entering, so we never short into a
# bullish 4H trend or long into a bearish one.
ENTRY_4H_BIAS_ENABLED = os.getenv("ENTRY_4H_BIAS_ENABLED", "true").lower() in ("1", "true", "yes", "on")
ENTRY_4H_ST_CONFIRM = os.getenv(
    "ENTRY_4H_ST_CONFIRM", "false").lower() in ("1", "true", "yes", "on")
ENTRY_4H_BOLL_CONFIRM = os.getenv(
    "ENTRY_4H_BOLL_CONFIRM", "false").lower() in ("1", "true", "yes", "on")
# Explicit TP1 distance in R (0 = off). Lets a sweep test a TP1 that the 6h
# time stop can actually reach (the trace shows time-stopped trades top out
# near 0.87R, so a 1.0R TP1 barely fires).
TP1_R_OVERRIDE = max(0.0, float(os.getenv("TP1_R_OVERRIDE", "0")))
POST_TP1_BE_LOCK_DELAY_MIN = float(
    os.getenv("POST_TP1_BE_LOCK_DELAY_MIN", "30"))
# Tightening trail used after TP1: distance shrinks from START to END (in R)
# as favourable excursion grows from 1R to TRAIL_TIGHTEN_AT_R.
POST_TP1_TRAIL_DIST_START_R = max(
    0.0, float(os.getenv("POST_TP1_TRAIL_DIST_START_R", "0.8")))
POST_TP1_TRAIL_DIST_END_R = max(
    0.0, float(os.getenv("POST_TP1_TRAIL_DIST_END_R", "0.25")))
# Universal post-TP1 trailing: distance = the TP1 distance (entry -> TP1).
POST_TP1_TRAIL_START_R = float(os.getenv("POST_TP1_TRAIL_START_R", "0.5"))
# Stage-2 (full slot leverage) is only for strict 4/4 funnel signals. These
# bounds control how fresh the strike must be before upgrading the 1x probe.
STAGE2_PROX_MIN = float(os.getenv("STAGE2_PROX_MIN", "25.0"))
STAGE2_PROX_MAX = float(os.getenv("STAGE2_PROX_MAX", "90.0"))
STAGE2_ENABLED = os.getenv("STAGE2_ENABLED", "true").lower() == "true"
# Short entries need real downside displacement from the 24H VWAP. Full-year
# replays show shorts taken within 1% of VWAP are fee-negative even when the
# signal itself is valid. 0 disables the filter.
SHORT_MIN_VWAP_DIST_PCT = max(0.0, float(os.getenv("SHORT_MIN_VWAP_DIST_PCT", "1.0")))
# Short-quality gates. Full-year attribution shows ADX below ~22 or above ~40
# is materially weaker for these mean-reversion shorts. Empty state list means
# any confirmed market state is allowed.
SHORT_ADX_MIN = float(os.getenv("SHORT_ADX_MIN", "22.0"))
SHORT_ADX_MAX = float(os.getenv("SHORT_ADX_MAX", "40.0"))
SHORT_ALLOWED_STATES = {
    int(x) for x in os.getenv("SHORT_ALLOWED_STATES", "").split(",") if x.strip()
}
# 1H volume-profile gate. The repo's VWAP sprints use 1H VWAP as the POC
# centroid and VAH = POC + 1.04 * volume-weighted std. A bearish profile may
# override an ADX block, but only for a 1x probe.
SHORT_VOLUME_PROFILE_LOOKBACK = max(2, int(os.getenv("SHORT_VOLUME_PROFILE_LOOKBACK", "60")))
SHORT_VOLUME_PROFILE_VAH_STD = max(0.0, float(os.getenv("SHORT_VOLUME_PROFILE_VAH_STD", "1.04")))
SHORT_VOLUME_PROFILE_OVERRIDE = os.getenv(
    "SHORT_VOLUME_PROFILE_OVERRIDE", "true").lower() == "true"

# Long entries need real upside displacement from the 24H VWAP.
LONG_MIN_VWAP_DIST_PCT = max(0.0, float(os.getenv("LONG_MIN_VWAP_DIST_PCT", "1.0")))
LONG_ADX_MIN = float(os.getenv("LONG_ADX_MIN", "22.0"))
LONG_ADX_MAX = float(os.getenv("LONG_ADX_MAX", "40.0"))
LONG_ALLOWED_STATES = {
    int(x) for x in os.getenv("LONG_ALLOWED_STATES", "").split(",") if x.strip()
}
# 1H volume-profile gate for longs (mirrors the short override).
LONG_VOLUME_PROFILE_OVERRIDE = os.getenv(
    "LONG_VOLUME_PROFILE_OVERRIDE", "true").lower() == "true"


def short_volume_profile_from_bars(bars: pd.DataFrame,
                                   lookback: Optional[int] = None) -> Optional[Dict[str, float]]:
    """Return the causal 1H POC/VAH proxy for the supplied completed bars.

    The repo's VWAP sprints define the 1H POC as the volume-weighted typical
    price of a rolling 60-minute window and VAH as POC + 1.04 * weighted std.
    Callers must pass completed bars only; no forming candle may be included.
    """
    if bars is None or len(bars) == 0:
        return None
    window = int(lookback or SHORT_VOLUME_PROFILE_LOOKBACK)
    bars = bars.tail(window)
    if len(bars) < 2:
        return None
    typical = (bars["high"].astype(float) + bars["low"].astype(float)
               + bars["close"].astype(float)) / 3.0
    volume = bars["volume"].astype(float)
    total_volume = float(volume.sum())
    if total_volume <= 0:
        return None
    poc = float((typical * volume).sum() / total_volume)
    variance = float(((typical ** 2) * volume).sum() / total_volume - poc ** 2)
    std = float(np.sqrt(max(0.0, variance)))
    return {"poc": poc, "vah": poc + SHORT_VOLUME_PROFILE_VAH_STD * std}


# Stage-1 probe exposure. 1.0 keeps the existing behavior. This is the floor
# used when a signal does not qualify for stage-2 full slot leverage.
PROBE_LEVERAGE_MULT = max(0.0, float(os.getenv("PROBE_LEVERAGE_MULT", "1.0")))
PROBE_TP1_HALF = os.getenv("PROBE_TP1_HALF", "true").lower() == "true"
CONVICTION_ROUTING = os.getenv("CONVICTION_ROUTING", "true").lower() == "true"
# Broker consensus override for filtered signals. Agreement is measured over
# currently triggered, enabled short signals. A 50% majority permits a 1x
# entry and a 75% supermajority permits a 2x entry. This never overrides loss
# limits, margin, cooldown, or stop-cluster safety.
BROKER_CONSENSUS_ENABLED = os.getenv("BROKER_CONSENSUS_ENABLED", "false").lower() == "true"
BROKER_CONSENSUS_MIN_VOTES = max(1, int(os.getenv("BROKER_CONSENSUS_MIN_VOTES", "2")))
BROKER_CONSENSUS_1X_PCT = float(os.getenv("BROKER_CONSENSUS_1X_PCT", "50.0"))
BROKER_CONSENSUS_2X_PCT = float(os.getenv("BROKER_CONSENSUS_2X_PCT", "75.0"))
BROKER_CONSENSUS_STRIKE_MIN = float(os.getenv("BROKER_CONSENSUS_STRIKE_MIN", "50.0"))
BROKER_CONSENSUS_STRIKE_2X_MIN = float(os.getenv("BROKER_CONSENSUS_STRIKE_2X_MIN", "75.0"))
BROKER_CONSENSUS_STRIKE_MAX = float(os.getenv("BROKER_CONSENSUS_STRIKE_MAX", "90.0"))
BROKER_CONSENSUS_1X_LEV = max(1.0, float(os.getenv("BROKER_CONSENSUS_1X_LEV", "1.0")))
BROKER_CONSENSUS_2X_LEV = max(1.0, float(os.getenv("BROKER_CONSENSUS_2X_LEV", "2.0")))
# Consensus positions are broker-owned fallback trades. They may use at most
# one fifth (1x) or two fifths (2x) of the portfolio notional budget and never
# borrow the normal 3x/4x/5x tier capacity.
BROKER_CONSENSUS_1X_NOTIONAL_FRAC = min(
    1.0, max(0.0, float(os.getenv("BROKER_CONSENSUS_1X_NOTIONAL_FRAC", "0.2"))))
BROKER_CONSENSUS_2X_NOTIONAL_FRAC = min(
    1.0, max(0.0, float(os.getenv("BROKER_CONSENSUS_2X_NOTIONAL_FRAC", "0.4"))))
# Broker-owned exit policy for consensus fallback trades. The normal exit
# manager applies SL, TP1, TP2, breakeven, and trailing from these values.
BROKER_CONSENSUS_TP1_R = max(0.0, float(os.getenv("BROKER_CONSENSUS_TP1_R", "1.5")))
BROKER_CONSENSUS_TP2_R = max(0.0, float(os.getenv("BROKER_CONSENSUS_TP2_R", "3.0")))
BROKER_CONSENSUS_BE_R = max(0.0, float(os.getenv("BROKER_CONSENSUS_BE_R", "1.0")))
BROKER_CONSENSUS_TRAIL_START_R = max(
    0.0, float(os.getenv("BROKER_CONSENSUS_TRAIL_START_R", "1.5")))
BROKER_CONSENSUS_TRAIL_DISTANCE_R = max(
    0.0, float(os.getenv("BROKER_CONSENSUS_TRAIL_DISTANCE_R", "0.75")))
BROKER_CONSENSUS_TIME_STOP_MIN = max(
    1.0, float(os.getenv("BROKER_CONSENSUS_TIME_STOP_MIN", "360")))
def _tp1_target_r(configured: float) -> float:
    """TP1 distance in R. When TP1_1TO1 is on, TP1 is 1:1 with the wide ATR
    stop so the first target is as wide as the risk (fewer round trips, less
    fee drag). TP1_R_OVERRIDE (env, >0) wins over both and sets an explicit
    TP1 distance (e.g. 0.5 = half an R, reachable in the 6h time stop).
    Set TP1_1TO1=false to keep the per-profile value."""
    if TP1_R_OVERRIDE > 0:
        return TP1_R_OVERRIDE
    return 1.0 if TP1_1TO1 else configured


def effective_tp1_r(tp1_r: float, stage_num: int = 2) -> float:
    """Apply probe sizing and keep TP1 at least 1R under the SL floor."""
    value = float(tp1_r or 0.0)
    if int(stage_num or 2) == 1 and PROBE_TP1_HALF:
        value *= 0.5
    if ENTRY_MIN_SL_PCT > 0:
        value = max(value, 1.0)
    return max(value, 1e-9)


# Broker-owned trade policy by conviction. A single signal is enough to enter;
# conviction decides which slot and which SL/TP/BE profile it leases.
CONVICTION_PROFILES = {
    "RISKY": {
        "tp1_r": _tp1_target_r(float(os.getenv("CONVICTION_RISKY_TP1_R", "1.6"))),
        "tp2_r": float(os.getenv("CONVICTION_RISKY_TP2_R", "3.2")),
        "be_r": float(os.getenv("CONVICTION_RISKY_BE_R", "0.9")),
        "sl_atr_mult": float(os.getenv("CONVICTION_RISKY_SL_ATR", "1.0")),
        "time_stop_min": float(os.getenv("CONVICTION_RISKY_TIME_STOP", "360")),
    },
    "BALANCED": {
        "tp1_r": _tp1_target_r(float(os.getenv("CONVICTION_BALANCED_TP1_R", "1.6"))),
        "tp2_r": float(os.getenv("CONVICTION_BALANCED_TP2_R", "3.2")),
        "be_r": float(os.getenv("CONVICTION_BALANCED_BE_R", "0.9")),
        "sl_atr_mult": float(os.getenv("CONVICTION_BALANCED_SL_ATR", "1.0")),
        "time_stop_min": float(os.getenv("CONVICTION_BALANCED_TIME_STOP", "360")),
    },
    "NORMAL": {
        "tp1_r": _tp1_target_r(float(os.getenv("CONVICTION_NORMAL_TP1_R", "1.6"))),
        "tp2_r": float(os.getenv("CONVICTION_NORMAL_TP2_R", "3.2")),
        "be_r": float(os.getenv("CONVICTION_NORMAL_BE_R", "0.9")),
        "sl_atr_mult": float(os.getenv("CONVICTION_NORMAL_SL_ATR", "1.1")),
        "time_stop_min": float(os.getenv("CONVICTION_NORMAL_TIME_STOP", "360")),
    },
    "HIGH": {
        "tp1_r": _tp1_target_r(float(os.getenv("CONVICTION_HIGH_TP1_R", "1.8"))),
        "tp2_r": float(os.getenv("CONVICTION_HIGH_TP2_R", "3.8")),
        "be_r": float(os.getenv("CONVICTION_HIGH_BE_R", "1.0")),
        "sl_atr_mult": float(os.getenv("CONVICTION_HIGH_SL_ATR", "1.2")),
        "time_stop_min": float(os.getenv("CONVICTION_HIGH_TIME_STOP", "480")),
    },
}
CONVICTION_RANK = {"RISKY": 0, "BALANCED": 1, "NORMAL": 2, "HIGH": 3}
# Conviction score cut points (env-tunable). Four classes so every slot class is
# first-choice reachable: RISKY->1x, BALANCED->2x, NORMAL->4x, HIGH->5x. The
# 3x slots serve as normal spillover. Tune, then re-run the full-year test.
CONVICTION_RISKY_MAX = float(os.getenv("CONVICTION_RISKY_MAX", "60.0"))
CONVICTION_BALANCED_MAX = float(os.getenv("CONVICTION_BALANCED_MAX", "63.0"))
CONVICTION_NORMAL_MAX = float(os.getenv("CONVICTION_NORMAL_MAX", "67.0"))
# Long-priority boost: when each filter/gate is reading "against shorts", that
# reading is evidence for a long. Each aligned filter adds points to the long
# conviction score, and the summed boost also scales long size up (capped).
LONG_PRIORITY_BOOST_ENABLED = os.getenv("LONG_PRIORITY_BOOST_ENABLED", "true").lower() in ("1", "true", "yes", "on")
LONG_PRIORITY_POINTS = float(os.getenv("LONG_PRIORITY_POINTS", "6.0"))      # score pts per aligned filter
LONG_PRIORITY_MAX_POINTS = float(os.getenv("LONG_PRIORITY_MAX_POINTS", "30.0"))
LONG_PRIORITY_SIZE_BOOST_MAX = float(os.getenv("LONG_PRIORITY_SIZE_BOOST_MAX", "0.25"))  # +25% size cap
# Directional regime: every filter/gate casts a vote, and the majority decides
# one of three states for the whole book:
#   "short"   -> SHORT ALLOWED (longs blocked)
#   "neutral" -> both sides allowed at normal size
#   "long"    -> PRIORITY LONG, shorts allowed only as a 1x probe
DIRECTIONAL_REGIME_ENABLED = os.getenv("DIRECTIONAL_REGIME_ENABLED", "true").lower() in ("1", "true", "yes", "on")
DIRECTIONAL_VOTE_MARGIN = float(os.getenv("DIRECTIONAL_VOTE_MARGIN", "2.0"))  # weighted net to leave neutral
# Direct weighted comparison: the larger side wins; only a near-tie within
# this band is NEUTRAL. Default 0.01 means any real lead decides.
DIRECTIONAL_TIE_MARGIN = float(os.getenv("DIRECTIONAL_TIE_MARGIN", "0.01"))
# Vote is the budget allocator only. Governor/gates own permission and
# leverage; the vote chooses 10%-100% of the slot's margin allocation.
VOTE_SIZE_ENABLED = os.getenv("VOTE_SIZE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
VOTE_SIZE_ALIGNED = float(os.getenv("VOTE_SIZE_ALIGNED", "1.00"))   # legacy compatibility
VOTE_SIZE_OPPOSED = float(os.getenv("VOTE_SIZE_OPPOSED", "0.10"))   # legacy compatibility
VOTE_CONVICTION_ALIGNED = float(os.getenv("VOTE_CONVICTION_ALIGNED", "6.0"))  # score pts when aligned
VOTE_CONVICTION_OPPOSED = float(os.getenv("VOTE_CONVICTION_OPPOSED", "-6.0")) # score pts when opposed
VOTE_PREEMPT_BONUS = float(os.getenv("VOTE_PREEMPT_BONUS", "5.0"))  # preemption edge when aligned
VOTE_EXIT_TIGHTEN = os.getenv("VOTE_EXIT_TIGHTEN", "true").lower() in ("1", "true", "yes", "on")
VOTE_EXIT_TIGHTEN_FACTOR = float(os.getenv("VOTE_EXIT_TIGHTEN_FACTOR", "0.5"))  # trail distance x
# Periodic trade re-check: every RECHECK_EVERY_MIN minutes an open slot asks
# "is this trade still good?" (gate-consistent: would a new entry on this
# side still be allowed, or is the raw vote opposed) and closes the slot
# (reason RECHECK_EXIT) when the market has flipped against it. Probes show
# closing on a re-check HURTS this book (recheck exits average ~-$1.5,
# 30k-bar window -0.81% -> -1.34% vote / -1.99% gate) — the vote flips ~50%
# of the time and the trades recover. DEFAULT 0 (off); set 120 to enable the
# 2-hourly check.
RECHECK_EVERY_MIN = float(os.getenv("RECHECK_EVERY_MIN", "0"))
RECHECK_CLOSE_ON_OPPOSED = os.getenv(
    "RECHECK_CLOSE_ON_OPPOSED", "true").lower() in ("1", "true", "yes", "on")
# Only close on an opposed re-check when the trade is not already working:
# favorable excursion <= RECHECK_MIN_R (R). The vote is noisy (opposed ~50% at
# re-checks), so closing every opposed re-check churns flat trades. 0 = close
# only when the trade is at or below breakeven.
RECHECK_MIN_R = float(os.getenv("RECHECK_MIN_R", "0.0"))
# 4H flip guard (profit protector): every FLIP_GUARD_EVERY_MIN minutes, for
# each open slot that is in profit, check the 4H regime. If the bearish bias
# broke (h4_valid False: 4H EMA20 crossed back above EMA50 / slope positive)
# OR the directional vote flipped against the side, close the trade to lock
# profit. Only fires when favorable_r >= FLIP_GUARD_MIN_R so we never scratch
# a tiny winner. Shipped off by default (set FLIP_GUARD_EVERY_MIN=120).
FLIP_GUARD_EVERY_MIN = float(os.getenv("FLIP_GUARD_EVERY_MIN", "0"))
FLIP_GUARD_MIN_R = float(os.getenv("FLIP_GUARD_MIN_R", "0.5"))
FLIP_GUARD_ON_H4_INVALID = os.getenv(
    "FLIP_GUARD_ON_H4_INVALID", "true").lower() in ("1", "true", "yes", "on")
FLIP_GUARD_ON_VOTE_FLIP = os.getenv(
    "FLIP_GUARD_ON_VOTE_FLIP", "true").lower() in ("1", "true", "yes", "on")
# Weighted votes: liquidity senses danger for shorts, so it carries more
# weight than the trend/momentum filters. Weights are per-filter.
# Every filter carries a distinct weight so exact ties are rare. Values are
# deliberately non-round (and pairwise non-additive) so no combination of
# ordinary filters equals another. Liquidity is highest.
DIRECTIONAL_WEIGHTS = {
    "LIQ": float(os.getenv("DIRECTIONAL_W_LIQ", "3.13")),
    "DEPTH": float(os.getenv("DIRECTIONAL_W_DEPTH", "1.71")),
    "BTC": float(os.getenv("DIRECTIONAL_W_BTC", "1.43")),
    "FNG": float(os.getenv("DIRECTIONAL_W_FNG", "1.09")),
    "BULL": float(os.getenv("DIRECTIONAL_W_BULL", "0.97")),
    "MACRO": float(os.getenv("DIRECTIONAL_W_MACRO", "1.19")),
    "RSI": float(os.getenv("DIRECTIONAL_W_RSI", "1.07")),
    "GATE": float(os.getenv("DIRECTIONAL_W_GATE", "1.31")),
    "HOLLOW": float(os.getenv("DIRECTIONAL_W_HOLLOW", "1.62")),
    "ADX": float(os.getenv("DIRECTIONAL_W_ADX", "1.24")),
}
# Liquidity warning asymmetry: when liquidation reads long-flush (danger for
# shorts), it votes harder than when it merely favors shorts.
DIRECTIONAL_LIQ_DANGER_MULT = float(os.getenv("DIRECTIONAL_LIQ_DANGER_MULT", "1.5"))
# Order-book votes get a high-value amplifier when the imbalance is strong.
# A book that is heavily one-sided is a stronger directional signal than a
# marginal bias, so it votes harder (up to +50% weight at max strength).
DIRECTIONAL_ORDERBOOK_HIGH_VALUE = os.getenv("DIRECTIONAL_ORDERBOOK_HIGH_VALUE", "true").lower() in ("1", "true", "yes", "on")
DIRECTIONAL_ORDERBOOK_STRENGTH_BOOST = float(os.getenv("DIRECTIONAL_ORDERBOOK_STRENGTH_BOOST", "0.5"))
# Imbalance magnitude that counts as "max strength" for the boost (0.60 = 60%).
DIRECTIONAL_ORDERBOOK_STRENGTH_FULL = float(os.getenv("DIRECTIONAL_ORDERBOOK_STRENGTH_FULL", "0.60"))
# When true, the directional filters/gates (FNG, liquidation, depth, TP-room,
# entry gate) only cast votes; they never hard-block a trade. The aggregate
# regime decides direction and sizing. Genuine risk controls (disabled
# strategy, daily loss, margin, min qty, cooldowns) still apply.
DIRECTIONAL_VOTE_ONLY = os.getenv("DIRECTIONAL_VOTE_ONLY", "true").lower() in ("1", "true", "yes", "on")
# ----------------------------------------------------------------------
# Vote-driven entry gate (the single execute toggle).
# The aggregate vote no longer merely scales size: it decides whether a side
# may trade, at what leverage ceiling, and whether a probe is required.
#   price >= VWAP band  + liquidity favors long  -> LONG allowed, 1x..2x
#   price <= VWAP band  + liquidity favors short -> SHORT allowed, 1x..5x
#   any other combination                        -> SHORT probe, 4/4 funnel only
# A side whose aggregate vote opposes it is rejected. Votes are the only
# hard blocker: the legacy filters still vote, they no longer reject.
ENTRY_GATE_ENABLED = os.getenv("ENTRY_GATE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
# Sideways band around the 24H VWAP where neither side has a VWAP edge.
ENTRY_GATE_VWAP_BAND_PCT = max(0.0, float(os.getenv("ENTRY_GATE_VWAP_BAND_PCT", "1.0")))
# Leverage ceilings per side when the gate grants a full (non-probe) entry.
ENTRY_GATE_LONG_MIN_LEV = max(0.0, float(os.getenv("ENTRY_GATE_LONG_MIN_LEV", "1.0")))
ENTRY_GATE_LONG_MAX_LEV = max(ENTRY_GATE_LONG_MIN_LEV,
                              float(os.getenv("ENTRY_GATE_LONG_MAX_LEV", "2.0")))
ENTRY_GATE_SHORT_MIN_LEV = max(0.0, float(os.getenv("ENTRY_GATE_SHORT_MIN_LEV", "1.0")))
ENTRY_GATE_SHORT_MAX_LEV = max(ENTRY_GATE_SHORT_MIN_LEV,
                               float(os.getenv("ENTRY_GATE_SHORT_MAX_LEV", "5.0")))
# A probe is always 1x and needs the full 4/4 funnel.
ENTRY_GATE_PROBE_LEV = max(0.0, float(os.getenv("ENTRY_GATE_PROBE_LEV", "1.0")))
ENTRY_GATE_PROBE_REQUIRE_STRICT = os.getenv(
    "ENTRY_GATE_PROBE_REQUIRE_STRICT", "true").lower() in ("1", "true", "yes", "on")
# When true, every short (not only a probe) also needs the full 4/4 funnel.
ENTRY_GATE_SHORT_REQUIRE_STRICT = os.getenv(
    "ENTRY_GATE_SHORT_REQUIRE_STRICT", "false").lower() in ("1", "true", "yes", "on")
# When true, the aggregate vote must also name the side (not just VWAP +
# liquidity): a NEUTRAL vote does not grant a full entry.
ENTRY_GATE_REQUIRE_VOTE_WIN = os.getenv(
    "ENTRY_GATE_REQUIRE_VOTE_WIN", "false").lower() in ("1", "true", "yes", "on")
# Vote-to-leverage: the Governor sets the entry base leverage and the winning
# side's share of the directional vote may raise it toward the approved cap.
# Vote never scales the slot's structural margin allocation.
VOTE_LEVERAGE_SCALE_ENABLED = os.getenv(
    "VOTE_LEVERAGE_SCALE_ENABLED",
    os.getenv("VOTE_BUDGET_SCALE_ENABLED", "true"),
).lower() in ("1", "true", "yes", "on")
# Open positions are resized when the vote changes. Vote may increase the
# effective leverage applied to the slot allocation, never shrink it.
VOTE_POSITION_RESIZE_ENABLED = os.getenv(
    "VOTE_POSITION_RESIZE_ENABLED", "true").lower() in ("1", "true", "yes", "on")
VOTE_POSITION_RESIZE_INTERVAL_SECS = max(
    5.0, float(os.getenv("VOTE_POSITION_RESIZE_INTERVAL_SECS", "60")))
VOTE_POSITION_RESIZE_MIN_DELTA_PCT = max(
    1.0, float(os.getenv("VOTE_POSITION_RESIZE_MIN_DELTA_PCT", "8")))
# Hollow-book flow booster: a run of empty whole-number levels is a path for
# aggressive flow. When the book profile shows hollow levels on a side and the
# taker/flow momentum points the same way, that side's vote is amplified.
VOTE_HOLLOW_BOOST_ENABLED = os.getenv("VOTE_HOLLOW_BOOST_ENABLED", "true").lower() in ("1", "true", "yes", "on")
VOTE_HOLLOW_BOOST = max(0.0, float(os.getenv("VOTE_HOLLOW_BOOST", "0.35")))  # +35% weight
# Validated full-year candidate: the four short engines below, plus the
# fixed-1x bull overlay. Every unused replacement strategy was tested and none
# beat this pool; see sim/profile_sweep/catalog.md.
DEFAULT_DISABLED_STRATS = (
    "MFI_STOCH,FT_SNIPER,CMO_SNIPER,FT_STOCH,HILBERT_CREST,OBI_ROUND_25,"
    "HYBRID_CMO_RIBBON,HYBRID_WAV_RIBBON,ELDER_RAY,GLOBAL_CVD,MOM_PPO,"
    "OBI_ROUND_1,FRACTAL_WAV,CYCLE_DPO,CMO_VOLBAND,WAVELET_OSC,TREND_KST,"
    "APEX_CONF"
)
DEFAULT_REDUCED_STRATS = ""


def _parse_tier_overrides(raw: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for item in (raw or "").split(","):
        if not item.strip() or ":" not in item:
            continue
        key, tier = item.split(":", 1)
        try:
            out[key.strip()] = max(1, min(4, int(tier.strip())))
        except ValueError:
            continue
    return out

def _env_set_here(name: str) -> set[str]:
    return {item.strip() for item in os.getenv(name, "").split(",") if item.strip()}


DISABLED_STRATEGIES = _env_set_here("DISABLED_STRATEGIES")
REDUCED_STRATEGIES = _env_set_here("REDUCED_STRATEGIES")
# Manual exits are the user's decision, so they never count toward a strategy's losing streak.
MANUAL_EXIT_PREFIXES = ("SHORTCUT", "MANUAL")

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

LOG_DIR = os.getenv("LOG_DIR", "/root/v14-bot/logs")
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


class _DashboardTerminalFilter(logging.Filter):
    """Only let the rendered screen frame reach stdout.

    Operational events still go to the log file and the in-memory event buffer;
    printing them directly would push the fixed TUI frame off-screen.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        return bool(getattr(record, "dashboard", False)
                    or getattr(sys.stdout, "_v14_dashboard_passthrough", False))


class _DashboardEventBuffer(logging.Handler):
    """Keep the most recent operational messages for the dashboard event pane."""

    def __init__(self, maxlen: int = 120):
        super().__init__()
        self.events = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "dashboard", False):
            return
        try:
            message = record.getMessage()
        except Exception:
            return
        for line in message.splitlines():
            line = line.strip()
            if line:
                self.events.append(line)


dash_events = _DashboardEventBuffer()
dash_logger.addHandler(dash_events)

s_handler = logging.StreamHandler(sys.stdout)
s_handler.setFormatter(logging.Formatter("%(message)s"))
s_handler.addFilter(_DashboardTerminalFilter())
dash_logger.addHandler(s_handler)

# Local console logging for observability when testing outside Vultr.
# Vultr headless runs keep file-only logging unless V14_CONSOLE_LOG=1.
if os.getenv("V14_CONSOLE_LOG", "").lower() in ("1", "true", "yes"):
    c_handler = logging.StreamHandler(sys.stdout)
    c_handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s"))
    logger.addHandler(c_handler)
    # Also surface operational (non-dashboard) messages on stdout locally.
    dc_handler = logging.StreamHandler(sys.stdout)
    dc_handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s"))
    dash_logger.addHandler(dc_handler)


# --- Decision trace (structured JSONL) -------------------------------------
# One JSON line per decision the strategy/exit logic makes, written to
# ``$V14_TRACE_LOG`` (default ``$LOG_DIR/decision_trace.jsonl``). It is the
# fastest way to see *why* the book did or did not do something without
# grepping free-text logs: every fee-gate reject, entry-spacing reject, TP1
# hit, post-TP1 lock, time stop and entry is one record with its numbers.
# Disabled with V14_TRACE=0. Failures never raise into the engine.
TRACE_ENABLED = os.getenv("V14_TRACE", "1").lower() not in ("0", "false", "no", "off")
TRACE_LOG_PATH = os.getenv("V14_TRACE_LOG")

def trace(event: str, **fields: Any) -> None:
    """Append one structured decision record to the trace JSONL."""
    if not TRACE_ENABLED:
        return
    try:
        import json as _json
        path = TRACE_LOG_PATH or os.path.join(LOG_DIR, "decision_trace.jsonl")
        rec = {"ts": round(time.time(), 3), "event": str(event)}
        for key, value in fields.items():
            if isinstance(value, float):
                rec[key] = round(value, 6)
            else:
                rec[key] = value
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(_json.dumps(rec, default=str) + "\n")
    except Exception:
        pass


def trace_metrics(prefix: str = "") -> Dict[str, float]:
    """Aggregate the trace file into per-event counts and numeric summaries.

    Returns ``{"<prefix>event.count": n, "<prefix>event.<field>.mean": v, ...}``
    so a replay/summary can embed it without parsing JSONL again.
    """
    path = TRACE_LOG_PATH or os.path.join(LOG_DIR, "decision_trace.jsonl")
    out: Dict[str, float] = {}
    try:
        sums: Dict[tuple, float] = {}
        counts: Dict[str, int] = {}
        numeric: Dict[tuple, int] = {}
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                ev = str(rec.get("event") or "")
                if not ev:
                    continue
                counts[ev] = counts.get(ev, 0) + 1
                for key, value in rec.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        sums[(ev, key)] = sums.get((ev, key), 0.0) + float(value)
                        numeric[(ev, key)] = numeric.get((ev, key), 0) + 1
        for ev, n in counts.items():
            out[f"{prefix}{ev}.count"] = float(n)
        for (ev, key), total in sums.items():
            n = numeric[(ev, key)]
            if n:
                out[f"{prefix}{ev}.{key}.mean"] = round(total / n, 6)
    except OSError:
        pass
    return out


@dataclass
class PhysicalSlot:
    """Fixed Sovereign Physical Slot holding dedicated margin budget & leverage."""
    slot_no: int              # 1 to 7 for shorts; long overlay is separate
    tier: int                 # 1 (5x), 2 (4x), 3 (3x), 4 (2x), 5 (1x)
    max_lev: float            # 5.0, 4.0, 3.0, 2.0, 1.0
    budget_pct: float         # per-slot entry-notional budget, fixed by tier
    conviction: str = "NORMAL"
    reserved_for: Optional[str] = None
    tp1_r: float = 1.6
    tp2_r: float = 3.2
    sl_atr_mult: float = 1.0   # engine-owned stop-distance cap (ATR multiple)
    time_stop_min: float = 360.0
    tier_label: str = ""
    # Engine-owned exit policy, resolved at entry. Strategies cannot set these.
    be_r: float = BE_TRIGGER_R
    trailing_start_r: float = TRAIL_START_R
    trailing_distance_r: float = TRAIL_DISTANCE_R
    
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
    tp1_hit_time: float = 0.0
    tp1_locked: bool = False
    last_recheck_time: float = 0.0
    last_flip_guard_time: float = 0.0
    tp1_realized_usd: float = 0.0
    be_active: bool = False
    vol_locked: bool = False
    scale_stage: int = 0       # 1: 1x Probe, 2: Full Leverage
    entry_lev: float = 0.0     # leverage actually applied by the Governor/gate
    entry_cap: float = 0.0     # configured slot leverage cap at fill time
    allocated_margin: float = 0.0          # structural slot margin for this lease
    governor_base_leverage: float = 0.0    # Governor-owned base leverage
    vote_leverage_at_entry: float = 0.0    # leverage applied when lease opened
    vote_leverage_peak: float = 0.0        # highest applied leverage (ratchet)
    # Legacy vote-budget fields remain readable for old saved state only.
    vote_base_notional: float = 0.0
    vote_governor_leverage: float = 0.0
    vote_budget_at_entry: float = 0.0
    vote_budget_peak: float = 0.0
    last_vote_resize_at: float = 0.0
    order_id: Optional[str] = None
    stop_order_id: Optional[str] = None
    tp2_order_id: Optional[str] = None
    stop_armed_price: float = 0.0   # trigger price of this slot's own exchange stop order
    stop_armed_size: float = 0.0
    conviction_score: float = 0.0   # score at entry, used for same-tier preemption
    mfe: float = 0.0                # max favorable excursion since entry (direction-normalized %)
    mae: float = 0.0                # max adverse excursion since entry (direction-normalized %)
    direction: str = "short"        # hedge mode: this lease's side (long/short)
    # Ladder entry ledger: budget split into fixed chunks across a price band.
    ladder_total_chunks: int = 0    # total rungs (e.g. 30)
    ladder_max_chunks: int = 0      # affordable rungs at pair floor + budget
    ladder_chunk_index: int = 0     # next chunk to fire (1-based, e.g. 1 of 30)
    ladder_lower_band: float = 0.0  # lower band price of the ladder range
    ladder_upper_band: float = 0.0  # upper band price of the ladder range
    ladder_anchor_price: float = 0.0  # original signal price for vote-sized planning
    # Opposite-signal staged transfer ledger. A target slot records the old
    # profitable slot it is taking over; the source records its target and the
    # quantity/PnL already transferred in partial reduce-only closes.
    transfer_source_slot_no: int = 0
    transfer_target_slot_no: int = 0
    transfer_pending_qty: float = 0.0
    transfer_closed_qty: float = 0.0
    transfer_realized_usd: float = 0.0
    transfer_mode: str = ""

    def __post_init__(self):
        self.tier_label = f"{self.conviction} ({self.max_lev:.0f}x)"

    def reset(self):
        self.occupied = False
        # The long-only reservation is structural and must survive resets;
        # otherwise the extra 1x slot would drift into the short pool.
        if self.reserved_for != "LONG_ONLY":
            self.reserved_for = None
        self.active_strat_key = None
        self.entry_price = 0.0
        self.sl_price = 0.0
        self.sl_dist = 0.0
        self.tp1_price = 0.0
        self.tp2_price = 0.0
        self.direction = "short"
        # Exit geometry belongs to the active lease. Leaving the old
        # strategy's multiples behind makes a freed slot look as though it
        # still has recommended R/TP/BE values.
        self.tp1_r = 0.0
        self.tp2_r = 0.0
        self.be_r = BE_TRIGGER_R
        self.time_stop_min = 360.0
        self.trailing_start_r = TRAIL_START_R
        self.trailing_distance_r = TRAIL_DISTANCE_R
        self.size = 0.0
        self.entry_time = 0.0
        self.tp1_hit = False
        self.tp1_hit_time = 0.0
        self.tp1_locked = False
        self.last_recheck_time = 0.0
        self.tp1_realized_usd = 0.0
        self.be_active = False
        self.vol_locked = False
        self.scale_stage = 0
        self.entry_lev = 0.0
        self.entry_cap = 0.0
        self.allocated_margin = 0.0
        self.governor_base_leverage = 0.0
        self.vote_leverage_at_entry = 0.0
        self.vote_leverage_peak = 0.0
        self.vote_base_notional = 0.0
        self.vote_governor_leverage = 0.0
        self.vote_budget_at_entry = 0.0
        self.vote_budget_peak = 0.0
        self.last_vote_resize_at = 0.0
        self.mae = 0.0
        self.order_id = None
        self.stop_order_id = None
        self.tp2_order_id = None
        self.mae = 0.0
        self.ladder_total_chunks = 0
        self.ladder_max_chunks = 0
        self.ladder_chunk_index = 0
        self.ladder_lower_band = 0.0
        self.ladder_upper_band = 0.0
        self.ladder_anchor_price = 0.0
        self.transfer_source_slot_no = 0
        self.transfer_target_slot_no = 0
        self.transfer_pending_qty = 0.0
        self.transfer_closed_qty = 0.0
        self.transfer_realized_usd = 0.0
        self.transfer_mode = ""
        self.tp2_order_id = None
        self.stop_armed_price = 0.0
        self.stop_armed_size = 0.0
        self.conviction_score = 0.0
        self.mfe = 0.0


@dataclass
class StrategyProfile:
    """Strategy Definition evaluated in background, leasing physical slots on strike."""
    key: str
    name: str
    tier: int                  # Preferred Tier (1=5x, 2=4x, 3=3x, 4=2x, 5=1x)
    weight: int                # Higher weight gets precedence in FCFS dispatch
    tp1_r: float
    tp2_r: float
    win_rate: float            # 1-Year Historical Benchmark Win Rate (%)
    max_dd: float              # 1-Year Benchmark Max DD (%)
    domain: str = ""           # Strategy mathematical domain
    timeframe: str = "5m"      # Locked analysis timeframe declared by the plugin
    annual_trades: Optional[int] = None  # Measured one-year signal frequency

    
    # Runtime Proximity & Signal Tracking
    proximity_pct: float = -100.0
    proximity_desc: str = "Calibrating"
    triggered_at: float = 0.0      # last time this strategy emitted a fresh trigger
    last_exit_time: float = 0.0    # entry cooldown starts at the exit timestamp
    last_exit_reason: str = ""     # audit/debug for the cooldown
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
    last_conviction: str = "NORMAL"
    last_conviction_score: float = 0.0
    time_stop_min: float = 360.0
    last_margin_reject_time: float = 0.0   # backoff after a broker margin rejection
    last_margin_reject_msg: str = ""      # last rejection reason, for the dashboard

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
    def __init__(self, plugin_dir=None):
        self.market = MARKET
        self.settle = SETTLE
        self.dry_run = DRY_RUN
        self.copy_paper_signals = os.getenv("COPIER_PAPER_SIGNALS", "0").strip().lower() in (
            "1", "true", "yes", "on")
        # Startup preflight is required before any source entry can emit a
        # copier signal.  The order hook keeps exits available if preflight fails.
        self.trade_setup_ready = False
        self._copier_setup_ready_users = set()
        self.base_leverage = BASE_LEVERAGE

        # CCXT Setup
        exchange_config = {
            "apiKey": API_KEY,
            "secret": API_SECRET,
            "enableRateLimit": True,
            "options": {"defaultType": "swap"},
        }
        self.exchange = ccxtpro.gate(exchange_config)
        self._install_copier_order_hooks()

        # ----------------------------------------------------------------------
        # 1. 7 FIXED SHORT SLOTS + 1 LONG SLOT (Holds Budget & Leverage)
        # ----------------------------------------------------------------------
        # Five decreasing tier budgets, each split across that tier's slots:
        # 5x = 40%, 4x = 30%, 3x = 20%, 2x = 7%, 1x = 3% entry notional.
        # Slot book is explicit and testable. CONVICTION_LAYOUT gives the
        # broker a RISKY 1x, BALANCED 2x, NORMAL 3x, and HIGH 5x book. The
        # legacy layouts remain available for reproducible A/B replays.
        default_layout = "dual" if CONVICTION_ROUTING else "10"
        layout = os.getenv("SLOT_LAYOUT", default_layout).strip().lower()
        per_slot_budget_layout = layout in (
            "governor3", "governor-3", "gov3", "3gov",
            "3", "3slot", "3-slot", "compact3", "compact-3",
            "governor5", "governor-5", "gov5", "5gov")
        # The compact main book spends its full configured margin budget
        # directly on the three slots instead of re-splitting by leverage tier.
        self._per_slot_budget = per_slot_budget_layout
        budget_scale = float(os.getenv("SLOT_BUDGET_SCALE", "1.0"))
        # Leverage ceiling the Governor may award (default 5x). Raising this
        # only lifts the slots that already carry the top ceiling; lower tiers
        # keep their conservative 4x/3x/2x/1x caps so risk stays tier-graded.
        gov_ceil = max(5.0, min(10.0, float(
            os.getenv("GOVERNOR_MAX_LEVEL", "5") or 5)))
        if layout in ("conviction", "conviction7", "conviction-7", "7",
                      "7slot", "7-slot"):
            specs = [
                (1, 1, gov_ceil, 0.155, "HIGH"),
                (2, 2, 4.0, 0.120, "NORMAL"),
                (3, 3, 3.0, 0.082, "NORMAL"),
                (4, 4, 2.0, 0.082, "BALANCED"),
                (5, 4, 2.0, 0.082, "BALANCED"),
                (6, 5, 1.0, 0.082, "RISKY"),
                (7, 5, 1.0, 0.082, "RISKY"),
            ]
        elif layout in ("conviction10", "conviction-10", "10", "10slot",
                         "10-slot"):
            specs = [
                (1, 1, 5.0, 0.155, "HIGH"),
                (2, 1, 5.0, 0.155, "HIGH"),
                (3, 2, 4.0, 0.120, "NORMAL"),
                (4, 2, 4.0, 0.120, "NORMAL"),
                (5, 3, 3.0, 0.082, "NORMAL"),
                (6, 3, 3.0, 0.082, "NORMAL"),
                (7, 4, 2.0, 0.082, "BALANCED"),
                (8, 4, 2.0, 0.082, "BALANCED"),
                (9, 5, 1.0, 0.082, "RISKY"),
                (10, 5, 1.0, 0.082, "RISKY"),
            ]
        elif layout in ("5", "5slot", "5-slot"):
            specs = [
                (1, 1, 5.0, 0.155, "HIGH"),
                (2, 2, 4.0, 0.120, "NORMAL"),
                (3, 2, 4.0, 0.120, "NORMAL"),
                (4, 3, 3.0, 0.082, "RISKY"),
                (5, 3, 3.0, 0.082, "RISKY"),
            ]
        elif layout in ("governor5", "governor-5", "gov5", "5gov"):
            # One shared slot per Governor tier. Every slot carries the same
            # ceiling: 20% margin at 5x = 1/5 of the 5x book (one equity unit
            # of notional). The Governor caps leverage per entry.
            specs = [
                (1, 1, gov_ceil, 0.20, "HIGH"),
                (2, 2, gov_ceil, 0.20, "NORMAL"),
                (3, 3, gov_ceil, 0.20, "NORMAL"),
                (4, 4, gov_ceil, 0.20, "BALANCED"),
                (5, 5, gov_ceil, 0.20, "RISKY"),
            ]
        elif layout in ("dual", "2slot", "2-slot", "2"):
            # Two-slot main book: one dedicated LONG slot, one dedicated SHORT
            # slot. Prevents multiple shorts at the same price from pulling
            # against each other; each side picks independently by score.
            # Budget and leverage come from master.json (main_slots).
            _sc1 = MAIN_SLOT_CONFIG.get(1, {"budget_pct": 10.0, "max_lev": 3.0})
            _sc2 = MAIN_SLOT_CONFIG.get(2, {"budget_pct": 30.0, "max_lev": 5.0})
            specs = [
                (1, 5, float(_sc1["max_lev"]), _sc1["budget_pct"] / 100.0, "BALANCED"),   # main-01: LONG_ONLY
                (2, 1, float(_sc2["max_lev"]) if float(_sc2["max_lev"]) > 0 else gov_ceil, _sc2["budget_pct"] / 100.0, "BALANCED"),  # main-02: SHORT_ONLY
            ]
            # Slot 1 is the long slot; skip the extra LONG_ONLY_1X_SLOT below.
            skip_extra_long = True
        elif per_slot_budget_layout:
            # Spacing already caps the main book to about three concurrent
            # rungs. Keep only three shared slots and redistribute the full
            # main-book margin budget equally: 33.33% per slot.
            specs = [
                (1, 1, gov_ceil, 1.0 / 3.0, "HIGH"),
                (2, 2, gov_ceil, 1.0 / 3.0, "NORMAL"),
                (3, 5, gov_ceil, 1.0 / 3.0, "RISKY"),
            ]
            skip_extra_long = False
        elif layout in ("4", "4slot", "4-slot", "compact"):
            specs = [
                (1, 1, 5.0, 0.155, "HIGH"),
                (2, 2, 4.0, 0.120, "NORMAL"),
                (3, 3, 3.0, 0.082, "RISKY"),
                (4, 4, 1.0, float(os.getenv("SLOT_1X_BUDGET_PCT", "1.0")), "RISKY"),
            ]
        else:
            specs = [
                (1, 1, 5.0, 0.155, "HIGH"), (2, 1, 5.0, 0.155, "HIGH"), (3, 1, 5.0, 0.155, "HIGH"),
                (4, 2, 4.0, 0.120, "NORMAL"), (5, 2, 4.0, 0.120, "NORMAL"), (6, 2, 4.0, 0.120, "NORMAL"),
                (7, 3, 3.0, 0.082, "RISKY"), (8, 3, 3.0, 0.082, "RISKY"), (9, 3, 3.0, 0.082, "RISKY"),
                (10, 4, 1.0, float(os.getenv("SLOT_1X_BUDGET_PCT", "1.0")), "RISKY"),
            ]
        self.slots: Dict[int, PhysicalSlot] = {
            slot_no: PhysicalSlot(
                slot_no=slot_no, tier=tier, max_lev=max_lev,
                budget_pct=budget_pct * budget_scale, conviction=conviction,
                tp1_r=CONVICTION_PROFILES[conviction]["tp1_r"],
                tp2_r=CONVICTION_PROFILES[conviction]["tp2_r"],
                be_r=CONVICTION_PROFILES[conviction]["be_r"],
                sl_atr_mult=CONVICTION_PROFILES[conviction]["sl_atr_mult"],
                time_stop_min=CONVICTION_PROFILES[conviction]["time_stop_min"],
                reserved_for=(
                    "LONG_ONLY"
                    if layout in ("dual", "2slot", "2-slot", "2") and slot_no == 1
                    else "SHORT_ONLY"
                    if layout in ("dual", "2slot", "2-slot", "2") and slot_no == 2
                    else None),
            )
            for slot_no, tier, max_lev, budget_pct, conviction in specs
        }
        # A tier's total budget is split equally among its physical short
        # slots. Keep the per-slot field populated for dashboards and legacy
        # callers, but treat the tier total as the authoritative allocation.
        tier_counts = {}
        for slot in self.short_slots():
            tier_counts[slot.tier] = tier_counts.get(slot.tier, 0) + 1
        for slot in self.short_slots():
            if layout in ("governor5", "governor-5", "gov5", "5gov"):
                # Equal per-slot allocation: 1/5 of the 5x notional book.
                slot.budget_pct = 0.20 * budget_scale
            elif per_slot_budget_layout:
                slot.budget_pct = (1.0 / 3.0) * budget_scale
            else:
                total_pct = TIER_TOTAL_BUDGET_PCT.get(slot.tier, 0.0) * budget_scale
                slot.budget_pct = (total_pct / 100.0 / tier_counts[slot.tier]
                                   if tier_counts[slot.tier] else 0.0)
        # Dual layout: honor master.json per-slot budget_pct instead of the
        # tier-based override above, so operators can tune each slot manually
        # via settings/params (master config is the source of truth).
        if layout in ("dual", "2slot", "2-slot", "2"):
            for slot in self.short_slots():
                sc = MAIN_SLOT_CONFIG.get(slot.slot_no)
                if sc is not None:
                    slot.budget_pct = float(sc["budget_pct"]) / 100.0 * budget_scale
        # Flex long slot. This is an extra slot, not part of
        # the short book. Its leverage may vary inside the configured 1x-2x
        # range; the budget is margin and never borrows from short tiers.
        # Skip for dual layout: slot 1 is already the dedicated LONG slot.
        if (os.getenv("LONG_ONLY_1X_SLOT", "true").lower() == "true"
                and not skip_extra_long):
            long_slot_no = max(self.slots) + 1
            self.slots[long_slot_no] = PhysicalSlot(
                slot_no=long_slot_no, tier=5, max_lev=LONG_FLEX_SLOT_MAX_LEV,
                budget_pct=LONG_FLEX_SLOT_BUDGET_PCT / 100.0 * budget_scale,
                conviction="RISKY", reserved_for="LONG_ONLY",
            )

        # ----------------------------------------------------------------------
        # 2. 22 ELITE AUDITED STRATEGY POOL (Pluggable Signals Leasing Slots)
        # ----------------------------------------------------------------------
        self.strategy_pool: Dict[str, StrategyProfile] = {
            # === TIER 1 (5x ISOLATED | 30.0% BUDGET) - Ultra-Purity Snipers (64%+ to 94% WR, DD < 8%) ===
            "CVD_ACCEL_SNIPER": StrategyProfile("CVD_ACCEL_SNIPER", "CVD Acceleration Sniper", tier=1, weight=95, tp1_r=1.5, tp2_r=2.8, win_rate=94.1, max_dd=0.4, domain="2nd Deriv CVD Accel (PF 30.74, DD -0.4%)"),
            "TAKER_DELTA_BURST": StrategyProfile("TAKER_DELTA_BURST", "Taker Delta Impulsion", tier=1, weight=92, tp1_r=1.5, tp2_r=2.8, win_rate=94.1, max_dd=0.4, domain="Seller Taker Impulsion (PF 29.81, DD -0.4%)"),
            "MFI_STOCH": StrategyProfile("MFI_STOCH", "Dual MFI + Stoch Sniper", tier=1, weight=90, tp1_r=1.5, tp2_r=2.8, win_rate=85.7, max_dd=0.1, domain="Dual Overbought Exhaustion (PF 245.5, DD -0.11%)"),
            "FT_SNIPER": StrategyProfile("FT_SNIPER", "Fisher Gaussian Sniper", tier=1, weight=88, tp1_r=1.5, tp2_r=2.5, win_rate=75.0, max_dd=6.9, domain="Gaussian Dist (+162% PnL, DD -6.9% at 1x)"),
            "CMO_SNIPER": StrategyProfile("CMO_SNIPER", "CMO 50 Prop Sniper", tier=1, weight=85, tp1_r=1.5, tp2_r=2.5, win_rate=72.0, max_dd=6.9, domain="Velocity Exhaust (+126% PnL, DD -6.9% at 1x)"),
            "FT_STOCH": StrategyProfile("FT_STOCH", "Fisher StochRSI Confluence", tier=1, weight=83, tp1_r=1.5, tp2_r=2.5, win_rate=64.5, max_dd=7.1, domain="Gaussian StochRSI Confluence (PF 1.31)"),
            "HILBERT_CREST": StrategyProfile("HILBERT_CREST", "Hilbert Cycle Turnaround", tier=1, weight=82, tp1_r=1.8, tp2_r=3.2, win_rate=63.6, max_dd=7.9, domain="DSP Phase Crest (PF 2.42, DD -7.9%)"),
            "OBI_ROUND_25": StrategyProfile("OBI_ROUND_25", "OBI .50 Major Reject", tier=1, weight=78, tp1_r=1.8, tp2_r=3.0, win_rate=60.4, max_dd=12.2, domain="Microstructure .50 Sweep (PF 2.05)"),

            # === TIER 2 (4x ISOLATED | 25.0% BUDGET) - Microstructure Delta & Trend Breakouts (51% to 68% WR) ===
            "HYBRID_CMO_RIBBON": StrategyProfile("HYBRID_CMO_RIBBON", "Hybrid CMO + Ribbon", tier=2, weight=75, tp1_r=2.0, tp2_r=3.5, win_rate=67.6, max_dd=15.5, domain="Velocity Trend Waterfall (+97% PnL)"),
            "HYBRID_WAV_RIBBON": StrategyProfile("HYBRID_WAV_RIBBON", "Hybrid Wavelet + Trend", tier=2, weight=72, tp1_r=2.0, tp2_r=3.5, win_rate=66.7, max_dd=16.2, domain="Wavelet Trend Confluence (+205% PnL)"),
            "ELDER_RAY": StrategyProfile("ELDER_RAY", "Elder Ray Bear Thrust", tier=2, weight=68, tp1_r=2.0, tp2_r=3.8, win_rate=58.2, max_dd=18.4, domain="Bear Power Slope (+75% PnL, DD -18.4%)"),
            "GLOBAL_CVD": StrategyProfile("GLOBAL_CVD", "Global Calmar CVD Delta", tier=2, weight=65, tp1_r=2.0, tp2_r=4.0, win_rate=52.8, max_dd=22.3, domain="30m CVD Divergence (+174% PnL, Calmar 7.8)"),
            "CARTER_SQZ": StrategyProfile("CARTER_SQZ", "Carter Squeeze Breakout", tier=2, weight=64, tp1_r=1.8, tp2_r=3.2, win_rate=58.0, max_dd=14.2, domain="Keltner BB Squeeze Release (PF 1.72)"),
            "MOM_PPO": StrategyProfile("MOM_PPO", "Momentum PPO Pulse", tier=2, weight=63, tp1_r=1.8, tp2_r=3.2, win_rate=63.2, max_dd=15.8, domain="PPO 12/26 Bearish Cross (+145% PnL)"),
            "OBI_ROUND_1": StrategyProfile("OBI_ROUND_1", "OBI .00 Round Reject", tier=2, weight=62, tp1_r=1.8, tp2_r=3.0, win_rate=51.8, max_dd=10.8, domain="Psychological .00 Sweep (DD -10.8%)"),
            "FRACTAL_WAV": StrategyProfile("FRACTAL_WAV", "Fractal Wavelet Confluence", tier=2, weight=60, tp1_r=1.8, tp2_r=3.2, win_rate=51.1, max_dd=13.1, domain="Fractal Band Reversal (PF 1.68, DD -13.1%)"),

            # === TIER 3 (3x ISOLATED | 3.5% BUDGET) - High-Yield Compounding Titans & Fair-Value Anchors ===
            "CYCLE_DPO": StrategyProfile("CYCLE_DPO", "Cycle DPO Crest Runner", tier=3, weight=58, tp1_r=1.9, tp2_r=3.8, win_rate=65.4, max_dd=25.7, domain="Cyclic Displace (+138% to +655% PnL Champion)"),
            "CMO_VOLBAND": StrategyProfile("CMO_VOLBAND", "CMO Dynamic Vol Band", tier=3, weight=56, tp1_r=1.8, tp2_r=3.0, win_rate=65.8, max_dd=12.0, domain="Vol Envelope (+75% to +300% PnL, Calmar 10.7)"),
            "WAVELET_OSC": StrategyProfile("WAVELET_OSC", "Wavelet Multi-Scale", tier=3, weight=54, tp1_r=1.8, tp2_r=3.2, win_rate=64.3, max_dd=16.6, domain="Multi-Spectral Fusion (+79% to +310% PnL)"),
            "TREND_KST": StrategyProfile("TREND_KST", "Trend KST Multi-ROC", tier=2, weight=52, tp1_r=1.8, tp2_r=3.5, win_rate=58.5, max_dd=18.5, domain="Know Sure Thing 4-ROC Runner (+120% PnL)"),
            "APEX_CONF": StrategyProfile("APEX_CONF", "Apex Power Confluence", tier=3, weight=50, tp1_r=2.2, tp2_r=11.0, win_rate=50.0, max_dd=23.5, domain="4H AVWAP + Volume Confluence (+127% PnL)"),
            "PROP_VWAS": StrategyProfile("PROP_VWAS", "Prop Shield VWAS Session", tier=3, weight=48, tp1_r=2.0, tp2_r=4.0, win_rate=54.2, max_dd=21.0, domain="VWAS Spread Compression + OBV Flow")
        }
        for key, tier in _parse_tier_overrides(os.getenv("STRATEGY_TIER_OVERRIDES", "")).items():
            if key in self.strategy_pool:
                self.strategy_pool[key].tier = tier
        self.waiting_queue: List[Dict[str, Any]] = []  # Waiting queue when slots of a tier are full

        self.current_price = 0.0
        self.account_equity = 10000.0
        # Baseline capital for this bot run. PnL% is measured against this, not
        # the live (changing) equity, so the reported return is the true run
        # return on starting capital. Captured once on first real balance load.
        self.start_equity = 0.0
        self.start_equity_set = False
        # The capital actually at risk at run start: the configured slot margin
        # budgets, not total account equity. Realized PnL% is measured against
        # this, so a small balance trading a leveraged book reports a return on
        # deployed margin rather than an inflated return on idle cash.
        self.start_margin = 0.0
        self.start_margin_set = False
        self.free_margin = 10000.0
        self.max_portfolio_notional_pct = max(0.0, MAX_PORTFOLIO_NOTIONAL_PCT)
        self.max_slot_notional_pct = max(0.0, MAX_SLOT_NOTIONAL_PCT)
        self.peak_notional = 0.0
        self.peak_notional_utilization_pct = 0.0
        self.peak_effective_leverage = 0.0
        self.peak_margin = 0.0
        self.budget_rebalance_count = 0
        self.budget_rebalance_trimmed_usd = 0.0
        self.budget_reclaim_count = 0
        self.budget_reclaim_freed_usd = 0.0
        self.macro_pass = False
        self.oversold_probe_only = False
        self.fng_value = None
        self.fng_classification = "unknown"
        self.fng_date = None
        # Liquidation flow state. ``liq_history`` is a rolling list of
        # (hour_ts, long_usd, short_usd) samples; the engine only needs the
        # latest 24-168 hours for dominance and spike normalization.
        self.liq_long_24h = 0.0
        self.liq_short_24h = 0.0
        self.liq_total_24h = 0.0
        self.liq_long_dominance = 0.5
        self.liq_short_dominance = 0.5
        self.liq_long_spike = 1.0
        self.liq_short_spike = 1.0
        self.liq_last_update = 0.0
        self.liq_last_fetch = 0.0
        self.liq_source = ""
        self.liq_history: deque = deque(maxlen=168)
        self.liq_last_error = ""
        self.liq_blocked_longs = 0
        self.liq_blocked_shorts = 0
        # Order-book depth state (whole-number levels within the configured
        # +/- band). ``depth_bid_usd``/``depth_ask_usd`` are summed notional.
        self.depth_bid_usd = 0.0
        self.depth_ask_usd = 0.0
        self.depth_bid_levels = 0
        self.depth_ask_levels = 0
        self.depth_mid = 0.0
        self.depth_imbalance = 0.0
        self.depth_bid_wall = 0.0
        self.depth_ask_wall = 0.0
        self.depth_bid_levels_map: Dict[int, float] = {}
        self.depth_ask_levels_map: Dict[int, float] = {}
        self.depth_bid_ladder: List[list] = []
        self.depth_ask_ladder: List[list] = []
        self.depth_bid_vacuum_levels = 0
        self.depth_ask_vacuum_levels = 0
        self.depth_vacuum_side = ""
        self.depth_thin_side = ""
        self.depth_last_update = 0.0
        self.depth_last_fetch = 0.0
        self.depth_last_error = ""
        self.depth_blocked_longs = 0
        self.depth_blocked_shorts = 0

        # BTC book-depth profile state
        self.depth_btc_bid_usd = 0.0
        self.depth_btc_ask_usd = 0.0
        self.depth_btc_imbalance = 0.0
        self.depth_btc_bid_ladder = []
        self.depth_btc_ask_ladder = []
        self.depth_btc_bias_side = ""
        self.depth_btc_imbalance_pct = 0.0
        self.depth_btc_last_update = 0.0
        self.depth_btc_last_fetch = 0.0
        self.macro_atr_1h = 0.50
        self.depth_bias_side = ""
        self.depth_bias_strength = 0.0
        self.depth_wall_distance_pct = 0.0
        self.depth_book_momentum = 0.0
        self.depth_prev_bid_usd = 0.0
        self.depth_prev_ask_usd = 0.0
        self.depth_prev_update = 0.0
        self.depth_breakout_side = ""
        self.depth_breakout_armed = False
        self.depth_breakout_time = 0.0
        self.macro_atr_4h = 0.0
        self.supertrend_4h = 0
        self.macro_atr_1d = 0.0
        self.macro_low_4h = 0.0
        self.macro_adx_1h = 25.0
        self.rsi_1h = 50.0
        self.volume_profile_poc_1h = 0.0
        self.volume_profile_vah_1h = 0.0
        self.volume_profile_poc_prev_1h = 0.0
        self.volume_probe_active = False
        self._prev_rsi_1h = None
        self._rsi_band = "normal"
        self._rsi_probe_direction = ""
        self._rsi_extreme_seen = False
        # Rule 2 memory: normal RSI (>30) fell into 20-30 and has not yet
        # produced its one allowed 1x entry after reclaiming 30. ``armed``
        # survives the return above 30 and is consumed by that entry.
        self._rsi_normal_dip_seen = False
        self._rsi_normal_dip_time = 0.0
        self._rsi_reclaim_armed_band = ""
        self.rsi_short_mode = "normal"
        self.rsi_short_reason = ""
        self.atr_ratio = 1.0
        self.market_state = 0
        self.macro_hold_reasons = []
        
        # Multi-Timeframe & 6-Stage Institutional Backtest Funnel State
        self.rolling_vwap_24h = 0.0
        self.bull_regime = False
        self.long_bull_active = False
        self.long_bull_entry = 0.0
        self.long_bull_mae = 0.0
        self.long_bull_peak = 0.0
        self.long_bull_mfe = 0.0
        self.long_bull_size = 0.0
        self.long_bull_leverage = 0.0
        self.long_bull_governor_base_leverage = 0.0
        self.long_bull_vote_leverage_at_entry = 0.0
        self.long_bull_vote_leverage_peak = 0.0
        self.long_bull_vote_budget_at_entry = 0.0
        self.long_bull_vote_budget_peak = 0.0
        self.long_bull_sl = 0.0
        self.long_bull_initial_sl = 0.0
        self.long_bull_tp1 = 0.0
        self.long_bull_tp = 0.0
        self.long_bull_tp1_dist = 0.0
        self.long_bull_tp1_hit = False
        self.long_bull_tp1_realized = 0.0
        # True while the long came from the extreme-oversold recovery path and
        # has not yet completed its 1x -> 2x confirmation scale-in.
        self.long_bull_recovery = False
        self.long_bull_mae = 0.0
        self.long_bull_be_active = False
        self.long_bull_trail_active = False
        self.long_bull_mfe = 0.0
        self.long_bull_entry_time = 0.0
        self.long_bull_last_exit_time = 0.0
        self.long_bull_bars_held = 0
        self.long_bull_regime_break_bars = 0
        self.long_bull_strat = None
        # Long overlay is a hard-1x position that reserves the dedicated 1x
        # slot. It never routes through conviction or borrows a higher tier.
        self.long_bull_slot_no: Optional[int] = None
        self.last_htf_update_time = 0.0
        self.cached_df_1d = None
        self.cached_df_4h = None
        self.cached_df_12h = None
        self.cached_df_1h = None
        self.cached_df_5m_24h = None
        self.d1_valid = True
        self.h4_valid = True
        self.h1_valid = True
        self.funnel_candle_ok = False
        self.funnel_sweep_ok = False
        self.funnel_volume_ok = False
        self.entry_volume_ratio = 0.0
        self.volume_level_reason = "warming"
        self.funnel_m15_ok = False
        self.funnel_pass_strict = False
        self.funnel_pass_relaxed = False
        # Long (bullish) funnel mirror
        self.funnel_candle_ok_long = False
        self.funnel_sweep_ok_long = False
        self.funnel_volume_ok_long = False
        self.funnel_m15_ok_long = False
        self.funnel_pass_strict_long = False
        self.funnel_pass_relaxed_long = False
        self.total_realized_pnl = 0.0
        self.total_closed_trades = 0
        self.total_win_trades = 0
        self.last_dash_time = 0.0
        self.engine_version = ENGINE_VERSION
        self.stats_file = STATS_FILE
        self._entry_counts: Dict[str, int] = {}
        # In-flight/idempotency guard: a broker timeout may hide an accepted
        # market order. Do not immediately submit the same slot intent again.
        self._entry_intents: Dict[str, float] = {}
        # Ladder Entry state: pending (unfilled) rungs per slot.
        # Key = slot_no (int), Value = list of rung dicts:
        #   {price, size, margin, order_id, filled: bool, filled_at, filled_price}
        self.ladder_rungs: Dict[int, list[dict]] = {}
        # Reverse map: exchange order_id -> (slot_no, rung_price) for fill
        # reconciliation when a limit order fills.
        self.ladder_order_map: Dict[str, tuple[int, float]] = {}
        self._engine_start_time: float = time.time()
        self.last_market_data_time = 0.0
        self.telegram = TelegramAlerter() if TelegramAlerter else None
        self.telegram_command_task = None
        self.telegram_update_offset = self._load_telegram_update_offset()
        self.master_stop_order_id = None
        self.master_stop_price = 0.0
        self.long_stop_order_id = None
        self.long_stop_armed_price = 0.0
        self.long_stop_armed_size = 0.0
        # Live count of ALL conditional/price-triggered orders currently open
        # on the exchange for this market. Refreshed each dashboard snapshot.
        self.conditional_order_count = 0
        self.conditional_order_last_error = ""
        # Persistent lifecycle ledger for Gate price-triggered orders. The
        # exchange order id is the authoritative handle; trade ids are fills,
        # not safe cancellation handles.
        self.conditional_order_ledger: Dict[str, Dict[str, Any]] = {}

        # Trade lookup table: exchange entry order_id -> slot trade record.
        # Lets the engine recognize its own live positions and re-associate an
        # orphaned exchange position with the slot that opened it after a
        # restart or dropped broker state. Keyed by the exchange entry order id.
        self._trade_lookup: Dict[str, Dict[str, Any]] = {}
        self._trade_lookup_file = TRADE_LOOKUP_FILE
        
        # Manual Shortcut & IPC Control Setup
        self.sock_path = "/tmp/v14_engine.sock"
        self.cmd_server = None
        self.orig_term_attr = None
        
        # v14.8.0 Safety Tracking
        self.daily_pnl_date = time.strftime("%Y-%m-%d", time.gmtime())
        self.daily_realized_pnl = 0.0
        self.last_reconcile_time = 0.0
        self.last_confirm_action = None
        self.last_confirm_time = 0.0
        self.broker_confirm_count = 0
        # Fail-closed latch: exchange/slot state mismatches stop new entries
        # until reconciliation proves the book is safe again.
        self.safety_halt = False
        self.safety_halt_reason = ""

        for strat_k, strat_obj in self.strategy_pool.items():
            if strat_k in DISABLED_STRATEGIES:
                strat_obj.enabled = False
            if strat_k in REDUCED_STRATEGIES:
                strat_obj.reduced = True

        try:
            self.file_path = os.path.abspath(__file__)
            mtime = os.path.getmtime(self.file_path)
            self.file_date_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
            self.file_basename = os.path.basename(self.file_path)
        except Exception:
            self.file_date_str = "Unknown"
            self.file_basename = "v14_engine.py"
        
        # Trade history and master stop state (missing from base engine, causes
        # AttributeError on save/load of persistent state).
        self.long_total_realized_pnl = 0.0
        self.short_total_realized_pnl = 0.0
        self.long_total_closed_trades = 0
        self.short_total_closed_trades = 0
        self.long_total_win_trades = 0
        self.short_total_win_trades = 0
        self.long_trade_history = []
        self.short_trade_history = []
        self.MAX_TRADE_HISTORY = 10000
        self.master_stop_order_id = None
        self.master_stop_price = 0.0

        self.load_statistics()

    def _mark_price(self, price: Optional[float] = None) -> float:
        if price is not None and float(price) > 0:
            return float(price)
        return float(self.current_price) if self.current_price > 0 else 0.0

    def _set_safety_halt(self, reason: str) -> None:
        reason = str(reason or "exchange safety mismatch")[:240]
        if not self.safety_halt or self.safety_halt_reason != reason:
            dash_logger.error(f"🛑 [SAFETY HALT] New entries blocked: {reason}")
        self.safety_halt = True
        self.safety_halt_reason = reason
        if self.telegram and self.telegram.enabled:
            try:
                asyncio.create_task(self.telegram.send(
                    f"🛑 V14 SAFETY HALT\n{self.market}\n{reason}",
                    key="safety_halt"))
            except RuntimeError:
                pass

    def _clear_safety_halt(self) -> None:
        if self.safety_halt:
            dash_logger.info("✅ [SAFETY HALT CLEARED] Exchange and slot state reconciled.")
        self.safety_halt = False
        self.safety_halt_reason = ""

    def _clear_setup_reject_messages(self) -> None:
        """Drop stale "required setup" rows once Gate setup has passed."""
        prefix = "Trading blocked: required account setup"
        for strat in self.strategy_pool.values():
            message = str(getattr(strat, "last_margin_reject_msg", "") or "")
            if message.startswith(prefix):
                strat.last_margin_reject_msg = ""
                strat.last_margin_reject_time = 0.0

    async def _retry_live_setup(self) -> None:
        """Re-run Gate account setup after an initial failure.

        A setup failure used to latch until the next process restart, leaving
        the bot unable to trade even after the exchange account was flattened.
        Retry no more than once a minute so an unresolved account state cannot
        hammer the exchange, and clear the halt only when the retry passes.
        """
        # A plain paper run never performs live setup, so there is nothing to
        # retry. A paper-source copier run does need its copiers configured.
        if self.dry_run and not self.copy_paper_signals:
            return
        now = time.time()
        if now - float(getattr(self, "_last_setup_retry_at", 0.0) or 0.0) < 60.0:
            return
        self._last_setup_retry_at = now
        try:
            if self.dry_run:
                await self._prepare_active_copiers_for_signals()
            else:
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5, require_flat=False)
        except Exception as exc:
            logger.warning(f"Live setup retry still blocked: {exc}")
            return
        self.trade_setup_ready = True
        reason = str(getattr(self, "safety_halt_reason", "") or "")
        if reason.startswith(("Required Gate futures setup failed",
                              "Required copier futures setup failed")):
            self._clear_safety_halt()
        self._clear_setup_reject_messages()
        dash_logger.info(
            "✅ [SETUP RETRY] Gate account setup passed; live entries re-enabled.")

    @staticmethod
    def _telegram_offset_path() -> Path:
        return Path(os.getenv("TELEGRAM_UPDATE_OFFSET_FILE",
                              "state/telegram_update_offset.txt"))

    def _load_telegram_update_offset(self) -> int:
        try:
            value = int(self._telegram_offset_path().read_text(encoding="ascii").strip())
            return max(0, value)
        except (OSError, ValueError):
            return 0

    def _ack_telegram_update(self, update_id: int) -> None:
        """Persist the next Telegram offset only after an update was handled."""
        next_offset = max(int(self.telegram_update_offset), int(update_id) + 1)
        path = self._telegram_offset_path()
        temporary = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(str(next_offset), encoding="ascii")
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
            self.telegram_update_offset = next_offset
        except OSError as exc:
            logger.error("Could not persist Telegram update offset: %s", exc)
            raise

    def _telegram_status_text(self, chat_id=None, username: str = "") -> str:
        snap = self.dashboard_snapshot()
        broker = snap.get("broker") or {}
        directional = snap.get("directional") or {}
        slots = snap.get("slots") or []
        active = [s for s in slots if s.get("occupied")]
        learning = [s for s in snap.get("strategies", [])
                    if s.get("live_closed_trades") or s.get("in_position")]
        slot_lines = [
            f"SLOT-{int(s.get('slot_no') or 0):02d} {s.get('direction','short').upper()} "
            f"{float(s.get('size') or 0):.2f} {s.get('strategy') or '—'}"
            for s in active
        ] or ["none"]
        learn_lines = [
            f"{s.get('key')}: {s.get('live_closed_trades', 0)} trades, "
            f"{s.get('live_win_trades', 0)} wins"
            for s in learning[:8]
        ] or ["no live learning samples yet"]
        phase = directional.get("state") or "neutral"
        user_label = username or str(chat_id or "authorized user")
        total_upnl = sum(float(s.get("pnl_usd") or 0.0) for s in active)
        return (f"📊 V14 STATUS | {self.market}\n"
                f"User: {user_label}\n"
                f"Phase: {phase} | State: {snap.get('market_state', 0)}\n"
                f"Price: {float(snap.get('price') or 0):.2f}\n"
                f"Slots in use: {len(active)}/{len(slots)} | Available: {max(0, len(slots) - len(active))}\n"
                f"Shared unrealized PnL: {total_upnl:+.2f}\n"
                f"Broker qty: {float(broker.get('contracts') or 0):.2f}\n"
                f"Protection: {broker.get('protection_active', 0)}/{broker.get('protection_expected', 0)}\n"
                f"Daily PnL: {float((snap.get('totals') or {}).get('daily') or 0):+.2f}\n"
                f"Safety: {'HALT' if snap.get('safety_halt') else 'CLEAR'}\n\n"
                f"Active slots:\n- " + "\n- ".join(slot_lines) +
                "\n\nLearning:\n- " + "\n- ".join(learn_lines))

    def _telegram_api_setup_text(self, chat_id) -> str:
        thread = getattr(self, "_follower_https_thread", None)
        if thread is None or not thread.is_alive():
            return ("Secure API setup is unavailable because the HTTPS enrollment service "
                    "is not running. Contact the administrator. Never send API keys or "
                    "secrets in Telegram.")
        origin = os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/")
        try:
            from live.follower_onboarding import issue_enrollment_link
            link = issue_enrollment_link(str(chat_id), origin)
        except Exception:
            return "Secure setup could not be started. No credentials were requested or stored."
        return ("Complete the required API setup for your copier account. On Gate.com open Profile → API Management/APIv4 Keys and create a dedicated APIv4 key. Set Futures/Perpetual Contract to Read-Write; set Spot, Margin, Wallet, and Withdrawal to Disabled; enable the IP allowlist and add 45.76.202.148. Create your Gate.com account first. Credentials are entered only on this HTTPS page, checked for permissions and Futures margin, then saved encrypted with AES-256-GCM. Never send the key or secret in Telegram. "
                "If "
                "withdrawals are enabled, revoke the key and create a new one. Transfer "
                "sufficient USDT to Futures manually before copying. Keep the copier "
                "contract flat and clear of open orders for its first copied trade; the "
                "engine configures dual-side mode and the required leverage. This one-time HTTPS "
                "link expires in 15 minutes:\n" + link)

    def _telegram_https_ready(self) -> bool:
        thread = getattr(self, "_follower_https_thread", None)
        return bool(thread is not None and thread.is_alive()
                    and os.getenv("FOLLOWER_SETUP_ORIGIN", "").startswith("https://"))

    def _telegram_topup_link(self, chat_id) -> str | None:
        if not self._telegram_https_ready():
            return None
        try:
            from live.follower_onboarding import issue_topup_link
            return issue_topup_link(
                str(chat_id), os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/"))
        except Exception:
            return None

    def _telegram_monitor_link(self, chat_id) -> str | None:
        if not self._telegram_https_ready():
            return None
        try:
            from live.follower_onboarding import issue_monitor_link
            return issue_monitor_link(
                str(chat_id), os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/"))
        except Exception:
            return None

    async def _telegram_wallet_menu(self, chat_id: object) -> tuple[str, list[list[dict]] | None]:
        from live.copier_wallet import CopierWallet, fetch_trx_prices
        wallet = CopierWallet()
        registry = self.telegram.load_user_registry()
        row = registry.get(str(chat_id), {})
        balance = wallet.balance_units(chat_id) / 1_000_000_000
        try:
            from live.follower_vault import FollowerVault
            credentials_saved = FollowerVault().get(str(chat_id)) is not None
        except Exception:
            credentials_saved = False
        if not credentials_saved:
            return (
                "🔐 Complete secure API setup before accessing rental slots or topping up. "
                "Your key and secret are checked and encrypted in your copier account over HTTPS; "
                "never send them in Telegram.",
                [[{"text": "🔐 Secure API setup", "callback_data": "api_setup"}],
                 [{"text": "↩️ Back", "callback_data": "start_menu"}]],
            )
        address = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
        seated = {int(item["slot"]) for item in registry.values()
                  if item.get("status") == "approved" and item.get("slot") is not None}
        free = [n for n in range(1, self.telegram.max_copier_slots + 1)
                if n not in seated]
        assigned = row.get("slot")
        if assigned is None:
            seat_text = "No seat assigned."
        elif row.get("rental_stopped"):
            seat_text = f"Seat {assigned} held; rental billing is stopped."
        else:
            due = float(row.get("billing_next_at") or 0)
            remaining = max(0, int(due - time.time()))
            seat_text = (f"Seat {assigned} active; next minute debit in "
                         f"{remaining}s.")
        try:
            trx_usdt, trx_php = await asyncio.to_thread(fetch_trx_prices)
            trx_per_hour = 0.0082 / trx_usdt
            php_per_hour = 0.0082 * (trx_php / trx_usdt)
            price_text = (f"Price: 0.0082 credit/hr = 0.0082 USDT/hr "
                          f"(≈ {trx_per_hour:.4f} TRX/hr, ₱{php_per_hour:.4f}/hr); "
                          "deducted each minute.")
        except Exception:
            price_text = ("Price: 0.0082 credit/hr = 0.0082 USDT/hr; "
                          "TRX equivalent unavailable until the live quote is reachable. "
                          "Deducted each minute.")
        text = (f"💳 Copier rental wallet\nBalance: {balance:.6f} credits "
                f"(1 credit = 1 USDT)\n{price_text}\n"
                f"{seat_text}\nAvailable slots: {len(free)}/{self.telegram.max_copier_slots}"
                + (f" — {', '.join(map(str, free))}" if free else ""))
        if not credentials_saved:
            text += ("\n\nSave your verified API credentials through secure HTTPS before "
                     "selecting a seat. You can top up rental credit here first.")
        if address:
            topup_link = self._telegram_topup_link(chat_id)
            text += ("\n\nDeposit native TRX on the TRON network to this address:\n" +
                     address + "\nAfter it confirms, submit /deposit TRANSACTION_HASH. "
                     "The confirmed TRX amount is converted to USDT credits using a fresh price quote.")
            if topup_link:
                text += ("\n\nHTTPS top-up with QR code and on-site confirmation is available. "
                         "If HTTPS is unavailable, use /deposit TRANSACTION_HASH as the Telegram backup.")
            else:
                text += ("\n\nHTTPS top-up is currently unavailable; Telegram /deposit "
                         "TRANSACTION_HASH remains the backup confirmation path.")
        else:
            text += "\n\nTRX deposits are not configured yet."
        from live.copier_wallet import rental_minute_cost
        min_start_credit = rental_minute_cost(int(time.time() // 60)) / 1_000_000_000
        buttons = [[{"text": f"Use seat {n}", "callback_data": f"rent_slot:{n}"}]
                   for n in free] if (credentials_saved and assigned is None
                                      and balance >= min_start_credit and free) else []
        if not credentials_saved:
            buttons.append([{"text": "🔐 Secure API setup", "callback_data": "api_setup"}])
        if assigned is not None:
            action = ("resume_rental" if row.get("rental_stopped")
                      or row.get("rental_balance_depleted") else "stop_rental")
            label = "Resume rental" if action == "resume_rental" else "Stop rental"
            buttons.append([{"text": label, "callback_data": action}])
        buttons.append([{"text": "Refresh wallet", "callback_data": "wallet_menu"}])
        if address and topup_link:
            buttons.insert(0, [{"text": "🌐 HTTPS top-up + QR", "url": topup_link}])
        if address:
            buttons.append([{"text": "📖 GCash / GCrypto top-up guide",
                             "callback_data": "topup_guide"}])
        buttons.append([{"text": "▶️ Start", "callback_data": "register"},
                        {"text": "↩️ Back", "callback_data": "start_menu"}])
        return text, buttons

    async def _telegram_admin_margin_text(self) -> str:
        from live.follower_onboarding import fetch_futures_margin
        from live.follower_vault import FollowerVault
        registry = self.telegram.load_user_registry()
        vault = FollowerVault()
        rows = [(uid, row) for uid, row in registry.items()
                if row.get("status") == "approved"]

        async def get_margin(uid, row):
            try:
                keys = vault.get(uid)
                if not keys:
                    return (uid, row, None, "API setup incomplete")
                margin = await asyncio.to_thread(
                    fetch_futures_margin, keys["api_key"], keys["api_secret"])
                return (uid, row, margin, "")
            except Exception:
                return (uid, row, None, "Gate query failed")

        results = await asyncio.gather(*(get_margin(uid, row) for uid, row in rows))
        lines = ["👥 COPIER FUTURES MARGIN (USDT)"]
        for uid, row, margin, error in results:
            label = str(row.get("name") or f"Copier {uid}")
            seat = f"seat {row['slot']}" if row.get("slot") is not None else "no seat"
            if margin is None:
                lines.append(f"• {label} ({uid}) · {seat} · {error}")
            else:
                lines.append(
                    f"• {label} ({uid}) · {seat} · available ${margin['available']:.4f} · "
                    f"unrealized PnL ${margin['unrealized_pnl']:+.4f}")
        if not rows:
            lines.append("No approved copiers.")
        lines.append("\nFetched live from each saved Gate Futures account. Never shares API credentials.")
        return "\n".join(lines)

    async def _process_copier_exit(self, user_id: str) -> tuple[bool, str]:
        """Close tracked copier positions and release its seat only after verified cleanup."""
        from live.copier_exit import close_tracked_copier_positions
        from live.copier_wallet import CopierWallet
        from live.follower_vault import FollowerVault
        registry = self.telegram.load_user_registry()
        row = registry.get(str(user_id), {})
        if not row.get("exit_requested"):
            return True, "No exit is pending."
        credentials = FollowerVault().get(str(user_id))
        if not credentials:
            return False, "Encrypted Gate credentials are unavailable; the seat remains locked."
        wallet = CopierWallet()
        trades = wallet.open_copier_positions(user_id)
        if any(trade.get("market") != self.market for trade in trades):
            return False, "Tracked position market mismatch; the seat remains locked."
        follower = None
        try:
            follower = ccxtpro.gate({
                "apiKey": credentials["api_key"], "secret": credentials["api_secret"],
                "enableRateLimit": True, "options": {"defaultType": "swap"},
            })
            await follower.load_markets()
            await close_tracked_copier_positions(
                follower, self.market, trades,
                protective_orders=wallet.open_copier_order_ids(user_id))
            wallet.mark_copier_positions_closed(
                user_id, [trade["trade_id"] for trade in trades])
            wallet.clear_copier_orders(user_id)
            wallet.clear_copier_ratios(user_id)
        except Exception as exc:
            return False, f"Could not verify copier exit; seat remains locked ({type(exc).__name__})."
        finally:
            if follower is not None:
                try:
                    await follower.close()
                except Exception:
                    pass

        registry = self.telegram.load_user_registry()
        row = registry.get(str(user_id), {})
        row["open_trade_count"] = 0
        row["protective_orders_active"] = False
        row["new_entries_disabled"] = True
        row["exit_requested"] = False
        row["rental_exit_status"] = "closed_verified"
        released = self.telegram.unassign_copier_slot(registry, user_id)
        if isinstance(released, str):
            return False, released
        if not self.telegram.save_user_registry(registry):
            return False, "Positions are flat, but seat release could not be saved; retrying safely."
        return True, (f"Exit verified and seat {released} released. "
                      "Existing copier positions were closed reduce-only; tracked protective orders were cleared.")

    def _install_copier_order_hooks(self) -> None:
        """Mirror accepted master exchange orders to eligible copier accounts."""
        original_create = self.exchange.create_order
        original_cancel = self.exchange.cancel_order

        async def create_order(symbol, order_type, side, amount, price=None, params=None):
            order_params = dict(params or {})
            trade_id = str(order_params.pop("_copier_trade_id", ""))
            # Only orders explicitly tagged as copier signals may prepare or
            # mirror followers. Untagged orders belong to the dedicated
            # sub-market sleeves and must never reach copier accounts.
            copier_signal = bool(trade_id)
            if (not order_params.get("reduceOnly")
                    and (not self.dry_run or getattr(self, "copy_paper_signals", False))
                    and not getattr(self, "trade_setup_ready", False)):
                raise RuntimeError("Trading blocked: required account setup has not passed")
            if (copier_signal
                    and not getattr(self, "copier_shadow_test_mode", False)
                    and not order_params.get("reduceOnly")
                    and (not self.dry_run or getattr(self, "copy_paper_signals", False))):
                await self._prepare_active_copiers_for_signals()
            result = await original_create(symbol, order_type, side, amount, price, order_params)
            if (copier_signal
                    and not getattr(self, "copier_shadow_test_mode", False)
                    and (not self.dry_run or getattr(self, "copy_paper_signals", False))):
                await self._mirror_master_order(
                    symbol, order_type, side, amount, price, order_params, result,
                    source_trade_id=trade_id)
            return result

        async def cancel_order(order_id, symbol=None, params=None):
            result = None
            master_error = None
            try:
                result = await original_cancel(order_id, symbol, params or {})
            except Exception as exc:
                master_error = exc
            if (not getattr(self, "copier_shadow_test_mode", False)
                    and (not self.dry_run or getattr(self, "copy_paper_signals", False))):
                await self._mirror_master_cancel(str(order_id), symbol or self.market,
                                                 params or {})
            if master_error is not None:
                raise master_error
            return result

        self.exchange.create_order = create_order
        self.exchange.cancel_order = cancel_order

    async def _copier_sync_failure(self, user_id: str, reason: str) -> None:
        if not getattr(self, "copier_shadow_test_mode", False):
            self._set_safety_halt(
                f"Copier {user_id} order synchronization failed: {reason}")
        if not self.telegram:
            return
        registry = self.telegram.load_user_registry()
        row = registry.get(str(user_id))
        if isinstance(row, dict):
            row["new_entries_disabled"] = True
            row["rental_stopped"] = True
            row["billing_next_at"] = None
            row["exit_requested"] = True
            row["rental_exit_status"] = "copy_sync_failed"
            self.telegram.save_user_registry(registry)
        await self.telegram.send(
            f"Copier order synchronization failed for account {user_id}: {reason}. "
            "New copied entries are disabled and the account is being reconciled.",
            key=f"copier_sync_failed:{user_id}", force=True,
            chat_id=self.telegram.admin_chat_id or user_id)

    def _sync_copier_position_state(self, user_id: str, wallet) -> None:
        if not self.telegram:
            return
        registry = self.telegram.load_user_registry()
        row = registry.get(str(user_id))
        if not isinstance(row, dict):
            return
        positions = wallet.open_copier_positions(user_id)
        row["open_trade_count"] = len(positions)
        row["protective_orders_active"] = bool(wallet.open_copier_order_ids(user_id))
        if not self.telegram.save_user_registry(registry):
            self._set_safety_halt(f"Could not persist copier state for {user_id}")
            raise RuntimeError("copier registry update failed")

    async def _mirror_paper_slot_protection(self, slot) -> None:
        """Mirror the paper engine's current stop to every configured copier."""
        if not (self.dry_run and getattr(self, "copy_paper_signals", False)):
            return
        trade_id = f"slot:{slot.slot_no}"
        old_source_id = getattr(slot, "copier_stop_source_id", None)
        if old_source_id:
            await self._mirror_master_cancel(
                str(old_source_id), self.market, {"trigger": True})
        source_order_id = f"paper-stop-{slot.slot_no}-{time.time_ns()}"
        side = "sell" if str(slot.direction).lower() == "long" else "buy"
        await self._mirror_master_order(
            self.market, "market", side, float(slot.size), None,
            {"reduceOnly": True, "stopLossPrice": float(slot.sl_price)},
            {"id": source_order_id}, source_trade_id=trade_id)
        slot.copier_stop_source_id = source_order_id

    async def _mirror_master_order(self, symbol, order_type, side, amount,
                                   price, params, source_order, *, source_trade_id="") -> None:
        if not self.telegram or not self.telegram.enabled or not source_trade_id:
            return
        from live.copier_trading import (copier_rental_is_active,
                                         mirror_source_order,
                                         prepare_copier_account)
        from live.copier_wallet import CopierWallet
        from live.follower_onboarding import fetch_futures_margin
        from live.follower_vault import FollowerVault

        registry = self.telegram.load_user_registry()
        wallet = CopierWallet()
        credentials = FollowerVault()
        is_reduce = bool(params.get("reduceOnly"))
        reducing_side = "short" if side == "buy" else "long"
        source_order_id = str((source_order or {}).get("id") or "")
        master_margin = float(getattr(self, "free_margin", 0.0) or 0.0)
        if getattr(self, "copier_shadow_test_mode", False):
            master_margin = float(getattr(self, "account_equity", 0.0) or master_margin)
        if not is_reduce and master_margin <= 0:
            try:
                balance = await self.exchange.fetch_balance({"settle": self.settle})
                master_margin = float((balance.get(self.settle.upper()) or {}).get("free") or 0)
            except Exception:
                master_margin = 0.0

        async def mirror_one(user_id, row):
            active = copier_rental_is_active(row, time.time())
            tracked = any(p.get("market") == symbol and p.get("side") == reducing_side
                          for p in wallet.open_copier_positions(user_id))
            if is_reduce and not tracked:
                # Do not adopt the close/protection of a master position that
                # predates this copier's seat or is outside its ledger.
                return
            if not active and not (is_reduce and tracked):
                return
            keys = credentials.get(user_id)
            if not keys:
                if active:
                    await self._copier_sync_failure(user_id, "encrypted API credentials are unavailable")
                return
            follower = None
            try:
                follower = ccxtpro.gate({
                    "apiKey": keys["api_key"], "secret": keys["api_secret"],
                    "enableRateLimit": True, "options": {"defaultType": "swap"},
                })
                testnet = os.getenv("COPIER_TESTNET", "0").strip().lower() in (
                    "1", "true", "yes", "on")
                if testnet:
                    follower.set_sandbox_mode(True)
                    if "testnet" not in str(follower.urls.get("api", "")).lower():
                        raise RuntimeError("copier API did not switch to Gate testnet")
                await follower.load_markets()
                current_positions = wallet.open_copier_positions(user_id)
                if not params.get("reduceOnly") and not current_positions:
                    await prepare_copier_account(follower, symbol, 5)
                position_side = (("short" if side == "buy" else "long")
                                 if params.get("reduceOnly") else
                                 ("long" if side == "buy" else "short"))
                known_ratio = wallet.copier_ratio(
                    user_id, symbol, position_side, source_trade_id)
                if params.get("reduceOnly") or known_ratio is not None:
                    margin = {"available": 1.0}
                elif testnet:
                    balance = await follower.fetch_balance({"settle": self.settle})
                    account = balance.get(self.settle.upper()) or {}
                    info = account.get("info") or {}
                    available = (account.get("free") or info.get("available")
                                 or info.get("available_balance") or 0)
                    margin = {"available": float(available)}
                else:
                    margin = await asyncio.to_thread(
                        fetch_futures_margin, keys["api_key"], keys["api_secret"])
                copier_amount = amount
                if getattr(self, "copier_shadow_test_mode", False) and not is_reduce:
                    market_info = follower.market(symbol) or {}
                    contract_size = float(market_info.get("contractSize") or 1.0)
                    ref_price = float(price or (source_order or {}).get("average")
                                      or (source_order or {}).get("price")
                                      or getattr(self, "current_price", 0.0) or 0.0)
                    if ref_price <= 0:
                        ticker = await follower.fetch_ticker(symbol)
                        ref_price = float(ticker.get("last") or ticker.get("close") or 0)
                    if (not math.isfinite(ref_price) or ref_price <= 0
                            or not math.isfinite(contract_size) or contract_size <= 0
                            or master_margin <= 0 or margin["available"] <= 0):
                        raise RuntimeError("cannot verify testnet order cap inputs")
                    ratio = float(margin["available"]) / master_margin
                    max_contracts = (COPIER_SHADOW_TEST_CAP_USDT
                                     / (ref_price * contract_size))
                    copier_amount = min(float(amount), max_contracts / max(ratio, 1e-12))
                await mirror_source_order(
                    follower, wallet, user_id, symbol, order_type, side, copier_amount,
                    price, params, source_trade_id=source_trade_id,
                    source_order_id=source_order_id,
                    master_available=master_margin,
                    follower_available=margin["available"])
                self._sync_copier_position_state(user_id, wallet)
            except Exception as exc:
                logger.error("Copier order failed for %s: %s", user_id, exc)
                await self._copier_sync_failure(user_id, type(exc).__name__)
            finally:
                if follower is not None:
                    try:
                        await follower.close()
                    except Exception:
                        pass

        # Every eligible copier has an independent API session and ledger.
        # Await all sessions together so one slow exchange cannot delay the
        # other copier executions for this accepted bot signal.
        await asyncio.gather(*(mirror_one(user_id, row)
                               for user_id, row in registry.items()))

    async def _mirror_master_cancel(self, source_order_id: str, symbol: str,
                                    params: dict) -> None:
        if not self.telegram or not self.telegram.enabled or not source_order_id:
            return
        from live.copier_trading import mirror_source_cancel
        from live.copier_wallet import CopierWallet
        from live.follower_vault import FollowerVault

        wallet = CopierWallet()
        credentials = FollowerVault()
        async def cancel_one(user_id):
            if not wallet.copier_order_id(user_id, source_order_id):
                return
            keys = credentials.get(user_id)
            if not keys:
                await self._copier_sync_failure(user_id, "encrypted API credentials are unavailable")
                return
            follower = None
            try:
                follower = ccxtpro.gate({
                    "apiKey": keys["api_key"], "secret": keys["api_secret"],
                    "enableRateLimit": True, "options": {"defaultType": "swap"},
                })
                if os.getenv("COPIER_TESTNET", "0").strip().lower() in (
                        "1", "true", "yes", "on"):
                    follower.set_sandbox_mode(True)
                    if "testnet" not in str(follower.urls.get("api", "")).lower():
                        raise RuntimeError("copier API did not switch to Gate testnet")
                await follower.load_markets()
                await mirror_source_cancel(follower, wallet, user_id,
                                           source_order_id, symbol, params)
                self._sync_copier_position_state(user_id, wallet)
            except Exception as exc:
                logger.error("Copier order cancel failed for %s: %s", user_id, exc)
                await self._copier_sync_failure(user_id, type(exc).__name__)
            finally:
                if follower is not None:
                    try:
                        await follower.close()
                    except Exception:
                        pass

        await asyncio.gather(*(cancel_one(user_id)
                               for user_id in self.telegram.load_user_registry()))

    async def _telegram_command_loop(self) -> None:
        """Handle copier administration and status commands; trading is engine-owned."""
        from live.follower_onboarding import start_https_thread
        try:
            self._follower_https_thread = start_https_thread()
        except Exception as exc:
            self._follower_https_thread = None
            logger.error("Follower HTTPS enrollment failed to start: %s", exc)
        # Friendly inline-button menus share this single long-poll loop. The
        # engine retains ownership of copier/admin commands and billing
        # maintenance; TelegramBot only claims its own menu namespaces,
        # /menu, /admin, and /broadcast (plus the broadcast text reply).
        try:
            from live.telegram_bot import TelegramBot
            self._friendly_telegram_bot = TelegramBot(
                self.telegram,
                https_available=self._telegram_https_ready,
            )
        except Exception:
            self._friendly_telegram_bot = None
            logger.exception("Friendly Telegram menu failed to initialize")
        copier_commands = [
            {"command": "start", "description": "Register or view copier menu"},
            {"command": "wallet", "description": "View rental credit and seats"},
            {"command": "slot", "description": "View and choose an available bot slot"},
            {"command": "deposit", "description": "Submit confirmed TRX transaction hash"},
            {"command": "status", "description": "View bot and copy slot status"},
            {"command": "name", "description": "Set your display name"},
            {"command": "api_setup", "description": "View secure setup status"},
            {"command": "menu", "description": "Open the button menu"},
            {"command": "help", "description": "Show available commands"},
            {"command": "monitor", "description": "Open HTTPS read-only monitor (admin only)"},
        ]
        admin_commands = copier_commands + [
            {"command": "admin", "description": "Open the admin button menu"},
            {"command": "broadcast", "description": "Message every registered user"},
            {"command": "users", "description": "View copier requests and slots"},
            {"command": "margins", "description": "Refresh copier futures margin status"},
            {"command": "credit", "description": "Add rental credits to a copier"},
            {"command": "drive_setup", "description": "Connect encrypted wallet backups to Drive"},
            {"command": "approve", "description": "Approve copier access"},
            {"command": "decline", "description": "Decline copier access"},
            {"command": "assign", "description": "Assign slot and rental days"},
            {"command": "extend", "description": "Extend assigned slot time"},
            {"command": "unassign", "description": "Remove seat, keep approval"},
        ]
        await self.telegram.set_commands(copier_commands)
        await self.telegram.set_commands(admin_commands, self.telegram.admin_chat_id)
        while True:
            try:
                now = time.time()
                drive_config = Path(os.getenv(
                    "GOOGLE_DRIVE_BACKUP_CONFIG", "state/google_drive_backup.enc.json"))
                if (drive_config.is_file()
                        and now - getattr(self, "_last_wallet_backup_at", 0.0) >= 300):
                    self._last_wallet_backup_at = now
                    try:
                        from live.google_drive_backup import backup_wallet
                        await asyncio.to_thread(backup_wallet)
                        self._last_wallet_backup_error_at = 0.0
                    except Exception as exc:
                        last_error = getattr(self, "_last_wallet_backup_error_at", 0.0)
                        if self.telegram.admin_chat_id and now - last_error >= 3600:
                            self._last_wallet_backup_error_at = now
                            await self.telegram.send(
                                f"⚠️ Copier wallet Drive backup failed ({type(exc).__name__}). Check server connectivity and /drive_setup.",
                                key="wallet_backup_error", chat_id=self.telegram.admin_chat_id)
                if (self.telegram.enabled
                        and now - getattr(self, "_last_copier_billing_check", 0.0) >= 30):
                    self._last_copier_billing_check = now
                    from live.copier_wallet import CopierWallet, rental_minute_cost
                    wallet = CopierWallet()
                    registry = self.telegram.load_user_registry()
                    registry_changed = False
                    for uid, row in registry.items():
                        if row.get("exit_requested"):
                            exit_ok, exit_message = await self._process_copier_exit(uid)
                            key = (f"copier_exit_done:{uid}" if exit_ok
                                   else f"copier_exit_retry:{uid}")
                            await self.telegram.send(exit_message, key=key,
                                                     force=exit_ok, chat_id=uid)
                            if not exit_ok and self.telegram.admin_chat_id:
                                await self.telegram.send(
                                    f"Copier stop exit is pending for {row.get('name', uid)} ({uid}): {exit_message}",
                                    key=f"copier_exit_admin:{uid}", chat_id=self.telegram.admin_chat_id)
                            continue
                        if row.get("rental_initial_charge_pending"):
                            minute_key = int(row.get("rental_start_minute") or 0)
                            minute_cost = rental_minute_cost(minute_key)
                            if wallet.charge_minute(uid, minute_key, minute_cost):
                                row["rental_initial_charge_pending"] = False
                                row["billing_next_at"] = max(now, float(
                                    row.get("rental_started_at") or now)) + 60
                            else:
                                row["slot"] = None
                                row["slot_expires_at"] = None
                                row["billing_next_at"] = None
                                row["new_entries_disabled"] = True
                                row["rental_initial_charge_pending"] = False
                            registry_changed = True
                            continue
                        if (row.get("status") != "approved" or row.get("slot") is None
                                or row.get("new_entries_disabled") or row.get("rental_stopped")):
                            continue
                        due = float(row.get("billing_next_at") or 0)
                        if due <= 0 or now < due:
                            continue
                        minute_key = int(due // 60)
                        minute_cost = rental_minute_cost(minute_key)
                        if wallet.charge_minute(uid, minute_key, minute_cost):
                            row["billing_next_at"] = max(now, due) + 60
                            balance = wallet.balance_units(uid)
                            row["wallet_balance_units"] = balance
                            registry_changed = True
                            await self.telegram.send(
                                f"Seat rental is billed per minute at 0.0082 credits per hour. Balance: {balance / 1_000_000_000:.6f} credits.",
                                key=f"rental_charge:{uid}:{minute_key}", force=True, chat_id=uid)
                        else:
                            row["new_entries_disabled"] = True
                            row["rental_balance_depleted"] = True
                            row["billing_next_at"] = None
                            registry_changed = True
                            await self.telegram.send(
                                "Rental credit is insufficient for the next minute. New copied entries are disabled; the seat is held until any position and protection status can be reconciled. Add credit with /deposit TXID.",
                                key=f"rental_depleted:{uid}", force=True, chat_id=uid)
                    if registry_changed:
                        self.telegram.save_user_registry(registry)
                if (self.telegram.enabled
                        and now - getattr(self, "_last_copier_expiry_check", 0.0) >= 30):
                    self._last_copier_expiry_check = now
                    expired_seats = self.telegram.expire_copier_slots(now)
                    for seat in expired_seats:
                        if seat.get("deferred"):
                            await self.telegram.send(
                                f"Your rental expired while a trade/protective order is still active. No new copied entries are allowed; your seat is held until the position is flat and SL/TP orders are reconciled. Your approval remains active.",
                                key=f"seat_expiry_deferred_user:{seat['user_id']}", force=True,
                                chat_id=seat["user_id"])
                            protection = ("Exchange SL/TP protection is marked active." if seat.get("protection_active")
                                          else "URGENT: SL/TP protection is not confirmed; verify it before any seat cleanup.")
                            await self.telegram.send(
                                f"Rental expired with an open copier position/order: {seat['name']} (ID {seat['user_id']}), slot {seat['slot']}, open trades {seat['open_trades']}. {protection} Seat held and new entries disabled until flat/protection reconciled.",
                                key=f"seat_expiry_deferred_admin:{seat['user_id']}", force=True,
                                chat_id=self.telegram.admin_chat_id)
                        else:
                            await self.telegram.send(
                                f"Your time-limited bot slot {seat['slot']} expired. Your account remains approved but currently has no assigned slot. Contact the administrator to renew access.",
                                key=f"seat_expired_user:{seat['user_id']}", force=True,
                                chat_id=seat["user_id"])
                            await self.telegram.send(
                                f"Copier slot expired: {seat['name']} (ID {seat['user_id']}); approval retained, seat released.",
                                key=f"seat_expired_admin:{seat['user_id']}", force=True,
                                chat_id=self.telegram.admin_chat_id)
                updates = await self.telegram.updates(self.telegram_update_offset)
                for update in updates:
                    telegram_update_id = int(update.get("update_id", 0))
                    friendly = getattr(self, "_friendly_telegram_bot", None)
                    if friendly is not None:
                        try:
                            owns_update = friendly.owns_update(update)
                        except Exception:
                            owns_update = False
                            logger.exception("Friendly Telegram routing check failed")
                        if owns_update:
                            try:
                                await friendly.handle_update(update)
                            except Exception:
                                logger.exception("Friendly Telegram menu update failed")
                            self._ack_telegram_update(telegram_update_id)
                            continue
                    message = update.get("message") or {}
                    callback = update.get("callback_query") or {}
                    callback_message = callback.get("message") or {}
                    chat_id = ((message.get("chat") or {}).get("id")
                               or (callback_message.get("chat") or {}).get("id"))
                    sender = message.get("from") or callback.get("from") or {}
                    telegram_identity = ("@" + str(sender["username"])
                                if sender.get("username") else
                                " ".join(str(sender.get(key, "")).strip()
                                         for key in ("first_name", "last_name")
                                         if sender.get(key)))
                    raw_text = str(message.get("text") or "").strip()
                    parts = raw_text.split(maxsplit=1)
                    text = parts[0].lower() if parts else ""
                    is_admin = str(chat_id) == self.telegram.admin_chat_id
                    # Let anyone start the bot and see the intro. The allowlist
                    # still gates status, setup, and all other private actions.
                    if text == "/start" and is_admin:
                        await self.telegram.send(
                            "🛡️ V14 MASTER ADMIN\n\nManage copier applications and monitor the source bot using the admin menu.\nTrading involves risk. Copy trades at your own risk.\nNever share API keys or secrets.",
                            key=f"admin_start:{chat_id}", force=True,
                            chat_id=chat_id,
                            buttons=[[{"text": "Applications / users",
                                       "callback_data": "admin_users"}],
                                     [{"text": "Source bot status",
                                       "callback_data": "admin_status"}],
                                     [{"text": "🌐 HTTPS monitor",
                                       "callback_data": "admin_monitor"}]])
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/start" and not self.telegram.status_chat_allowed(chat_id):
                        await self.telegram.send(
                            "Welcome to V14 APEX Monitor. This bot provides read-only status and copy-trading access requests.\n\n"
                            "Create your account on Gate.com first, then request copier access here.\n"
                            "Tap Register to create your account. Registration is automatic; a bot seat is assigned only after your account has rental credit and capacity is available.\n"
                            "Trading involves risk. Copy trades at your own risk.\n"
                            "Never share your API key or secret with anyone.\n"
                            "Never send your API key or secret in Telegram. Credentials stored through the secure vault are encrypted at rest with AES-256-GCM; credential setup is not available through Telegram.",
                            key=f"start:{chat_id}", force=True, chat_id=chat_id,
                            buttons=[[{"text": "Register / view account",
                                       "callback_data": "register"}]])
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    callback_data = str(callback.get("data") or "")
                    if callback and callback_data == "register":
                        registry = self.telegram.load_user_registry()
                        user_id = str(chat_id)
                        record = registry.get(user_id)
                        if record and record.get("status") == "approved":
                            if record.get("slot") is None:
                                reply = (f"You are approved as {record.get('name', telegram_identity)}, "
                                         "but you currently have no assigned bot seat. Add rental credit; a seat will be assigned automatically when credit and capacity are available.")
                            else:
                                reply = (f"You are registered as {record.get('name', telegram_identity)}. "
                                         f"Assigned bot slot: {record.get('slot')}.")
                        else:
                            registry[user_id] = {
                                "name": telegram_identity or f"User {user_id}",
                                "status": "approved", "slot": None,
                            }
                            saved = self.telegram.save_user_registry(registry)
                            reply = ("Registration complete. Your account is approved, with no seat assigned yet. Rental credit is required for automatic seat assignment."
                                     if saved else "Could not save your registration. Please try again later.")
                            if saved:
                                await self.telegram.send(
                                    f"New copier registered: {telegram_identity or 'Telegram user'} (ID {user_id}); approved automatically, no seat assigned.",
                                    key=f"registration:{user_id}", force=True,
                                    chat_id=self.telegram.admin_chat_id)
                        await self.telegram.send(reply, key=f"register_reply:{chat_id}",
                                                 force=True, chat_id=chat_id,
                                                 buttons=[[{"text": "🔐 Secure API setup",
                                                            "callback_data": "api_setup"}],
                                                          [{"text": "🪑 View slots / wallet",
                                                            "callback_data": "slot_menu"}],
                                                          [{"text": "↩️ Back",
                                                            "callback_data": "start_menu"}]])
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if callback and is_admin and callback_data.startswith(("admin_approve:", "admin_decline:")):
                        action, target_id = callback_data.split(":", 1)
                        registry = self.telegram.load_user_registry()
                        row = registry.get(target_id)
                        callback_answer = "Application not found"
                        if row and row.get("status") == "pending":
                            if action == "admin_approve":
                                row["status"] = "approved"
                                reply = (f"Approved {row.get('name', target_id)}. Assign a time-limited bot slot with /assign {target_id} SLOT DAYS.")
                            else:
                                row["status"] = "declined"
                                row["slot"] = None
                                reply = f"Declined {row.get('name', target_id)}."
                            if not self.telegram.save_user_registry(registry):
                                reply = "Could not save the decision. The application state was not changed; retry after checking server storage."
                                callback_answer = "Save failed"
                            else:
                                callback_answer = "Decision saved"
                                applicant_message = (
                                    "Your access request was approved. The administrator must assign your time-limited bot slot before API setup is available."
                                    if action == "admin_approve" else
                                    "Your access request was declined. Contact the administrator if you think this was a mistake.")
                                await self.telegram.send(
                                    applicant_message, key=f"applicant_decision:{target_id}",
                                    force=True, chat_id=target_id)
                        elif row:
                            reply = f"Application is already {row.get('status', 'processed')}; no change was made."
                            callback_answer = "Already processed"
                        else:
                            reply = "Application not found. Refresh the applications menu."
                        await self.telegram.send(reply, key=f"admin_decision:{target_id}",
                                                 force=True, chat_id=chat_id)
                        await self.telegram.answer_callback_query(callback.get("id"), callback_answer)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if (not self.telegram.status_chat_allowed(chat_id) and not is_admin
                            and not (callback and callback_data in
                                     ("register", "start_menu", "slot_menu"))):
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    names = self.telegram.load_user_names()
                    display_name = names.get(str(chat_id), "")
                    username = display_name or telegram_identity
                    registry = self.telegram.load_user_registry()
                    user_record = registry.get(str(chat_id), {})
                    if not is_admin and chat_id is not None and str(chat_id) not in registry:
                        registry[str(chat_id)] = {
                            "name": username or f"User {chat_id}",
                            "status": "approved", "slot": None,
                        }
                        saved = self.telegram.save_user_registry(registry)
                        user_record = registry[str(chat_id)]
                        if saved:
                            await self.telegram.send(
                                f"New copier registered: {username or 'Telegram user'} (ID {chat_id}); approved automatically, no seat assigned.",
                                key=f"access_request:{chat_id}", force=True,
                                chat_id=self.telegram.admin_chat_id)
                    if text in ("/approve", "/decline", "/assign", "/extend", "/unassign") and is_admin:
                        command_parts = raw_text.split()
                        if len(command_parts) >= 2:
                            target_id = command_parts[1]
                            target = registry.get(target_id)
                            if target is None:
                                result = f"Unknown user {target_id}."
                            elif text == "/approve":
                                target["status"] = "approved"
                                result = f"Approved {target.get('name', target_id)}. Assign a time-limited slot with /assign {target_id} SLOT DAYS."
                            elif text == "/decline":
                                if target.get("slot") is not None:
                                    result = ("This user still holds a seat. Stop the rental and verify "
                                              "positions and orders are closed before declining access.")
                                else:
                                    target["status"] = "declined"
                                    target["slot_expires_at"] = None
                                    result = f"Declined {target.get('name', target_id)}."
                            elif text == "/unassign":
                                if target.get("slot") is None:
                                    result = f"{target.get('name', target_id)} has no assigned slot. Approval status is unchanged."
                                else:
                                    target["rental_stopped"] = True
                                    target["new_entries_disabled"] = True
                                    target["billing_next_at"] = None
                                    target["exit_requested"] = True
                                    target["rental_exit_status"] = "requested"
                                    if not self.telegram.save_user_registry(registry):
                                        result = "Could not save the exit request; the seat remains assigned."
                                    else:
                                        _exit_ok, result = await self._process_copier_exit(target_id)
                                        registry = self.telegram.load_user_registry()
                                        target = registry.get(target_id, target)
                            elif text == "/extend":
                                if len(command_parts) < 3 or not command_parts[2].isdigit():
                                    result = "Usage: /extend ID DAYS (user must be approved and currently seated)."
                                else:
                                    from live.copier_wallet import CopierWallet, rental_minute_cost
                                    from live.copier_trading import copier_rental_is_active
                                    from live.follower_vault import FollowerVault
                                    days = int(command_parts[2])
                                    wallet = CopierWallet()
                                    now = time.time()
                                    minute_key = int(now // 60)
                                    minute_cost = rental_minute_cost(minute_key)
                                    needs_resume = not copier_rental_is_active(target, now)
                                    if (target.get("status") != "approved"
                                            or target.get("slot") is None):
                                        error = "User must be approved and currently seated."
                                    elif not 1 <= days <= 365:
                                        error = "Extension must be between 1 and 365 days."
                                    elif not FollowerVault().get(target_id):
                                        error = "Complete secure API setup before extending a rental."
                                    elif target.get("exit_requested"):
                                        error = "Copier exit is still pending; wait for position and order reconciliation."
                                    elif target.get("rental_initial_charge_pending"):
                                        error = "The first rental debit is still pending; retry after billing settles."
                                    elif wallet.balance_units(target_id) < minute_cost:
                                        error = "Add rental credit before extending a seat."
                                    elif needs_resume and not wallet.charge_minute(
                                            target_id, minute_key, minute_cost):
                                        error = "Could not debit the first rental minute; the seat remains stopped."
                                    else:
                                        error = self.telegram.extend_copier_slot(
                                            registry, target_id, days, now=now)
                                    if error:
                                        result = error
                                    else:
                                        if needs_resume:
                                            target["rental_started_at"] = now
                                            target["rental_start_minute"] = minute_key
                                            target["billing_next_at"] = now + 60
                                            target["rental_stopped"] = False
                                            target["rental_balance_depleted"] = False
                                            target["rental_initial_charge_pending"] = False
                                            target["wallet_balance_units"] = wallet.balance_units(target_id)
                                        result = (f"Extended {target.get('name', target_id)} by {days} days. "
                                                  f"New expiry: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(target['slot_expires_at']))}.")
                            elif (text == "/assign" and len(command_parts) >= 4
                                  and command_parts[2].isdigit() and command_parts[3].isdigit()):
                                from live.copier_wallet import CopierWallet, rental_minute_cost
                                from live.follower_vault import FollowerVault
                                slot_no = int(command_parts[2])
                                days = int(command_parts[3])
                                wallet = CopierWallet()
                                now = time.time()
                                minute_key = int(now // 60)
                                minute_cost = rental_minute_cost(minute_key)
                                if not FollowerVault().get(target_id):
                                    error = "Complete secure API setup before assigning a rental seat."
                                elif wallet.balance_units(target_id) < minute_cost:
                                    error = "Add rental credit before assigning a seat."
                                else:
                                    error = self.telegram.assign_copier_slot(
                                        registry, target_id, slot_no, days,
                                        len(self.slots), now=now)
                                if error:
                                    result = error
                                else:
                                    target["rental_started_at"] = now
                                    target["rental_start_minute"] = minute_key
                                    target["rental_initial_charge_pending"] = True
                                    target["billing_next_at"] = now + 60
                                    target["rental_stopped"] = False
                                    result = (f"Assigned shared-account slot {slot_no} to {target.get('name', target_id)} "
                                              f"({self.telegram.assigned_copier_count(registry)}/"
                                              f"{self.telegram.max_copier_slots} copier slots used for {days} days; expires "
                                              f"{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(target['slot_expires_at']))}). "
                                              "Rental billing is active; trades/PnL remain shared.")
                                    if not self.telegram.save_user_registry(registry):
                                        registry = self.telegram.load_user_registry()
                                        target = registry.get(target_id, {})
                                        result = "Could not save the seat assignment. No rental was started."
                                    elif wallet.charge_minute(target_id, minute_key, minute_cost):
                                        target["rental_initial_charge_pending"] = False
                                        target["wallet_balance_units"] = wallet.balance_units(target_id)
                                    else:
                                        target["slot"] = None
                                        target["slot_expires_at"] = None
                                        target["billing_next_at"] = None
                                        target["rental_initial_charge_pending"] = False
                                        target["new_entries_disabled"] = True
                                        self.telegram.save_user_registry(registry)
                                        result = "Could not debit the first rental minute; no seat was assigned."
                            else:
                                result = ("Usage: /approve ID, /decline ID, /assign ID SLOT DAYS, "
                                          "/extend ID DAYS, or /unassign ID")
                            if not self.telegram.save_user_registry(registry):
                                result = "Could not save the registry change. No change was confirmed; check server storage and retry."
                            await self.telegram.send(result, key="user_admin", force=True,
                                                     chat_id=chat_id)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/margins" and is_admin:
                        margin_text = await self._telegram_admin_margin_text()
                        await self.telegram.send(margin_text, key="admin_margins",
                                                 force=True, chat_id=chat_id,
                                                 buttons=[[{"text": "🔄 Refresh margins",
                                                            "callback_data": "admin_margins"}],
                                                          [{"text": "↩️ Back to users",
                                                            "callback_data": "admin_users"}]])
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/credit" and is_admin:
                        command_parts = raw_text.split()
                        if len(command_parts) != 3:
                            reply = "Usage: /credit TELEGRAM_USER_ID AMOUNT"
                        else:
                            try:
                                from live.copier_wallet import (CopierWallet,
                                                                credit_amount_units)
                                target_id = command_parts[1].strip()
                                registry = self.telegram.load_user_registry()
                                if target_id not in registry:
                                    reply = "That Telegram user is not registered."
                                else:
                                    units = credit_amount_units(command_parts[2])
                                    wallet = CopierWallet()
                                    balance_units = wallet.admin_credit(
                                        chat_id, target_id, units)
                                    reply = (f"Added {units / 1_000_000_000:.9f} credits to "
                                             f"{registry[target_id].get('name') or target_id}. "
                                             f"New balance: {balance_units / 1_000_000_000:.9f} credits.")
                            except Exception as exc:
                                reply = str(exc) if exc.__class__.__name__ == "WalletError" else (
                                    "Could not add credits. Check the user ID and amount, then retry.")
                        await self.telegram.send(reply, key=f"admin_credit:{chat_id}",
                                                 force=True, chat_id=chat_id)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/drive_setup" and is_admin:
                        try:
                            from live.google_drive_backup import issue_setup_link
                            setup_link = issue_setup_link(
                                chat_id, os.getenv("FOLLOWER_SETUP_ORIGIN", ""))
                            reply = ("🔐 Google Drive backup setup\n\n"
                                     "This one-time link expires in 20 minutes. Run the local authorization helper from the bot repository and enter the link when prompted. It will request Drive file access, encrypt backup data, and send the setup directly over HTTPS. Do not forward the link.\n\n"
                                     + setup_link)
                        except Exception:
                            reply = "Drive setup is unavailable. Confirm the HTTPS enrollment service is configured."
                        await self.telegram.send(reply, key=f"drive_setup:{chat_id}",
                                                 force=True, chat_id=chat_id)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/monitor":
                        if not is_admin:
                            reply = "This HTTPS monitor command is admin-only."
                        else:
                            monitor_link = self._telegram_monitor_link(chat_id)
                            reply = (
                                "🌐 V14 Remote Monitor (read-only, no trading controls). "
                                "Open from any browser and do not forward the link:\n\n" + monitor_link
                                if monitor_link else
                                "The HTTPS remote monitor is unavailable. Check that the HTTPS service is running."
                            )
                        await self.telegram.send(
                            reply, key=f"monitor:{chat_id}", force=True, chat_id=chat_id,
                        )
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text in ("/wallet", "/slot") and not is_admin:
                        wallet_text, wallet_buttons = await self._telegram_wallet_menu(chat_id)
                        await self.telegram.send(wallet_text, key=f"wallet:{chat_id}",
                                                 force=True, chat_id=chat_id,
                                                 buttons=wallet_buttons)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/deposit" and not is_admin:
                        command_parts = raw_text.split()
                        receiver = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
                        try:
                            from live.follower_vault import FollowerVault
                            credentials_saved = FollowerVault().get(str(chat_id)) is not None
                        except Exception:
                            credentials_saved = False
                        if user_record.get("status") != "approved":
                            result = "Register with /start first."
                        elif not credentials_saved:
                            result = "Complete secure API setup before topping up. Use the Secure API setup button; never send credentials in Telegram."
                        elif not receiver:
                            result = "TRX deposits are not configured. Contact the administrator."
                        elif len(command_parts) != 2:
                            topup_link = self._telegram_topup_link(chat_id)
                            result = (
                                "Open the HTTPS top-up page for the QR code and on-site confirmation. "
                                "If HTTPS is unavailable, save your transaction hash and use the backup "
                                "command /deposit TRANSACTION_HASH.\n\n" + topup_link
                                if topup_link else
                                "HTTPS top-up is unavailable. Backup command: /deposit TRANSACTION_HASH"
                            )
                        else:
                            try:
                                from live.tron_payments import verify_trx_payment
                                from live.copier_wallet import (CopierWallet,
                                                                fetch_trx_usdt_price)
                                payment = await asyncio.to_thread(
                                    verify_trx_payment, command_parts[1], receiver)
                                trx_usdt = await asyncio.to_thread(fetch_trx_usdt_price)
                                wallet = CopierWallet()
                                credited_units = wallet.credit_deposit(
                                    chat_id, payment.txid, payment.amount_sun,
                                    trx_usdt, payment.block_number)
                                result = (f"Deposit confirmed: {payment.amount_trx:.6f} TRX × "
                                          f"${trx_usdt:.6f} = {credited_units / 1_000_000_000:.6f} credits. "
                                          f"Balance: {wallet.balance_units(chat_id) / 1_000_000_000:.6f} credits.")
                            except Exception as exc:
                                result = (str(exc) if exc.__class__.__name__ in
                                          ("PaymentVerificationError", "WalletError") else
                                          "Could not verify and credit that transaction. Check the hash and retry.")
                        wallet_text, wallet_buttons = await self._telegram_wallet_menu(chat_id)
                        await self.telegram.send(result + "\n\n" + wallet_text,
                                                 key=f"deposit:{chat_id}", force=True,
                                                 chat_id=chat_id, buttons=wallet_buttons)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if not is_admin and user_record.get("status") != "approved":
                        if text == "/name":
                            requested_name = parts[1].strip() if len(parts) > 1 else ""
                            if requested_name:
                                self.telegram.save_user_name(chat_id, requested_name)
                                user_record["name"] = requested_name[:40]
                                registry[str(chat_id)] = user_record
                                self.telegram.save_user_registry(registry)
                                response = "Display name saved. Your account is approved; rental credit is required before a seat can be assigned."
                            else:
                                response = "Set your display name with /name Your Name."
                            await self.telegram.send(response, key=f"name:{chat_id}",
                                                     force=True, chat_id=chat_id)
                        elif text == "/start":
                            await self.telegram.send(
                                "Set your display name with /name Your Name, then add rental credit for automatic seat assignment.",
                                key=f"pending:{chat_id}", force=True, chat_id=chat_id)
                        self._ack_telegram_update(telegram_update_id)
                        continue
                    if text == "/name":
                        requested_name = parts[1].strip() if len(parts) > 1 else ""
                        if not requested_name:
                            reply = "Set your display name with /name Your Name (up to 40 characters)."
                        elif self.telegram.save_user_name(chat_id, requested_name):
                            reply = f"Display name saved as: {requested_name[:40]}"
                        else:
                            reply = "Could not save your display name. Please try again later."
                        await self.telegram.send(reply, key=f"name:{chat_id}",
                                                 force=True, chat_id=chat_id)
                    elif text == "/users" and str(chat_id) == self.telegram.admin_chat_id:
                        snap = self.dashboard_snapshot()
                        active = [slot for slot in snap.get("slots", [])
                                  if slot.get("occupied")]
                        upnl = sum(float(slot.get("pnl_usd") or 0.0)
                                   for slot in active)
                        lines = [
                            f"{names.get(user_id, 'Unnamed')} ({user_id})"
                            for user_id in sorted(self.telegram.allowed_status_chats)
                        ] or ["No authorized users"]
                        report = ("👥 USER STATUS\n" + "\n".join(lines) +
                                  f"\n\nShared account: {len(active)}/{len(snap.get('slots', []))} slots occupied; "
                                  f"{max(0, len(snap.get('slots', [])) - len(active))} available.\n"
                                  f"Open slot unrealized PnL: {upnl:+.2f}\n"
                                  "Slots and PnL belong to the shared account; individual user PnL is not tracked.")
                        await self.telegram.send(report, key=f"users:{chat_id}",
                                                 force=True, chat_id=chat_id)
                    elif text == "/start":
                        if is_admin:
                            await self.telegram.send(
                                "🛡️ V14 MASTER ADMIN\n\nManage copy-trading access requests and monitor the shared source bot. Use the admin buttons below or /users and /status.\nTrading involves risk. Copy trades at your own risk.\nNever share your API key or secret with anyone.",
                                key=f"admin_start:{chat_id}", force=True,
                                chat_id=chat_id,
                                buttons=[[{"text": "Registration requests",
                                           "callback_data": "admin_users"}],
                                         [{"text": "Bot status",
                                           "callback_data": "admin_status"}],
                                         [{"text": "🌐 HTTPS monitor",
                                           "callback_data": "admin_monitor"}]])
                            self._ack_telegram_update(telegram_update_id)
                            continue
                        await self.telegram.send(
                            "Welcome to V14 APEX Monitor. This bot provides read-only trading status and alerts.\n\n"
                            "Create your account on Gate.com first, then register for copy-trading access.\n"
                            "Use /name Your Name to set your display name, /slot to view and choose a seat, and /status to view shared slots and PnL.\n"
                            "Trading involves risk. Copy trades at your own risk.\n"
                            "Never share your API key or secret with anyone.\n"
                            "Approved copiers can open a one-time HTTPS setup link with /api_setup. Never send API keys, secrets, or passwords in Telegram.",
                            key=f"start:{chat_id}", force=True, chat_id=chat_id,
                            buttons=[[{"text": "📊 My bot status", "callback_data": "copier_status"}],
                                     [{"text": "🪑 Slots & rental wallet", "callback_data": "slot_menu"}],
                                     [{"text": "🔐 Secure API setup", "callback_data": "api_setup"}],
                                     [{"text": "❔ Help", "callback_data": "copier_help"}]],
                        )
                    elif text == "/status":
                        status_buttons = ([
                            [{"text": "⏹ Stop rental", "callback_data": "stop_rental"}],
                            [{"text": "🪑 Slots / wallet", "callback_data": "slot_menu"}],
                        ] if not is_admin and user_record.get("slot") is not None else [
                            [{"text": "🪑 Slots / wallet", "callback_data": "slot_menu"}],
                        ])
                        await self.telegram.send(
                            self._telegram_status_text(chat_id, username),
                            key=f"status:{chat_id}", force=True, chat_id=chat_id,
                            buttons=([[{"text": "📋 Applications / users", "callback_data": "admin_users"},
                                       {"text": "🔄 Refresh status", "callback_data": "admin_status"}]]
                                     if is_admin else status_buttons))
                    elif text == "/help":
                        await self.telegram.send(
                            "Read-only commands:\n/status — shared slots, phase, protection, PnL, learning\n"
                            "/slot — rental credit, price and available seats\n"
                            "/deposit TRANSACTION_HASH — verify a confirmed native TRX deposit\n"
                            "/name Your Name — set your display name\n/users — admin overview in the main bot chat\n"
                            "/api_setup — open your one-time secure Gate setup link\n"
                            "/assign ID SLOT DAYS, /extend ID DAYS, /unassign ID — admin seat time controls\n"
                            "/credit ID AMOUNT — add rental credits to a registered user; /margins — refresh copier futures margin\n"
                            "/help — this message\n\n"
                            "Never send your API key, secret, or password in Telegram. Use a dedicated Gate API key with futures permission only; withdrawals and wallet transfers must be disabled.\n"
                            "Secure setup requires an assigned bot seat and the Vultr HTTPS service to be online. Registration is automatic; seat assignment requires rental credit and capacity.",
                            key=f"help:{chat_id}", force=True, chat_id=chat_id,
                            buttons=([[{"text": "📋 Applications / users", "callback_data": "admin_users"},
                                       {"text": "🔄 Bot status", "callback_data": "admin_status"}]]
                                     if is_admin else
                                     [[{"text": "📊 My bot status", "callback_data": "copier_status"},
                                       {"text": "🔐 Secure API setup", "callback_data": "api_setup"}]]))
                    elif text == "/api_setup":
                        if not is_admin and user_record.get("status") != "approved":
                            await self.telegram.send(
                                "Register with /start before setting up API credentials.",
                                key=f"setup_locked:{chat_id}", force=True, chat_id=chat_id)
                            self._ack_telegram_update(telegram_update_id)
                            continue
                        reply = self._telegram_api_setup_text(chat_id)
                        await self.telegram.send(reply, key=f"api_setup:{chat_id}",
                                                 force=True, chat_id=chat_id)
                    elif callback:
                        callback_chat = chat_id
                        if callback_data == "start_menu":
                            await self.telegram.send(
                                "Welcome to V14 APEX Monitor. Register automatically, then add USDT credit via confirmed native TRX to rent one of five copier seats.\nTrade at your own risk. Never share your API key or secret in Telegram.",
                                key=f"start_menu:{callback_chat}", force=True,
                                chat_id=callback_chat,
                                buttons=[[{"text": "🪑 Slots / rental wallet",
                                           "callback_data": "slot_menu"}],
                                         [{"text": "▶️ Start / register",
                                           "callback_data": "register"}]])
                        elif callback_data == "topup_guide" and self.telegram.status_chat_allowed(callback_chat):
                            receiver = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
                            if not receiver:
                                guide = "TRX top-ups are not configured yet. Contact the administrator."
                            else:
                                guide = (
                                    "📖 Top up with GCash / GCrypto\n\n"
                                    "1. In GCash, open Top Up → Market, search for TRX, and buy the amount you want.\n"
                                    "2. Open Portfolio → TRX → Send. Enter the amount and the TRX bot address shown in /wallet.\n"
                                    "3. Check the confirmation box and review the address and amount, then tap Send TRX. GCrypto sends TRX on the Tron network.\n"
                                    "4. Check the displayed fee and minimum before sending. Consider a small test transfer first. Crypto transfers cannot be reversed.\n"
                                    "5. After the transfer is confirmed on-chain, return here and submit /deposit TRANSACTION_HASH. The bot verifies the transaction and credits its TRX value in USDT credits.\n\n"
                                    "Never share your GCash OTP, wallet recovery phrase, or Gate API credentials."
                                )
                            await self.telegram.send(guide, key=f"topup_guide:{callback_chat}",
                                                     force=True, chat_id=callback_chat,
                                                     buttons=[[{"text": "↩️ Back to wallet", "callback_data": "wallet_menu"}]])
                        elif callback_data in ("wallet_menu", "slot_menu") and self.telegram.status_chat_allowed(callback_chat):
                            wallet_text, wallet_buttons = await self._telegram_wallet_menu(callback_chat)
                            await self.telegram.send(wallet_text, key=f"wallet:{callback_chat}",
                                                     force=True, chat_id=callback_chat,
                                                     buttons=wallet_buttons)
                        elif callback_data.startswith("rent_slot:") and self.telegram.status_chat_allowed(callback_chat):
                            try:
                                from live.copier_wallet import CopierWallet, rental_minute_cost
                                from live.follower_vault import FollowerVault
                                requested_seat = int(callback_data.split(":", 1)[1])
                                now = time.time()
                                minute_key = int(now // 60)
                                minute_cost = rental_minute_cost(minute_key)
                                wallet = CopierWallet()
                                registry = self.telegram.load_user_registry()
                                row = registry.get(str(callback_chat), {})
                                error = None
                                if row.get("status") != "approved":
                                    error = "Register first with /start."
                                elif not FollowerVault().get(str(callback_chat)):
                                    error = "Complete secure API setup before selecting a rental seat."
                                elif row.get("slot") is not None:
                                    error = "You already have a seat assigned."
                                elif wallet.balance_units(callback_chat) < minute_cost:
                                    error = "Add rental credit first with /deposit TRANSACTION_HASH."
                                else:
                                    error = self.telegram.assign_copier_slot(
                                        registry, callback_chat, requested_seat, 365,
                                        self.telegram.max_copier_slots, now=now)
                                if error:
                                    result = error
                                else:
                                    row = registry[str(callback_chat)]
                                    row["slot_expires_at"] = None
                                    row["rental_started_at"] = now
                                    row["rental_start_minute"] = minute_key
                                    row["rental_initial_charge_pending"] = True
                                    row["billing_next_at"] = now + 60
                                    row["rental_stopped"] = False
                                    if not self.telegram.save_user_registry(registry):
                                        row["slot"] = None
                                        result = "Could not save the seat assignment. No rental was started."
                                    elif wallet.charge_minute(callback_chat, minute_key, minute_cost):
                                        row["rental_initial_charge_pending"] = False
                                        row["wallet_balance_units"] = wallet.balance_units(callback_chat)
                                        result = f"Seat {requested_seat} assigned. Rental is active at 0.0082 credits per hour, charged by the minute."
                                        if not self.telegram.save_user_registry(registry):
                                            result += " Registry update is pending recovery; contact support if status does not refresh."
                                    else:
                                        row["slot"] = None
                                        row["slot_expires_at"] = None
                                        row["billing_next_at"] = None
                                        row["rental_initial_charge_pending"] = False
                                        self.telegram.save_user_registry(registry)
                                        result = "Could not debit the initial minute. Seat assignment was canceled."
                            except (ValueError, TypeError):
                                result = "Invalid seat selection. Refresh /wallet."
                            wallet_text, wallet_buttons = await self._telegram_wallet_menu(callback_chat)
                            await self.telegram.send(result + "\n\n" + wallet_text,
                                                     key=f"rent_slot:{callback_chat}", force=True,
                                                     chat_id=callback_chat, buttons=wallet_buttons)
                        elif callback_data == "resume_rental" and self.telegram.status_chat_allowed(callback_chat):
                            from live.copier_wallet import CopierWallet, rental_minute_cost
                            from live.follower_vault import FollowerVault
                            wallet = CopierWallet()
                            registry = self.telegram.load_user_registry()
                            row = registry.get(str(callback_chat), {})
                            now = time.time()
                            minute_key = int(now // 60)
                            minute_cost = rental_minute_cost(minute_key)
                            if row.get("slot") is None:
                                result = "No held seat is available to resume."
                            elif row.get("exit_requested"):
                                result = "Copier exit is still pending; wait for position and order reconciliation."
                            elif row.get("rental_initial_charge_pending"):
                                result = "The first rental debit is still pending; retry after billing settles."
                            elif not FollowerVault().get(str(callback_chat)):
                                result = "Complete secure API setup before resuming a rental."
                            elif wallet.balance_units(callback_chat) < minute_cost:
                                result = "Add rental credit first with /deposit TRANSACTION_HASH."
                            else:
                                row["rental_start_minute"] = minute_key
                                row["rental_started_at"] = now
                                row["rental_initial_charge_pending"] = True
                                row["billing_next_at"] = now + 60
                                row["rental_stopped"] = False
                                row["rental_balance_depleted"] = False
                                row["new_entries_disabled"] = False
                                result = ("Rental resumed. Billing is 0.0082 credits per hour, "
                                          "deducted by the minute.")
                                if not self.telegram.save_user_registry(registry):
                                    result = "Could not save the resume request. Retry in a moment."
                                elif wallet.charge_minute(callback_chat, minute_key, minute_cost):
                                    row["rental_initial_charge_pending"] = False
                                    row["wallet_balance_units"] = wallet.balance_units(callback_chat)
                                    self.telegram.save_user_registry(registry)
                                else:
                                    row["rental_stopped"] = True
                                    row["new_entries_disabled"] = True
                                    row["billing_next_at"] = None
                                    row["rental_initial_charge_pending"] = False
                                    self.telegram.save_user_registry(registry)
                                    result = "Could not debit the first minute; rental remains stopped."
                            wallet_text, wallet_buttons = await self._telegram_wallet_menu(callback_chat)
                            await self.telegram.send(result + "\n\n" + wallet_text,
                                                     key=f"resume_rental:{callback_chat}", force=True,
                                                     chat_id=callback_chat, buttons=wallet_buttons)
                        elif callback_data == "stop_rental" and self.telegram.status_chat_allowed(callback_chat):
                            registry = self.telegram.load_user_registry()
                            row = registry.get(str(callback_chat), {})
                            if row.get("slot") is None:
                                result = "No active seat rental was found."
                            else:
                                row["rental_stopped"] = True
                                row["new_entries_disabled"] = True
                                row["billing_next_at"] = None
                                row["exit_requested"] = True
                                row["rental_exit_status"] = "requested"
                                result = ("Rental billing stopped. Closing tracked copier positions now; "
                                          "the seat stays locked until Gate confirms flat positions and cleared protection.")
                            if row.get("exit_requested") and not self.telegram.save_user_registry(registry):
                                result = "Could not save the stop request. Please retry."
                            elif row.get("exit_requested"):
                                _exit_ok, result = await self._process_copier_exit(
                                    str(callback_chat))
                            wallet_text, wallet_buttons = await self._telegram_wallet_menu(callback_chat)
                            await self.telegram.send(result + "\n\n" + wallet_text,
                                                     key=f"stop_rental:{callback_chat}", force=True,
                                                     chat_id=callback_chat, buttons=wallet_buttons)
                        elif (callback.get("data") == "copier_status"
                                and self.telegram.status_chat_allowed(callback_chat)):
                            status_buttons = ([
                                [{"text": "⏹ Stop rental", "callback_data": "stop_rental"}],
                                [{"text": "🪑 Slots / wallet", "callback_data": "slot_menu"}],
                            ] if user_record.get("slot") is not None else [
                                [{"text": "🪑 Slots / wallet", "callback_data": "slot_menu"}],
                            ])
                            await self.telegram.send(
                                self._telegram_status_text(callback_chat, username),
                                key=f"status:{callback_chat}", force=True,
                                chat_id=callback_chat,
                                buttons=status_buttons)
                        elif (callback.get("data") == "copier_help"
                              and self.telegram.status_chat_allowed(callback_chat)):
                            await self.telegram.send(
                                "Commands: /status, /name Your Name, /api_setup, /help.\n"
                                "Use a dedicated Gate futures API key with withdrawals and wallet transfers disabled. "
                                "Never send API credentials in Telegram.",
                                key=f"help:{callback_chat}", force=True,
                                chat_id=callback_chat,
                                buttons=[[{"text": "📊 My bot status", "callback_data": "copier_status"},
                                          {"text": "🔐 Secure API setup", "callback_data": "api_setup"}]])
                        elif (callback.get("data") == "admin_users" and is_admin):
                            pending = [(user_id, row) for user_id, row in registry.items()
                                       if row.get("status") == "pending"]
                            seated_rows = [(user_id, row) for user_id, row in registry.items()
                                           if row.get("status") == "approved"
                                           and row.get("slot") is not None]
                            approved_waiting = [(user_id, row) for user_id, row in registry.items()
                                                if row.get("status") == "approved"
                                                and row.get("slot") is None]
                            seated = self.telegram.assigned_copier_count(registry)
                            seat_summary_lines = []
                            for user_id, row in seated_rows:
                                try:
                                    expiry = time.strftime(
                                        "%Y-%m-%d %H:%M UTC",
                                        time.gmtime(float(row["slot_expires_at"])))
                                except (KeyError, TypeError, ValueError, OverflowError):
                                    expiry = "no expiry set"
                                seat_summary_lines.append(
                                    f"• {row.get('name', user_id)} ({user_id}) — "
                                    f"slot {row.get('slot')}, expires {expiry}")
                            seat_summary = "\n".join(seat_summary_lines) or "No assigned copier seats."
                            waiting_summary = "\n".join(
                                f"• {row.get('name', user_id)} ({user_id}) — approved, no assigned slot"
                                for user_id, row in approved_waiting
                            ) or "None."
                            message_text = (f"🪑 Copier seats: {seated}/"
                                            f"{self.telegram.max_copier_slots} · available: "
                                            f"{max(0, self.telegram.max_copier_slots - seated)}\n\n"
                                            f"Assigned seats:\n{seat_summary}\n\n"
                                            f"Approved, not seated:\n{waiting_summary}\n\n"
                                            "📋 Pending registration requests:\n" + (
                                "\n".join(f"{row.get('name', 'Unnamed')} ({user_id})"
                                          for user_id, row in pending)
                                if pending else "none"))
                            buttons = [[
                                {"text": f"Approve {user_id}"[:30],
                                 "callback_data": f"admin_approve:{user_id}"},
                                {"text": f"Decline {user_id}"[:30],
                                 "callback_data": f"admin_decline:{user_id}"},
                            ] for user_id, _row in pending]
                            buttons = [[{"text": "💰 Refresh copier margins",
                                         "callback_data": "admin_margins"}]] + buttons
                            await self.telegram.send(message_text,
                                key=f"admin_users:{callback_chat}", force=True,
                                chat_id=callback_chat, buttons=buttons or None)
                        elif callback_data == "admin_margins" and is_admin:
                            margin_text = await self._telegram_admin_margin_text()
                            await self.telegram.send(
                                margin_text, key="admin_margins", force=True,
                                chat_id=callback_chat,
                                buttons=[[{"text": "🔄 Refresh margins",
                                           "callback_data": "admin_margins"}],
                                         [{"text": "↩️ Back to users",
                                           "callback_data": "admin_users"}]])
                        elif (callback.get("data") == "admin_status" and is_admin):
                            await self.telegram.send(
                                self._telegram_status_text(callback_chat, "MASTER ADMIN"),
                                key=f"admin_status:{callback_chat}", force=True,
                                chat_id=callback_chat)
                        elif (callback.get("data") == "admin_monitor" and is_admin):
                            monitor_link = self._telegram_monitor_link(callback_chat)
                            reply = (
                                "🌐 V14 Remote Monitor (read-only). Open from any browser and do not forward the link:\n\n" + monitor_link
                                if monitor_link else
                                "The HTTPS remote monitor is unavailable. Check that the HTTPS service is running."
                            )
                            await self.telegram.send(
                                reply, key=f"admin_monitor:{callback_chat}", force=True,
                                chat_id=callback_chat,
                                buttons=([[{"text": "🌐 Open remote monitor", "url": monitor_link}]]
                                         if monitor_link else None))
                        elif (callback.get("data") == "api_setup"
                                and self.telegram.status_chat_allowed(callback_chat)):
                            if not is_admin and user_record.get("status") != "approved":
                                await self.telegram.send(
                                    "Register with /start before setting up API credentials.",
                                    key=f"setup_locked:{callback_chat}", force=True,
                                    chat_id=callback_chat)
                                self._ack_telegram_update(telegram_update_id)
                                continue
                            await self.telegram.send(
                                self._telegram_api_setup_text(callback_chat),
                                key=f"api_setup:{callback_chat}", force=True, chat_id=callback_chat)
                    self._ack_telegram_update(telegram_update_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"Telegram status loop: {exc}")
            await asyncio.sleep(2.0)

    async def _position_snapshot(self) -> Dict[str, float]:
        """Return live exchange contracts by hedge side, fail-closed on errors."""
        positions = await self.exchange.fetch_positions([self.market])
        result = {"long": 0.0, "short": 0.0}
        for position in positions:
            if position.get("symbol") != self.market:
                continue
            side = str(position.get("side", "")).lower()
            if side in result:
                result[side] += abs(float(
                    position.get("contracts", 0.0)
                    or position.get("size", 0.0) or 0.0))
        return result

    def _add_daily_realized_pnl(self, amount: float) -> None:
        """Apply realized PnL to the current UTC trading day, including losses."""
        current_utc_date = time.strftime("%Y-%m-%d", time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0
        self.daily_realized_pnl += float(amount or 0.0)

    def slot_mark_notional(self, slot: PhysicalSlot, price: Optional[float] = None) -> float:
        """Current mark-to-market notional for one occupied short slot."""
        if not slot.occupied:
            return 0.0
        return max(0.0, float(slot.size) * self._mark_price(price))

    def slot_entry_notional(self, slot: PhysicalSlot) -> float:
        """Entry notional for one occupied short slot; Gate margin is entry notional / 5."""
        if not slot.occupied:
            return 0.0
        return max(0.0, float(slot.size) * float(slot.entry_price))

    def long_mark_notional(self, price: Optional[float] = None) -> float:
        if not self.long_bull_active:
            return 0.0
        return max(0.0, float(self.long_bull_size) * self._mark_price(price))

    def long_entry_notional(self) -> float:
        if not self.long_bull_active:
            return 0.0
        return max(0.0, float(self.long_bull_size) * float(self.long_bull_entry))

    def onex_slot(self) -> Optional[PhysicalSlot]:
        """The dedicated 1x slot, if the active book has one."""
        matches = [s for s in self.slots.values() if float(s.max_lev) <= 1.0]
        return min(matches, key=lambda s: s.slot_no) if matches else None

    def long_only_slot(self) -> Optional[PhysicalSlot]:
        matches = [s for s in self.slots.values() if s.reserved_for == "LONG_ONLY"]
        return min(matches, key=lambda s: s.slot_no) if matches else None

    def short_slots(self) -> List[PhysicalSlot]:
        """Slots available to the short book; the long-only slot is excluded."""
        return [s for s in self.slots.values() if s.reserved_for != "LONG_ONLY"]

    @staticmethod
    def is_long_slot(slot: PhysicalSlot) -> bool:
        return slot.reserved_for == "LONG_ONLY"

    @staticmethod
    def is_short_slot(slot: PhysicalSlot) -> bool:
        return slot.reserved_for == "SHORT_ONLY"

    def short_only_slot(self) -> Optional[PhysicalSlot]:
        """The dedicated SHORT_ONLY slot, if the active book has one."""
        matches = [s for s in self.slots.values() if s.reserved_for == "SHORT_ONLY"]
        return min(matches, key=lambda s: s.slot_no) if matches else None

    def onex_slot_is_free(self) -> bool:
        slot = self.onex_slot()
        return bool(slot is not None and not slot.occupied and not slot.reserved_for)

    def long_slot_is_free(self) -> bool:
        """The long-only 1x slot, or the shared 1x slot when no extra exists."""
        long_slot = self.long_only_slot()
        if long_slot is not None:
            return not self.long_bull_active and not long_slot.occupied
        return self.onex_slot_is_free()

    def has_open_short(self) -> bool:
        """True when any physical short slot holds a position."""
        return any(s.occupied and not self.is_long_slot(s)
                   for s in self.slots.values())

    def long_short_conflict(self, direction: str) -> bool:
        """Global long/short exclusivity for the overlay and short slots.

        With dedicated LONG_ONLY / SHORT_ONLY slots, a long in slot 1 and a
        short in slot 2 can coexist; same-direction slot-full is handled by
        ``select_conviction_slot`` (it never returns an occupied slot). This
        method only reports true opposite-direction overlay conflicts that
        require releasing the existing position first.
        """
        if direction == "long":
            # A short in its own SHORT_ONLY slot does not block a long.
            # Only the separate long overlay (long_bull) is long-side state.
            return False
        if direction == "short":
            # A short conflicts only with the separate long overlay, which
            # must be flattened before shorting. A long in slot 1 does not
            # block a short in slot 2.
            return bool(self.long_bull_active)
        raise ValueError(f"unknown direction: {direction}")

    @staticmethod
    def short_may_override_long(is_strict: bool, consensus_leverage: float,
                                funnel_ok: bool) -> bool:
        """Only a strict-funnel or valid consensus short may take over a long."""
        return bool(funnel_ok or consensus_leverage > 0) and bool(
            is_strict or consensus_leverage > 0)

    async def _release_long_for_short(self, price: float, strat_key: str,
                                      reason: str) -> bool:
        """Flatten the long before a qualifying short enters. Never both."""
        if not self.long_bull_active:
            return True
        prior_exit = self.long_bull_last_exit_time
        self._close_long_bull(price, f"SHORT_OVERRIDE_{reason}")
        if self.long_bull_active:
            dash_logger.info(
                f"🛑 [{strat_key}] Short override aborted: long did not close.")
            return False
        # Re-entry cooldown applies after a long's normal exit, not after a
        # deliberate short override. The short itself still obeys its own
        # strategy cooldown and slot rules.
        self.long_bull_last_exit_time = prior_exit
        return True

    def current_portfolio_notional(self, price: Optional[float] = None) -> float:
        """Total live notional: all occupied short slots plus the long overlay."""
        mark = self._mark_price(price)
        short_notional = sum(max(0.0, float(slot.size) * mark)
                             for slot in self.slots.values()
                             if slot.occupied and not self.is_long_slot(slot))
        return short_notional + self.long_mark_notional(mark)

    def current_portfolio_entry_notional(self) -> float:
        """Total notional at entry, which is the base for Gate margin."""
        short_entry = sum(self.slot_entry_notional(slot)
                          for slot in self.slots.values()
                          if slot.occupied and not self.is_long_slot(slot))
        return short_entry + self.long_entry_notional()

    def current_portfolio_margin(self) -> float:
        """Margin reserved on Gate's fixed-5x market for all live exposure."""
        return self.current_portfolio_entry_notional() / self.base_leverage

    def configured_start_margin(self) -> float:
        """Total collateral the configured slot book can deploy at start.

        Short tiers carry their own margin pools; the long-only slot carries a
        separate budget. Gate posts margin at ``base_leverage`` regardless of
        the slot's investor leverage, so each slot's margin budget is its
        budget percentage of equity. Tier budgets are stored per slot already
        split, so summing every slot yields the total deployed margin.
        """
        equity = float(self.account_equity)
        return max(0.0, sum(float(slot.budget_pct) for slot in self.slots.values()) * equity)

    def affordable_margin(self, requested: float) -> float:
        """Cap a slot budget by the free margin Gate will actually lend."""
        return max(0.0, min(float(requested),
                            float(self.free_margin) - MIN_FREE_MARGIN_USD))

    async def _maybe_free_sub_budget(self, need_usd: float) -> float:
        """Hook: release margin held by SUB sleeves for a MAIN entry.

        The base engine holds no SUB sleeves; the live engine overrides this
        to close SUB sleeves (positive first, else the worst loser) when the
        MAIN book needs margin. Returns the margin reclaimed, in USD.
        """
        return 0.0

    def _record_entry_rejection(self, slot: "PhysicalSlot", strat: "StrategyProfile",
                                err_text: str) -> None:
        """Surface a broker rejection and back the strategy off instead of retrying."""
        strat.last_margin_reject_time = time.time()
        strat.last_margin_reject_msg = err_text
        dash_logger.info(
            f"❌ [ENTRY REJECTED: SLOT-{slot.slot_no:02d} | {strat.key}] Gate.io refused the order: {err_text}"
        )
        if ENTRY_REJECT_BACKOFF_SECS > 0:
            dash_logger.info(
                f"   ⏸️  [{strat.key}] Backing off {ENTRY_REJECT_BACKOFF_SECS/60.0:.0f}m before retrying this entry."
            )

    def _annual_trade_count(self, key: str) -> Optional[int]:
        """Annualized signal frequency from actual strategy entry counts."""
        counts = self._entry_counts.get(key, 0)
        if counts <= 0:
            return None
        hours = max((time.time() - self._engine_start_time) / 3600.0, 1.0)
        return int(round((counts / hours) * 8760))

        self.save_statistics()

    def portfolio_notional_limit(self) -> float:
        return max(0.0, float(self.account_equity) * self.max_portfolio_notional_pct)

    def slot_notional_limit(self) -> float:
        return max(0.0, float(self.account_equity) * self.max_slot_notional_pct)

    # ---- Tier budget allocation ---------------------------------------
    # Budget is expressed in entry notional, not margin. Gate's fixed 5x
    # leverage only changes the collateral, never the budget being allocated.
    @staticmethod
    def tier_rank(slot: PhysicalSlot) -> int:
        """Lower number = higher priority.

        The declared slot tier is authoritative. Legacy layouts set it to the
        leverage class (5x=1 .. 1x=5); the Governor layouts keep distinct
        priority classes even though every slot carries the same 5x ceiling.
        """
        try:
            tier = int(getattr(slot, "tier", 0) or 0)
        except (TypeError, ValueError):
            tier = 0
        if 1 <= tier <= 5:
            return tier
        if slot.max_lev >= 5.0:
            return 1
        if slot.max_lev >= 4.0:
            return 2
        if slot.max_lev >= 3.0:
            return 3
        if slot.max_lev >= 2.0:
            return 4
        return 5

    def tier_notional_capacity(self, tier_rank: int,
                               leverage: Optional[float] = None) -> float:
        """Total entry-notional capacity allocated to one leverage tier.

        Tier budgets are margin allocations. Convert them using the leverage
        actually assigned to the position; using the exchange's fixed 5x
        setting here made lower-leverage slots receive oversized positions.
        """
        total_pct = TIER_TOTAL_BUDGET_PCT.get(int(tier_rank), 0.0)
        tier_leverage = (TIER_LEVERAGE.get(int(tier_rank), 1.0)
                         if leverage is None else max(0.0, float(leverage)))
        return float(self.account_equity) * total_pct / 100.0 * tier_leverage

    def tier_slot_count(self, tier_rank: int) -> int:
        """Physical short-slot count for a tier, used for the equal split."""
        actual = sum(1 for s in self.short_slots() if int(s.tier) == int(tier_rank))
        if actual:
            return actual
        return max(1, int(TIER_TOTAL_BUDGET_COUNTS.get(int(tier_rank), 1)))

    def tier_used_notional(self, tier_rank: int) -> float:
        return sum(self.slot_entry_notional(s)
                   for s in self.slots.values()
                   if s.occupied and not self.is_long_slot(s)
                   and self.tier_rank(s) == tier_rank)

    def tier_open_count(self, tier_rank: int) -> int:
        return sum(1 for s in self.slots.values()
                   if s.occupied and not self.is_long_slot(s)
                   and self.tier_rank(s) == tier_rank)

    def tier_available_notional(self, tier_rank: int) -> float:
        """Unused capacity owned by this tier; tiers do not borrow each other."""
        return max(0.0, self.tier_notional_capacity(tier_rank)
                   - self.tier_used_notional(tier_rank))

    def tier_pool_notional(self, tier_rank: int) -> float:
        """Total capacity owned by this tier."""
        return self.tier_notional_capacity(tier_rank)

    def tier_remaining_pool(self, tier_rank: int) -> float:
        """Remaining tier capacity after this tier's committed notional."""
        committed = sum(self.slot_entry_notional(s)
                        for s in self.slots.values()
                        if s.occupied and self.tier_rank(s) == tier_rank)
        return max(0.0, self.tier_pool_notional(tier_rank) - committed)

    def tier_target_notional(self, tier_rank: int,
                             leverage: Optional[float] = None) -> float:
        """Fixed per-slot notional share at the requested tier leverage."""
        return (self.tier_notional_capacity(tier_rank, leverage)
                / self.tier_slot_count(tier_rank))

    def tier_stop_risk(self, tier_rank: int) -> float:
        return sum(float(s.size) * float(s.sl_dist)
                   for s in self.slots.values()
                   if s.occupied and self.tier_rank(s) == tier_rank)

    def slot_capacity_share_notional(self, slot: PhysicalSlot, capacity_share: float) -> float:
        """Convert a full-capacity share into this slot's actual notional.

        Stage-1 probes only use 1/5 of their capacity share, matching the
        investor 1x = 1/5 of Gate's fixed 5x market notional.
        """
        stage_lev = 1.0 if slot.scale_stage == 1 else max(1.0, float(slot.max_lev))
        return capacity_share * (stage_lev / max(1.0, float(slot.max_lev)))

    def stage_notional_factor(self, slot: PhysicalSlot, stage_num: int) -> float:
        stage_lev = 1.0 if stage_num == 1 else max(1.0, float(slot.max_lev))
        return stage_lev / max(1.0, float(slot.max_lev))

    def record_notional_peak(self, price: Optional[float] = None) -> None:
        notional = self.current_portfolio_notional(price)
        margin = self.current_portfolio_margin()
        limit = self.portfolio_notional_limit()
        utilization = (notional / limit * 100.0) if limit > 0 else 0.0
        leverage = notional / max(float(self.account_equity), 1e-9)
        self.peak_notional = max(self.peak_notional, notional)
        self.peak_notional_utilization_pct = max(self.peak_notional_utilization_pct, utilization)
        self.peak_effective_leverage = max(self.peak_effective_leverage, leverage)
        self.peak_margin = max(self.peak_margin, margin)

    def _conviction_score(self, strat: StrategyProfile, price: float,
                          strict: bool, relaxed: bool) -> float:
        """Rank a triggered signal from 0-100 using evidence available now."""
        score = 35.0
        score += 10.0 if strict else (4.0 if relaxed else 0.0)
        prox = float(strat.proximity_pct)
        if 50.0 <= prox <= 90.0:
            score += 15.0
        elif 0.0 <= prox < 50.0:
            score += 8.0
        elif prox > 90.0:
            score -= 20.0
        if strat.win_rate >= 60.0:
            score += 10.0
        elif strat.win_rate >= 52.0:
            score += 4.0
        risk_pct = (strat.max_dd / max(strat.win_rate, 1.0))
        score += 8.0 if risk_pct < 0.15 else (4.0 if risk_pct < 0.25 else 0.0)
        if self.bull_regime:
            score -= 8.0
        if self.macro_atr_1h > 0 and self.macro_adx_1h >= 30.0:
            score += 7.0
        elif self.macro_adx_1h >= 22.0:
            score += 3.0
        if self.rolling_vwap_24h > 0:
            vwap_dist = abs(price / self.rolling_vwap_24h - 1.0) * 100.0
            if vwap_dist >= 1.0:
                score += 5.0
        # Apply Fear & Greed conviction multiplier (short-biased book)
        direction = "short" if not getattr(strat, "reserved_for", "") == "LONG_ONLY" else "long"
        score *= self._fng_multiplier(self.fng_value or 50, direction)
        # Short-priority boost: every filter reading against longs adds points.
        if direction == "short":
            score += float(self.short_priority_boost().get("points", 0.0))
        # Vote alignment nudge: aligned trade scores higher, opposed lower.
        score += self.vote_conviction_pts(direction)
        return max(0.0, min(100.0, score))

    def _fng_multiplier(self, value: int, direction: str) -> float:
        """Compute F&G conviction/size multiplier.

        Short-biased book logic:
        - Extreme Greed (80-100): Market top = amplify SHORTS, throttle longs
        - Greed (60-79): Market frothy = amplify SHORTS, throttle longs  
        - Neutral (41-59): No clear direction = 1.0 both ways
        - Fear (20-40): Panic selling = amplify SHORTS, throttle longs
        - Extreme Fear (0-20): Maximum panic = amplify SHORTS, throttle longs

        Both extremes favor shorts for a short-biased book. Only the neutral
        middle (41-59) is directionless.
        """
        import os as _os
        if not _os.getenv("FNG_ENABLED", "false").lower() == "true":
            return 1.0
        if value is None:
            return 1.0
        fng_max_mult = float(_os.getenv("FNG_MAX_MULT", "1.25"))
        fng_min_mult = float(_os.getenv("FNG_MIN_MULT", "0.75"))
        if value >= 60:
            # Greed range: market top = short opportunity
            strength = (value - 60) / 40.0  # 0 to 1
            mult = 1.0 + strength * (fng_max_mult - 1.0)
            return mult if direction == "short" else fng_min_mult + (1.0 - fng_min_mult) * (1.0 - strength)
        elif value <= 40:
            # Fear range: panic selling = short opportunity
            strength = (40 - value) / 40.0  # 0 to 1
            mult = 1.0 + strength * (fng_max_mult - 1.0)
            return mult if direction == "short" else fng_min_mult + (1.0 - fng_min_mult) * (1.0 - strength)
        return 1.0

    def update_fng(self, value: int, classification: str, ts: float = None) -> None:
        """Update Fear & Greed state for the current bar."""
        self.fng_value = value
        self.fng_classification = classification
        self.fng_date = ts

    def update_liquidation_flow(self, long_usd: float, short_usd: float,
                                ts: float = None, source: str = "") -> None:
        """Update the 24h liquidation split and derived risk ratios.

        ``long_usd``/``short_usd`` are the latest rolling 24h totals. The
        hourly history is used only to normalize the current total against its
        own recent baseline, so a quiet market and a volatile one are judged
        on the same scale.
        """
        long_usd = max(0.0, float(long_usd or 0.0))
        short_usd = max(0.0, float(short_usd or 0.0))
        now = float(ts if ts is not None else time.time())
        self.liq_long_24h = long_usd
        self.liq_short_24h = short_usd
        self.liq_total_24h = long_usd + short_usd
        if self.liq_total_24h > 0:
            self.liq_long_dominance = long_usd / self.liq_total_24h
            self.liq_short_dominance = short_usd / self.liq_total_24h
        else:
            self.liq_long_dominance = 0.5
            self.liq_short_dominance = 0.5
        # Keep one sample per UTC hour. The live refresh runs every few
        # seconds and the offline replay every minute; appending each call
        # would make the "baseline" track the current value and force every
        # spike ratio to 1.0.
        hour_key = int(now // 3600 * 3600)
        if self.liq_history and int(self.liq_history[-1][0] // 3600 * 3600) == hour_key:
            self.liq_history[-1] = (hour_key, long_usd, short_usd)
        else:
            self.liq_history.append((hour_key, long_usd, short_usd))
        # Normalize each side against its own trailing mean. The live feed
        # supplies rolling 6h totals; keep a 7-day baseline so one busy hour
        # cannot become the baseline for the next spike.
        samples = list(self.liq_history)
        if len(samples) >= 48:
            long_mean = sum(s[1] for s in samples) / len(samples)
            short_mean = sum(s[2] for s in samples) / len(samples)
            self.liq_long_spike = long_usd / long_mean if long_mean > 0 else 1.0
            self.liq_short_spike = short_usd / short_mean if short_mean > 0 else 1.0
        else:
            self.liq_long_spike = 1.0
            self.liq_short_spike = 1.0
        self.liq_last_update = now
        self.liq_source = str(source or self.liq_source)

    def liquidation_flow_side(self) -> str:
        """Return the side the liquidation flow favors.

        When long liquidations outweigh short liquidations, longs are being
        force-sold, so the flow favors shorts (and vice-versa). Below the
        favor threshold the flow is balanced and returns an empty string.
        """
        if not LIQ_ENABLED or self.liq_total_24h <= 0:
            return ""
        if getattr(self, "liq_last_update", 0.0) <= 0.0:
            return ""
        if self.liq_long_dominance >= LIQ_FAVOR_LONG_SHARE:
            return "short"
        if (1.0 - self.liq_long_dominance) >= LIQ_FAVOR_LONG_SHARE:
            return "long"
        return ""

    def liquidation_short_probe_only(self) -> bool:
        """True when the book is in PRIORITY LONG, so shorts get 1x probe size.

        The directional regime aggregates every filter; when it resolves to
        "long", shorts may still enter but only as a 1x probe.
        """
        return self.directional_regime().get("state") == "long"

    def vote_alignment(self, direction: str) -> str:
        """Return 'aligned' | 'opposed' | 'neutral' for a trade direction vs the vote.

        Uses the raw instant vote (no hysteresis) so sizing reacts immediately.
        """
        if not DIRECTIONAL_REGIME_ENABLED:
            return "neutral"
        regime = self.directional_regime()
        state = regime.get("raw_state") or regime.get("state")
        if state == direction:
            return "aligned"
        if state in ("long", "short") and state != direction:
            return "opposed"
        return "neutral"

    def vote_scale(self, direction: str) -> float:
        """Legacy hook retained for compatibility.

        Vote leverage is applied explicitly through
        :meth:`vote_boosted_leverage`; it never multiplies notional budget.
        """
        return 1.0

    def vote_conviction_pts(self, direction: str) -> float:
        """Conviction score delta from the vote."""
        a = self.vote_alignment(direction)
        if a == "aligned":
            return VOTE_CONVICTION_ALIGNED
        if a == "opposed":
            return VOTE_CONVICTION_OPPOSED
        return 0.0

    def liquidation_entry_guard(self, direction: str) -> Dict[str, Any]:
        """Return whether liquidation flow permits a new entry.

        Two rules, both only active when LIQ_ENABLED:

        1. long > short: the forced-selling flush favors shorts, so shorts
           are allowed past the liquidation gate (every other filter applies)
           and longs are held out of the flush.
        2. long < short: longs are the priority side; shorts are allowed only
           as a 1x probe (see liquidation_short_probe_only), never hard-blocked.
        3. A genuine long-liquidation cascade still blocks new longs.
        """
        if not LIQ_ENABLED or self.liq_total_24h <= 0:
            return {"ok": True, "reason": "disabled/no data"}
        # A zero total at the start of a window means the guard is not ready
        # yet; do not silently pass a real cascade just because the feed is
        # warming up.
        if getattr(self, "liq_last_update", 0.0) <= 0.0:
            return {"ok": True, "reason": "no sample yet"}

        favored = self.liquidation_flow_side()
        long_pct = self.liq_long_dominance * 100.0
        short_pct = (1.0 - self.liq_long_dominance) * 100.0

        if direction == "long":
            # Longs are the priority side when short liquidations dominate;
            # they are only blocked by a real long-liquidation cascade.
            if (LIQ_BLOCK_LONGS_ON_CASCADE
                    and self.liq_long_dominance >= LIQ_LONG_DOMINANCE
                    and self.liq_long_spike >= LIQ_LONG_SPIKE):
                return {
                    "ok": False,
                    "reason": (f"long-liquidation cascade "
                               f"({long_pct:.0f}% long, "
                               f"{self.liq_long_spike:.1f}x baseline)"),
                }
            if LIQ_FAVOR_ALIGNED_SIDE and favored == "short":
                return {
                    "ok": False,
                    "reason": (f"long-flush favors shorts "
                               f"({long_pct:.0f}% long liquidations)"),
                }
            return {"ok": True, "reason": "long flow clear"}

        if direction == "short":
            # Aligned side (longs being flushed): shorts allowed. The other
            # side (short squeeze) is never hard-blocked; it enters as a 1x
            # probe via liquidation_short_probe_only().
            if LIQ_FAVOR_ALIGNED_SIDE and favored == "short":
                return {
                    "ok": True,
                    "reason": (f"long-flush favors shorts "
                               f"({long_pct:.0f}% long liquidations)"),
                }
            return {"ok": True, "reason": "short flow clear"}
        return {"ok": True, "reason": "unknown direction"}

    def update_order_book_depth(self, bids: Iterable, asks: Iterable,
                                mid: float = 0.0) -> None:
        """Aggregate whole-number order-book levels inside the depth band.

        ``bids``/``asks`` are ``(price, size)`` pairs in base units. Gate's
        ``interval=1`` endpoint already groups them by integer price, so this
        method also re-groups defensively for any provider.
        """
        def grouped(rows: Iterable) -> Dict[int, float]:
            out: Dict[int, float] = {}
            for row in rows or []:
                try:
                    price = float(row[0])
                    size = float(row[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if price <= 0 or size <= 0:
                    continue
                level = int(round(price))
                out[level] = out.get(level, 0.0) + size
            return out

        bid_levels = grouped(bids)
        ask_levels = grouped(asks)
        if mid <= 0 and bid_levels and ask_levels:
            mid = (max(bid_levels) + min(ask_levels)) / 2.0
        mid = float(mid or 0.0)
        self.depth_mid = mid
        if mid <= 0:
            self.depth_bid_usd = self.depth_ask_usd = 0.0
            self.depth_bid_levels = self.depth_ask_levels = 0
            self.depth_bid_wall = self.depth_ask_wall = 0.0
            self.depth_imbalance = 0.0
            self.depth_thin_side = ""
            self.depth_last_update = time.time()
            return
        low = mid * (1.0 - DEPTH_BAND_PCT)
        high = mid * (1.0 + DEPTH_BAND_PCT)
        bid_rows = {p: s for p, s in bid_levels.items() if low <= p <= mid}
        ask_rows = {p: s for p, s in ask_levels.items() if mid <= p <= high}
        self.depth_bid_usd = sum(p * s for p, s in bid_rows.items())
        self.depth_ask_usd = sum(p * s for p, s in ask_rows.items())
        self.depth_bid_levels = len(bid_rows)
        self.depth_ask_levels = len(ask_rows)
        self.depth_bid_wall = max((p * s for p, s in bid_rows.items()), default=0.0)
        self.depth_ask_wall = max((p * s for p, s in ask_rows.items()), default=0.0)
        self.depth_bid_levels_map = dict(bid_rows)
        self.depth_ask_levels_map = dict(ask_rows)
        self.depth_bid_ladder = [
            [int(price), float(size)]
            for price, size in sorted(bid_rows.items(), reverse=True)[:DEPTH_LADDER_ROWS]
        ]
        self.depth_ask_ladder = [
            [int(price), float(size)]
            for price, size in sorted(ask_rows.items())[:DEPTH_LADDER_ROWS]
        ]
        def vacuum_count(rows: Dict[int, float], start: int, step: int,
                         limit: int) -> int:
            """Consecutive hollow integer levels from the touch inward."""
            count = 0
            level = start + step
            for _ in range(limit):
                # The scan must be able to reach the configured block depth;
                # a 2% band on a $57 book would stop before a third $1 level.
                band = max(DEPTH_VACUUM_BAND_PCT,
                           (limit + 1) / max(mid, 1e-9))
                if abs(level - mid) / mid > band:
                    break
                if rows.get(level, 0.0) < DEPTH_VACUUM_MIN_SIZE:
                    count += 1
                    level += step
                else:
                    break
            return count

        self.depth_bid_vacuum_levels = vacuum_count(
            bid_rows, int(round(mid)), -1, DEPTH_VACUUM_BLOCK_LEVELS)
        self.depth_ask_vacuum_levels = vacuum_count(
            ask_rows, int(round(mid)), 1, DEPTH_VACUUM_BLOCK_LEVELS)
        vacuum = []
        if self.depth_bid_vacuum_levels >= DEPTH_VACUUM_SCALE_LEVELS:
            vacuum.append("bids")
        if self.depth_ask_vacuum_levels >= DEPTH_VACUUM_SCALE_LEVELS:
            vacuum.append("asks")
        self.depth_vacuum_side = ",".join(vacuum)
        total = self.depth_bid_usd + self.depth_ask_usd
        self.depth_imbalance = ((self.depth_bid_usd - self.depth_ask_usd) / total
                                if total > 0 else 0.0)
        thin = []
        if self.depth_bid_levels < DEPTH_MIN_LEVELS:
            thin.append("bids")
        if self.depth_ask_levels < DEPTH_MIN_LEVELS:
            thin.append("asks")
        if self.depth_bid_usd > 0 and self.depth_ask_usd > 0:
            ratio = self.depth_bid_usd / self.depth_ask_usd
            if ratio <= DEPTH_THIN_RATIO:
                thin.append("bids")
            elif ratio >= 1.0 / DEPTH_THIN_RATIO:
                thin.append("asks")
        self.depth_thin_side = ",".join(sorted(set(thin)))
        self.depth_last_update = time.time()
        if DEPTH_BOOK_PROFILE_ENABLED:
            self.depth_book_profile()

    def depth_entry_guard(self, direction: str) -> Dict[str, Any]:
        """Return whether the visible book supports a new entry.

        A long needs buyers below the mid. If the bid side is thin or an ask
        wall dominates, the entry is blocked. A short needs sellers above the
        mid; a thin ask side or a bid wall blocks it. Missing depth data passes
        (fail-open) so a temporary feed outage cannot stop the book.
        """
        if not DEPTH_GUARD_ENABLED or self.depth_last_update <= 0:
            return {"ok": True, "reason": "disabled/no data"}
        if self.depth_bid_usd <= 0 or self.depth_ask_usd <= 0:
            return {"ok": True, "reason": "incomplete book"}
        if direction == "long":
            if (DEPTH_VACUUM_ENABLED
                    and self.depth_bid_vacuum_levels >= DEPTH_VACUUM_BLOCK_LEVELS):
                return {
                    "ok": False,
                    "reason": (f"bid liquidity vacuum "
                               f"({self.depth_bid_vacuum_levels} hollow levels)"),
                }
            if "bids" in self.depth_thin_side:
                return {"ok": False, "reason": "thin bid depth (buyers absent)"}
            if (self.depth_ask_wall > 0 and self.depth_bid_wall > 0
                    and self.depth_ask_wall / self.depth_bid_wall >= DEPTH_WALL_RATIO):
                return {"ok": False, "reason": "ask wall overhead"}
            return {"ok": True, "reason": "bid depth supports long"}
        if direction == "short":
            if (DEPTH_VACUUM_ENABLED
                    and self.depth_ask_vacuum_levels >= DEPTH_VACUUM_BLOCK_LEVELS):
                return {
                    "ok": False,
                    "reason": (f"ask liquidity vacuum "
                               f"({self.depth_ask_vacuum_levels} hollow levels)"),
                }
            if "asks" in self.depth_thin_side:
                return {"ok": False, "reason": "thin ask depth (sellers absent)"}
            if (self.depth_bid_wall > 0 and self.depth_ask_wall > 0
                    and self.depth_bid_wall / self.depth_ask_wall >= DEPTH_WALL_RATIO):
                return {"ok": False, "reason": "bid wall below"}
            return {"ok": True, "reason": "ask depth supports short"}
        return {"ok": True, "reason": "unknown direction"}

    def depth_tp_room(self, direction: str, entry: float, tp_price: float,
                      notional: float = 0.0) -> Dict[str, Any]:
        """Measure the visible liquidity range between entry and the TP.

        For a short, the relevant book is the bids below entry (the buyers a
        short must sell into). For a long it is the asks above entry. The
        nearest level whose notional is at least ``DEPTH_TP_WALL_MIN_USD`` is
        treated as the first wall; ``clear_pct`` is its distance from entry
        divided by the TP distance. When the book has no qualifying wall the
        full TP distance is clear.
        """
        if (not DEPTH_GUARD_ENABLED or not DEPTH_TP_ROOM_ENABLED
                or self.depth_last_update <= 0):
            return {"ok": True, "reason": "disabled/no data", "clear_pct": 1.0,
                    "scale": 1.0, "wall_price": 0.0, "wall_usd": 0.0,
                    "tp_distance": 0.0, "clear_distance": 0.0}
        entry = float(entry or 0.0)
        tp_price = float(tp_price or 0.0)
        if entry <= 0 or tp_price <= 0:
            return {"ok": True, "reason": "no tp geometry", "clear_pct": 1.0,
                    "scale": 1.0, "wall_price": 0.0, "wall_usd": 0.0,
                    "tp_distance": 0.0, "clear_distance": 0.0}
        tp_distance = abs(tp_price - entry)
        if tp_distance <= 0:
            return {"ok": True, "reason": "no tp distance", "clear_pct": 1.0,
                    "scale": 1.0, "wall_price": 0.0, "wall_usd": 0.0,
                    "tp_distance": 0.0, "clear_distance": 0.0}
        if direction == "short":
            levels = self.depth_bid_levels_map
            candidates = [(p, s * p) for p, s in levels.items()
                          if 0 < p < entry and p >= tp_price]
        else:
            levels = self.depth_ask_levels_map
            candidates = [(p, s * p) for p, s in levels.items()
                          if p > entry and p <= tp_price]
        wall_price = 0.0
        wall_usd = 0.0
        for price, usd in sorted(candidates,
                                 key=lambda item: abs(item[0] - entry)):
            if usd >= DEPTH_TP_WALL_MIN_USD:
                wall_price = price
                wall_usd = usd
                break
        clear_distance = (abs(wall_price - entry) if wall_price > 0
                          else tp_distance)
        clear_pct = min(1.0, clear_distance / tp_distance)
        if clear_pct < DEPTH_TP_MIN_CLEAR_PCT:
            return {
                "ok": False,
                "reason": (f"TP room {clear_pct*100:.0f}% < "
                           f"{DEPTH_TP_MIN_CLEAR_PCT*100:.0f}% "
                           f"(wall ${wall_usd/1e6:.1f}M at ${wall_price:.2f})"),
                "clear_pct": clear_pct, "scale": 0.0,
                "wall_price": wall_price, "wall_usd": wall_usd,
                "tp_distance": tp_distance, "clear_distance": clear_distance,
            }
        if clear_pct >= DEPTH_TP_FULL_CLEAR_PCT:
            scale = 1.0
        else:
            span = max(DEPTH_TP_FULL_CLEAR_PCT - DEPTH_TP_MIN_CLEAR_PCT, 1e-9)
            fraction = (clear_pct - DEPTH_TP_MIN_CLEAR_PCT) / span
            scale = DEPTH_TP_MIN_SCALE + fraction * (1.0 - DEPTH_TP_MIN_SCALE)
        scale = max(DEPTH_TP_MIN_SCALE, min(1.0, scale))
        return {
            "ok": True,
            "reason": (f"TP room {clear_pct*100:.0f}%"
                       + (f" (wall ${wall_usd/1e6:.1f}M at ${wall_price:.2f})"
                          if wall_price > 0 else " (clear)")),
            "clear_pct": clear_pct, "scale": scale,
            "wall_price": wall_price, "wall_usd": wall_usd,
            "tp_distance": tp_distance, "clear_distance": clear_distance,
        }

    def depth_vacuum_scale(self, direction: str) -> float:
        """Scale size when the touch has a shallow liquidity vacuum.

        A full block is handled by ``depth_entry_guard``. This method only
        returns the partial multiplier for 2+ hollow levels so a mildly thin
        book trims risk instead of rejecting the trade outright.
        """
        if not DEPTH_VACUUM_ENABLED or not DEPTH_GUARD_ENABLED:
            return 1.0
        levels = (self.depth_bid_vacuum_levels if direction == "long"
                  else self.depth_ask_vacuum_levels)
        if levels >= DEPTH_VACUUM_BLOCK_LEVELS:
            return 0.0
        if levels >= DEPTH_VACUUM_SCALE_LEVELS:
            return max(0.0, min(1.0, DEPTH_VACUUM_SCALE))
        return 1.0

    def depth_bias_scale(self, direction: str) -> float:
        """Scale size when book imbalance opposes the trade direction.

        A strong book imbalance against the entry direction means the wall
        of liquidity must be absorbed first. Scale size down to avoid
        catching a falling knife, but never block — TP room and entry guard
        handle hard blocks.
        """
        if not DEPTH_BOOK_PROFILE_ENABLED or not DEPTH_GUARD_ENABLED:
            return 1.0
        bias_side = self.depth_bias_side
        bias_strength = self.depth_bias_strength
        if bias_strength <= DEPTH_IMBALANCE_BIAS_THRESHOLD:
            return 1.0
        # Opposing bias: book strongly favors the opposite direction
        if direction == "long" and bias_side == "short":
            return max(DEPTH_TP_MIN_SCALE, 1.0 - bias_strength)
        if direction == "short" and bias_side == "long":
            return max(DEPTH_TP_MIN_SCALE, 1.0 - bias_strength)
        return 1.0

    def depth_btc_scale(self, direction: str) -> float:
        """Scale size when BTC book imbalance opposes the trade direction.

        BTC leads SOL; strong BTC bid/ask imbalance predicts directional
        momentum. Scale size down when BTC book opposes the entry direction,
        never block — the engine's own risk gates handle hard blocks.
        """
        if not DEPTH_BTC_ENABLED or not DEPTH_GUARD_ENABLED:
            return 1.0
        bias_side = self.depth_btc_bias_side
        bias_strength = self.depth_btc_imbalance_pct / 100.0
        if bias_strength <= DEPTH_BTC_IMBALANCE_THRESHOLD:
            return 1.0
        # Opposing BTC bias: BTC book strongly favors the opposite direction
        if direction == "long" and bias_side == "short":
            return max(DEPTH_TP_MIN_SCALE, 1.0 - bias_strength * DEPTH_BTC_IMPACT_MAX)
        if direction == "short" and bias_side == "long":
            return max(DEPTH_TP_MIN_SCALE, 1.0 - bias_strength * DEPTH_BTC_IMPACT_MAX)
        return 1.0

    def depth_book_profile(self) -> Dict[str, Any]:
        """Summarize the visible book as conviction color: imbalance bias,
        wall distance, momentum, and breakout timing.

        All fields are best-effort and never block an entry by themselves;
        they are extra conviction color shown on the dashboard.
        """
        if not DEPTH_BOOK_PROFILE_ENABLED or self.depth_last_update <= 0:
            return {
                "ok": False, "reason": "disabled/no data",
                "bias_side": "", "bias_strength": 0.0, "imbalance": 0.0,
                "wall_distance_pct": 0.0, "wall_side": "", "wall_usd": 0.0,
                "book_momentum": 0.0, "breakout_side": "", "breakout": False,
            }
        bid_usd = self.depth_bid_usd
        ask_usd = self.depth_ask_usd
        total = bid_usd + ask_usd
        imbalance = (bid_usd - ask_usd) / total if total > 0 else 0.0
        # Imbalance bias: strong one-sided depth leans conviction that way.
        bias_side = ""
        bias_strength = 0.0
        if imbalance >= DEPTH_IMBALANCE_BIAS_THRESHOLD:
            bias_side = "long"
            bias_strength = min(1.0, imbalance)
        elif imbalance <= -DEPTH_IMBALANCE_BIAS_THRESHOLD:
            bias_side = "short"
            bias_strength = min(1.0, abs(imbalance))
        # Wall distance: nearest large wall vs price in pct of mid.
        mid = float(self.depth_mid or 0.0)
        wall_side = ""
        wall_distance_pct = 0.0
        wall_usd = 0.0
        if mid > 0:
            side_levels = self.depth_bid_levels_map if bias_side == "long" else self.depth_ask_levels_map
            best = None
            for price, size in side_levels.items():
                usd = price * size
                if usd < DEPTH_TP_WALL_MIN_USD:
                    continue
                dist = abs(price - mid) / mid
                if best is None or dist < best[0]:
                    best = (dist, price, usd)
            if best is not None:
                wall_distance_pct, wall_price, wall_usd = best
                wall_side = "bid" if wall_price < mid else "ask"
        # Momentum: percent change of bid/ask notional since last refresh.
        now = time.time()
        book_momentum = 0.0
        if self.depth_prev_update > 0 and now - self.depth_prev_update > 0:
            bid_delta = (bid_usd - self.depth_prev_bid_usd) / max(self.depth_prev_bid_usd, 1e-9)
            ask_delta = (ask_usd - self.depth_prev_ask_usd) / max(self.depth_prev_ask_usd, 1e-9)
            # Book momentum: net of the two sides, clamped.
            book_momentum = max(-1.0, min(1.0, (bid_delta - ask_delta) / 2.0))
        self.depth_prev_bid_usd = bid_usd
        self.depth_prev_ask_usd = ask_usd
        self.depth_prev_update = now
        # Breakout timing: a large wall thinning toward its distance threshold
        # while momentum pushes toward it means the wall may be absorbed soon.
        breakout_side = ""
        breakout = False
        if wall_side and wall_distance_pct <= DEPTH_WALL_DISTANCE_PCT:
            if bias_side == "long" and wall_side == "bid" and book_momentum > DEPTH_MOMENTUM_THRESHOLD_PCT:
                breakout_side = "long"
                breakout = True
            elif bias_side == "short" and wall_side == "ask" and book_momentum < -DEPTH_MOMENTUM_THRESHOLD_PCT:
                breakout_side = "short"
                breakout = True
        self.depth_bias_side = bias_side
        self.depth_bias_strength = bias_strength
        self.depth_wall_distance_pct = wall_distance_pct
        self.depth_book_momentum = book_momentum
        self.depth_breakout_side = breakout_side
        self.depth_breakout_armed = breakout
        self.depth_breakout_time = now if breakout else self.depth_breakout_time
        return {
            "ok": True,
            "bias_side": bias_side,
            "bias_strength": round(bias_strength, 3),
            "imbalance": round(imbalance, 3),
            "wall_distance_pct": round(wall_distance_pct, 3),
            "wall_side": wall_side,
            "wall_usd": round(wall_usd, 2),
            "book_momentum": round(book_momentum, 3),
            "breakout_side": breakout_side,
            "breakout": bool(breakout),
            "updated": now,
        }

    def fng_entry_allowed(self, direction: str) -> bool:
        """Fear & Greed entry filter.

        Short-biased book: both extremes favor SHORTS.
        - Extreme Greed (>=70): market top = allow shorts, block longs
        - Extreme Fear (<=30): panic selling = allow shorts, block longs
        - Neutral (31-69): allow both directions
        """
        import os as _os
        if not _os.getenv("FNG_ENABLED", "false").lower() == "true":
            return True
        value = self.fng_value
        if value is None:
            return True
        if direction == "short":
            return True  # Shorts allowed in all FNG conditions for short-biased book
        if direction == "long" and (value <= 30 or value >= 70):
            # Extreme fear or greed: no long entries
            return False
        return True

    def short_vwap_filter_ok(self, price: float) -> bool:
        """Require shorts to be sufficiently below the 24H VWAP."""
        if SHORT_MIN_VWAP_DIST_PCT <= 0 or self.rolling_vwap_24h <= 0:
            return True
        return float(price) <= self.rolling_vwap_24h * (1.0 - SHORT_MIN_VWAP_DIST_PCT / 100.0)

    def short_quality_filter_ok(self) -> bool:
        """ADX band and optional market-state gate for short entries."""
        return self.short_adx_filter_ok() and self.short_state_filter_ok()

    def long_vwap_filter_ok(self, price: float) -> bool:
        """Require longs to be sufficiently above the 24H VWAP."""
        if LONG_MIN_VWAP_DIST_PCT <= 0 or self.rolling_vwap_24h <= 0:
            return True
        return float(price) >= self.rolling_vwap_24h * (1.0 + LONG_MIN_VWAP_DIST_PCT / 100.0)

    def long_adx_filter_ok(self) -> bool:
        return LONG_ADX_MIN <= float(self.macro_adx_1h) <= LONG_ADX_MAX

    def long_state_filter_ok(self) -> bool:
        return not LONG_ALLOWED_STATES or int(self.market_state) in LONG_ALLOWED_STATES

    def long_volume_profile_ok(self, price: float) -> bool:
        """True when the completed 1H profile supports bullish continuation."""
        poc = float(getattr(self, "volume_profile_poc_1h", 0.0) or 0.0)
        vah = float(getattr(self, "volume_profile_vah_1h", 0.0) or 0.0)
        poc_prev = float(getattr(self, "volume_profile_poc_prev_1h", 0.0) or 0.0)
        if poc <= 0 or vah <= 0:
            return False
        inside_value = float(price) >= poc or float(price) >= vah
        poc_not_falling = poc_prev <= 0 or poc >= poc_prev * 0.9995
        return bool(inside_value and poc_not_falling)

    def long_entry_decision(self, price: float) -> Dict[str, Any]:
        """Single shared long-entry decision for live and offline.

        Modes:
        - ``allow``: the normal VWAP/ADX/state gate passed.
        - ``volume_probe``: ADX alone blocked, but the 1H volume profile
          confirms bullish continuation; cautious 1x-only entry.
        - ``block``: VWAP, state, or no corroborating profile; no entry.
        """
        vwap_ok = self.long_vwap_filter_ok(price)
        adx_ok = self.long_adx_filter_ok()
        state_ok = self.long_state_filter_ok()
        if not vwap_ok:
            return {"mode": "block", "reason": "price/VWAP gate", "volume_profile": False}
        if not state_ok:
            return {"mode": "block", "reason": "market state", "volume_profile": False}
        # 4H bias gate: long only when the 4H trend is bullish
        # (EMA20<=EMA50, slope<=0.02). Slow-moving, so it does not flip
        # tick-to-tick; used as the DIRECTION filter, lower-TF signals time it.
        if ENTRY_4H_BIAS_ENABLED and not bool(getattr(self, "h4_valid", True)):
            return {"mode": "block", "reason": "4H bias not bullish",
                    "volume_profile": False}
        # ADX no longer hard-blocks; it is a weighted voter in
        # ``directional_regime``. VWAP and market-state remain the only
        # structural gates, so a high-ADX bear phase can still short.
        if adx_ok:
            return {"mode": "allow", "reason": "ADX", "volume_profile": False}
        profile_ok = bool(LONG_VOLUME_PROFILE_OVERRIDE
                          and self.long_volume_profile_ok(price))
        return {
            "mode": "volume_probe" if profile_ok else "allow",
            "reason": (f"ADX {self.macro_adx_1h:.1f} off-band; vote decides"),
            "volume_profile": profile_ok,
        }

    def long_entry_filter_ok(self, price: float) -> bool:
        return self.long_entry_decision(price)["mode"] != "block"



    def short_adx_filter_ok(self) -> bool:
        return SHORT_ADX_MIN <= float(self.macro_adx_1h) <= SHORT_ADX_MAX

    def short_state_filter_ok(self) -> bool:
        return not SHORT_ALLOWED_STATES or int(self.market_state) in SHORT_ALLOWED_STATES

    def short_volume_profile_ok(self, price: float) -> bool:
        """True when the completed 1H profile supports bearish continuation."""
        poc = float(getattr(self, "volume_profile_poc_1h", 0.0) or 0.0)
        vah = float(getattr(self, "volume_profile_vah_1h", 0.0) or 0.0)
        poc_prev = float(getattr(self, "volume_profile_poc_prev_1h", 0.0) or 0.0)
        if poc <= 0 or vah <= 0:
            return False
        # Cautious continuation, not a chase: price must still sit inside the
        # lower part of the current 1H value area, and POC must not be rising.
        inside_value = float(price) <= poc or float(price) <= vah
        poc_not_rising = poc_prev <= 0 or poc <= poc_prev * 1.0005
        return bool(inside_value and poc_not_rising)

    def short_entry_decision(self, price: float) -> Dict[str, Any]:
        """Single shared short-entry decision for live and offline.

        Modes:
        - ``allow``: the normal VWAP/ADX/state gate passed.
        - ``volume_probe``: ADX alone blocked, but the 1H volume profile
          confirms bearish continuation; this is a cautious 1x-only entry.
        - ``block``: VWAP, state, or no corroborating profile; no entry.
        """
        vwap_ok = self.short_vwap_filter_ok(price)
        adx_ok = self.short_adx_filter_ok()
        state_ok = self.short_state_filter_ok()
        if not vwap_ok:
            return {"mode": "block", "reason": "price/VWAP gate", "volume_profile": False}
        if not state_ok:
            return {"mode": "block", "reason": "market state", "volume_profile": False}
        # 4H bias gate: short only when the 4H trend is bearish
        # (EMA20<=EMA50, slope<=0.02). Slow-moving, so it does not flip
        # tick-to-tick; used as the DIRECTION filter, lower-TF signals time it.
        if ENTRY_4H_BIAS_ENABLED and not bool(getattr(self, "h4_valid", True)):
            return {"mode": "block", "reason": "4H bias not bearish",
                    "volume_profile": False}
        # ADX no longer hard-blocks; it is a weighted voter in
        # ``directional_regime``. VWAP and market-state remain the only
        # structural gates, so a high-ADX bear phase can still short.
        if adx_ok:
            return {"mode": "allow", "reason": "ADX", "volume_profile": False}
        profile_ok = bool(SHORT_VOLUME_PROFILE_OVERRIDE
                          and self.short_volume_profile_ok(price))
        return {
            "mode": "volume_probe" if profile_ok else "allow",
            "reason": (f"ADX {self.macro_adx_1h:.1f} off-band; vote decides"),
            "volume_profile": profile_ok,
        }

    def short_entry_filter_ok(self, price: float) -> bool:
        return self.short_entry_decision(price)["mode"] != "block"

    @staticmethod
    def _display_cells(text: str) -> int:
        """Return the terminal cell width of printable text, ignoring ANSI."""
        plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", str(text))
        try:
            from wcwidth import wcswidth
            return max(0, wcswidth(plain))
        except ImportError:
            return len(plain)

    def _rsi_recovery_long_ok(self, rsi: float, *, bullish_bar: bool,
                              close_above_ema60: bool, adx_ok: bool,
                              session_ok: bool, safeguard: bool) -> bool:
        """Rule 1: extreme oversold, then a relaxed-bull 1x probe in 20-30.

        The full structural bull regime is not required yet. The probe only
        needs an upward 1m turn, a relaxed ADX/session filter, and the shared
        long safeguard. Once RSI clears 30 and the full bull filter confirms,
        ``_scale_long_recovery`` may add the second tranche up to 2x.
        """
        rsi = float(rsi)
        if not bool(getattr(self, "_rsi_extreme_seen", False)):
            return False
        if not (20.0 < rsi <= 30.0):
            return False
        return bool(
            bullish_bar
            and close_above_ema60
            and adx_ok
            and session_ok
            and safeguard
        )

    def update_rsi_short_policy(self, rsi: float, short_entry_ok: bool,
                                funnel_strict: bool, funnel_relaxed: bool,
                                *, latch: bool = True) -> str:
        """Apply the shared 1H RSI short-entry policy.

        Returns one of ``normal``, ``probe_down``, ``probe_up``, or ``block``.

        - RSI > 30: no RSI override; the normal macro gate decides.
        - RSI 20-30 after falling from > 30: allow a 1x probe when the short
          entry filter passes and the funnel is at least relaxed (2/4).
        - RSI 20-30 after rising from < 20: allow a 1x probe only when the
          short entry filter passes and the funnel is strict (4/4).
        - RSI <= 20: block new shorts, including consensus fallbacks.

        The transition direction is latched for the whole 20-30 band so a
        bounce that stalls inside the band cannot switch to the easier
        descending rule without first leaving the band. The 5-second macro
        refresh passes ``latch=False`` because the signal pass, which has the
        current funnel score, owns the transition and the trade decision.
        """
        rsi = float(rsi)
        if not np.isfinite(rsi):
            # A warm-up or missing RSI must not be interpreted as the 20-30
            # probe band. Leave the transition latch untouched and fall back
            # to the normal macro gate.
            if latch:
                self.rsi_short_mode = "normal"
                self.rsi_short_reason = "1H RSI unavailable: macro gate decides"
                self.oversold_probe_only = False
            return "normal"
        prev_rsi = getattr(self, "_prev_rsi_1h", None)
        prev_band = getattr(self, "_rsi_band", "normal")
        if rsi <= 20.0:
            band = "extreme"
            self._rsi_extreme_seen = True
            self._rsi_normal_dip_seen = False
        elif rsi > 30.0:
            self._rsi_extreme_seen = False
            band = "normal"
        else:
            band = "probe"

        # Rule 2: remember a normal-RSI dip into 20-30. It is consumed by the
        # first confirmed 1x entry after RSI reclaims 30, and expires rather
        # than staying armed forever.
        if (latch and band == "probe" and prev_band == "normal"
                and not bool(getattr(self, "_rsi_extreme_seen", False))):
            self._rsi_normal_dip_seen = True
            self._rsi_normal_dip_time = time.time()
            self._rsi_reclaim_armed_band = "normal_dip"

        direction = getattr(self, "_rsi_probe_direction", "")
        if band == "probe":
            if prev_band == "normal" or (prev_rsi is not None and prev_rsi > 30.0):
                direction = "down"
            elif prev_band == "extreme" or (prev_rsi is not None and prev_rsi <= 20.0):
                direction = "up"
            elif not direction:
                # No prior sample: use the conservative strict path.
                direction = "up"
        else:
            direction = ""

        if band == "extreme":
            mode = "block"
            reason = f"1H RSI {rsi:.1f} <= 20: new shorts blocked"
        elif band == "probe" and direction == "down":
            allowed = bool(short_entry_ok and (funnel_strict or funnel_relaxed))
            mode = "probe_down" if allowed else "block"
            reason = (f"1H RSI {rsi:.1f} falling into 20-30: "
                      f"{'1x probe' if allowed else 'blocked (short entry/funnel)'}")
        elif band == "probe":
            allowed = bool(short_entry_ok and funnel_strict)
            mode = "probe_up" if allowed else "block"
            reason = (f"1H RSI {rsi:.1f} rising into 20-30: "
                      f"{'1x probe (4/4)' if allowed else 'blocked (needs short entry + 4/4)'}")
        else:
            mode = "normal"
            reason = ""

        self.rsi_1h = rsi
        if latch:
            self._prev_rsi_1h = rsi
            self._rsi_band = band
            self._rsi_probe_direction = direction
            self.rsi_short_mode = mode
            self.rsi_short_reason = reason
            self.oversold_probe_only = mode in ("probe_down", "probe_up")
        return mode

    def _rsi_reclaim_long_ok(self, rsi: float, *, bull_confirm: bool,
                             safeguard: bool, consume: bool = False) -> bool:
        """Rule 2: normal RSI dipped to 20-30, then reclaimed 30.

        This is a single 1x long, never the 2x recovery tranche. The dip memory
        is cleared when RSI touches extreme oversold (rule 1 owns that path) or
        when the configured age expires.
        """
        if not bool(getattr(self, "_rsi_normal_dip_seen", False)):
            return False
        if getattr(self, "_rsi_reclaim_armed_band", "") != "normal_dip":
            return False
        started = float(getattr(self, "_rsi_normal_dip_time", 0.0))
        if LONG_RECOVERY_MAX_AGE_SECS > 0 and started > 0:
            if time.time() - started > LONG_RECOVERY_MAX_AGE_SECS:
                self._rsi_normal_dip_seen = False
                self._rsi_reclaim_armed_band = ""
                return False
        if not (float(rsi) > 30.0 and bull_confirm and safeguard):
            return False
        if consume:
            self._consume_rsi_reclaim_long()
        return True

    def _consume_rsi_reclaim_long(self) -> None:
        self._rsi_normal_dip_seen = False
        self._rsi_normal_dip_time = 0.0
        self._rsi_reclaim_armed_band = ""

    def _long_entry_safeguard(self, df_1m: pd.DataFrame,
                              bullish_1m: bool,
                              close_above_ema60: bool) -> tuple[bool, str]:
        """Confirm an actual upward turn before any long entry.

        Extreme-oversold bounces are prone to false starts. Require the last
        closed 1m bar to be green, above the 60-bar EMA, above its prior close,
        and accompanied by rising 1H RSI or positive 1m momentum. This gate is
        shared by normal bull entries, the extreme-oversold probe, and the
        rule-2 reclaim path so no long can bypass it.
        """
        if not LONG_ENTRY_SAFEGUARD:
            return True, "disabled"
        if not (bullish_1m and close_above_ema60):
            return False, "1m turn not confirmed"
        if len(df_1m) < 4:
            return False, "insufficient 1m history"
        closes = df_1m["close"].astype(float)
        bar_close = float(closes.iloc[-2])
        prev_close = float(closes.iloc[-3])
        if bar_close <= prev_close:
            return False, "closed 1m bar still falling/flat"
        ema20_1m = float(closes.iloc[-82:-2].ewm(span=20, adjust=False).mean().iloc[-1])
        # A sharp oversold turn can still be closing below EMA20; allowing that
        # only when it is a genuine impulse (positive momentum) avoids both
        # knife-catching and locking out the first valid reclaim candle.
        stance_ok = bar_close >= ema20_1m
        rsi_prev_raw = getattr(self, "_prev_rsi_1h", None)
        if rsi_prev_raw is None:
            rsi_prev_raw = self.rsi_1h
        rsi_prev = float(rsi_prev_raw if rsi_prev_raw is not None else 50.0)
        rsi_now = float(self.rsi_1h if self.rsi_1h is not None else 50.0)
        rsi_rising = np.isfinite(rsi_prev) and rsi_now > rsi_prev
        momentum = bar_close - float(closes.iloc[-6:-2].mean())
        if not (rsi_rising or momentum > 0):
            return False, "RSI and 1m momentum both flat/down"
        if not stance_ok and momentum <= 0:
            return False, "closed 1m bar below EMA20 without impulse"
        return True, "confirmed"

    def short_entry_gate_status(self, price: float) -> Dict[str, Any]:
        """Explain the non-signal filters that can block an otherwise valid strike."""
        if self.rolling_vwap_24h > 0 and SHORT_MIN_VWAP_DIST_PCT > 0:
            required = self.rolling_vwap_24h * (1.0 - SHORT_MIN_VWAP_DIST_PCT / 100.0)
            if float(price) > required:
                return {
                    "ok": False,
                    "reason": f"price must be <= ${required:.2f} ({SHORT_MIN_VWAP_DIST_PCT:.1f}% below VWAP)",
                }
        # ADX is a vote, not a hard gate. Its trend-quality reading already
        # enters ``directional_regime`` with its own weight, so it must not
        # veto an otherwise vote-approved short.
        if SHORT_ALLOWED_STATES and int(self.market_state) not in SHORT_ALLOWED_STATES:
            return {"ok": False, "reason": f"market state {self.market_state} not allowed"}
        return {"ok": True, "reason": "PASS"}

    @staticmethod
    def _visible_pad(text: str, width: int) -> str:
        """Pad terminal text by visible length while preserving ANSI colors."""
        import re
        visible = re.sub(r"\x1b\[[0-9;]*m", "", str(text))
        return str(text) + " " * max(0, width - len(visible))

    def conviction_for_signal(self, strat_key: str, price: float,
                              strict: bool = False, relaxed: bool = False) -> str:
        strat = self.strategy_pool[strat_key]
        score = self._conviction_score(strat, price, strict, relaxed)
        if strat.reduced or score < CONVICTION_RISKY_MAX:
            conviction = "RISKY"
        elif score < CONVICTION_BALANCED_MAX:
            conviction = "BALANCED"
        elif score < CONVICTION_NORMAL_MAX:
            conviction = "NORMAL"
        else:
            conviction = "HIGH"
        strat.last_conviction = conviction
        strat.last_conviction_score = score
        return conviction


    def _slot_reserved_opposite(self, slot: PhysicalSlot, direction: str) -> bool:
        """True when a slot's reservation blocks the requested direction.

        A LONG_ONLY slot blocks shorts; a SHORT_ONLY slot blocks longs.
        Unreserved slots block neither direction.
        """
        if direction == "long":
            return self.is_short_slot(slot)
        if direction == "short":
            return self.is_long_slot(slot)
        return bool(slot.reserved_for)

    def select_conviction_slot(self, strat_key: str, price: float,
                               direction: str = "short",
                               strict: bool = False, relaxed: bool = False) -> Optional[PhysicalSlot]:
        """Broker policy: conviction selects the slot class, not the strategy tier.

        HIGH routes to 5x, NORMAL to 4x, BALANCED to 2x, and RISKY to 1x. When
        the preferred class is full, the signal may fall back to any lower
        class permitted by its conviction, never to a higher one. A 20-30 RSI
        band or a volume-profile override is a 1x probe and may only lease a
        physical 1x slot; it must not occupy a 4x/5x slot at probe size.
        """
        # Traffic-owned live entries have already passed the single permission
        # gate. Conviction remains display/sizing context, but it must not turn
        # a low/zero-desirability signal into a second entry veto.
        traffic_eligible = (
            bool(getattr(self, "traffic_gate_owned", False))
            and bool((getattr(self, "_strat_entry_meta", {}).get(strat_key) or {}).get(
                "traffic_eligible", False))
        )
        if traffic_eligible:
            self.conviction_for_signal(strat_key, price, strict, relaxed)
            free = [
                s for s in self.slots.values()
                if not s.occupied and not self._slot_reserved_opposite(s, direction)
            ]
            return (sorted(free, key=lambda s: (-float(s.max_lev), s.slot_no))[0]
                    if free else None)

        # Every dispatch computes conviction so same-tier preemption can work
        # even when slot routing remains on the legacy layout.
        if not CONVICTION_ROUTING:
            self.conviction_for_signal(strat_key, price, strict, relaxed)
            strat = self.strategy_pool[strat_key]
            # Legacy layout: keep the strategy tier, with lower-tier spillover.
            for tier in [t for t in (1, 2, 3, 4, 5) if t >= strat.tier]:
                free = [s for s in self.slots.values()
                        if not s.occupied and not self._slot_reserved_opposite(s, direction)
                        and s.tier == tier]
                if free:
                    return free[0]
            return None
        conviction = self.conviction_for_signal(strat_key, price, strict, relaxed)
        probe_mode = (
            bool(getattr(self, "oversold_probe_only", False))
            or bool(getattr(self, "volume_probe_active", False))
            or str(getattr(self, "rsi_short_mode", "")) in ("probe_down", "probe_up")
        )
        if probe_mode:
            one_x_slots = [
                s for s in self.slots.values()
                if not self._slot_reserved_opposite(s, direction)
                and float(s.max_lev) <= 1.0
            ]
            one_x = [s for s in one_x_slots if not s.occupied]
            if one_x:
                return sorted(one_x, key=lambda s: s.slot_no)[0]
            # Legacy layouts have a physical 1x slot: if it is occupied the
            # probe must wait, never borrow a higher-leverage slot.
            if one_x_slots:
                return None
            # Governor layout: every slot carries a 5x *ceiling* and the
            # entry itself is sized at 1x via ``min(PROBE_LEVERAGE_MULT,
            # slot.max_lev)``. Requiring a physical 1x slot here left probe
            # signals unable to lease any slot at all.
            free = [
                s for s in self.slots.values()
                if not s.occupied and not self._slot_reserved_opposite(s, direction)
            ]
            return sorted(free, key=lambda s: s.slot_no)[0] if free else None
        rank = CONVICTION_RANK[conviction]
        allowed = [
            s for s in self.slots.values()
            if not s.occupied and not self._slot_reserved_opposite(s, direction)
            and CONVICTION_RANK.get(s.conviction, 0) <= rank
        ]
        return sorted(allowed, key=lambda s: (-float(s.max_lev), s.slot_no))[0] if allowed else None

    def _effective_slot_leverage(self, slot: PhysicalSlot, is_strict: bool) -> float:
        if CONVICTION_ROUTING:
            return slot.max_lev
        if is_strict:
            return slot.max_lev
        return min(PROBE_LEVERAGE_MULT, slot.max_lev)

    @staticmethod
    def consensus_leverage_for(votes: int, enabled: int,
                               average_proximity: Optional[float] = None) -> float:
        """Return broker-consensus leverage for a triggered-short majority.

        ``votes`` is the number of enabled short strategies triggering now;
        ``enabled`` is the total enabled short-strategy denominator. Below 50%
        returns 0. At 50%-74.99%, 1x requires an average agreeing strike in
        [50%, 74.99%]. At >=75%, 2x requires an average strike in [75%, 90%].
        Values above 90% are exhausted and never valid.
        """
        votes = max(0, int(votes))
        enabled = max(0, int(enabled))
        if not BROKER_CONSENSUS_ENABLED or enabled <= 0:
            return 0.0
        if votes < BROKER_CONSENSUS_MIN_VOTES:
            return 0.0
        agreement = 100.0 * votes / enabled
        if average_proximity is None:
            return 0.0
        strike = float(average_proximity)
        if not (BROKER_CONSENSUS_STRIKE_MIN <= strike <= BROKER_CONSENSUS_STRIKE_MAX):
            return 0.0
        if agreement >= BROKER_CONSENSUS_2X_PCT:
            if strike < BROKER_CONSENSUS_STRIKE_2X_MIN:
                return 0.0
            return BROKER_CONSENSUS_2X_LEV
        if agreement >= BROKER_CONSENSUS_1X_PCT:
            upper = min(BROKER_CONSENSUS_STRIKE_2X_MIN, BROKER_CONSENSUS_STRIKE_MAX)
            if strike >= upper:
                return 0.0
            return BROKER_CONSENSUS_1X_LEV
        return 0.0

    @staticmethod
    def consensus_requires_entry_block(entry_filter_ok: bool, funnel_ok: bool,
                                       block_relaxed: bool, strict: bool) -> bool:
        """Consensus is a fallback, not a second entry path.

        The broker may only use consensus when the ordinary entry would be
        blocked by the VWAP entry filter, the confluence funnel, or an explicit
        relaxed-entry ban. It never overrides the macro regime gate.
        """
        return (not entry_filter_ok or not funnel_ok or
                (block_relaxed and not strict))

    def consensus_notional_budget(self, leverage: float) -> float:
        """Maximum notional for a consensus fallback at the given tier."""
        fraction = (BROKER_CONSENSUS_2X_NOTIONAL_FRAC
                    if float(leverage) >= 2.0
                    else BROKER_CONSENSUS_1X_NOTIONAL_FRAC)
        return min(self.portfolio_notional_limit(),
                   self.portfolio_notional_limit() * fraction)

    def consensus_dispatch_candidates(
            self, candidates: List[str], proximity: Dict[str, float],
            enabled_keys: Optional[Iterable[str]] = None) -> tuple[List[str], float, int, int]:
        """Filter candidates by broker consensus and return the leverage tier.

        Returns ``(eligible_candidates, leverage, votes, enabled)``. The
        denominator is all enabled short strategies, while only currently
        triggered and unexhausted strategies cast a vote. If consensus is not
        reached, no candidate is eligible for the override.
        """
        keys = list(enabled_keys or [k for k, p in self.strategy_pool.items() if p.enabled])
        short_keys = [k for k in keys if k in self.strategy_pool]
        votes = sum(
            1 for k in short_keys
            if k in candidates and 0.0 <= float(proximity.get(k, -100.0)) <= 90.0
        )
        voting = [
            k for k in short_keys
            if k in candidates and 0.0 <= float(proximity.get(k, -100.0)) <= 90.0
        ]
        average_proximity = (
            sum(float(proximity[k]) for k in voting) / len(voting) if voting else -100.0
        )
        leverage = self.consensus_leverage_for(votes, len(short_keys), average_proximity)
        if leverage <= 0:
            return [], 0.0, votes, len(short_keys)
        eligible = list(voting)
        return eligible, leverage, votes, len(short_keys)

    def select_consensus_slot(self, leverage: float) -> Optional[PhysicalSlot]:
        """Pick an unused slot at or below the consensus leverage cap.

        Consensus must use a dedicated low-leverage slot; it never borrows the
        strategy's normal 3x/4x/5x tier. Prefer an exact 2x/1x match.
        """
        cap = max(1.0, float(leverage))
        free = [
            s for s in self.slots.values()
            if not s.occupied and not s.reserved_for
            and not self.is_long_slot(s) and s.max_lev <= cap
        ]
        if not free:
            return None
        return sorted(free, key=lambda s: (abs(s.max_lev - cap), -s.max_lev, s.slot_no))[0]

    def select_preempting_slot(self, strat_key: str, price: float,
                               strict: bool = False, relaxed: bool = False) -> Optional[PhysicalSlot]:
        """Return an open slot at the same or lower level that a stronger signal may replace.

        Cross-tier eviction: a higher-level strategy (lower tier number, higher
        leverage) may evict a weaker strategy at a lower level (higher tier
        number, lower leverage). It never evicts a higher tier (lower number)
        than its own, and never the reserved long slot.
        """
        if not CONVICTION_PREEMPTION:
            return None
        strat = self.strategy_pool[strat_key]
        score = self._conviction_score(strat, price, strict, relaxed)
        # Lower tier number = higher level. A strategy can evict any occupied
        # slot at a lower level (tier_rank >= strat.tier), never a higher level.
        lower_level_open = [
            s for s in self.short_slots()
            if s.occupied and self.tier_rank(s) >= strat.tier
        ]
        if not lower_level_open:
            return None
        now = time.time()
        eligible = [s for s in lower_level_open
                    if (now - s.entry_time) / 60.0 >= CONVICTION_PREEMPT_MIN_HOLD_MIN]
        if not eligible:
            return None
        weakest = min(eligible, key=lambda s: (s.conviction_score, s.entry_time))
        # A strategy must never evict a higher level than its own.
        if self.tier_rank(weakest) < strat.tier:
            return None
        # Vote-aligned signals preempt with a small extra edge (never blocks).
        margin = CONVICTION_PREEMPT_MARGIN
        if self.vote_alignment("short") == "aligned":
            margin = max(0.0, margin - VOTE_PREEMPT_BONUS)
        elif self.vote_alignment("short") == "opposed":
            margin = margin + VOTE_PREEMPT_BONUS
        return weakest if score > weakest.conviction_score + margin else None

    def tier_has_free_slot(self, tier: int) -> bool:
        return any(not s.occupied and not s.reserved_for
                   and not self.is_long_slot(s) and s.tier == tier
                   for s in self.slots.values())

    def has_free_short_slot(self) -> bool:
        """Any short slot is free, regardless of its fixed leverage tier."""
        return any(not s.occupied and not self.is_long_slot(s)
                   for s in self.slots.values())

    def has_free_slot_for(self, direction: str) -> bool:
        """True when a slot permitted for ``direction`` is free."""
        return any(not s.occupied
                   and not self._slot_reserved_opposite(s, direction)
                   for s in self.slots.values())

    async def preempt_slot(self, slot: PhysicalSlot, reason: str = "CONVICTION_PREEMPT") -> None:
        await self.close_slot(slot, reason=reason)

    def load_statistics(self):
        """Loads cumulative bot and per-strategy statistics from persistent storage."""
        self._saved_active_slots = {}
        self._saved_long_bull = {}
        if not os.path.exists(self.stats_file):
            return
        try:
            with open(self.stats_file, "r") as f:
                data = json.load(f)
            self.total_realized_pnl = float(data.get("total_realized_pnl", 0.0))
            if data.get("start_equity_set") and float(data.get("start_equity", 0.0)) > 0:
                self.start_equity = float(data["start_equity"])
                self.start_equity_set = True
            if data.get("start_margin_set") and float(data.get("start_margin", 0.0)) > 0:
                self.start_margin = float(data["start_margin"])
                self.start_margin_set = True
            self.total_closed_trades = int(data.get("total_closed_trades", 0))
            self.total_win_trades = int(data.get("total_win_trades", 0))
            self.daily_pnl_date = str(data.get("daily_pnl_date", time.strftime("%Y-%m-%d", time.gmtime())))
            self.daily_realized_pnl = float(data.get("daily_realized_pnl", 0.0))
            if self.daily_pnl_date != time.strftime("%Y-%m-%d", time.gmtime()):
                self.daily_pnl_date = time.strftime("%Y-%m-%d", time.gmtime())
                self.daily_realized_pnl = 0.0
            self._saved_active_slots = data.get("active_slots", {})
            self._saved_long_bull = data.get("long_bull", {})

            self._trade_lookup = data.get("trade_lookup", {}) or {}
            if not isinstance(self._trade_lookup, dict):
                self._trade_lookup = {}
            self.ladder_rungs = {}
            self.ladder_order_map = {}
            saved_ladders = data.get("ladder_rungs", {})
            if isinstance(saved_ladders, Mapping):
                for slot_no_raw, rungs in saved_ladders.items():
                    if not isinstance(rungs, list):
                        continue
                    try:
                        slot_no = int(slot_no_raw)
                    except (TypeError, ValueError):
                        continue
                    restored = [dict(rung) for rung in rungs
                                if isinstance(rung, Mapping)]
                    if restored:
                        self.ladder_rungs[slot_no] = restored
                        for rung in restored:
                            order_id = str(rung.get("order_id") or "")
                            if order_id:
                                self.ladder_order_map[order_id] = (
                                    slot_no, float(rung.get("price", 0.0) or 0.0))
            self.conditional_order_ledger = data.get("conditional_order_ledger", {}) or {}
            strat_stats = data.get("strategies", {})
            for key, strat in self.strategy_pool.items():
                if key in strat_stats:
                    strat.live_closed_trades = int(strat_stats[key].get("closed_trades", 0))
                    strat.live_win_trades = int(strat_stats[key].get("win_trades", 0))
                    strat.live_realized_pnl = float(strat_stats[key].get("realized_pnl", 0.0))
                    strat.consec_losses = int(strat_stats[key].get("consec_losses", 0))
                    strat.paused_until = float(strat_stats[key].get("paused_until", 0.0))
                    strat.last_margin_reject_time = float(strat_stats[key].get("last_margin_reject_time", 0.0))
                    strat.last_margin_reject_msg = str(strat_stats[key].get("last_margin_reject_msg", ""))
                    strat.last_exit_time = float(strat_stats[key].get("last_exit_time", 0.0))
                    strat.last_exit_reason = str(strat_stats[key].get("last_exit_reason", ""))
                    if "enabled" in strat_stats[key]:
                        strat.enabled = bool(strat_stats[key]["enabled"])
                    # Restore any operator/governor-set strategy settings that
                    # were persisted (vote weights, leverage caps, etc.).
                    settings = strat_stats[key].get("settings") or {}
                    for k in (
                        "vote_weight", "leverage_cap", "max_position_pct",
                        "min_confidence", "risk_per_trade",
                    ):
                        if k in settings:
                            try:
                                setattr(strat, k, settings[k])
                            except Exception:
                                pass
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
                    "last_margin_reject_time": strat.last_margin_reject_time,
                    "last_margin_reject_msg": strat.last_margin_reject_msg,
                    "last_exit_time": strat.last_exit_time,
                    "last_exit_reason": strat.last_exit_reason,
                    "enabled": strat.enabled,
                    "reduced": strat.reduced,
                    # Forward-compatible memory for any operator/governor-set
                    # strategy settings (e.g. vote weights, leverage caps) so
                    # they survive a restart instead of reverting to defaults.
                    "settings": {
                        k: getattr(strat, k)
                        for k in (
                            "vote_weight", "leverage_cap", "max_position_pct",
                            "min_confidence", "risk_per_trade",
                        )
                        if hasattr(strat, k) and getattr(strat, k) is not None
                    },
                }
            # Remember the launch scope these on/off states belong to, so a
            # changed selection is not overridden by stale live toggles.
            scope = getattr(self, "_selection_scope", None)
            selection = (sorted(scope) if scope is not None
                         else sorted(key for key, value in strat_dict.items()
                                     if value.get("enabled")))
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
                    "conviction": s.conviction,
                    "tp1_r": s.tp1_r,
                    "tp2_r": s.tp2_r,
                    "be_r": s.be_r,
                    "sl_atr_mult": s.sl_atr_mult,
                    "time_stop_min": s.time_stop_min,
                    "tp1_price": s.tp1_price,
                    "tp2_price": s.tp2_price,
                    "size": s.size,
                    "entry_time": s.entry_time,
                    "tp1_hit": s.tp1_hit,
                    "be_active": s.be_active,
                    "vol_locked": s.vol_locked,
                    "scale_stage": s.scale_stage,
                    "entry_lev": s.entry_lev,
                    "entry_cap": s.entry_cap,
                    "allocated_margin": float(getattr(
                        s, "allocated_margin", 0.0) or 0.0),
                    "governor_base_leverage": float(getattr(
                        s, "governor_base_leverage", 0.0) or 0.0),
                    "vote_leverage_at_entry": float(getattr(
                        s, "vote_leverage_at_entry", 0.0) or 0.0),
                    "vote_leverage_peak": float(getattr(
                        s, "vote_leverage_peak", 0.0) or 0.0),
                    "vote_base_notional": s.vote_base_notional,
                    "vote_governor_leverage": s.vote_governor_leverage,
                    "vote_budget_at_entry": s.vote_budget_at_entry,
                    "vote_budget_peak": float(
                        getattr(s, "vote_budget_peak", 0.0) or 0.0),
                    "direction": str(getattr(s, "direction", "short") or "short"),
                    "stop_order_id": s.stop_order_id,
                    "order_id": s.order_id,
                    "stop_armed_price": s.stop_armed_price,
                    "stop_armed_size": s.stop_armed_size,
                    "conviction_score": s.conviction_score,
                    "ladder_total_chunks": int(getattr(
                        s, "ladder_total_chunks", 0) or 0),
                    "ladder_max_chunks": int(getattr(
                        s, "ladder_max_chunks", 0) or 0),
                    "ladder_chunk_index": int(getattr(
                        s, "ladder_chunk_index", 0) or 0),
                    "ladder_lower_band": float(getattr(
                        s, "ladder_lower_band", 0.0) or 0.0),
                    "ladder_upper_band": float(getattr(
                        s, "ladder_upper_band", 0.0) or 0.0),
                    "ladder_anchor_price": float(getattr(
                        s, "ladder_anchor_price", 0.0) or 0.0),
                    "transfer_source_slot_no": int(getattr(
                        s, "transfer_source_slot_no", 0) or 0),
                    "transfer_target_slot_no": int(getattr(
                        s, "transfer_target_slot_no", 0) or 0),
                    "transfer_pending_qty": float(getattr(
                        s, "transfer_pending_qty", 0.0) or 0.0),
                    "transfer_closed_qty": float(getattr(
                        s, "transfer_closed_qty", 0.0) or 0.0),
                    "transfer_realized_usd": float(getattr(
                        s, "transfer_realized_usd", 0.0) or 0.0),
                    "transfer_mode": str(getattr(s, "transfer_mode", "") or ""),
                    "entry_type": str(getattr(s, "_beta_entry_type", "") or ""),
                    "entry_type_source": str(getattr(s, "_beta_sig_source", "") or ""),
                }
            payload = {
                "version": self.engine_version,
                "timestamp": time.time(),
                "daily_pnl_date": self.daily_pnl_date,
                "daily_realized_pnl": round(self.daily_realized_pnl, 2),
                "daily_pnl_carryover_pct": round(float(
                    getattr(self, "daily_pnl_carryover_pct", 0.0) or 0.0), 4),
                "total_realized_pnl": round(self.total_realized_pnl, 2),
                "start_equity": round(self.start_equity, 2),
                "start_equity_set": bool(self.start_equity_set),
                "start_margin": round(self.start_margin, 2),
                "start_margin_set": bool(self.start_margin_set),
                "total_closed_trades": self.total_closed_trades,
                "total_win_trades": self.total_win_trades,
                "win_rate": round((self.total_win_trades / self.total_closed_trades * 100.0) if self.total_closed_trades > 0 else 0.0, 2),
                "active_slots_count": len(occupied_slots),
                "active_slots": slots_data,
                "trade_lookup": self._trade_lookup,
                "ladder_rungs": {
                    str(s.slot_no): list(self.ladder_rungs.get(s.slot_no, []))
                    for s in occupied_slots
                    if self.ladder_rungs.get(s.slot_no)
                },
                "conditional_order_ledger": self.conditional_order_ledger,
                "long_bull": {
                    "active": self.long_bull_active,
                    "entry": self.long_bull_entry,
                    "peak": self.long_bull_peak,
                    "size": self.long_bull_size,
                    "leverage": getattr(self, "long_bull_leverage", 0.0),
                    "governor_base_leverage": getattr(
                        self, "long_bull_governor_base_leverage", 0.0),
                    "vote_leverage_at_entry": getattr(
                        self, "long_bull_vote_leverage_at_entry", 0.0),
                    "vote_leverage_peak": getattr(
                        self, "long_bull_vote_leverage_peak", 0.0),
                    "vote_budget_at_entry": self.long_bull_vote_budget_at_entry,
                    "vote_budget_peak": self.long_bull_vote_budget_peak,
                    "sl": self.long_bull_sl,
                    "initial_sl": self.long_bull_initial_sl,
                    "tp1": self.long_bull_tp1,
                    "tp": self.long_bull_tp,
                    "tp1_hit": self.long_bull_tp1_hit,
                    "tp1_realized": self.long_bull_tp1_realized,
                    "recovery": bool(getattr(self, "long_bull_recovery", False)),
                    "entry_time": self.long_bull_entry_time,
                    "slot_no": self.long_bull_slot_no,
                    "be_active": self.long_bull_be_active,
                    "trail_active": self.long_bull_trail_active,
                },
                "strategy_selection": selection,
                "strategies": strat_dict,
            }
            tmp_file = f"{self.stats_file}.tmp"
            with open(tmp_file, "w") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_file, self.stats_file)
        except Exception as e:
            logger.warning(f"Could not save statistics to {self.stats_file}: {e}")

    async def _prepare_active_copiers_for_signals(self) -> int:
        """Configure every paid copier before the paper source emits signals."""
        if not self.telegram:
            if self.copy_paper_signals:
                raise RuntimeError("Telegram copier registry is unavailable")
            return 0
        from live.copier_trading import copier_rental_is_active, prepare_copier_account
        from live.follower_vault import FollowerVault

        registry = self.telegram.load_user_registry()
        vault = FollowerVault()
        ready_users = getattr(self, "_copier_setup_ready_users", None)
        if ready_users is None:
            ready_users = self._copier_setup_ready_users = set()
        active = [(str(user_id), row) for user_id, row in registry.items()
                  if isinstance(row, dict) and copier_rental_is_active(row, time.time())]
        for user_id, row in active:
            if user_id in ready_users:
                continue
            keys = vault.get(user_id)
            if not keys:
                raise RuntimeError(f"active copier {user_id} has no saved API credentials")
            follower = ccxtpro.gate({
                "apiKey": keys["api_key"], "secret": keys["api_secret"],
                "enableRateLimit": True, "options": {"defaultType": "swap"},
            })
            try:
                if os.getenv("COPIER_TESTNET", "0").strip().lower() in (
                        "1", "true", "yes", "on"):
                    follower.set_sandbox_mode(True)
                    if "testnet" not in str(follower.urls.get("api", "")).lower():
                        raise RuntimeError("copier API did not switch to Gate testnet")
                await follower.load_markets()
                if getattr(self, "copier_shadow_test_mode", False):
                    market_info = follower.market(self.market) or {}
                    amount_min = float(((market_info.get("limits") or {})
                                        .get("amount") or {}).get("min") or 0)
                    contract_size = float(market_info.get("contractSize") or 1.0)
                    ref_price = float(getattr(self, "current_price", 0.0) or 0.0)
                    precision_probe = max(amount_min, 0.1)
                    try:
                        precision_probe = float(follower.amount_to_precision(
                            self.market, precision_probe))
                    except Exception:
                        precision_probe = max(1.0, amount_min)
                    if precision_probe <= 0:
                        precision_probe = max(1.0, amount_min)
                    amount_min = max(amount_min, precision_probe)
                    minimum_notional = amount_min * contract_size * ref_price
                    if (ref_price <= 0 or not math.isfinite(minimum_notional)
                            or minimum_notional > COPIER_SHADOW_TEST_CAP_USDT):
                        raise RuntimeError(
                            f"{self.market} minimum order exceeds the "
                            f"{COPIER_SHADOW_TEST_CAP_USDT:g} USDT test cap")
                await prepare_copier_account(follower, self.market, 5)
            finally:
                await follower.close()
            ready_users.add(user_id)
            dash_logger.info(
                f"🔧 Copier {user_id}: Hedge Mode, isolated margin, 5x verified "
                f"on {self.market} before signals.")
        return len(active)

    async def init(self):
        dash_logger.info("Initializing Gate.io Exchange Connection...")
        await self.exchange.load_markets()
        dash_logger.info("==========================================================================")
        dash_logger.info(f"🚀 V14 APEX MULTI-SLOT ENGINE ({self.engine_version}) LOADED!")
        slot_groups: Dict[int, List[PhysicalSlot]] = {}
        for slot in self.slots.values():
            slot_groups.setdefault(int(slot.tier), []).append(slot)
        tier_text = " | ".join(
            f"T{tier} {len(group)} slot(s) @{max(s.max_lev for s in group):.0f}x cap, "
            f"{group[0].budget_pct * 100:.1f}% each"
            for tier, group in sorted(slot_groups.items())
        )
        dash_logger.info(
            f"   ARCHITECTURE: {len(self.slots)} shared hedge slots "
            f"(long/short selected per signal)")
        dash_logger.info(f"   SLOT BOOK: {tier_text}")
        dash_logger.info(f"   POOL: {len(self.strategy_pool)} strategies in the leased pool")
        dash_logger.info(
            f"   LONG/SHORT: shared slots | Governor-capped leverage | "
            f"portfolio notional {self.max_portfolio_notional_pct:.1f}x equity")
        dash_logger.info("==========================================================================")

        # Configure the source account before live signals. For paper-source
        # copy trading, configure every active copier before the first signal.
        # No entry order can pass the exchange hook until these checks succeed.
        if not self.dry_run:
            try:
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5, require_flat=False)
                self.trade_setup_ready = True
                self._clear_setup_reject_messages()
                dash_logger.info(
                    f"🔧 Gate setup verified: Hedge Mode, isolated margin, "
                    f"5x on {self.market}.")
            except Exception as e:
                self.trade_setup_ready = False
                self._set_safety_halt(
                    f"Required Gate futures setup failed; live entries blocked: {type(e).__name__}")
                logger.error(f"Required Gate setup failed; blocking new entries: {e}")
        elif self.copy_paper_signals:
            try:
                await self._prepare_active_copiers_for_signals()
                self.trade_setup_ready = True
            except Exception as e:
                self.trade_setup_ready = False
                self._set_safety_halt(
                    f"Required copier futures setup failed; signals blocked: {type(e).__name__}")
                logger.error(f"Required copier setup failed; blocking signals: {e}")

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

        # Keep any stop orders the saved slots still own so a restart does not
        # wipe protective triggers that must be re-verified and re-armed.
        _keep_stop_ids = set(self._tracked_conditional_order_ids())
        for _s_info in getattr(self, "_saved_active_slots", {}).values():
            _oid = _s_info.get("stop_order_id")
            if _oid:
                _keep_stop_ids.add(str(_oid))
        await self.cleanup_all_exchange_triggers(keep_ids=_keep_stop_ids)
        await self.sync_existing_positions_on_startup()

    async def cleanup_all_exchange_triggers(self, keep_ids=()):
        """Purges orphan open conditional stop-loss orders on Gate.io.

        Any order id in ``keep_ids`` is preserved so stops the bot still owns
        (e.g. restored slot stops across a restart) are not wiped before they
        can be re-verified and re-armed.
        """
        if self.dry_run:
            return
        try:
            keep = {str(x) for x in keep_ids if x}
            await self.cancel_all_price_orders(keep_ids=keep)
            open_triggers = await self.exchange.fetch_open_orders(self.market)
            for o in open_triggers:
                o_id = str(o.get("id") or "")
                if not o_id or o_id in keep:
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
            active_positions = []
            for p in positions:
                contracts = float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0)
                if abs(contracts) > 0 and p.get("symbol") == self.market:
                    active_positions.append(p)
            if HEDGE_MODE and active_positions:
                active_pos = next(
                    (p for p in active_positions
                     if str(p.get("side", "")).lower() == "short"),
                    active_positions[0])
            elif active_positions:
                active_pos = active_positions[0]

            if active_pos:
                contracts = abs(float(active_pos.get("contracts", 0.0) or active_pos.get("size", 0.0)))
                entry_price = float(active_pos.get("entryPrice", 0.0))
                side = active_pos.get("side", "short")
                if str(side).lower() == "long" and not HEDGE_MODE:
                    if self._restore_long_bull(contracts, entry_price):
                        await self.arm_long_exchange_stop()
                        await self._reconcile_trade_lookup_on_startup()
                        await self.rearm_exchange_master_stop_loss()
                        return
                    dash_logger.warning("Long position found without saved overlay state; not adopting it into a short slot.")
                    return
                dash_logger.info("**************************************************************************")
                dash_logger.info(f"⚡ [STARTUP SYNC] Detected pre-existing open {side.upper()} position on Gate.io!")
                dash_logger.info(f"   Position Size: {contracts:.2f} SOL | Average Entry: ${entry_price:.2f}")

                # Check if we have persistent slot data
                saved_slots = getattr(self, "_saved_active_slots", {})
                restored_size = 0.0
                restored_by_side = {"long": 0.0, "short": 0.0}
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
                                slot.direction = str(
                                    s_info.get("direction", "short") or "short").lower()
                                if slot.direction not in ("long", "short"):
                                    slot.direction = "short"
                                slot.entry_price = float(s_info.get("entry_price", entry_price))
                                slot.mfe = 0.0
                                slot.mae = 0.0
                                slot.size = float(s_info.get("size", 0.0))
                                slot.entry_time = float(s_info.get("entry_time", time.time()))
                                slot.sl_dist = float(s_info.get("sl_dist", 0.60))
                                slot.sl_price = float(s_info.get("sl_price", round(entry_price + slot.sl_dist, 2)))
                                slot.tp1_r = float(s_info.get("tp1_r", slot.tp1_r) or 0.0)
                                if slot.tp1_r <= 0 and strat is not None:
                                    slot.tp1_r = _tp1_target_r(strat.tp1_r)
                                slot.tp2_r = float(s_info.get("tp2_r", slot.tp2_r) or 0.0)
                                if slot.tp2_r <= 0 and strat is not None:
                                    slot.tp2_r = strat.tp2_r
                                slot.be_r = float(s_info.get("be_r", slot.be_r))
                                slot.sl_atr_mult = float(s_info.get("sl_atr_mult", slot.sl_atr_mult))
                                slot.time_stop_min = float(s_info.get("time_stop_min", slot.time_stop_min))
                                slot.conviction = str(s_info.get("conviction", slot.conviction))
                                slot.conviction_score = float(s_info.get("conviction_score", 0.0))
                                slot._beta_entry_type = str(s_info.get("entry_type", "") or "")
                                slot._beta_sig_source = str(s_info.get("entry_type_source", "") or "")
                                slot.tp1_price = float(s_info.get("tp1_price", round(entry_price - (slot.tp1_r * slot.sl_dist), 2)))
                                slot.tp2_price = float(s_info.get("tp2_price", round(entry_price - (slot.tp2_r * slot.sl_dist), 2)))
                                slot.tp1_hit = bool(s_info.get("tp1_hit", False))
                                slot.be_active = bool(s_info.get("be_active", False))
                                slot.vol_locked = bool(s_info.get("vol_locked", False))
                                slot.scale_stage = int(s_info.get("scale_stage", 2))
                                slot.entry_lev = float(
                                    s_info.get("entry_lev", 0.0) or 0.0)
                                if slot.entry_lev <= 0:
                                    # Legacy saves predate entry_lev: stage 1
                                    # was a 1x probe, stage 2 used the ceiling.
                                    slot.entry_lev = (1.0 if slot.scale_stage == 1
                                                      else slot.max_lev)
                                slot.entry_cap = float(
                                    s_info.get("entry_cap", 0.0) or 0.0)
                                if slot.entry_cap <= 0:
                                    slot.entry_cap = float(slot.max_lev)
                                entry_notional = max(
                                    0.0, slot.entry_price * slot.size)
                                slot.allocated_margin = float(
                                    s_info.get("allocated_margin", 0.0) or 0.0)
                                if slot.allocated_margin <= 0:
                                    saved_margin = float(
                                        s_info.get("entry_margin", 0.0) or 0.0)
                                    if saved_margin > 0:
                                        slot.allocated_margin = saved_margin
                                    elif (entry_notional > 0
                                          and slot.entry_lev > 0):
                                        slot.allocated_margin = (
                                            entry_notional / slot.entry_lev)
                                    elif float(slot.budget_pct or 0.0) > 0:
                                        slot.allocated_margin = max(
                                            float(getattr(
                                                self, "account_equity", 0.0)
                                                or 0.0)
                                            * float(slot.budget_pct), 0.0)
                                slot.allocated_margin = round(
                                    max(0.0, slot.allocated_margin), 4)
                                slot.vote_base_notional = float(
                                    s_info.get("vote_base_notional", 0.0) or 0.0)
                                slot.vote_governor_leverage = float(
                                    s_info.get("vote_governor_leverage", 0.0) or 0.0)
                                slot.governor_base_leverage = float(
                                    s_info.get("governor_base_leverage", 0.0)
                                    or 0.0)
                                if slot.governor_base_leverage <= 0:
                                    slot.governor_base_leverage = (
                                        slot.vote_governor_leverage or min(
                                            slot.entry_cap,
                                            max(1.0, slot.entry_lev)
                                            if slot.entry_lev > 0
                                            else slot.entry_cap))
                                slot.governor_base_leverage = min(
                                    slot.entry_cap,
                                    max(1.0, slot.governor_base_leverage))
                                slot.vote_governor_leverage = float(
                                    slot.governor_base_leverage)
                                slot.vote_leverage_at_entry = float(
                                    s_info.get("vote_leverage_at_entry", 0.0)
                                    or 0.0)
                                if slot.vote_leverage_at_entry <= 0:
                                    slot.vote_leverage_at_entry = max(
                                        slot.governor_base_leverage,
                                        slot.entry_lev)
                                slot.vote_leverage_peak = max(
                                    slot.vote_leverage_at_entry,
                                    float(s_info.get(
                                        "vote_leverage_peak", 0.0) or 0.0),
                                    slot.entry_lev)
                                slot.vote_budget_at_entry = float(
                                    s_info.get("vote_budget_at_entry", 0.0) or 0.0)
                                slot.vote_budget_peak = float(
                                    s_info.get("vote_budget_peak", 0.0) or 0.0)
                                slot.ladder_total_chunks = int(
                                    s_info.get("ladder_total_chunks", 0) or 0)
                                slot.ladder_max_chunks = int(
                                    s_info.get("ladder_max_chunks", 0) or 0)
                                slot.ladder_chunk_index = int(
                                    s_info.get("ladder_chunk_index", 0) or 0)
                                slot.ladder_lower_band = float(
                                    s_info.get("ladder_lower_band", 0.0) or 0.0)
                                slot.ladder_upper_band = float(
                                    s_info.get("ladder_upper_band", 0.0) or 0.0)
                                slot.ladder_anchor_price = float(
                                    s_info.get("ladder_anchor_price", 0.0) or 0.0)
                                slot.transfer_source_slot_no = int(
                                    s_info.get("transfer_source_slot_no", 0) or 0)
                                slot.transfer_target_slot_no = int(
                                    s_info.get("transfer_target_slot_no", 0) or 0)
                                slot.transfer_pending_qty = float(
                                    s_info.get("transfer_pending_qty", 0.0) or 0.0)
                                slot.transfer_closed_qty = float(
                                    s_info.get("transfer_closed_qty", 0.0) or 0.0)
                                slot.transfer_realized_usd = float(
                                    s_info.get("transfer_realized_usd", 0.0) or 0.0)
                                slot.transfer_mode = str(
                                    s_info.get("transfer_mode", "") or "")
                                if (slot.ladder_total_chunks <= 0
                                        and slot.size > 0):
                                    # Legacy saves predate ladder metadata. An
                                    # already-open position is still one entry
                                    # chunk, so show 1/1 instead of a blank cell.
                                    slot.ladder_total_chunks = 1
                                    slot.ladder_chunk_index = 1
                                if slot.ladder_max_chunks <= 0:
                                    slot.ladder_max_chunks = slot.ladder_total_chunks
                                if (slot.size > 0 and slot.entry_price > 0
                                        and (slot.ladder_lower_band <= 0
                                             or slot.ladder_upper_band <= 0)):
                                    # Preserve visibility of the configured
                                    # entry-relative range for legacy trades.
                                    # This is display metadata only: no pending
                                    # orders are created from a restored row.
                                    slot.ladder_lower_band, slot.ladder_upper_band = (
                                        entry_ladder_band_prices(
                                            slot.entry_price,
                                            getattr(slot, "direction", "short"),
                                            LADDER_ENTRY_LOWER_BAND_PCT,
                                            LADDER_ENTRY_UPPER_BAND_PCT))
                                if (slot.ladder_anchor_price <= 0
                                        and slot.entry_price > 0):
                                    slot.ladder_anchor_price = slot.entry_price
                                strat.current_slot_no = s_no
                                restored_size += slot.size
                                restored_by_side[slot.direction] += max(0.0, slot.size)
                                stage_label = "1x PROBE" if slot.scale_stage == 1 else f"{slot.max_lev:.0f}x FULL"
                                dash_logger.info(f"   Restored [SLOT-{s_no:02d} | T{slot.tier} {slot.max_lev:.0f}x] -> [{strat.key}] | Stage: {stage_label} | Size: {slot.size:.2f} SOL | SL: ${slot.sl_price:.2f}")

                # If no saved slots or mismatch between restored size and exchange contracts, adopt remainder
                # In hedge mode, compare only against the matching side. A
                # saved long must never consume the short position's quantity.
                side_restored = restored_by_side.get(str(side).lower(), restored_size)
                diff = round(contracts - side_restored, 2)
                if diff > 0.01:
                    # Re-adopt an orphaned exchange position into the slot that
                    # opened it (per the live-trade lookup) so it keeps its
                    # strategy and protective geometry. Fall back to leasing a
                    # fresh slot when no lookup record matches.
                    adopted_qty = diff if side_restored > 0 else contracts
                    recovered = self._find_orphan_slot_for_position(side, entry_price, contracts)
                    if recovered is not None:
                        slot_target = recovered
                        slot = self.slots[slot_target]
                        strat_key = str(slot.active_strat_key or "")
                        strat = self.strategy_pool.get(strat_key)
                        if strat is None:
                            strat = self.strategy_pool.get(
                                "FT_SNIPER", list(self.strategy_pool.values())[0])
                            strat_key = strat.key
                        dash_logger.info(f"   Orphan re-adopted ({adopted_qty:.2f} SOL) into [SLOT-{slot_target:02d}] -> Strategy [{strat.key}]!")
                    else:
                        slot_target = 1 if not self.slots[1].occupied else next(
                            (i for i in sorted(self.slots) if not self.slots[i].occupied), 1)
                        slot = self.slots[slot_target]
                        strat = self.strategy_pool.get("FT_SNIPER", list(self.strategy_pool.values())[0])
                    slot.occupied = True
                    slot.active_strat_key = strat.key
                    slot.direction = str(side).lower() if str(side).lower() in ("long", "short") else "short"
                    slot.entry_price = entry_price
                    slot.mae = 0.0
                    slot.mfe = 0.0
                    slot.size = adopted_qty
                    slot.entry_time = time.time()
                    slot.sl_dist = max(0.60, round(self.macro_atr_1h * 1.5, 2))
                    slot.sl_price = round(entry_price + slot.sl_dist, 2)
                    slot.tp1_r = _tp1_target_r(strat.tp1_r)
                    slot.tp2_r = strat.tp2_r
                    slot.tp1_price = round(entry_price - (slot.tp1_r * slot.sl_dist), 2)
                    slot.tp2_price = round(entry_price - (slot.tp2_r * slot.sl_dist), 2)
                    slot.scale_stage = 2
                    strat.current_slot_no = slot_target
                    dash_logger.info(f"   Adopted remaining position ({slot.size:.2f} SOL) into [SLOT-{slot_target:02d}] -> Strategy [{strat.key}]!")

                # Rebuild SIG for legacy rows that predate entry_type persistence.
                backfill = getattr(self, "_backfill_slot_entry_types", None)
                if backfill is not None:
                    try:
                        await backfill()
                    except Exception as e:
                        logger.warning(f"Entry-type backfill failed: {e}")

                # Startup integrity check: has price breached SL while bot was restarting?
                try:
                    ticker = await self.exchange.fetch_ticker(self.market)
                    cur_price = float(ticker.get("last", 0.0) or ticker.get("close", 0.0) or entry_price)
                    if cur_price > 0:
                        self.current_price = cur_price
                        for s in list(self.slots.values()):
                            s_long = str(getattr(s, "direction", "short")).lower() == "long"
                            breached = (cur_price <= s.sl_price) if s_long else (cur_price >= s.sl_price)
                            if s.occupied and s.sl_price > 0 and breached:
                                dash_logger.info(f"🛑 [STARTUP BREACH EXIT] Restored [SLOT-{s.slot_no:02d} | {s.active_strat_key}] price ${cur_price:.2f} >= SL ${s.sl_price:.2f}. Liquidating immediately to prevent runaway loss!")
                                await self.close_slot(s, reason="STARTUP_BREACHED_SL")
                except Exception as e:
                    logger.warning(f"Startup price check error: {e}")

                # Arm individual exchange stops for surviving slots
                for s in self.slots.values():
                    if s.occupied and s.size >= 0.1:
                        await self.arm_slot_exchange_stop(s)
                # Persist the newly assigned exchange stop ids immediately so
                # a restart can map each live trigger back to its slot.
                await self.sync_conditional_order_ledger()
                await self._reconcile_trade_lookup_on_startup()
                self.save_statistics()
                dash_logger.info("**************************************************************************")
                await self.rearm_exchange_master_stop_loss()
            else:
                self.ladder_rungs = {}
                self.ladder_order_map = {}
                await self._reconcile_trade_lookup_on_startup()
                dash_logger.info("✅ Startup position check: 0 open contracts on Gate.io (100% Cash Margin Liquid).")
        except Exception as e:
            logger.error(f"Error checking existing positions on startup: {e}")

    def _restore_long_bull(self, contracts: float, entry_price: float) -> bool:
        """Restore the long overlay from its own saved snapshot, not short slots."""
        saved = getattr(self, "_saved_long_bull", {}) or {}
        if not saved.get("active"):
            return False
        slot_no = saved.get("slot_no")
        if slot_no not in self.slots:
            return False
        risk = float(saved.get("entry", entry_price)) - float(saved.get("initial_sl", 0.0))
        if risk <= 0:
            return False
        self.long_bull_active = True
        self.long_bull_entry = float(saved.get("entry", entry_price))
        self.long_bull_peak = float(saved.get("peak", self.long_bull_entry))
        self.long_bull_size = float(contracts)
        self.long_bull_leverage = float(
            saved.get("leverage", 0.0)
            or saved.get("vote_leverage_at_entry", 0.0)
            or saved.get("vote_leverage_peak", 0.0)
            or 1.0)
        self.long_bull_governor_base_leverage = float(
            saved.get("governor_base_leverage", 0.0) or 0.0)
        self.long_bull_vote_leverage_at_entry = float(
            saved.get("vote_leverage_at_entry", 0.0) or 0.0)
        self.long_bull_vote_leverage_peak = float(
            saved.get("vote_leverage_peak", 0.0) or 0.0)
        if self.long_bull_governor_base_leverage <= 0:
            self.long_bull_governor_base_leverage = 1.0
        if self.long_bull_vote_leverage_at_entry <= 0:
            self.long_bull_vote_leverage_at_entry = self.long_bull_leverage
        self.long_bull_vote_leverage_peak = max(
            self.long_bull_vote_leverage_at_entry,
            self.long_bull_vote_leverage_peak,
            self.long_bull_leverage,
        )
        self.long_bull_vote_budget_at_entry = 0.0
        self.long_bull_vote_budget_peak = 0.0
        self.long_bull_sl = float(saved.get("sl", self.long_bull_entry - risk))
        self.long_bull_initial_sl = self.long_bull_entry - risk
        self.long_bull_tp1 = float(saved.get("tp1", 0.0))
        self.long_bull_tp = float(saved.get("tp", self.long_bull_entry + LONG_BULL_TP_R * risk))
        self.long_bull_tp1_hit = bool(saved.get("tp1_hit", False))
        self.long_bull_tp1_realized = float(saved.get("tp1_realized", 0.0))
        self.long_bull_recovery = bool(saved.get("recovery", False))
        self.long_bull_entry_time = float(saved.get("entry_time", time.time()))
        self.long_bull_bars_held = 0
        self.long_bull_regime_break_bars = 0
        self.long_bull_strat = "LONG_BULL"
        self.long_bull_slot_no = int(slot_no)
        self.long_bull_be_active = bool(saved.get("be_active", False))
        self.long_bull_trail_active = bool(saved.get("trail_active", False))
        slot = self.slots[int(slot_no)]
        slot.reserved_for = "LONG_ONLY"
        slot.occupied = False
        dash_logger.info(
            f"   Restored [SLOT-{slot.slot_no:02d} | LONG_BULL] | Size: {self.long_bull_size:.2f} SOL | "
            f"SL: ${self.long_bull_sl:.2f} | BE: {self.long_bull_be_active} | Trail: {self.long_bull_trail_active}"
        )
        return True

    async def update_account_balance(self):
        """Fetches total balance & free margin from Gate.io."""
        if self.dry_run:
            self.account_equity = 10000.0
            self.free_margin = 10000.0
            # Establish the return baseline in DRY too. Without it, stats
            # accumulated in DRY would be divided by a live balance captured
            # later, which can make Realized PnL% wildly wrong.
            if not self.start_equity_set and self.account_equity > 0:
                self.start_equity = self.account_equity
                self.start_equity_set = True
                self.start_margin = self.configured_start_margin()
                self.start_margin_set = self.start_margin > 0
            return
        try:
            balance = await self.exchange.fetch_balance({"settle": self.settle})
            usdt_bal = balance.get(self.settle.upper(), {})
            self.account_equity = float(usdt_bal.get("total", 0.0) or 10000.0)
            self.free_margin = float(usdt_bal.get("free", 0.0) or self.account_equity)
            if not self.start_equity_set and self.account_equity > 0:
                self.start_equity = self.account_equity
                self.start_equity_set = True
                self.start_margin = self.configured_start_margin()
                self.start_margin_set = self.start_margin > 0
                dash_logger.info(
                    f"📌 [BASELINE] Run starting capital set to ${self.start_equity:,.2f}; "
                    f"deployed margin baseline ${self.start_margin:,.2f}; "
                    f"all Realized PnL% will be measured against deployed margin.")
        except Exception as e:
            logger.error(f"Error updating balance: {e}")

    @staticmethod
    def _supertrend_trend(df: "pd.DataFrame", period: int, multiplier: float) -> int:
        """Return the last completed Supertrend direction: 1 bull, -1 bear, 0 warmup.

        Mirrors slot_engine_offline_testing.build_supertrend_filter so the live
        regime matches the backtest. Uses completed bars only (no lookahead).
        """
        try:
            high = df["high"].to_numpy(float)
            low = df["low"].to_numpy(float)
            close = df["close"].to_numpy(float)
            n = len(close)
            if n < int(period) + 2:
                return 0
            prev_close = np.r_[np.nan, close[:-1]]
            tr = np.nanmax(np.vstack([high - low,
                                      np.abs(high - prev_close),
                                      np.abs(low - prev_close)]), axis=0)
            atr = pd.Series(tr).rolling(int(period)).mean().to_numpy(float)
            mid = (high + low) / 2.0
            bu = mid + float(multiplier) * atr
            bl = mid - float(multiplier) * atr
            upper = bu.copy(); lower = bl.copy()
            trend = np.zeros(n, dtype=np.int8)
            for i in range(1, n):
                if not np.isfinite(atr[i]):
                    upper[i] = upper[i - 1]; lower[i] = lower[i - 1]; trend[i] = trend[i - 1]; continue
                if not np.isfinite(upper[i - 1]) or not np.isfinite(lower[i - 1]):
                    upper[i] = bu[i]; lower[i] = bl[i]
                    trend[i] = 1 if close[i] >= mid[i] else -1; continue
                upper[i] = (bu[i] if bu[i] < upper[i - 1] or close[i - 1] > upper[i - 1] else upper[i - 1])
                lower[i] = (bl[i] if bl[i] > lower[i - 1] or close[i - 1] < lower[i - 1] else lower[i - 1])
                if close[i] > upper[i - 1]:
                    trend[i] = 1
                elif close[i] < lower[i - 1]:
                    trend[i] = -1
                else:
                    trend[i] = trend[i - 1]
            return int(trend[-1])
        except Exception:
            return 0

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
                    ohlcv_4h = await self.exchange.fetch_ohlcv(self.market, "4h", limit=120)
                    self.cached_df_4h = pd.DataFrame(ohlcv_4h, columns=["timestamp", "open", "high", "low", "close", "volume"])
                # 2b. 12H OHLCV for the Supertrend regime (matches the backtest).
                if SUPERTREND_FILTER_ENABLED and (getattr(self, "cached_df_12h", None) is None
                        or (now - self.last_htf_update_time) >= 300.0):
                    try:
                        ohlcv_12h = await self.exchange.fetch_ohlcv(self.market, "12h", limit=80)
                        self.cached_df_12h = pd.DataFrame(ohlcv_12h, columns=["timestamp", "open", "high", "low", "close", "volume"])
                    except Exception:
                        self.cached_df_12h = None

                # 3. 1H OHLCV (every 60s)
                ohlcv_1h = await self.exchange.fetch_ohlcv(self.market, "1h", limit=120)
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
            self.macro_atr_1d = float(atr14_1d.iloc[-1]) if not pd.isna(atr14_1d.iloc[-1]) else 0.0
            atr_breaker_ok = bool(atr14_1d.iloc[-1] <= 1.25 * atr14_ma30_1d.iloc[-1]) if len(atr14_1d) >= 30 and not pd.isna(atr14_ma30_1d.iloc[-1]) else True
            self.d1_valid = bool(df_1d["close"].iloc[-1] <= ema20_1d.iloc[-1] * 1.015 and ema20_slope_1d <= 0.05 and atr_breaker_ok)

            # --- 4H INTERMEDIATE TREND ---
            ema20_4h = df_4h["close"].ewm(span=20, adjust=False).mean()
            ema50_4h = df_4h["close"].ewm(span=50, adjust=False).mean()
            ema20_slope_4h = float(ema20_4h.iloc[-1] - ema20_4h.iloc[-2]) if len(ema20_4h) >= 2 else 0.0
            self.h4_valid = bool(ema20_4h.iloc[-1] <= ema50_4h.iloc[-1] * 1.015 and ema20_slope_4h <= 0.02)
            tr_4h = pd.concat([df_4h["high"] - df_4h["low"], (df_4h["high"] - df_4h["close"].shift(1)).abs(), (df_4h["low"] - df_4h["close"].shift(1)).abs()], axis=1).max(axis=1)
            atr14_4h = tr_4h.rolling(14).mean()
            self.macro_atr_4h = float(atr14_4h.iloc[-1]) if not pd.isna(atr14_4h.iloc[-1]) else 0.0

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

            # Supertrend regime on completed 4H candles (ported from harness).
            _st_df = getattr(self, "cached_df_12h", None)
            if _st_df is None or len(_st_df) < SUPERTREND_PERIOD + 2:
                _st_df = df_4h
            if SUPERTREND_FILTER_ENABLED and _st_df is not None and len(_st_df) >= SUPERTREND_PERIOD + 2:
                self.supertrend_4h = self._supertrend_trend(
                    _st_df, SUPERTREND_PERIOD, SUPERTREND_MULTIPLIER)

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
            if adx_val < 18.0:
                safeguard_reasons.append(f"ADX Low ({adx_val:.1f} < 18)")
            if self.macro_atr_1h < 0.20:
                safeguard_reasons.append(f"ATR Compressed (${self.macro_atr_1h:.2f})")

            self.macro_regime_invalidation_reasons = regime_reasons
            self.macro_timing_safeguard_reasons = safeguard_reasons
            self.macro_hold_reasons = regime_reasons + safeguard_reasons
            self.macro_pass = len(self.macro_hold_reasons) == 0
            # RSI is a separate short-entry policy, not a macro-regime reason.
            # This lets 20-30 act as its own 1x probe band on both paths.
            self.update_rsi_short_policy(
                rsi_val,
                bool(self.short_entry_filter_ok(self.current_price)),
                bool(getattr(self, "funnel_pass_strict", False)),
                bool(getattr(self, "funnel_pass_relaxed", False)),
                latch=False,
            )
            # Bull regime for the fixed-1x long overlay: mirror of the short
            # macro ceiling, but requiring confirmation above trend and VWAP.
            ema20_4h_slope = float(ema20_4h.iloc[-1] - ema20_4h.iloc[-2]) if len(ema20_4h) >= 2 else 0.0
            self.bull_regime = bool(
                df_1d["close"].iloc[-1] >= ema20_1d.iloc[-1]
                and ema20_slope_1d > 0.0
                and ema20_4h.iloc[-1] >= ema50_4h.iloc[-1]
                and ema20_4h_slope > 0.0
                and df_1h["close"].iloc[-1] >= ema20_1h.iloc[-1]
                and ema20_1h.iloc[-1] >= ema50_1h.iloc[-1]
                and (self.rolling_vwap_24h <= 0 or self.current_price >= self.rolling_vwap_24h)
                and adx_val >= 18.0
                and self.macro_atr_1h >= 0.20
                and rsi_val <= 72.0
            )
            # Market state: 0 neutral/unknown, 1 trending, 2 consolidation.
            # ADX below CONSOL_ADX_MAX means no clear trend, i.e. the market
            # is ranging/consolidating. Both the 12-20 "no clear trend" band
            # and the dead zone below 12 count as consolidation (state 2).
            if adx_val >= CONSOL_ADX_MAX:
                self.market_state = 1   # trending
            else:
                self.market_state = 2   # consolidation / no clear trend
            self.macro_adx_1h = adx_val
        except Exception as e:
            logger.error(f"Error evaluating macro gates: {e}")
            self.macro_pass = False

    @staticmethod
    def render_micro_chart(candles, width: int = 12, label: str = "1H",
                           max_chars: int | None = None) -> str:
        """Return a compact, colored candle-emoji trend for completed candles.

        🟩 marks a green candle and 🟥 a red candle. Each emoji occupies two
        terminal cells, so fitting uses cell widths rather than string length.
        Display-only and never feeds signals.
        """
        rows = []
        for candle in list(candles)[-max(1, int(width)):]:
            try:
                if isinstance(candle, dict):
                    o = float(candle["open"])
                    h = float(candle["high"])
                    lo = float(candle["low"])
                    c = float(candle["close"])
                else:
                    values = list(candle)
                    start = 1 if len(values) >= 5 else 0
                    o = float(values[start])
                    h = float(values[start + 1])
                    lo = float(values[start + 2])
                    c = float(values[start + 3])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if all(np.isfinite(v) for v in (o, h, lo, c)):
                rows.append((o, h, lo, c))
        if not rows:
            return f"{label}: waiting for completed candles"
        high = max(r[1] for r in rows)
        low = min(r[2] for r in rows)
        first, last = rows[0][0], rows[-1][3]
        change = ((last / first - 1.0) * 100.0) if first else 0.0
        trend_color = C_GREEN if change >= 0 else C_RED
        arrow = "▲" if change >= 0 else "▼"

        def cells(text: str) -> int:
            plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", str(text))
            try:
                from wcwidth import wcswidth
                return max(0, wcswidth(plain))
            except ImportError:
                return len(plain)

        def make():
            count = len(rows)
            prefix = f"{label} {count}x{arrow}{change:+.1f}%"
            suffix = f" L${low:.2f} H${high:.2f} @${last:.2f}"
            bars = "".join(
                (C_GREEN if c >= o else C_RED) + ("🟩" if c >= o else "🟥") + C_RESET
                for o, _h, _l, c in rows)
            chart = (f"{trend_color}{prefix}{C_RESET} {bars}"
                     f"{C_GRAY}{suffix}{C_RESET}")
            return chart, prefix, suffix, bars

        chart, prefix, suffix, bars = make()
        if max_chars is not None:
            def fits(suffix_text: str) -> bool:
                return cells(prefix) + 1 + cells(bars) + cells(suffix_text) <= max_chars
            while rows and not fits(suffix):
                rows = rows[1:]
                chart, prefix, suffix, bars = make()
            if rows and not fits(suffix):
                short_suffix = f" @${last:.2f}"
                if fits(short_suffix):
                    suffix = short_suffix
                    chart = (f"{trend_color}{prefix}{C_RESET} {bars}"
                             f"{C_GRAY}{suffix}{C_RESET}")
            elif not rows:
                chart = prefix
        return chart

    def render_terminal_dashboard(self):
        """Renders the fixed 7-short + 1-long slot book and pluggable pool."""
        if os.getenv("V14_HEADLESS", "").lower() in ("1", "true", "yes"):
            return
        now = time.time()
        if (now - self.last_dash_time) < 1.0:
            return
        self.last_dash_time = now
        self.record_notional_peak(self.current_price)

        occupied_slots = [s for s in self.slots.values()
                          if s.occupied and not self.is_long_slot(s)]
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
        dash_logger.info(f"{C_BOLD}{C_CYAN}=== [SOVEREIGN {len(self.slots)}-SLOT DASHBOARD] {time.strftime('%Y-%m-%d %H:%M:%S')} | Version: {self.engine_version}{update_notice}{C_CYAN} | Build Date: {self.file_date_str} ==={C_RESET}")
        if self.macro_pass:
            macro_status_str = f"{C_GREEN}🟢 OPEN (1D, 4H, 1H Bearish & VWAP Ceiling OK){C_RESET}"
        elif getattr(self, "macro_timing_safeguard_reasons", []) and not getattr(self, "macro_regime_invalidation_reasons", []):
            macro_status_str = f"{C_YELLOW}⏸️ PULLBACK SAFEGUARD: {', '.join(self.macro_timing_safeguard_reasons[:2])}{C_RESET}"
        else:
            macro_status_str = f"{C_YELLOW}⏸️ FILTERED: {', '.join(self.macro_hold_reasons[:2])}{C_RESET}"
        vwap_diff_pct = ((self.current_price / self.rolling_vwap_24h - 1.0) * 100.0) if self.rolling_vwap_24h > 0 else 0.0
        vwap_col = C_GREEN if vwap_diff_pct <= 0.2 else C_YELLOW
        entry_gate = self.short_entry_gate_status(self.current_price)
        entry_gate_str = f"{C_GREEN}PASS{C_RESET}" if entry_gate["ok"] else f"{C_RED}BLOCK: {entry_gate['reason']}{C_RESET}"

        dash_logger.info(f"Asset: {self.market} | Price: ${self.current_price:.2f} | 24H VWAP: {vwap_col}${self.rolling_vwap_24h:.2f} ({vwap_diff_pct:+.2f}%){C_RESET} | 1H ATR: ${self.macro_atr_1h:.2f}")
        dash_logger.info(f"Macro Gate Status: {macro_status_str}")
        dash_logger.info(f"Short Entry Gate: {entry_gate_str} | ADX 1H: {self.macro_adx_1h:.1f} (band {SHORT_ADX_MIN:.0f}-{SHORT_ADX_MAX:.0f})")
        df_1h = getattr(self, "cached_df_1h", None)
        if df_1h is not None:
            candles = list(df_1h[["open", "high", "low", "close"]].itertuples(
                index=False, name=None))[-12:]
            dash_logger.info("  " + self.render_micro_chart(candles, label="1H"))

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
        daily_pct = (self.daily_realized_pnl / self.account_equity * 100.0
                     if self.account_equity > 0 else 0.0)

        # Broker Master Position
        short_sol_contracts = round(sum(s.size for s in occupied_slots), 2)
        long_sol_contracts = float(self.long_bull_size) if self.long_bull_active else 0.0
        total_sol_contracts = round(short_sol_contracts + long_sol_contracts, 2)
        # Notional is the exposure the position actually trades. Margin is only
        # the collateral Gate requires for that exposure (market is fixed 5x).
        total_entry_notional = self.current_portfolio_entry_notional()
        total_notional = self.current_portfolio_notional(self.current_price)
        total_used_margin = self.current_portfolio_margin()
        max_notional = self.portfolio_notional_limit()
        max_margin = max_notional / self.base_leverage
        notional_util_pct = (total_notional / max_notional * 100.0) if max_notional > 0 else 0.0
        margin_util_pct = (total_used_margin / max_margin * 100.0) if max_margin > 0 else 0.0
        notional_exposure_pct = (total_notional / (self.account_equity + 1e-9)) * 100.0
        effective_account_lev = total_notional / (self.account_equity + 1e-9)
        margin_used_pct = (total_used_margin / (self.account_equity + 1e-9)) * 100.0
        short_entry_notional = sum(self.slot_entry_notional(s) for s in occupied_slots)
        avg_short_entry = (short_entry_notional / (short_sol_contracts + 1e-9)) if short_sol_contracts > 0 else 0.0
        short_upnl = sum(
            (s.entry_price - self.current_price) * s.size
            - (s.entry_price * s.size) * MAKER_FEE_PCT      # entry notional fee
            - (self.current_price * s.size) * TAKER_FEE_PCT   # exit notional fee
            for s in occupied_slots)
        long_upnl = (
            (self.current_price - self.long_bull_entry) * self.long_bull_size
            - (self.long_bull_entry * self.long_bull_size) * MAKER_FEE_PCT   # entry notional fee
            - (self.current_price * self.long_bull_size) * TAKER_FEE_PCT       # exit notional fee
            if self.long_bull_active else 0.0)
        upnl_usd = short_upnl + long_upnl
        upnl_pct = (upnl_usd / (total_entry_notional + 1e-9)) * 100.0
        upnl_col = C_GREEN if upnl_usd >= 0 else C_RED

        # PnL% is measured against the starting deployed margin, not live
        # equity. On small accounts the whole slot book is levered margin, so
        # dividing by idle cash would overstate the return.
        rpnl = (self.account_equity - self.start_equity
                if self.start_equity_set and self.start_equity > 0 else
                self.total_realized_pnl)
        if self.start_margin_set and self.start_margin > 0:
            realized_pct = rpnl / self.start_margin * 100.0
            pnl_pct_str = f" ({realized_col}{realized_pct:+.2f}%{C_RESET} of start margin)"
            start_cap_str = f" | Start: ${self.start_equity:,.2f} | Margin: ${self.start_margin:,.2f}"
        elif self.start_equity_set and self.start_equity > 0:
            realized_pct = rpnl / self.start_equity * 100.0
            pnl_pct_str = f" ({realized_col}{realized_pct:+.2f}%{C_RESET} of start capital)"
            start_cap_str = f" | Start: ${self.start_equity:,.2f}"
        else:
            pnl_pct_str = ""
            start_cap_str = ""
        dash_logger.info(
            f"Capital: ${self.account_equity:,.2f}{start_cap_str} | RPNL: {realized_col}${rpnl:+,.2f}{C_RESET}{pnl_pct_str} (Today: {daily_col}${self.daily_realized_pnl:+,.2f} ({daily_pct:+.2f}%){C_RESET}) | "
            f"UPnL: {upnl_col}${upnl_usd:+,.2f} ({upnl_pct:+.2f}%){C_RESET} | Win Rate: {C_GREEN}{bot_wr_str}{C_RESET} ({self.total_win_trades}/{self.total_closed_trades})"
        )
        dash_logger.info(
            f"Risk In Play: {C_YELLOW}{total_risk_in_play*100:.1f}%{C_RESET} / {MAX_PORTFOLIO_RISK_PCT*100:.1f}% Max | "
            f"Active Slots: [{C_BOLD}{len(occupied_slots)} / {len(self.slots)}{C_RESET}]"
        )
        dash_logger.info(
            f"Exposure: Notional ${C_BOLD}{total_notional:,.2f}{C_RESET} "
            f"({notional_exposure_pct:.1f}% Equity | {effective_account_lev:.2f}x Effective) | "
            f"Margin ${C_BOLD}{total_used_margin:,.2f}{C_RESET} ({margin_used_pct:.1f}% Equity) | "
            f"Free Margin: ${self.free_margin:,.2f}"
        )
        notional_col = C_GREEN if notional_util_pct < 80.0 else (C_YELLOW if notional_util_pct < 100.0 else C_RED)
        dash_logger.info(
            f"Notional Monitor: {notional_col}{C_BOLD}{total_notional:,.2f}{C_RESET} / {max_notional:,.2f} "
            f"({notional_util_pct:.1f}% cap) | Peak: ${self.peak_notional:,.2f} "
            f"({self.peak_notional_utilization_pct:.1f}%, {self.peak_effective_leverage:.2f}x) | "
            f"Margin: {total_used_margin:,.2f} / {max_margin:,.2f} ({margin_util_pct:.1f}%) | "
            f"Peak Margin: {self.peak_margin:,.2f}"
        )
        dash_logger.info("--------------------------------------------------------------------------")

        # MASTER POSITION MONITOR
        if total_sol_contracts > 0:
            sl_notice = f"MASTER SL: ${self.master_stop_price:.2f} [Broker Soft]" if self.master_stop_price > 0 else "MASTER SL: Dynamic Safe"
            dash_logger.info(f"{C_BOLD}{C_YELLOW}------------------- [BROKER MASTER POSITION & SL MONITOR] ------------------{C_RESET}")
            dash_logger.info(
                f"  🛡️  BROKER GROSS EXPOSURE: {C_BOLD}{total_sol_contracts:.2f} SOL{C_RESET}"
                f" (short {short_sol_contracts:.2f} @ ${avg_short_entry:.2f}, long {long_sol_contracts:.2f} @ ${self.long_bull_entry:.2f}) | "
                f"Notional: ${total_notional:,.2f} ({notional_exposure_pct:.1f}% Equity, {effective_account_lev:.2f}x) | "
                f"Margin Used: ${total_used_margin:,.2f} ({margin_used_pct:.1f}% Equity) | "
                f"Mark: ${self.current_price:.2f} | PnL: {upnl_col}{upnl_pct:+.2f}% (${upnl_usd:+,.2f}){C_RESET} | {C_RED}{sl_notice}{C_RESET}"
            )

        # 10 PHYSICAL SLOTS LEDGER
        dash_logger.info(f"{C_BOLD}{C_CYAN}--------------------- [{len(self.slots)} PHYSICAL SLOTS STATUS] ---------------------{C_RESET}")
        for slot_no in sorted(self.slots):
            s = self.slots[slot_no]
            if self.is_long_slot(s):
                slot_badge = f"[SLOT-{s.slot_no:02d} | LONG ONLY 1x]"
                if self.long_bull_active and self.long_bull_slot_no == s.slot_no:
                    entry_notional = self.long_bull_size * self.long_bull_entry
                    slot_notional = self.long_bull_size * self.current_price
                    investor_margin = entry_notional / self.base_leverage
                    margin_pct = (investor_margin / (self.account_equity + 1e-9)) * 100.0
                    exposure_pct = (slot_notional / (self.account_equity + 1e-9)) * 100.0
                    unrealized = (self.current_price - self.long_bull_entry) * self.long_bull_size
                    pnl_pct = ((self.current_price / self.long_bull_entry - 1.0) * 100.0
                               if self.long_bull_entry > 0 else 0.0)
                    sl_dist = max(self.long_bull_entry - self.long_bull_sl, 1e-9)
                    r_mult = (self.current_price - self.long_bull_entry) / sl_dist
                    item_pnl_col = C_GREEN if unrealized >= 0 else C_RED
                    elapsed = (now - self.long_bull_entry_time) / 60.0
                    dash_logger.info(
                        f"  🟢 {C_MAGENTA}{slot_badge}{C_RESET} -> [LONG_BULL] {C_BOLD}Fixed 1x Long Overlay{C_RESET} | "
                        f"Share: {self.long_bull_size:.2f} SOL | Notional: ${slot_notional:,.2f} ({exposure_pct:.1f}% Equity) | "
                        f"Margin: ${investor_margin:,.2f} ({margin_pct:.1f}%) | "
                        f"PnL(Notional): {item_pnl_col}{pnl_pct:+.2f}% (${unrealized:+.2f}, {r_mult:+.2f}R){C_RESET} | "
                        f"SL: {C_RED}${self.long_bull_sl:.2f}{C_RESET} | TP: {C_GREEN}${self.long_bull_tp:.2f}{C_RESET} | Age: {elapsed:.1f}m"
                    )
                else:
                    dash_logger.info(
                        f"  ⚪ {C_GRAY}{slot_badge}{C_RESET} -> {C_GRAY}STANDBY LIQUID "
                        f"(Reserved for LONG ONLY | Budget: {s.budget_pct*100:.1f}% @ 1x | "
                        f"TP {LONG_BULL_TP_R:.1f}R){C_RESET}"
                    )
                continue
            applied_lev = float(getattr(s, "entry_lev", 0.0) or s.max_lev)
            slot_badge = f"[SLOT-{s.slot_no:02d} | {s.conviction} {applied_lev:.1f}x]"
            if s.occupied and s.active_strat_key:
                strat = self.strategy_pool[s.active_strat_key]
                elapsed = (now - s.entry_time) / 60.0
                unrealized = (s.entry_price - self.current_price) * s.size
                entry_notional = s.size * s.entry_price
                slot_notional = s.size * self.current_price
                # Exchange margin on Gate.io is divided by 5x market leverage (self.base_leverage)
                investor_margin = entry_notional / self.base_leverage
                margin_pct = (investor_margin / (self.account_equity + 1e-9)) * 100.0
                exposure_pct = (slot_notional / (self.account_equity + 1e-9)) * 100.0
                # PnL % is always on notional exposure, not on margin.
                pnl_pct = ((s.entry_price - self.current_price) / s.entry_price) * 100.0
                r_mult = (s.entry_price - self.current_price) / (s.sl_dist + 1e-9)
                item_pnl_col = C_GREEN if unrealized >= 0 else C_RED
                stage_str = f"{C_BOLD}{C_MAGENTA}{float(getattr(s, 'entry_lev', 0.0) or s.max_lev):.1f}x{C_RESET}"
                tp1_status = f"{C_GREEN}HIT{C_RESET}" if s.tp1_hit else f"${s.tp1_price:.2f}"

                dash_logger.info(
                    f"  🟢 {C_MAGENTA}{slot_badge}{C_RESET} -> [{strat.key:<14}] {C_BOLD}{strat.name:<21}{C_RESET} | {stage_str} | "
                    f"Share: {s.size:.2f} SOL | Notional: ${slot_notional:,.2f} ({exposure_pct:.1f}% Equity) | Margin: ${investor_margin:,.2f} ({margin_pct:.1f}%) | "
                    f"PnL(Notional): {item_pnl_col}{pnl_pct:+.2f}% (${unrealized:+.2f}, {r_mult:+.2f}R){C_RESET} | SL: {C_RED}${s.sl_price:.2f}{C_RESET} | TP1: {tp1_status} | TP2: {C_GREEN}${s.tp2_price:.2f}{C_RESET} | "
                    f"Live: {C_GREEN}WR {strat.live_win_rate:.1f}%{C_RESET} ({strat.live_win_trades}/{strat.live_closed_trades}) | 1Y: {C_CYAN}WR {strat.win_rate:.1f}%{C_RESET} | Conv: {C_MAGENTA}{s.conviction}{C_RESET} | Age: {elapsed:.1f}m"
                )
            else:
                dash_logger.info(
                    f"  ⚪ {C_GRAY}{slot_badge}{C_RESET} -> {C_GRAY}STANDBY LIQUID "
                    f"(Budget: {s.budget_pct*100:.1f}% @ {s.max_lev:.0f}x){C_RESET}"
                )

        # STRATEGY POOL PROXIMITY & SPECTRUM
        dash_logger.info(f"{C_BOLD}{C_BLUE}--------------------- [STRATEGY POOL SPECTRUM & WAITING] -------------------{C_RESET}")
        active_pool = [(key, strat) for key, strat in self.strategy_pool.items()
                       if strat.enabled]
        enabled_count = len(active_pool)
        disabled_count = len(self.strategy_pool) - enabled_count
        for key, strat in active_pool:
            if strat.in_position:
                continue
            if strat.is_paused:
                rem_h = max(0.1, (strat.paused_until - now) / 3600.0)
                safety_tag = f" {C_YELLOW}[⏸️ PAUSED {rem_h:.1f}h]{C_RESET}"
            elif strat.reduced:
                safety_tag = f" {C_CYAN}[🛡️ 1x PROBE]{C_RESET}"
            else:
                safety_tag = ""

            if strat.proximity_pct > 90.0:
                prox_str = f"{C_RED}⚠️ EXHAUST ({strat.proximity_pct:+.0f}%){C_RESET}"
            elif strat.proximity_pct >= 50.0:
                prox_str = f"{C_GREEN}{C_BOLD}🔥 STRIKE ({strat.proximity_pct:+.0f}%){C_RESET}"
            elif strat.proximity_pct >= 0.0:
                prox_str = f"{C_CYAN}📈 {strat.proximity_pct:+.1f}% approaching{C_RESET}"
            else:
                prox_str = f"{C_GRAY}⏳ {strat.proximity_pct:+.1f}% to Zone{C_RESET}"

            live_wr_str = f"{C_GREEN}Live WR: {strat.live_win_rate:.0f}% ({strat.live_win_trades}/{strat.live_closed_trades}){C_RESET}" if strat.live_closed_trades > 0 else f"{C_GRAY}Live WR: 0.0% (0/0){C_RESET}"
            wr_col = C_GREEN if strat.win_rate >= 60.0 else (C_CYAN if strat.win_rate >= 50.0 else C_WHITE)
            tier_tag = f"[T{strat.tier} Pool]"
            tier_col = self._visible_pad(f"{C_GRAY}{tier_tag}{C_RESET}", 10)
            key_col = self._visible_pad(f"[{key}]", 20)
            name_col = self._visible_pad(strat.name, 25)
            safety_col = self._visible_pad(safety_tag.strip(), 14)
            prox_col = self._visible_pad(prox_str, 28)
            dash_logger.info(
                f"  ⚪ {tier_col} {key_col} {name_col} {safety_col} | "
                f"{prox_col} | {live_wr_str} | 1Y: {wr_col}WR {strat.win_rate:.1f}%{C_RESET} "
                f"(DD -{strat.max_dd:.1f}%) | Freq: {strat.annual_trades if strat.annual_trades is not None else 'n/a'} "
                f"| Targets: +{strat.tp1_r}R/+{strat.tp2_r}R"
            )
        if disabled_count:
            dash_logger.info(f"  {C_GRAY}🚫 {disabled_count} disabled strategies hidden | Press [G] to manage the live pool{C_RESET}")

        if self.waiting_queue:
            q_strats = [item['strat'] for item in self.waiting_queue]
            dash_logger.info(f"📋 {C_YELLOW}[WAITING LIST QUEUE ({len(self.waiting_queue)})]{C_RESET}: {', '.join(q_strats)}")

        dash_logger.info("----------------------- [INTERACTIVE SHORTCUTS] -----------------------")
        dash_logger.info(f"  ⌨️  Close Slot: {C_CYAN}[1-7]{C_RESET} | Long: {C_CYAN}[L]{C_RESET}  |  Close Broker: {C_RED}{C_BOLD}[B] / [X]{C_RESET} (press 2x)  |  Clear Stats: {C_GREEN}{C_BOLD}[R]{C_RESET} / {C_GREEN}{C_BOLD}Ctrl+R{C_RESET} (press 2x)  |  Strategy Menu: {C_CYAN}{C_BOLD}[G]{C_RESET}")
        dash_logger.info(f"  ⌨️  Textual Board: {C_CYAN}{C_BOLD}[T]{C_RESET}  |  Live/Dry: {C_CYAN}{C_BOLD}[M]{C_RESET} / {C_CYAN}{C_BOLD}[D]{C_RESET}")
        dash_logger.info("==========================================================================")
        dash_logger.info("   V14 APEX SOVEREIGN MULTI-SLOT PORTFOLIO (REAL-TIME CONCURRENT ENGINE)  ")
        dash_logger.info(f"   Target: {self.market} | Mode: {'DRY RUN (Paper)' if self.dry_run else 'LIVE PRODUCTION'}")
        dash_logger.info(f"   Slots: {len(self.slots)} Sovereign Physical Slots | Pool: {enabled_count}/{len(self.strategy_pool)} enabled | Max Risk: {MAX_PORTFOLIO_RISK_PCT*100:.1f}%")
        dash_logger.info("==========================================================================")

    async def _exchange_stop_exists(self, order_id: str) -> bool:
        """Return True if a Gate.io price-triggered order is still open on the exchange.

        Used to detect a stale ``stop_order_id`` that survived in memory but
        was filled or cancelled on Gate.io (e.g. across a restart). A stale id
        must not be trusted, or a slot would run without a protective stop.
        """
        if not order_id or self.dry_run:
            return False
        try:
            o = await self.exchange.privateFuturesGetSettlePriceOrdersOrderId({
                "settle": self.settle, "order_id": str(order_id)})
            status = str(o.get("status") or "").lower()
            return status in ("open", "active", "triggered")
        except Exception:
            return False

    async def arm_slot_exchange_stop(self, slot: PhysicalSlot):
        """Places or updates an individual protective stop order on Gate.io for this slot.

        Only ONE conditional stop order exists at a time per slot. Before placing
        a new order, ALL existing conditional orders on the exchange are cancelled
        so redundant orders never stack up. Order IDs are tracked per slot.
        """
        if MASTER_STOP_ONLY:
            # Single-conditional mode: the master book stop protects every
            # slot. Do not place per-slot stops (they stack on Gate.io).
            return
        if self.is_long_slot(slot):
            await self.arm_long_exchange_stop()
            return
        if self.dry_run or slot.size < 0.1:
            return
        direction = str(getattr(slot, "direction", "short") or "").lower()
        if direction not in ("long", "short"):
            logger.error(f"[SAFETY] Refusing exchange stop for SLOT-{slot.slot_no:02d}: invalid direction {direction!r}")
            return
        target_sl = round(slot.sl_price, 2)
        target_qty = round(slot.size, 1)

        # Reconcile the native trigger book immediately before creating a new
        # stop. Saved slot state can legitimately have an empty id after a
        # restart, while the exchange still retains the old trigger. Keep all
        # currently owned ids and remove every other trigger first.
        try:
            keep_ids = self._tracked_conditional_order_ids()
            await self.cancel_all_price_orders(keep_ids=keep_ids)
        except Exception as e:
            logger.warning(f"Could not sweep stale triggers before SLOT-{slot.slot_no:02d} stop: {e}")

        # Skip if nothing changed (same stop price and qty already armed)
        # AND the order is still alive on the exchange. A stale saved id
        # (cancelled externally, or lost across a restart) must be re-armed
        # or the slot would run unprotected.
        if slot.stop_order_id and abs(slot.stop_armed_price - target_sl) < 0.02 and abs(slot.stop_armed_size - target_qty) < 0.05:
            if await self._exchange_stop_exists(slot.stop_order_id):
                return
            dash_logger.info(
                f"🔄 [SLOT-{slot.slot_no:02d}] Saved stop {slot.stop_order_id} "
                f"no longer on exchange; re-arming at ${target_sl:.2f}.")
            slot.stop_order_id = None
            slot.stop_armed_price = 0.0
            slot.stop_armed_size = 0.0

        # Cancel this specific slot's existing conditional order first
        # (avoids stacking multiple orders for the same slot)
        if slot.stop_order_id:
            try:
                await self.exchange.cancel_order(slot.stop_order_id, self.market, params={"trigger": True})
            except Exception:
                pass  # Order may already be filled/cancelled
            slot.stop_order_id = None

        _stop_side = "sell" if direction == "long" else "buy"
        try:
            order = await self.exchange.create_order(
                self.market,
                "market",
                _stop_side,
                target_qty,
                params={"stopLossPrice": target_sl, "reduceOnly": True,
                        "_copier_trade_id": f"slot:{slot.slot_no}"}
            )
            slot.stop_order_id = str(order.get("id"))
            slot.stop_armed_price = target_sl
            slot.stop_armed_size = target_qty
            live_ids = {str(o.get("id")) for o in await self.list_price_orders()}
            if not slot.stop_order_id or slot.stop_order_id not in live_ids:
                slot.stop_order_id = None
                slot.stop_armed_price = 0.0
                slot.stop_armed_size = 0.0
                self._set_safety_halt(f"SLOT-{slot.slot_no:02d} protective stop was not verified on exchange")
                return
            dash_logger.info(f"🛡️ [SLOT-{slot.slot_no:02d} EXCHANGE SL ARMED] Order {slot.stop_order_id} Trigger: ${target_sl:.2f} for {target_qty:.1f} SOL")
        except Exception as e:
            logger.warning(f"Could not arm exchange SL for SLOT-{slot.slot_no:02d}: {e}")

    async def arm_long_exchange_stop(self) -> None:
        """Protect the long-only slot with a sell-side conditional stop."""
        if MASTER_STOP_ONLY:
            # Single-conditional mode: only the master book stop exists on the
            # exchange. The long overlay is managed in software by the bot.
            return
        if self.dry_run or not self.long_bull_active or self.long_bull_size < 0.1:
            return
        target_sl = round(float(self.long_bull_sl), 2)
        target_qty = round(float(self.long_bull_size), 1)
        try:
            keep_ids = self._tracked_conditional_order_ids()
            await self.cancel_all_price_orders(keep_ids=keep_ids)
        except Exception as e:
            logger.warning(f"Could not sweep stale triggers before long stop: {e}")
        if (self.long_stop_order_id
                and abs(self.long_stop_armed_price - target_sl) < 0.02
                and abs(self.long_stop_armed_size - target_qty) < 0.05):
            if await self._exchange_stop_exists(self.long_stop_order_id):
                return
            dash_logger.info(
                "🔄 [LONG_BULL] Saved stop no longer on exchange; re-arming.")
            self.long_stop_order_id = None
            self.long_stop_armed_price = 0.0
            self.long_stop_armed_size = 0.0
        await self.cancel_long_exchange_stop()
        try:
            order = await self.exchange.create_order(
                self.market, "market", "sell", target_qty,
                params={"stopLossPrice": target_sl, "reduceOnly": True,
                        "_copier_trade_id": "long_bull"},
            )
            self.long_stop_order_id = str(order.get("id"))
            self.long_stop_armed_price = target_sl
            self.long_stop_armed_size = target_qty
            live_ids = {str(o.get("id")) for o in await self.list_price_orders()}
            if not self.long_stop_order_id or self.long_stop_order_id not in live_ids:
                self.long_stop_order_id = None
                self.long_stop_armed_price = 0.0
                self.long_stop_armed_size = 0.0
                self._set_safety_halt("long protective stop was not verified on exchange")
        except Exception as e:
            logger.warning(f"Could not arm long-only exchange SL: {e}")

    async def cancel_long_exchange_stop(self) -> None:
        if self.dry_run or not self.long_stop_order_id:
            self.long_stop_order_id = None
            self.long_stop_armed_price = 0.0
            self.long_stop_armed_size = 0.0
            return
        try:
            await self.exchange.cancel_order(self.long_stop_order_id, self.market,
                                             params={"trigger": True})
        except Exception:
            pass
        self.long_stop_order_id = None
        self.long_stop_armed_price = 0.0
        self.long_stop_armed_size = 0.0

    async def cancel_slot_exchange_stop(self, slot: PhysicalSlot):
        """Cancels this slot's individual exchange stop order."""
        if self.is_long_slot(slot):
            await self.cancel_long_exchange_stop()
            return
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

    async def count_conditional_orders(self) -> int:
        """Count all conditional stop orders currently open on the exchange."""
        if self.dry_run:
            return 0
        try:
            open_triggers = await self.exchange.fetch_open_orders(self.market)
            return len(open_triggers)
        except Exception as e:
            logger.warning(f"Could not fetch open orders for count: {e}")
            return 0

    def _conditional_stop_markets(self) -> list[str]:
        """Return every contract that can currently own a broker stop."""
        markets: list[str] = []
        for market in [getattr(self, "market", "")] + [
                str(slot.get("market", "") or "")
                for slot in (getattr(self, "sub_market_slots", {}) or {}).values()
                if isinstance(slot, dict)] + [
                str(row.get("market", "") or "")
                for row in (getattr(self, "conditional_order_ledger", {}) or {}).values()
                if isinstance(row, dict)]:
            clean = str(market or "").strip()
            if clean and clean not in markets:
                markets.append(clean)
        return markets

    @staticmethod
    def _gate_contract_id(exchange, market: str) -> str:
        clean = str(market or "").strip()
        if not clean:
            return ""
        try:
            spec = exchange.market(clean) if callable(
                getattr(exchange, "market", None)) else (
                    (getattr(exchange, "markets", {}) or {}).get(clean) or {})
            contract = str((spec or {}).get("id") or "")
            if contract:
                return contract
        except Exception:
            pass
        return clean.replace("/", "_").replace(":USDT", "")

    async def list_price_orders(
            self, markets: Iterable[str] | None = None) -> list:
        """List Gate.io price-triggered orders across MAIN and SUB contracts.

        Stop-loss orders created with ``stopLossPrice`` land in Gate.io's
        ``price_orders`` book, NOT the regular open-orders book. ccxt's
        ``fetch_open_orders``/``cancel_order`` do not see or cancel them, which
        is why they were stacking. This uses the native price-orders endpoint.
        Gate requires one contract per query, so the bot fans out across every
        contract that can currently own a conditional stop.
        """
        if self.dry_run:
            return []
        self.conditional_order_last_error = ""
        query_markets = list(markets) if markets is not None else (
            self._conditional_stop_markets())
        if not query_markets:
            query_markets = [str(getattr(self, "market", "") or "")]
        orders: list = []
        seen: set[str] = set()
        errors: list[str] = []
        for market in dict.fromkeys(str(m or "").strip() for m in query_markets):
            if not market:
                continue
            contract = self._gate_contract_id(self.exchange, market)
            if not contract:
                errors.append(f"{market}: missing Gate contract id")
                continue
            try:
                resp = await self.exchange.privateFuturesGetSettlePriceOrders({
                    "settle": self.settle,
                    "contract": contract,
                    "status": "open",
                })
            except Exception as e:
                errors.append(f"{market}: {e}")
                continue
            for raw_order in resp or []:
                if not isinstance(raw_order, dict):
                    continue
                order = dict(raw_order)
                order.setdefault("_v14_market", market)
                oid = str(order.get("id") or order.get("id_string") or "")
                if oid and oid in seen:
                    continue
                if oid:
                    seen.add(oid)
                orders.append(order)
        if errors:
            self.conditional_order_last_error = "; ".join(errors)
            logger.warning(
                "Could not list Gate price orders across all stops: %s",
                self.conditional_order_last_error)
        return orders

    def _tracked_conditional_order_ids(self) -> set[str]:
        """Return every broker stop id currently owned by MAIN or SUB."""
        tracked: set[str] = set()
        if getattr(self, "master_stop_order_id", None):
            tracked.add(str(self.master_stop_order_id))
        if getattr(self, "long_stop_order_id", None):
            tracked.add(str(self.long_stop_order_id))
        for slot in (getattr(self, "slots", {}) or {}).values():
            order_id = getattr(slot, "stop_order_id", None)
            if order_id:
                tracked.add(str(order_id))
        for slot in (getattr(self, "sub_market_slots", {}) or {}).values():
            if not isinstance(slot, dict):
                continue
            order_id = slot.get("stop_order_id")
            if order_id:
                tracked.add(str(order_id))
        tracked.discard("")
        tracked.discard("None")
        return tracked

    def _conditional_order_owner(self, order_id: str) -> str:
        order_id = str(order_id)
        master_stop_id = getattr(self, "master_stop_order_id", None)
        long_stop_id = getattr(self, "long_stop_order_id", None)
        if master_stop_id and str(master_stop_id) == order_id:
            return "MASTER"
        if long_stop_id and str(long_stop_id) == order_id:
            return "LONG_BULL"
        for slot in (getattr(self, "slots", {}) or {}).values():
            if getattr(slot, "stop_order_id", None) and str(slot.stop_order_id) == order_id:
                return f"SLOT-{slot.slot_no:02d}"
        for slot_no, slot in (getattr(self, "sub_market_slots", {}) or {}).items():
            if (isinstance(slot, dict) and slot.get("stop_order_id")
                    and str(slot.get("stop_order_id")) == order_id):
                return f"SUB-{int(slot_no)}"
        return "UNTRACKED"

    async def sync_conditional_order_ledger(self) -> list[dict]:
        """Reconcile live Gate price orders with persistent id ownership."""
        if self.dry_run:
            return []
        orders = await self.list_price_orders()
        if self.conditional_order_last_error:
            return list(self.conditional_order_ledger.values())
        now = time.time()
        seen = set()
        for order in orders:
            order_id = str(order.get("id") or order.get("id_string") or "")
            if not order_id:
                continue
            seen.add(order_id)
            trigger = order.get("trigger") or {}
            initial = order.get("initial") or {}
            row = self.conditional_order_ledger.setdefault(order_id, {})
            row.update({
                "id": order_id,
                "owner": self._conditional_order_owner(order_id),
                "status": str(order.get("status") or "open"),
                "direction": str(order.get("direction") or ""),
                "position_mode": str(order.get("position_mode") or ""),
                "trigger_price": float(trigger.get("price") or 0.0),
                "amount": float(initial.get("amount") or initial.get("size") or 0.0),
                "reduce_only": bool(initial.get("is_reduce_only", False)),
                "market": str(order.get("_v14_market") or row.get("market") or ""),
                "created_at": float(order.get("create_time") or row.get("created_at") or 0.0),
                "last_seen": now,
                "raw_status": order.get("status"),
            })
        # Reconcile IDs that disappear from the open book so filled/cancelled
        # rows do not remain in the tracker as stale active orders.
        for order_id, row in list(self.conditional_order_ledger.items()):
            if order_id in seen or row.get("status") not in ("open", "active"):
                # Drop finished/stale entries so the ledger doesn't grow forever.
                if row.get("status") in (
                    "finished", "triggered", "canceled", "cancelled",
                    "expired", "failed", "missing",
                ):
                    del self.conditional_order_ledger[order_id]
                continue
            try:
                detail = await self.exchange.privateFuturesGetSettlePriceOrdersOrderId({
                    "settle": self.settle, "order_id": order_id})
                status = str(detail.get("status") or "missing")
            except Exception:
                status = "missing"
            row["status"] = status
            row["last_checked"] = now
            # Remove confirmed-finished orders from the ledger.
            if status in (
                "finished", "triggered", "canceled", "cancelled",
                "expired", "failed",
            ):
                del self.conditional_order_ledger[order_id]
        self.conditional_order_count = len(orders)
        # Persist the reconciled open-book snapshot for the tracker.
        self.save_statistics()
        return list(self.conditional_order_ledger.values())

    async def cancel_price_order(self, order_id) -> bool:
        """Cancel a single Gate.io price-triggered order by id."""
        if self.dry_run or not order_id:
            return False
        try:
            await self.exchange.privateFuturesDeleteSettlePriceOrdersOrderId({
                "settle": self.settle,
                "order_id": str(order_id),
            })
            await self._mirror_master_cancel(str(order_id), self.market,
                                             {"trigger": True})
            return True
        except Exception as e:
            self.conditional_order_last_error = str(e)
            logger.warning(f"Could not cancel price order {order_id}: {e}")
            return False

    async def cancel_all_price_orders(self, keep_ids=()) -> int:
        """Cancel every open Gate.io price-triggered order except ``keep_ids``."""
        if self.dry_run:
            return 0
        keep = {str(x) for x in keep_ids if x}
        cancelled = 0
        for o in await self.list_price_orders():
            o_id = str(o.get("id") or "")
            if not o_id or o_id in keep:
                continue
            if await self.cancel_price_order(o_id):
                cancelled += 1
                dash_logger.info(f"🧹 Cancelled stacked price order {o_id} on Gate.io.")
        return cancelled

    async def refresh_conditional_order_count(self) -> int:
        """Refresh and cache the live conditional-order count for the dashboard."""
        if self.dry_run:
            self.conditional_order_count = 0
            return 0
        price_orders = await self.list_price_orders()
        regular = 0
        try:
            regular = len(await self.exchange.fetch_open_orders(self.market))
        except Exception:
            regular = 0
        self.conditional_order_count = len(price_orders) + regular
        return self.conditional_order_count

    async def _rearm_or_cancel_untracked_price_order(self, order_id: str) -> None:
        """Classify a live conditional order the bot is not currently tracking.

        If the order is recorded in ``conditional_order_ledger`` as owned by an
        occupied slot, re-arm that slot's protective stop instead of cancelling
        (the id survived a restart but was dropped from memory). Otherwise the
        order is a true orphan and is cancelled.
        """
        row = self.conditional_order_ledger.get(str(order_id), {}) or {}
        owner = str(row.get("owner", "") or "")
        slot_no = None
        if owner.startswith("SLOT-"):
            try:
                slot_no = int(owner.split("-", 1)[1])
            except ValueError:
                slot_no = None
        if slot_no is not None:
            slot = self.slots.get(slot_no)
            if slot is not None and slot.occupied and slot.size > 0:
                dash_logger.info(
                    f"🔁 [ORDER MATCH] Price order {order_id} is owned by "
                    f"[SLOT-{slot_no:02d} | {slot.active_strat_key}]; re-arming "
                    f"slot stop instead of cancelling.")
                await self.arm_slot_exchange_stop(slot)
                return
        if owner.startswith("SUB-"):
            try:
                sub_slot_no = int(owner.split("-", 1)[1])
            except ValueError:
                sub_slot_no = None
            if sub_slot_no is not None:
                slot = (getattr(self, "sub_market_slots", {}) or {}).get(sub_slot_no)
                arm_sub_stop = getattr(self, "_arm_sub_market_stop", None)
                if (isinstance(slot, dict) and slot.get("status") == "open"
                        and float(slot.get("size", 0.0) or 0.0) > 0
                        and not bool(slot.get("paper", False))
                        and callable(arm_sub_stop)):
                    dash_logger.info(
                        f"🔁 [ORDER MATCH] Price order {order_id} is owned by "
                        f"[SUB-{sub_slot_no}]; re-arming SUB stop instead of "
                        "cancelling.")
                    await arm_sub_stop(sub_slot_no)
                    return
        # True orphan: no active slot claims it.
        await self.cancel_price_order(order_id)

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
            if (not getattr(self, "trade_setup_ready", False)
                    and (not self.dry_run or self.copy_paper_signals)):
                await self._retry_live_setup()
            conditional_protection_ok = True
            try:
                await self.sync_conditional_order_ledger()
            except Exception as e:
                logger.warning(f"Conditional order ledger sync: {e}")
            # 3a. Safety sweep: if Gate.io has more price-triggered orders than
            # the bot is tracking, stale stops are stacking. Cancel every price
            # order that is not one of our currently-tracked stop ids.
            try:
                open_price_orders = await self.list_price_orders()
                if self.conditional_order_last_error:
                    conditional_protection_ok = False
                    self._set_safety_halt(
                        f"unable to verify Gate conditional orders: {self.conditional_order_last_error}")
                    open_price_orders = []
                tracked_ids = self._tracked_conditional_order_ids()
                extras = [str(o.get("id")) for o in open_price_orders
                          if str(o.get("id")) not in tracked_ids]
                # Fail closed: every live conditional order must belong to a
                # currently active slot/overlay. Untracked orders are stale
                # and can otherwise stack after restarts or partial fills.
                if extras or len(open_price_orders) > len(tracked_ids):
                    dash_logger.info(
                        f"🧹 [ORDER HYGIENE] {len(open_price_orders)} price orders open "
                        f"(tracked {len(tracked_ids)}); reconciling {len(extras)} untracked.")
                    for o_id in extras:
                        await self._rearm_or_cancel_untracked_price_order(o_id)
                    if not HEDGE_MODE:
                        await self.rearm_exchange_master_stop_loss()
                if not self.conditional_order_last_error and not MASTER_STOP_ONLY:
                    open_ids = {str(o.get("id")) for o in open_price_orders}
                    unprotected = [s for s in self.slots.values()
                                   if s.occupied and s.size > 0
                                   and not self.is_long_slot(s)
                                   and (not s.stop_order_id or str(s.stop_order_id) not in open_ids)]
                    if unprotected:
                        conditional_protection_ok = False
                        self._set_safety_halt(
                            "missing broker stop for " + ", ".join(
                                f"SLOT-{s.slot_no:02d}" for s in unprotected))
                        for slot in unprotected:
                            await self.arm_slot_exchange_stop(slot)
                    if (self.long_bull_active and self.long_bull_size >= 0.1
                            and (not self.long_stop_order_id
                                 or str(self.long_stop_order_id) not in open_ids)):
                        conditional_protection_ok = False
                        self._set_safety_halt("missing broker stop for LONG hedge")
                        await self.arm_long_exchange_stop()
                arm_sub_stop = getattr(self, "_arm_sub_market_stop", None)
                if callable(arm_sub_stop) and not self.conditional_order_last_error:
                    open_ids = {str(o.get("id")) for o in open_price_orders}
                    sub_unprotected = []
                    for sub_no, sub_slot in (getattr(
                            self, "sub_market_slots", {}) or {}).items():
                        if not isinstance(sub_slot, dict):
                            continue
                        if (sub_slot.get("status") != "open"
                                or bool(sub_slot.get("paper", False))
                                or float(sub_slot.get("size", 0.0) or 0.0) <= 0):
                            continue
                        stop_id = str(sub_slot.get("stop_order_id") or "")
                        if not stop_id or stop_id not in open_ids:
                            sub_unprotected.append((int(sub_no), sub_slot))
                    failed_sub = []
                    for sub_no, _sub_slot in sub_unprotected:
                        if await arm_sub_stop(sub_no):
                            dash_logger.info(
                                f"🛡️ [SUB STOP REPAIR] SUB-{sub_no} broker "
                                "stop re-armed.")
                        else:
                            failed_sub.append(sub_no)
                    if failed_sub:
                        conditional_protection_ok = False
                        self._set_safety_halt(
                            "missing broker stop for " + ", ".join(
                                f"SUB-{slot_no}" for slot_no in failed_sub))
            except Exception as e:
                conditional_protection_ok = False
                self._set_safety_halt(f"conditional-order safety check failed: {e}")
                logger.warning(f"Conditional order hygiene sweep: {e}")
            occupied_slots = [s for s in self.slots.values()
                              if s.occupied and s.size > 0 and not self.is_long_slot(s)]
            try:
                live_contracts = await self._position_snapshot()
                tracked_contracts = {"long": 0.0, "short": 0.0}
                for slot in occupied_slots:
                    side = str(getattr(slot, "direction", "short")).lower()
                    if side in tracked_contracts:
                        tracked_contracts[side] += max(0.0, float(slot.size))
                if occupied_slots:
                    if HEDGE_MODE:
                        empty_slots = [s for s in occupied_slots
                                       if live_contracts.get(str(getattr(s, "direction", "short")).lower(), 0.0) <= 0.01]
                    else:
                        empty_slots = occupied_slots if live_contracts["short"] <= 0 else []
                    # A partial/manual exchange reduction is unsafe to assign
                    # to an arbitrary slot. Halt new entries until an operator
                    # or a later full reconciliation resolves the mismatch.
                    for side in ("long", "short"):
                        if (tracked_contracts[side] > 0.01
                                and live_contracts[side] + 0.05 < tracked_contracts[side]):
                            self._set_safety_halt(
                                f"{side} exchange qty {live_contracts[side]:.1f} "
                                f"below tracked slot qty {tracked_contracts[side]:.1f}")
                    if empty_slots:
                        dash_logger.info("ℹ️  [POSITION RECONCILIATION] Gate.io has 0 open contracts. Clearing finished slots...")
                        for s in list(empty_slots):
                            await self.close_slot(s, reason="EXCHANGE_FLATTENED")
                        if not HEDGE_MODE:
                            await self.rearm_exchange_master_stop_loss()
                        # Recompute tracked size after freeing stale slots so the
                        # safety halt clears this cycle instead of latching on.
                        tracked_contracts = {"long": 0.0, "short": 0.0}
                        for slot in self.slots.values():
                            if (slot.occupied and slot.size > 0
                                    and not self.is_long_slot(slot)):
                                side = str(getattr(slot, "direction", "short")).lower()
                                if side in tracked_contracts:
                                    tracked_contracts[side] += max(0.0, float(slot.size))
                if (conditional_protection_ok
                        and all(live_contracts[s] + 0.05 >= tracked_contracts[s]
                                for s in ("long", "short"))):
                    self._clear_safety_halt()
            except Exception as e:
                logger.warning(f"Position reconciliation check: {e}")

    async def rearm_exchange_master_stop_loss(self):
        """Maintains native exchange-side conditional Stop Loss order on Gate.io."""
        if HEDGE_MODE:
            # A single buy-side master stop is unsafe with simultaneous long
            # and short positions. Hedge mode uses one side-aware stop per slot.
            if self.master_stop_order_id and not self.dry_run:
                try:
                    await self.cancel_price_order(self.master_stop_order_id)
                except Exception:
                    pass
            self.master_stop_order_id = None
            self.master_stop_price = 0.0
            return
        occupied_slots = [s for s in self.slots.values()
                          if s.occupied and s.size > 0
                          and not self.is_long_slot(s) and s.active_strat_key != "LONG_BULL"]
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
            # Price unchanged, but the order may have been cancelled externally
            # (manual cleanup, exchange). Only skip if a tracked stop still
            # exists in the live price-orders book.
            if not self.dry_run:
                live_ids = {str(o.get("id")) for o in await self.list_price_orders()}
                if (self.master_stop_order_id
                        and str(self.master_stop_order_id) in live_ids
                        and len(live_ids) == 1):
                    return
                # Order is gone: fall through and re-arm below.
            else:
                return

        self.master_stop_price = emergency_ceiling
        if self.dry_run or total_position_size < 0.1:
            return

        try:
            # Serialise rearm so concurrent callers cannot both cancel-then-add
            # and leave two orders behind.
            if getattr(self, "_rearm_lock", None) is None:
                self._rearm_lock = asyncio.Lock()
            async with self._rearm_lock:
                live_ids = {str(o.get("id")) for o in await self.list_price_orders()}
                # Cancel the previously-tracked master and any stray extras.
                keep = str(self.master_stop_order_id) if self.master_stop_order_id else ""
                for o_id in list(live_ids):
                    if o_id != keep:
                        await self.cancel_price_order(o_id)
                if keep and keep in live_ids:
                    # A valid master already exists; just record and return.
                    dash_logger.info(
                        f"🛡️ [MASTER SL OK] Order {keep} @ ${self.master_stop_price:.2f}")
                    return
                if keep:
                    await self.cancel_price_order(keep)

                order = await self.exchange.create_order(
                    self.market,
                    "market",
                    "buy",
                    total_position_size,
                    params={"stopLossPrice": self.master_stop_price, "reduceOnly": True,
                            "_copier_trade_id": "__aggregate_short__"}
                )
                self.master_stop_order_id = order.get("id")
                dash_logger.info(f"🛡️ [GATE.IO CONDITIONAL SL ARMED] Order {self.master_stop_order_id} Trigger: ${self.master_stop_price:.2f} for {total_position_size:.1f} SOL")
        except Exception as e:
            logger.error(f"Failed to arm exchange Master Stop Loss: {e}")

    def _main_vote_resize_target_qty(self, slot: PhysicalSlot,
                                     price: float,
                                     reference_qty: Optional[float] = None) -> float:
        """Return the MAIN quantity for the vote-boosted effective leverage."""
        current = max(0.0, float(getattr(slot, "size", 0.0) or 0.0))
        if reference_qty is not None:
            current = max(0.0, float(reference_qty or 0.0))
        anchor = (float(getattr(slot, "ladder_anchor_price", 0.0) or 0.0)
                  or float(getattr(slot, "entry_price", 0.0) or 0.0)
                  or float(price or 0.0))
        if anchor <= 0:
            return current
        direction = str(getattr(slot, "direction", "short") or "short").lower()
        ceiling = max(1.0, float(
            getattr(slot, "entry_cap", 0.0)
            or getattr(slot, "max_lev", 1.0) or 1.0))
        base_lev = float(
            getattr(slot, "governor_base_leverage", 0.0)
            or getattr(slot, "vote_governor_leverage", 0.0) or 0.0)
        if base_lev <= 0:
            base_lev = min(
                ceiling,
                max(1.0, float(getattr(slot, "entry_lev", 0.0) or 1.0)),
            )
        vote_lev = self.vote_boosted_leverage(direction, base_lev, ceiling)
        allocated_margin = float(
            getattr(slot, "allocated_margin", 0.0) or 0.0)
        if allocated_margin <= 0:
            allocated_margin = max(
                float(getattr(self, "account_equity", 0.0) or 0.0)
                * float(getattr(slot, "budget_pct", 0.0) or 0.0),
                0.0,
            )
        if allocated_margin <= 0:
            return current
        raw_qty = (allocated_margin * vote_lev) / (anchor + 1e-9)
        target_qty = round(max(0.1, raw_qty), 1)

        # Safety ceilings never enlarge a position; they may only trim a
        # vote-driven increase.
        sl_dist = max(0.0, float(getattr(slot, "sl_dist", 0.0) or 0.0))
        equity = max(0.0, float(getattr(self, "account_equity", 0.0) or 0.0))
        if target_qty > current and sl_dist > 0 and equity > 0:
            risk_qty = (equity * MAX_TRADE_RISK_PCT) / sl_dist
            risk_qty = max(0.1, np.floor(risk_qty * 10.0) / 10.0)
            target_qty = min(target_qty, float(risk_qty))

        mark_price = float(price or anchor)
        if target_qty > current and mark_price > 0:
            try:
                if self.max_slot_notional_pct > 0:
                    slot_cap_qty = np.floor(
                        self.slot_notional_limit() / mark_price * 10.0) / 10.0
                    target_qty = min(target_qty, float(max(0.1, slot_cap_qty)))
                if self.max_portfolio_notional_pct > 0:
                    other = max(0.0, self.current_portfolio_notional(mark_price)
                                - self.slot_mark_notional(slot, mark_price))
                    available = max(0.0, self.portfolio_notional_limit() - other)
                    port_cap_qty = np.floor(
                        available / mark_price * 10.0) / 10.0
                    target_qty = min(target_qty, float(max(0.1, port_cap_qty)))
            except Exception:
                pass
        return round(max(0.1, target_qty), 1)

    def _vote_resize_strategy_in_range(self, strat_key: str) -> bool:
        """Return True while a lease's strategy stays inside its range.

        A proximity above 100% means the strategy has run past its reaction
        range, so vote-driven budget growth is frozen (never reduced here).
        A missing reading (-100 sentinel) or unknown strategy stays permissive.
        """
        key = str(strat_key or "").strip()
        if not key:
            return True
        strat = (getattr(self, "strategy_pool", {}) or {}).get(key)
        if strat is None:
            return True
        try:
            prox = float(getattr(strat, "proximity_pct", -100.0))
        except (TypeError, ValueError):
            return True
        if not math.isfinite(prox) or prox <= -100.0:
            return True
        return prox <= 100.0

    def _resize_main_ladder_for_vote(
            self, slot: PhysicalSlot, target_qty: float, price: float,
            current_leverage: float, now: float) -> tuple[bool, float]:
        """Expand an active market ladder with vote-boosted leverage."""
        slot_no = int(slot.slot_no)
        direction = str(getattr(slot, "direction", "short") or "short").lower()
        is_long = direction == "long"
        anchor = (float(getattr(slot, "ladder_anchor_price", 0.0) or 0.0)
                  or float(getattr(slot, "entry_price", 0.0) or 0.0)
                  or float(price or 0.0))
        if anchor <= 0:
            return False, 0.0

        constraints = self._ladder_market_constraints(anchor)
        qty_step = float(constraints["qty_step"])
        price_tick = float(constraints["price_tick"])
        contract_size = float(constraints["contract_size"])
        min_rung_lots = int(constraints["min_rung_lots"])
        if qty_step <= 0 or min_rung_lots <= 0:
            return False, 0.0
        allocated_margin = float(
            getattr(slot, "allocated_margin", 0.0) or 0.0)
        if allocated_margin <= 0:
            allocated_margin = max(
                float(getattr(self, "account_equity", 0.0) or 0.0)
                * float(getattr(slot, "budget_pct", 0.0) or 0.0),
                0.0,
            )
        if allocated_margin <= 0:
            return False, 0.0

        lower = float(getattr(slot, "ladder_lower_band", 0.0) or 0.0)
        upper = float(getattr(slot, "ladder_upper_band", 0.0) or 0.0)
        if lower <= 0 or upper <= 0:
            lower, upper = entry_ladder_band_prices(
                anchor, direction, LADDER_ENTRY_LOWER_BAND_PCT,
                LADDER_ENTRY_UPPER_BAND_PCT)

        raw_rungs = [dict(rung) for rung in
                     self.ladder_rungs.get(slot_no, []) if isinstance(rung, dict)]
        if not raw_rungs and float(getattr(slot, "size", 0.0) or 0.0) > 0:
            fill_price = float(getattr(slot, "entry_price", 0.0) or 0.0) or anchor
            fill_size = float(getattr(slot, "size", 0.0) or 0.0)
            raw_rungs = [{
                "idx": 0,
                "price": fill_price,
                "size": fill_size,
                "notional": round(fill_size * fill_price * contract_size, 2),
                "margin": round(
                    fill_size * fill_price
                    / max(float(getattr(self, "base_leverage", 5.0) or 5.0), 1.0),
                    4),
                "order_id": None,
                "mode": "market",
                "filled": True,
                "filled_at": float(getattr(slot, "entry_time", 0.0) or 0.0),
                "filled_price": fill_price,
                "filled_size": fill_size,
                "placed_at": float(getattr(slot, "entry_time", 0.0) or 0.0),
                "contract_size": contract_size,
            }]

        filled_rungs = [r for r in raw_rungs if r.get("filled", False)]
        pending_rungs = [r for r in raw_rungs if not r.get("filled", False)]
        filled_qty = sum(
            float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            for r in filled_rungs)
        old_pending_qty = sum(
            float(r.get("size", 0.0) or 0.0) for r in pending_rungs)
        old_planned_qty = round(filled_qty + old_pending_qty, 10)
        old_count = len(raw_rungs)

        preferred_count = max(1, int(LADDER_ENTRY_COUNT))
        grid, lower, upper = self._ladder_rung_prices(
            anchor, direction, preferred_count, 0.0, 0.0, lower, upper,
            LADDER_ENTRY_MIN_STEP_PCT, price_tick=price_tick)
        band_width = abs(float(upper) - float(lower))
        min_step_price = max(
            anchor * LADDER_ENTRY_MIN_STEP_PCT / 100.0,
            price_tick, 1e-9)
        full_max_by_price = max(
            1, int(math.floor(band_width / min_step_price + 1e-9)) + 1)

        unit_notional = max(anchor * contract_size * qty_step, 1e-9)
        target_lots = max(
            0, int(math.floor(float(target_qty) / qty_step + 1e-9)))
        filled_lots = max(
            0, int(math.floor(filled_qty / qty_step + 1e-9)))
        filled_notional = sum(
            float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            * float(r.get("filled_price", 0.0) or r.get("price", 0.0) or 0.0)
            * contract_size
            for r in filled_rungs)
        budget_notional = (
            allocated_margin * max(1.0, float(current_leverage)))
        remaining_budget_lots = max(0, int(math.floor(
            max(0.0, budget_notional - filled_notional)
            / unit_notional + 1e-9)))
        pending_target_lots = max(0, target_lots - filled_lots)
        pending_lots = min(pending_target_lots, remaining_budget_lots)
        max_by_budget_total = (
            len(filled_rungs) + pending_lots // min_rung_lots)
        old_max_chunks = int(getattr(slot, "ladder_max_chunks", 0) or 0)
        new_max_chunks = max(
            old_max_chunks,
            len(filled_rungs),
            min(preferred_count, max_by_budget_total, full_max_by_price),
        )
        max_changed = old_max_chunks != new_max_chunks
        slot.ladder_max_chunks = new_max_chunks
        if new_max_chunks <= 0:
            return max_changed, old_planned_qty

        min_gap = max(
            float(price) * LADDER_ENTRY_MIN_STEP_PCT / 100.0,
            price_tick, 1e-9)
        taken_prices = [float(r.get("price", 0.0) or 0.0) for r in raw_rungs]
        eligible_prices: list[float] = []
        for grid_price in grid:
            if any(abs(grid_price - seen) < 1e-9 for seen in taken_prices):
                continue
            if is_long:
                if grid_price > float(price) - min_gap + 1e-9:
                    continue
            elif grid_price < float(price) + min_gap - 1e-9:
                continue
            eligible_prices.append(float(grid_price))
        if not is_long:
            eligible_prices.sort()
        else:
            eligible_prices.sort(reverse=True)

        max_pending_count = max(
            0, new_max_chunks - len(filled_rungs))
        max_pending_by_budget = pending_lots // min_rung_lots
        max_pending_by_price = len(pending_rungs) + len(eligible_prices)
        desired_pending_count = min(
            max_pending_count, max_pending_by_budget, max_pending_by_price)
        if (desired_pending_count < len(pending_rungs)
                or desired_pending_count <= 0):
            return max_changed, old_planned_qty

        add_count = desired_pending_count - len(pending_rungs)
        new_prices = eligible_prices[:add_count]
        if len(new_prices) < add_count:
            return max_changed, old_planned_qty

        pending_all = list(pending_rungs)
        for new_price in new_prices:
            pending_all.append({
                "idx": 0,
                "price": round(float(new_price), 8),
                "size": 0.0,
                "notional": 0.0,
                "margin": 0.0,
                "order_id": None,
                "mode": "market",
                "filled": False,
                "filled_at": 0.0,
                "filled_price": 0.0,
                "filled_size": 0.0,
                "placed_at": now,
                "contract_size": contract_size,
            })

        pending_all.sort(
            key=lambda r: float(r.get("price", 0.0) or 0.0),
            reverse=is_long)
        base_lots, extra_lots = divmod(pending_lots, len(pending_all))
        if base_lots < min_rung_lots:
            return max_changed, old_planned_qty
        for idx, rung in enumerate(pending_all):
            lots = base_lots + (1 if idx < extra_lots else 0)
            rung_qty = round(lots * qty_step, 10)
            rung_price = float(rung.get("price", 0.0) or 0.0)
            rung_notional = round(
                rung_qty * rung_price * contract_size, 2)
            rung["size"] = rung_qty
            rung["notional"] = rung_notional
            rung["margin"] = round(
                rung_notional
                / max(float(getattr(self, "base_leverage", 5.0) or 5.0), 1.0),
                4)
            rung["contract_size"] = contract_size

        all_rungs = filled_rungs + pending_all
        all_rungs.sort(
            key=lambda r: float(r.get("price", 0.0) or 0.0),
            reverse=is_long)
        for idx, rung in enumerate(all_rungs):
            rung["idx"] = idx

        self.ladder_rungs[slot_no] = all_rungs
        slot.ladder_lower_band = float(lower)
        slot.ladder_upper_band = float(upper)
        slot.ladder_anchor_price = float(anchor)
        slot.ladder_total_chunks = len(all_rungs)
        slot.ladder_max_chunks = max(
            new_max_chunks, int(slot.ladder_total_chunks))
        slot.ladder_chunk_index = (
            min(len(all_rungs), len(filled_rungs) + 1)
            if pending_all else len(all_rungs))
        slot.last_vote_resize_at = now
        planned_leverage = float(target_qty) * anchor / allocated_margin
        slot.vote_leverage_peak = max(
            float(getattr(slot, "vote_leverage_peak", 0.0) or 0.0),
            min(float(current_leverage), planned_leverage),
        )
        planned_qty = filled_qty + pending_lots * qty_step
        dash_logger.info(
            "🗳️ [VOTE RESIZE] SLOT-%02d %s ladder lev %.2fx "
            "(peak %.2fx): %d -> %d chunks, planned %.1f -> %.1f SOL",
            slot.slot_no, str(getattr(slot, "direction", "short")).upper(),
            float(current_leverage), float(slot.vote_leverage_peak),
            old_count, len(all_rungs), old_planned_qty, float(planned_qty))
        return True, float(planned_qty)

    async def _resize_main_slots_for_vote(self, price: float) -> None:
        """Ratchet open MAIN leverage up with directional vote strength.

        The Governor sets the base leverage at entry. While a trade is open,
        the vote may raise effective leverage toward the approved ceiling but
        never lower it, and only while the strategy proximity remains in range.
        Quantity changes only as a consequence of leverage applied to the same
        structural slot margin allocation.
        """
        if (not VOTE_POSITION_RESIZE_ENABLED
                or getattr(self, "copier_shadow_test_mode", False)
                or getattr(self, "daily_pnl_rest", False)
                or getattr(self, "safety_halt", False)
                or float(price or 0.0) <= 0):
            return
        now = time.time()
        if now - float(getattr(self, "_last_vote_resize_sweep", 0.0) or 0.0) \
                < VOTE_POSITION_RESIZE_INTERVAL_SECS:
            return
        self._last_vote_resize_sweep = now
        changed = False

        for slot in list(self.slots.values()):
            slot_no = int(slot.slot_no)
            ladder_map = getattr(self, "ladder_rungs", {}) or {}
            is_ladder = (
                int(getattr(slot, "ladder_total_chunks", 0) or 0) > 0
                or bool(ladder_map.get(slot_no)))
            if (not slot.occupied or not slot.active_strat_key
                    or self.is_long_slot(slot)
                    or slot.active_strat_key == "LONG_BULL"
                    or bool(getattr(slot, "tp1_hit", False))
                    or str(getattr(slot, "transfer_mode", "") or "")
                    or (not is_ladder
                        and float(getattr(slot, "entry_price", 0.0) or 0.0) <= 0)):
                continue
            # Do not resize while an exchange stop is already breached.
            is_long = str(getattr(slot, "direction", "short")).lower() == "long"
            sl_price = float(getattr(slot, "sl_price", 0.0) or 0.0)
            if sl_price > 0 and ((is_long and price <= sl_price)
                                 or (not is_long and price >= sl_price)):
                continue
            if not self._vote_resize_strategy_in_range(slot.active_strat_key):
                continue

            current_qty = round(float(slot.size or 0.0), 1)
            rungs = ladder_map.get(slot_no, []) if is_ladder else []
            planned_qty = current_qty
            if rungs:
                planned_qty = round(sum(
                    float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
                    if r.get("filled", False)
                    else float(r.get("size", 0.0) or 0.0)
                    for r in rungs), 8)
            elif is_ladder and int(getattr(slot, "ladder_total_chunks", 0) or 0) > 0:
                planned_qty = 0.0
            anchor = (float(getattr(slot, "ladder_anchor_price", 0.0) or 0.0)
                      or float(slot.entry_price or 0.0))
            if is_ladder and anchor <= 0:
                anchor = float(price or 0.0)
                slot.ladder_anchor_price = anchor
                changed = True
            elif (is_ladder and float(getattr(
                    slot, "ladder_anchor_price", 0.0) or 0.0) <= 0):
                slot.ladder_anchor_price = anchor
                changed = True
            if (not is_ladder and current_qty <= 0) or anchor <= 0:
                continue
            reference_qty = planned_qty if is_ladder else current_qty
            allocated_margin = float(
                getattr(slot, "allocated_margin", 0.0) or 0.0)
            if allocated_margin <= 0:
                allocated_margin = max(
                    float(getattr(self, "account_equity", 0.0) or 0.0)
                    * float(getattr(slot, "budget_pct", 0.0) or 0.0),
                    0.0,
                )
                if allocated_margin > 0:
                    slot.allocated_margin = round(allocated_margin, 4)
                    changed = True
            if allocated_margin <= 0:
                continue
            applied_lev = (
                reference_qty * anchor / allocated_margin
                if reference_qty > 0 else 0.0)
            ceiling = max(1.0, float(
                getattr(slot, "entry_cap", 0.0)
                or getattr(slot, "max_lev", 1.0) or 1.0))
            base_lev = float(
                getattr(slot, "governor_base_leverage", 0.0)
                or getattr(slot, "vote_governor_leverage", 0.0) or 0.0)
            if base_lev <= 0:
                base_lev = min(
                    ceiling,
                    max(1.0, applied_lev
                        or float(getattr(slot, "entry_lev", 0.0) or 1.0)),
                )
                slot.governor_base_leverage = round(base_lev, 4)
                changed = True
            entry_lev = float(
                getattr(slot, "vote_leverage_at_entry", 0.0) or 0.0)
            if entry_lev <= 0:
                entry_lev = max(base_lev, applied_lev)
                slot.vote_leverage_at_entry = round(entry_lev, 4)
                changed = True
            peak = max(
                entry_lev,
                float(getattr(slot, "vote_leverage_peak", 0.0) or 0.0),
            )
            current_leverage = self.vote_boosted_leverage(
                slot.direction, base_lev, ceiling)
            # Increase-only ratchet: a lower vote never shrinks the lease.
            if current_leverage <= peak + 1e-6:
                if float(getattr(slot, "vote_leverage_peak", 0.0) or 0.0) != peak:
                    slot.vote_leverage_peak = round(peak, 4)
                    changed = True
                continue

            target_qty = self._main_vote_resize_target_qty(
                slot, price, reference_qty=reference_qty)
            if is_ladder:
                if (target_qty > reference_qty + 1e-9
                        and not self.dry_run):
                    buffer_mult = 1.0 + ENTRY_MARGIN_BUFFER_PCT / 100.0
                    available_margin = max(
                        0.0, float(self.free_margin) - MIN_FREE_MARGIN_USD)
                    max_add_qty = math.floor(
                        available_margin / buffer_mult * self.base_leverage
                        / (price + 1e-9) * 10.0) / 10.0
                    target_qty = min(
                        target_qty,
                        round(reference_qty + max(0.0, max_add_qty), 1))
                resized, _new_plan = self._resize_main_ladder_for_vote(
                    slot, target_qty, price, current_leverage, now)
                if resized:
                    changed = True
                continue
            if target_qty <= reference_qty + 1e-9:
                continue

            delta_qty = round(target_qty - current_qty, 1)
            if delta_qty < 0.1:
                continue
            delta_pct = delta_qty / max(current_qty, 1e-9) * 100.0
            if delta_pct < VOTE_POSITION_RESIZE_MIN_DELTA_PCT:
                continue
            if now - float(getattr(slot, "last_vote_resize_at", 0.0) or 0.0) \
                    < VOTE_POSITION_RESIZE_INTERVAL_SECS:
                continue

            if not self.dry_run:
                # Increasing exposure must still respect real free margin.
                buffer_mult = 1.0 + ENTRY_MARGIN_BUFFER_PCT / 100.0
                available_margin = max(
                    0.0, float(self.free_margin) - MIN_FREE_MARGIN_USD)
                max_add_qty = np.floor(
                    available_margin / buffer_mult * self.base_leverage
                    / (price + 1e-9) * 10.0) / 10.0
                delta_qty = min(delta_qty, float(max(0.0, max_add_qty)))
                delta_qty = round(delta_qty, 1)
                if delta_qty < 0.1:
                    logger.info(
                        "[VOTE RESIZE] SLOT-%02d increase held: free margin "
                        "$%.2f below required buffer.", slot.slot_no,
                        float(self.free_margin))
                    continue

            side = "buy" if is_long else "sell"
            fill_price = float(price)
            filled_qty = delta_qty
            live_path = not self.dry_run

            if live_path:
                await self.cancel_slot_exchange_stop(slot)
                try:
                    from live.copier_trading import prepare_copier_account
                    await prepare_copier_account(
                        self.exchange, self.market, 5, require_flat=False)
                    order = await self.exchange.create_order(
                        self.market, "market", side, filled_qty, None,
                        {"reduceOnly": False,
                         "_copier_trade_id": f"slot:{slot.slot_no}"})
                    if order_rejected(order):
                        raise RuntimeError("exchange rejected vote resize order")
                    fill_price = float(
                        (order or {}).get("average")
                        or (order or {}).get("price") or price)
                    got = float(
                        (order or {}).get("filled")
                        or (order or {}).get("amount") or filled_qty)
                    if got > 0 and math.isfinite(got):
                        filled_qty = got
                except Exception as exc:
                    logger.error(
                        "[VOTE RESIZE] SLOT-%02d order failed: %s",
                        slot.slot_no, exc)
                    await self.arm_slot_exchange_stop(slot)
                    continue

            old_qty = current_qty
            new_qty = round(old_qty + filled_qty, 1)
            new_entry = round(
                (float(slot.entry_price) * old_qty
                 + fill_price * filled_qty) / max(new_qty, 1e-9), 2)

            slot.size = new_qty
            slot.entry_price = new_entry
            allocation_margin = max(
                float(getattr(slot, "allocated_margin", 0.0) or 0.0)
                or float(self.account_equity) * float(slot.budget_pct or 0.0),
                1e-9)
            slot.allocated_margin = round(allocation_margin, 4)
            slot.entry_lev = round(
                (new_qty * new_entry) / allocation_margin, 4)
            slot.vote_leverage_peak = max(
                float(getattr(slot, "vote_leverage_peak", 0.0) or 0.0),
                min(current_leverage, slot.entry_lev),
            )
            slot.last_vote_resize_at = now
            self.record_notional_peak(price)
            if live_path:
                await self.arm_slot_exchange_stop(slot)
                await self.rearm_exchange_master_stop_loss()
            changed = True
            dash_logger.info(
                "🗳️ [VOTE RESIZE] SLOT-%02d %s lev %.2fx (peak %.2fx): "
                "%.1f -> %.1f SOL @ $%.2f", slot.slot_no,
                str(slot.direction).upper(), current_leverage,
                slot.vote_leverage_peak, old_qty, new_qty, fill_price)

        if changed:
            self.save_statistics()

    async def manage_slot_exits(self, tick_price: float):
        """Evaluates exits on occupied physical slots, releasing slots immediately upon trade finish."""
        occupied_slots = [s for s in self.slots.values()
                          if s.occupied and not self.is_long_slot(s)
                          and s.active_strat_key != "LONG_BULL"]
        if not occupied_slots:
            # Even with no occupied slots, an orphaned exchange position can
            # remain after a partial SL/TP close or manual interference. Run
            # the untracked-position reconciliation so it is closed instead
            # of lingering unmanaged while the UI shows no open trade.
            await self._reconcile_all_market_orders()
            return
        # Reconcile ladder limit-order fills: any rung that filled on the
        # exchange updates the slot's aggregated entry price/size. When all
        # rungs of a ladder slot are filled, arm the protective stop.
        await self._reconcile_ladder_fills(tick_price)
        # Fire MARKET orders for any pending ladder rungs that price has
        # reached. No limit orders sit on the exchange; each rung is a chunk
        # sized from the slot margin and vote-boosted leverage.
        await self._monitor_market_ladder(tick_price)
        # Match destination rung fills to partial reduce-only closes on the
        # old profitable opposite slot. Failed closes remain queued here.
        await self._reconcile_transfer_closes(tick_price)
        # Full market reconciliation: cancel untracked orders and close
        # untracked positions every 30 seconds.
        await self._reconcile_all_market_orders()
        # Close opposing side when one side is overwhelming (strongly in profit).
        # Prevents being caught on both sides when one direction is dominating.
        self._close_opposing_side_when_overwhelming(tick_price)
        # Hedge mode: each slot carries its own direction. ``sign`` is +1 for a
        # long (profit when price rises) and -1 for a short, so every distance
        # formula below collapses to one expression for both sides.
        def _sign(slot) -> float:
            return 1.0 if str(getattr(slot, "direction", "short")).lower() == "long" else -1.0
        def _fav(slot, price) -> float:
            return (price - slot.entry_price) * _sign(slot)
        # 1. Check Master Stop Loss Ceiling
        cur_time = time.time()
        latest_entry_time = max(s.entry_time for s in occupied_slots)
        if (cur_time - latest_entry_time >= 30.0) and (self.master_stop_price > 0 and tick_price >= self.master_stop_price):
            dash_logger.info(f"🛑 [MASTER STOP LOSS TRIGGERED] Tick ${tick_price:.2f} breached Master SL ${self.master_stop_price:.2f}!")
            for s in list(occupied_slots):
                await self.close_slot(s, reason="MASTER_SL")
            await self.rearm_exchange_master_stop_loss()
            return

        # 1b. Vote-owned budget maintenance for already-open MAIN leases.
        await self._resize_main_slots_for_vote(tick_price)

        # 2. Check Each Occupied Slot Independently
        need_master_rearm = False
        for s in list(occupied_slots):
            if not s.occupied or not s.active_strat_key:
                continue
            if self.is_long_slot(s) or s.active_strat_key == "LONG_BULL":
                continue

            strat = self.strategy_pool[s.active_strat_key]
            elapsed_secs = cur_time - s.entry_time
            elapsed_mins = elapsed_secs / 60.0
            # Direction-normalized favorable excursion in R, used by the
            # re-check and flip-guard blocks below.
            _fav_r = _fav(s, tick_price) / max(s.sl_dist, 1e-9)

            if elapsed_secs < 30.0:
                continue

            # Track max favorable / adverse excursion (direction-normalized %).
            _mv = _fav(s, tick_price) / max(s.entry_price, 1e-9) * 100.0
            s.mfe = max(s.mfe, _mv)
            s.mae = max(s.mae, -_mv)

            # A source slot is being taken profit chunk-by-chunk by the new
            # opposite ladder. Keep its hard stop, but do not let legacy TP,
            # recheck, time-stop or flip exits race the staged transfer.
            transfer_target_no = int(
                getattr(s, "transfer_target_slot_no", 0) or 0)
            transfer_target = self.slots.get(transfer_target_no)
            if (transfer_target_no and transfer_target is not None
                    and transfer_target.occupied
                    and str(getattr(transfer_target, "transfer_mode", ""))
                    == "target"):
                _sl_hit = ((tick_price <= s.sl_price) if _sign(s) > 0
                           else (tick_price >= s.sl_price))
                if _sl_hit:
                    dash_logger.info(
                        f"🛑 [SLOT-{s.slot_no:02d} | {strat.key}] TRANSFER "
                        f"SOURCE STOP HIT: ${tick_price:.2f} vs ${s.sl_price:.2f}.")
                    trace("transfer_source_stop", strat=strat.key,
                          slot=s.slot_no, side=s.direction,
                          price=tick_price, sl=s.sl_price)
                    await self.close_slot(s, reason="TRANSFER_SOURCE_SL")
                    need_master_rearm = True
                continue

            # Periodic re-check every RECHECK_EVERY_MIN minutes: is the trade
            # still good? Ask the current directional vote. If the market has
            # flipped against this side ("opposed") close the slot; otherwise
            # record the check and let it run. Fires on the clock, not per tick.
            if (RECHECK_EVERY_MIN > 0
                    and (cur_time - (s.last_recheck_time or s.entry_time))
                    >= RECHECK_EVERY_MIN * 60.0):
                s.last_recheck_time = cur_time
                _align = self.vote_alignment(s.direction)
                # Gate-consistent test: would a NEW entry on this side still be
                # allowed now? (entry_direction_gate is the real execute gate;
                # the raw vote alone is noisy — ~50% opposed at rechecks.)
                try:
                    _gate_now = self.entry_direction_gate(s.direction, tick_price)
                    _gate_ok = bool(_gate_now.get("allowed", True))
                except Exception:
                    _gate_ok = True
                _do_close = ((not _gate_ok) or (_align == "opposed" and RECHECK_CLOSE_ON_OPPOSED))
                _do_close = _do_close and _fav_r <= RECHECK_MIN_R
                trace("recheck", strat=strat.key, slot=s.slot_no,
                      side=s.direction, alignment=_align, gate_ok=_gate_ok,
                      holding_min=elapsed_mins, favorable_r=_fav_r,
                      close=_do_close)
                if _do_close:
                    dash_logger.info(
                        f"🔍 [SLOT-{s.slot_no:02d} | {strat.key}] RECHECK @ "
                        f"{elapsed_mins:.0f}m: market vote is now OPPOSED to "
                        f"the {s.direction} trade -> closing (RECHECK_EXIT).")
                    trace("recheck_exit", strat=strat.key, slot=s.slot_no,
                          side=s.direction, holding_min=elapsed_mins,
                          favorable_r=_fav_r)
                    await self.close_slot(s, reason="RECHECK_EXIT")
                    need_master_rearm = True
                    continue

            # 4H flip guard (profit protector): every FLIP_GUARD_EVERY_MIN min,
            # if in profit, close when the 4H bearish bias broke (h4_valid False:
            # 4H EMA20 back above EMA50 / slope positive) or the vote flipped
            # against the side. Locks profit before a flip turns a winner into
            # a loser. Only fires above FLIP_GUARD_MIN_R.
            if (FLIP_GUARD_EVERY_MIN > 0
                    and _fav_r > FLIP_GUARD_MIN_R
                    and (cur_time - (s.last_flip_guard_time or s.entry_time))
                    >= FLIP_GUARD_EVERY_MIN * 60.0):
                s.last_flip_guard_time = cur_time
                _h4_ok = bool(getattr(self, "h4_valid", True))
                _align = self.vote_alignment(s.direction)
                _flip = ((FLIP_GUARD_ON_H4_INVALID and not _h4_ok)
                         or (FLIP_GUARD_ON_VOTE_FLIP and _align == "opposed"))
                trace("flip_guard_ok", strat=strat.key, slot=s.slot_no,
                      side=s.direction, holding_min=elapsed_mins,
                      favorable_r=_fav_r, h4_valid=_h4_ok,
                      vote_alignment=_align, flip=_flip)
                if _flip:
                    dash_logger.info(
                        f"🔄 [SLOT-{s.slot_no:02d} | {strat.key}] FLIP_GUARD @ "
                        f"{elapsed_mins:.0f}m fav={_fav_r:.2f}R h4_valid={_h4_ok} "
                        f"vote={_align}: market may flip -> locking profit "
                        f"(FLIP_GUARD_EXIT).")
                    trace("flip_guard_exit", strat=strat.key, slot=s.slot_no,
                          side=s.direction, holding_min=elapsed_mins,
                          favorable_r=_fav_r, h4_valid=_h4_ok,
                          vote_alignment=_align)
                    await self.close_slot(s, reason="FLIP_GUARD_EXIT")
                    need_master_rearm = True
                    continue

            # TELEMETRY EARLY EXIT (short): if price rises more than
            # SHORT_EARLY_EXIT_ADV_PCT above entry within the first
            # SHORT_EARLY_EXIT_MINS, cut the loss before the stop/time-stop
            # can bleed into a larger loss. Only fires on adverse move.
            if (elapsed_mins <= SHORT_EARLY_EXIT_MINS
                    and s.entry_price > 0
                    and _fav(s, tick_price) <= -s.entry_price * SHORT_EARLY_EXIT_ADV_PCT / 100.0):
                dash_logger.info(
                    f"🩸 [SHORT EARLY EXIT] price ${tick_price:.2f} rose "
                    f"{SHORT_EARLY_EXIT_ADV_PCT}% above entry ${s.entry_price:.2f} "
                    f"after {elapsed_mins:.0f}m — cutting loss before stop bleed.")
                await self.close_slot(s, reason="SHORT_EARLY_EXIT")
                need_master_rearm = True
                continue

            # Combined BE + trailing. BE and the trailing stop arm at the SAME
            # trigger (BE_AUTO_ARM_R + BE_ARM_OFFSET_R, default +0.8R + 0.1R).
            # The trail starts at TRAIL_DISTANCE_START_R (1R) and tightens
            # linearly toward TRAIL_DISTANCE_END_R (0.5R) as profit grows to
            # TRAIL_TIGHTEN_AT_R.
            favorable_r = _fav(s, tick_price) / max(s.sl_dist, 1e-9)
            be_trigger_r = s.be_r
            if BE_AUTO_ARM_R > 0:
                be_trigger_r = (min(be_trigger_r, BE_AUTO_ARM_R)
                                if be_trigger_r > 0 else BE_AUTO_ARM_R)
            # Arm BE and trail at be_trigger_r + BE_ARM_OFFSET_R (+0.1R default)
            arm_trigger = be_trigger_r + BE_ARM_OFFSET_R
            armed = s.be_active
            if not armed and _fav(s, tick_price) >= arm_trigger * s.sl_dist:
                auto_armed = (BE_AUTO_ARM_R > 0
                              and be_trigger_r <= BE_AUTO_ARM_R + 1e-9)
                lock_r = BE_AUTO_LOCK_R if auto_armed else BE_LOCK_R
                _lock_px = round(s.entry_price + _sign(s) * lock_r * s.sl_dist, 2)
                if _sign(s) > 0:
                    s.sl_price = max(s.sl_price, _lock_px)
                else:
                    s.sl_price = min(s.sl_price, _lock_px)
                s.be_active = True
                armed = True
                dash_logger.info(
                    f"🎯 [SLOT-{s.slot_no:02d} | {strat.key}] AUTO BE @ +{arm_trigger:.2f}R: "
                    f"Share {s.size:.2f} SOL locked at ${s.sl_price:.2f} (+{lock_r:.2f}R secured)")
                await self.arm_slot_exchange_stop(s)
                need_master_rearm = True
            # Trailing stop: arms with BE at arm_trigger, distance tightens
            # TRAIL_DISTANCE_START_R -> TRAIL_DISTANCE_END_R.
            if TRAIL_ARM_WITH_BE:
                trail_active = armed
                trail_start_r = arm_trigger
            else:
                trail_active = True
                trail_start_r = s.trailing_start_r
            if (trail_active and s.sl_dist > 0
                    and not (TP1_1TO1 and s.tp1_hit)
                    and TRAIL_DISTANCE_START_R > 0 and favorable_r >= trail_start_r):
                span = max(TRAIL_TIGHTEN_AT_R - trail_start_r, 1e-9)
                frac = min(1.0, max(0.0, (favorable_r - trail_start_r) / span))
                dist_r = (TRAIL_DISTANCE_START_R
                          + (TRAIL_DISTANCE_END_R - TRAIL_DISTANCE_START_R) * frac)
                trail_price = round(tick_price - _sign(s) * dist_r * s.sl_dist, 2)
                _better = (trail_price > s.sl_price) if _sign(s) > 0 else (trail_price < s.sl_price)
                if _better:
                    s.sl_price = trail_price
                    dash_logger.info(
                        f"🪜 [SLOT-{s.slot_no:02d} | {strat.key}] TRAILING STOP "
                        f"{favorable_r:.2f}R dist {dist_r:.2f}R -> ${s.sl_price:.2f}"
                    )

            # Vote-exit protection: if the book has flipped against an open
            # short, tighten the trail so the trade exits faster into a hostile
            # regime. Never force-closes; just tightens the stop distance.
            if VOTE_EXIT_TIGHTEN and self.vote_alignment(s.direction) == "opposed":
                tight_dist = round(max(0.05, VOTE_EXIT_TIGHTEN_FACTOR) * s.sl_dist, 2)
                favorable_r = _fav(s, tick_price) / max(s.sl_dist, 1e-9)
                if favorable_r > 0.2:
                    tighten_price = round(tick_price - _sign(s) * tight_dist, 2)
                    _better = (tighten_price > s.sl_price) if _sign(s) > 0 else (tighten_price < s.sl_price)
                    if _better:
                        s.sl_price = tighten_price
            # Post-TP1 ladder (fee-fighting). While the BE delay is running
            # the stop stays at entry (BE) and a trail follows price above
            # entry; the trail distance keeps TIGHTENING as favourable
            # excursion grows. When the delay expires the stop snaps up to the
            # TP1 price (locks a full 1R) and the runner keeps going to TP2.
            if s.tp1_hit and s.tp1_price > 0:
                tp1_dist = abs(s.entry_price - s.tp1_price)
                favorable_r = _fav(s, tick_price) / max(s.sl_dist, 1e-9)
                delay_elapsed = (not TP1_1TO1 or s.tp1_hit_time <= 0
                                 or (time.time() - s.tp1_hit_time) >= POST_TP1_BE_LOCK_DELAY_MIN * 60.0)
                if TP1_1TO1 and delay_elapsed and not s.tp1_locked:
                    # Lock the TP1 price: the runner can no longer lose the
                    # first target even if it reverses completely. Fires once.
                    _lock = round(s.tp1_price, 2)
                    if _sign(s) > 0:
                        s.sl_price = max(s.sl_price, _lock)
                    else:
                        s.sl_price = min(s.sl_price, _lock)
                    s.tp1_locked = True
                    trace("post_tp1_lock", strat=strat.key, slot=s.slot_no,
                          side=s.direction, tp1=s.tp1_price, sl_now=s.sl_price,
                          delay_min=POST_TP1_BE_LOCK_DELAY_MIN)
                if TP1_1TO1:
                    # Tightening trail: distance shrinks from START to END as
                    # favourable excursion grows from 1R to TRAIL_TIGHTEN_AT_R.
                    span = max(TRAIL_TIGHTEN_AT_R - 1.0, 1e-9)
                    frac = min(1.0, max(0.0, (favorable_r - 1.0) / span))
                    dist_r = (POST_TP1_TRAIL_DIST_START_R
                              + (POST_TP1_TRAIL_DIST_END_R - POST_TP1_TRAIL_DIST_START_R) * frac)
                    trail_price = round(tick_price - _sign(s) * dist_r * s.sl_dist, 2)
                    _better = (trail_price > s.sl_price) if _sign(s) > 0 else (trail_price < s.sl_price)
                    if _better:
                        s.sl_price = trail_price
                        dash_logger.info(
                            f"🪜 [SLOT-{s.slot_no:02d} | {strat.key}] POST-TP1 TRAIL "
                            f"dist {dist_r:.2f}R ({favorable_r:.2f}R) -> ${s.sl_price:.2f}")
                else:
                    trail_start = max(POST_TP1_TRAIL_START_R * s.sl_dist, tp1_dist)
                    if favorable_r * s.sl_dist >= trail_start:
                        trail_price = round(tick_price - _sign(s) * tp1_dist, 2)
                        _better = (trail_price > s.sl_price) if _sign(s) > 0 else (trail_price < s.sl_price)
                        if _better:
                            s.sl_price = trail_price
                            dash_logger.info(
                                f"🪜 [SLOT-{s.slot_no:02d} | {strat.key}] POST-TP1 TRAIL "
                                f"dist ${tp1_dist:.2f} ({favorable_r:.2f}R) -> ${s.sl_price:.2f}")

            # Individual Stop Loss
            _sl_hit = (tick_price <= s.sl_price) if _sign(s) > 0 else (tick_price >= s.sl_price)
            if _sl_hit:
                dash_logger.info(f"🛑 [SLOT-{s.slot_no:02d} | {strat.key}] STOP LOSS HIT: Price ${tick_price:.2f} vs SL ${s.sl_price:.2f}. Liquidating share of {s.size:.2f} SOL.")
                trace("stop_loss", strat=strat.key, slot=s.slot_no, side=s.direction,
                      price=tick_price, sl=s.sl_price, entry=s.entry_price,
                      tp1_hit=s.tp1_hit)
                await self.close_slot(s, reason="SL")
                need_master_rearm = True
                continue

            # TP1 Partial Scale Out (50% trim with Gate.io 0.1 SOL minimum rule)
            _tp1_hit = (tick_price >= s.tp1_price) if _sign(s) > 0 else (tick_price <= s.tp1_price)
            if not s.tp1_hit and _tp1_hit:
                scale_qty = round(s.size * 0.50, 1)
                rem_size = round(s.size - scale_qty, 1)
                # Gate.io futures requires order amount >= 0.1 SOL and 0.1 SOL increments.
                # If position <= 0.2 SOL, 50% trim leaves sub-0.1 dust that Gate.io rejects.
                # Clean full exit on TP1 for small positions to lock 100% profit without ghost positions.
                # Gate.io needs >= 0.1 SOL per order. If the position is too
                # small to split into a valid 50% trim + valid remainder, take
                # the whole position off at TP1 to lock the profit cleanly
                # (never attempt a sub-0.1 dust order that the exchange rejects).
                if scale_qty < 0.1 or rem_size < 0.1:
                    dash_logger.info(f"💰 [SLOT-{s.slot_no:02d} | {strat.key}] TP1 HIT! Clean full exit ({s.size:.1f} SOL) at ${tick_price:.2f} (position <= 0.2 SOL).")
                    trace("tp1_full_clean", strat=strat.key, slot=s.slot_no,
                          side=s.direction, price=tick_price, size=s.size)
                    await self.close_slot(s, reason="TP1_FULL_CLEAN")
                    need_master_rearm = True
                    continue

                partial_realized_usd = (tick_price - s.entry_price) * _sign(s) * scale_qty
                if not self.dry_run:
                    try:
                        _close_side = "sell" if _sign(s) > 0 else "buy"
                        _tp1_order = await self.exchange.create_order(
                            self.market, "market", _close_side, scale_qty,
                            params={"reduceOnly": True,
                                    "_copier_trade_id": f"slot:{s.slot_no}"})
                        if order_rejected(_tp1_order):
                            logger.error(
                                f"[{strat.key}] TP1 order rejected for SLOT-{s.slot_no:02d}; retrying next tick.")
                            continue
                    except Exception as e:
                        logger.error(
                            f"[{strat.key}] TP1 order error: {e}; retrying next tick.")
                        continue
                elif getattr(self, "copy_paper_signals", False):
                    _close_side = "sell" if _sign(s) > 0 else "buy"
                    await self._mirror_master_order(
                        self.market, "market", _close_side, scale_qty, None,
                        {"reduceOnly": True},
                        {"id": f"paper-tp1-{s.slot_no}-{time.time_ns()}"},
                        source_trade_id=f"slot:{s.slot_no}")
                self.total_realized_pnl += partial_realized_usd
                self._add_daily_realized_pnl(partial_realized_usd)
                strat.live_realized_pnl += partial_realized_usd
                s.tp1_realized_usd += partial_realized_usd
                self.save_statistics()
                dash_logger.info(f"💰 [SLOT-{s.slot_no:02d} | {strat.key}] TP1 HIT! Scaling out 50% ({scale_qty:.1f} SOL) at ${tick_price:.2f} | Realized: +${partial_realized_usd:.2f}")
                s.size = rem_size
                s.tp1_hit = True
                s.tp1_hit_time = time.time()
                s.be_active = True
                # Fee-fighting ladder: on TP1 the stop moves to BREAKEVEN
                # (entry), not to the TP1 price. A delay starts while a
                # tightening trail follows price above entry; once the delay
                # elapses the stop snaps up to the TP1 price (a full 1R is
                # locked) and the runner continues to TP2. TP1_1TO1=false
                # restores the legacy +TP1_LOCK_R lock.
                if TP1_1TO1:
                    # Move the stop to BREAKEVEN (entry) but never loosen an
                    # existing tighter stop (BE auto-arm may already sit above
                    # entry). The delay + trail then ratchet it to TP1 price.
                    _be = round(s.entry_price, 2)
                    if _sign(s) > 0:
                        s.sl_price = max(s.sl_price, _be)
                    else:
                        s.sl_price = min(s.sl_price, _be)
                else:
                    s.sl_price = round(s.entry_price + _sign(s) * TP1_LOCK_R * s.sl_dist, 2)
                trace("tp1_hit", strat=strat.key, slot=s.slot_no, side=s.direction,
                      entry=s.entry_price, tp1=s.tp1_price, price=tick_price,
                      sl_dist=s.sl_dist, tp1_r=s.tp1_r,
                      scale_qty=scale_qty, sl_after=s.sl_price)
                await self.arm_slot_exchange_stop(s)
                if self.dry_run and getattr(self, "copy_paper_signals", False):
                    await self._mirror_paper_slot_protection(s)
                need_master_rearm = True

            # TP2 Full Target Runner
            elif ((tick_price >= s.tp2_price) if _sign(s) > 0 else (tick_price <= s.tp2_price)):
                dash_logger.info(f"🏆 [SLOT-{s.slot_no:02d} | {strat.key}] TP2 RUNNER HIT! Full target reached at ${tick_price:.2f} <= ${s.tp2_price:.2f}. Liquidating remaining share.")
                trace("tp2_hit", strat=strat.key, slot=s.slot_no, side=s.direction,
                      price=tick_price, tp2=s.tp2_price, entry=s.entry_price)
                await self.close_slot(s, reason="TP2")
                need_master_rearm = True
                continue

            # Stagnation time stop (slot-owned conviction profile)
            elif TIME_STOPS_ENABLED and not s.tp1_hit and (
                    (elapsed_mins >= EARLY_TIME_STOP_MINUTES
                     and _fav(s, tick_price) <= -0.30 * s.sl_dist)
                    or time_stop_due(
                        elapsed_mins,
                        effective_time_stop_min(s.time_stop_min,
                                                getattr(self, "market_state", 0)),
                        _fav(s, tick_price) / max(s.sl_dist, 1e-9))):
                dash_logger.info(f"⏰ [SLOT-{s.slot_no:02d} | {strat.key}] STAGNATION TIME STOP: {elapsed_mins:.0f} mins elapsed without TP1. Closing trade.")
                trace("time_stop", strat=strat.key, slot=s.slot_no, side=s.direction,
                      holding_min=elapsed_mins, favorable_r=_fav(s, tick_price) / max(s.sl_dist, 1e-9))
                await self.close_slot(s, reason="TIME_STOP")
                need_master_rearm = True
                continue

        if need_master_rearm:
            await self.rearm_exchange_master_stop_loss()

    def _close_opposing_side_when_overwhelming(self, tick_price: float) -> None:
        """Close all positions on the side opposite to an overwhelming position.

        An "overwhelming" position is one in strong favorable R (>= OVERWHELMING_FAV_R).
        When found, all positions on the opposing side are closed to avoid
        being trapped on both sides of a dominant move.
        """
        try:
            overwhelming_fav_r = float(os.getenv("OVERWHELMING_FAV_R", "1.0"))
        except Exception:
            overwhelming_fav_r = 1.0
        occupied = [s for s in self.slots.values()
                    if s.occupied and s.active_strat_key != "LONG_BULL"
                    and not int(getattr(s, "transfer_source_slot_no", 0) or 0)]
        if not occupied:
            return
        # Separate by direction
        longs = [s for s in occupied if str(getattr(s, "direction", "short")).lower() == "long"]
        shorts = [s for s in occupied if str(getattr(s, "direction", "short")).lower() == "short"]
        # Check if any short is overwhelming
        short_overwhelming = any(
            (tick_price - s.entry_price) * -1.0 >= (s.sl_dist or 0.0) * overwhelming_fav_r
            for s in shorts if s.entry_price > 0 and s.sl_dist > 0)
        # Check if any long is overwhelming
        long_overwhelming = any(
            (tick_price - s.entry_price) * 1.0 >= (s.sl_dist or 0.0) * overwhelming_fav_r
            for s in longs if s.entry_price > 0 and s.sl_dist > 0)
        # Close opposing longs if a short is overwhelming
        if short_overwhelming and longs:
            for s in longs:
                if s.entry_price > 0:
                    asyncio.create_task(self.close_slot(s, reason="OPPOSING_SHORT_OVERWHELMING"))
                    dash_logger.info(
                        f"🔄 [OPPOSING CLOSE] Closing LONG SLOT-{s.slot_no:02d} "
                        f"({s.active_strat_key}) — short side overwhelming at "
                        f"${tick_price:.2f} (fav R >= {overwhelming_fav_r}).")
        # Close opposing shorts if a long is overwhelming
        if long_overwhelming and shorts:
            for s in shorts:
                if s.entry_price > 0:
                    asyncio.create_task(self.close_slot(s, reason="OPPOSING_LONG_OVERWHELMING"))
                    dash_logger.info(
                        f"🔄 [OPPOSING CLOSE] Closing SHORT SLOT-{s.slot_no:02d} "
                        f"({s.active_strat_key}) — long side overwhelming at "
                        f"${tick_price:.2f} (fav R >= {overwhelming_fav_r}).")

    async def _detach_transfer_peers(self, slot: PhysicalSlot) -> None:
        """Break a transfer link when either side ends for another reason."""
        source_no = int(getattr(slot, "transfer_source_slot_no", 0) or 0)
        if source_no:
            source = self.slots.get(source_no)
            if (source is not None and source.occupied
                    and int(getattr(source, "transfer_target_slot_no", 0) or 0)
                    == int(slot.slot_no)):
                source.transfer_target_slot_no = 0
                source.transfer_mode = ""
                dash_logger.info(
                    f"🔄 [TRANSFER DETACH] SLOT-{slot.slot_no:02d} ended; "
                    f"SLOT-{source.slot_no:02d} resumes standalone protection.")
        target_no = int(getattr(slot, "transfer_target_slot_no", 0) or 0)
        if target_no:
            target = self.slots.get(target_no)
            if (target is not None and target.occupied
                    and int(getattr(target, "transfer_source_slot_no", 0) or 0)
                    == int(slot.slot_no)):
                target.transfer_source_slot_no = 0
                target.transfer_pending_qty = 0.0
                target.transfer_mode = ""
                dash_logger.info(
                    f"🔄 [TRANSFER DETACH] SLOT-{slot.slot_no:02d} ended; "
                    f"SLOT-{target.slot_no:02d} continues as a standalone trade.")

    async def _on_slot_closed(self, slot: PhysicalSlot, reason: str) -> None:
        """Overridable hook fired only after a close fill is confirmed."""
        await self._detach_transfer_peers(slot)
        # Cancel any unfilled ladder rungs for this slot so the book doesn't
        # keep residue orders after the position is closed.
        if getattr(slot, "slot_no", None) is not None:
            cancelled = await self._cancel_ladder_rungs(int(slot.slot_no))
            if cancelled:
                dash_logger.info(
                    f"🪜 [LADDER CANCEL] SLOT-{slot.slot_no:02d}: cancelled "
                    f"{cancelled} unfilled rung(s) on close ({reason}).")

    async def _finalize_transfer_source(self, source: PhysicalSlot,
                                        reason: str) -> None:
        """Book and free a source slot after its last chunk was transferred."""
        await self.cancel_slot_exchange_stop(source)
        strat = self.strategy_pool.get(source.active_strat_key)
        transfer_pnl = float(getattr(source, "transfer_realized_usd", 0.0) or 0.0)
        realized_usd = transfer_pnl + float(source.tp1_realized_usd or 0.0)
        # Transfer chunks and TP1 were already booked to total/daily PnL as
        # they filled. Finalize only the trade counters and strategy totals.
        self.total_closed_trades += 1
        if realized_usd > 0:
            self.total_win_trades += 1
        if strat is not None:
            strat.live_closed_trades += 1
            strat.live_realized_pnl += realized_usd
            if realized_usd > 0:
                strat.live_win_trades += 1
            if realized_usd < 0:
                strat.consec_losses += 1
                if strat.consec_losses >= LOSS_STREAK_PAUSE_N:
                    strat.paused_until = time.time() + (LOSS_STREAK_PAUSE_HOURS * 3600.0)
            elif realized_usd > 0:
                strat.consec_losses = 0
        dash_logger.info(
            f"✅ [TRANSFER COMPLETE] SLOT-{source.slot_no:02d} "
            f"[{source.active_strat_key}] fully slow-TP'd | "
            f"Realized: ${realized_usd:+,.2f} ({transfer_pnl:+,.2f} transferred) "
            f"| Reason: {reason}")
        closed_hook = self._on_slot_closed(source, reason)
        if inspect.isawaitable(closed_hook):
            await closed_hook
        if strat is not None:
            strat.current_slot_no = None
            strat.last_exit_time = time.time()
            strat.last_exit_reason = reason
        source.reset()
        self.save_statistics()

    async def _partial_close_slot_for_transfer(
            self, source: PhysicalSlot, qty: float,
            current_price: float, reason: str = "OPPOSITE_TRANSFER"
    ) -> tuple[bool, float, float]:
        """Reduce an old slot by one transferred chunk and re-arm its stop."""
        if not source.occupied or source.size <= 0 or qty <= 0:
            return False, 0.0, 0.0
        source_side = str(getattr(source, "direction", "short") or "").lower()
        if source_side not in ("long", "short"):
            return False, 0.0, 0.0
        sign = 1.0 if source_side == "long" else -1.0
        requested = min(float(qty), float(source.size))
        min_order_qty = max(float(MIN_ENTRY_QTY), 0.1)
        # Never strand an exchange-minimum dust remainder after a transfer.
        if 1e-9 < (source.size - requested) < min_order_qty:
            requested = float(source.size)
        if requested <= 1e-9:
            return False, 0.0, 0.0

        await self.cancel_slot_exchange_stop(source)
        fill_price = float(current_price)
        filled_qty = requested
        close_side = "sell" if source_side == "long" else "buy"
        try:
            if not self.dry_run:
                order = await self.exchange.create_order(
                    self.market, "market", close_side, requested,
                    params={"reduceOnly": True,
                            "_copier_trade_id": f"slot:{source.slot_no}:transfer"})
                if order_rejected(order):
                    raise RuntimeError(
                        f"transfer reduce-only order rejected status="
                        f"{str((order or {}).get('status') or '')!r}")
                order_id = str((order or {}).get("id") or "")
                avg = ((order or {}).get("average")
                       or (order or {}).get("price")
                       or (order or {}).get("fill_price"))
                got = (order or {}).get("filled")
                if got is not None:
                    try:
                        got_float = float(got)
                        if math.isfinite(got_float) and got_float > 0:
                            filled_qty = got_float
                    except (TypeError, ValueError):
                        pass
                if (not avg or got is None) and order_id:
                    fetched = await self.exchange.fetch_order(
                        order_id, self.market)
                    fetched = fetched or {}
                    avg = avg or fetched.get("average") or fetched.get("price")
                    fetched_filled = fetched.get("filled")
                    if fetched_filled is not None:
                        try:
                            got_float = float(fetched_filled)
                            if math.isfinite(got_float) and got_float > 0:
                                filled_qty = got_float
                        except (TypeError, ValueError):
                            pass
                if avg:
                    parsed = float(avg)
                    if math.isfinite(parsed) and parsed > 0:
                        fill_price = parsed
            elif getattr(self, "copy_paper_signals", False):
                await self._mirror_master_order(
                    self.market, "market", close_side, requested, None,
                    {"reduceOnly": True},
                    {"id": f"paper-transfer-{source.slot_no}-{time.time_ns()}"},
                    source_trade_id=f"slot:{source.slot_no}")
        except Exception as exc:
            dash_logger.info(
                f"🛑 [TRANSFER CLOSE] SLOT-{source.slot_no:02d} failed: {exc}; "
                f"retaining pending chunk and restoring its stop.")
            try:
                await self.arm_slot_exchange_stop(source)
            except Exception:
                pass
            return False, 0.0, 0.0

        filled_qty = min(max(float(filled_qty), 0.0), float(source.size))
        if filled_qty <= 1e-9:
            try:
                await self.arm_slot_exchange_stop(source)
            except Exception:
                pass
            return False, 0.0, 0.0

        pnl = ((fill_price - source.entry_price) * sign * filled_qty)
        size_before = float(source.size)
        source.size = round(max(0.0, size_before - filled_qty), 8)
        source.transfer_closed_qty = round(
            float(getattr(source, "transfer_closed_qty", 0.0) or 0.0)
            + filled_qty, 8)
        source.transfer_realized_usd = round(
            float(getattr(source, "transfer_realized_usd", 0.0) or 0.0)
            + pnl, 8)
        self.total_realized_pnl += pnl
        self._add_daily_realized_pnl(pnl)
        dash_logger.info(
            f"🔄 [SLOW TP {reason}] SLOT-{source.slot_no:02d} "
            f"{source_side.upper()} reduced {filled_qty:.4g} @ ${fill_price:.4f} "
            f"| PnL ${pnl:+,.2f} | remaining {source.size:.4g}")

        if source.size <= 1e-8:
            await self._finalize_transfer_source(source, reason)
        else:
            try:
                await self.arm_slot_exchange_stop(source)
            except Exception as exc:
                dash_logger.info(
                    f"🛑 [TRANSFER CLOSE] SLOT-{source.slot_no:02d} stop "
                    f"re-arm failed after partial: {exc}")
            self.save_statistics()
        return True, filled_qty, fill_price

    async def _reconcile_transfer_closes(self, tick_price: float) -> None:
        """Retry pending transfer closes and match fills to old opposite slots."""
        touched = False
        for target in list(getattr(self, "slots", {}).values()):
            if not target.occupied:
                continue
            source_no = int(getattr(target, "transfer_source_slot_no", 0) or 0)
            if source_no <= 0:
                continue
            source = self.slots.get(source_no)
            if source is None or not source.occupied or source.size <= 1e-8:
                target.transfer_source_slot_no = 0
                target.transfer_pending_qty = 0.0
                target.transfer_mode = ""
                touched = True
                continue
            pending = float(getattr(target, "transfer_pending_qty", 0.0) or 0.0)
            attempts = 0
            while pending > 1e-8 and source.occupied and source.size > 1e-8 \
                    and attempts < 3:
                ok, closed_qty, _fill_price = (
                    await self._partial_close_slot_for_transfer(
                        source, min(pending, float(source.size)),
                        float(tick_price),
                        reason=f"OPPOSITE_TRANSFER_TO_SLOT-{target.slot_no:02d}"))
                if not ok or closed_qty <= 1e-9:
                    break
                pending = max(0.0, pending - closed_qty)
                target.transfer_pending_qty = pending
                touched = True
                attempts += 1
            if not source.occupied:
                target.transfer_source_slot_no = 0
                target.transfer_pending_qty = 0.0
                target.transfer_mode = ""
                touched = True
        if touched:
            self.save_statistics()

    # ------------------------------------------------------------------
    # Live-trade lookup helpers: map an exchange entry order id to the slot
    # that opened it so orphaned positions can be recognized and re-adopted.
    # ------------------------------------------------------------------
    def _record_live_trade(self, slot: PhysicalSlot, order_id: Any) -> None:
        """Record an entry order id so the bot recognizes its own position."""
        oid = str(order_id or "")
        if not oid:
            return
        slot_no = int(getattr(slot, "slot_no", 0) or 0)
        self._remember_trade_record(oid, {
            "kind": "main",
            "slot_no": slot_no,
            "market": str(getattr(self, "market", "") or ""),
            "side": str(getattr(slot, "direction", "short") or "short"),
            "entry_price": float(getattr(slot, "entry_price", 0.0) or 0.0),
            "size": float(getattr(slot, "size", 0.0) or 0.0),
            "opened_at": float(getattr(slot, "entry_time", time.time()) or time.time()),
            "strat_key": str(getattr(slot, "active_strat_key", "") or ""),
        })
        prefix = f"main-slot-{slot_no}-"
        for stale_key in [k for k in self._trade_lookup
                          if str(k).startswith(prefix)]:
            self._trade_lookup.pop(stale_key, None)

    def _remember_trade_record(self, order_id: Any, record: dict) -> bool:
        """Insert/update a trade-lookup record keyed by exchange entry order id.

        Shared by main slots and sub-market sleeves (record["kind"] tells them
        apart). Returns True when the stored record changed."""
        oid = str(order_id or "")
        if not oid:
            return False
        rec = dict(record)
        if self._trade_lookup.get(oid) == rec:
            return False
        self._trade_lookup[oid] = rec
        trace("trade_recorded", slot=rec.get("slot_no", 0),
              side=rec.get("side", ""), order_id=oid,
              market=rec.get("market", ""),
              entry_price=rec.get("entry_price", 0.0),
              size=rec.get("size", 0.0),
              kind=rec.get("kind", "main"))
        return True

    def _reconcile_main_trade_lookup(self) -> bool:
        """Backfill lookup records for occupied main slots that have an entry
        order id but no surviving lookup entry (e.g. after a restart)."""
        changed = False
        market = str(getattr(self, "market", "") or "")
        for slot in self.slots.values():
            if not slot.occupied:
                continue
            slot_no = int(getattr(slot, "slot_no", 0) or 0)
            oid = str(getattr(slot, "order_id", "") or "")
            # A restored slot may predate order-id persistence. Keep a
            # synthetic key so the trade is still tracked in the lookup.
            key = oid or f"main-slot-{slot_no}-{market}"
            desired = {
                "kind": "main",
                "slot_no": slot_no,
                "market": market,
                "side": str(getattr(slot, "direction", "short") or "short").lower(),
                "entry_price": float(getattr(slot, "entry_price", 0.0) or 0.0),
                "size": float(getattr(slot, "size", 0.0) or 0.0),
                "opened_at": float(getattr(slot, "entry_time", time.time()) or time.time()),
                "strat_key": str(getattr(slot, "active_strat_key", "") or ""),
            }
            if self._trade_lookup.get(key) != desired:
                changed = self._remember_trade_record(key, desired) or changed
            if oid:
                prefix = f"main-slot-{slot_no}-"
                for stale_key in [k for k in self._trade_lookup
                                  if str(k).startswith(prefix)]:
                    self._trade_lookup.pop(stale_key, None)
                    changed = True
        return changed

    async def _reconcile_trade_lookup_on_startup(self, positions=None) -> None:
        """Prune lookup records whose exchange position is gone, then backfill
        main/sub records for every currently-open tracked trade."""
        if self.dry_run and positions is None:
            return
        if positions is None:
            try:
                positions = await self.exchange.fetch_positions() or []
            except Exception:
                # Cannot verify against the exchange: keep existing records.
                return
        live_keys = set()
        for row in positions or []:
            try:
                market = str(row.get("symbol", "") or "").upper()
                side = str(row.get("side", "") or "").lower()
                contracts = abs(float(
                    row.get("contracts", row.get("size", 0)) or 0))
                if market and side in ("long", "short") and contracts > 1e-12:
                    live_keys.add((market, side))
            except Exception:
                continue
        changed = False
        stale = [
            oid for oid, rec in list(self._trade_lookup.items())
            if isinstance(rec, dict)
            and (str(rec.get("market", "")).upper(),
                 str(rec.get("side", "")).lower()) not in live_keys
        ]
        for oid in stale:
            rec = self._trade_lookup.pop(oid, None) or {}
            trace("trade_forgotten", slot=rec.get("slot_no", 0),
                  order_id=oid, market=rec.get("market", ""),
                  side=rec.get("side", ""),
                  entry_price=rec.get("entry_price"),
                  size=rec.get("size"),
                  reason="startup_prune_flat")
            changed = True
        if self._reconcile_main_trade_lookup():
            changed = True
        sub_sync = getattr(self, "_sync_sub_market_trade_lookup_on_startup", None)
        if callable(sub_sync):
            try:
                if await sub_sync(positions=positions):
                    changed = True
            except Exception as exc:
                logger.warning(f"Sub trade lookup startup sync failed: {exc}")
        if changed:
            self.save_statistics()

    async def _is_position_flat_on_exchange(self, slot: PhysicalSlot = None,
                                            *, market: str = "",
                                            side: str = "") -> bool:
        """Return True when the exchange reports no open position for this slot's
        market+side (position confirmed flat / manually closed / stop hit)."""
        market = str(market or getattr(self, "market", "") or "")
        if not side:
            side = str(getattr(slot, "direction", "short") or "short")
        side = str(side or "short").lower()
        if not market or side not in ("long", "short"):
            return True
        try:
            positions = await self.exchange.fetch_positions([market])
        except Exception:
            # Cannot verify against the live market — keep the record so the
            # position stays re-adoptable rather than being dropped prematurely.
            return False
        still_open = any(
            str(p.get("symbol", "")).upper() == market.upper()
            and str(p.get("side", "")).lower() == side
            and abs(float(p.get("contracts", p.get("size", 0)) or 0)) > 1e-12
            for p in (positions or [])
        )
        return not still_open

    async def _verify_and_forget_live_trade(self, slot: PhysicalSlot = None,
                                            *, order_id: Any = None,
                                            market: str = "",
                                            side: str = "",
                                            slot_no: int = 0) -> bool:
        """Clear the live-trade record only after confirming the exchange
        position is flat. Compares the lookup record against the live market
        before dropping it, so an open position is never orphaned.

        Returns True when the record was cleared, False when it was kept
        (position still live or verification unavailable)."""
        oid = str(order_id if order_id is not None
                  else getattr(slot, "order_id", None) or "")
        market = str(market or getattr(self, "market", "") or "")
        if not side:
            side = str(getattr(slot, "direction", "short") or "short")
        side = str(side or "short").lower()
        slot_no = int(slot_no or getattr(slot, "slot_no", 0) or 0)
        keys = []
        if oid and oid in self._trade_lookup:
            keys.append(oid)
        if slot_no:
            for key, rec in list(self._trade_lookup.items()):
                if (isinstance(rec, dict)
                        and str(rec.get("kind", "main") or "main") == "main"
                        and int(rec.get("slot_no", 0) or 0) == slot_no
                        and key not in keys):
                    keys.append(key)
        if not keys:
            return True  # nothing recorded to forget
        # Re-verify against the live market before clearing (retries for
        # propagation delay after an accepted reduce-only close).
        confirmed_flat = False
        for _attempt in range(4):
            try:
                confirmed_flat = await self._is_position_flat_on_exchange(
                    slot, market=market, side=side)
            except Exception:
                confirmed_flat = False
            if confirmed_flat:
                break
            await asyncio.sleep(1.0)
        if not confirmed_flat:
            trace("trade_keep_live_position", slot=slot_no, order_id=oid,
                  market=market, side=side,
                  reason="exchange position still open or unverifiable")
            return False
        for key in keys:
            rec = self._trade_lookup.pop(key, None)
            trace("trade_forgotten", slot=slot_no, order_id=key,
                  market=market, side=side,
                  entry_price=(rec or {}).get("entry_price"),
                  size=(rec or {}).get("size"))
        return True

    def _find_orphan_slot_for_position(self, side: str, entry_price: float,
                                       contracts: float,
                                       market: str = "") -> Optional[int]:
        """Return a free slot_no from the live-trade lookup matching an
        unclaimed exchange position, so an orphan can be re-adopted into its
        original slot instead of being leased blindly to a fresh slot."""
        side = str(side or "").lower()
        if side not in ("long", "short"):
            return None
        entry_price = float(entry_price or 0.0)
        if entry_price <= 0:
            return None
        match_market = str(market or getattr(self, "market", "") or "").upper()
        tol = 0.005  # 0.5% entry-price tolerance
        for oid, rec in self._trade_lookup.items():
            if not isinstance(rec, dict):
                continue
            if str(rec.get("market", "")).upper() != match_market:
                continue
            if str(rec.get("kind", "main") or "main") != "main":
                continue
            if str(rec.get("side", "")).lower() != side:
                continue
            rec_entry = float(rec.get("entry_price", 0.0) or 0.0)
            if rec_entry <= 0:
                continue
            if abs(rec_entry - entry_price) / entry_price > tol:
                continue
            slot_no = int(rec.get("slot_no", 0) or 0)
            slot = self.slots.get(slot_no)
            if slot is None or slot.occupied:
                continue
            trace("orphan_readopted", slot=slot_no, side=side,
                  order_id=oid, entry_price=entry_price,
                  size=float(rec.get("size", 0.0) or 0.0))
            return slot_no
        return None

    async def close_slot(self, slot: PhysicalSlot, reason: str = "MANUAL") -> bool:
        """Liquidates dedicated position of this physical slot and immediately frees it up."""
        if self.is_long_slot(slot):
            # The long-only slot is not a short position. Its exit is a sell,
            # never a reduceOnly buy, so it must go through the long path.
            self._close_long_bull(self.current_price, f"LONG_{reason}")
            return True
        if not slot.occupied or not slot.active_strat_key:
            await self.cancel_slot_exchange_stop(slot)
            await self._cancel_ladder_rungs(int(slot.slot_no))
            await self._verify_and_forget_live_trade(slot)
            slot.reset()
            return True

        strat = self.strategy_pool[slot.active_strat_key]
        exec_qty = round(slot.size, 1)
        close_order_qty = exec_qty
        if exec_qty <= 0:
            await self.cancel_slot_exchange_stop(slot)
            await self._cancel_ladder_rungs(int(slot.slot_no))
            await self._verify_and_forget_live_trade(slot)
            strat.current_slot_no = None
            strat.last_exit_time = time.time()
            strat.last_exit_reason = reason
            slot.reset()
            self.save_statistics()
            return True

        _slot_direction = str(getattr(slot, "direction", "short") or "").lower()
        if _slot_direction not in ("long", "short"):
            logger.error(f"[SAFETY] Refusing close for SLOT-{slot.slot_no:02d}: invalid direction {_slot_direction!r}")
            await self.cancel_slot_exchange_stop(slot)
            await self._cancel_ladder_rungs(int(slot.slot_no))
            await self._verify_and_forget_live_trade(slot)
            slot.reset()
            self.save_statistics()
            return True
        _slot_dir_long = (_slot_direction == "long")
        peer_slots = [s for s in self.slots.values()
                      if s.occupied and not self.is_long_slot(s)
                      and s.slot_no != slot.slot_no]
        is_last_standing = (len(peer_slots) == 0)

        # Cap every close to the exchange-side quantity for this direction so
        # stale slot state can never oversize a reduce-only hedge order.
        if not self.dry_run:
            try:
                live_positions = await self.exchange.fetch_positions([self.market])
                live_side_qty = 0.0
                _want_side = "long" if _slot_dir_long else "short"
                for p in live_positions:
                    # A long must never supply the quantity for a short exit.
                    if (p.get("symbol") == self.market
                            and str(p.get("side", "")).lower() == _want_side):
                        live_contracts = abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0))
                        live_side_qty += live_contracts
                if live_side_qty <= 0.01:
                    logger.warning(f"[SAFETY] Exchange has no {_want_side} contracts for SLOT-{slot.slot_no:02d}; skipping close order.")
                    # A native exchange stop may have already flattened the
                    # position before reconciliation observes it. Preserve the
                    # slot quantity for realized-PnL accounting, but never
                    # submit a second close order. Ordinary/manual closes with
                    # no live position remain zero-quantity bookkeeping.
                    close_order_qty = 0.0
                    if not str(reason).startswith("EXCHANGE_"):
                        exec_qty = 0.0
                else:
                    # When this is the last standing slot for the side, close
                    # the entire exchange-side quantity so a tracked-size drift
                    # (e.g. ladder fills not yet reconciled into slot.size)
                    # cannot leave an orphaned residual position behind.
                    if is_last_standing:
                        exec_qty = round(live_side_qty, 1)
                    else:
                        exec_qty = round(min(exec_qty, live_side_qty), 1)
                    close_order_qty = exec_qty
            except Exception:
                pass

        _sign = 1.0 if str(getattr(slot, "direction", "short")).lower() == "long" else -1.0

        # Submit the live close BEFORE booking PnL or freeing the slot. If the
        # exchange rejects the order, the slot stays occupied and protected so
        # the next tick can retry instead of leaving phantom PnL/residual size.
        if not self.dry_run and close_order_qty > 0:
            try:
                _close_side = "sell" if _sign > 0 else "buy"
                close_order = await self.exchange.create_order(
                    self.market, "market", _close_side, close_order_qty,
                    params={"reduceOnly": True,
                            "_copier_trade_id": f"slot:{slot.slot_no}"})
                if order_rejected(close_order):
                    logger.error(
                        f"Close order for SLOT-{slot.slot_no:02d} was rejected; keeping slot open.")
                    return False
            except Exception as e:
                logger.error(
                    f"Error executing close order for SLOT-{slot.slot_no:02d}: {e}; keeping slot open.")
                return False
        elif self.dry_run and getattr(self, "copy_paper_signals", False) and close_order_qty > 0:
            _close_side = "sell" if _sign > 0 else "buy"
            await self._mirror_master_order(
                self.market, "market", _close_side, close_order_qty, None,
                {"reduceOnly": True},
                {"id": f"paper-exit-{slot.slot_no}-{time.time_ns()}"},
                source_trade_id=f"slot:{slot.slot_no}")

        # Cancel this slot's individual protective stop on Gate.io only after
        # the reduce-only close was accepted (or when there is nothing to close).
        await self.cancel_slot_exchange_stop(slot)

        if self.dry_run and getattr(self, "copy_paper_signals", False):
            source_stop_id = getattr(slot, "copier_stop_source_id", None)
            if source_stop_id:
                await self._mirror_master_cancel(
                    str(source_stop_id), self.market, {"trigger": True})
                slot.copier_stop_source_id = None

        # TP1 was already booked to total/daily PnL when the partial filled, so
        # only the runner's PnL is new. ``realized_usd`` is the whole-trade
        # figure used for win/loss classification. Hedge mode: a long profits
        # when price rises, a short when it falls.
        runner_pnl = (self.current_price - slot.entry_price) * _sign * exec_qty
        transfer_realized_usd = float(
            getattr(slot, "transfer_realized_usd", 0.0) or 0.0)
        realized_usd = (runner_pnl + slot.tp1_realized_usd
                        + transfer_realized_usd)
        self.total_realized_pnl += runner_pnl
        self.total_closed_trades += 1
        if realized_usd > 0:
            self.total_win_trades += 1

        # Track daily PnL
        self._add_daily_realized_pnl(runner_pnl)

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

        # Free the slot and release strategy. The same strategy must then wait
        # out STRATEGY_REENTRY_COOLDOWN_SECS before it can lease another slot.
        closed_hook = self._on_slot_closed(slot, reason)
        if inspect.isawaitable(closed_hook):
            await closed_hook
        strat.current_slot_no = None
        strat.last_exit_time = time.time()
        strat.last_exit_reason = reason
        await self._verify_and_forget_live_trade(slot)
        slot.reset()
        self.save_statistics()
        return True

    def _independent_entry_keys(self) -> set[str]:
        """Plugin keys allowed to bypass the shared funnel timing layer.

        The archive engine has no standalone entry plugins. The live engine
        declares its fixed-trust price-reaction signal here.
        """
        return {"PRICE_REACTION"}

    def _plugin_triggers(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame,
                         df_15m: pd.DataFrame, triggers: List[str],
                         current_price: float, lookback_high: float,
                         strict: bool, relaxed: bool) -> List[str]:
        """Overridable plugin signal hook. No-op in the archive engine."""
        return triggers

    def _mark_triggered(self, keys: List[str]) -> None:
        """Record the strategies that emitted a fresh, dispatchable trigger."""
        now = time.time()
        for key in keys:
            profile = self.strategy_pool.get(key)
            if profile is not None:
                profile.triggered_at = now

    def _plugin_update_proximity(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame,
                                 df_15m: pd.DataFrame, current_price: float,
                                 lookback_high: float, strict: bool,
                                 relaxed: bool) -> None:
        """Overridable plugin proximity hook. No-op in the archive engine."""
        return None

    def _pool_strategy(self, key: str):
        """Safe strategy_pool lookup.

        The v14.10 S/R catalog no longer registers the v14.9 builtin strategy
        keys. Hard-indexing those names raised KeyError and aborted the whole
        entry pass, so every lookup now degrades to ``None``.
        """
        return self.strategy_pool.get(key)

    def _set_proximity(self, key: str, value) -> None:
        strat = self.strategy_pool.get(key)
        if strat is not None:
            strat.proximity_pct = value

    def _can_trigger(self, key: str) -> bool:
        strat = self.strategy_pool.get(key)
        return strat is not None and not strat.in_position

    def _configure_strategy_slot(self, slot: "PhysicalSlot", strat: "StrategyProfile") -> None:
        """Apply strategy-preferred exit policy to a leased slot."""
        # Disjoint ownership: the strategy supplies its reward multiples and its
        # time stop. The engine keeps its own BE/trailing/SL policy on the slot.
        slot.tp1_r = _tp1_target_r(strat.tp1_r)
        slot.tp2_r = strat.tp2_r
        slot.time_stop_min = strat.time_stop_min * TIME_STOP_MULT
        # Consolidation / ranging phase: tighten exits so a quick reversal does
        # not give back gains. Early BE at +CONSOL_BE_R and early TP targets.
        consol = int(getattr(self, "market_state", 0)) == 2
        if consol:
            slot.be_r = CONSOL_BE_R
            slot.tp1_r = min(slot.tp1_r, CONSOL_TP1_R)
            slot.tp2_r = min(slot.tp2_r, CONSOL_TP2_R)
            slot.trailing_start_r = max(0.0, min(slot.trailing_start_r, CONSOL_BE_R))
            slot.trailing_distance_r = min(slot.trailing_distance_r, 0.25)
            dash_logger.info(
                f"📉 [CONSOLIDATION PHASE] Slot {slot.slot_no:02d} tightened: "
                f"BE @ +{CONSOL_BE_R:.2f}R, TP1 @ +{slot.tp1_r:.2f}R, TP2 @ +{slot.tp2_r:.2f}R")

    def _configure_consensus_slot(self, slot: "PhysicalSlot") -> None:
        """Apply broker-owned exits to a consensus fallback entry."""
        slot.tp1_r = _tp1_target_r(max(BROKER_CONSENSUS_TP1_R, 1e-9))
        slot.tp2_r = max(BROKER_CONSENSUS_TP2_R, slot.tp1_r)
        slot.be_r = BROKER_CONSENSUS_BE_R
        slot.time_stop_min = BROKER_CONSENSUS_TIME_STOP_MIN * TIME_STOP_MULT
        if (BROKER_CONSENSUS_TRAIL_START_R > 0 and
                BROKER_CONSENSUS_TRAIL_DISTANCE_R > 0):
            slot.trailing_start_r = BROKER_CONSENSUS_TRAIL_START_R
            slot.trailing_distance_r = BROKER_CONSENSUS_TRAIL_DISTANCE_R
        else:
            slot.trailing_start_r = 0.0
            slot.trailing_distance_r = 0.0

    def evaluate_and_route_signals(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame, df_15m: pd.DataFrame):
        """Multi-Timeframe Evaluation across 18 Pluggable Strategies & Sovereign Slot Dispatch."""
        if len(df_1m) < 65 or len(df_5m) < 45 or len(df_15m) < 25:
            return

        current_price = float(df_1m["close"].iloc[-1]) if self.current_price <= 0 else self.current_price
        lookback_high = float(df_1m["high"].iloc[-62:-2].max())
        lookback_low = float(df_1m["low"].iloc[-62:-2].min())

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
        self.entry_volume_ratio = (bar_volume / vol_ma20
                                   if vol_ma20 > 0 else 0.0)
        self.funnel_volume_ok = bool(self.entry_volume_ratio >= 0.85)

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
        # 1b. BULLISH FUNNEL MIRROR (for long entries)
        # -------------------------------------------------------------
        lookback_low = float(df_1m["low"].iloc[-62:-2].min())
        lower_wick = min(bar_open, bar_close) - bar_low
        is_bull_rejection = bool((lower_wick >= bar_body * 1.05) and (bar_close > bar_open))
        is_bull_engulf = bool((bar_close > bar_open) and ((bar_body / (bar_range + 1e-9)) > 0.55) and (bar_close > prev_close))
        self.funnel_candle_ok_long = bool(is_bull_rejection or is_bull_engulf)

        self.funnel_sweep_ok_long = bool(bar_low <= (lookback_low * 1.008) or bar_close <= (lookback_low * 1.010))

        self.funnel_volume_ok_long = bool(self.entry_volume_ratio >= 0.85)

        m15_pct_b_ok_long = bool(bb_pct_b.iloc[-2] >= 0.05)
        m15_cmf_ok_long = bool(cmf_15m.iloc[-2] >= 0.92)
        self.funnel_m15_ok_long = bool(m15_pct_b_ok_long and m15_cmf_ok_long)

        funnel_score_long = sum([self.funnel_candle_ok_long, self.funnel_sweep_ok_long,
                                  self.funnel_volume_ok_long, self.funnel_m15_ok_long])
        self.funnel_pass_strict_long = bool(funnel_score_long == 4)
        self.funnel_pass_relaxed_long = bool(funnel_score_long >= 2)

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
            self._set_proximity("FT_SNIPER", round(max(-100.0, min(120.0, ft_prox)), 1))
            ft_stoch_prox = ft_prox * 0.9 if ('stoch_rsi_k_val' in locals() and stoch_rsi_k_val <= stoch_rsi_d_val) else ft_prox * 0.5
            self._set_proximity("FT_STOCH", round(max(-100.0, min(120.0, ft_stoch_prox)), 1))
            # MFI Stoch Confluence
            mfi_prox = ((mfi_15m_val - 50.0) / 15.0) * 90.0 if 'mfi_15m_val' in locals() else -20.0
            self._set_proximity("MFI_STOCH", round(max(-100.0, min(90.0, mfi_prox)), 1))
            # CMO Sniper & CMO Volband
            cmo_prox = (cmo_val / 50.0) * 100.0 if 'cmo_val' in locals() else -20.0
            self._set_proximity("CMO_SNIPER", round(max(-100.0, min(120.0, cmo_prox)), 1))
            self._set_proximity("CMO_VOLBAND", round(max(-100.0, min(120.0, (cmo_val / 35.0) * 100.0)), 1))
            # Cycle DPO
            dpo_val = dpo_5m.iloc[-2] if len(dpo_5m) >= 2 else 0.0
            self._set_proximity("CYCLE_DPO", round(-dpo_val * 60.0, 1))
            # Hilbert Cycle Crest (Ehlers Sine Wave)
            if crest_flip:
                self._set_proximity("HILBERT_CREST", round(100.0 + (sine_curr * 20.0), 1))
            elif sine_curr > 0.15:
                lead_gap = lead_curr - sine_curr
                self._set_proximity("HILBERT_CREST", round(max(-50.0, min(95.0, (1.0 - lead_gap / 0.60) * 100.0)), 1))
            else:
                self._set_proximity("HILBERT_CREST", round(max(-100.0, sine_curr * 100.0), 1))
            # Carter Squeeze Breakout
            self._set_proximity("CARTER_SQZ", round(85.0 if is_squeezed else -30.0, 1))
            # Momentum PPO Pulse & Trend KST
            self._set_proximity("MOM_PPO", round(max(-100.0, min(120.0, -float(ppo.iloc[-2]) * 150.0)), 1))
            self._set_proximity("TREND_KST", round(max(-100.0, min(120.0, -float(kst.iloc[-2]) * 100.0)), 1))
            # Fractal Wavelet Confluence
            if sig_fractal_wav:
                self._set_proximity("FRACTAL_WAV", 100.0)
            else:
                fcb_prox = (rolling_high_10.iloc[-2] / (fcb_upper.iloc[-2] + 1e-9) - 0.990) / 0.010 * 50.0
                wav_prox = 50.0 if d2_turning else -20.0
                self._set_proximity("FRACTAL_WAV", round(max(-100.0, min(95.0, fcb_prox + wav_prox)), 1))
            # Wavelet Confluence
            self._set_proximity("WAVELET_OSC", 100.0 if sig_wavelet else -25.0)
            # Hybrids
            self._set_proximity("HYBRID_CMO_RIBBON", round((cmo_prox + (100.0 if sig_ribbon else -15.0)) / 2.0, 1))
            self._set_proximity("HYBRID_WAV_RIBBON", 100.0 if (sig_wavelet and sig_ribbon) else -20.0)

        if len(df_15m) >= 25:
            # Elder Ray
            d_bear = bear_p.iloc[-2] - bear_p.iloc[-3]
            scale = abs(bear_p.iloc[-3]) + 1e-6
            self._set_proximity("ELDER_RAY", round((-d_bear / scale) * 100.0, 1))
            # CVD Acceleration Sniper & Taker Delta Burst (PF 30.74 & PF 29.81 Titans)
            mean_vol_15 = np.mean(vols_15[-11:-1]) + 1e-9
            norm_accel = accel / mean_vol_15
            norm_vel = delta_velocity / mean_vol_15
            self._set_proximity("CVD_ACCEL_SNIPER", round(max(-100.0, min(120.0, -norm_accel * 120.0)), 1))
            self._set_proximity("TAKER_DELTA_BURST", round(max(-100.0, min(120.0, (-norm_vel - norm_accel) * 60.0)), 1))
            # Prop Shield VWAS Session
            vwas_diff_pct = ((vwas_20ma.iloc[-2] - spread.iloc[-2]) / (vwas_20ma.iloc[-2] + 1e-9)) * 100.0 if not pd.isna(vwas_20ma.iloc[-2]) else 0.0
            self._set_proximity("PROP_VWAS", round(max(-100.0, min(120.0, vwas_diff_pct)), 1))
            # Global CVD Divergence (30-bar swing high failure)
            if bar_high > prev_h_30:
                cvd_ratio = curr_cvd_30 / (prev_cvd_30 + 1e-9) if prev_cvd_30 > 0 else 1.0
                if cvd_ratio < 0.70:
                    self._set_proximity("GLOBAL_CVD", round(100.0 + (0.70 - cvd_ratio) * 100.0, 1))
                else:
                    self._set_proximity("GLOBAL_CVD", round((1.0 - cvd_ratio) * 100.0, 1))
            else:
                dist_to_peak = (bar_high / (prev_h_30 + 1e-9) - 1.0) * 100.0
                self._set_proximity("GLOBAL_CVD", round(max(-100.0, min(90.0, dist_to_peak * 20.0)), 1))
            # Apex AVWAP Confluence Master
            vwap_4h_dist_pct = ((bar_high / (vwap_4h_val + 1e-9) - 1.0) * 100.0)
            prox_avwap = max(0.0, min(100.0, (1.0 - abs(vwap_4h_dist_pct) / 0.50) * 100.0))
            if sig_apex_conf:
                self._set_proximity("APEX_CONF", 100.0)
            else:
                self._set_proximity("APEX_CONF", round(min(prox_avwap, max(-50.0, vwas_diff_pct)), 1))

        # OBI Round Number Sweep ($2.50 Major vs $1.00 Round)
        dist_25 = abs(current_price - round(current_price / 2.5) * 2.5)
        dist_10 = abs(current_price - round(current_price / 1.0) * 1.0)
        obi_prox_25 = (0.25 - dist_25) / 0.25 * 100.0 if upper_wick > bar_body else -20.0
        obi_prox_10 = (0.20 - dist_10) / 0.20 * 100.0 if upper_wick > bar_body else -20.0
        self._set_proximity("OBI_ROUND_25", round(max(-100.0, min(120.0, obi_prox_25)), 1))
        self._set_proximity("OBI_ROUND_1", round(max(-100.0, min(120.0, obi_prox_10)), 1))

        sig_obi_25 = bool(dist_25 <= 0.20 and upper_wick >= bar_body * 1.2 and bar_close < bar_open)
        sig_obi_1 = bool(dist_10 <= 0.15 and upper_wick >= bar_body * 1.1 and bar_close < bar_open)

        # The long overlay trades the opposite regime, so it is evaluated before
        # the short-only macro gate. Every long path shares one safeguard: a
        # completed 1m turn plus rising RSI or positive momentum. Rule 1 enters
        # a 1x probe from the extreme-oversold band and scales to 2x only after
        # RSI reclaims 30 with the full bull filter. Rules 2 and 3 stay at 1x.
        recovery_long = False
        reclaim_long = False
        if ENABLE_LONG_BULL:
            ema60_1m = float(df_1m["close"].iloc[-60:].ewm(span=60, adjust=False).mean().iloc[-1])
            bar_ts = pd.to_datetime(float(df_1m["timestamp"].iloc[-1]), unit="s", utc=True)
            session_ok = LONG_BULL_SESSION_START <= bar_ts.hour < LONG_BULL_SESSION_END
            bullish_1m = bool(bar_close > bar_open and bar_close > ema60_1m)
            safeguard_ok, safeguard_reason = self._long_entry_safeguard(
                df_1m, bullish_1m, bool(bar_close > ema60_1m))
            long_trigger = bool(
                bullish_1m
                and self.macro_adx_1h >= LONG_BULL_MIN_ADX
                and session_ok
                and safeguard_ok
            )
            # RSI > 30 after the extreme-oversold latch: the 2x confirmation
            # opportunity. Requiring the full bull filter prevents a weak bounce
            # from receiving the full allocation.
            recovery_confirmed = bool(
                getattr(self, "long_bull_active", False)
                and getattr(self, "long_bull_recovery", False)
                and float(self.rsi_1h) > 30.0
                and LONG_RECOVERY_STAGE2
                and self.bull_regime
                and safeguard_ok
                and self.macro_adx_1h >= LONG_BULL_MIN_ADX
                and session_ok
            )
            recovery_long = self._rsi_recovery_long_ok(
                float(self.rsi_1h),
                bullish_bar=bool(bar_close > bar_open),
                close_above_ema60=bool(bar_close > ema60_1m),
                adx_ok=bool(self.macro_adx_1h >= LONG_BULL_MIN_ADX),
                session_ok=bool(session_ok),
                safeguard=bool(safeguard_ok),
            )
            reclaim_long = bool(
                not recovery_long
                and self.bull_regime
                and self._rsi_reclaim_long_ok(
                    float(self.rsi_1h), bull_confirm=True,
                    safeguard=bool(safeguard_ok), consume=False)
            )
            if recovery_long:
                dash_logger.info(
                    f"🌱 [RSI RECOVERY LONG] 1H RSI {self.rsi_1h:.1f} recovered "
                    f"from <=20; relaxed-bull 1x probe ({safeguard_reason})."
                )
            if reclaim_long:
                count_dip = getattr(self, "_rsi_normal_dip_seen", False)
                dash_logger.info(
                    f"🌱 [RSI RECLAIM LONG] 1H RSI {self.rsi_1h:.1f} reclaimed 30 "
                    f"after a normal-RSI dip (latched={bool(count_dip)}); "
                    f"confirmed-bull 1x entry.")
            trigger_long = bool(long_trigger or recovery_long or reclaim_long)
            if (trigger_long and SUPERTREND_FILTER_ENABLED and SUPERTREND_LONG_FILTER
                    and self.supertrend_4h != 0 and self.supertrend_4h != 1):
                trigger_long = False
            if trigger_long:
                # The vote-driven gate is the only hard direction rule for
                # longs too: price above VWAP + long liquidity, or a PRIORITY
                # LONG vote. Everything else only casts a vote.
                gate = self.entry_direction_gate("long", current_price)
                if not gate["allowed"]:
                    self.liq_blocked_longs += 1
                    dash_logger.info(
                        f"🛡️ [ENTRY GATE] Long blocked: {gate['reason']}.")
                    trigger_long = False
                else:
                    dash_logger.info(
                        f"🗳️ [ENTRY GATE] Long allowed ({gate['mode']}, "
                        f"x{float(gate.get('leverage') or 0):.0f} cap): "
                        f"{gate['reason']}.")
                    liq_guard = self.liquidation_entry_guard("long")
                    if not liq_guard["ok"]:
                        dash_logger.info(
                            f"🗳️ [LIQUIDATION] Long adverse "
                            f"({liq_guard['reason']}); vote-only.")
                    depth_guard = self.depth_entry_guard("long")
                    if not depth_guard["ok"]:
                        dash_logger.info(
                            f"🗳️ [DEPTH] Long adverse "
                            f"({depth_guard['reason']}); vote-only.")
            self._manage_long_bull(current_price, trigger_long,
                                   recovery=bool(recovery_long),
                                   confirm=bool(recovery_confirmed))
            if reclaim_long and self.long_bull_active:
                self._consume_rsi_reclaim_long()

        # --- DISPATCH TO SOVEREIGN SLOTS ---
        # RSI >30 keeps the normal macro rule. Inside 20-30 the shared RSI
        # policy may replace the macro gate with a 1x probe when the required
        # short-entry and funnel conditions pass. RSI <=20 blocks outright.
        profile = short_volume_profile_from_bars(df_1m.iloc[:-1])
        profile_prev = short_volume_profile_from_bars(df_1m.iloc[:-2])
        if profile is not None:
            self.volume_profile_poc_1h = profile["poc"]
            self.volume_profile_vah_1h = profile["vah"]
            self.volume_profile_poc_prev_1h = (
                profile_prev["poc"] if profile_prev is not None else 0.0)
        short_decision = self.short_entry_decision(current_price)
        short_entry_ok = short_decision["mode"] != "block"
        self.volume_probe_active = short_decision["mode"] == "volume_probe"
        rsi_mode = self.update_rsi_short_policy(
            float(self.rsi_1h),
            bool(short_entry_ok),
            bool(self.funnel_pass_strict),
            bool(self.funnel_pass_relaxed),
        )
        # Traffic-owned live engines use the traffic light as the sole entry
        # permission gate. RSI, macro, and Supertrend remain advisory context
        # and size inputs; the funnel below remains the timing layer.
        if not getattr(self, "traffic_gate_owned", False):
            if rsi_mode == "block":
                return
            if not self.macro_pass and rsi_mode not in ("probe_down", "probe_up"):
                return
            # Supertrend regime (ported from harness): only short when the 4H
            # Supertrend is bearish. RSI probe bands are exempt (they have their
            # own 1x-only rule and already require funnel confirmation).
            if (SUPERTREND_FILTER_ENABLED and self.supertrend_4h != 0
                    and rsi_mode not in ("probe_down", "probe_up")
                    and self.supertrend_4h != -1):
                return

        recent_15m_high = df_1m["high"].iloc[-15:].max() if len(df_1m) >= 15 else lookback_high
        recent_15m_low = df_1m["low"].iloc[-15:].min() if len(df_1m) >= 15 else lookback_low
        anchor_high = max(lookback_high, bar_high) if not pd.isna(lookback_high) else recent_15m_high
        anchor_low = min(lookback_low, bar_low) if not pd.isna(lookback_low) else recent_15m_low

        self._plugin_update_proximity(df_1m, df_5m, df_15m, current_price,
                                      anchor_high, self.funnel_pass_strict,
                                      self.funnel_pass_relaxed)

        # 1. Check Scale-In for Stage 1 Probes across active slots
        # Mandatory Rule: "only if it pass strict allow full if not above 90 and not below 50"
        for s in self.slots.values():
            if s.occupied and s.scale_stage == 1 and s.active_strat_key:
                strat = self.strategy_pool[s.active_strat_key]
                if (rsi_mode not in ("probe_down", "probe_up") and not self.volume_probe_active
                        and s.max_lev > 1.0 and self.funnel_pass_strict
                        and (STAGE2_PROX_MIN <= strat.proximity_pct <= STAGE2_PROX_MAX)):
                    dash_logger.info(f"🚀 [SCALE-IN TRIGGERED: SLOT-{s.slot_no:02d} | {strat.key}] Strict 4-4 confirmed & Proximity +{strat.proximity_pct:.0f}% in [50%, 90%]. Upgrading from 1x Probe to Full {s.max_lev:.0f}x Leverage!")
                    asyncio.create_task(self.scale_in_slot(s.slot_no, current_price, anchor_high))

        # Traffic-owned live entries have already passed the single permission
        # gate. The strategy trigger plus funnel is the timing layer: normal
        # strategies wait for the funnel, while declared independent plugin
        # signals (for example PRICE_REACTION) must still reach _plugin_triggers.
        independent_keys = set(self._independent_entry_keys())
        if (getattr(self, "traffic_gate_owned", False)
                and not (self.funnel_pass_strict or self.funnel_pass_relaxed)
                and not independent_keys):
            dash_logger.info(
                "⏳ [ENTRY TIMING] WAIT FUNNEL: traffic allowed, but the "
                "strategy funnel has not confirmed a setup yet.")
            return

        # 2. Collect Valid Strategy Triggers: Strict 4-4 (Full Lev Eligible) or Relaxed >= 2/4 (1x Probe Only)
        block_relaxed = bool(
            BLOCK_RELAXED_ENTRIES and not self.funnel_pass_strict
            # 1m candle must NOT block entries:
            # any 2 of {sweep, volume, m15} passing is sufficient for relaxed entries
            # candle is treated as a bonus flag, never a blocker
            and sum([self.funnel_sweep_ok, self.funnel_volume_ok,
                     self.funnel_m15_ok]) < 2
            and rsi_mode not in ("probe_down", "probe_up")
            and not self.volume_probe_active)
        if block_relaxed and not independent_keys:
            return
        triggers = []
        # Microstructure Round-Number sweeps (self-contained order-book sweeps).
        # Traffic-owned live books still require funnel timing for every normal
        # strategy; independent plugin keys are added later by _plugin_triggers.
        normal_timing_ok = (
            not getattr(self, "traffic_gate_owned", False)
            or self.funnel_pass_strict or self.funnel_pass_relaxed)
        if normal_timing_ok and not block_relaxed:
            if self._can_trigger("OBI_ROUND_25") and sig_obi_25:
                triggers.append("OBI_ROUND_25")
            if self._can_trigger("OBI_ROUND_1") and sig_obi_1:
                triggers.append("OBI_ROUND_1")

        # All other strategies trigger if strict 4-4 OR relaxed (>= 2/4)
        # passes.  Independent plugins may still run when relaxed entries are
        # intentionally blocked; they must not re-open the normal cohort.
        if ((self.funnel_pass_strict or self.funnel_pass_relaxed)
                and not block_relaxed):
            # === Tier 1 Snipers (5x Dedicated Leverage | 30.0% Tier Budget) ===
            if self._can_trigger("CVD_ACCEL_SNIPER") and sig_cvd_accel:
                triggers.append("CVD_ACCEL_SNIPER")
            if self._can_trigger("TAKER_DELTA_BURST") and sig_taker_delta:
                triggers.append("TAKER_DELTA_BURST")
            if self._can_trigger("MFI_STOCH") and sig_mfi_stoch:
                triggers.append("MFI_STOCH")
            if self._can_trigger("FT_SNIPER") and sig_ft:
                triggers.append("FT_SNIPER")
            if self._can_trigger("CMO_SNIPER") and sig_cmo:
                triggers.append("CMO_SNIPER")
            if self._can_trigger("FT_STOCH") and sig_ft_stoch:
                triggers.append("FT_STOCH")
            if self._can_trigger("HILBERT_CREST") and sig_hilbert:
                triggers.append("HILBERT_CREST")

            # === Tier 2 Swings (4x Dedicated Leverage | 25.0% Tier Budget) ===
            if self._can_trigger("HYBRID_CMO_RIBBON") and (sig_cmo_vol and sig_ribbon):
                triggers.append("HYBRID_CMO_RIBBON")
            if self._can_trigger("HYBRID_WAV_RIBBON") and (sig_wavelet and sig_ribbon):
                triggers.append("HYBRID_WAV_RIBBON")
            if self._can_trigger("CARTER_SQZ") and sig_sqz:
                triggers.append("CARTER_SQZ")
            if self._can_trigger("ELDER_RAY") and sig_elder:
                triggers.append("ELDER_RAY")
            if self._can_trigger("MOM_PPO") and sig_ppo:
                triggers.append("MOM_PPO")
            if self._can_trigger("GLOBAL_CVD") and sig_global_cvd:
                triggers.append("GLOBAL_CVD")
            if self._can_trigger("FRACTAL_WAV") and sig_fractal_wav:
                triggers.append("FRACTAL_WAV")

            # === Tier 3 Runners (3x Dedicated Leverage | 3.5% Budget) ===
            if self._can_trigger("CYCLE_DPO") and sig_dpo:
                triggers.append("CYCLE_DPO")
            if self._can_trigger("CMO_VOLBAND") and sig_cmo_vol:
                triggers.append("CMO_VOLBAND")
            if self._can_trigger("WAVELET_OSC") and sig_wavelet:
                triggers.append("WAVELET_OSC")
            if self._can_trigger("TREND_KST") and sig_kst:
                triggers.append("TREND_KST")
            if self._can_trigger("PROP_VWAS") and sig_vwas:
                triggers.append("PROP_VWAS")
            if self._can_trigger("APEX_CONF") and sig_apex_conf:
                triggers.append("APEX_CONF")

        # Optional plugin hook. The standalone engine installs plugin-owned
        # strategies here; the archive engine leaves this as a no-op.
        triggers = self._plugin_triggers(df_1m, df_5m, df_15m, triggers,
                                         current_price, lookback_high,
                                         self.funnel_pass_strict,
                                         self.funnel_pass_relaxed)

        # Disabled strategies must not contribute signals, waiting-list items,
        # or preemption candidates. The dispatcher below relies on this list.
        triggers = [k for k in triggers if (self.strategy_pool.get(k) is not None and self.strategy_pool[k].enabled)]
        self._mark_triggered(triggers)

        now = time.time()
        occupied_count = len([s for s in self.slots.values() if s.occupied])
        last_any_entry = max([s.entry_time for s in self.slots.values() if s.occupied] or [0.0])
        entry_pacing_active = (now - last_any_entry) < 10.0

        # Enforce 10-Slot Hard Ceiling -> Queue in Waiting List
        if occupied_count >= len(self.slots):
            for strat_key in triggers:
                if not any(item['strat'] == strat_key for item in self.waiting_queue):
                    self.waiting_queue.append({'strat': strat_key, 'time': now, 'price': current_price})
                    dash_logger.info(f"📋 [WAITING LIST] All 8 physical slots occupied! Strategy [{strat_key}] queued.")
            return

        has_independent_trigger = any(
            key in independent_keys for key in triggers)

        # Check Waiting Queue if a slot is free. An independent zone touch
        # must not be replaced by an older queued normal strategy.
        if (self.waiting_queue and occupied_count < len(self.slots)
                and not entry_pacing_active and not has_independent_trigger):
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
        if (triggers and (not entry_pacing_active or has_independent_trigger)
                and occupied_count < len(self.slots)):
            triggers.sort(key=lambda k: self.strategy_pool[k].weight, reverse=True)
            dispatch_candidates = []
            for chosen_strat_key in triggers:
                chosen_strat = self.strategy_pool[chosen_strat_key]
                # Pre-filter to avoid picking exhausted signals or strategies
                # currently in cooldown. PRICE_REACTION is independent and
                # fixed-trust, so a fresh zone touch is not muted by the
                # generic strategy re-entry cooldown.
                if chosen_strat.in_position or (
                        chosen_strat_key not in independent_keys
                        and now - chosen_strat.last_exit_time
                        < STRATEGY_REENTRY_COOLDOWN_SECS):
                    continue
                # Legacy exhaustion filter. It only makes sense for the v14.9
                # builtin strategies, where a proximity above 90 meant the move
                # was already stretched. S/R plugins report closeness-to-level
                # on a 0-99 scale, so a high reading is the *best* entry, not
                # an exhausted one; never let it block plugin signals.
                is_plugin_signal = chosen_strat_key in getattr(
                    self, "_strat_entry_meta", {})
                if (not is_plugin_signal
                        and (chosen_strat.proximity_pct > 90.0
                             or chosen_strat.proximity_pct < 0.0)):
                    continue
                signal_meta = (getattr(self, "_strat_entry_meta", {}) or {}).get(
                    chosen_strat_key) or {}
                signal_direction = str(
                    signal_meta.get("side") or "short").strip().lower()
                if signal_direction not in ("long", "short"):
                    signal_direction = "short"

                if not self.has_free_slot_for(signal_direction):
                    preempt_slot = self.select_preempting_slot(
                        chosen_strat_key, current_price,
                        strict=self.funnel_pass_strict, relaxed=self.funnel_pass_relaxed,
                    )
                    if preempt_slot is not None:
                        new_score = chosen_strat.last_conviction_score
                        dash_logger.info(
                            f"🔁 [CONVICTION PREEMPT] [{chosen_strat_key}] score {new_score:.1f} "
                            f"> SLOT-{preempt_slot.slot_no:02d} [{preempt_slot.active_strat_key}] "
                            f"score {preempt_slot.conviction_score:.1f}. Closing and replacing."
                        )
                        asyncio.create_task(self._preempt_and_enter(
                            preempt_slot.slot_no, chosen_strat_key, current_price,
                            anchor_high, anchor_low,
                            self.funnel_pass_strict, self.funnel_pass_relaxed,
                            new_score, signal_direction,
                        ))
                        break

                # Broker conviction routing: the signal only has to trigger;
                # the broker selects the slot and the slot owns SL/TP/BE policy.
                target_slot = self.select_conviction_slot(
                    chosen_strat_key, current_price,
                    direction=signal_direction,
                    strict=self.funnel_pass_strict, relaxed=self.funnel_pass_relaxed,
                )

                if target_slot:
                    target_slot.conviction_score = chosen_strat.last_conviction_score
                    dash_logger.info(f"🎯 [CONVICTION DISPATCH] [{chosen_strat_key}] -> {chosen_strat.last_conviction} (score {chosen_strat.last_conviction_score:.1f}) -> [SLOT-{target_slot.slot_no:02d} | {target_slot.conviction} {target_slot.max_lev:.0f}x].")
                    dispatch_candidates.append(
                        (target_slot.slot_no, chosen_strat_key, signal_direction))
            if dispatch_candidates:
                # Try candidates in priority order until one actually fills.
                # Breaking on the first *scheduled* entry let a strategy whose
                # TP-room/spread/Gate order failed block every valid trigger
                # behind it (head-of-line blocking).
                active_dispatch = getattr(self, "_dispatch_task", None)
                if active_dispatch is None or active_dispatch.done():
                    try:
                        self._dispatch_task = asyncio.create_task(
                            self._dispatch_and_notify(
                                dispatch_candidates, current_price, anchor_high,
                                self.funnel_pass_strict, self.funnel_pass_relaxed,
                                self.volume_probe_active, anchor_low))
                    except RuntimeError:
                        pass
        elif triggers and entry_pacing_active:
            dash_logger.info(f"⏳ [ENTRY PACING] {len(triggers)} strike signals ready, pacing entry ({10.0 - (now - last_any_entry):.1f}s left).")

    async def _dispatch_first_fill(self, candidates, current_price, anchor_high,
                                   strict: bool, relaxed: bool,
                                   volume_probe: bool,
                                   anchor_low: float = 0.0) -> Optional[dict]:
        """Allocate the first candidate and return its verified fill record."""
        for candidate in candidates:
            if len(candidate) >= 3:
                slot_no, strat_key, direction = candidate[:3]
            else:
                slot_no, strat_key = candidate[:2]
                direction = "short"
            slot = self.slots.get(slot_no)
            if slot is None or slot.occupied:
                continue
            strat = self.strategy_pool.get(strat_key)
            if strat is None or strat.in_position or not strat.enabled:
                continue
            try:
                await self.allocate_and_enter(
                    slot_no, strat_key, current_price, anchor_high,
                    anchor_low=anchor_low, direction=direction,
                    is_strict=strict, volume_probe=volume_probe)
            except Exception as exc:
                logger.debug(f"dispatch {strat_key} failed: {exc}")
            if slot.occupied and slot.active_strat_key == strat_key:
                strat = self.strategy_pool.get(strat_key)
                entry_price = float(slot.entry_price or current_price or 0.0)
                size = float(slot.size or 0.0)
                return {
                    "slot_no": int(slot.slot_no),
                    "strat_key": strat_key,
                    "market": str(getattr(self, "market", "") or ""),
                    "side": str(slot.direction or "short").upper(),
                    "entry_price": entry_price,
                    "size": size,
                    "notional": size * entry_price,
                    "leverage": float(getattr(slot, "entry_lev", 0.0) or 0.0),
                    "leverage_cap": float(
                        getattr(slot, "entry_cap", 0.0)
                        or getattr(slot, "max_lev", 0.0) or 0.0),
                    "conviction": str(
                        getattr(strat, "last_conviction", "") or slot.conviction or ""),
                    "score": float(
                        getattr(strat, "last_conviction_score", 0.0)
                        or slot.conviction_score or 0.0),
                    "paper": bool(getattr(self, "dry_run", False)),
                    "entry_time": float(
                        getattr(slot, "entry_time", 0.0) or time.time()),
                }
        return None

    def _governor_fill_message(self, fill: dict) -> str:
        header = ("✅ V14 PAPER FILL" if fill.get("paper")
                  else "✅ V14 ENTRY EXECUTED")
        mode = "PAPER" if fill.get("paper") else "LIVE"
        market = fill.get("market") or "MARKET"
        side = str(fill.get("side") or "SHORT").upper()
        slot_no = int(fill.get("slot_no") or 0)
        strat_key = fill.get("strat_key") or "UNKNOWN"
        conviction = fill.get("conviction") or "UNKNOWN"
        score = float(fill.get("score") or 0.0)
        entry_price = float(fill.get("entry_price") or 0.0)
        size = float(fill.get("size") or 0.0)
        notional = float(fill.get("notional") or 0.0)
        leverage = float(fill.get("leverage") or 0.0)
        leverage_cap = float(fill.get("leverage_cap") or 0.0)
        return (
            f"{header}\n"
            f"{market} | {side} | {mode}\n"
            f"SLOT-{slot_no:02d} | {strat_key}\n"
            f"Conviction: {conviction} | Score: {score:.1f}\n"
            f"Entry: ${entry_price:,.4f} | Size: {size:,.4f} | "
            f"Notional: ${notional:,.2f}\n"
            f"Effective leverage: {leverage:.2f}x | "
            f"Ceiling: {leverage_cap:.1f}x"
        )

    async def _dispatch_and_notify(self, candidates, current_price, anchor_high,
                                   strict: bool, relaxed: bool,
                                   volume_probe: bool,
                                   anchor_low: float = 0.0) -> Optional[dict]:
        """Dispatch once, then notify Telegram only after a verified fill."""
        try:
            fill = await self._dispatch_first_fill(
                candidates, current_price, anchor_high,
                strict, relaxed, volume_probe, anchor_low)
            if not fill:
                return None
            telegram = getattr(self, "telegram", None)
            if telegram is not None and getattr(telegram, "enabled", False):
                stamp = int(float(fill.get("entry_time") or time.time()) * 1000)
                key = (f"governor_fill:{int(fill.get('slot_no') or 0)}:"
                       f"{fill.get('strat_key') or 'unknown'}:{stamp}")
                try:
                    await telegram.send(
                        self._governor_fill_message(fill), key=key)
                except Exception as exc:
                    logger.debug(f"verified entry Telegram alert failed: {exc}")
            return fill
        finally:
            self._dispatch_task = None

    async def _preempt_and_enter(self, slot_no: int, strat_key: str,
                                 price: float, lookback_high: float, lookback_low: float,
                                 strict: bool, relaxed: bool, score: float,
                                 direction: str = "short") -> None:
        """Close a weaker same-tier slot and reopen it with the stronger signal."""
        slot = self.slots.get(slot_no)
        if slot is None:
            return
        await self.close_slot(slot, reason="CONVICTION_PREEMPT")
        if slot.occupied:
            return
        slot.conviction_score = score
        meta = (getattr(self, "_strat_entry_meta", {}) or {}).get(strat_key) or {}
        side = str(meta.get("side") or direction or "short").strip().lower()
        if side not in ("long", "short"):
            side = "short"
        await self.allocate_and_enter(slot.slot_no, strat_key, price, lookback_high,
                                      anchor_low=lookback_low, direction=side,
                                      is_strict=strict,
                                      volume_probe=bool(self.volume_probe_active))

    def manage_long_bull_exits(self, price: float) -> None:
        """Intrabar exit check for the fixed-1x long overlay."""
        if not ENABLE_LONG_BULL or not self.long_bull_active:
            return
        self._ratchet_long_stop(price)
        elapsed_min = (time.time() - self.long_bull_entry_time) / 60.0

        # TELEMETRY EARLY EXIT (long): if price drops more than LONG_EARLY_EXIT_ADV_PCT
        # below entry within the first LONG_EARLY_EXIT_MINS, exit before the
        # regime-exit can bleed into a large loss. Only fires on adverse move.
        if (elapsed_min <= LONG_EARLY_EXIT_MINS
                and self.long_bull_entry > 0
                and price <= self.long_bull_entry * (1.0 - LONG_EARLY_EXIT_ADV_PCT / 100.0)):
            dash_logger.info(
                f"🩸 [LONG EARLY EXIT] price ${price:.2f} fell "
                f"{LONG_EARLY_EXIT_ADV_PCT}% below entry ${self.long_bull_entry:.2f} "
                f"after {elapsed_min:.0f}m — cutting loss before regime bleed.")
            self._close_long_bull(price, "LONG_EARLY_EXIT")
            return

        if price <= self.long_bull_sl:
            self._close_long_bull(price, "LONG_SL")
        elif (not LONG_BULL_PURE_RUNNER and not self.long_bull_tp1_hit
              and self.long_bull_tp1 > 0 and price >= self.long_bull_tp1):
            # Non-runner model: trim TP1, then let the trailing stop manage the rest.
            self._trim_long_bull_tp1(price)
        elif TIME_STOPS_ENABLED and elapsed_min >= LONG_BULL_TIME_STOP_MIN:
            self._close_long_bull(price, "LONG_TIME_STOP")

    def _trim_long_bull_tp1(self, price: float) -> None:
        """Realize the configured TP1 fraction and protect the runner at BE."""
        if not self.long_bull_active or self.long_bull_tp1_hit:
            return
        trim_qty = round(self.long_bull_size * LONG_BULL_TP1_TRIM_PCT, 1)
        remaining = round(self.long_bull_size - trim_qty, 1)
        if trim_qty < 0.1 or remaining < 0.1:
            self._close_long_bull(price, "LONG_TP1_FULL_CLEAN")
            return
        realized = (price - self.long_bull_entry) * trim_qty
        self.long_bull_tp1_realized += realized
        self.total_realized_pnl += realized
        self._add_daily_realized_pnl(realized)
        if hasattr(self.exchange, "close_long"):
            self.exchange.close_long(trim_qty, price, reason="LONG_TP1",
                                     strategy="LONG_BULL")
        elif not self.dry_run:
            asyncio.create_task(self._submit_long_exit(trim_qty))
        self.long_bull_size = remaining
        self.long_bull_tp1_hit = True
        self.long_bull_be_active = True
        self.long_bull_tp1_dist = max(abs(price - self.long_bull_entry), 0.0)
        # Universal: lock +0.2R of profit after TP1 (0.2 x TP1 distance).
        long_tp1_dist = max(abs(price - self.long_bull_entry), 0.0)
        lock_price = self.long_bull_entry + TP1_LOCK_R * long_tp1_dist
        self.long_bull_sl = max(self.long_bull_sl, lock_price)
        self._rearm_long_stop_async()
        dash_logger.info(
            f"💰 [LONG TP1] Trimmed {trim_qty:.1f} SOL at ${price:.2f} | "
            f"Realized ${realized:+.2f} | Runner {remaining:.1f} SOL stopped at BE."
        )
        self.save_statistics()

    def _ratchet_long_stop(self, price: float) -> None:
        """Move the long's protective stop to BE, then trail it upward.

        R is measured against the original entry stop, not the ratcheted stop,
        so BE and trailing thresholds stay stable for the life of the trade.
        """
        risk = self.long_bull_entry - self.long_bull_initial_sl
        if risk <= 0:
            return
        self.long_bull_peak = max(getattr(self, "long_bull_peak", self.long_bull_entry), price)
        self.long_bull_mae = max(getattr(self, "long_bull_mae", 0.0),
                                 (self.long_bull_entry - price) / max(self.long_bull_entry, 1e-9) * 100.0)
        self.long_bull_mfe = max(getattr(self, "long_bull_mfe", 0.0),
                                 (price - self.long_bull_entry) / max(self.long_bull_entry, 1e-9) * 100.0)
        if LONG_BULL_METHOD == "chandelier" and LONG_BULL_CHANDELIER_1H_ATR > 0:
            chandelier = round(self.long_bull_peak - LONG_BULL_CHANDELIER_1H_ATR * self.macro_atr_1h, 2)
            if chandelier > self.long_bull_sl:
                self.long_bull_sl = chandelier
                self.long_bull_trail_active = True
                self._rearm_long_stop_async()
        favorable_r = (price - self.long_bull_entry) / risk
        new_stop = float(self.long_bull_sl)
        # Combined BE + trailing for the long overlay: both arm at the same
        # trigger (BE_AUTO_ARM_R). The trail starts wide (1R) and tightens
        # toward 0.5R as profit grows to TRAIL_TIGHTEN_AT_R.
        long_be_trigger_r = LONG_BULL_BE_R
        if BE_AUTO_ARM_R > 0:
            long_be_trigger_r = (min(long_be_trigger_r, BE_AUTO_ARM_R)
                                 if long_be_trigger_r > 0 else BE_AUTO_ARM_R)
        arm_trigger = long_be_trigger_r + BE_ARM_OFFSET_R
        if long_be_trigger_r > 0 and not self.long_bull_be_active and favorable_r >= arm_trigger:
            auto_armed = (BE_AUTO_ARM_R > 0
                          and long_be_trigger_r <= BE_AUTO_ARM_R + 1e-9)
            lock_r = (max(LONG_BULL_BE_LOCK_R, BE_AUTO_LOCK_R)
                      if auto_armed else LONG_BULL_BE_LOCK_R)
            new_stop = max(new_stop, self.long_bull_entry + lock_r * risk)
            self.long_bull_be_active = True
        if TRAIL_ARM_WITH_BE:
            long_trail_active = self.long_bull_be_active
            long_trail_start_r = arm_trigger
        else:
            long_trail_active = True
            long_trail_start_r = LONG_BULL_TRAIL_START_R
        if (long_trail_active and TRAIL_DISTANCE_START_R > 0
                and favorable_r >= long_trail_start_r):
            span = max(TRAIL_TIGHTEN_AT_R - long_trail_start_r, 1e-9)
            frac = min(1.0, max(0.0, (favorable_r - long_trail_start_r) / span))
            dist_r = (TRAIL_DISTANCE_START_R
                      + (TRAIL_DISTANCE_END_R - TRAIL_DISTANCE_START_R) * frac)
            new_stop = max(new_stop, price - dist_r * risk)
            self.long_bull_trail_active = True
        # Post-TP1 runner trail: distance = the TP1 distance, same as the short side.
        if self.long_bull_tp1_hit and getattr(self, "long_bull_tp1_dist", 0.0) > 0:
            new_stop = max(new_stop, price - self.long_bull_tp1_dist)
            self.long_bull_trail_active = True
        new_stop = round(new_stop, 2)
        if new_stop > self.long_bull_sl:
            self.long_bull_sl = new_stop
            self._rearm_long_stop_async()

    def _rearm_long_stop_async(self) -> None:
        if self.dry_run:
            return
        try:
            asyncio.get_running_loop().create_task(self.arm_long_exchange_stop())
        except RuntimeError:
            pass

    def update_long_bull_regime(self, price: float) -> None:
        """Count confirmed regime-loss bars and exit without 1m whipsaw."""
        if not ENABLE_LONG_BULL or not self.long_bull_active:
            return
        self.long_bull_bars_held += 1
        if self.bull_regime:
            self.long_bull_regime_break_bars = 0
            return
        self.long_bull_regime_break_bars += 1
        elapsed_min = self.long_bull_bars_held
        if (elapsed_min >= LONG_BULL_MIN_HOLD_MIN and
                self.long_bull_regime_break_bars >= LONG_BULL_REGIME_CONFIRM_BARS):
            self._close_long_bull(price, "LONG_REGIME_EXIT")

    def _manage_long_bull(self, price: float, trigger: bool,
                          recovery: bool = False, confirm: bool = False) -> None:
        """Long overlay with three entry rules and one shared safeguard.

        Rule 1 (extreme oversold): after RSI <=20, a 20-30 recovery opens a 1x
        probe under the relaxed bull filter. Once RSI clears 30 and the full
        bull filter confirms, the position may add its second tranche to reach
        the 2x budget.

        Rule 2 (normal dip): after RSI >30 dipped into 20-30 and reclaimed 30,
        a confirmed bull entry opens 1x for that recovery only.

        Rule 3 (normal bull): a confirmed bull entry with no shorts open opens
        1x. Every path remains long/short exclusive and uses the shared entry
        safeguard before sizing, so an extreme-oversold bounce is never entered
        on a raw green candle alone.
        """
        if getattr(self, "copier_shadow_test_mode", False):
            return
        if self.long_bull_active:
            if not trigger and not confirm:
                return
            if confirm and self._scale_long_recovery(price):
                return
            self._maybe_replace_long(price, trigger)
            return
        if not trigger or not (self.bull_regime or recovery):
            return
        if self.long_short_conflict("long"):
            dash_logger.info("⏸️ [LONG HELD] Short slots are open; long and short cannot coexist.")
            return
        if ENABLE_LONG_BULL and not self.long_slot_is_free():
            dash_logger.info("⏸️ [LONG HELD] Dedicated 1x slot is occupied; long entries only use 1x.")
            return
        now = time.time()
        if now - self.long_bull_last_exit_time < LONG_BULL_COOLDOWN_MIN * 60.0:
            return
        # The long budget is notional: 20% of equity at 1x, 40% at the 2x
        # flex. It is separate from the short tiers and never pools with them.
        # Rules 2 and 3 are confirmed-bull but capped at 1x. Only rule 1 may
        # reach 2x, and only through _scale_long_recovery after confirmation.
        # The entry gate's vote decides where on the 1x..2x long ladder this
        # entry sits; a 2x tranche still needs the rule-1 confirmation path.
        gate = self.entry_direction_gate("long", price)
        gate_cap = float(gate.get("leverage") or ENTRY_GATE_LONG_MAX_LEV)
        want_leverage = 2.0 if gate_cap >= 1.5 and not recovery else 1.0
        long_lev = min(max(want_leverage, LONG_FLEX_SLOT_MIN_LEV),
                       LONG_BULL_MAX_LEVERAGE, LONG_FLEX_SLOT_MAX_LEV,
                       max(gate_cap, 1.0))
        long_leverage = 2.0 if long_lev >= 1.5 else 1.0
        long_allocation_notional = max(self.account_equity
                                       * max(LONG_BULL_BUDGET_PCT, 0.0)
                                       * long_lev, 0.0)
        # Gate leverage already incorporates the directional vote; never apply
        # a second budget fraction on top of the structural long allocation.
        long_notional = round(long_allocation_notional, 2)
        planned_tp1 = self._long_bull_tp1_price(price)
        tp_room = self.depth_tp_room("long", price, planned_tp1,
                                     notional=long_notional)
        if not tp_room["ok"]:
            dash_logger.info(
                f"🗳️ [TP ROOM] Long adverse ({tp_room['reason']}); vote-only.")
        qty = max(0.1, round(long_notional / (price + 1e-9), 1))
        required_margin = (qty * price) / LEVERAGE_BASIS
        if not self.dry_run and self.free_margin < required_margin + 1.0:
            dash_logger.info(
                f"⏸️ [LONG HELD] Free margin ${self.free_margin:.2f} < "
                f"required ${required_margin:.2f} for {qty} SOL long."
            )
            return
        if self.max_portfolio_notional_pct > 0:
            available_notional = max(0.0, self.portfolio_notional_limit() - self.current_portfolio_notional(price))
            capped_qty = np.floor(min(long_notional, available_notional) / (price + 1e-9) * 10.0) / 10.0
            if capped_qty < 0.1:
                dash_logger.info(
                    f"⏸️ [LONG HELD] Portfolio notional cap ${self.portfolio_notional_limit():,.2f} "
                    f"leaves no room for a long."
                )
                return
            qty = min(qty, capped_qty)
        sl_dist = self._long_bull_sl_distance()
        self.long_bull_active = True
        self.long_bull_entry = float(price)
        self.long_bull_peak = float(price)
        self.long_bull_size = qty
        self.long_bull_leverage = float(long_leverage)
        self.long_bull_governor_base_leverage = 1.0
        self.long_bull_vote_leverage_at_entry = float(long_leverage)
        self.long_bull_vote_leverage_peak = float(long_leverage)
        self.long_bull_vote_budget_at_entry = 0.0
        self.long_bull_vote_budget_peak = 0.0
        self.long_bull_sl = round(price - sl_dist, 2)
        self.long_bull_initial_sl = self.long_bull_sl
        self.long_bull_tp1 = self._long_bull_tp1_price(price)
        self.long_bull_tp = 0.0  # runner: managed by trailing stop, no hard TP
        self.long_bull_tp1_hit = False
        self.long_bull_tp1_realized = 0.0
        self.long_bull_recovery = bool(recovery)
        self.long_bull_be_active = False
        self.long_bull_trail_active = False
        self.long_bull_entry_time = now
        self.long_bull_bars_held = 0
        self.long_bull_regime_break_bars = 0
        self.long_bull_strat = "LONG_BULL"
        slot_1x = self.onex_slot()
        long_slot = self.long_only_slot() or slot_1x
        self.long_bull_slot_no = long_slot.slot_no if long_slot else None
        if long_slot is not None:
            if long_slot.reserved_for != "LONG_ONLY":
                long_slot.reserved_for = "LONG_ONLY"
            long_slot.occupied = False
            long_slot.conviction_score = self._long_conviction_score(price)
        if hasattr(self.exchange, "open_long"):
            self.exchange.open_long(qty, price, strategy="LONG_BULL")
        elif not self.dry_run:
            asyncio.create_task(self._submit_long_entry(qty))
        if not self.dry_run:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.arm_long_exchange_stop())
            except RuntimeError:
                pass
        self.current_price = price
        self.save_statistics()

    def _scale_long_recovery(self, price: float) -> bool:
        """Add the 2x confirmation tranche to an open 1x recovery long.

        The original entry and initial stop are kept so R-based BE/trailing
        stays anchored to the first tranche. Only the quantity grows, from the
        1x budget to the full 2x budget. Returns True when a scale-in happened.
        """
        if not LONG_RECOVERY_STAGE2 or not self.long_bull_active:
            return False
        if not getattr(self, "long_bull_recovery", False):
            return False
        if float(getattr(self, "long_bull_leverage", 1.0)) >= 2.0:
            self.long_bull_recovery = False
            return False
        target_lev = min(max(LONG_FLEX_SLOT_MAX_LEV, LONG_FLEX_SLOT_MIN_LEV),
                         LONG_BULL_MAX_LEVERAGE)
        if target_lev < 1.5:
            return False
        target_notional = max(self.account_equity
                              * max(LONG_BULL_BUDGET_PCT, 0.0) * target_lev, 0.0)
        if self.max_portfolio_notional_pct > 0:
            available = max(0.0, self.portfolio_notional_limit()
                            - self.current_portfolio_notional(price))
            target_notional = min(target_notional, self.long_mark_notional(price) + available)
        target_qty = round(target_notional / (self.long_bull_entry + 1e-9), 1)
        add_qty = round(target_qty - float(self.long_bull_size), 1)
        if add_qty < 0.1:
            return False
        required_margin = (add_qty * price) / LEVERAGE_BASIS
        if not self.dry_run and self.free_margin < required_margin + 1.0:
            dash_logger.info(
                f"⏸️ [LONG 2X HELD] Free margin ${self.free_margin:.2f} < "
                f"required ${required_margin:.2f} for {add_qty} SOL add.")
            return False
        if hasattr(self.exchange, "open_long"):
            self.exchange.open_long(add_qty, price, strategy="LONG_BULL")
        elif not self.dry_run:
            asyncio.create_task(self._submit_long_entry(add_qty))
        self.long_bull_size = round(float(self.long_bull_size) + add_qty, 1)
        self.long_bull_leverage = 2.0
        if self.long_bull_vote_leverage_at_entry <= 0:
            self.long_bull_vote_leverage_at_entry = 1.0
        self.long_bull_vote_leverage_peak = max(
            float(getattr(self, "long_bull_vote_leverage_peak", 0.0) or 0.0),
            2.0,
        )
        self.long_bull_recovery = False
        self._rearm_long_stop_async()
        dash_logger.info(
            f"🚀 [LONG 2X CONFIRMED] RSI cleared 30 with filters; added "
            f"{add_qty:.1f} SOL at ${price:.2f} | position "
            f"{self.long_bull_size:.1f} SOL @ 2x budget.")
        self.save_statistics()
        return True

    def directional_regime(self) -> Dict[str, Any]:
        """Aggregate every filter/gate into one 3-way directional state.

        Each filter casts a vote of "long", "short", or "" (neutral). The
        majority with a margin decides the book state:
          - "short"   -> SHORT ALLOWED: shorts normal, longs blocked
          - "neutral" -> NEUTRAL: both sides normal
          - "long"    -> PRIORITY LONG: longs normal, shorts 1x probe only
        The per-filter votes are returned for the dashboard.
        """
        votes: list[tuple[str, str]] = []

        # 1) Liquidation flow: long<short (flow favors longs) -> long vote.
        if LIQ_ENABLED and getattr(self, "liq_total_24h", 0.0) > 0 \
                and getattr(self, "liq_last_update", 0.0) > 0.0:
            side = self.liquidation_flow_side()
            votes.append(("LIQ", side))  # "long" / "short" / ""
        # 2) SOL book bias (strength-scaled high-value vote).
        votes.append(("DEPTH", self.depth_bias_side if self.depth_bias_side in ("long", "short") else "",
                      abs(float(getattr(self, "depth_imbalance", 0.0)))))
        # 3) BTC lead bias (strength-scaled high-value vote).
        votes.append(("BTC", self.depth_btc_bias_side if self.depth_btc_bias_side in ("long", "short") else "",
                      abs(float(getattr(self, "depth_btc_imbalance", 0.0)))))
        # 4) Fear & Greed: fear -> long, greed -> short, middle -> neutral.
        fng = self.fng_value
        if fng is None:
            votes.append(("FNG", ""))
        elif int(fng) <= 40:
            votes.append(("FNG", "long"))
        elif int(fng) >= 60:
            votes.append(("FNG", "short"))
        else:
            votes.append(("FNG", ""))
        # 5) Bull regime.
        votes.append(("BULL", "long" if self.bull_regime else ""))
        # 6) ``macro_pass`` is TRUE only when 1D/4H/1H are bearish and price is
        #    below the VWAP ceiling: the short regime. So a pass is a SHORT
        #    vote, and a filtered macro is the long-side reading.
        votes.append(("MACRO", "short" if self.macro_pass else "long"))
        # 7) RSI: oversold -> long, overbought -> short, middle -> neutral.
        rsi = float(getattr(self, "rsi_1h", 50.0))
        if rsi <= 30.0:
            votes.append(("RSI", "long"))
        elif rsi >= 70.0:
            votes.append(("RSI", "short"))
        else:
            votes.append(("RSI", ""))
        # 8) Entry gate is the EXECUTE rule, not a voter: the VWAP edge is
        #    already applied there. Voting it again would double-count the
        #    same fact and let VWAP drown out the liquidity read, so it is
        #    deliberately absent from the tally.
        # 8b) ADX trend quality: a trending band supports shorts; chop or
        #     exhaustion reads against them. This keeps the old ADX band's
        #     quality signal as a voter instead of a silent pre-filter.
        adx = float(getattr(self, "macro_adx_1h", 0.0) or 0.0)
        if SHORT_ADX_MIN <= adx <= SHORT_ADX_MAX:
            votes.append(("ADX", "short"))
        elif adx > 0:
            votes.append(("ADX", "long"))
        else:
            votes.append(("ADX", ""))
        # 9) Hollow-book path: empty whole-number levels plus matching flow
        #    momentum points at the side a whale sweep would print.
        votes.append(("HOLLOW", self.hollow_flow_side()))

        def _unpack(vote):
            name, side = vote[0], vote[1]
            strength = float(vote[2]) if len(vote) > 2 else 0.0
            return name, side, strength

        long_votes = [n for n, s_, _ in (_unpack(v) for v in votes) if s_ == "long"]
        short_votes = [n for n, s_, _ in (_unpack(v) for v in votes) if s_ == "short"]
        # Weighted tally. Liquidity is weighted highest; when it reads
        # long-flush (danger for shorts) it is amplified further. Order-book
        # votes (SOL depth / BTC) get a high-value boost when the imbalance is
        # strong, so a heavily one-sided book counts for more.
        long_weight = 0.0
        short_weight = 0.0
        neutral_weight = 0.0
        weights = {}
        for name, side, strength in (_unpack(v) for v in votes):
            w = float(DIRECTIONAL_WEIGHTS.get(name, 1.0))
            if name == "LIQ" and side == "long":
                w *= DIRECTIONAL_LIQ_DANGER_MULT
            if (DIRECTIONAL_ORDERBOOK_HIGH_VALUE and name in ("DEPTH", "BTC")
                    and DIRECTIONAL_ORDERBOOK_STRENGTH_FULL > 0):
                frac = min(1.0, max(0.0, strength) / DIRECTIONAL_ORDERBOOK_STRENGTH_FULL)
                w *= 1.0 + DIRECTIONAL_ORDERBOOK_STRENGTH_BOOST * frac
            if name == "HOLLOW" and side in ("long", "short"):
                w *= 1.0 + VOTE_HOLLOW_BOOST
            weights[name] = round(w, 2)
            if side == "long":
                long_weight += w
            elif side == "short":
                short_weight += w
            else:
                neutral_weight += w
        # Continuous tie-breaker: signed imbalance strength per side so two
        # otherwise-equal tallies still resolve by how strong the books are.
        long_strength = 0.0
        short_strength = 0.0
        for name, side, strength in (_unpack(v) for v in votes):
            if name not in ("DEPTH", "BTC") or side not in ("long", "short"):
                continue
            if side == "long":
                long_strength += strength
            else:
                short_strength += strength
        strength_tie = round((long_strength - short_strength) * 1e-3, 6)
        net = round(long_weight - short_weight, 2)
        # Fold the tiny strength tie-breaker in so exact ties are broken.
        net = round(net + strength_tie, 6)
        # Direct comparison: whichever side carries more weighted votes wins.
        # A near-tie (within the margin band) is the only NEUTRAL outcome.
        if not DIRECTIONAL_REGIME_ENABLED:
            state = "neutral"
        elif net > 0 and abs(net) >= DIRECTIONAL_TIE_MARGIN:
            state = "long"      # long weight > short weight -> priority long
        elif net < 0 and abs(net) >= DIRECTIONAL_TIE_MARGIN:
            state = "short"     # short weight > long weight -> short allowed
        else:
            state = "neutral"
        _tot = long_weight + short_weight + neutral_weight
        if _tot > 0:
            _lsh = round(long_weight / _tot * 100.0, 1)
            _ssh = round(short_weight / _tot * 100.0, 1)
            _nsh = round(neutral_weight / _tot * 100.0, 1)
        else:
            _lsh = _ssh = _nsh = 0.0
        return {
            "state": state,
            "raw_state": state,
            "long_votes": long_votes,
            "short_votes": short_votes,
            "long_weight": round(long_weight, 2),
            "short_weight": round(short_weight, 2),
            "neutral_weight": round(neutral_weight, 2),
            "long_share": _lsh,
            "short_share": _ssh,
            "neutral_share": _nsh,
            "net": net,
            "votes": {v[0]: v[1] for v in votes},
            "weights": weights,
        }

    def vwap_side(self, price: Optional[float] = None) -> str:
        """Classify price against the 24H VWAP band.

        ``above`` = price is more than the band above VWAP (long-side edge),
        ``below`` = more than the band below (short-side edge), ``inside`` =
        inside the band, ``unknown`` = no VWAP yet.
        """
        vwap = float(getattr(self, "rolling_vwap_24h", 0.0) or 0.0)
        px = float(price if price is not None else getattr(self, "current_price", 0.0) or 0.0)
        if vwap <= 0 or px <= 0:
            return "unknown"
        band = max(0.0, ENTRY_GATE_VWAP_BAND_PCT) / 100.0
        if px >= vwap * (1.0 + band):
            return "above"
        if px <= vwap * (1.0 - band):
            return "below"
        return "inside"

    def hollow_flow_side(self) -> str:
        """Direction the hollow-book path points to, if any.

        A hollow bid ladder means a whale can sweep downward (short path); a
        hollow ask ladder means upward (long path). The path only counts when
        it is wide (>= ``DEPTH_VACUUM_SCALE_LEVELS``) and the flow momentum
        agrees, so an empty book alone is not treated as a signal.
        """
        if not VOTE_HOLLOW_BOOST_ENABLED or not DEPTH_GUARD_ENABLED:
            return ""
        if float(getattr(self, "depth_last_update", 0.0) or 0.0) <= 0.0:
            return ""
        momentum = float(getattr(self, "depth_book_momentum", 0.0) or 0.0)
        threshold = max(0.0, DEPTH_MOMENTUM_THRESHOLD_PCT)
        bid_hollow = int(getattr(self, "depth_bid_vacuum_levels", 0) or 0)
        ask_hollow = int(getattr(self, "depth_ask_vacuum_levels", 0) or 0)
        wide = max(1, int(DEPTH_VACUUM_SCALE_LEVELS))
        # Downward sweep: buyers missing below, sellers pushing.
        if bid_hollow >= wide and momentum <= -threshold:
            return "short"
        # Upward sweep: sellers missing above, buyers pushing.
        if ask_hollow >= wide and momentum >= threshold:
            return "long"
        return ""

    def vote_boosted_leverage(self, direction: str, base_lev: float,
                              ceiling_lev: float) -> float:
        """Raise Governor base leverage with directional vote strength.

        The Governor result is the floor. When the raw vote matches the trade
        side, its share from 50% to 100% maps linearly from ``base_lev`` to
        ``ceiling_lev``. Neutral or opposed votes leave leverage at the
        Governor base, and no call can exceed the approved ceiling.
        """
        base = max(1.0, float(base_lev or 1.0))
        ceiling = max(base, float(ceiling_lev or base))
        if not VOTE_LEVERAGE_SCALE_ENABLED or ceiling <= base + 1e-9:
            return round(base, 4)
        direction = str(direction or "").strip().lower()
        if direction not in ("long", "short"):
            return round(base, 4)
        try:
            regime = self.directional_regime()
        except Exception:
            return round(base, 4)
        state = str(regime.get("raw_state") or regime.get("state") or "neutral")
        if state != direction:
            return round(base, 4)
        long_w = float(regime.get("long_weight") or 0.0)
        short_w = float(regime.get("short_weight") or 0.0)
        directional = long_w + short_w
        if directional <= 0:
            return round(base, 4)
        share = (long_w if direction == "long" else short_w) / directional
        frac = min(1.0, max(0.0, (share - 0.5) / 0.5))
        return round(min(ceiling, base + frac * (ceiling - base)), 4)

    def liquidity_flow_side(self) -> str:
        """Combined liquidity read used by the entry gate.

        Priority order:
          1. Liquidation flow (highest-weight voter, senses short danger).
          2. Hollow-book path (empty whole-number levels + matching flow).
          3. Strong SOL book imbalance.
          4. Strong BTC lead imbalance.
        Returns "long"/"short" only for a real reading, else "".
        """
        liq = self.liquidation_flow_side()
        if liq:
            return liq
        hollow = self.hollow_flow_side()
        if hollow:
            return hollow
        if float(getattr(self, "depth_bias_strength", 0.0) or 0.0) >= DEPTH_IMBALANCE_BIAS_THRESHOLD:
            bias = str(getattr(self, "depth_bias_side", "") or "")
            if bias in ("long", "short"):
                return bias
        if abs(float(getattr(self, "depth_btc_imbalance", 0.0) or 0.0)) >= DEPTH_BTC_IMBALANCE_THRESHOLD:
            bias = str(getattr(self, "depth_btc_bias_side", "") or "")
            if bias in ("long", "short"):
                return bias
        return ""

    def vote_leverage(self, direction: str, min_lev: float, max_lev: float) -> float:
        """Pick a leverage inside the gate's range from the vote strength.

        The granted side's share of the directional vote (long + short,
        neutral excluded) maps 50% -> ``min_lev`` and 100% -> ``max_lev``.
        A side the vote opposes is clamped to ``min_lev``; it is never
        inverted. This is how votes increase leverage without becoming a
        second blocker.
        """
        if max_lev <= min_lev:
            return max(1.0, max_lev)
        regime = self.directional_regime()
        long_w = float(regime.get("long_weight") or 0.0)
        short_w = float(regime.get("short_weight") or 0.0)
        directional = long_w + short_w
        if directional <= 0:
            return max(1.0, float(min_lev))
        share = (long_w if direction == "long" else short_w) / directional
        # Share of the directional vote: 50% -> min leverage, 100% -> max.
        frac = min(1.0, max(0.0, (share - 0.5) / 0.5))
        return max(1.0, round(float(min_lev) + frac * (float(max_lev) - float(min_lev)), 2))

    def entry_direction_gate(self, direction: str,
                             price: Optional[float] = None) -> Dict[str, Any]:
        """The execute gate: 24H VWAP edge + liquidity flow, votes size it.

        Short (1x..5x): price at least ``ENTRY_GATE_VWAP_BAND_PCT`` below the
        24H VWAP AND liquidation flow favors shorts (long liquidations
        dominate). The aggregate vote then picks the leverage inside 1x..5x.

        Long (1x..2x): price at least the band above VWAP AND liquidation flow
        favors longs (short liquidations dominate). The vote picks 1x..2x.

        Anything else: no full entry. When the vote is PRIORITY LONG, a short
        may still enter as a 1x probe and only with a full 4/4 funnel.

        The hollow-book path (empty whole-number levels plus matching flow
        momentum) stands in for the liquidity leg when the liquidation feed
        has no reading, so a whale path helps both sides.
        """
        if not ENTRY_GATE_ENABLED:
            return {"allowed": True, "mode": "normal", "leverage": 0.0,
                    "reason": "gate disabled", "vwap_side": self.vwap_side(price),
                    "liquidity_side": self.liquidation_flow_side(),
                    "vote_state": self.directional_regime().get("state", "neutral")}
        # Consolidation filter: no clear 1H trend (ADX < CONSOL_ADX_MAX) means
        # price is chopping sideways. Block new entries on both sides so the
        # engine does not get whipsawed in the range. Set
        # CONSOL_FILTER_ENABLED=false to fall back to tighter-exits-only.
        if (CONSOL_FILTER_ENABLED
                and int(getattr(self, "market_state", 0)) == 2):
            return {"allowed": False, "mode": "block", "leverage": 0.0,
                    "reason": (f"consolidation / no clear trend (ADX "
                               f"{float(getattr(self, 'macro_adx_1h', 0.0)):.1f} "
                               f"< {CONSOL_ADX_MAX:.0f})"),
                    "vwap_side": self.vwap_side(price),
                    "liquidity_side": self.liquidation_flow_side(),
                    "consolidation": True,
                    "vote_state": self.directional_regime().get("state", "neutral")}
        px = float(price if price is not None else getattr(self, "current_price", 0.0) or 0.0)
        side = self.vwap_side(px)
        liq = self.liquidation_flow_side()
        hollow = self.hollow_flow_side()
        liq_side = self.liquidity_flow_side()
        regime = self.directional_regime()
        state = regime.get("state", "neutral")
        # Feed warm-up fallback: with no liquidity reading at all, only a
        # clear directional vote may stand in for the liquidity leg. A
        # NEUTRAL vote leaves the liquidity leg empty, so the gate does not
        # invent a reading it does not have.
        if not liq_side and state in ("long", "short"):
            liq_side = state
        net = float(regime.get("net", 0.0) or 0.0)
        base = {"vwap_side": side, "liquidity_side": liq,
                "hollow_side": hollow, "vote_state": state, "net": net}
        require_vote = ENTRY_GATE_REQUIRE_VOTE_WIN and state not in ("long",)
        if direction == "long":
            if side == "above" and liq_side == "long" and not require_vote:
                lev = self.vote_leverage("long", ENTRY_GATE_LONG_MIN_LEV,
                                         ENTRY_GATE_LONG_MAX_LEV)
                return {"allowed": True, "mode": "normal", "leverage": lev,
                        "reason": (f"price above VWAP + long liquidity "
                                   f"(vote {state} {net:+.2f})"),
                        **base}
            return {"allowed": False, "mode": "block", "leverage": 0.0,
                    "reason": (f"long needs price above VWAP + long liquidity "
                               f"(price {side}, liq {liq_side or 'none'}, "
                               f"vote {state} {net:+.2f})"),
                    **base}
        if direction == "short":
            if (side == "below" and liq_side == "short"
                    and not (ENTRY_GATE_REQUIRE_VOTE_WIN and state == "long")):
                if (ENTRY_GATE_SHORT_REQUIRE_STRICT
                        and not bool(getattr(self, "funnel_pass_strict", False))):
                    return {"allowed": False, "mode": "block", "leverage": 0.0,
                            "reason": (f"short needs a 4/4 funnel "
                                       f"(price {side}, vote {state} {net:+.2f})"),
                            **base}
                lev = self.vote_leverage("short", ENTRY_GATE_SHORT_MIN_LEV,
                                         ENTRY_GATE_SHORT_MAX_LEV)
                return {"allowed": True, "mode": "normal", "leverage": lev,
                        "reason": (f"price below VWAP + short liquidity "
                                   f"(vote {state} {net:+.2f})"),
                        **base}
            # Catch-all: when the VWAP/liquidity grant does not fire, a short
            # may still enter as a 1x probe, but only with the full 4/4
            # funnel. This is the "probe short" arm of the rule and applies
            # whether the vote is PRIORITY LONG or merely unaligned.
            strict_ok = (not ENTRY_GATE_PROBE_REQUIRE_STRICT
                         or bool(getattr(self, "funnel_pass_strict", False)))
            if strict_ok:
                return {"allowed": True, "mode": "probe",
                        "leverage": ENTRY_GATE_PROBE_LEV,
                        "reason": (f"short 1x probe with 4/4 funnel "
                                   f"(price {side}, liq {liq_side or 'none'}, "
                                   f"vote {state} {net:+.2f})"),
                        **base}
            return {"allowed": False, "mode": "block", "leverage": 0.0,
                    "reason": (f"short probe needs a 4/4 funnel "
                               f"(price {side}, liq {liq_side or 'none'}, "
                               f"vote {state} {net:+.2f})"),
                    **base}
        return {"allowed": False, "mode": "block", "leverage": 0.0,
                "reason": "unknown direction", **base}

    def long_priority_boost(self) -> Dict[str, Any]:
        """Aggregate how many filters/gates currently read *against shorts*.

        Each aligned reading is evidence for a long, so it adds conviction
        points and a small size multiplier. The list is returned for the
        dashboard so the operator can see exactly which filters are boosting.
        """
        if not LONG_PRIORITY_BOOST_ENABLED:
            return {"points": 0.0, "filters": [], "size_mult": 1.0}
        hits: list[str] = []
        # 1) Liquidation: longs being flushed (long>short) favors shorts, so a
        #    short-dominant flow (long<short) is the long-aligned reading.
        if LIQ_ENABLED and getattr(self, "liq_total_24h", 0.0) > 0 \
                and getattr(self, "liq_last_update", 0.0) > 0.0:
            if self.liquidation_flow_side() == "long":
                hits.append("LIQ")
        # 2) SOL book bias: bids dominate -> long aligned.
        if self.depth_bias_side == "long":
            hits.append("DEPTH")
        # 3) BTC lead: BTC book bids dominate -> long aligned.
        if self.depth_btc_bias_side == "long":
            hits.append("BTC")
        # 4) Fear & Greed: fear is the long-side regime for this book; extreme
        #    greed is the short-side regime, so greed reads against longs.
        fng = self.fng_value
        if fng is not None:
            if int(fng) <= 40:
                hits.append("FNG")
            elif int(fng) >= 60:
                hits.append("FNG-")  # against long
        # 5) Bull regime / macro pass: supportive for longs.
        if self.bull_regime:
            hits.append("BULL")
        if not self.macro_pass:
            hits.append("MACRO")
        # 6) RSI: oversold (<=30) is long-side; overbought (>=70) is short-side.
        rsi = float(getattr(self, "rsi_1h", 50.0))
        if rsi <= 30.0:
            hits.append("RSI")
        elif rsi >= 70.0:
            hits.append("RSI-")  # against long
        # 7) Entry gate: when the short gate is blocked (price above VWAP),
        #    that is an against-short reading.
        gate = self.short_entry_gate_status(self.current_price or 0.0)
        if not gate.get("ok", True):
            hits.append("GATE")
        # 8) Hollow-book path: a downward sweep prints a long-side flush, so
        #    it is evidence against shorts and therefore aligned with longs.
        hollow = self.hollow_flow_side()
        if hollow == "short":
            hits.append("HOLLOW")
        elif hollow == "long":
            hits.append("HOLLOW-")  # against long

        aligned = [h for h in hits if not h.endswith("-")]
        points = min(LONG_PRIORITY_MAX_POINTS, len(aligned) * LONG_PRIORITY_POINTS)
        # Size boost scales with the fraction of aligned filters, capped.
        size_mult = 1.0
        if aligned:
            frac = min(1.0, len(aligned) / 6.0)
            size_mult = 1.0 + LONG_PRIORITY_SIZE_BOOST_MAX * frac
        return {"points": points, "filters": hits,
                "aligned": aligned, "size_mult": size_mult}

    def short_priority_boost(self) -> Dict[str, Any]:
        """Aggregate how many filters/gates currently read *against longs*.

        Mirrors long_priority_boost: each reading that opposes longs is
        evidence for a short, so it adds conviction points and a small size
        multiplier. Liquidation carries extra weight when it warns of danger
        for shorts is the mirror of the long-side danger read.
        """
        if not LONG_PRIORITY_BOOST_ENABLED:
            return {"points": 0.0, "filters": [], "aligned": [], "size_mult": 1.0}
        hits: list[str] = []
        # 1) Liquidation: short-dominant flow (long>short) -> short aligned.
        if LIQ_ENABLED and getattr(self, "liq_total_24h", 0.0) > 0 \
                and getattr(self, "liq_last_update", 0.0) > 0.0:
            if self.liquidation_flow_side() == "short":
                hits.append("LIQ")
        # 2) SOL book bias: asks dominate -> short aligned.
        if self.depth_bias_side == "short":
            hits.append("DEPTH")
        # 3) BTC lead: BTC book asks dominate -> short aligned.
        if self.depth_btc_bias_side == "short":
            hits.append("BTC")
        # 4) Fear & Greed: greed is the short-side regime; fear is against.
        fng = self.fng_value
        if fng is not None:
            if int(fng) >= 60:
                hits.append("FNG")
            elif int(fng) <= 40:
                hits.append("FNG-")  # against short
        # 5) Macro pass is the bearish structure and supports shorts.
        if self.macro_pass:
            hits.append("MACRO")
        else:
            hits.append("MACRO-")  # bullish/neutral structure, against short
        if self.bull_regime:
            hits.append("BULL-")  # against short
        # 6) RSI: overbought (>=70) is short-side; oversold is against.
        rsi = float(getattr(self, "rsi_1h", 50.0))
        if rsi >= 70.0:
            hits.append("RSI")
        elif rsi <= 30.0:
            hits.append("RSI-")  # against short
        # 7) Entry gate: when the short gate PASSES (price below VWAP), the
        #    short-side structure is intact.
        gate = self.short_entry_gate_status(self.current_price or 0.0)
        if gate.get("ok", True):
            hits.append("GATE")
        # 8) Hollow-book path: an upward sweep is a squeeze risk for shorts;
        #    a downward sweep is aligned with shorts.
        hollow = self.hollow_flow_side()
        if hollow == "long":
            hits.append("HOLLOW")
        elif hollow == "short":
            hits.append("HOLLOW-")  # against short

        aligned = [h for h in hits if not h.endswith("-")]
        points = min(LONG_PRIORITY_MAX_POINTS, len(aligned) * LONG_PRIORITY_POINTS)
        size_mult = 1.0
        if aligned:
            frac = min(1.0, len(aligned) / 6.0)
            size_mult = 1.0 + LONG_PRIORITY_SIZE_BOOST_MAX * frac
        return {"points": points, "filters": hits,
                "aligned": aligned, "size_mult": size_mult}

    def _long_conviction_score(self, price: float) -> float:
        """Conviction for the fixed-1x long. Mirrors the broker score inputs."""
        score = 35.0
        if self.bull_regime:
            score += 10.0
        if self.macro_adx_1h >= 30.0:
            score += 10.0
        elif self.macro_adx_1h >= 22.0:
            score += 5.0
        if self.rolling_vwap_24h > 0:
            dist = (float(price) / self.rolling_vwap_24h - 1.0) * 100.0
            if dist >= 1.0:
                score += 8.0
            elif dist >= 0.0:
                score += 4.0
        if 35.0 <= self.rsi_1h <= 65.0:
            score += 6.0
        # Long-priority boost: every filter reading against shorts adds points.
        score += float(self.long_priority_boost().get("points", 0.0))
        return max(0.0, min(100.0, score))

    def _long_bull_tp_price(self, price: float, sl_dist: float) -> float:
        """Final long target: 1D ATR in ATR-base mode, else 1H-ATR or R."""
        if (LONG_BULL_ATR_MODE == "atr_base" and LONG_BULL_TP_1D_ATR > 0
                and getattr(self, "macro_atr_1d", 0.0) > 0):
            return round(price + LONG_BULL_TP_1D_ATR * self.macro_atr_1d, 2)
        if LONG_BULL_TP_ATR > 0:
            return round(price + LONG_BULL_TP_ATR * self.macro_atr_1h, 2)
        return round(price + LONG_BULL_TP_R * sl_dist, 2)

    def _long_bull_sl_distance(self) -> float:
        if LONG_BULL_METHOD == "structure":
            atr_4h = getattr(self, "macro_atr_4h", 0.0) or self.macro_atr_1h
            swing_low = float(getattr(self, "macro_low_4h", 0.0) or 0.0)
            if swing_low > 0 and swing_low < self.current_price:
                return max(0.60, self.current_price - swing_low + LONG_BULL_SWING_BUFFER_4H_ATR * atr_4h)
        if (LONG_BULL_ATR_MODE == "atr_base" and LONG_BULL_SL_4H_ATR > 0
                and getattr(self, "macro_atr_4h", 0.0) > 0):
            return max(0.60, LONG_BULL_SL_4H_ATR * self.macro_atr_4h)
        return max(0.60, LONG_BULL_SL_ATR * self.macro_atr_1h)

    def _long_bull_tp1_price(self, price: float) -> float:
        """First scale-out target, measured from entry with the 4H ATR."""
        if (LONG_BULL_ATR_MODE == "atr_base" and LONG_BULL_TP1_4H_ATR > 0
                and getattr(self, "macro_atr_4h", 0.0) > 0):
            return round(price + LONG_BULL_TP1_4H_ATR * self.macro_atr_4h, 2)
        return 0.0

    def _maybe_replace_long(self, price: float, trigger: bool) -> None:
        """Replace the long when a higher-conviction setup appears in the 1x slot."""
        if not LONG_CONVICTION_REPLACE or not self.long_bull_active:
            return
        if not self.bull_regime or not trigger:
            return
        if (time.time() - self.long_bull_entry_time) / 60.0 < LONG_REPLACE_MIN_HOLD_MIN:
            return
        new_score = self._long_conviction_score(price)
        old_score = float(self.slots[self.long_bull_slot_no].conviction_score) if self.long_bull_slot_no in self.slots else 0.0
        if new_score <= old_score + LONG_REPLACE_SCORE_MARGIN:
            return
        pnl = (price - self.long_bull_entry) * self.long_bull_size
        dash_logger.info(
            f"🔁 [LONG CONVICTION REPLACE] score {old_score:.1f} -> {new_score:.1f}; "
            f"closing 1x long ${pnl:+.2f} and reopening at market."
        )
        self._close_long_bull(price, "LONG_CONVICTION_REPLACE")
        self.long_bull_last_exit_time = 0.0
        self._manage_long_bull(price, trigger)

    async def _submit_long_entry(self, qty: float) -> None:
        try:
            if not self.dry_run:
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5, require_flat=False)
                self.trade_setup_ready = True
            await self.exchange.create_order(
                self.market, "market", "buy", qty,
                params={"reduceOnly": False, "_copier_trade_id": "long_bull"}
            )
        except Exception as e:
            logger.error(f"LONG_BULL entry order failed: {e}")
            self.long_bull_active = False
            self.long_bull_size = 0.0

    def _close_long_bull(self, price: float, reason: str) -> None:
        if not self.long_bull_active:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.cancel_long_exchange_stop())
        except RuntimeError:
            self.long_stop_order_id = None
        qty = self.long_bull_size
        runner_pnl = (price - self.long_bull_entry) * qty
        trade_pnl = runner_pnl + self.long_bull_tp1_realized
        # TP1 was booked when the partial filled; only the runner is new PnL.
        self.total_realized_pnl += runner_pnl
        self._add_daily_realized_pnl(runner_pnl)
        self.total_closed_trades += 1
        if trade_pnl > 0:
            self.total_win_trades += 1
        if hasattr(self.exchange, "close_long"):
            self.exchange.close_long(qty, price, reason=reason, strategy="LONG_BULL")
        elif not self.dry_run:
            asyncio.create_task(self._submit_long_exit(qty))
        self.long_bull_active = False
        self.long_bull_size = 0.0
        self.long_bull_governor_base_leverage = 0.0
        self.long_bull_vote_leverage_at_entry = 0.0
        self.long_bull_vote_leverage_peak = 0.0
        self.long_bull_vote_budget_at_entry = 0.0
        self.long_bull_vote_budget_peak = 0.0
        self.long_bull_tp1_hit = False
        self.long_bull_tp1_realized = 0.0
        self.long_bull_recovery = False
        self.long_bull_mae = 0.0
        self.long_bull_be_active = False
        self.long_bull_trail_active = False
        if self.long_bull_slot_no is not None and self.long_bull_slot_no in self.slots:
            self.slots[self.long_bull_slot_no].reset()
        self.long_bull_slot_no = None
        self.long_bull_last_exit_time = time.time()
        self.save_statistics()

    async def _submit_long_exit(self, qty: float) -> None:
        try:
            await self.exchange.create_order(
                self.market, "market", "sell", qty,
                params={"reduceOnly": True, "_copier_trade_id": "long_bull"}
            )
        except Exception as e:
            logger.error(f"LONG_BULL exit order failed: {e}")

    async def scale_in_slot(self, slot_no: int, current_price: float, lookback_high: float):
        """Expands 1x probe position of physical slot to full dedicated leverage (3x, 4x, or 5x)."""
        if getattr(self, "copier_shadow_test_mode", False):
            return
        slot = self.slots[slot_no]
        if not slot.occupied or slot.scale_stage != 1 or not slot.active_strat_key:
            return

        strat = self.strategy_pool[slot.active_strat_key]

        _direction = "long" if str(getattr(slot, "direction", "short")).lower() == "long" else "short"
        _is_long = (_direction == "long")
        _scale_side = "buy" if _is_long else "sell"
        _sign = 1.0 if _is_long else -1.0

        if self.long_short_conflict(_direction):
            dash_logger.info(
                f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] "
                f"{_direction} overlay conflict; scale-in blocked.")
            return

        traffic_owned = bool(getattr(self, "traffic_gate_owned", False))
        if strat.reduced:
            dash_logger.info(f"🛡️  [SCALE-IN BLOCKED: SLOT-{slot.slot_no:02d} | {strat.key}] Strategy in REDUCED 1x probe mode. Scale-in disallowed.")
            return
        if (not traffic_owned
                and str(getattr(self, "rsi_short_mode", "")) in ("probe_down", "probe_up")):
            dash_logger.info(
                f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] "
                f"RSI 20-30 probe band ({self.rsi_short_reason}); scale-in stays at 1x."
            )
            return
        if not traffic_owned and getattr(self, "volume_probe_active", False):
            dash_logger.info(
                f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] "
                "Volume-profile override is a cautious 1x probe; scale-in stays disabled."
            )
            return

        # Enforce Rule: "only if it pass strict allow full if not above 90 and not below 50"
        if not traffic_owned and not self.funnel_pass_strict:
            dash_logger.info(f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] Waiting for Strict 4-4 Funnel confirmation.")
            return
        if not traffic_owned and not (50.0 <= strat.proximity_pct <= 90.0):
            dash_logger.info(f"⏸️ [SCALE-IN HELD: SLOT-{slot.slot_no:02d} | {strat.key}] Proximity ({strat.proximity_pct:+.1f}%) outside [50%, 90%].")
            return

        now = time.time()

        # Dedicated Slot Margin Budget (fixed for the life of the lease).
        allocated_margin = round(float(
            getattr(slot, "allocated_margin", 0.0) or 0.0
            or self.account_equity * float(slot.budget_pct or 0.0)), 2)

        usable_margin = (allocated_margin if self.dry_run
                         else self.affordable_margin(allocated_margin))
        scale_cap = float(getattr(slot, "entry_cap", 0.0) or 0.0)
        if scale_cap <= 0:
            scale_cap = float(slot.max_lev)
        governor_base = float(
            getattr(slot, "governor_base_leverage", 0.0)
            or getattr(slot, "vote_governor_leverage", 0.0) or 0.0)
        if governor_base <= 0:
            stored_entry_lev = float(
                getattr(slot, "entry_lev", 0.0) or 0.0)
            governor_base = min(
                scale_cap,
                max(1.0, stored_entry_lev if stored_entry_lev > 0
                    else scale_cap),
            )
        effective_lev = self.vote_boosted_leverage(
            _direction, governor_base, scale_cap)
        full_target_notional = round(usable_margin * effective_lev, 2)
        full_target_qty = max(0.1, round(full_target_notional / (current_price + 1e-9), 1))

        # Notional caps apply to the full post-scale position, not just the add.
        requested_qty = full_target_qty
        if self.max_slot_notional_pct > 0:
            slot_cap_qty = np.floor(self.slot_notional_limit() / (current_price + 1e-9) * 10.0) / 10.0
            full_target_qty = min(full_target_qty, slot_cap_qty)
        if self.max_portfolio_notional_pct > 0:
            other_notional = self.current_portfolio_notional(current_price) - self.slot_mark_notional(slot, current_price)
            available_qty = max(0.0, self.portfolio_notional_limit() - other_notional) / (current_price + 1e-9)
            portfolio_cap_qty = np.floor(available_qty * 10.0) / 10.0
            full_target_qty = min(full_target_qty, portfolio_cap_qty)
        full_target_qty = round(max(0.0, full_target_qty), 1)
        if full_target_qty < 0.1:
            dash_logger.info(f"🛑 [SCALE-IN BLOCKED: SLOT-{slot.slot_no:02d}] Notional cap leaves no room.")
            return
        if full_target_qty + 1e-9 < requested_qty:
            dash_logger.info(
                f"🛡️  [SCALE-IN NOTIONAL CAP: SLOT-{slot.slot_no:02d}] "
                f"Downsizing {requested_qty:.1f} -> {full_target_qty:.1f} SOL "
                f"(slot cap ${self.slot_notional_limit():,.2f}, "
                f"portfolio cap ${self.portfolio_notional_limit():,.2f})."
            )

        additional_qty = round(full_target_qty - slot.size, 1)
        if additional_qty <= 0:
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
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5, require_flat=False)
                self.trade_setup_ready = True
                _scale_order = await self.exchange.create_order(
                    self.market, "market", _scale_side, additional_qty,
                    params={"reduceOnly": False,
                            "_copier_trade_id": f"slot:{slot.slot_no}"})
                if order_rejected(_scale_order):
                    logger.error(
                        f"Stage 2 scale-in rejected for SLOT-{slot.slot_no:02d}; keeping probe size.")
                    return
            except Exception as e:
                logger.error(f"Stage 2 scale-in order error: {e}")
                return

        slot.entry_price = round(((slot.entry_price * slot.size) + (current_price * additional_qty)) / full_target_qty, 2)
        slot.size = full_target_qty
        slot.scale_stage = 2
        slot.allocated_margin = round(allocated_margin, 4)
        slot.entry_lev = round(
            (full_target_qty * slot.entry_price) / max(allocated_margin, 1e-9), 4)
        slot.governor_base_leverage = round(governor_base, 4)
        if float(getattr(slot, "vote_leverage_at_entry", 0.0) or 0.0) <= 0:
            slot.vote_leverage_at_entry = round(
                float(slot.entry_lev), 4)
        slot.vote_leverage_peak = max(
            float(getattr(slot, "vote_leverage_peak", 0.0) or 0.0),
            min(effective_lev, float(slot.entry_lev)),
        )
        slot.vote_governor_leverage = governor_base
        slot.last_vote_resize_at = time.time()
        slot.tp1_price = round(slot.entry_price + _sign * (slot.tp1_r * slot.sl_dist), 2)
        slot.tp2_price = round(slot.entry_price + _sign * (slot.tp2_r * slot.sl_dist), 2)
        self.record_notional_peak(current_price)
        await self.arm_slot_exchange_stop(slot)
        await self.rearm_exchange_master_stop_loss()
        if self.dry_run and getattr(self, "copy_paper_signals", False):
            await self._mirror_master_order(
                self.market, "market", _scale_side, additional_qty, None,
                {"reduceOnly": False},
                {"id": f"paper-scale-{slot.slot_no}-{time.time_ns()}"},
                source_trade_id=f"slot:{slot.slot_no}")
            await self._mirror_paper_slot_protection(slot)
        self.save_statistics()

    async def allocate_and_enter(self, slot_no: int, strat_key: str, current_price: float,
                                 lookback_high: float, anchor_low: float = 0.0,
                                 direction: str = "short",
                                 is_strict: bool = False,
                                 consensus_leverage: float = 0.0,
                                 bypass_entry_filter: bool = False,
                                 volume_probe: bool = False):
        """Leases physical slot to strategy, setting isolated position size by slot's budget & leverage."""
        if getattr(self, "copier_shadow_test_mode", False):
            dash_logger.info(
                f"⏸️ [{strat_key}] Live entry paused during testnet shadow signal mode.")
            return
        slot = self.slots[slot_no]
        strat = self.strategy_pool[strat_key]
        now = time.time()
        try:
            self._daily_pnl_rest_reset_if_new_day()
        except Exception:
            pass
        if getattr(self, "daily_pnl_rest", False):
            dash_logger.info(
                f"🌙 [{strat_key}] Entry held: daily PnL rest is active "
                f"(resumes next UTC day).")
            return
        traffic_owned = bool(getattr(self, "traffic_gate_owned", False))

        data_age = now - float(getattr(self, "last_market_data_time", 0.0) or 0.0)
        if data_age > MARKET_DATA_STALE_SECS:
            reason = ("market data stale before entry "
                      f"({data_age:.1f}s > {MARKET_DATA_STALE_SECS:.1f}s)")
            self._set_safety_halt(reason)
            dash_logger.info(f"⏸️ [{strat_key}] Entry blocked: {reason}")
            return

        if self.safety_halt and not self.dry_run:
            dash_logger.info(
                f"⏸️ [{strat_key}] Entry blocked by safety halt: "
                f"{self.safety_halt_reason or 'unresolved exchange mismatch'}")
            return

        if (getattr(self, "copy_paper_signals", False)
                and not getattr(self, "trade_setup_ready", False)):
            dash_logger.info(
                f"⏸️ [{strat_key}] Entry blocked: copier account setup has not passed.")
            return
        if getattr(self, "copy_paper_signals", False):
            try:
                await self._prepare_active_copiers_for_signals()
            except Exception as exc:
                self._set_safety_halt(
                    f"Copier setup failed before signal execution: {type(exc).__name__}")
                dash_logger.info(
                    f"⏸️ [{strat_key}] Entry blocked until copier setup passes: {exc}")
                return

        if slot.occupied or strat.in_position:
            return

        if self.long_short_conflict(direction):
            if not self.short_may_override_long(
                    is_strict, consensus_leverage,
                    bool(is_strict or getattr(self, "funnel_pass_strict", False))):
                dash_logger.info(
                    f"⏸️ [{strat_key}] Entry Blocked: long overlay is open; "
                    "only a strict or consensus short may override it.")
                return

        # 1. Strategy Disabled / Pause Check
        if not strat.enabled:
            dash_logger.info(f"🚫 [{strat_key}] Entry Blocked: Strategy is DISABLED by walk-forward safety audit.")
            return
        # 1b. Traffic-owned live entries have already passed their sole
        # permission gate. The VWAP/liquidity direction gate is sizing/vote
        # context there, not a second veto.
        if traffic_owned:
            _gate = {"allowed": True, "mode": "traffic", "leverage": 0.0,
                     "reason": "traffic-owned"}
            gate_probe = False
            gate_leverage = 0.0
        else:
            is_price_reaction = str(strat_key).upper() == "PRICE_REACTION"
            if is_price_reaction:
                # Price reaction is an independent zone-touch signal: it does
                # not wait on the VWAP/liquidity execute gate. The governor
                # still sets leverage (1x fallback) and votes still size it.
                _gate = {"allowed": True, "mode": "normal", "leverage": 0.0,
                         "reason": "price reaction: gate bypassed"}
                gate_probe = False
                gate_leverage = 0.0
            else:
                _gate = self.entry_direction_gate(direction, current_price)
                if not _gate["allowed"]:
                    dash_logger.info(
                        f"⏸️ [{strat_key}] Entry Blocked: {_gate['reason']}.")
                    return
            gate_probe = _gate.get("mode") == "probe"
            gate_leverage = float(_gate.get("leverage") or 0.0)
        # Filters vote; they never reject or down-size on their own. Their
        # reading is already inside the aggregate vote and the gate above.
        if not self.fng_entry_allowed(direction):
            dash_logger.info(
                f"🗳️ [{strat_key}] F&G {self.fng_value} adverse to {direction}; "
                f"vote-only (no block).")
        liq_guard = self.liquidation_entry_guard(direction)
        if not liq_guard["ok"]:
            dash_logger.info(
                f"🗳️ [{strat_key}] Liquidation adverse to {direction} "
                f"({liq_guard['reason']}); vote-only (no block).")
        depth_guard = self.depth_entry_guard(direction)
        if not depth_guard["ok"]:
            dash_logger.info(
                f"🗳️ [{strat_key}] Depth adverse to {direction} "
                f"({depth_guard['reason']}); vote-only (no block).")
        if strat.is_paused:
            rem_pause = max(0.0, strat.paused_until - now)
            dash_logger.info(f"⏸️  [{strat_key}] Entry Blocked: Strategy in LOSING STREAK PAUSE ({rem_pause/3600.0:.1f}h remaining).")
            return
        if ENTRY_REJECT_BACKOFF_SECS > 0 and strat.last_margin_reject_time > 0:
            reject_age = now - strat.last_margin_reject_time
            if reject_age < ENTRY_REJECT_BACKOFF_SECS:
                rem_backoff = ENTRY_REJECT_BACKOFF_SECS - reject_age
                dash_logger.info(
                    f"⏸️  [{strat_key}] Entry Blocked: MARGIN REJECT BACKOFF "
                    f"({rem_backoff/60.0:.1f}m remaining) | last: {strat.last_margin_reject_msg or 'broker rejection'}"
                )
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

        # Legacy exhaustion veto is only meaningful for the v14.9 builtins.
        # S/R plugins report closeness-to-level (higher = better entry), so a
        # >90 reading must never block them.
        is_plugin_signal = strat_key in getattr(self, "_strat_entry_meta", {})
        if not is_plugin_signal and strat.proximity_pct > 90.0:
            dash_logger.info(f"🛑 [{strat_key}] Entry Blocked: Signal exhausted (+{strat.proximity_pct:.0f}% > 90%).")
            return
        if (strat_key not in self._independent_entry_keys()
                and now - strat.last_exit_time
                < STRATEGY_REENTRY_COOLDOWN_SECS):
            remaining = STRATEGY_REENTRY_COOLDOWN_SECS - (now - strat.last_exit_time)
            dash_logger.info(
                f"⏳ [{strat_key}] Entry Blocked: SAME-STRATEGY COOLDOWN "
                f"({remaining/60.0:.1f}m remaining; last exit: "
                f"{strat.last_exit_reason or 'closed'})")
            return
        if not bypass_entry_filter:
            decision = self.short_entry_decision(current_price) if direction == "short"                 else self.long_entry_decision(current_price)
            if decision["mode"] == "block":
                dash_logger.info(
                    f"🗳️ [{strat_key}] Entry gate adverse ({decision['reason']}); "
                    f"vote-only (no block).")
            volume_probe = bool(volume_probe or decision["mode"] == "volume_probe")
        self.volume_probe_active = bool(volume_probe)

        # Long funnel confirmation: longs need the bullish funnel mirror
        if direction == "long" and not bypass_entry_filter:
            if not (self.funnel_pass_strict_long or self.funnel_pass_relaxed_long):
                dash_logger.info(
                    f"🗳️ [{strat_key}] Long entry blocked: bullish funnel incomplete "
                    f"(candle={self.funnel_candle_ok_long} sweep={self.funnel_sweep_ok_long} "
                    f"vol={self.funnel_volume_ok_long} m15={self.funnel_m15_ok_long})")
                return

        # Dedicated Slot Margin Budget (fixed per slot by tier)
        allocated_margin = round(self.account_equity * slot.budget_pct, 2)
        budget_share = slot.budget_pct

        atr_source = getattr(self, "sl_atr_source", "1h")
        atr_ref = self.macro_atr_1h
        if atr_source == "4h":
            atr_ref = getattr(self, "macro_atr_4h", 0.0) or self.macro_atr_1h
        atr_mult_override = getattr(self, "sl_atr_mult_override", None)
        atr_exact = bool(getattr(self, "sl_atr_exact", False))
        fixed_sl_pct = max(
            0.0, float(getattr(self, "entry_fixed_sl_pct", 0.0) or 0.0))
        if fixed_sl_pct > 0:
            fixed_sl_pct = max(fixed_sl_pct, ENTRY_MIN_SL_PCT * 100.0)
            safe_sl_dist = max(
                0.01, fixed_entry_sl_distance(current_price, fixed_sl_pct))
        elif atr_exact and atr_mult_override and atr_mult_override > 0:
            safe_sl_dist = enforce_entry_min_sl(
                max(0.60, atr_mult_override * atr_ref), current_price)
        else:
            min_breathing_room = max(0.60, 1.2 * atr_ref)
            raw_sl_dist = max(min_breathing_room,
                              lookback_high - current_price + (0.25 * atr_ref))
            sl_atr_cap = (atr_mult_override if atr_mult_override and atr_mult_override > 0
                          else slot.sl_atr_mult if slot.sl_atr_mult and slot.sl_atr_mult > 0
                          else MAX_SL_ATR_MULT)
            safe_sl_dist = round(min(raw_sl_dist, sl_atr_cap * atr_ref), 2)
            # Minimum stop-loss room applies to both the ATR-capped and exact
            # 10x-ATR replay/live paths. A stop tighter than 5% is noise and
            # gets whipsawed before the trend matures.
            safe_sl_dist = enforce_entry_min_sl(safe_sl_dist, current_price)
        if direction == "long":
            sl_price = round(current_price - safe_sl_dist, 2)
        else:
            sl_price = round(current_price + safe_sl_dist, 2)

        # Fee-aware stop gate: reject setups where the round-trip fee is too
        # large a fraction of 1R. Churn on tight stops is where fees eat the
        # edge; a wider stop (or fewer trades) is preferred over paying fees.
        if FEE_STOP_GATE_FRAC > 0 and current_price > 0 and safe_sl_dist > 0:
            stop_pct = safe_sl_dist / current_price
            round_trip_fee = float(MAKER_FEE_PCT) + float(TAKER_FEE_PCT)
            fee_frac = round_trip_fee / stop_pct if stop_pct > 0 else 0.0
            if fee_frac > FEE_STOP_GATE_FRAC:
                self.fee_gate_blocks = int(getattr(self, "fee_gate_blocks", 0)) + 1
                trace("fee_gate_reject", strat=strat_key, side=direction,
                      price=current_price, stop_pct=stop_pct,
                      fee_frac=fee_frac, threshold=FEE_STOP_GATE_FRAC)
                dash_logger.info(
                    f"🛑 [{strat_key}] Entry Blocked: fee drag "
                    f"{fee_frac*100:.1f}% of stop > "
                    f"{FEE_STOP_GATE_FRAC*100:.1f}% (stop "
                    f"{stop_pct*100:.2f}%, fee {round_trip_fee*100:.3f}%).")
                return

        # 3. Stop Clustering Check (Domino Stop Prevention)
        cluster_band = STOP_CLUSTER_ATR_FRAC * atr_ref
        clustered_slots = [s for s in self.slots.values() if s.occupied and abs(s.sl_price - sl_price) <= cluster_band]
        if len(clustered_slots) >= MAX_STOPS_PER_CLUSTER:
            dash_logger.info(f"🛑 [STOP CLUSTER REJECT] {len(clustered_slots)} slots already have stops clustered within +/-${cluster_band:.2f} of ${sl_price:.2f}. Blocking [{strat_key}] to prevent domino stops.")
            return

        # 3b. Entry spacing: keep distance between same-side entries so SOL
        #     wicks don't stack the book at one price (no all-in at one spot).
        #     Directional modes implement the smart-grid staircase.
        if ENTRY_MIN_SPACING_ATR > 0:
            spacing_atr_ref = float(getattr(self, "macro_atr_4h", 0.0) or 0.0)
            spacing_atr_label = "4h"
            if spacing_atr_ref <= 0:
                spacing_atr_ref = float(atr_ref or 0.0)
                spacing_atr_label = "fallback"
        else:
            spacing_atr_ref = 0.0
            spacing_atr_label = "off"
        if ENTRY_MIN_SPACING_ATR > 0 and spacing_atr_ref > 0:
            spacing = ENTRY_MIN_SPACING_ATR * spacing_atr_ref
            same_side_entries = []
            for _s in self.slots.values():
                if (not _s.occupied or _s is slot
                        or str(getattr(_s, "direction", "short")) != str(direction or "short")):
                    continue
                _ep = float(getattr(_s, "entry_price", 0.0) or 0.0)
                if _ep > 0:
                    same_side_entries.append(_ep)
            active_trade_count = sum(
                1 for _s in self.slots.values() if _s.occupied)
            if active_trade_count == 1 and same_side_entries:
                side = str(direction or "short").lower()
                blocked, open_entry, grid_limit = entry_spacing_check(
                    current_price, same_side_entries, spacing, side,
                    ENTRY_SPACING_MODE)
                if blocked:
                    self.entry_spacing_blocks = int(getattr(self, "entry_spacing_blocks", 0)) + 1
                    gap = abs(current_price - open_entry) if open_entry else 0.0
                    trace("entry_spacing_reject", strat=strat_key, side=side,
                          price=current_price, open_entry=open_entry,
                          gap=gap, spacing=spacing,
                          spacing_atr=ENTRY_MIN_SPACING_ATR,
                          spacing_atr_timeframe=spacing_atr_label,
                          mode=ENTRY_SPACING_MODE, grid_limit=grid_limit)
                    if ENTRY_SPACING_MODE == "both":
                        detail = f"gap ${gap:.2f} < ${spacing:.2f}"
                    elif ENTRY_SPACING_MODE == "classic":
                        detail = (f"needs {'above' if side == 'short' else 'below'} "
                                  f"${grid_limit:.2f}")
                    else:
                        detail = (f"needs {'below' if side == 'short' else 'above'} "
                                  f"${grid_limit:.2f}")
                    dash_logger.info(
                        f"🛑 [{strat_key}] Entry Blocked: smart-grid spacing "
                        f"({side}, {ENTRY_SPACING_MODE}, {detail}). Give it room.")
                    return

        # 3c. Directional entry-relative gaps. These are independent of the
        # legacy ATR staircase and use the operator's percentage parameters.
        same_direction_gap_pct = float(
            globals().get("ENTRY_SAME_DIRECTION_GAP_PCT", 0.0) or 0.0)
        opposite_direction_gap_pct = float(
            globals().get("ENTRY_OPPOSITE_DIRECTION_GAP_PCT", 0.0) or 0.0)
        same_direction_entries = [
            float(s.entry_price)
            for s in self.slots.values()
            if (s.occupied and s is not slot
                and float(getattr(s, "entry_price", 0.0) or 0.0) > 0
                and str(getattr(s, "direction", "short")).lower()
                == str(direction or "short").lower())
        ]
        if same_direction_gap_pct > 0 and same_direction_entries:
            blocked, ref_entry, gap_limit = directional_entry_gap_check(
                current_price, same_direction_entries,
                same_direction_gap_pct, direction)
            if blocked:
                self.entry_gap_blocks = int(
                    getattr(self, "entry_gap_blocks", 0)) + 1
                trace("same_direction_gap_reject", strat=strat_key,
                      side=direction, price=current_price,
                      reference_entry=ref_entry, gap_limit=gap_limit,
                      gap_pct=same_direction_gap_pct)
                dash_logger.info(
                    f"🛑 [{strat_key}] Entry Blocked: same-direction gap "
                    f"{same_direction_gap_pct:g}% requires "
                    f"{direction} price {'>=' if str(direction).lower() == 'long' else '<='} "
                    f"${gap_limit:.4f} (open ${ref_entry:.4f}).")
                return

        # Opposite-direction gap applies to ANY occupied opposite slot, not
        # just profitable ones. This prevents a long and short from sitting at
        # (or near) the same price and pulling each other. Each side still
        # picks independently by score; the gap only stops same-price
        # collision.
        opposite_entries = [
            float(s.entry_price)
            for s in self.slots.values()
            if (s.occupied and s is not slot
                and float(getattr(s, "entry_price", 0.0) or 0.0) > 0
                and str(getattr(s, "direction", "short")).lower()
                != str(direction or "short").lower())
        ]
        if opposite_direction_gap_pct > 0 and opposite_entries:
            blocked, ref_entry, gap_limit = directional_entry_gap_check(
                current_price, opposite_entries,
                opposite_direction_gap_pct, direction)
            if blocked:
                self.entry_gap_blocks = int(
                    getattr(self, "entry_gap_blocks", 0)) + 1
                trace("opposite_direction_gap_reject", strat=strat_key,
                      side=direction, price=current_price,
                      reference_entry=ref_entry, gap_limit=gap_limit,
                      gap_pct=opposite_direction_gap_pct)
                dash_logger.info(
                    f"🛑 [{strat_key}] Entry Blocked: opposite-direction gap "
                    f"{opposite_direction_gap_pct:g}% requires "
                    f"{direction} price {'>=' if str(direction).lower() == 'long' else '<='} "
                    f"${gap_limit:.4f} (open ${ref_entry:.4f}).")
                return

        transfer_source: Optional[PhysicalSlot] = None
        # 3d. Duplicate position check: prevent opening the same market+side
        # in multiple slots so two sleeves never pull against each other at
        # the same price. Each side still picks independently by score; this rule
        # only blocks exact market+side duplication.
        dup_market = str(getattr(strat, "market", strat_key) or strat_key).upper()
        for _s in self.slots.values():
            if (not _s.occupied or _s is slot):
                continue
            _s_market = str(getattr(_s, "market", "") or "").upper()
            _s_side = str(getattr(_s, "direction", "short") or "short").lower()
            if _s_market == dup_market and _s_side == str(direction or "short").lower():
                _s_ep = float(getattr(_s, "entry_price", 0.0) or 0.0)
                self.entry_dup_blocks = int(getattr(self, "entry_dup_blocks", 0)) + 1
                trace("duplicate_position_reject", strat=strat_key, side=direction,
                      market=_s_market, price=current_price,
                      existing_entry=_s_ep,
                      reason="same market+side already open in another slot")
                dash_logger.info(
                    f"❍ [{strat_key}] Entry Blocked: duplicate position "
                    f"({_s_market} {_s_side}) already open in slot "
                    f"SLOT-{int(getattr(_s, 'slot_no', 0)):02d} @ ${_s_ep:.4f}.")
                return

        profitable_opposite = self._profitable_opposite_slots(
            direction, current_price)
        if profitable_opposite:
            transfer_source = self._select_opposite_transfer_source(
                direction, current_price, opposite_direction_gap_pct)
            if transfer_source is None and opposite_direction_gap_pct > 0:
                self.entry_gap_blocks = int(
                    getattr(self, "entry_gap_blocks", 0)) + 1
                trace("opposite_transfer_gap_reject", strat=strat_key,
                      side=direction, price=current_price,
                      gap_pct=opposite_direction_gap_pct,
                      profitable_sources=len(profitable_opposite))
                dash_logger.info(
                    f"🛑 [{strat_key}] Entry Blocked: opposite-direction "
                    f"transfer gap {opposite_direction_gap_pct:g}% not met "
                    f"against {len(profitable_opposite)} profitable "
                    f"opposite slot(s). Waiting for the slow-TP price.")
                return

        # Sizing determination:
        # If strategy is reduced: probe 1x only (never scale in)
        # Strict 4-4: stage 2 (full dedicated leverage)
        # Relaxed: stage 1 (1x probe)
        oversold_probe = str(getattr(self, "rsi_short_mode", "")) in (
            "probe_down", "probe_up")
        if oversold_probe or volume_probe:
            # The 20-30 band is always a 1x probe. A consensus 2x fallback must
            # not upgrade it, and scale-in stays disabled while the band holds.
            consensus_leverage = 0.0
        # Liquidation priority: when short liquidations dominate (longs are the
        # priority side), shorts may still enter but only as a 1x probe.
        # PRIORITY LONG regime: shorts are allowed only as a 1x probe, and
        # only when the funnel confirms 4/4. Without a full funnel the short
        # is skipped entirely (the long side has priority).
        # The gate has already granted the side and its leverage ceiling. A
        # probe is always 1x; a normal grant is capped at the gate ceiling.
        # Conviction routing still selects the slot, but the gate decides how
        # much leverage that slot may actually use.
        governor_owns_lev = bool(getattr(self, "_governor_owns_lev", False))
        governor_base_lev = 0.0
        governor_ceiling_lev = 0.0
        if governor_owns_lev:
            # The Governor sets the base leverage. The approved phase/slot
            # ceiling is stored on slot.max_lev so the vote may raise leverage
            # within that ceiling without changing structural margin budget.
            desired_entry_lev = float(
                getattr(self, "_governor_entry_lev", 0.0) or 0.0)
            if desired_entry_lev <= 0:
                desired_entry_lev = 1.0
            governor_base_lev = min(desired_entry_lev, slot.max_lev)
            governor_ceiling_lev = min(
                slot.max_lev,
                max(governor_base_lev, float(getattr(
                    self, "_governor_leverage_ceiling", slot.max_lev) or 0.0)),
            )
            effective_lev = self.vote_boosted_leverage(
                direction, governor_base_lev, governor_ceiling_lev)
            stage_num = 1
            stage_name = (f"Stage 1 (Governor {governor_base_lev:.1f}x -> "
                          f"vote {effective_lev:.1f}x; max {slot.max_lev:.0f}x)")
        elif gate_probe:
            consensus_leverage = 0.0
            effective_lev = min(ENTRY_GATE_PROBE_LEV, slot.max_lev)
            stage_num = 1
            stage_name = "Stage 1 (vote probe: 4/4 funnel, 1x)"
        elif volume_probe:
            effective_lev = min(PROBE_LEVERAGE_MULT, slot.max_lev)
            stage_num = 1
            stage_name = "Stage 1 (volume-profile continuation probe 1x)"
        elif oversold_probe:
            # Oversold band (1H RSI 20-30): probe at 1x only; a pullback bounce
            # is likely, so never commit full tier leverage.
            effective_lev = min(PROBE_LEVERAGE_MULT, slot.max_lev)
            stage_num = 1
            stage_name = (f"Stage 1 (RSI {self.rsi_short_mode.replace('probe_', '')} "
                          "probe 1x)")
        elif consensus_leverage > 0:
            effective_lev = min(float(consensus_leverage), slot.max_lev)
            stage_num = 2
            stage_name = f"Consensus Override ({effective_lev:.0f}x)"
        elif strat.reduced:
            effective_lev = min(1.0, slot.max_lev)
            stage_num = 1
            stage_name = "Stage 1 (1x Reduced Risk Probe)"
        elif CONVICTION_ROUTING:
            effective_lev = min(slot.max_lev, gate_leverage or slot.max_lev)
            stage_num = 2
            stage_name = f"Conviction {slot.conviction} ({effective_lev:.0f}x)"
        elif STAGE2_ENABLED and is_strict and (STAGE2_PROX_MIN <= strat.proximity_pct <= STAGE2_PROX_MAX):
            effective_lev = min(slot.max_lev, gate_leverage or slot.max_lev)
            stage_num = 2
            stage_name = f"Stage 2 ({effective_lev:.0f}x Full Dedicated Leverage)"
        else:
            effective_lev = min(PROBE_LEVERAGE_MULT, slot.max_lev)
            stage_num = 1
            stage_name = f"Stage 1 ({effective_lev:.1f}x Probe Sizing)"
        # The gate ceiling is final: never let a legacy branch exceed it.
        if gate_leverage > 0:
            effective_lev = min(effective_lev, gate_leverage)
            if governor_owns_lev:
                governor_base_lev = min(governor_base_lev, gate_leverage)
                governor_ceiling_lev = min(governor_ceiling_lev, gate_leverage)
        if not governor_owns_lev:
            governor_base_lev = float(effective_lev)
            governor_ceiling_lev = float(slot.max_lev)

        # Per-level volume quality gate. A 1x probe only needs a healthy
        # liquidity floor; full leverage must show progressively stronger
        # participation. This prevents dead-volume entries without removing
        # early discovery at Level 1.
        volume_thresholds = {
            1: VOLUME_LEVEL1_MIN_RVOL,
            2: VOLUME_LEVEL2_MIN_RVOL,
            3: VOLUME_LEVEL3_MIN_RVOL,
            4: VOLUME_LEVEL4_MIN_RVOL,
            5: VOLUME_LEVEL5_MIN_RVOL,
        }
        volume_ratio = float(getattr(self, "entry_volume_ratio", 0.0) or 0.0)
        volume_level = max(1, min(5, int(round(effective_lev))))
        volume_threshold = volume_thresholds[volume_level]
        self.volume_level_reason = (
            f"RVOL {volume_ratio:.2f} / min {volume_threshold:.2f} "
            f"for {volume_level}x")
        if not traffic_owned and volume_ratio < volume_threshold:
            dash_logger.info(
                f"🛑 [{strat_key}] Entry blocked: low relative volume "
                f"({self.volume_level_reason}).")
            return

        # TP-room gate: the visible book must have enough clear liquidity
        # between entry and the strategy target. Use the strategy's own TP1
        # (the slot is only configured after the order), including the probe
        # half-target adjustment, so the gate measures the real target.
        planned_tp1_r = effective_tp1_r(
            _tp1_target_r(float(strat.tp1_r)), stage_num)
        if direction == "long":
            planned_tp1 = round(current_price + (planned_tp1_r * safe_sl_dist), 2)
        else:
            planned_tp1 = round(current_price - (planned_tp1_r * safe_sl_dist), 2)
        tp_room = self.depth_tp_room(direction, current_price, planned_tp1,
                                     notional=0.0)
        if not tp_room["ok"]:
            dash_logger.info(
                f"🗳️ [{strat_key}] TP ROOM adverse ({tp_room['reason']}); vote-only.")

        if slot.conviction_score <= 0:
            slot.conviction_score = float(
                strat.last_conviction_score or self._conviction_score(
                    strat, current_price, is_strict, not is_strict)
            )

        usable_margin = (allocated_margin if self.dry_run
                         else self.affordable_margin(allocated_margin))
        # MAIN may reclaim margin from SUB when free margin caps its budget:
        # close SUB sleeves (positive first, else worst loser) until the MAIN
        # allocation is funded or no eligible sleeves remain. This must run
        # before the $2 free-margin hard stop, since reclaim is exactly when
        # free margin is tight.
        if (not self.dry_run and governor_owns_lev
                and usable_margin < allocated_margin - 1e-9):
            freed_total = 0.0
            for _attempt in range(12):
                need = allocated_margin - usable_margin
                if need <= 1e-9:
                    break
                try:
                    freed = await self._maybe_free_sub_budget(round(need, 2))
                except Exception:
                    freed = 0.0
                if freed <= 0:
                    break
                freed_total += float(freed)
                usable_margin = self.affordable_margin(allocated_margin)
            if freed_total > 0:
                dash_logger.info(
                    f"💰 [MAIN BUDGET] Reclaimed ${freed_total:.2f} from SUB; "
                    f"usable margin ${usable_margin:.2f} "
                    f"(allocated ${allocated_margin:.2f}).")

        # Available margin safety check: Never exceed real free margin on exchange
        if not self.dry_run and self.free_margin < 2.0:
            dash_logger.info(f"⏸️ [INSUFFICIENT FREE MARGIN] Free margin on exchange (${self.free_margin:.2f}) < $2.00 buffer. Holding [{strat_key}] for open trades to exit/TP.")
            return

        # Volatility-scaled entry size: when the market is running wide
        # (ATR% above a reference), reduce effective leverage so the position
        # stays patient and risk is kept constant instead of oversizing into a
        # volatile move. Calm markets keep full entry size.
        try:
            cur_atr_pct = (
                float(atr_ref) / current_price * 100.0
                if (atr_ref and current_price > 0) else 0.0)
        except Exception:
            cur_atr_pct = 0.0
        ref_vol = 2.0
        vol_scale = 1.0
        if cur_atr_pct > 0 and ref_vol > 0:
            vol_scale = max(0.5, min(1.0, ref_vol / cur_atr_pct))
        effective_lev = max(1.0, round(effective_lev * vol_scale, 2))
        target_notional = round(usable_margin * effective_lev, 2)

        # Tier budget allocator. Each tier owns a fixed notional share, split
        # equally across that tier's physical slots. Tiers never borrow from
        # one another, so only the tier total varies with leverage.
        alloc_tier = self.tier_rank(slot)
        tier_pool = 0.0
        if (TIER_BUDGET_ENABLED and consensus_leverage <= 0
                and not getattr(self, "_per_slot_budget", False)):
            tier_pool = min(self.tier_target_notional(alloc_tier)
                            * effective_lev / max(slot.max_lev, 1e-9),
                            max(0.0, self.portfolio_notional_limit() - self.long_entry_notional()))
            target_notional = round(
                tier_pool * self.stage_notional_factor(slot, stage_num), 2)
        if consensus_leverage > 0:
            available = max(0.0, self.portfolio_notional_limit() -
                            self.current_portfolio_notional(current_price))
            target_notional = min(self.consensus_notional_budget(consensus_leverage),
                                  available)
        target_notional = round(max(0.0, target_notional), 2)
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
        if TIER_RISK_CAP_PCT > 0:
            tier_open_risk = self.tier_stop_risk(self.tier_rank(slot))
            max_tier_risk = self.account_equity * TIER_RISK_CAP_PCT
            remaining_tier_risk = max(0.0, max_tier_risk - tier_open_risk)
            if target_qty * safe_sl_dist > remaining_tier_risk:
                capped_qty = round(remaining_tier_risk / (safe_sl_dist + 1e-9), 1)
                if capped_qty < 0.1:
                    dash_logger.info(
                        f"🛑 [TIER RISK CAP] {slot.max_lev:.0f}x tier stop risk "
                        f"${tier_open_risk:.2f} / ${max_tier_risk:.2f} leaves no room for [{strat_key}]."
                    )
                    return
                dash_logger.info(
                    f"🛡️  [TIER RISK CAP: {strat_key}] Downsizing {target_qty} -> "
                    f"{capped_qty} SOL to keep {slot.max_lev:.0f}x tier stop risk "
                    f"under ${max_tier_risk:.2f}."
                )
                target_qty = capped_qty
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

        # Clamp to the slot's fixed tier share after the risk caps decide the
        # final size. Never trim another slot or borrow another tier.
        if (TIER_BUDGET_ENABLED and consensus_leverage <= 0
                and tier_pool > 0
                and not getattr(self, "_per_slot_budget", False)):
            target_notional = round(target_qty * current_price, 2)
            same_used_after = sum(self.slot_entry_notional(s)
                                  for s in self.slots.values()
                                  if s.occupied and self.tier_rank(s) == alloc_tier)
            available = max(0.0, self.tier_notional_capacity(alloc_tier) - same_used_after)
            if target_notional > available + TIER_BUDGET_TOLERANCE_USD:
                target_qty = max(0.1, np.floor(available / (current_price + 1e-9) * 10.0) / 10.0)
                dash_logger.info(
                    f"🛡️  [TIER BUDGET] [{strat_key}] trimmed target to "
                    f"{target_qty:.1f} SOL (${target_qty * current_price:,.2f}) "
                    f"to stay inside its {slot.max_lev:.0f}x tier allocation."
                )

        if target_qty < MIN_ENTRY_QTY:
            dash_logger.info(f"🛑 [{strat_key}] Entry Blocked: size {target_qty:.1f} SOL below MIN_ENTRY_QTY {MIN_ENTRY_QTY:.1f}.")
            return
        target_notional = round(target_qty * current_price, 2)
        if target_notional < MIN_ENTRY_NOTIONAL:
            dash_logger.info(f"🛑 [{strat_key}] Entry Blocked: notional ${target_notional:.2f} below MIN_ENTRY_NOTIONAL ${MIN_ENTRY_NOTIONAL:.2f}.")
            return
        # 6. Notional ceilings. Keep per-slot and whole-account exposure inside
        # the configured multiples of current equity, including the long overlay.
        requested_qty = target_qty
        if self.max_slot_notional_pct > 0:
            slot_cap_qty = np.floor(self.slot_notional_limit() / (current_price + 1e-9) * 10.0) / 10.0
            target_qty = min(target_qty, slot_cap_qty)
        if self.max_portfolio_notional_pct > 0:
            available_notional = max(0.0, self.portfolio_notional_limit() - self.current_portfolio_notional(current_price))
            portfolio_cap_qty = np.floor(available_notional / (current_price + 1e-9) * 10.0) / 10.0
            target_qty = min(target_qty, portfolio_cap_qty)
        target_qty = round(max(0.0, target_qty), 1)
        if target_qty < 0.1:
            dash_logger.info(
                f"🛑 [{strat_key}] Entry Blocked: notional cap reached "
                f"(current ${self.current_portfolio_notional(current_price):,.2f} / "
                f"max ${self.portfolio_notional_limit():,.2f})."
            )
            return
        if target_qty + 1e-9 < requested_qty:
            dash_logger.info(
                f"🛡️  [NOTIONAL CAP: {strat_key}] Downsizing {requested_qty:.1f} -> "
                f"{target_qty:.1f} SOL (slot cap ${self.slot_notional_limit():,.2f}, "
                f"portfolio cap ${self.portfolio_notional_limit():,.2f})."
            )
        target_notional = round(target_qty * current_price, 2)
        # Gate posts margin at the market's fixed leverage, so every fill needs
        # notional / base_leverage of collateral regardless of the slot tier.
        effective_margin_lev = self.base_leverage if stage_num == 1 else effective_lev
        required_margin = round(target_notional / self.base_leverage, 2)
        margin_required = round(target_notional / effective_margin_lev, 2)
        margin_budget = round(max(0.0, self.free_margin - MIN_FREE_MARGIN_USD), 2)
        if not self.dry_run:
            buffer_mult = 1.0 + ENTRY_MARGIN_BUFFER_PCT / 100.0
            needed_with_buffer = round(required_margin * buffer_mult, 2)
            if needed_with_buffer > margin_budget:
                affordable_qty = round(max(0.0, np.floor(
                    margin_budget / buffer_mult * self.base_leverage
                    / (current_price + 1e-9) * 10.0) / 10.0), 1)
                if affordable_qty < max(MIN_ENTRY_QTY, 0.1):
                    dash_logger.info(
                        f"🛑 [{strat_key}] Entry Blocked: INSUFFICIENT FREE MARGIN. "
                        f"Need ${needed_with_buffer:,.2f} (${required_margin:,.2f} +"
                        f"{ENTRY_MARGIN_BUFFER_PCT:.0f}% buffer) for {target_qty:.1f} SOL, "
                        f"free ${self.free_margin:,.2f} (budget ${margin_budget:,.2f})."
                    )
                    return
                dash_logger.info(
                    f"🛡️  [MARGIN CAP: {strat_key}] Downsizing {target_qty:.1f} -> {affordable_qty:.1f} SOL "
                    f"(needs ${needed_with_buffer:,.2f}, free ${self.free_margin:,.2f})."
                )
                target_qty = affordable_qty
                target_notional = round(target_qty * current_price, 2)
                required_margin = round(target_notional / self.base_leverage, 2)
                margin_required = round(target_notional / effective_margin_lev, 2)

        dash_logger.info("")
        dash_logger.info("**************************************************************************")
        dash_logger.info(f"🚨 [ENTRY TRIGGERED: {stage_name}] >>> [SLOT-{slot.slot_no:02d} | T{slot.tier} {slot.max_lev:.0f}x] -> [{strat_key}] ({strat.name}) <<<")
        dash_logger.info(f"   Size: {target_qty} SOL (${target_notional:,.2f} Notional | ${margin_required:,.2f} Margin @ {effective_margin_lev:.0f}x Market Lev) | Entry: ${current_price:.2f}")
        dash_logger.info(f"   Slot Budget: {budget_share*100:.1f}% (${allocated_margin:,.2f}) | SL: ${sl_price:.2f} (-${safe_sl_dist:.2f})")
        pending_tp1_r = (
            _tp1_target_r(max(BROKER_CONSENSUS_TP1_R, 1e-9))
            if consensus_leverage > 0 else _tp1_target_r(float(strat.tp1_r)))
        display_tp1_r = effective_tp1_r(pending_tp1_r, stage_num)
        dash_logger.info(f"   Conviction: {slot.conviction} | Targets: TP1 (+{display_tp1_r:g}R) | TP2 (+{slot.tp2_r}R) | BE Trigger (+{slot.be_r}R)")
        dash_logger.info("**************************************************************************")
        # Assign the strategy's TP1-R and TP2-R to the slot BEFORE the
        # ladder/entry geometry uses them. Both default to 0.0 on a fresh
        # PhysicalSlot; without this TP1 and TP2 collapse to entry price and
        # every trade closes immediately at breakeven. For ladder entries
        # _configure_strategy_slot() is never called (the ladder path returns
        # early), so we must set them here.
        slot.tp1_r = effective_tp1_r(pending_tp1_r, stage_num)
        slot.tp2_r = strat.tp2_r

        # Flatten the long only after every strategy and risk check has passed.
        # A blocked short must never close a healthy long as a side effect.
        if self.long_short_conflict(direction):
            if not await self._release_long_for_short(
                    current_price, strat_key,
                    "CONSENSUS" if consensus_leverage > 0 else "STRICT"):
                return

        # -----------------------------------------------------------
        # LADDER ENTRY: multiple limit rungs from signal price to band
        # Short: prices rise from lower band to upper band; Long: fall from upper band to lower band
        # Each rung reserves fixed margin; pending rungs shrink available budget.
        # No two rungs share a price (ladder property).
        # -----------------------------------------------------------
        if LADDER_ENTRY_ENABLED and LADDER_ENTRY_COUNT > 1:
            # Strategy TP1/TP2 prices off current price (same geometry as single entry).
            if direction == "long":
                tp_price_l = round(current_price + (slot.tp1_r * safe_sl_dist), 2)
                tp2_price_l = round(current_price + (slot.tp2_r * safe_sl_dist), 2)
            else:
                tp_price_l = round(current_price - (slot.tp1_r * safe_sl_dist), 2)
                tp2_price_l = round(current_price - (slot.tp2_r * safe_sl_dist), 2)
            tp1_r_eff = slot.tp1_r  # already effective from line 10993
            ladder_result = await self._place_ladder_entry(
                slot, strat_key, direction, current_price, safe_sl_dist,
                target_notional, target_qty, allocated_margin,
                effective_lev, stage_num,
                sl_price, tp_price_l, tp2_price_l, tp1_r_eff, slot.tp2_r, slot.be_r,
                lookback_low=anchor_low, lookback_high=lookback_high,
                governor_base_lev=governor_base_lev,
                governor_ceiling_lev=governor_ceiling_lev)
            if ladder_result is None:
                return  # ladder blocked or failed
            if transfer_source is not None and (
                    not transfer_source.occupied or transfer_source.size <= 0):
                transfer_source = None
            if transfer_source is not None:
                await self._cancel_ladder_rungs(int(transfer_source.slot_no))
                transfer_source.transfer_target_slot_no = int(slot.slot_no)
                transfer_source.transfer_mode = "source"
                dash_logger.info(
                    f"🔄 [OPPOSITE TRANSFER] SLOT-{slot.slot_no:02d} "
                    f"{str(direction).upper()} ladder will slow-TP "
                    f"SLOT-{transfer_source.slot_no:02d} "
                    f"{str(transfer_source.direction).upper()} "
                    f"({transfer_source.size:.4g} remaining).")
            # Ladder armed: slot is occupied but entry/size update as rungs fill.
            slot.order_id = f"ladder-{slot.slot_no}-{int(now * 1000)}"
            # Skip the single-order path below; ladder rungs are managed separately.
            applied_ladder_lev = float(
                ladder_result.get("effective_leverage", 0.0) or 0.0)
            self._run_ladder_post_entry(
                slot, strat_key, direction, current_price,
                safe_sl_dist, sl_price, tp_price_l, tp2_price_l,
                stage_num, tp1_r_eff, slot.tp2_r, slot.be_r, now,
                applied_ladder_lev, allocated_margin=allocated_margin,
                governor_base_lev=governor_base_lev,
                governor_ceiling_lev=governor_ceiling_lev)
            if transfer_source is not None:
                slot.transfer_source_slot_no = int(transfer_source.slot_no)
                slot.transfer_mode = "target"
                self.save_statistics()
            return

        order_id = f"paper-{slot.slot_no}-{int(now * 1000)}"
        order_side = "buy" if direction == "long" else "sell"
        intent_key = f"{slot.slot_no}:{direction}:{strat_key}"
        if now < float(self._entry_intents.get(intent_key, 0.0)):
            dash_logger.info(f"⏸️ [{strat_key}] Entry held: prior broker intent still resolving")
            return
        self._entry_intents[intent_key] = now + max(30.0, ENTRY_REJECT_BACKOFF_SECS / 10.0)
        if not self.dry_run:
            try:
                # First step of every trade execution: fix the market at
                # 5x isolated. Notional sizing carries the effective leverage
                # (0.1x-5x) for this order.
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5, require_flat=False)
                self.trade_setup_ready = True
                order = await self.exchange.create_order(
                    self.market, "market", order_side, target_qty,
                    params={"reduceOnly": False,
                            "_copier_trade_id": f"slot:{slot.slot_no}"})
                if order_rejected(order):
                    raise RuntimeError("exchange rejected market entry order")
                order_id = str((order or {}).get("id") or "")
                if not order_id:
                    raise RuntimeError("exchange returned no order id")
            except Exception as e:
                err_text = str(e).replace("\n", " ")[:160]
                self._record_entry_rejection(slot, strat, err_text)
                if self.telegram and self.telegram.enabled:
                    try:
                        asyncio.create_task(self.telegram.send(
                            f"⚠️ V14 ENTRY REJECTED\n{self.market}\n{strat_key}: {err_text}",
                            key=f"entry_reject:{strat_key}"))
                    except RuntimeError:
                        pass
                return
            else:
                self._entry_intents.pop(intent_key, None)
        else:
            self._entry_intents.pop(intent_key, None)

        # Occupy physical slot
        slot.occupied = True
        slot.direction = "long" if direction == "long" else "short"
        self._entry_counts[strat_key] = self._entry_counts.get(strat_key, 0) + 1
        slot.active_strat_key = strat_key
        if consensus_leverage > 0:
            self._configure_consensus_slot(slot)
        else:
            self._configure_strategy_slot(slot, strat)
        slot.entry_price = current_price
        slot.mfe = 0.0
        slot.mae = 0.0
        slot.sl_price = sl_price
        slot.sl_dist = safe_sl_dist
        # Probe entries may take a smaller first target, but never below 1R
        # while the SL minimum floor is active (5% SL => at least 5% TP1).
        slot.tp1_r = effective_tp1_r(pending_tp1_r, stage_num)
        if direction == "long":
            slot.tp1_price = round(current_price + (slot.tp1_r * safe_sl_dist), 2)
            slot.tp2_price = round(current_price + (slot.tp2_r * safe_sl_dist), 2)
        else:
            slot.tp1_price = round(current_price - (slot.tp1_r * safe_sl_dist), 2)
            slot.tp2_price = round(current_price - (slot.tp2_r * safe_sl_dist), 2)
        slot.size = target_qty
        slot.entry_time = now
        slot.tp1_hit = False
        slot.tp1_locked = False
        slot.last_recheck_time = now
        slot.last_flip_guard_time = now
        slot.be_active = False
        slot.scale_stage = stage_num
        # Store the leverage represented by the final, post-cap order size.
        # Risk, margin, and notional caps can reduce the requested sizing tier.
        slot.entry_lev = target_notional / max(allocated_margin, 1e-9)
        slot.entry_cap = float(
            governor_ceiling_lev or getattr(slot, "max_lev", 0.0) or 0.0)
        slot.allocated_margin = round(float(allocated_margin), 4)
        slot.governor_base_leverage = round(float(governor_base_lev), 4)
        slot.vote_leverage_at_entry = round(float(slot.entry_lev), 4)
        slot.vote_leverage_peak = round(float(slot.entry_lev), 4)
        slot.vote_governor_leverage = round(float(governor_base_lev), 4)
        slot.vote_base_notional = 0.0
        slot.vote_budget_at_entry = 0.0
        slot.vote_budget_peak = 0.0
        slot.last_vote_resize_at = 0.0
        slot.order_id = order_id
        # Register the live trade so an orphaned exchange position can be
        # re-associated with this slot after a restart or dropped state.
        self._record_live_trade(slot, order_id)
        # Entry-timing context (everything online at entry): VWAP distance,
        # liquidation flow side, directional vote state and net. These let us
        # correlate entry conditions with entry->win/loss and pick the timing
        # threshold that raises WR.
        try:
            _vwap_dist_pct = ((current_price / self.rolling_vwap_24h - 1.0)
                              * 100.0) if float(getattr(self, "rolling_vwap_24h", 0.0) or 0.0) > 0 else 0.0
            _vote = self.directional_regime()
            _liq_side = self.liquidation_flow_side()
        except Exception:
            _vwap_dist_pct = 0.0
            _vote = {}
            _liq_side = ""
        trace("entry", strat=strat_key, slot=slot.slot_no, side=direction,
              price=current_price, qty=target_qty, notional=target_notional,
              lev=slot.entry_lev, sl_dist=safe_sl_dist, tp1=slot.tp1_price,
              tp2=slot.tp2_price, tp1_r=slot.tp1_r, stage=stage_num,
              time_stop_min=slot.time_stop_min,
              vwap_dist_pct=_vwap_dist_pct, liq_side=_liq_side,
              vote_state=_vote.get("state", ""),
              vote_net=_vote.get("net", 0.0),
              fng=float(getattr(self, "fng_value", 0.0) or 0.0))
        self.record_notional_peak(current_price)

        # Mark strategy as active in this slot
        strat.current_slot_no = slot.slot_no
        await self.arm_slot_exchange_stop(slot)
        await self.rearm_exchange_master_stop_loss()
        if self.dry_run and getattr(self, "copy_paper_signals", False):
            await self._mirror_master_order(
                self.market, "market", order_side, target_qty, None,
                {"reduceOnly": False}, {"id": order_id},
                source_trade_id=f"slot:{slot.slot_no}")
            await self._mirror_paper_slot_protection(slot)
        self.save_statistics()

    # ------------------------------------------------------------------
    # LADDER ENTRY HELPERS
    # ------------------------------------------------------------------
    @staticmethod
    def _precision_to_step(value: Any, default: float = 0.0) -> float:
        """Normalize a CCXT precision field to a positive quantity/price step."""
        try:
            raw = float(value)
        except (TypeError, ValueError):
            return default
        if not math.isfinite(raw) or raw <= 0:
            return default
        if raw <= 1.0:
            return raw
        return 10.0 ** (-int(raw))

    def _ladder_market_constraints(self, reference_price: float) -> dict:
        """Read the picked pair's minimum order and price constraints."""
        min_qty = max(float(MIN_ENTRY_QTY), 0.1)
        qty_step = min_qty
        price_tick = 0.0
        min_notional = max(0.0, float(MIN_ENTRY_NOTIONAL or 0.0))
        contract_size = 1.0
        try:
            exchange = getattr(self, "exchange", None)
            spec = exchange.market(self.market) if exchange is not None else {}
            spec = spec or {}
            limits = spec.get("limits") or {}
            amount_limits = limits.get("amount") or {}
            cost_limits = limits.get("cost") or {}
            limit_min = float(amount_limits.get("min") or 0.0)
            if math.isfinite(limit_min) and limit_min > 0:
                min_qty = max(min_qty, limit_min)
            contract_size = float(spec.get("contractSize") or 1.0)
            if not math.isfinite(contract_size) or contract_size <= 0:
                contract_size = 1.0
            precision = spec.get("precision") or {}
            amount_step = self._precision_to_step(precision.get("amount"), 0.0)
            price_tick = self._precision_to_step(precision.get("price"), 0.0)
            qty_step = max(min_qty, amount_step or 0.0)
            cost_min = float(cost_limits.get("min") or 0.0)
            if math.isfinite(cost_min) and cost_min > 0:
                min_notional = max(min_notional, cost_min)
        except Exception:
            pass
        min_rung_lots = 1
        unit_notional = max(
            float(reference_price or 0.0) * contract_size * qty_step, 1e-9)
        if min_notional > 0:
            min_rung_lots = max(
                1, int(math.ceil(min_notional / unit_notional - 1e-9)))
        return {
            "min_qty": min_qty,
            "qty_step": qty_step,
            "price_tick": price_tick,
            "contract_size": contract_size,
            "min_notional": min_notional,
            "min_rung_lots": min_rung_lots,
        }

    def _ladder_max_chunks_for_budget(
            self, allocated_margin: float, effective_leverage: float,
            reference_price: float, lower_price: float = 0.0,
            upper_price: float = 0.0,
            preferred_count: Optional[int] = None,
            filled_rungs: Optional[list[dict]] = None) -> int:
        """Return the most pair-floor rungs the current notional can fund.

        The denominator is deliberately independent of how many rungs happen
        to be armed right now. It uses the exact fractional effective leverage
        applied to the slot's fixed margin and the picked pair's minimum order
        size, then caps the result by the user's preferred chunk count and the
        number of distinct prices that fit inside the configured band.
        """
        try:
            margin = float(allocated_margin or 0.0)
            leverage = float(effective_leverage or 0.0)
            price = float(reference_price or 0.0)
        except (TypeError, ValueError):
            return 0
        if margin <= 0 or leverage <= 0 or price <= 0:
            return 0
        preferred = max(1, int(preferred_count or LADDER_ENTRY_COUNT))
        constraints = self._ladder_market_constraints(price)
        qty_step = float(constraints["qty_step"])
        contract_size = float(constraints["contract_size"])
        min_rung_lots = max(1, int(constraints["min_rung_lots"]))
        unit_notional = max(price * contract_size * qty_step, 1e-9)
        budget_notional = margin * leverage

        filled_count = 0
        filled_notional = 0.0
        for rung in (filled_rungs or []):
            if not isinstance(rung, dict) or not rung.get("filled", False):
                continue
            filled_count += 1
            fill_size = float(
                rung.get("filled_size", 0.0)
                or rung.get("size", 0.0) or 0.0)
            fill_price = float(
                rung.get("filled_price", 0.0)
                or rung.get("price", 0.0) or 0.0)
            filled_notional += fill_size * fill_price * contract_size
        remaining_lots = max(0, int(math.floor(
            max(0.0, budget_notional - filled_notional)
            / unit_notional + 1e-9)))
        max_by_budget = filled_count + remaining_lots // min_rung_lots

        max_by_price = preferred
        lower = float(lower_price or 0.0)
        upper = float(upper_price or 0.0)
        if lower > 0 and upper > 0:
            min_step_price = max(
                price * LADDER_ENTRY_MIN_STEP_PCT / 100.0,
                float(constraints["price_tick"] or 0.0),
                1e-9,
            )
            band_width = abs(upper - lower)
            max_by_price = max(
                1, int(math.floor(band_width / min_step_price + 1e-9)) + 1)

        return max(0, min(preferred, max_by_budget, max_by_price))

    def _ladder_rung_prices(self, current_price: float, direction: str,
                            count: int, lower_band_pct: float, upper_band_pct: float,
                            lookback_low: float, lookback_high: float,
                            min_step_pct: float,
                            price_tick: float = 0.0) -> tuple[list[float], float, float]:
        """Return distinct rung prices plus the lower/upper band prices.

        When lower_band_pct / upper_band_pct are 0, bands are derived from the
        observed price reaction (lookback swing low/high). Short ladders ascend
        from lower to upper band; long ladders descend from upper to lower.
        """
        side = str(direction or "short").lower()
        min_step = min_step_pct / 100.0

        def snap(value: float) -> float:
            if price_tick and price_tick > 0:
                return round(round(value / price_tick) * price_tick, 10)
            return round(value, 8)

        if lower_band_pct > 0:
            lower_price = current_price * (1.0 - lower_band_pct / 100.0)
        else:
            lower_price = float(lookback_low or current_price)
        if upper_band_pct > 0:
            upper_price = current_price * (1.0 + upper_band_pct / 100.0)
        else:
            upper_price = float(lookback_high or current_price)

        if lower_price > current_price:
            lower_price = current_price
        if upper_price < current_price:
            upper_price = current_price

        if count <= 1:
            single = lower_price if side != "long" else upper_price
            return [snap(single)], lower_price, upper_price

        prices: list[float] = []
        for i in range(count):
            frac = i / max(count - 1, 1)
            raw = lower_price + (upper_price - lower_price) * frac
            prices.append(snap(raw))
        if side == "long":
            prices = list(reversed(prices))
        for i in range(1, len(prices)):
            prev = prices[i - 1]
            if abs(prices[i] - prev) < max(current_price * min_step, 1e-9):
                nudge = current_price * min_step
                if side == "long":
                    prices[i] = round(prev - nudge, 8)
                else:
                    prices[i] = round(prev + nudge, 8)
        seen: set[float] = set()
        out: list[float] = []
        for price in prices:
            if price not in seen:
                seen.add(price)
                out.append(price)
        return out, lower_price, upper_price

    def _pending_ladder_margin(self, slot_no: int) -> float:
        """Sum of margin reserved by unfilled rungs for a slot."""
        total = 0.0
        for rung in self.ladder_rungs.get(slot_no, []):
            if not rung.get("filled", False):
                total += float(rung.get("margin", 0.0) or 0.0)
        return total

    def _ladder_has_price(self, slot_no: int, price: float) -> bool:
        """True if any rung (filled or pending) already uses this price."""
        for rung in self.ladder_rungs.get(slot_no, []):
            if abs(float(rung.get("price", 0.0)) - price) < 1e-9:
                return True
        return False

    def _profitable_opposite_slots(self, direction: str,
                                   current_price: float) -> list[PhysicalSlot]:
        """Occupied opposite-direction slots currently in profit."""
        incoming = str(direction or "short").lower()
        out = []
        for source in self.slots.values():
            if (not source.occupied or source.size <= 0
                    or source.entry_price <= 0):
                continue
            source_side = str(getattr(source, "direction", "short")).lower()
            if source_side == incoming or source_side not in ("long", "short"):
                continue
            sign = 1.0 if source_side == "long" else -1.0
            if (current_price - source.entry_price) * sign > 0:
                out.append(source)
        return out

    def _select_opposite_transfer_source(
            self, direction: str, current_price: float,
            gap_pct: float) -> Optional[PhysicalSlot]:
        """Pick the most profitable opposite slot that clears the price gap."""
        incoming = str(direction or "short").lower()
        gap_pct = max(0.0, float(gap_pct or 0.0))
        eligible = []
        for source in self._profitable_opposite_slots(
                incoming, current_price):
            target_no = int(getattr(source, "transfer_target_slot_no", 0) or 0)
            if target_no:
                target = self.slots.get(target_no)
                if target is not None and target.occupied:
                    continue
            entry = float(source.entry_price)
            if gap_pct > 0:
                if incoming == "long":
                    limit = entry * (1.0 - gap_pct / 100.0)
                    if current_price > limit:
                        continue
                else:
                    limit = entry * (1.0 + gap_pct / 100.0)
                    if current_price < limit:
                        continue
            sign = 1.0 if str(source.direction).lower() == "long" else -1.0
            favorable_r = ((current_price - entry) * sign
                           / max(float(source.sl_dist or 0.0), 1e-9))
            eligible.append((favorable_r, -int(source.slot_no), source))
        if not eligible:
            return None
        eligible.sort(reverse=True, key=lambda item: (item[0], item[1]))
        return eligible[0][2]

    async def _place_ladder_entry(
        self, slot: Any, strat_key: str, direction: str, current_price: float,
        safe_sl_dist: float, target_notional: float, target_qty: float,
        allocated_margin: float, effective_lev: float, stage_num: int,
        sl_price: float, tp_price: float, tp2_price: float, tp1_r: float,
        tp2_r: float, be_r: float,
        lookback_low: float = 0.0, lookback_high: float = 0.0,
        governor_base_lev: float = 0.0,
        governor_ceiling_lev: float = 0.0) -> Optional[dict]:
        """Arm market-order ladder chunks across the configured entry range.

        The slot's structural margin allocation and vote-boosted effective
        leverage determine the planned quantity. Pair minimums, price range,
        step size, risk and margin ceilings still decide the final executable
        chunk count. Shorts use the configured below/above range directly;
        longs mirror it so the adverse-side range is preserved.
        """
        if not LADDER_ENTRY_ENABLED:
            return None

        # A fresh entry owns the slot's entire ladder. Discard any residue from
        # a prior close before sizing so stale pending margin cannot block entry.
        stale = await self._cancel_ladder_rungs(int(slot.slot_no))
        if stale:
            dash_logger.info(
                f"🧹 [{strat_key}] Cleared {stale} stale ladder rung(s) from "
                f"SLOT-{slot.slot_no:02d} before re-arming.")

        preferred_count = max(1, int(LADDER_ENTRY_COUNT))
        lower_band_pct = LADDER_ENTRY_LOWER_BAND_PCT
        upper_band_pct = LADDER_ENTRY_UPPER_BAND_PCT
        if str(direction or "").lower() == "long":
            lower_band_pct, upper_band_pct = upper_band_pct, lower_band_pct
        min_step_pct = LADDER_ENTRY_MIN_STEP_PCT
        fixed_margin_pct = LADDER_ENTRY_FIXED_MARGIN_PCT
        base_leverage = max(float(getattr(self, "base_leverage", 5.0) or 5.0), 1.0)
        constraints = self._ladder_market_constraints(current_price)
        min_qty = float(constraints["min_qty"])
        qty_step = float(constraints["qty_step"])
        price_tick = float(constraints["price_tick"])
        contract_size = float(constraints["contract_size"])
        min_rung_lots = int(constraints["min_rung_lots"])

        # Resolve the price-reaction band first, then validate whether the
        # user-preferred chunk count fits inside it at the pair's price step.
        _, lower_price, upper_price = self._ladder_rung_prices(
            current_price, direction, preferred_count, lower_band_pct,
            upper_band_pct, lookback_low, lookback_high, min_step_pct,
            price_tick=price_tick)
        band_width = max(0.0, float(upper_price) - float(lower_price))
        min_step_price = max(
            current_price * (min_step_pct / 100.0), price_tick, 1e-9)
        max_by_price = (
            max(1, int(math.floor(band_width / min_step_price + 1e-9)) + 1)
            if band_width > 0 else 1
        )

        def _size_candidate(quantity: float) -> Optional[dict]:
            candidate_qty = float(quantity)
            if candidate_qty + 1e-9 < min_qty:
                return None
            raw_candidate_lots = max(
                1, int(math.floor(candidate_qty / qty_step + 1e-9)))
            candidate_lots = raw_candidate_lots
            if allocated_margin > 0 and effective_lev > 0:
                unit_notional = max(
                    current_price * contract_size * qty_step, 1e-9)
                budget_lots = max(0, int(math.floor(
                    allocated_margin * float(effective_lev)
                    / unit_notional + 1e-9)))
                candidate_lots = min(candidate_lots, budget_lots)
            if candidate_lots < 1:
                return None
            candidate_max_by_budget = candidate_lots // max(1, min_rung_lots)
            if candidate_max_by_budget < 1:
                return None
            if fixed_margin_pct > 0:
                fixed_margin_usd = (
                    float(self.account_equity) * fixed_margin_pct / 100.0
                )
                fixed_notional = fixed_margin_usd * base_leverage
                fixed_raw_qty = fixed_notional / (current_price + 1e-9)
                requested_rung_lots = max(
                    min_rung_lots, int(round(fixed_raw_qty / qty_step)))
                candidate_count = min(
                    preferred_count, max_by_price,
                    max(1, candidate_lots // requested_rung_lots))
                remaining = candidate_lots
                slices = []
                for _ in range(candidate_count):
                    take = min(requested_rung_lots, remaining)
                    if take < min_rung_lots:
                        break
                    slices.append(take)
                    remaining -= take
                candidate_count = len(slices)
            else:
                candidate_count = min(
                    preferred_count, candidate_max_by_budget, max_by_price)
                if candidate_count <= 0:
                    return None
                base_lots, extra = divmod(candidate_lots, candidate_count)
                slices = [
                    base_lots + (1 if idx < extra else 0)
                    for idx in range(candidate_count)
                ]
            if candidate_count <= 0:
                return None
            return {
                "total_qty": candidate_qty,
                "total_lots": candidate_lots,
                "max_by_budget": candidate_max_by_budget,
                "active_count": candidate_count,
                "lot_slices": slices,
            }

        total_qty = float(target_qty)
        selected = _size_candidate(total_qty)

        if selected is None:
            if total_qty + 1e-9 < min_qty:
                dash_logger.info(
                    f"🛑 [{strat_key}] Ladder blocked by pair minimum: order "
                    f"{total_qty:g} contracts < exchange minimum {min_qty:g}.")
            else:
                dash_logger.info(
                    f"🛑 [{strat_key}] Ladder blocked by minimum notional: "
                    f"${constraints['min_notional']:.2f} per rung exceeds the "
                    f"${target_notional:.2f} planned order notional.")
            return None

        total_lots = int(selected["total_lots"])
        max_by_budget = int(selected["max_by_budget"])
        active_count = int(selected["active_count"])
        feasible_max_chunks = max(
            1, min(preferred_count, max_by_budget, max_by_price))
        lot_slices = list(selected["lot_slices"])

        if active_count <= 0:
            dash_logger.info(
                f"🛑 [{strat_key}] Ladder blocked: no acceptable chunk count "
                f"for {self.market} at ${current_price:.4f}.")
            return None
        if active_count < preferred_count:
            limits_hit = []
            if preferred_count > max_by_budget:
                limits_hit.append("budget/minimum order")
            if preferred_count > max_by_price:
                limits_hit.append("price-step/range")
            dash_logger.info(
                f"🪜 [{strat_key}] Minimum checker adjusted preferred "
                f"{preferred_count} -> {active_count} chunks for {self.market} "
                f"({', '.join(limits_hit) or 'capacity'}; range "
                f"${lower_price:.4f}-${upper_price:.4f}, min step "
                f"${min_step_price:.4f}).")

        rung_prices, lower_price, upper_price = self._ladder_rung_prices(
            current_price, direction, active_count, lower_band_pct,
            upper_band_pct, lookback_low, lookback_high, min_step_pct,
            price_tick=price_tick)
        if len(rung_prices) < active_count:
            active_count = len(rung_prices)
            if active_count <= 0:
                return None
            if fixed_margin_pct <= 0:
                base_lots, extra = divmod(total_lots, active_count)
                lot_slices = [
                    base_lots + (1 if idx < extra else 0)
                    for idx in range(active_count)
                ]
            else:
                lot_slices = lot_slices[:active_count]
        if not rung_prices:
            return None

        slot.ladder_lower_band = float(lower_price)
        slot.ladder_upper_band = float(upper_price)
        slot.ladder_anchor_price = float(current_price)
        slot.ladder_total_chunks = int(len(rung_prices))
        slot.ladder_max_chunks = max(
            int(len(rung_prices)), feasible_max_chunks)
        slot.ladder_chunk_index = 1

        placed_rungs: list[dict] = []
        for idx, (r_price, rung_lots) in enumerate(zip(rung_prices, lot_slices)):
            if self._ladder_has_price(slot.slot_no, r_price):
                continue
            rung_qty = round(rung_lots * qty_step, 10)
            rung_notional = round(rung_qty * r_price * contract_size, 2)
            rung_margin = round(rung_notional / base_leverage, 4)
            rung = {
                "idx": idx,
                "price": r_price,
                "size": rung_qty,
                "notional": rung_notional,
                "margin": rung_margin,
                "order_id": None,
                "mode": "market",
                "filled": False,
                "filled_at": 0.0,
                "filled_price": 0.0,
                "filled_size": 0.0,
                "placed_at": time.time(),
                "contract_size": contract_size,
            }
            self.ladder_rungs.setdefault(slot.slot_no, []).append(rung)
            placed_rungs.append(rung)

        if not placed_rungs:
            dash_logger.info(
                f"🛑 [{strat_key}] Market ladder: no rungs armed for "
                f"slot {slot.slot_no}.")
            return None

        placed_notional = round(
            sum(float(r.get("notional", 0.0) or 0.0) for r in placed_rungs),
            2,
        )
        applied_leverage = (
            placed_notional / allocated_margin
            if allocated_margin > 0 else float(effective_lev or 0.0))

        dash_logger.info(
            f"🪜 [{strat_key}] Market ladder armed SLOT-{slot.slot_no:02d}: "
            f"{len(placed_rungs)}/{preferred_count} preferred rungs, range "
            f"${lower_price:.4f}-${upper_price:.4f}, total size "
            f"{sum(r['size'] for r in placed_rungs):g} contracts, "
            f"margin ${sum(r['margin'] for r in placed_rungs):.2f}, "
            f"prices [{', '.join(f'${r['price']:.4f}' for r in placed_rungs)}]")
        return {
            "rungs": placed_rungs,
            "mode": "market",
            "requested_count": preferred_count,
            "effective_count": active_count,
            "max_chunks": int(slot.ladder_max_chunks),
            "min_qty": min_qty,
            "qty_step": qty_step,
            "price_tick": price_tick,
            "min_step_price": min_step_price,
            "target_notional": placed_notional,
            "allocated_margin": float(allocated_margin),
            "governor_base_leverage": float(governor_base_lev),
            "governor_ceiling_leverage": float(
                governor_ceiling_lev
                or getattr(slot, "entry_cap", 0.0)
                or getattr(slot, "max_lev", 0.0)
                or effective_lev),
            "effective_leverage": float(applied_leverage),
        }

    def _run_ladder_post_entry(
        self, slot: Any, strat_key: str, direction: str, current_price: float,
        safe_sl_dist: float, sl_price: float, tp_price: float,
        tp2_price: float, stage_num: int, tp1_r: float, tp2_r: float,
        be_r: float, now: float, effective_lev: float = 0.0,
        allocated_margin: float = 0.0, governor_base_lev: float = 0.0,
        governor_ceiling_lev: float = 0.0) -> None:
        """Initialize slot state for an armed ladder entry.

        The slot is occupied immediately (budget reserved); entry_price/size
        are updated as individual market rungs fill.
        """
        slot.occupied = True
        slot.direction = "long" if direction == "long" else "short"
        self._entry_counts[strat_key] = self._entry_counts.get(strat_key, 0) + 1
        slot.active_strat_key = strat_key
        strat = self.strategy_pool.get(strat_key)
        if strat is not None:
            strat.current_slot_no = slot.slot_no
        slot.sl_price = sl_price
        slot.sl_dist = safe_sl_dist
        slot.tp1_r = tp1_r
        slot.tp2_r = tp2_r
        slot.be_r = be_r
        slot.tp1_price = tp_price
        slot.tp2_price = tp2_price
        if float(getattr(slot, "ladder_anchor_price", 0.0) or 0.0) <= 0:
            slot.ladder_anchor_price = float(current_price or 0.0)
        slot.size = 0.0
        slot.entry_price = 0.0
        slot.entry_time = now
        slot.tp1_hit = False
        slot.tp1_locked = False
        slot.last_recheck_time = now
        slot.last_flip_guard_time = now
        slot.be_active = False
        slot.scale_stage = stage_num
        slot.entry_lev = 0.0
        ceiling = float(
            governor_ceiling_lev
            or getattr(slot, "entry_cap", 0.0)
            or getattr(slot, "max_lev", 0.0) or 0.0)
        base = float(governor_base_lev or min(ceiling, effective_lev) or 0.0)
        slot.entry_cap = ceiling
        slot.allocated_margin = round(max(0.0, float(allocated_margin or 0.0)), 4)
        slot.governor_base_leverage = round(max(0.0, base), 4)
        slot.vote_leverage_at_entry = round(max(0.0, float(effective_lev)), 4)
        slot.vote_leverage_peak = round(max(0.0, float(effective_lev)), 4)
        slot.vote_governor_leverage = round(max(0.0, base), 4)
        slot.vote_base_notional = 0.0
        slot.vote_budget_at_entry = 0.0
        slot.vote_budget_peak = 0.0
        slot.last_vote_resize_at = 0.0
        self.save_statistics()

    def _resolve_ladder_fill(self, slot_no: int, fill_price: float,
                             fill_size: float, order_id: str) -> Optional[dict]:
        """Mark a ladder rung as filled and update the slot's aggregated state.

        Returns a dict with the updated slot fields, or None if the order_id
        is not a known ladder rung.
        """
        rung_info = self.ladder_order_map.pop(order_id, None)
        if rung_info is None:
            return None
        r_slot_no, r_price = rung_info
        r_slot = self.slots.get(r_slot_no)
        if r_slot is None:
            return None

        for rung in self.ladder_rungs.get(r_slot_no, []):
            if abs(float(rung.get("price", 0.0)) - r_price) < 1e-9 and not rung.get("filled", False):
                rung["filled"] = True
                rung["filled_at"] = time.time()
                rung["filled_price"] = fill_price
                rung["filled_size"] = fill_size
                break

        # Recompute aggregated entry price / size from filled rungs.
        filled_rungs = [r for r in self.ladder_rungs.get(r_slot_no, [])
                        if r.get("filled", False)]
        total_size = sum(float(r.get("filled_size", r.get("size", 0.0))) for r in filled_rungs)
        if total_size > 0:
            weighted_entry = sum(
                float(r.get("filled_price", r.get("price", 0.0))) * float(r.get("filled_size", r.get("size", 0.0)))
                for r in filled_rungs) / total_size
        else:
            weighted_entry = fill_price

        r_slot.entry_price = round(weighted_entry, 8)
        r_slot.size = round(total_size, 8)
        total_margin = sum(float(r.get("margin", 0.0)) for r in filled_rungs)
        filled_notional = sum(
            float(r.get("filled_size", r.get("size", 0.0)))
            * float(r.get("filled_price", r.get("price", 0.0)))
            * float(r.get("contract_size", 1.0) or 1.0)
            for r in filled_rungs)
        allocated_margin = float(
            getattr(r_slot, "allocated_margin", 0.0) or 0.0)
        leverage_basis = allocated_margin if allocated_margin > 0 else max(
            total_margin, 1e-9)
        r_slot.entry_lev = round(filled_notional / leverage_basis, 4)
        cap = float(getattr(r_slot, "entry_cap", 0.0) or 0.0)
        applied_lev = r_slot.entry_lev
        if cap > 0:
            applied_lev = min(cap, applied_lev)
        r_slot.vote_leverage_peak = max(
            float(getattr(r_slot, "vote_leverage_peak", 0.0) or 0.0),
            applied_lev,
        )
        r_slot.entry_time = time.time()
        # Advance the chunk index: next chunk to fire (1-based) = filled + 1.
        filled_count = len(filled_rungs)
        total_chunks = int(getattr(r_slot, "ladder_total_chunks", 0) or 0)
        if total_chunks > 0:
            r_slot.ladder_chunk_index = (filled_count + 1) if filled_count < total_chunks else total_chunks
        if int(getattr(r_slot, "transfer_source_slot_no", 0) or 0) > 0:
            r_slot.transfer_pending_qty = round(
                float(getattr(r_slot, "transfer_pending_qty", 0.0) or 0.0)
                + float(fill_size or 0.0), 8)

        # If all rungs filled, arm the protective stop.
        all_filled = all(r.get("filled", False) for r in self.ladder_rungs.get(r_slot_no, []))
        if all_filled:
            # Clear pending order map entries for this slot.
            for oid in list(self.ladder_order_map):
                if self.ladder_order_map[oid][0] == r_slot_no:
                    del self.ladder_order_map[oid]
        self.save_statistics()

        return {
            "slot_no": r_slot_no,
            "entry_price": r_slot.entry_price,
            "size": r_slot.size,
            "all_filled": all_filled,
            "filled_rungs": len(filled_rungs),
            "total_rungs": len(self.ladder_rungs.get(r_slot_no, [])),
        }

    async def _cancel_ladder_rungs(self, slot_no: int) -> int:
        """Cancel all unfilled ladder rungs for a slot on both local state
        and the exchange. Returns count cancelled."""
        cancelled = 0
        for rung in list(self.ladder_rungs.get(slot_no, [])):
            if rung.get("filled", False):
                continue
            oid = rung.get("order_id")
            if oid and oid in self.ladder_order_map:
                del self.ladder_order_map[oid]
            # Actually cancel the order on the exchange so residue limit
            # orders don't sit open forever after the slot closes.
            if oid:
                try:
                    if not self.dry_run:
                        await self.exchange.cancel_order(oid, self.market)
                    dash_logger.info(
                        f"🪜 [LADDER CANCEL] SLOT-{slot_no:02d}: cancelled "
                        f"rung {rung.get('idx')} at ${rung.get('price'):.4f} "
                        f"(order {oid}).")
                except Exception as e:
                    dash_logger.info(
                        f"🛑 [LADDER CANCEL] SLOT-{slot_no:02d}: failed to "
                        f"cancel rung {rung.get('idx')} (order {oid}): {e}")
            cancelled += 1
        self.ladder_rungs.pop(slot_no, None)
        for oid, info in list(self.ladder_order_map.items()):
            if info and int(info[0]) == int(slot_no):
                self.ladder_order_map.pop(oid, None)
        return cancelled

    async def _reconcile_ladder_fills(self, tick_price: float) -> None:
        """Check exchange for filled ladder limit orders and update slot state.

        Called each tick from manage_slot_exits. For each slot with pending
        ladder rungs, fetches open orders and matches fills against known
        rung order_ids. When a rung fills, updates aggregated entry price /
        size; when all rungs fill, arms the protective stop.
        """
        if not self.ladder_rungs:
            return
        has_pending_limit = any(
            not rung.get("filled", False) and rung.get("order_id")
            for rungs in self.ladder_rungs.values()
            for rung in rungs
        )
        if not has_pending_limit:
            return
        # Build set of live exchange order IDs for this market.
        live_ids: set[str] = set()
        try:
            if not self.dry_run:
                open_orders = await self.exchange.fetch_open_orders(self.market)
                live_ids = {str(o.get("id")) for o in open_orders if o.get("id")}
        except Exception:
            return

        for slot_no in list(self.ladder_rungs.keys()):
            rungs = self.ladder_rungs.get(slot_no, [])
            if not rungs:
                continue
            slot = self.slots.get(slot_no)
            if slot is None:
                continue
            for rung in list(rungs):
                if rung.get("filled", False):
                    continue
                oid = rung.get("order_id")
                if not oid:
                    continue
                if oid not in live_ids:
                    # Order is no longer open: assume filled (or cancelled).
                    # In dry-run, simulate fills when price crosses the rung.
                    if self.dry_run:
                        r_price = float(rung.get("price", 0.0))
                        side = str(getattr(slot, "direction", "short")).lower()
                        hit = False
                        if side == "short" and tick_price <= r_price:
                            hit = True
                        elif side == "long" and tick_price >= r_price:
                            hit = True
                        if not hit:
                            continue
                    fill_price = float(rung.get("price", 0.0))
                    fill_size = float(rung.get("size", 0.0))
                    result = self._resolve_ladder_fill(slot_no, fill_price, fill_size, oid)
                    if result:
                        # Re-arm the protective stop on every fill so it tracks
                        # the changing weighted average entry price. If all
                        # rungs are now filled, clear any pending order map
                        # entries for this slot.
                        if result["all_filled"]:
                            for oid2 in list(self.ladder_order_map):
                                if self.ladder_order_map[oid2][0] == slot_no:
                                    del self.ladder_order_map[oid2]
                        try:
                            await self.arm_slot_exchange_stop(slot)
                        except Exception as exc:
                            dash_logger.info(
                                f"🛑 [LADDER SLOT-{slot_no}] Stop arm failed after "
                                f"fill ({result['filled_rungs']}/{result['total_rungs']}): {exc}")

    async def _monitor_market_ladder(self, tick_price: float) -> None:
        """Fire MARKET orders for pending ladder rungs as price reaches each level.

        No limit orders sit on the exchange. Each rung is a chunk whose size /
        margin was vote-adjusted at signal time. As price crosses a rung level,
        the bot places a market order for that chunk, aggregates the entry
        price/size, and re-arms the protective stop so it tracks the moving
        average entry.
        """
        if not self.ladder_rungs:
            return
        for slot_no in list(self.ladder_rungs.keys()):
            rungs = self.ladder_rungs.get(slot_no, [])
            if not rungs:
                continue
            slot = self.slots.get(slot_no)
            if slot is None or not slot.occupied:
                continue
            pending = [r for r in rungs if not r.get("filled") and not r.get("order_id")]
            if not pending:
                continue
            # Only the next unfilled rung is eligible, in band order.
            rung = pending[0]
            if time.time() - float(rung.get("last_attempt_at", 0.0) or 0.0) < 5.0:
                continue
            r_price = float(rung.get("price", 0.0))
            side = str(getattr(slot, "direction", "short")).lower()
            # Do not add to a position whose stop is already breached.
            sl_price = float(getattr(slot, "sl_price", 0.0) or 0.0)
            if sl_price > 0 and ((side == "long" and tick_price <= sl_price)
                                 or (side != "long" and tick_price >= sl_price)):
                continue
            hit = (side == "short" and tick_price >= r_price) or                   (side == "long" and tick_price <= r_price)
            if not hit:
                continue
            await self._execute_market_ladder_rung(slot, rung, tick_price)

    async def _execute_market_ladder_rung(self, slot: Any, rung: dict,
                                          tick_price: float) -> None:
        """Place one MARKET ladder chunk and aggregate it into slot state."""
        slot_no = int(slot.slot_no)
        rung_qty = float(rung.get("size", 0.0))
        if rung_qty <= 0 or not slot.occupied:
            return
        rung["last_attempt_at"] = time.time()
        order_side = ("buy"
                      if str(getattr(slot, "direction", "short")).lower() == "long"
                      else "sell")
        order_id = ""
        fill_price = float(tick_price)
        filled_qty = rung_qty
        try:
            if not self.dry_run:
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5, require_flat=False)
                self.trade_setup_ready = True
                order = await self.exchange.create_order(
                    self.market, "market", order_side, rung_qty,
                    params={"reduceOnly": False,
                            "_copier_trade_id": f"slot:{slot_no}:market-ladder"})
                if order_rejected(order):
                    raise RuntimeError(
                        f"exchange rejected order status="
                        f"{str((order or {}).get('status') or '')!r}")
                order_id = str((order or {}).get("id") or "")
                if not order_id:
                    raise RuntimeError("exchange returned no order id")
                got = (order or {}).get("filled")
                if got is not None:
                    got_qty = float(got)
                    if math.isfinite(got_qty) and got_qty > 0:
                        filled_qty = got_qty
                avg = ((order or {}).get("average")
                       or (order or {}).get("price")
                       or (order or {}).get("fill_price"))
                if not avg:
                    try:
                        fetched = await self.exchange.fetch_order(
                            order_id, self.market)
                        avg = ((fetched or {}).get("average")
                               or (fetched or {}).get("price")
                               or (fetched or {}).get("fill_price"))
                    except Exception:
                        avg = None
                if avg:
                    fill_price = float(avg)
            else:
                order_id = f"paper-market-ladder-{slot_no}-{int(time.time()*1000)}"
        except Exception as exc:
            dash_logger.info(
                f"🛑 [MARKET LADDER SLOT-{slot_no}] rung order failed: {exc}")
            return

        fill_price = float(fill_price)
        filled_qty = float(filled_qty)
        rung["filled"] = True
        rung["filled_at"] = time.time()
        rung["filled_price"] = fill_price
        rung["filled_size"] = filled_qty
        rung["margin"] = round(
            filled_qty * fill_price / max(float(self.base_leverage or 5.0), 1.0),
            4)
        if order_id:
            rung["order_id"] = order_id

        filled_rungs = [r for r in self.ladder_rungs.get(slot_no, [])
                        if r.get("filled")]
        total_size = sum(float(r.get("filled_size", r.get("size", 0.0)))
                         for r in filled_rungs)
        if total_size > 0:
            weighted_entry = sum(
                float(r.get("filled_price", r.get("price", 0.0)))
                * float(r.get("filled_size", r.get("size", 0.0)))
                for r in filled_rungs) / total_size
        else:
            weighted_entry = fill_price
        slot.entry_price = round(weighted_entry, 8)
        slot.size = round(total_size, 8)
        total_margin = sum(float(r.get("margin", 0.0)) for r in filled_rungs)
        filled_notional = sum(
            float(r.get("filled_size", r.get("size", 0.0)))
            * float(r.get("filled_price", r.get("price", 0.0)))
            * float(r.get("contract_size", 1.0) or 1.0)
            for r in filled_rungs)
        allocated_margin = float(
            getattr(slot, "allocated_margin", 0.0) or 0.0)
        leverage_basis = allocated_margin if allocated_margin > 0 else max(
            total_margin, 1e-9)
        slot.entry_lev = round(filled_notional / leverage_basis, 4)
        cap = float(getattr(slot, "entry_cap", 0.0) or 0.0)
        applied_lev = slot.entry_lev
        if cap > 0:
            applied_lev = min(cap, applied_lev)
        slot.vote_leverage_peak = max(
            float(getattr(slot, "vote_leverage_peak", 0.0) or 0.0),
            applied_lev,
        )
        slot.entry_time = time.time()
        filled_count = len(filled_rungs)
        total_chunks = int(getattr(slot, "ladder_total_chunks", 0) or 0)
        if total_chunks > 0:
            slot.ladder_chunk_index = (
                (filled_count + 1) if filled_count < total_chunks else total_chunks)
        if int(getattr(slot, "transfer_source_slot_no", 0) or 0) > 0:
            slot.transfer_pending_qty = round(
                float(getattr(slot, "transfer_pending_qty", 0.0) or 0.0)
                + filled_qty, 8)

        all_filled = all(r.get("filled")
                         for r in self.ladder_rungs.get(slot_no, []))
        dash_logger.info(
            f"🪜 [MARKET LADDER SLOT-{slot_no}] rung {rung.get('idx')+1} "
            f"filled @${fill_price:.2f} size {filled_qty:.1f} -> entry "
            f"${slot.entry_price:.2f} size {slot.size:.1f} "
            f"({'ALL FILLED' if all_filled else ''})")
        self.record_notional_peak(fill_price)
        try:
            await self.arm_slot_exchange_stop(slot)
        except Exception as exc:
            dash_logger.info(
                f"🛑 [MARKET LADDER SLOT-{slot_no}] stop arm failed: {exc}")
        await self._reconcile_transfer_closes(fill_price)
        self.save_statistics()

    async def _reconcile_all_market_orders(self) -> None:
        """Periodically reconcile ALL open orders on the exchange against all
        tracked order IDs (ladder rungs + slot stops + master/long stops).

        Any order on the exchange that is not tracked by the bot is cancelled
        so residue limit orders never accumulate. Also reconciles positions:
        any position on Gate.io with no tracked slot is closed.
        """
        if self.dry_run:
            return
        now = time.time()
        if not getattr(self, "_last_full_market_reconcile", 0.0) or                 (now - self._last_full_market_reconcile) < 30.0:
            return
        self._last_full_market_reconcile = now

        # Build the complete set of tracked order IDs.
        tracked = set(self._tracked_conditional_order_ids())
        for oid in self.ladder_order_map:
            if oid:
                tracked.add(str(oid))
        tracked.discard("")
        tracked.discard("None")

        cancelled = 0

        # --- Regular open orders (ladder rungs, etc.) ---
        try:
            open_orders = await self.exchange.fetch_open_orders(self.market)
            for o in open_orders or []:
                oid = str(o.get("id") or "")
                if not oid or oid in tracked:
                    continue
                try:
                    await self.exchange.cancel_order(oid, self.market)
                    cancelled += 1
                    dash_logger.info(
                        f"🧹 [MARKET ORDER CANCEL] Untracked regular order "
                        f"{oid} side={o.get('side')} price={o.get('price')} "
                        f"amount={o.get('amount')}.")
                except Exception as e:
                    dash_logger.info(
                        f"🛑 [MARKET ORDER CANCEL] Failed to cancel {oid}: {e}")
        except Exception as e:
            logger.warning(f"Full market order reconcile (regular): {e}")

        # --- Price / conditional orders (stops) ---
        try:
            price_orders = await self.list_price_orders()
            for o in price_orders or []:
                oid = str(o.get("id") or "")
                if not oid or oid in tracked:
                    continue
                try:
                    await self._rearm_or_cancel_untracked_price_order(oid)
                    cancelled += 1
                    dash_logger.info(
                        f"🧹 [MARKET ORDER CANCEL] Untracked price order "
                        f"{oid} reconciled (re-armed if owned by a slot, else cancelled).")
                except Exception as e:
                    dash_logger.info(
                        f"🛑 [MARKET ORDER CANCEL] Failed to reconcile price order {oid}: {e}")
        except Exception as e:
            logger.warning(f"Full market order reconcile (price): {e}")

        if cancelled:
            dash_logger.info(f"🧹 [FULL MARKET RECONCILE] Cancelled {cancelled} untracked order(s).")

        # --- Position reconciliation: close any exchange position with no slot ---
        try:
            positions = await self.exchange.fetch_positions([self.market])
            tracked_slot_sides = {
                s.slot_no: str(getattr(s, "direction", "short")).lower()
                for s in self.slots.values()
                if s.occupied and s.size > 0.1 and not self.is_long_slot(s)
            }
            for p in positions or []:
                contracts = float(p.get("contracts") or 0)
                if contracts <= 0.1:
                    continue
                side = str(p.get("side", "short")).lower()
                # Check if any tracked slot owns this position
                owned = any(
                    s == side for s in tracked_slot_sides.values()
                )
                if not owned:
                    dash_logger.info(
                        f"🧹 [POSITION CANCEL] Untracked {side} position "
                        f"{contracts} contracts at {p.get('entryPrice')} - closing.")
                    try:
                        close_side = "buy" if side == "short" else "sell"
                        await self.exchange.create_order(
                            self.market, "market", close_side, contracts,
                            params={"reduceOnly": True})
                    except Exception as e:
                        dash_logger.info(
                            f"🛑 [POSITION CANCEL] Failed to close untracked "
                            f"{side} position: {e}")
        except Exception as e:
            logger.warning(f"Full market position reconcile: {e}")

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
        """Executes manual trade close actions (slots 1-7, long slot, or full broker flatten)."""
        action = action_data.get("action")
        force = bool(action_data.get("force", False))

        if action in ("dashboard_snapshot", "snapshot", "status_snapshot"):
            # Never call the exchange on the dashboard path. A slow Gate.io
            # response here would stall the reply past the board's socket
            # timeout and surface as an intermittent "engine link lost".
            # The main loop already refreshes the conditional-order count on
            # its own cadence, so the cached value is safe to serve.
            return {"status": "ok", "snapshot": self.dashboard_snapshot()}

        if action == "market_options":
            markets = []
            for symbol, row in (getattr(self.exchange, "markets", {}) or {}).items():
                if (row.get("active", True) and row.get("swap")
                        and str(row.get("settle", "")).lower() == str(self.settle).lower()):
                    markets.append(str(symbol))
            return {"status": "ok", "market": str(self.market),
                    "markets": sorted(set(markets))}

        if action == "market_set":
            setter = getattr(self, "set_market", None)
            if setter is None:
                return {"status": "error", "message": "market selection is unavailable"}
            return await setter(str(action_data.get("market") or ""))

        if action == "copier_shadow_test_mode":
            setter = getattr(self, "set_copier_shadow_test_mode", None)
            if setter is None:
                return {"status": "error",
                        "message": "shadow signal test mode is unavailable"}
            return await setter(bool(action_data.get("enabled", False)))

        if action in ("conditional_orders", "conditional_order_status"):
            if not self.dry_run:
                try:
                    await self.sync_conditional_order_ledger()
                except Exception as e:
                    logger.warning(f"Conditional order status sync: {e}")
            rows = sorted(self.conditional_order_ledger.values(),
                          key=lambda row: (str(row.get("status", "")),
                                           str(row.get("id", ""))))
            return {"status": "ok", "active": [row for row in rows
                    if row.get("status") in ("open", "active")],
                    "history": rows[-100:]}

        if action == "cancel_conditional_order":
            order_id = str(action_data.get("order_id") or "").strip()
            if not order_id:
                return {"status": "error", "message": "order_id required"}
            if not force:
                return {"status": "confirmation_required",
                        "message": "set force=true to cancel this conditional order"}
            ok = await self.cancel_price_order(order_id)
            row = self.conditional_order_ledger.setdefault(order_id, {"id": order_id})
            row["status"] = "cancelled" if ok else "cancel_failed"
            row["last_checked"] = time.time()
            self.save_statistics()
            return {"status": "ok" if ok else "error", "order_id": order_id,
                    "message": "conditional order cancelled" if ok else "cancel failed"}

        if action == "set_mode":
            override = action_data.get("allow_existing_exposure", False)
            allow_existing_exposure = (
                override is True or str(override).strip().lower()
                in ("1", "true", "yes", "on"))
            return await self.set_run_mode(
                str(action_data.get("mode", "")).strip().lower(),
                str(action_data.get("api_key", "")).strip(),
                str(action_data.get("api_secret", "")).strip(),
                allow_existing_exposure=allow_existing_exposure)

        if action == "close_long":
            if not self.long_bull_active:
                return {"status": "noop", "message": "Long slot is already STANDBY LIQUID"}
            now = time.time()
            if not force:
                if self.last_confirm_action != action or (now - self.last_confirm_time) > CONFIRM_WINDOW_SECS:
                    self.last_confirm_action = action
                    self.last_confirm_time = now
                    dash_logger.info(f"⚠️  [CONFIRMATION REQUIRED] Press [L] again within {CONFIRM_WINDOW_SECS:.0f}s to close the long slot!")
                    return {"status": "pending_confirmation",
                            "message": f"Press [L] again within {CONFIRM_WINDOW_SECS:.0f}s to confirm"}
            self.last_confirm_action = None
            self.last_confirm_time = 0.0
            self._close_long_bull(self.current_price, "SHORTCUT_CLOSE_LONG_SLOT")
            return {"status": "ok", "message": "Long slot closed successfully"}

        # Destructive actions require confirmation within 3.0s.
        # close_broker requires three presses to prevent accidental flattening.
        if action in ("close_broker", "clear_stats", "reset_stats", "clear"):
            now = time.time()
            if not force:
                if action == "close_broker":
                    if self.last_confirm_action == action and (now - self.last_confirm_time) <= CONFIRM_WINDOW_SECS:
                        self.broker_confirm_count += 1
                    else:
                        self.broker_confirm_count = 1
                    self.last_confirm_action = action
                    self.last_confirm_time = now
                    if self.broker_confirm_count < 3:
                        remaining = 3 - self.broker_confirm_count
                        key_hint = "[B] / [X]"
                        dash_logger.info(
                            f"⚠️  [CONFIRMATION REQUIRED] Press {key_hint} {remaining} more time(s) "
                            f"within {CONFIRM_WINDOW_SECS:.0f}s to close all broker positions!")
                        return {"status": "pending_confirmation",
                                "message": f"Press {key_hint} {remaining} more time(s) to confirm broker close"}
                    # Third press reached: fall through to execute
                else:
                    if self.last_confirm_action != action or (now - self.last_confirm_time) > CONFIRM_WINDOW_SECS:
                        self.last_confirm_action = action
                        self.last_confirm_time = now
                        action_desc = "RESET ALL BOT STATISTICS"
                        key_hint = "[R]"
                        dash_logger.info(f"⚠️  [CONFIRMATION REQUIRED] Press {key_hint} again within {CONFIRM_WINDOW_SECS:.0f}s to confirm {action_desc}!")
                        return {"status": "pending_confirmation", "message": f"Press {key_hint} again within {CONFIRM_WINDOW_SECS:.0f}s to confirm"}
            self.last_confirm_action = None
            self.last_confirm_time = 0.0
            self.broker_confirm_count = 0

        if action == "close_slot":
            slot_no = action_data.get("slot")
            if slot_no not in self.slots:
                return {"status": "error", "message": f"Slot {slot_no} does not exist (valid 1-{len(self.slots)})"}
            slot = self.slots[slot_no]
            if self.is_long_slot(slot):
                if not self.long_bull_active:
                    return {"status": "noop", "message": "Long slot is already STANDBY LIQUID"}
                self._close_long_bull(self.current_price, "SHORTCUT_CLOSE_LONG_SLOT")
                return {"status": "ok", "message": "Long slot closed successfully"}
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

        elif action in ("strategy_list", "list_strategies"):
            rows = []
            for key, strat in self.strategy_pool.items():
                rows.append({
                    "key": key,
                    "name": strat.name,
                    "enabled": bool(strat.enabled),
                    "in_position": bool(strat.in_position),
                    "tier": int(strat.tier),
                    "tp1_r": float(strat.tp1_r),
                    "tp2_r": float(strat.tp2_r),
                    "win_rate": float(strat.win_rate),
                    "max_dd": float(strat.max_dd),
                })
            rows.sort(key=lambda r: (not r["enabled"], r["key"]))
            return {"status": "ok", "strategies": rows}

        elif action in ("strategy_enable", "enable_strategy", "strategy_disable", "disable_strategy"):
            key = str(action_data.get("strategy", "")).strip().upper()
            strat = self.strategy_pool.get(key)
            if strat is None:
                return {"status": "error", "message": f"Unknown strategy {key!r}"}
            enable = action in ("strategy_enable", "enable_strategy")
            if key == "PRICE_REACTION" and not enable:
                return {"status": "error",
                        "message": "PRICE_REACTION is always active and "
                                   "cannot be disabled"}
            if enable and not strat.enabled:
                from live import strategy_pool as catalog
                enabled_count = sum(1 for row in self.strategy_pool.values()
                                    if getattr(row, "enabled", False))
                error = catalog.limit_error(enabled_count, 1)
                if error:
                    return {"status": "error", "message": error}
            if not enable and strat.in_position:
                return {"status": "error",
                        "message": f"{key} has an open position; close the slot before disabling it"}
            strat.enabled = enable
            if enable:
                strat.reduced = False
            self.save_statistics()
            state = "ENABLED" if enable else "DISABLED"
            dash_logger.info(f"⚙️  [LIVE STRATEGY] {key} -> {state}")
            return {"status": "ok", "message": f"{key} is now {state}",
                    "strategy": key, "enabled": enable}

        return {"status": "error", "message": f"Unknown action {action}"}

    def _has_open_exposure(self) -> bool:
        return bool(self.long_bull_active or any(
            slot.occupied for slot in self.slots.values()))

    def _persist_run_mode(self, live: bool, api_key: str = "",
                          api_secret: str = "") -> None:
        """Persist the mode for the next supervised restart without losing keys.

        The updater preserves ``.env``. Only credentials explicitly supplied by
        the operator are written, and the file is always mode 0600.
        """
        path = Path(__file__).resolve().parent.parent / ".env"
        values: Dict[str, str] = {}
        if path.is_file():
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#") or "=" not in stripped:
                        continue
                    key, value = stripped.split("=", 1)
                    values[key.strip()] = value.strip()
            except OSError:
                pass
        values["DRY_RUN"] = "false" if live else "true"
        values["AUTO_LIVE"] = "true" if live else "false"
        values["MARKET"] = str(self.market)
        if api_key:
            values["GATE_API_KEY"] = api_key
        if api_secret:
            values["GATE_API_SECRET"] = api_secret
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            text = "\n".join(f"{key}={value}" for key, value in values.items())
            path.write_text(text + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
        except OSError as exc:
            logger.warning(f"Could not persist run mode: {exc}")

    async def _validate_live_credentials(self, api_key: str,
                                         api_secret: str) -> tuple[bool, str]:
        if not api_key or not api_secret:
            return False, "LIVE requires Gate API key and secret"

        def check() -> tuple[bool, str]:
            client = None
            try:
                client = ccxt.gate({
                    "apiKey": api_key, "secret": api_secret,
                    "enableRateLimit": True,
                    "options": {"defaultType": "swap"},
                })
                client.fetch_balance({"settle": self.settle})
                return True, "credentials verified"
            except Exception as exc:
                return False, f"Gate credential check failed: {exc}"
            finally:
                try:
                    if client is not None:
                        client.close()
                except Exception:
                    pass

        return await asyncio.to_thread(check)

    async def set_run_mode(self, mode: str, api_key: str = "",
                           api_secret: str = "", *,
                           allow_existing_exposure: bool = False) -> dict:
        """Switch DRY/LIVE, flattening paper positions before going live.

        A DRY->LIVE switch cannot leak simulated slots into production, so any
        dry-run exposure is closed automatically. LIVE->DRY still refuses to
        switch while real positions are open; those must be closed explicitly.
        ``allow_existing_exposure`` is an explicit operator override for an
        external Gate position/order; the bot never adopts or manages it.
        """
        if mode in ("dry", "dry_run", "paper", "paper_trading"):
            target_live = False
        elif mode in ("live", "production", "real"):
            target_live = True
        else:
            return {"status": "error", "message": "mode must be live or dry"}
        if target_live == (not self.dry_run):
            return {"status": "noop",
                    "message": f"Already in {'LIVE' if target_live else 'DRY RUN'} mode"}
        was_dry_run = bool(self.dry_run)
        if self._has_open_exposure() and not (was_dry_run and target_live):
            return {"status": "error",
                    "message": "Close every slot and the long position before switching mode"}

        if was_dry_run and target_live and self._has_open_exposure():
            await self.close_all_broker_positions(reason="DRY_TO_LIVE_FLATTEN")
            if self._has_open_exposure():
                return {"status": "error",
                        "message": "Could not close every dry-run position before switching to LIVE"}
            dash_logger.info(
                "🟢 [MODE] Closed dry-run positions before switching to LIVE")

        if was_dry_run and target_live and allow_existing_exposure:
            dash_logger.info(
                "⚠️ [MODE] Existing Gate exposure override enabled; "
                "untracked positions and orders will not be adopted or managed by the bot.")

        if target_live:
            key = api_key or os.getenv("GATE_API_KEY", "") or getattr(
                self.exchange, "apiKey", "") or ""
            secret = api_secret or os.getenv("GATE_API_SECRET", "") or getattr(
                self.exchange, "secret", "") or ""
            if not key or not secret:
                return {
                    "status": "needs_credentials",
                    "message": "LIVE requires a Gate API key and secret",
                    "fields": ["api_key", "api_secret"],
                }
            ok, detail = await self._validate_live_credentials(key, secret)
            if not ok:
                return {"status": "error", "message": detail}
            try:
                self.exchange.apiKey = key
                self.exchange.secret = secret
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, self.market, 5,
                    require_flat=not bool(allow_existing_exposure))
                self.trade_setup_ready = True
                self.dry_run = False
                await self.update_account_balance()
            except Exception as exc:
                self.dry_run = True
                self.trade_setup_ready = False
                message = f"LIVE switch failed: {exc}"
                detail = str(exc).lower()
                if ("untracked open position" in detail
                        or "untracked open orders" in detail):
                    message += (
                        ". To proceed with existing Gate exposure, enable the "
                        "LIVE override checkbox and retry; that exposure will remain unmanaged.")
                return {"status": "error",
                        "message": message}
            os.environ["DRY_RUN"] = "false"
            os.environ["GATE_API_KEY"] = key
            os.environ["GATE_API_SECRET"] = secret
            self._persist_run_mode(True, key, secret)
            dash_logger.info("🔴 [MODE] Dashboard switched to LIVE production")
            message = "LIVE mode enabled; credentials verified"
            if allow_existing_exposure:
                message += (
                    "; existing Gate exposure left untouched and is not managed by the bot")
            return {"status": "ok", "message": message}

        try:
            await self.cleanup_all_exchange_triggers()
        except Exception as exc:
            logger.warning(f"Could not clear exchange triggers before DRY: {exc}")
        self.dry_run = True
        os.environ["DRY_RUN"] = "true"
        self._persist_run_mode(False)
        dash_logger.info("🟢 [MODE] Dashboard switched to DRY RUN")
        return {"status": "ok", "message": "DRY RUN mode enabled; no orders will be sent"}

    def fetch_fear_greed(self) -> Dict[str, Any]:
        """Best-effort Fear & Greed Index from the Alternative.me API.

        Never blocks the dashboard: any failure returns a neutral "unknown"
        reading so the UI keeps working.
        """
        try:
            req = urllib.request.Request(
                "https://api.alternative.me/fng/?limit=1",
                headers={"User-Agent": "v14-fear-greed"},
            )
            with urllib.request.urlopen(req, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8"))
            data = (payload or {}).get("data", [])
            if not data:
                return {"value": None, "value_classification": "unknown"}
            point = data[0]
            return {
                "value": int(point.get("value", 0) or 0),
                "value_classification": str(point.get("value_classification", "unknown")),
                "timestamp": point.get("timestamp", ""),
            }
        except Exception:
            return {"value": None, "value_classification": "unknown"}

    FNG_CACHE_SECS = 120.0

    def cached_fear_greed(self) -> Dict[str, Any]:
        """Return Fear & Greed from a short-lived cache, refreshing at most
        every FNG_CACHE_SECS. The dashboard snapshot must never block on this
        HTTP call; a stale-but-recent reading is fine for a display refresh.
        """
        now = time.time()
        last = float(getattr(self, "_fng_cache_at", 0.0) or 0.0)
        cached = getattr(self, "_fng_cache_value", None)
        if cached is not None and (now - last) < self.FNG_CACHE_SECS:
            return cached
        value = self.fetch_fear_greed()
        self._fng_cache_value = value
        self._fng_cache_at = now
        return value

    def fetch_liquidation_flow(self) -> Dict[str, Any]:
        """Best-effort 6h long/short liquidation split for this market.

        Uses XOOMAR's keyless hourly history (OKX, Gate.io, HTX) and sums the
        last 6 completed hours. That is the same window used by the tested
        offline guard. Falls back to Gate.io's own liquidation prints. Never
        blocks the dashboard.
        """
        if not LIQ_ENABLED:
            return {"ok": False, "reason": "disabled"}
        now = time.time()
        if now - getattr(self, "liq_last_fetch", 0.0) < 60.0:
            return {"ok": True, "cached": True}
        symbol = str(self.market).split("/")[0].upper()
        try:
            url = (f"https://xoomar.com/api/markets/liquidations/history"
                   f"?symbol={symbol}USDT&limit=200")
            req = urllib.request.Request(url, headers={"User-Agent": "v14-liq"})
            with urllib.request.urlopen(req, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8"))
            rows = (payload or {}).get("data") or []
            rows = sorted(rows, key=lambda r: str(r.get("hour", "")))[-LIQ_TREND_LOOKBACK_HOURS:]
            if rows:
                long_usd = sum(float(r.get("longUsd", 0.0) or 0.0) for r in rows)
                short_usd = sum(float(r.get("shortUsd", 0.0) or 0.0) for r in rows)
                self.update_liquidation_flow(long_usd, short_usd,
                                             ts=time.time(), source="xoomar")
                self.liq_last_fetch = now
                return {"ok": True, "source": "xoomar",
                        "long_usd": long_usd, "short_usd": short_usd}
        except Exception as exc:
            self.liq_last_error = str(exc)
        try:
            contract = f"{symbol}_USDT"
            url = (f"https://api.gateio.ws/api/v4/futures/usdt/liq_orders"
                   f"?contract={contract}&limit=1000")
            req = urllib.request.Request(url, headers={"User-Agent": "v14-liq"})
            with urllib.request.urlopen(req, timeout=8) as response:
                rows = json.loads(response.read().decode("utf-8")) or []
            long_usd = 0.0
            short_usd = 0.0
            for row in rows:
                size = float(row.get("size", 0.0) or 0.0)
                price = float(row.get("fill_price", 0.0) or 0.0)
                if size > 0:
                    long_usd += abs(size) * price
                elif size < 0:
                    short_usd += abs(size) * price
            self.update_liquidation_flow(long_usd, short_usd,
                                         ts=time.time(), source="gate")
            self.liq_last_fetch = now
            return {"ok": True, "source": "gate",
                    "long_usd": long_usd, "short_usd": short_usd}
        except Exception as exc:
            self.liq_last_error = str(exc)
            return {"ok": False, "reason": self.liq_last_error}

    def fetch_order_book_depth(self) -> Dict[str, Any]:
        """Best-effort whole-number order-book snapshot within the depth band.

        Gate's ``interval=1`` book is already grouped by integer price, which is
        the view this filter needs. Requests are throttled and never block the
        dashboard.
        """
        if not DEPTH_GUARD_ENABLED:
            return {"ok": False, "reason": "disabled"}
        now = time.time()
        if now - getattr(self, "depth_last_fetch", 0.0) < 10.0:
            return {"ok": True, "cached": True}
        try:
            contract = str(self.market).split("/")[0].upper() + "_USDT"
            url = (f"https://api.gateio.ws/api/v4/futures/usdt/order_book"
                   f"?contract={contract}&limit=100&interval=1")
            req = urllib.request.Request(url, headers={"User-Agent": "v14-depth"})
            with urllib.request.urlopen(req, timeout=6) as response:
                payload = json.loads(response.read().decode("utf-8"))
            bids = [(float(row["p"]), float(row["s"]))
                    for row in payload.get("bids", [])]
            asks = [(float(row["p"]), float(row["s"]))
                    for row in payload.get("asks", [])]
            self.update_order_book_depth(bids, asks)
            self.depth_last_fetch = now
            return {"ok": True, "bids": len(bids), "asks": len(asks)}
        except Exception as exc:
            self.depth_last_error = str(exc)
            return {"ok": False, "reason": self.depth_last_error}

    def fetch_order_book_depth_btc(self) -> Dict[str, Any]:
        """Best-effort whole-number order-book snapshot for BTC_USDT.

        BTC leads SOL; its book imbalance is used as a leading conviction
        modifier for SOL entries. Requests are throttled and never block
        the dashboard.
        """
        if not DEPTH_BTC_ENABLED:
            return {"ok": False, "reason": "disabled"}
        now = time.time()
        if now - getattr(self, "depth_btc_last_fetch", 0.0) < 10.0:
            return {"ok": True, "cached": True}
        try:
            contract = str(DEPTH_BTC_SYMBOL).upper()
            if "_" not in contract:
                contract = contract + "_USDT"
            url = (f"https://api.gateio.ws/api/v4/futures/usdt/order_book"
                   f"?contract={contract}&limit=100&interval=1")
            req = urllib.request.Request(url, headers={"User-Agent": "v14-depth-btc"})
            with urllib.request.urlopen(req, timeout=6) as response:
                payload = json.loads(response.read().decode("utf-8"))
            bids = [(float(row["p"]), float(row["s"]))
                    for row in payload.get("bids", [])]
            asks = [(float(row["p"]), float(row["s"]))
                    for row in payload.get("asks", [])]
            # Gate's order-book sizes are contracts, not BTC; convert to USD
            # notional with the contract size (0.0001 BTC per contract).
            bid_usd = sum(b * s for b, s in bids) * DEPTH_BTC_CONTRACT_SIZE
            ask_usd = sum(a * s for a, s in asks) * DEPTH_BTC_CONTRACT_SIZE
            self.depth_btc_bid_ladder = [(int(b[0]), float(b[1]))
                                         for b in bids[:DEPTH_LADDER_ROWS]]
            self.depth_btc_ask_ladder = [(int(a[0]), float(a[1]))
                                         for a in asks[:DEPTH_LADDER_ROWS]]
            total = bid_usd + ask_usd
            self.depth_btc_bid_ladder = [(int(b[0]), float(b[1])) for b in bids[:DEPTH_LADDER_ROWS]]
            self.depth_btc_ask_ladder = [(int(a[0]), float(a[1])) for a in asks[:DEPTH_LADDER_ROWS]]
            self.depth_btc_bid_ladder = [(int(b[0]), float(b[1])) for b in bids[:DEPTH_LADDER_ROWS]]
            self.depth_btc_ask_ladder = [(int(a[0]), float(a[1])) for a in asks[:DEPTH_LADDER_ROWS]]
            imbalance = (bid_usd - ask_usd) / total if total > 0 else 0.0
            self.depth_btc_bid_usd = bid_usd
            self.depth_btc_ask_usd = ask_usd
            self.depth_btc_imbalance = imbalance
            self.depth_btc_bias_side = "long" if imbalance >= DEPTH_BTC_IMBALANCE_THRESHOLD else (
                "short" if imbalance <= -DEPTH_BTC_IMBALANCE_THRESHOLD else "")
            self.depth_btc_imbalance_pct = imbalance * 100.0
            self.depth_btc_last_update = now
            self.depth_btc_last_fetch = now
            return {"ok": True, "bids": len(bids), "asks": len(asks),
                    "imbalance": imbalance, "side": self.depth_btc_bias_side}
        except Exception as exc:
            self.depth_btc_last_error = str(exc)
            return {"ok": False, "reason": self.depth_btc_last_error}

    def ticker_status_line(self) -> Dict[str, Any]:
        """Final-decision ticker: the engine's real verdict after all rules.

        This mirrors the actual dispatch stack, so "SHORT READY" only prints
        when a short trigger would really be accepted right now (free slot +
        hard gate allow). It is read-only and never mutates state.
        """
        def _num(v, d=0.0):
            try:
                return float(v)
            except Exception:
                return d

        price = _num(getattr(self, "current_price", 0.0))
        vwap = _num(getattr(self, "rolling_vwap_24h", 0.0))
        occupied = sum(1 for sl in self.slots.values()
                       if sl.occupied and not self.is_long_slot(sl))
        total_short = len(self.short_slots())
        free_short = max(0, total_short - occupied)
        waiting = list(getattr(self, "waiting_queue", []) or [])
        state = "neutral"
        try:
            state = str(self.directional_regime().get("state", "neutral"))
        except Exception:
            state = "neutral"
        try:
            long_gate = self.entry_direction_gate("long", price)
        except Exception:
            long_gate = {"allowed": False, "reason": "gate error"}
        try:
            short_gate = self.entry_direction_gate("short", price)
        except Exception:
            short_gate = {"allowed": False, "reason": "gate error"}

        # Open exposure and book capacity are *context*, not the phase. The
        # panel must always name the market phase (Short Probe / Short Full /
        # Neutral / Long+Short Probe) and append the live book state as a note.
        open_bits = []
        if occupied > 0:
            open_bits.append(f"{occupied} short open")
        if getattr(self, "long_bull_active", False):
            open_bits.append("long open")
        if free_short <= 0:
            open_bits.append("book full")
        elif waiting:
            open_bits.append(f"{len(waiting)} queued")
        open_suffix = (" · " + ", ".join(open_bits)) if open_bits else ""

        # 1) Consolidation / no clear trend blocks all new entries.
        if CONSOL_FILTER_ENABLED and int(getattr(self, "market_state", 0)) == 2:
            adx = _num(getattr(self, "macro_adx_1h", 0.0))
            return {"kind": "consolidation", "color": "white",
                    "text": (f"CONSOLIDATION - NO CLEAR TREND (ADX {adx:.1f} "
                             f"< {CONSOL_ADX_MAX:.0f}), entries paused"
                             f"{open_suffix}")}

        # 3) SHORT allowed only if the real gate allows a short AND a slot is free.
        if bool(short_gate.get("allowed")):
            mode = str(short_gate.get("mode") or "normal")
            lev = _num(short_gate.get("leverage"))
            if mode == "probe":
                return {"kind": "short_probe", "color": "white",
                        "text": f"SHORT PROBE ALLOWED - 4/4 funnel, x{lev:.0f} "
                                f"({free_short} slot{'s' if free_short != 1 else ''} free)"
                                f"{open_suffix}"}
            return {"kind": "short_ready", "color": "blue",
                    "text": f"SHORT FULL ALLOWED - price below VWAP + short liquidity, "
                            f"x{lev:.0f} ({free_short} slot{'s' if free_short != 1 else ''} free)"
                            f"{open_suffix}"}

        # 4) LONG allowed only if the real long gate allows it.
        if bool(long_gate.get("allowed")):
            return {"kind": "long_ready", "color": "blue",
                    "text": f"LONG ALLOWED - price above VWAP + long liquidity, "
                            f"x{_num(long_gate.get('leverage')):.0f}{open_suffix}"}

        # 5) Nothing allowed -> explain the actual blocker from the gate reason.
        if state == "long":
            why = short_gate.get("reason") or "PRIORITY LONG - shorts limited to 1x probe"
            return {"kind": "resting", "color": "white",
                    "text": f"LONG AND SHORT PROBE(4/4 FUNNEL) ALLOWED - {why}{open_suffix}"}
        if state == "short":
            why = long_gate.get("reason") or "short regime - longs blocked"
            return {"kind": "resting", "color": "white",
                    "text": f"SHORT ALLOWED - {why}{open_suffix}"}
        side = "inside"
        if vwap > 0 and price > 0:
            if price >= vwap * 1.01:
                side = "above"
            elif price <= vwap * 0.99:
                side = "below"
        if side == "inside" and vwap > 0:
            why = f"price inside VWAP band (${vwap:.2f})"
        else:
            why = short_gate.get("reason") or long_gate.get("reason") or "filters unaligned"
        return {"kind": "resting", "color": "white",
                "text": f"NEUTRAL - {why}{open_suffix}"}

    def dashboard_snapshot(self) -> Dict[str, Any]:
        """Return a complete, read-only dashboard snapshot.

        This is display data only. It must never mutate slot state, write
        statistics, or place orders. Every field is best-effort so a partially
        initialised engine can still answer the status socket.
        """
        def safe(call, default):
            try:
                return call()
            except Exception:
                return default

        def number(value, default=0.0):
            try:
                return float(value)
            except Exception:
                return default

        def live_vote_target(direction: str, base: float, ceiling: float) -> float:
            base_value = number(base, 0.0)
            if base_value <= 0:
                return 0.0
            ceiling_value = max(base_value, number(ceiling, base_value))
            boost = getattr(self, "vote_boosted_leverage", None)
            if not callable(boost):
                return base_value
            return number(
                safe(lambda: boost(direction, base_value, ceiling_value),
                     base_value),
                base_value,
            )

        now = time.time()
        price = number(getattr(self, "current_price", 0.0))
        equity = number(getattr(self, "account_equity", 0.0))
        occupied = [s for s in self.slots.values()
                    if s.occupied and not self.is_long_slot(s)]
        slots = []
        for slot_no in sorted(self.slots):
            slot = self.slots[slot_no]
            long_slot = self.is_long_slot(slot)
            ladder_total = int(
                getattr(slot, "ladder_total_chunks", 0) or 0)
            ladder_index = int(
                getattr(slot, "ladder_chunk_index", 0) or 0)
            ladder_lower = number(
                getattr(slot, "ladder_lower_band", 0.0), 0.0)
            ladder_upper = number(
                getattr(slot, "ladder_upper_band", 0.0), 0.0)
            ladder_max = int(
                getattr(slot, "ladder_max_chunks", 0) or 0)
            if ladder_total > 0 or ladder_index > 0:
                allocated = number(
                    getattr(slot, "allocated_margin", 0.0), 0.0)
                leverage = max(
                    number(getattr(slot, "vote_leverage_peak", 0.0), 0.0),
                    number(getattr(slot, "vote_leverage_at_entry", 0.0), 0.0),
                    number(getattr(slot, "entry_lev", 0.0), 0.0),
                    1.0,
                )
                anchor = (
                    number(getattr(slot, "ladder_anchor_price", 0.0), 0.0)
                    or number(getattr(slot, "entry_price", 0.0), 0.0)
                    or price
                )
                rungs = (
                    (getattr(self, "ladder_rungs", {}) or {}).get(slot_no, [])
                    if slot_no in (getattr(self, "ladder_rungs", {}) or {})
                    else []
                )
                computed_max = self._ladder_max_chunks_for_budget(
                    allocated, leverage, anchor,
                    ladder_lower, ladder_upper,
                    preferred_count=LADDER_ENTRY_COUNT,
                    filled_rungs=rungs,
                )
                ladder_max = max(ladder_max, computed_max)
                if ladder_max <= 0:
                    ladder_max = ladder_total
                ladder_max = max(ladder_max, ladder_total)
            slot_direction = (
                "long" if long_slot
                else str(getattr(slot, "direction", "short") or "short").lower()
            )
            slot_base_leverage = number(
                getattr(slot, "governor_base_leverage", 0.0) or 0.0)
            slot_ceiling_leverage = number(
                getattr(slot, "entry_cap", 0.0) or slot.max_lev or 0.0)
            slot_vote_target = (
                live_vote_target(
                    slot_direction, slot_base_leverage, slot_ceiling_leverage)
                if slot.occupied else 0.0
            )
            row = {
                "slot_no": int(slot.slot_no), "tier": int(slot.tier),
                "max_lev": number(slot.max_lev), "budget_pct": number(slot.budget_pct),
                "conviction": str(slot.conviction), "long": bool(long_slot),
                "occupied": bool(slot.occupied), "strategy": slot.active_strat_key or "",
                "entry_type": (str(getattr(slot, "_beta_entry_type", "") or "")
                               if slot.occupied else ""),
                "entry": number(slot.entry_price), "sl": number(slot.sl_price),
                "sl_dist": number(slot.sl_dist), "tp1": number(slot.tp1_price),
                "tp2": number(slot.tp2_price), "size": number(slot.size),
                "notional": number(slot.size * slot.entry_price),
                "entry_time": number(slot.entry_time), "tp1_hit": bool(slot.tp1_hit),
                "be_active": bool(slot.be_active), "stage": int(slot.scale_stage),
                "lev": number(getattr(slot, "entry_lev", 0.0) or 0.0),
                "entry_cap": number(getattr(slot, "entry_cap", 0.0) or 0.0),
                "allocated_margin": number(
                    getattr(slot, "allocated_margin", 0.0) or 0.0),
                "governor_base_leverage": number(
                    getattr(slot, "governor_base_leverage", 0.0) or 0.0),
                "vote_leverage_at_entry": number(
                    getattr(slot, "vote_leverage_at_entry", 0.0) or 0.0),
                "vote_leverage_peak": number(
                    getattr(slot, "vote_leverage_peak", 0.0) or 0.0),
                "vote_target_leverage": slot_vote_target,
                "tp1_r": number(slot.tp1_r), "tp2_r": number(slot.tp2_r),
                "be_r": number(slot.be_r), "time_stop_min": number(slot.time_stop_min),
                "trailing_start_r": number(slot.trailing_start_r),
                "trailing_distance_r": number(slot.trailing_distance_r),
                "stop_armed_price": number(slot.stop_armed_price),
                "stop_armed_size": number(slot.stop_armed_size),
                "conviction_score": number(slot.conviction_score),
                "vote_budget_at_entry": number(
                    getattr(slot, "vote_budget_at_entry", 0.0), 0.0),
                "vote_budget_peak": number(
                    getattr(slot, "vote_budget_peak", 0.0), 0.0),
                # Ladder ledger: progress against the affordable floor ceiling.
                "ladder_total_chunks": ladder_total,
                "ladder_max_chunks": ladder_max,
                "ladder_chunk_index": ladder_index,
                "ladder_lower_band": ladder_lower,
                "ladder_upper_band": ladder_upper,
                "transfer_mode": str(getattr(slot, "transfer_mode", "") or ""),
                "transfer_source_slot_no": int(
                    getattr(slot, "transfer_source_slot_no", 0) or 0),
                "transfer_target_slot_no": int(
                    getattr(slot, "transfer_target_slot_no", 0) or 0),
                "transfer_pending_qty": number(
                    getattr(slot, "transfer_pending_qty", 0.0), 0.0),
                "transfer_closed_qty": number(
                    getattr(slot, "transfer_closed_qty", 0.0), 0.0),
            }
            if long_slot and self.long_bull_active and self.long_bull_slot_no == slot.slot_no:
                long_base = number(
                    getattr(self, "long_bull_governor_base_leverage", 1.0),
                    1.0,
                )
                long_cap = number(
                    getattr(self, "long_bull_leverage", 0.0), long_base)
                row.update({
                    "occupied": True, "strategy": "LONG_BULL",
                    "entry": number(self.long_bull_entry), "sl": number(self.long_bull_sl),
                    "tp1": number(self.long_bull_tp1), "tp": number(self.long_bull_tp),
                    "size": number(self.long_bull_size),
                    "notional": number(self.long_bull_size * self.long_bull_entry),
                    "lev": number(getattr(self, "long_bull_leverage", 0.0)),
                    "entry_cap": number(
                        getattr(self, "long_bull_leverage", 0.0)),
                    "governor_base_leverage": number(
                        getattr(self, "long_bull_governor_base_leverage", 1.0),
                        1.0),
                    "vote_leverage_at_entry": number(
                        getattr(self, "long_bull_vote_leverage_at_entry", 0.0),
                        0.0),
                    "vote_leverage_peak": number(
                        getattr(self, "long_bull_vote_leverage_peak", 0.0),
                        0.0),
                    "vote_target_leverage": live_vote_target(
                        "long", long_base, long_cap),
                    "entry_time": number(self.long_bull_entry_time),
                    "vote_budget_at_entry": 0.0,
                    "vote_budget_peak": 0.0,
                    "tp1_hit": bool(self.long_bull_tp1_hit),
                    "be_active": bool(self.long_bull_be_active),
                    "trail_active": bool(self.long_bull_trail_active),
                    "stage": 2, "long_bull": True,
                })
            if row["occupied"] and not long_slot and row["entry"] > 0 and price > 0:
                row["pnl_pct"] = (row["entry"] - price) / row["entry"] * 100.0
                row["pnl_usd"] = (row["entry"] - price) * row["size"]
                row["r_mult"] = (row["entry"] - price) / (row["sl_dist"] + 1e-9)
                row["age_min"] = max(0.0, (now - row["entry_time"]) / 60.0)
            elif row["occupied"] and row.get("long_bull") and row["entry"] > 0 and price > 0:
                row["pnl_pct"] = (price / row["entry"] - 1.0) * 100.0
                row["pnl_usd"] = (price - row["entry"]) * row["size"]
                row["age_min"] = max(0.0, (now - row["entry_time"]) / 60.0)
            slots.append(row)

        start_equity = number(getattr(self, "start_equity", 0.0))
        start_equity_set = bool(getattr(self, "start_equity_set", False))
        start_margin = number(getattr(self, "start_margin", 0.0))
        start_margin_set = bool(getattr(self, "start_margin_set", False))
        rpnl = (equity - start_equity
                if start_equity_set and start_equity > 0 else
                number(getattr(self, "total_realized_pnl", 0.0)))
        if start_margin_set and start_margin > 0:
            rpnl_pct = rpnl / start_margin * 100.0
        elif start_equity_set and start_equity > 0:
            rpnl_pct = rpnl / start_equity * 100.0
        else:
            rpnl_pct = 0.0

        # Broker summary is derived from the same slot book the exchange sees.
        # It is read-only and stays available in DRY mode (where the SIM
        # balance stands in for the exchange account).
        open_slots = [row for row in slots if row.get("occupied")]
        short_slots = [row for row in open_slots if not row.get("long")]
        long_open = [row for row in open_slots if row.get("long")]
        short_contracts = sum(number(row.get("size")) for row in short_slots)
        long_contracts = sum(number(row.get("size")) for row in long_open)
        entry_notional = 0.0
        for row in open_slots:
            entry_notional += number(row.get("size")) * number(row.get("entry"))
        mark_notional = 0.0
        for row in open_slots:
            size = number(row.get("size"))
            mark_notional += size * (price if price > 0 else number(row.get("entry")))
        margin_used = (safe(lambda: self.current_portfolio_margin(), 0.0)
                       or entry_notional / max(1.0, float(getattr(self, "base_leverage", 5.0))))
        # Keep signed PnL: a losing short still contributes a negative broker
        # UPNL, which the dashboard must not hide behind a zero floor.
        broker_long = sum(
            (price - number(row.get("entry"))) * number(row.get("size"))
            - (number(row.get("entry")) * number(row.get("size"))) * MAKER_FEE_PCT   # entry notional fee
            - (price * number(row.get("size"))) * TAKER_FEE_PCT                        # exit notional fee
            for row in long_open)
        broker_short = sum(
            (number(row.get("entry")) - price) * number(row.get("size"))
            - (number(row.get("entry")) * number(row.get("size"))) * MAKER_FEE_PCT   # entry notional fee
            - (price * number(row.get("size"))) * TAKER_FEE_PCT                        # exit notional fee
            for row in short_slots)
        conditional_order_rows = []
        for order in self.conditional_order_ledger.values():
            conditional_order_rows.append({
                "id": str(order.get("id", "")),
                "owner": str(order.get("owner", "UNTRACKED")),
                "status": str(order.get("status", "")),
                "direction": str(order.get("direction", "")),
                "position_mode": str(order.get("position_mode", "")),
                "trigger_price": number(order.get("trigger_price", 0.0)),
                "amount": number(order.get("amount", 0.0)),
                "last_seen": number(order.get("last_seen", 0.0)),
            })
        broker = {
            "mode": "DRY" if bool(getattr(self, "dry_run", True)) else "LIVE",
            "market": str(getattr(self, "market", "")),
            "long_open": len(long_open), "short_open": len(short_slots),
            "long_contracts": long_contracts, "short_contracts": short_contracts,
            "contracts": short_contracts + long_contracts,
            "entry_notional": entry_notional, "notional": mark_notional,
            "margin": margin_used,
            "upnl": number(broker_long + broker_short),
            "long_upnl": number(broker_long), "short_upnl": number(broker_short),
            "slots": [int(row.get("slot_no") or 0) for row in open_slots],
            "conditional_orders": int(getattr(self, "conditional_order_count", 0)),
            "tracked_stops": len(self._tracked_conditional_order_ids()),
            "conditional_order_details": sorted(
                conditional_order_rows, key=lambda row: row["id"])[-100:],
        }
        active_conditional_rows = [row for row in conditional_order_rows
                                   if row.get("status") in ("open", "active")]
        expected_protection = sum(
            1 for s in occupied if s.occupied and s.size > 0 and not self.is_long_slot(s)
        )
        expected_protection += sum(
            1 for slot in (getattr(self, "sub_market_slots", {}) or {}).values()
            if isinstance(slot, dict) and slot.get("status") == "open"
            and float(slot.get("size", 0.0) or 0.0) > 0
            and not bool(slot.get("paper", False))
        )
        if self.long_bull_active and self.long_bull_size >= 0.1:
            expected_protection += 1
        owned_active = sum(
            1 for row in active_conditional_rows
            if str(row.get("owner", "")).startswith(
                ("SLOT-", "SUB-", "LONG_BULL", "MASTER"))
        )
        broker.update({
            "protection_expected": expected_protection,
            "protection_active": owned_active,
            "protection_missing": max(0, expected_protection - owned_active),
            "protection_ok": bool(expected_protection == owned_active
                                   and not getattr(self, "safety_halt", False)),
        })

        strategies = []
        for key, strat in self.strategy_pool.items():
            annual_trades = getattr(strat, "annual_trades", None)
            if annual_trades is None and hasattr(self, "_annual_trade_count"):
                try:
                    annual_trades = self._annual_trade_count(key)
                except Exception:
                    annual_trades = None
            strategies.append({
                "key": key, "name": str(strat.name), "enabled": bool(strat.enabled),
                "in_position": bool(strat.in_position),
                "paused": bool(safe(lambda s=strat: s.is_paused, False)),
                "tier": int(strat.tier),
                "timeframe": str(getattr(strat, "timeframe", "?")),
                "tp1_r": number(strat.tp1_r), "tp2_r": number(strat.tp2_r),
                "win_rate": number(strat.win_rate), "max_dd": number(strat.max_dd),
                "annual_trades": (None if annual_trades is None
                                  else int(annual_trades)),
                "proximity_pct": number(strat.proximity_pct, -100.0),
                "triggered_at": number(getattr(strat, "triggered_at", 0.0)),
                "conviction": str(getattr(strat, "last_conviction", "")),
                "reduced": bool(getattr(strat, "reduced", False)),
                "weight": int(getattr(strat, "weight", 0)),
                "live_closed_trades": int(getattr(strat, "live_closed_trades", 0)),
                "live_win_trades": int(getattr(strat, "live_win_trades", 0)),
                "live_realized_pnl": number(getattr(strat, "live_realized_pnl", 0.0)),
                "time_stop_min": number(getattr(strat, "time_stop_min", 0.0)),
                "margin_reject": str(getattr(strat, "last_margin_reject_msg", "")),
                "last_exit_time": number(getattr(strat, "last_exit_time", 0.0)),
                "last_exit_reason": str(getattr(strat, "last_exit_reason", "")),
                "reentry_cooldown_secs": STRATEGY_REENTRY_COOLDOWN_SECS,
                "reentry_remaining_secs": max(
                    0.0, STRATEGY_REENTRY_COOLDOWN_SECS -
                    (now - number(getattr(strat, "last_exit_time", 0.0)))),
            })

        entry_gate = safe(lambda: self.short_entry_gate_status(price),
                          {"ok": False, "reason": "unavailable"})
        total_notional = safe(lambda: self.current_portfolio_notional(price), 0.0)
        max_notional = safe(lambda: self.portfolio_notional_limit(), 0.0)
        long_upnl = (
            (price - self.long_bull_entry) * self.long_bull_size
            - (self.long_bull_entry * self.long_bull_size) * MAKER_FEE_PCT   # entry notional fee
            - (price * self.long_bull_size) * TAKER_FEE_PCT                     # exit notional fee
            if self.long_bull_active else 0.0)
        short_upnl = sum(
            (s.entry_price - price) * s.size
            - (s.entry_price * s.size) * MAKER_FEE_PCT   # entry notional fee
            - (price * s.size) * TAKER_FEE_PCT             # exit notional fee
            for s in occupied)
        macro_reasons = [str(x) for x in getattr(self, "macro_hold_reasons", [])]
        safeguard = [str(x) for x in getattr(self, "macro_timing_safeguard_reasons", [])]
        invalidation = [str(x) for x in getattr(self, "macro_regime_invalidation_reasons", [])]
        rsi = number(getattr(self, "rsi_1h", 50.0), 50.0)
        elapsed_seconds = max(0.0, now - number(getattr(self, "_engine_start_time", now)))
        copier_count = 0
        copier_limit = 5
        try:
            registry = self.telegram.load_user_registry()
            copier_count = self.telegram.assigned_copier_count(registry)
            copier_limit = self.telegram.max_copier_slots
        except Exception:
            pass
        snapshot = {
            "timestamp": now, "engine_version": str(self.engine_version),
            "elapsed_seconds": elapsed_seconds, "copier_count": copier_count,
            "copier_limit": copier_limit,
            "safety_halt": bool(getattr(self, "safety_halt", False)),
            "safety_halt_reason": str(getattr(self, "safety_halt_reason", "")),
            "copier_shadow_test_mode": bool(
                getattr(self, "copier_shadow_test_mode", False)),
            "market_data_age": number(
                max(0.0, now - float(getattr(self, "last_market_data_time", 0.0) or now))),
            "market": str(self.market), "dry_run": bool(self.dry_run),
            "build_date": str(getattr(self, "file_date_str", "")),
            "price": price, "equity": equity,
            "start_equity": start_equity,
            "start_equity_set": start_equity_set,
            "start_margin": start_margin,
            "start_margin_set": start_margin_set,
            "rpnl": number(rpnl),
            "rpnl_pct": number(rpnl_pct),
            "free_margin": number(getattr(self, "free_margin", 0.0)),
            "vwap": number(getattr(self, "rolling_vwap_24h", 0.0)),
            "atr_1h": number(getattr(self, "macro_atr_1h", 0.0)),
            "adx_1h": number(getattr(self, "macro_adx_1h", 0.0)),
            "atr_ratio": number(getattr(self, "atr_ratio", 0.0)),
            "rsi_1h": rsi, "rsi_mode": str(getattr(self, "rsi_short_mode", "normal")),
            "rsi_reason": str(getattr(self, "rsi_short_reason", "")),
            "rsi_extreme_seen": bool(getattr(self, "_rsi_extreme_seen", False)),
            "market_state": int(getattr(self, "market_state", 0)),
            "macro_pass": bool(getattr(self, "macro_pass", False)),
            "supertrend_4h": int(getattr(self, "supertrend_4h", 0)),
            "long_priority": safe(lambda: self.long_priority_boost(),
                                  {"points": 0.0, "filters": [], "aligned": [], "size_mult": 1.0}),
            "short_priority": safe(lambda: self.short_priority_boost(),
                                   {"points": 0.0, "filters": [], "aligned": [], "size_mult": 1.0}),
            "directional": safe(lambda: self.directional_regime(),
                                {"state": "neutral", "long_votes": [],
                                 "short_votes": [], "net": 0, "votes": {}}),
            "entry_gate": {
                "enabled": bool(ENTRY_GATE_ENABLED),
                "vwap_side": self.vwap_side(self.current_price or 0.0),
                "hollow_side": self.hollow_flow_side(),
                "long": safe(lambda: self.entry_direction_gate("long", self.current_price or 0.0),
                             {"allowed": False, "mode": "block", "reason": "n/a"}),
                "short": safe(lambda: self.entry_direction_gate("short", self.current_price or 0.0),
                              {"allowed": False, "mode": "block", "reason": "n/a"}),
                "vote_leverage_long": safe(
                    lambda: round(float(self.entry_direction_gate(
                        "long", self.current_price or 0.0).get("leverage", 0.0)
                        or 0.0), 3), 0.0),
                "vote_leverage_short": safe(
                    lambda: round(float(self.entry_direction_gate(
                        "short", self.current_price or 0.0).get("leverage", 0.0)
                        or 0.0), 3), 0.0),
            },
            "macro_reasons": macro_reasons, "safeguard_reasons": safeguard,
            "invalidation_reasons": invalidation,
            "entry_gate_ok": bool(entry_gate.get("ok", False)),
            "entry_gate_reason": str(entry_gate.get("reason", "")),
            "funnel": {
                "candle": bool(getattr(self, "funnel_candle_ok", False)),
                "sweep": bool(getattr(self, "funnel_sweep_ok", False)),
                "volume": bool(getattr(self, "funnel_volume_ok", False)),
                "m15": bool(getattr(self, "funnel_m15_ok", False)),
                "strict": bool(getattr(self, "funnel_pass_strict", False)),
                "relaxed": bool(getattr(self, "funnel_pass_relaxed", False)),
            },
            "slots": slots, "occupied_count": len(occupied),
            "waiting": [dict(item) for item in getattr(self, "waiting_queue", [])],
            "long_active": bool(self.long_bull_active),
            "long": {
                "entry": number(self.long_bull_entry), "sl": number(self.long_bull_sl),
                "tp1": number(self.long_bull_tp1), "tp": number(self.long_bull_tp),
                "size": number(self.long_bull_size),
                "upnl": number(long_upnl),
            },
            "broker": broker,
            "totals": {
                "realized": number(getattr(self, "total_realized_pnl", 0.0)),
                "daily": number(getattr(self, "daily_realized_pnl", 0.0)),
                "daily_pct": (
                    number(getattr(self, "daily_realized_pnl", 0.0)) /
                    equity * 100.0 if equity > 0 else 0.0),
                "upnl": number(short_upnl + long_upnl),
                "closed_trades": int(getattr(self, "total_closed_trades", 0)),
                "win_trades": int(getattr(self, "total_win_trades", 0)),
                "notional": number(total_notional),
                "max_notional": number(max_notional),
                "margin": safe(lambda: self.current_portfolio_margin(), 0.0),
                "notional_util_pct": (number(total_notional) / max_notional * 100.0
                                      if max_notional > 0 else 0.0),
            },
            "fear_greed": safe(lambda: self.cached_fear_greed(),
                                   {"value": None, "value_classification": "unknown"}),
            "liquidation": {
                "enabled": bool(LIQ_ENABLED),
                "long_24h": number(getattr(self, "liq_long_24h", 0.0)),
                "short_24h": number(getattr(self, "liq_short_24h", 0.0)),
                "total_24h": number(getattr(self, "liq_total_24h", 0.0)),
                "long_dominance": number(getattr(self, "liq_long_dominance", 0.5)),
                "short_dominance": number(getattr(self, "liq_short_dominance", 0.5)),
                "long_spike": number(getattr(self, "liq_long_spike", 1.0)),
                "short_spike": number(getattr(self, "liq_short_spike", 1.0)),
                "source": str(getattr(self, "liq_source", "")),
                "updated": number(getattr(self, "liq_last_update", 0.0)),
                "blocked_longs": int(getattr(self, "liq_blocked_longs", 0)),
                "blocked_shorts": int(getattr(self, "liq_blocked_shorts", 0)),
                "favored_side": self.liquidation_flow_side(),
                "favor_threshold": LIQ_FAVOR_LONG_SHARE,
                "long_guard": self.liquidation_entry_guard("long"),
                "short_guard": self.liquidation_entry_guard("short"),
            },
            "depth": {
                "enabled": bool(DEPTH_GUARD_ENABLED),
                "bid_usd": number(getattr(self, "depth_bid_usd", 0.0)),
                "ask_usd": number(getattr(self, "depth_ask_usd", 0.0)),
                "bid_levels": int(getattr(self, "depth_bid_levels", 0)),
                "ask_levels": int(getattr(self, "depth_ask_levels", 0)),
                "imbalance": number(getattr(self, "depth_imbalance", 0.0)),
                "bid_wall": number(getattr(self, "depth_bid_wall", 0.0)),
                "ask_wall": number(getattr(self, "depth_ask_wall", 0.0)),
                "thin_side": str(getattr(self, "depth_thin_side", "")),
                "vacuum_side": str(getattr(self, "depth_vacuum_side", "")),
                "bid_vacuum_levels": int(getattr(self, "depth_bid_vacuum_levels", 0)),
                "ask_vacuum_levels": int(getattr(self, "depth_ask_vacuum_levels", 0)),
                "bid_ladder": [list(row) for row in getattr(self, "depth_bid_ladder", [])],
                "ask_ladder": [list(row) for row in getattr(self, "depth_ask_ladder", [])],
                "updated": number(getattr(self, "depth_last_update", 0.0)),
                "blocked_longs": int(getattr(self, "depth_blocked_longs", 0)),
                "blocked_shorts": int(getattr(self, "depth_blocked_shorts", 0)),
                "long_guard": self.depth_entry_guard("long"),
                "short_guard": self.depth_entry_guard("short"),
                "btc_bid_usd": number(getattr(self, "depth_btc_bid_usd", 0.0)),
                "btc_ask_usd": number(getattr(self, "depth_btc_ask_usd", 0.0)),
                "btc_imbalance": number(getattr(self, "depth_btc_imbalance", 0.0)),
                "btc_bias_side": str(getattr(self, "depth_btc_bias_side", "")),
                "btc_imbalance_pct": number(getattr(self, "depth_btc_imbalance_pct", 0.0)),
                "btc_last_update": number(getattr(self, "depth_btc_last_update", 0.0)),
                "btc_bid_ladder": [list(row) for row in getattr(self, "depth_btc_bid_ladder", [])],
                "btc_ask_ladder": [list(row) for row in getattr(self, "depth_btc_ask_ladder", [])],
                "tp_room": {
                    "enabled": bool(DEPTH_TP_ROOM_ENABLED),
                    "min_clear_pct": DEPTH_TP_MIN_CLEAR_PCT,
                    "full_clear_pct": DEPTH_TP_FULL_CLEAR_PCT,
                    "min_scale": DEPTH_TP_MIN_SCALE,
                },
                "book_profile": safe(lambda: self.depth_book_profile(), {}),
            },
            "strategies": strategies,
            "ticker": safe(lambda: self.ticker_status_line(),
                           {"kind": "resting", "color": "white",
                            "text": "NEUTRAL RESTING - waiting for state"}),
        }
        try:
            snapshot["chart"] = [
                [number(v) for v in row]
                for row in self.cached_df_1h[["open", "high", "low", "close", "volume"]]
                .tail(60).itertuples(index=False, name=None)
            ]
        except Exception:
            snapshot["chart"] = []
        return snapshot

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
        # Clearing stats starts a fresh measurement window. Rebase the return
        # baselines on the current balance/deployment so the next trade is not
        # compared with capital from a previous run.
        if self.account_equity > 0:
            self.start_equity = float(self.account_equity)
            self.start_equity_set = True
            self.start_margin = self.configured_start_margin()
            self.start_margin_set = self.start_margin > 0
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

        # The long overlay is a separate 1x position. Close it explicitly so a
        # short-side flatten can never leave it open or reuse its slot.
        if self.long_bull_active:
            try:
                self._close_long_bull(self.current_price, f"LONG_{reason}")
            except Exception as e:
                logger.error(f"Error closing long-only position: {e}")
        await self.cancel_long_exchange_stop()

        # 2. Check for any remaining broker contracts (dust / manual / orphan)
        # Flatten each live side with its own reduce-only direction. Never use
        # a blanket buy: that closes shorts but would collide with a long.
        if not self.dry_run:
            try:
                live_positions = await self.exchange.fetch_positions([self.market])
                for p in live_positions:
                    if p.get("symbol") == self.market:
                        live_contracts = abs(float(p.get("contracts", 0.0) or p.get("size", 0.0) or 0.0))
                        side = str(p.get("side", "")).lower()
                        if live_contracts <= 0 or side not in ("long", "short"):
                            continue
                        close_side = "sell" if side == "long" else "buy"
                        dash_logger.info(
                            f"🧹 [BROKER FLATTEN] Market closing {live_contracts} residual "
                            f"{side} contracts with {close_side} on Gate.io..."
                        )
                        await self.exchange.create_order(
                            self.market, "market", close_side, round(live_contracts, 1),
                            params={"reduceOnly": True,
                                    "_copier_trade_id": "__aggregate_flatten__"},
                        )
            except Exception as e:
                logger.error(f"Error flattening broker contracts: {e}")

        if not self.dry_run:
            # 3. Cancel any pending conditional/master stop orders. These are
            # short-side protective orders and are safe to clear independently.
            try:
                if self.master_stop_order_id:
                    await self.exchange.cancel_order(self.master_stop_order_id, self.market)
                for s in self.slots.values():
                    await self.cancel_slot_exchange_stop(s)
            except Exception as e:
                logger.warning(f"Error cancelling orders during broker close: {e}")

        self.master_stop_order_id = None
        self.master_stop_price = 0.0
        # A confirmed full flatten resolves any prior position/stop mismatch;
        # do not carry a stale safety halt into the next clean session.
        try:
            live_after = await self._position_snapshot()
            if all(float(live_after.get(side, 0.0)) <= 0.01
                   for side in ("long", "short")):
                self._clear_safety_halt()
        except Exception:
            pass
        self.save_statistics()
        dash_logger.info("✅ [EMERGENCY CLOSE ALL] All slots & broker positions successfully closed!")
        if self.telegram and self.telegram.enabled:
            try:
                asyncio.create_task(self.telegram.send(
                    f"✅ V14 FLATTENED\n{self.market}\nAll broker positions and stops closed.",
                    key="broker_flatten", force=True))
            except RuntimeError:
                pass

    async def check_cmd_file_queue(self):
        """Polls file-based command queue for CLI / external triggers."""
        cmd_file = "/root/v14-bot/cmd_trigger.txt"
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
        if getattr(self, "_display_handoff", False):
            return
        if not sys.stdin.isatty() or termios is None or tty is None:
            return
        try:
            fd = sys.stdin.fileno()
            self.orig_term_attr = termios.tcgetattr(fd)
            tty.setcbreak(fd)
            loop = asyncio.get_running_loop()
            loop.add_reader(fd, self.on_stdin_data)
            dash_logger.info("⌨️  [KEYBOARD SHORTCUTS ACTIVE] Listening on stdin (1-7: Close short slots | L x2: Close long | B/X x2: Close Broker | R x2/Ctrl+R: Clear Stats).")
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

            # Plugin engines can consume a key before the built-in shortcuts.
            # The base reader owns the single os.read so no input is lost.
            interceptor = getattr(self, "intercept_stdin", None)
            if interceptor is not None and interceptor(raw_bytes):
                return

            # Run-mode shortcuts. The plugin engine owns the interactive
            # credential prompt, so these hooks stay no-ops in the archive.
            mode_handler = getattr(self, "prompt_run_mode", None)
            if mode_handler is not None and raw_bytes in (b"m", b"M"):
                asyncio.create_task(mode_handler("live"))
                return
            if mode_handler is not None and raw_bytes in (b"d", b"D"):
                asyncio.create_task(mode_handler("dry"))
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

            # 1. CSI u & modifyOtherKeys escape sequences for closing short slots 1-7
            CSI_SLOT_MAP = {
                b"[49;6u": 1, b"[50;6u": 2, b"[51;6u": 3, b"[52;6u": 4, b"[53;6u": 5,
                b"[54;6u": 6, b"[55;6u": 7,
                b"[27;6;49~": 1, b"[27;6;50~": 2, b"[27;6;51~": 3, b"[27;6;52~": 4, b"[27;6;53~": 5,
                b"[27;6;54~": 6, b"[27;6;55~": 7,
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
            # 'g' or 'G' -> Open the live strategy menu (never a close action)
            if raw_bytes in (b"g", b"G"):
                opener = getattr(self, "open_strategy_menu", None)
                if opener is not None:
                    opener()
                return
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

            # 4. Shifted number symbols fallback (! to &), Shift+1..Shift+7
            SHIFT_MAP = {
                b"!": 1, b"@": 2, b"#": 3, b"$": 4, b"%": 5,
                b"^": 6, b"&": 7,
            }
            for sym, s_num in SHIFT_MAP.items():
                if sym in raw_bytes:
                    dash_logger.info(f"⌨️  [KEY TRIGGER] Shift-Number Slot Close: Slot {s_num}")
                    asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                    return

            # 5. Direct number keys (1-7) for instant short-slot close.
            #    The dedicated long slot is closed with L / "-" and confirmation.
            if raw_bytes in (b"l", b"L", b"-"):
                dash_logger.info("⌨️  [KEY TRIGGER] Direct Long Slot Close")
                asyncio.create_task(self.process_control_action({"action": "close_long"}))
                return
            DIRECT_NUM_MAP = {
                b"1": 1, b"2": 2, b"3": 3, b"4": 4, b"5": 5,
                b"6": 6, b"7": 7,
            }
            if raw_bytes in DIRECT_NUM_MAP:
                s_num = DIRECT_NUM_MAP[raw_bytes]
                dash_logger.info(f"⌨️  [KEY TRIGGER] Direct Number Slot Close: Slot {s_num}")
                asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                return

            # 6. Text command fallback (c1-c7, cb, close 1-7, close broker, panic, flat, kill, exit)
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
                    if 1 <= s_num <= len(self.slots):
                        dash_logger.info(f"⌨️  [KEY TRIGGER] Text Command Slot Close: Slot {s_num}")
                        asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
                elif text_in.startswith("close ") and text_in[6:].isdigit():
                    s_num = int(text_in[6:])
                    if 1 <= s_num <= len(self.slots):
                        dash_logger.info(f"⌨️  [KEY TRIGGER] Text Command Slot Close: Slot {s_num}")
                        asyncio.create_task(self.process_control_action({"action": "close_slot", "slot": s_num}))
            except Exception:
                pass
        except Exception as e:
            logger.error(f"Error processing stdin keyboard input: {e}")

    async def run(self):
        dash_logger.info("Starting Multi-Timeframe WebSocket Feed on Gate.io...")
        self.setup_stdin_listener()
        if self.telegram and self.telegram.enabled:
            self.telegram_command_task = asyncio.create_task(self._telegram_command_loop())
            dash_logger.info("Telegram read-only status channel enabled (/status, /help).")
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
                        ohlcv_15m = await self.exchange.fetch_ohlcv(self.market, "15m", limit=120)
                        df_15m = pd.DataFrame(ohlcv_15m, columns=["timestamp", "open", "high", "low", "close", "volume"])

                        self.current_price = float(df_1m["close"].iloc[-1])
                        self.last_market_data_time = time.time()
                        await self.update_account_balance()
                        await self.update_macro_gates()
                        if LIQ_ENABLED:
                            await asyncio.to_thread(self.fetch_liquidation_flow)
                        if DEPTH_GUARD_ENABLED:
                            await asyncio.to_thread(self.fetch_order_book_depth)
                        if DEPTH_BTC_ENABLED:
                            await asyncio.to_thread(self.fetch_order_book_depth_btc)
                        self.update_long_bull_regime(self.current_price)
                        self.evaluate_and_route_signals(df_1m, df_5m, df_15m)
                        await self.reconcile_active_order_status()

                    # 2. WebSocket Real-Time Ticker for Tick Exits
                    ticker = await self.exchange.watch_ticker(self.market)
                    last_price = float(ticker.get("last", 0.0) or ticker.get("close", 0.0) or self.current_price)
                    if last_price > 0:
                        self.current_price = last_price
                    # True touch for the spread guard. Gate's futures
                    # watch_ticker carries no bid/ask, and the depth ladder is
                    # integer-grouped for display (57/58 would fake a ~1.7%
                    # spread at $57). Pull the REST ticker, which has the real
                    # highest_bid/lowest_ask, every few seconds.
                    now_touch = time.time()
                    if now_touch - getattr(self, "_book_touch_fetch_ts", 0.0) >= 5.0:
                        self._book_touch_fetch_ts = now_touch
                        try:
                            rt = await self.exchange.fetch_ticker(self.market)
                            info = rt.get("info") or {}
                            bid = float(rt.get("bid")
                                        or info.get("highest_bid") or 0.0)
                            ask = float(rt.get("ask")
                                        or info.get("lowest_ask") or 0.0)
                            if bid > 0 and ask > 0 and ask >= bid:
                                self._book_best_bid = bid
                                self._book_best_ask = ask
                                self._book_touch_ts = now_touch
                        except (TypeError, ValueError):
                            pass

                    self.manage_long_bull_exits(self.current_price)
                    await self.manage_slot_exits(self.current_price)
                    self.render_terminal_dashboard()
                    await asyncio.sleep(0.5)

                except Exception as e:
                    logger.exception(f"Main loop error: {e}")
                    await asyncio.sleep(2.0)
        finally:
            if self.telegram_command_task:
                self.telegram_command_task.cancel()
                try:
                    await self.telegram_command_task
                except asyncio.CancelledError:
                    pass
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
