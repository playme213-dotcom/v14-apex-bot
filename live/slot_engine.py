"""Standalone multi-slot engine driven by strategy plugins.

The slot engine owns capital, leverage, margin budgets, stop-loss placement,
take-profits, breakeven, trailing stops, and dispatch. Files in ``strategies``
only produce signals and optional preferred exit geometry.

Run live:
    python3 slot_engine.py

Replay one year through the same engine:
    python3 bot.py --engine live/slot_engine.py --run-id plugin_engine
"""
from __future__ import annotations

import importlib.util
import getpass
import csv
import json
import math
import os
import re
import shutil
import sys
import time
import asyncio
try:
    import termios
    import tty
except ImportError:
    termios = None
    tty = None
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

import numpy as np
import pandas as pd

if __package__:
    from live.paths import REPO_ROOT, find_base_engine
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from live.paths import REPO_ROOT, find_base_engine

try:
    from live.price_reaction_tracker import PriceReactionTracker
except Exception:  # pragma: no cover - optional module
    PriceReactionTracker = None  # type: ignore

ROOT = REPO_ROOT
PKG_DIR = Path(__file__).resolve().parent
SHADOW_STRATEGY_DIR = PKG_DIR / "shadow_strategies"
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
    if PKG_DIR != ROOT:
        load_dotenv(PKG_DIR / ".env", override=False)
except Exception:
    pass
# Sub-market debug log: honours LOG_DIR so local testing works outside Vultr.
SUB_DEBUG_LOG = Path(os.getenv("LOG_DIR", str(ROOT / "logs"))) / "sub_debug.log"
BASE_ENGINE = find_base_engine()
DEFAULT_MARKET = os.getenv("MARKET", "SOL/USDT:USDT")
MARKET_SETTINGS_FILE = PKG_DIR / "strategy_pool" / "market_settings.json"
SUB_MARKET_CONFIG_FILE = PKG_DIR / "strategy_pool" / "sub_market_config.json"
SUB_MARKET_STATE_FILE = PKG_DIR / "strategy_pool" / "sub_market_slots.json"
SUB_MARKET_GOVERNOR_DIR = PKG_DIR / "strategy_pool" / "sub_market_governors"
SUB_MARKET_TRAINING_FILE = PKG_DIR / "strategy_pool" / "sub_market_training.json"
SUB_MARKET_PRIORS_FILE = PKG_DIR / "strategy_pool" / "sub_market_priors.json"
SUB_MARKET_SIDE = "short"
SHORT_ENTRY_RSI_FLOOR = 60.0
SUB_MARKET_MAX_LEVERAGE = 5.0
# MAIN book minimum leverage (ORANGE without KDJ support is the 1x exception).
MAIN_MIN_LEVERAGE = 2.0
SUB_PHASE_VIEW_TYPES = (
    ("metals", "METALS"),
    ("company", "COMPANY"),
    ("altcoins_memecoins", "ALT / MEMES"),
)
# Compact SUB sleeve book: 3 short-only slots (SUB-01..SUB-03). The shared
# 60% margin budget and 20% per-slot cap already fill at three sleeves. The
# retired swing allocation is intentionally not initialized so the operator
# sees and can trade exactly three SUB sleeves.
SUB_MARKET_SLOT_NOS = (11, 12, 13)

# Category lock for SUB sleeves: each sleeve is bound to one market category.
# Other categories can never use a locked sleeve. Order maps to SUB-01..SUB-03.
SUB_MARKET_CATEGORIES = {11: "metals", 12: "company", 13: "altcoins_memecoins"}
# Canonical symbol -> category map derived from the typed candidate pools so the
# engine can route a market to its locked sleeve.
_SUB_MARKET_CATEGORY_FOR_SYMBOL: dict[str, str] = {}
for _cat, _syms in {
    "metals": ["XAU/USDT:USDT", "XAG/USDT:USDT", "XAUT/USDT:USDT", "PAXG/USDT:USDT"],
    "company": ["SOXL/USDT:USDT", "SNDK/USDT:USDT", "SKHYNIX/USDT:USDT", "MU/USDT:USDT",
                "QQQ/USDT:USDT", "NVDA/USDT:USDT", "SOXS/USDT:USDT", "SKHY/USDT:USDT",
                "EWY/USDT:USDT", "OPENAI/USDT:USDT", "SPCX/USDT:USDT", "SPY/USDT:USDT",
                "INTC/USDT:USDT", "DRAM/USDT:USDT", "SAMSUNG/USDT:USDT", "CRCL/USDT:USDT",
                "ORCL/USDT:USDT", "AVGO/USDT:USDT", "MSTR/USDT:USDT", "COIN/USDT:USDT",
                "TSLA/USDT:USDT"],
    "altcoins_memecoins": ["ZEC/USDT:USDT", "XRP/USDT:USDT", "DOGE/USDT:USDT", "HYPE/USDT:USDT",
                           "NEAR/USDT:USDT", "ANT/USDT:USDT", "SUI/USDT:USDT", "EDEN/USDT:USDT",
                           "LINK/USDT:USDT", "LTC/USDT:USDT", "BNB/USDT:USDT", "PEPE/USDT:USDT",
                           "UNI/USDT:USDT", "BZ/USDT:USDT", "AAVE/USDT:USDT", "WLD/USDT:USDT",
                           "SNXX/USDT:USDT", "PUMP/USDT:USDT", "AVAX/USDT:USDT", "BCH/USDT:USDT",
                           "INJ/USDT:USDT", "O/USDT:USDT", "TRUMP/USDT:USDT", "ONDO/USDT:USDT",
                           "PIEVERSE/USDT:USDT", "XLM/USDT:USDT", "BTW/USDT:USDT", "TAO/USDT:USDT",
                           "TRX/USDT:USDT", "ADA/USDT:USDT", "BR/USDT:USDT", "INIT/USDT:USDT",
                           "ETC/USDT:USDT", "CL/USDT:USDT", "TIA/USDT:USDT", "WLFI/USDT:USDT",
                           "STRK/USDT:USDT"],
}.items():
    for _sym in _syms:
        _SUB_MARKET_CATEGORY_FOR_SYMBOL[str(_sym).strip().upper()] = _cat
# Pre-compaction sleeves. No new entry may lease these; an already-open row is
# restored so it can finish or be closed instead of being orphaned.
LEGACY_SUB_SLOT_NOS = (14, 15)
if not os.getenv("MARKET") and MARKET_SETTINGS_FILE.is_file():
    try:
        saved_market = str(json.loads(MARKET_SETTINGS_FILE.read_text(
            encoding="utf-8")).get("market") or "").strip()
        if saved_market:
            os.environ["MARKET"] = saved_market
    except (OSError, ValueError, AttributeError):
        pass
# This plugin is a true hedge book: long and short slots may coexist. Set the
# base safety mode before importing it so it cannot place a single wrong-side
# aggregate stop for both directions.
os.environ.setdefault("HEDGE_MODE", "true")
os.environ.setdefault("MASTER_STOP_ONLY", "false")


def _display_mode_default() -> str:
    """Textual is the default; ANSI is selected by flag or environment."""
    if os.getenv("V14_ANSI_CONSOLE", "").lower() in ("1", "true", "yes"):
        return "ansi"
    return "textual"


DISPLAY_MODE = _display_mode_default()


def _canonical_sub_market_type(value: Any) -> str:
    """Normalize configured SUB market type names, including legacy aliases."""
    key = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower())
    key = key.strip("_")
    return {
        "metal": "metals",
        "metals": "metals",
        "company": "company",
        "companies": "company",
        "altcoin": "altcoins_memecoins",
        "altcoins": "altcoins_memecoins",
        "altcoin_memes": "altcoins_memecoins",
        "altcoins_memes": "altcoins_memecoins",
        "altcoin_memecoins": "altcoins_memecoins",
        "altcoins_memecoin": "altcoins_memecoins",
        "altcoins_memecoins": "altcoins_memecoins",
    }.get(key, key)


def _sub_market_pool_symbols(value: Any) -> list[str]:
    """Extract unique upper-case symbols from a pool or typed config value."""
    raw: list[Any] = []
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    elif isinstance(value, dict):
        for key in ("market", "symbol"):
            if value.get(key):
                raw.append(value[key])
        for key in ("markets", "symbols"):
            extra = value.get(key)
            if isinstance(extra, (list, tuple, set)):
                raw.extend(extra)
            elif isinstance(extra, str) and extra.strip():
                raw.append(extra)
    out: list[str] = []
    for symbol in raw:
        clean = str(symbol or "").strip().upper()
        if clean and clean not in out:
            out.append(clean)
    return out

# Full-year replay through this plugin engine validated this hold, risk and
# exit geometry against the canonical four-strategy core:
#   +213.72% return, 73.09% WR, 3.428 PF, 9.72% max drawdown.
# Keep these as defaults only for the standalone slot engine; the base engine's
# published baseline remains reproducible with its own defaults.
SLOT_ENGINE_DEFAULTS = {
    "MAX_TRADE_RISK_PCT": "1.75",
    "MAX_COMBINED_RISK_PCT": "5.5",
    "MAX_PORTFOLIO_NOTIONAL_PCT": "5.0",
    # One slot owns exactly 1/5 of the 5x account book = 1x equity notional.
    "MAX_SLOT_NOTIONAL_PCT": "1.0",
}
for _name, _value in SLOT_ENGINE_DEFAULTS.items():
    os.environ.setdefault(_name, _value)

# Volume is journaled as a ratio to the trailing 20-candle average. A near-empty
# baseline can otherwise turn one spike into a 50-100x reading that dominates a
# Governor cell's average, so cap the ratio at a sane multiple.
VOLUME_RATIO_CAP = max(0.0, float(os.getenv("VOLUME_RATIO_CAP", "5.0") or 5.0))

# The bot's doctrine is short/bear priority. Full-year SOL replay shows the
# SR short book is the edge while the long half is a net drag, so SR long
# setups are skipped unless the operator explicitly opts in.
SR_LONG_SIDE_ENABLED = os.getenv("SR_LONG_SIDE_ENABLED", "false").lower() in (
    "1", "true", "yes", "on")


def sr_long_side_blocked(strat_key: str, direction: str) -> bool:
    """True when an SR-family long setup must be skipped."""
    return (str(direction or "").lower() == "long"
            and not SR_LONG_SIDE_ENABLED
            and str(strat_key or "").upper().startswith("SR_"))


def _load_base_module():
    os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))
    spec = importlib.util.spec_from_file_location("v14_slot_engine_base", BASE_ENGINE)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load base engine: {BASE_ENGINE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ENGINE = _load_base_module()
logger = ENGINE.logger
dash_logger = ENGINE.dash_logger


def _minimum_entry_sl_pct() -> float:
    """Return the configured minimum SL/TP1 movement as a percentage."""
    return max(
        0.0,
        float(getattr(ENGINE, "ENTRY_MIN_SL_PCT", 0.05) or 0.0) * 100.0,
    )


def _resolve_fixed_sl_pct(config: Mapping[str, Any] | None = None) -> float:
    """Env override wins; otherwise use master params SL/TP1 percentage."""
    raw_env = os.getenv("ENTRY_FIXED_SL_PCT")
    if raw_env is not None and str(raw_env).strip() != "":
        raw: Any = raw_env
    else:
        cfg = config if isinstance(config, Mapping) else {}
        raw = cfg.get("entry_min_sl_pct", 5.0)
    try:
        return max(0.0, min(25.0, float(raw)))
    except (TypeError, ValueError):
        return 5.0


def _enforced_sl_tp_pct(sl_pct: float, tp_pct: float,
                        *, max_sl_pct: float | None = None) -> tuple[float, float]:
    """Apply the 5% SL floor and the never-worse-than-1:1 TP1 floor."""
    floor = _minimum_entry_sl_pct()
    sl = max(float(sl_pct or 0.0), floor)
    if max_sl_pct is not None:
        ceiling = max(floor, float(max_sl_pct or 0.0))
        sl = min(ceiling, sl)
    tp = max(float(tp_pct or 0.0), sl, floor)
    return sl, tp


def _sub_market_geometry(cfg: Mapping[str, Any], *,
                         base_sl_pct: float | None = None,
                         base_tp_pct: float | None = None,
                         atr_pct: float = 0.0) -> tuple[float, float]:
    """Resolve the canonical SUB SL/TP1 percentages for the live and paper paths."""
    cfg = cfg if isinstance(cfg, Mapping) else {}
    base_sl = float(cfg.get("sl_pct", 2.0) if base_sl_pct is None
                    else base_sl_pct) or 2.0
    base_tp = float(cfg.get("tp_pct", 4.0) if base_tp_pct is None
                    else base_tp_pct) or 4.0
    floor = _minimum_entry_sl_pct()
    sl = max(0.01, base_sl)
    vol_guard = str(cfg.get("volatility_guard", True)).strip().lower() not in (
        "0", "false", "no", "off", "")
    if vol_guard and atr_pct > 0:
        sl = max(sl, atr_pct * float(
            cfg.get("atr_sl_mult", 1.5) or 1.5) * 100.0)
    sl = min(max(floor, float(cfg.get("max_sl_pct", 6.0) or 6.0)),
             max(sl, floor))
    if floor > 0:
        tp = max(base_tp, floor, sl)
    else:
        tp = max(sl, sl * base_tp / max(base_sl, 1e-9))
    return sl, tp


def _sub_market_leverage_cap(cfg: Mapping[str, Any]) -> int:
    """Hard-cap the SUB short leverage ceiling at 5x."""
    cfg = cfg if isinstance(cfg, Mapping) else {}
    try:
        requested = int(float(cfg.get("leverage", 5) or 5))
    except (TypeError, ValueError):
        requested = 5
    return max(1, min(int(SUB_MARKET_MAX_LEVERAGE), requested))

# --- Honest live fee model -------------------------------------------------
# The base engine assumes a maker (limit) entry at MAKER_FEE_PCT and a taker
# exit. Every live order path here (Swing entry/TP1/close, sub-market
# entry/TP1/close) submits ``create_order(..., "market", ...)``, so the real
# entry is a TAKER fill. Charging the maker rate on entry understates cost and
# inflates every PnL, CAPITAL and BROKER number the board shows.
# Default: market entries pay the taker rate. Set LIVE_MAKER_ENTRY=true only if
# post-only/limit entries are actually implemented on the live order path.
LIVE_MAKER_ENTRY = os.getenv("LIVE_MAKER_ENTRY", "false").lower() in (
    "1", "true", "yes", "on")
if not LIVE_MAKER_ENTRY:
    ENGINE.MAKER_FEE_PCT = float(ENGINE.TAKER_FEE_PCT)
    logger.info("live fee model: market entry, charging taker on entry "
                "(maker=taker=%.5f)", ENGINE.TAKER_FEE_PCT)

from live.strategy_api import Signal, StrategyMeta  # noqa: E402
from live.strategy_loader import discover_strategies  # noqa: E402
from live import bottom_detector  # noqa: E402
from live import governor as governor_mod  # noqa: E402
from live.governor import Governor  # noqa: E402
from live import sub_market_training as sub_training  # noqa: E402
from live.rust_accel import market_features as _market_features  # noqa: E402
from live.timeframe_features import traffic_kdj_context, traffic_atr_spike_context, TF_SECONDS  # noqa: E402
from live.learning import (TradeJournal, TradeRecord, trade_quality,  # noqa: E402
                           rebuild_governor, journal_path_for,
                           fair_sample_rows)


def _env_set(name: str) -> Optional[set[str]]:
    raw = os.getenv(name)
    if raw is None:
        return None
    return {item.strip() for item in raw.split(",") if item.strip()}


def _profile_from_plugin(meta: StrategyMeta, base_profile):
    """Copy only strategy-owned fields into the engine profile.

    The strategy supplies identity, tier/weight, its locked timeframe, its TP1/TP2
    reward multiples, and its time stop. Breakeven, trailing and stop distance
    stay engine-owned and are resolved on the slot.
    """
    return base_profile(
        key=meta.key,
        name=meta.name,
        tier=meta.tier,
        weight=meta.weight,
        tp1_r=meta.tp1_r,
        tp2_r=meta.tp2_r,
        time_stop_min=meta.time_stop_min,
        win_rate=meta.win_rate,
        max_dd=meta.max_dd,
        domain=meta.description,
        timeframe=meta.timeframe,
    )


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return float(default)


class PluginSlotEngine(ENGINE.V14MultiSlotPortfolioEngine):
    """Validated slot engine with a plugin-owned strategy pool."""

    # The v14.10 beta treats the directional vote/gate as the only hard entry
    # rule, so the replay harness must not pre-filter on the macro flag.
    VOTE_ONLY_ENTRIES = True
    # Live permission is owned solely by the phase traffic light. Inherited
    # RSI/macro/Supertrend/VWAP/RVOL/conviction rules stay advisory here.
    traffic_gate_owned = True

    def __init__(self, plugin_dir: Optional[str] = None):
        self.plugin_dir = Path(plugin_dir).resolve() if plugin_dir else None
        self.plugin_strategies = discover_strategies(plugin_dir)
        # SR trainers live in a separate shadow folder; they feed the shadow
        # book but are never dispatched live.
        for key, plugin in discover_strategies(SHADOW_STRATEGY_DIR).items():
            self.plugin_strategies.setdefault(key, plugin)
        if not self.plugin_strategies:
            raise RuntimeError("no strategy plugins discovered")
        super().__init__()
        self._strategy_menu_digits = ""
        self._strategy_menu_digit_handle = None
        self._strategy_menu_digit_delay = 0.35
        self._install_plugin_pool()
        self._selection_scope = self._launch_selection()
        stats_path = os.getenv("STATS_FILE")
        if stats_path:
            self.stats_file = stats_path
            self.load_statistics()
            self._enforce_launch_selection()
            self._force_price_reaction_active()
        self._enforce_strategy_cap()
        self._force_price_reaction_active()
        self._init_governor()
        self._init_slot_switches()
        self._init_shared_slots()
        self._init_beta_exits()
        self._init_shadow_book()
        self.copier_shadow_test_mode = False
        self._copier_test_previous_sandbox = None
        self._shadow_test_copy_id = None
        self._shadow_test_copy_open = False
        # Preserve the operator's live mode across a temporary no-history
        # market switch so returning to a trained main market can resume live.
        self._pre_switch_live = False
        self._init_telemetry()
        # Sub-market scanner / sniper state.
        self.sub_market_scan: dict[str, dict] = {}
        self.sub_market_scan_ts: float = 0.0
        self.sub_market_last_exit: dict[str, float] = {}
        self.sub_market_phase_state: dict[str, str] = {}
        self._phase_sequence_state_file = Path(
            os.getenv("V14_PHASE_SEQUENCE_STATE_PATH")
            or (self._market_data_dir / "phase_sequences.json")
        )
        self._phase_sequences = self._load_phase_sequences()
        self._sub_market_governors: dict[str, Governor] = {}
        # Sub-market feature lookup table: one computed feature set per market
        # per scan cycle (TTL = scan_interval_sec). Every consumer (scoring,
        # phase confirm, traffic light, entry timing, exit logic) reads from
        # this table instead of recomputing, which removes redundant
        # fetch/compute and eliminates drift between two computations of the
        # same feature on the same candle.
        self._sub_feature_lookup: dict[str, dict] = {}
        self._sub_feature_lookup_ts: float = 0.0
        # Live-market position lookup table: one exchange-sourced snapshot per
        # market|side per scan (the single source of truth for what is really
        # open on Gate.io), plus a persistent closed-trade table holding the
        # real exit price and realized PnL so an exchange-side stop or manual
        # close is booked accurately instead of silently as $0.
        self._live_market_positions: dict[str, dict] = {}
        self._live_market_closes: dict[str, dict] = {}
        try:
            self._live_market_lookup_path = Path(
                os.getenv("V14_LIVE_MARKET_LOOKUP_PATH")
                or (self._market_data_dir / "live_market_lookup.json"))
        except Exception:
            self._live_market_lookup_path = None
        self._load_live_market_lookup()
        # Price reaction tracking for realtime entry confirmation/filter.
        self._price_reaction: Optional[PriceReactionTracker] = None
        if PriceReactionTracker is not None:
            self._price_reaction = PriceReactionTracker()
        # Per-SUB-market price-reaction trackers (lazy, market-keyed). Each
        # loads a market-specific map; SUB markets without a map stay neutral
        # (SOL zones are never reused for unrelated SUB prices).
        self._sub_price_reaction_trackers: dict[str, PriceReactionTracker] = {}
        self._last_price_ts: float = 0.0
        # Daily PnL stop: once realized PnL for the UTC day hits the target
        # (pct of account equity), block NEW entries for the rest of the day.
        # Open positions can still be managed/closed. Resets at UTC day change.
        self.daily_pnl_date: str = ""
        self.daily_realized_pnl: float = 0.0
        try:
            self.daily_pnl_target_pct = float(
                os.getenv("DAILY_PNL_TARGET_PCT", "1.0") or 1.0)
        except ValueError:
            self.daily_pnl_target_pct = 1.0
        self.daily_pnl_stop_enabled = os.getenv(
            "DAILY_PNL_STOP_ENABLED", "1").lower() in ("1", "true", "yes", "on")
        # Once set, prevents re-closing all positions multiple times in one day.
        self.daily_pnl_stop_active: bool = False
        try:
            self.daily_pnl_trail_pct = float(
                os.getenv("DAILY_PNL_TRAIL_PCT", "0.5") or 0.5)
        except ValueError:
            self.daily_pnl_trail_pct = 0.5
        # Daily profit guard (Phase 1): once any closed trade that day is a win
        # <= DAILY_PNL_STOP_PCT of current equity, flag daily_rest and close the
        # remaining main + sub trades after the current bar; rest for the
        # remaining UTC hours and resume next day.
        try:
            self.daily_pnl_stop_pct = float(
                os.getenv("DAILY_PNL_STOP_PCT", "1.0") or 1.0)
        except ValueError:
            self.daily_pnl_stop_pct = 1.0
        self.daily_pnl_rest: bool = False
        self.daily_pnl_rest_date: str = ""
        # Daily PnL carryover: unmet daily target % rolls to next day.
        self.daily_pnl_carryover_pct = 0.0
        try:
            self.daily_pnl_carryover_enabled = bool(
                cfg.get("daily_pnl_carryover_enabled", True))
        except Exception:
            self.daily_pnl_carryover_enabled = True
        self._sub_training_store = None
        self._sub_training_tasks: dict[str, asyncio.Task] = {}
        self._sub_universal_priors = None
        # Sub-market dedicated slots (3 slots, shared remaining margin with main).
        self.sub_market_slots: dict[int, dict] = {}
        self.sub_market_roll_seq = 0
        self._init_sub_market_slots()
        try:
            self._record_data_counts()
        except Exception:
            pass


    # ------------------------------------------------------------------
    # Sub-market dedicated slots (3 slots, shared remaining margin)
    # ------------------------------------------------------------------
    @staticmethod
    def _sub_slot_name(slot_no: int) -> str:
        """Operator-facing sleeve name: internal 11-13 -> category name.

        SUB-01..SUB-03 are retired; each sleeve now shows its locked category
        (metals / company / altcoins_memecoins) so the operator knows which
        sleeve belongs to which category lock.
        """
        return str(SUB_MARKET_CATEGORIES.get(int(slot_no), f"SUB-{int(slot_no) - 10}"))

    def _init_sub_market_slots(self) -> None:
        for slot_no in SUB_MARKET_SLOT_NOS:
            self.sub_market_slots[slot_no] = {
                'slot_no': slot_no, 'market': '', 'category': '', 'side': SUB_MARKET_SIDE,
                'entry_price': 0.0, 'size': 0.0, 'notional': 0.0,
                'unrealized_pnl': 0.0, 'status': 'empty',
                'opened_at': 0.0, 'sl_price': 0.0,
                'tp_price': 0.0, 'tp2_price': 0.0, 'leverage': 0,
                'entry_lev': 0.0, 'entry_cap': 0.0, 'market_leverage': 0.0,
                'scale_stage': 0,
                'phase': '', 'bias': '',
                'be_price': 0.0, 'be_active': False,
                'order_id': None, 'stop_order_id': None, 'tp_order_id': None,
                'contract_size': 1.0, 'sl_pct': 0.0, 'last_score': 0.0,
                'strategy': '', 'signal': '', 'entry_type': '',
                'signal_proximity': 0.0,
                'entry_timing': '', 'timing_reason': '',
                'initial_sl_price': 0.0, 'risk_per_unit': 0.0,
                'entry_margin': 0.0, 'budget_pct': 0.0,
                'slot_margin_pct': 0.0,
                'entry_atr_pct': 0.0, 'entry_rsi': 0.0,
                'entry_supertrend': 0.0, 'entry_volume_ratio': 0.0,
                'governor_cell': '', 'governor_level': 0,
                'governor_leverage': 0, 'governor_size_mult': 1.0,
                'governor_wr': 0.0, 'governor_trades': 0,
                'governor_source': '', 'governor_market': '',
                'governor_base_leverage': 0.0,
                'vote_leverage_at_entry': 0.0,
                'vote_leverage_peak': 0.0,
                'vote_base_notional': 0.0,
                'vote_governor_leverage': 0.0,
                'vote_budget_at_entry': 0.0,
                'vote_budget_peak': 0.0,
                'last_vote_resize_at': 0.0,
                'tp_pct': 0.0, 'tp2_pct': 0.0,
                'ladder_rungs': [], 'ladder_total_chunks': 0,
                'ladder_max_chunks': 0, 'ladder_chunk_index': 0,
                'ladder_lower_band': 0.0, 'ladder_upper_band': 0.0,
                'ladder_anchor_price': 0.0,
                'paper': False, 'exit_reason': '', 'roll_id': '',
            }
        self._load_sub_market_slots()
        self._restore_daily_pnl_state()

    def _restore_daily_pnl_state(self) -> None:
        """Restore daily PnL + carryover across restarts and roll the unmet
        target forward when the UTC day changed while the bot was down.

        Rule: 1% per day; if the day's target is not gained, the shortfall is
        added to the next day's target (cumulative, linear — never compounded).
        """
        try:
            stats_path = (getattr(self, "stats_file", None)
                          or os.getenv("STATS_FILE", ""))
            if not stats_path or not os.path.exists(stats_path):
                self.daily_pnl_date = ENGINE.time.strftime(
                    "%Y-%m-%d", ENGINE.time.gmtime())
                return
            with open(stats_path, "r") as f:
                data = json.load(f)
            today = ENGINE.time.strftime("%Y-%m-%d", ENGINE.time.gmtime())
            saved_date = str(data.get("daily_pnl_date", "") or "")
            saved_realized = float(data.get("daily_realized_pnl", 0.0) or 0.0)
            saved_carry = float(
                data.get("daily_pnl_carryover_pct", 0.0) or 0.0)
            if saved_date and saved_date != today:
                equity = float(data.get("start_equity", 0.0) or 0.0)
                if equity <= 0:
                    equity = self._equity()
                if equity > 0 and bool(getattr(
                        self, "daily_pnl_carryover_enabled", True)):
                    target_pct = (float(self.daily_pnl_target_pct)
                                  + max(0.0, saved_carry))
                    target_usd = equity * target_pct / 100.0
                    unmet = max(0.0, target_usd - saved_realized)
                    self.daily_pnl_carryover_pct = round(
                        unmet / equity * 100.0, 4)
                    ENGINE.trace(
                        "daily_pnl_carryover",
                        unmet_usd=round(unmet, 4),
                        carry_pct=self.daily_pnl_carryover_pct,
                        new_carryover_pct=self.daily_pnl_carryover_pct,
                        restored_at_startup=True,
                    )
                else:
                    self.daily_pnl_carryover_pct = max(0.0, saved_carry)
                self.daily_pnl_date = today
                self.daily_realized_pnl = 0.0
            elif saved_date == today:
                self.daily_pnl_carryover_pct = max(0.0, saved_carry)
                self.daily_pnl_date = today
                self.daily_realized_pnl = saved_realized
            else:
                self.daily_pnl_carryover_pct = max(0.0, saved_carry)
                self.daily_pnl_date = today
        except Exception:
            try:
                self.daily_pnl_date = ENGINE.time.strftime(
                    "%Y-%m-%d", ENGINE.time.gmtime())
            except Exception:
                pass

    def _load_sub_market_slots(self) -> None:
        """Restore sleeve bookkeeping so a restart can reconcile live orders."""
        try:
            if not SUB_MARKET_STATE_FILE.is_file():
                return
            saved = json.loads(SUB_MARKET_STATE_FILE.read_text(encoding="utf-8"))
            slots = saved.get("slots") if isinstance(saved, dict) else None
            if not isinstance(slots, dict):
                return
            adopted = False
            for key, row in slots.items():
                try:
                    slot_no = int(key)
                except (TypeError, ValueError):
                    continue
                slot = self.sub_market_slots.get(slot_no)
                if not isinstance(row, dict):
                    continue
                if not isinstance(slot, dict):
                    if (slot_no not in LEGACY_SUB_SLOT_NOS
                            or str(row.get("status") or "") != "open"):
                        continue
                    slot = dict(self.sub_market_slots[SUB_MARKET_SLOT_NOS[0]])
                    slot["slot_no"] = slot_no
                    self.sub_market_slots[slot_no] = slot
                slot.update({k: row.get(k, slot.get(k)) for k in slot})
                _side = str(slot.get('side') or SUB_MARKET_SIDE).strip().lower()
                slot['side'] = _side if _side in ('long', 'short') else SUB_MARKET_SIDE
                if not isinstance(slot.get("ladder_rungs"), list):
                    slot["ladder_rungs"] = []
                if slot.get('status') == 'open':
                    actual_lev = float(
                        slot.get('entry_lev') or slot.get('leverage') or 1.0)
                    if not math.isfinite(actual_lev) or actual_lev <= 0:
                        actual_lev = 1.0
                    saved_stage = int(slot.get('scale_stage') or 0)
                    slot['entry_lev'] = round(actual_lev, 4)
                    saved_cap = float(
                        slot.get('entry_cap') or slot.get('governor_leverage')
                        or actual_lev)
                    if actual_lev > SUB_MARKET_MAX_LEVERAGE + 1e-9:
                        # Never enlarge a legacy over-cap position. Freeze it
                        # at its recorded size and prevent further scaling.
                        saved_stage = 2
                        slot['entry_cap'] = round(actual_lev, 4)
                    else:
                        slot['entry_cap'] = round(max(
                            actual_lev,
                            min(SUB_MARKET_MAX_LEVERAGE, saved_cap)), 4)
                    slot['market_leverage'] = round(float(
                        slot.get('market_leverage') or actual_lev or 1.0), 4)
                    # Legacy rows predate the 1x probe and must never be scaled
                    # a second time after a restart.
                    if saved_stage == 1 and actual_lev > 1.0 + 1e-9:
                        saved_stage = 2
                    slot['scale_stage'] = saved_stage if saved_stage in (1, 2) else 2
                    if self._adopt_legacy_sub_ladder_state(slot):
                        adopted = True
                elif slot.get('status') == 'empty':
                    slot['entry_lev'] = 0.0
                    slot['entry_cap'] = 0.0
                    slot['market_leverage'] = 0.0
                    slot['scale_stage'] = 0
            if adopted:
                self._save_sub_market_slots()
            highest = 0
            for slot in self.sub_market_slots.values():
                roll_id = str(slot.get("roll_id") or "")
                if roll_id.startswith("R") and roll_id[1:].isdigit():
                    highest = max(highest, int(roll_id[1:]))
            self.sub_market_roll_seq = max(
                int(getattr(self, "sub_market_roll_seq", 0) or 0), highest)
        except (OSError, ValueError):
            logger.warning("Could not restore sub-market sleeve state")

    def _save_sub_market_slots(self) -> None:
        """Persist sleeve state atomically; best-effort and never fatal."""
        try:
            SUB_MARKET_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = SUB_MARKET_STATE_FILE.with_suffix(".json.tmp")
            payload = {"schema": "vultr.sub-market-slots.v1",
                       "slots": {str(n): dict(s)
                                 for n, s in sorted(self.sub_market_slots.items())}}
            tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, SUB_MARKET_STATE_FILE)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Sub-market live-trade lookup: same exchange-order-id ledger used by
    # main slots, extended to sleeves 11-13 (including ladder chunks) so
    # every open trade is recognizable across restarts.
    # ------------------------------------------------------------------
    def _record_sub_live_trade(self, slot: dict) -> bool:
        """Insert/update the trade-lookup record for an open sub sleeve."""
        market = str(slot.get("market", "") or "")
        if (not market or slot.get("paper")
                or str(slot.get("status", "")) != "open"):
            return False
        slot_no = int(slot.get("slot_no", 0) or 0)
        record = {
            "kind": "sub",
            "slot_no": slot_no,
            "market": market,
            "side": str(slot.get("side", SUB_MARKET_SIDE)
                        or SUB_MARKET_SIDE).lower(),
            "entry_price": float(slot.get("entry_price", 0.0) or 0.0),
            "size": float(slot.get("size", 0.0) or 0.0),
            "opened_at": float(slot.get("opened_at", time.time()) or time.time()),
            "strat_key": str(slot.get("strategy", "") or ""),
        }
        order_ids = []
        primary = str(slot.get("order_id") or "")
        if primary:
            order_ids.append(primary)
        for rung in slot.get("ladder_rungs") or []:
            if not isinstance(rung, dict):
                continue
            roid = str(rung.get("order_id") or "")
            if roid and roid not in order_ids:
                order_ids.append(roid)
        if not order_ids:
            order_ids.append(f"sub-slot-{slot_no}-{market}")
        changed = False
        for oid in order_ids:
            if self._remember_trade_record(oid, record):
                changed = True
        return changed

    async def _forget_sub_live_trade(self, slot_no: int, *, market: str = "",
                                     side: str = "",
                                     verified_flat: bool = False,
                                     order_id: str = "") -> bool:
        """Clear a sub sleeve's lookup records only after the exchange
        position is confirmed flat (mirrors the main-slot rule)."""
        slot = self.sub_market_slots.get(int(slot_no)) or {}
        market = str(market or slot.get("market", "") or "")
        side = str(side or slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).lower()
        primary = str(order_id or slot.get("order_id") or "")
        keys = []
        for oid, rec in list(self._trade_lookup.items()):
            if not isinstance(rec, dict):
                continue
            if (str(rec.get("kind", "")) == "sub"
                    and int(rec.get("slot_no", 0) or 0) == int(slot_no)):
                keys.append(oid)
            elif primary and str(oid) == primary:
                keys.append(oid)
        if not keys:
            return True
        confirmed_flat = bool(verified_flat)
        if not confirmed_flat:
            for _attempt in range(4):
                try:
                    confirmed_flat = await self._is_position_flat_on_exchange(
                        market=market, side=side)
                except Exception:
                    confirmed_flat = False
                if confirmed_flat:
                    break
                await asyncio.sleep(1.0)
        if not confirmed_flat:
            ENGINE.trace("trade_keep_live_position", slot=int(slot_no),
                         order_id=primary, market=market, side=side,
                         reason="sub exchange position still open or unverifiable")
            return False
        for oid in keys:
            rec = self._trade_lookup.pop(oid, None) or {}
            ENGINE.trace("trade_forgotten", slot=int(slot_no), order_id=oid,
                         market=market, side=side,
                         entry_price=rec.get("entry_price"),
                         size=rec.get("size"))
        return True

    async def _sync_sub_market_trade_lookup_on_startup(self, positions=None) -> bool:
        """Populate the lookup for every persisted open sub sleeve, skipping
        (and clearing) sleeves whose exchange position is confirmed gone."""
        if positions is None:
            try:
                positions = await self.exchange.fetch_positions() or []
            except Exception:
                positions = None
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
        for slot_no, slot in self.sub_market_slots.items():
            if (str(slot.get("status", "")) != "open"
                    or slot.get("paper")):
                continue
            market = str(slot.get("market", "") or "")
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).lower()
            if not market:
                continue
            if positions is not None and (market.upper(), side) not in live_keys:
                for oid, rec in list(self._trade_lookup.items()):
                    if (isinstance(rec, dict)
                            and str(rec.get("kind", "")) == "sub"
                            and int(rec.get("slot_no", 0) or 0) == int(slot_no)):
                        self._trade_lookup.pop(oid, None)
                        changed = True
                continue
            if self._record_sub_live_trade(slot):
                changed = True
        return changed

    # ------------------------------------------------------------------
    # Live-market position lookup table
    # ------------------------------------------------------------------
    @staticmethod
    def _live_market_key(market: str, side: str = "") -> str:
        return f"{str(market or '').upper()}|{str(side or '').lower()}"

    def _load_live_market_lookup(self) -> None:
        path = getattr(self, "_live_market_lookup_path", None)
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return
        closes = data.get("closes") if isinstance(data, dict) else None
        if isinstance(closes, dict):
            self._live_market_closes = {
                str(k): dict(v) for k, v in closes.items()
                if isinstance(v, dict)}

    def _save_live_market_lookup(self) -> None:
        path = getattr(self, "_live_market_lookup_path", None)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = str(path) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"closes": self._live_market_closes}, handle)
            os.replace(tmp, path)
        except OSError:
            pass

    def _refresh_live_market_position_lookup(self, rows=None,
                                             totals=None) -> None:
        """Ingest one exchange ``fetch_positions`` snapshot into the table.

        The table is keyed by ``MARKET|side`` and is the live-market answer to
        "is this position really open on Gate.io right now?".
        """
        now = time.time()
        table: dict[str, dict] = {}
        for row in rows or []:
            try:
                market = str(row.get("symbol", "") or "")
                side = str(row.get("side", "") or "").lower()
                contracts = abs(float(
                    row.get("contracts", row.get("size", 0)) or 0))
                if (not market or side not in ("long", "short")
                        or contracts <= 1e-12):
                    continue
                entry = row.get("entryPrice")
                mark = row.get("markPrice")
                upnl = row.get("unrealizedPnl")
                table[self._live_market_key(market, side)] = {
                    "market": market,
                    "side": side,
                    "contracts": contracts,
                    "entry_price": (float(entry) if entry is not None
                                    else None),
                    "mark_price": (float(mark) if mark is not None else None),
                    "unrealized_pnl": (float(upnl) if upnl is not None
                                       else None),
                    "fetched_at": now,
                }
            except Exception:
                continue
        if not table and isinstance(totals, dict):
            for market, contracts in totals.items():
                try:
                    if float(contracts) <= 1e-12:
                        continue
                    table[self._live_market_key(market)] = {
                        "market": str(market),
                        "contracts": float(contracts),
                        "fetched_at": now,
                    }
                except Exception:
                    continue
        self._live_market_positions = table

    def _live_market_position_for(self, market: str,
                                  side: str = "") -> dict | None:
        rec = self._live_market_positions.get(
            self._live_market_key(market, side))
        if rec is not None:
            return rec
        return self._live_market_positions.get(self._live_market_key(market))

    @staticmethod
    def _live_close_matches(rec: dict, entry_ts: float,
                            entry_price: float) -> bool:
        try:
            first_open = float(rec.get("first_open_at") or 0.0)
            if entry_ts > 0 and first_open > 0:
                return abs(first_open - entry_ts) <= 600.0
            rec_entry = float(rec.get("entry_price") or 0.0)
            if entry_price > 0 and rec_entry > 0:
                return abs(rec_entry - entry_price) / entry_price <= 0.01
            return entry_ts <= 0 and entry_price <= 0
        except Exception:
            return False

    async def _lookup_live_market_close(self, market: str, side: str, *,
                                        entry_ts: float = 0.0,
                                        entry_price: float = 0.0,
                                        size: float = 0.0) -> dict | None:
        """Look up the real exchange close for a flattened market|side.

        Returns ``{exit_price, realized_pnl, gross_pnl, fees, closed_at,
        first_open_at, entry_price, size, source}`` from the cached table or
        Gate.io closed-position history. Used so exchange-side stops and
        manual closes book the true PnL (never $0).
        """
        market = str(market or "")
        side = str(side or "").lower()
        if not market or side not in ("long", "short"):
            return None
        key = self._live_market_key(market, side)
        cached = self._live_market_closes.get(key)
        if cached and self._live_close_matches(cached, entry_ts, entry_price):
            return dict(cached)
        exchange = getattr(self, "exchange", None)
        if exchange is None or not hasattr(exchange, "fetch_positions_history"):
            return dict(cached) if cached else None
        history = None
        for limit in (100, 50):
            try:
                history = await exchange.fetch_positions_history(
                    [market], None, limit)
                break
            except Exception:
                continue
        if history is None:
            return dict(cached) if cached else None
        best = None
        for row in history or []:
            try:
                info = row.get("info") or {}
                if str(row.get("side", "") or "").lower() != side:
                    continue
                first_open = float(row.get("timestamp") or 0.0) / 1000.0
                close_ts = float(info.get("time") or 0.0) or first_open
                if entry_ts > 0 and close_ts and close_ts < entry_ts - 5.0:
                    continue
                entry_val = (info.get("long_price") if side == "long"
                             else info.get("short_price"))
                exit_val = (info.get("short_price") if side == "long"
                            else info.get("long_price"))
                exit_price = float(exit_val) if exit_val is not None else 0.0
                if not (exit_price > 0):
                    continue
                realized = row.get("realizedPnl")
                realized = (float(realized) if realized is not None
                            else None)
                gross = info.get("pnl_pnl")
                gross = float(gross) if gross is not None else None
                fee = info.get("pnl_fee")
                fee = abs(float(fee)) if fee is not None else 0.0
                if realized is None:
                    realized = ((gross - fee) if gross is not None else 0.0)
                if gross is None:
                    gross = realized + fee
                rec = {
                    "key": key,
                    "market": market,
                    "side": side,
                    "entry_price": (float(entry_val)
                                    if entry_val is not None
                                    else entry_price),
                    "exit_price": exit_price,
                    "size": float(info.get("accum_size")
                                  or row.get("contracts") or size or 0.0),
                    "realized_pnl": realized,
                    "gross_pnl": gross,
                    "fees": fee,
                    "closed_at": close_ts,
                    "first_open_at": first_open,
                    "source": "exchange_positions_history",
                    "fetched_at": time.time(),
                }
                if entry_ts > 0 and not self._live_close_matches(
                        rec, entry_ts, entry_price):
                    continue
                if best is None or rec["closed_at"] >= best["closed_at"]:
                    best = rec
            except Exception:
                continue
        if best is None:
            return dict(cached) if cached else None
        self._live_market_closes[key] = dict(best)
        self._save_live_market_lookup()
        return best

    def sub_market_category_for_market(self, market: str) -> str:
        """Return the locked category for a market, or '' if uncategorized."""
        key = str(market or "").strip().upper()
        return _SUB_MARKET_CATEGORY_FOR_SYMBOL.get(key, "")

    def sub_market_slot_available(self, market: str | None = None):
        """Return an empty SUB slot, honoring the category lock.

        When ``market`` is given, only the sleeve locked to that market's
        category is eligible, so other categories can never use it.
        Without a market, any empty sleeve is returned (display/repair use).
        """
        wanted_category = ""
        if market:
            wanted_category = self.sub_market_category_for_market(market)
        for slot_no in SUB_MARKET_SLOT_NOS:
            slot = self.sub_market_slots.get(slot_no, {})
            if slot.get('status') != 'empty':
                continue
            if wanted_category:
                slot_category = str(SUB_MARKET_CATEGORIES.get(slot_no, ""))
                if slot_category != wanted_category:
                    continue
            return slot_no
        return None

    def swing_slot_available(self):
        for slot_no in range(16, 21):
            slot = self.sub_market_slots.get(slot_no, {})
            if slot.get('status') == 'empty':
                return slot_no
        return None

    def swing_slot_open_count(self):
        return sum(1 for s in self.sub_market_slots.values()
                   if s.get('status') == 'open' and s.get('type') == 'swing')

    def swing_slot_total_notional(self):
        total = 0.0
        for slot in self.sub_market_slots.values():
            if slot.get('status') == 'open' and slot.get('type') == 'swing':
                total += float(slot.get('notional', 0.0))
        return total

    def swing_margin_used(self) -> float:
        used = 0.0
        for slot in self.sub_market_slots.values():
            if slot.get('status') != 'open' or slot.get('type') != 'swing':
                continue
            notional = float(slot.get('notional', 0.0) or 0.0)
            leverage = max(1.0, float(slot.get('leverage', 1) or 1))
            used += notional / leverage
        return used

    def swing_budget_state(self, free_margin: float, leverage: int,
                           cfg: dict) -> dict:
        free = max(0.0, float(free_margin or 0.0))
        lev = max(1, int(leverage or 1))
        budget_pct = max(
            5.0, min(100.0, float(cfg.get("swing_budget_pct", 30.0) or 30.0)))
        slot_pct = max(
            1.0, min(100.0, float(cfg.get("swing_slot_margin_pct", 10.0) or 10.0)))
        total_budget = free * budget_pct / 100.0
        slot_budget = free * slot_pct / 100.0
        used = self.swing_margin_used()
        remaining = max(0.0, total_budget - used)
        allowed_margin = min(slot_budget, remaining)
        return {
            "free_margin": free,
            "total_budget": total_budget,
            "slot_budget": slot_budget,
            "used_margin": used,
            "remaining_margin": remaining,
            "allowed_margin": allowed_margin,
            "notional_cap": allowed_margin * lev,
            "budget_pct": budget_pct,
            "slot_margin_pct": slot_pct,
            "leverage": lev,
        }

    def sub_market_open_slot(self, slot_no, market, entry_price, size, sl_price,
                             contract_size=1.0, tp2_price=0.0, leverage=0,
                             be_price=0.0, side=SUB_MARKET_SIDE):
        slot = self.sub_market_slots.get(slot_no)
        if not slot or slot.get('status') != 'empty':
            return False
        # Category lock: a sleeve only accepts markets from its locked category.
        locked_category = str(SUB_MARKET_CATEGORIES.get(int(slot_no), ""))
        if locked_category:
            market_category = self.sub_market_category_for_market(market)
            if market_category and market_category != locked_category:
                return False
        # Duplicate position check: prevent opening the same market+side
        # in multiple sub sleeves so two sleeves never pull against each other.
        dup_market = str(market).upper()
        dup_side = str(side or SUB_MARKET_SIDE).strip().lower()
        for _s_no, _s in self.sub_market_slots.items():
            if _s_no == slot_no or _s.get('status') != 'open':
                continue
            _s_market = str(_s.get('market', '') or '').upper()
            _s_side = str(_s.get('side', SUB_MARKET_SIDE) or SUB_MARKET_SIDE).strip().lower()
            if _s_market == dup_market and _s_side == dup_side:
                _s_ep = float(_s.get('entry_price', 0.0) or 0.0)
                self.entry_dup_blocks = int(getattr(self, 'entry_dup_blocks', 0)) + 1
                trace("duplicate_position_reject", strat=_s.get('strategy', ''), side=dup_side,
                      market=_s_market, price=float(entry_price),
                      existing_entry=_s_ep,
                      reason="same market+side already open in another sub sleeve")
                dash_logger.info(
                    f"❍ [SUB] Entry Blocked: duplicate position "
                    f"({_s_market} {_s_side}) already open in SUB-{_s_no} @ ${_s_ep:.4f}.")
                return False

        contract_size = float(contract_size or 1.0)
        slot['market'] = str(market).upper()
        slot['side'] = str(side or SUB_MARKET_SIDE).strip().lower()
        slot['entry_price'] = float(entry_price)
        slot['size'] = float(size)
        slot['contract_size'] = contract_size
        slot['notional'] = round(float(entry_price) * float(size) * contract_size, 4)
        slot['unrealized_pnl'] = 0.0
        slot['status'] = 'open'
        slot['opened_at'] = time.time()
        slot['roll_id'] = f"R{int(getattr(self, 'sub_market_roll_seq', 0) or 0) + 1:04d}"
        self.sub_market_roll_seq = int(getattr(self, "sub_market_roll_seq", 0) or 0) + 1
        slot['sl_price'] = float(sl_price)
        slot['tp2_price'] = float(tp2_price or 0.0)
        slot['leverage'] = float(leverage or 0.0)
        slot['entry_lev'] = float(leverage or 0.0)
        slot['entry_cap'] = float(leverage or 0.0)
        slot['market_leverage'] = float(leverage or 0.0)
        slot['scale_stage'] = 2 if int(leverage or 0) > 1 else 1
        slot['be_price'] = float(be_price or entry_price)
        slot['be_active'] = False
        slot['exit_reason'] = ''
        self._save_sub_market_slots()
        return True

    def swing_slot_open_slot(self, slot_no, market, entry_price, size, sl_price,
                             contract_size=1.0, tp2_price=0.0, leverage=0,
                             be_price=0.0, side=SUB_MARKET_SIDE):
        """Open a swing sleeve record (slots 16-20)."""
        slot = self.sub_market_slots.get(slot_no)
        if not slot or slot.get('status') != 'empty':
            return False
        contract_size = float(contract_size or 1.0)
        slot['market'] = str(market).upper()
        slot['side'] = str(side or SUB_MARKET_SIDE).strip().lower()
        slot['entry_price'] = float(entry_price)
        slot['size'] = float(size)
        slot['contract_size'] = contract_size
        slot['notional'] = round(float(entry_price) * float(size) * contract_size, 4)
        slot['unrealized_pnl'] = 0.0
        slot['status'] = 'open'
        slot['opened_at'] = time.time()
        slot['roll_id'] = f"R{int(getattr(self, 'sub_market_roll_seq', 0) or 0) + 1:04d}"
        self.sub_market_roll_seq = int(getattr(self, "sub_market_roll_seq", 0) or 0) + 1
        slot['sl_price'] = float(sl_price)
        slot['tp2_price'] = float(tp2_price or 0.0)
        slot['leverage'] = int(leverage or 0)
        slot['be_price'] = float(be_price or entry_price)
        slot['be_active'] = False
        slot['exit_reason'] = ''
        self._save_sub_market_slots()
        return True

    def sub_market_close_slot(self, slot_no, exit_price):
        slot = self.sub_market_slots.get(slot_no)
        if not slot or slot.get('status') != 'open':
            return None
        entry = float(slot.get('entry_price', 0.0))
        size = float(slot.get('size', 0.0))
        contract_size = float(slot.get('contract_size', 1.0) or 1.0)
        side = str(slot.get('side', SUB_MARKET_SIDE) or SUB_MARKET_SIDE).lower()
        if entry > 0 and size > 0:
            if side == 'long':
                slot['unrealized_pnl'] = round(
                    (float(exit_price) - entry) * size * contract_size, 4)
            else:
                slot['unrealized_pnl'] = round(
                    (entry - float(exit_price)) * size * contract_size, 4)
        slot['status'] = 'closing'
        self._save_sub_market_slots()
        return dict(slot)

    def sub_market_slot_clear(self, slot_no):
        slot = self.sub_market_slots.get(slot_no)
        if slot:
            slot.update({'market': '', 'side': SUB_MARKET_SIDE, 'entry_price': 0.0,
                         'size': 0.0, 'notional': 0.0, 'unrealized_pnl': 0.0,
                         'status': 'empty', 'opened_at': 0.0, 'sl_price': 0.0,
                         'tp_price': 0.0, 'tp2_price': 0.0, 'leverage': 0,
                         'entry_lev': 0.0, 'entry_cap': 0.0, 'scale_stage': 0,
                         'phase': '', 'bias': '',
                         'be_price': 0.0, 'be_active': False,
                         'order_id': None, 'stop_order_id': None,
                         'tp_order_id': None,
                         'contract_size': 1.0, 'sl_pct': 0.0, 'last_score': 0.0,
                         'strategy': '', 'signal': '', 'entry_type': '',
                         'signal_proximity': 0.0,
                         'entry_timing': '', 'timing_reason': '',
                         'initial_sl_price': 0.0, 'risk_per_unit': 0.0,
                         'entry_margin': 0.0, 'budget_pct': 0.0,
                         'slot_margin_pct': 0.0,
                         'governor_base_leverage': 0.0,
                         'vote_leverage_at_entry': 0.0,
                         'vote_leverage_peak': 0.0,
                         'vote_base_notional': 0.0,
                         'vote_governor_leverage': 0.0,
                         'vote_budget_at_entry': 0.0,
                         'vote_budget_peak': 0.0,
                         'last_vote_resize_at': 0.0,
                         'tp_pct': 0.0, 'tp2_pct': 0.0,
                         'ladder_rungs': [], 'ladder_total_chunks': 0,
                         'ladder_max_chunks': 0, 'ladder_chunk_index': 0,
                         'ladder_lower_band': 0.0, 'ladder_upper_band': 0.0,
                         'ladder_anchor_price': 0.0,
                         'paper': False, 'exit_reason': '', 'roll_id': '',
                         'type': slot.get('type', 'sub'), 'tf': slot.get('tf', '1m')})
            self._save_sub_market_slots()

    def sub_market_total_notional(self):
        total = 0.0
        for slot in self.sub_market_slots.values():
            if slot.get('status') == 'open':
                total += float(slot.get('notional', 0.0))
        return total

    def sub_market_margin_used(self) -> float:
        """Return isolated margin currently occupied by open SUB sleeves."""
        used = 0.0
        for slot in self.sub_market_slots.values():
            if slot.get('status') != 'open':
                continue
            notional = float(slot.get('notional', 0.0) or 0.0)
            leverage = max(1.0, float(slot.get('leverage', 1) or 1))
            used += notional / leverage
        return used

    def sub_market_budget_state(self, free_margin: float, leverage: int,
                                cfg: dict) -> dict:
        """Size a new SUB sleeve against the shared five-sleeve budget.

        ``budget_pct`` caps the total margin consumed by all SUB sleeves, while
        ``slot_margin_pct`` keeps one market from consuming the whole budget.
        Margin already committed by open sleeves is deducted before sizing.
        """
        free = max(0.0, float(free_margin or 0.0))
        lev = max(1, int(leverage or 1))
        budget_pct = max(5.0, min(100.0, float(cfg.get("budget_pct", 60.0) or 60.0)))
        slot_pct = max(1.0, min(100.0, float(
            cfg.get("slot_margin_pct", 20.0) or 20.0)))
        total_budget = free * budget_pct / 100.0
        slot_budget = free * slot_pct / 100.0
        used = self.sub_market_margin_used()
        remaining = max(0.0, total_budget - used)
        allowed_margin = min(slot_budget, remaining)
        return {
            "free_margin": free,
            "total_budget": total_budget,
            "slot_budget": slot_budget,
            "used_margin": used,
            "remaining_margin": remaining,
            "allowed_margin": allowed_margin,
            "notional_cap": allowed_margin * lev,
            "budget_pct": budget_pct,
            "slot_margin_pct": slot_pct,
            "leverage": lev,
        }

    async def _maybe_free_sub_budget(self, need_usd: float) -> float:
        """Free SUB sleeve margin for a MAIN entry when free margin is short.

        Decision: close a PROFITABLE (positive-PnL) SUB sleeve first to bank the
        profit and release margin; if none is in profit, close the WORST
        (most negative) losing sleeve to cut the bleed. Swing sleeves are never
        touched. Returns the margin reclaimed (USD). Live-only; the MAIN entry
        path calls this from allocate_and_enter.
        """
        need = float(need_usd or 0.0)
        if need <= 0:
            return 0.0
        base_lev = max(float(getattr(self, "base_leverage", 5.0) or 5.0), 1.0)
        candidates = []
        for slot_no, slot in list((self.sub_market_slots or {}).items()):
            try:
                if slot.get("status") != "open":
                    continue
                if bool(slot.get("paper", False)):
                    continue
                if str(slot.get("type", "sub") or "sub") == "swing":
                    continue
                notional = float(slot.get("notional", 0.0) or 0.0)
                budget_margin = float(slot.get("entry_margin", 0.0) or 0.0)
                if budget_margin <= 0 and notional > 0:
                    lev = max(1.0, float(slot.get("leverage", 1) or 1.0))
                    budget_margin = notional / lev
                # Exchange posts at base_leverage isolated, so that is the
                # collateral actually returned to free margin on close.
                exchange_margin = (notional / base_lev
                                   if notional > 0 else budget_margin)
                if exchange_margin <= 0 and budget_margin <= 0:
                    continue
                pnl = float(slot.get("unrealized_pnl", 0.0) or 0.0)
                candidates.append(
                    (int(slot_no), exchange_margin, budget_margin, pnl))
            except (TypeError, ValueError):
                continue
        if not candidates:
            return 0.0
        winners = [c for c in candidates if c[3] > 0.0]
        if winners:
            slot_no, exchange_margin, budget_margin, pnl = max(
                winners, key=lambda c: c[3])
            decision = "POSITIVE"
        else:
            slot_no, exchange_margin, budget_margin, pnl = min(
                candidates, key=lambda c: c[3])
            decision = "NEGATIVE"
        # _close_sub_market_slot clears the live dictionary entry in place, so
        # retain an immutable snapshot for the fallback accounting path.
        slot = dict(self.sub_market_slots.get(slot_no) or {})
        market = str(slot.get("market", "") or "")
        entry = float(slot.get("entry_price", 0.0) or 0.0)
        exit_price = entry
        try:
            if self.exchange is not None and market:
                ticker = await self.exchange.fetch_ticker(market)
                exit_price = float(
                    (ticker or {}).get("last")
                    or (ticker or {}).get("close") or entry)
        except Exception:
            exit_price = entry
        before_free = float(getattr(self, "free_margin", 0.0) or 0.0)
        try:
            closed = await self._close_sub_market_slot(
                slot_no, f"MAIN_BUDGET_{decision}", exit_price)
        except Exception as exc:
            ENGINE.logger.debug("MAIN budget SUB release failed: %s", exc)
            return 0.0
        if not closed:
            return 0.0

        # The exchange balance is authoritative after the real close. Fall back
        # to collateral + realized PnL - round-trip fees only if refresh fails.
        refreshed = None
        try:
            balance = await self.exchange.fetch_balance({"settle": self.settle})
            account = balance.get(str(self.settle).upper()) or {}
            refreshed = float(account.get("free"))
        except Exception:
            refreshed = None
        if refreshed is not None and math.isfinite(refreshed):
            self.free_margin = max(0.0, refreshed)
            balance_delta = self.free_margin - before_free
            freed = max(0.0, balance_delta)
        else:
            size = float(slot.get("size", 0.0) or 0.0)
            contract_size = float(slot.get("contract_size", 1.0) or 1.0)
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).lower()
            gross = ((entry - exit_price) if side == "short"
                     else (exit_price - entry)) * size * contract_size
            fees = (entry * size * contract_size * float(ENGINE.MAKER_FEE_PCT)
                    + exit_price * size * contract_size
                    * float(ENGINE.TAKER_FEE_PCT))
            # Preserve signed net balance movement. A losing close can release
            # less than the collateral it returns, and must not overstate cash.
            balance_delta = float(exchange_margin) + gross - fees
            self.free_margin = max(0.0, before_free + balance_delta)
            freed = max(0.0, balance_delta)
        dash_logger.info(
            "[MAIN BUDGET] closed SUB-%02d %s (%s pnl $%+.2f) -> "
            "reclaimed $%.2f free margin (budget $%.2f)",
            slot_no, market, decision, pnl, freed, budget_margin)
        return float(freed)

    def sub_market_open_count(self):
        return sum(1 for s in self.sub_market_slots.values()
                   if s.get('status') == 'open')

    @staticmethod
    def _sub_direction_mode(cfg: dict | None = None) -> str:
        """Return the operator's SUB direction mode: short, long, or both."""
        value = str((cfg or {}).get("direction_mode", "short") or "short")
        return governor_mod.normalize_direction_mode(value, "short")

    @classmethod
    def _sub_allowed_sides(cls, cfg: dict | None = None) -> tuple[str, ...]:
        mode = cls._sub_direction_mode(cfg)
        if mode == "long":
            return ("long",)
        if mode == "both":
            return ("short", "long")
        return ("short",)

    @classmethod
    def _sub_side_allowed(cls, cfg: dict | None, side: str) -> bool:
        return str(side or "").strip().lower() in cls._sub_allowed_sides(cfg)

    @classmethod
    def _sub_side_info(cls, info: dict | None, side: str,
                       min_score: float = 45.0) -> dict:
        row = dict(info or {})
        side = str(side or SUB_MARKET_SIDE).strip().lower()
        if side not in ("long", "short"):
            side = SUB_MARKET_SIDE
        side_views = row.get("side_views")
        if isinstance(side_views, dict) and isinstance(side_views.get(side), dict):
            for key in tuple(k for k in row if str(k).startswith("traffic_")):
                row.pop(key, None)
            row.update(dict(side_views[side]))
        row["side"] = side
        directional_score = row.get(
            "long_score" if side == "long" else "short_score")
        if directional_score is not None:
            row["score"] = float(directional_score or 0.0)
        phase = str(row.get("phase") or "").strip().upper()
        bias = str(row.get("bias") or "").strip().upper()
        want_bias = "BULLISH" if side == "long" else "BEARISH"
        wanted_phases = (("BULL", "WEAK BULL") if side == "long"
                         else ("BEAR", "WEAK BEAR"))
        phase_matches = phase in wanted_phases or (
            side == "long" and phase == "BULLISH") or (
            side == "short" and phase == "BEARISH")
        if not phase_matches or (bias and bias != want_bias):
            phase, bias = cls._scan_phase_for_side(row, min_score, side)
        else:
            phase, bias = phase, want_bias
        row["phase"] = phase
        row["bias"] = bias
        return row

    # ------------------------------------------------------------------
    # Sub-market scanner / bearish-trend sniper
    # ------------------------------------------------------------------
    @staticmethod
    def _bearish_score(df: pd.DataFrame) -> tuple[float, dict]:
        """Score a 1h dataframe for bearish-trend strength (0-100, higher = more bearish)."""
        breakdown: dict = {"rsi": 0.0, "st": 0, "ema": 0, "adx": 0.0, "drop": 0.0}
        if df is None or len(df) < 30:
            return 0.0, breakdown
        d = df.iloc[:-1]
        c = d["close"].astype(float)
        h = d["high"].astype(float)
        l = d["low"].astype(float)
        n = len(c)
        rsi_val, st_dir, ema_val, adx_val, _atr_val = _market_features(
            h.to_numpy(dtype=np.float64, copy=False),
            l.to_numpy(dtype=np.float64, copy=False),
            c.to_numpy(dtype=np.float64, copy=False))
        breakdown["rsi"] = round(rsi_val, 2)
        rsi_score = 0.0
        if rsi_val < 50:
            rsi_score = (50 - rsi_val) / 50 * 30
        breakdown["st"] = int(st_dir)
        st_score = 25.0 if st_dir < 0 else 0.0
        breakdown["ema"] = 1 if float(c.iloc[-1]) < ema_val else 0
        ema_score = 15.0 if float(c.iloc[-1]) < ema_val else 0.0
        breakdown["adx"] = round(adx_val, 2)
        adx_score = min(adx_val, 30.0) if adx_val >= 20 else 0.0
        # Recent close-to-close drop (10 bars)
        drop_pct = 0.0
        if n >= 11:
            drop_pct = (float(c.iloc[-11]) - float(c.iloc[-1])) / float(c.iloc[-11]) * 100.0
        breakdown["drop"] = round(drop_pct, 3)
        drop_score = min(max(drop_pct, 0.0), 10.0)

        # Peak rejection: price near recent high but rolling over bearishly.
        # Catches altcoins that just topped out and are starting to decline.
        peak_score = 0.0
        peak_reject = False
        if n >= 20:
            recent_high = float(h.tail(20).max())
            recent_high_idx = int(h.tail(20).idxmax())
            bars_since_high = n - 1 - recent_high_idx
            dist_from_high = (recent_high - float(c.iloc[-1])) / recent_high * 100.0
            # Within 5% of recent high AND peaked within last 5 bars AND
            # last completed candle is bearish (close < open)
            o = d["open"].astype(float)
            last_bearish = float(c.iloc[-1]) < float(o.iloc[-1])
            if (0.0 <= dist_from_high <= 5.0 and bars_since_high <= 5
                    and last_bearish):
                peak_reject = True
                peak_score = 15.0
            breakdown["peak_dist_pct"] = round(dist_from_high, 2)
            breakdown["bars_since_high"] = bars_since_high
            breakdown["peak_reject"] = peak_reject

        score = rsi_score + st_score + ema_score + adx_score + drop_score + peak_score
        return round(min(score, 100.0), 2), breakdown

    @staticmethod
    def _bullish_score(df: pd.DataFrame) -> tuple[float, dict]:
        """Bullish mirror of ``_bearish_score`` for dual-side SUB routing."""
        breakdown: dict = {
            "rsi": 0.0, "st": 0, "ema_bullish": False, "adx": 0.0,
            "rise_pct": 0.0, "breakout": False,
        }
        if df is None or len(df) < 30:
            return 0.0, breakdown
        d = df.iloc[:-1]
        o = d["open"].astype(float)
        h = d["high"].astype(float)
        l = d["low"].astype(float)
        c = d["close"].astype(float)
        n = len(c)
        rsi_val, st_dir, ema_val, adx_val, _atr_val = _market_features(
            h.to_numpy(dtype=np.float64, copy=False),
            l.to_numpy(dtype=np.float64, copy=False),
            c.to_numpy(dtype=np.float64, copy=False))
        breakdown["rsi"] = round(float(rsi_val), 2)
        rsi_score = ((rsi_val - 50.0) / 50.0 * 30.0
                     if rsi_val > 50.0 else 0.0)
        breakdown["st"] = int(st_dir)
        st_score = 25.0 if st_dir > 0 else 0.0
        ema_bullish = float(c.iloc[-1]) > ema_val
        breakdown["ema_bullish"] = bool(ema_bullish)
        ema_score = 15.0 if ema_bullish else 0.0
        breakdown["adx"] = round(float(adx_val), 2)
        adx_score = min(float(adx_val), 30.0) if adx_val >= 20.0 else 0.0
        rise_pct = 0.0
        if n >= 11:
            base = float(c.iloc[-11])
            rise_pct = ((float(c.iloc[-1]) - base) / base * 100.0
                        if base > 0 else 0.0)
        breakdown["rise_pct"] = round(rise_pct, 3)
        rise_score = min(max(rise_pct, 0.0), 10.0)
        breakout_score = 0.0
        if n >= 20:
            recent_high = float(h.tail(20).max())
            prior_high = float(h.iloc[-21:-1].max())
            if (float(c.iloc[-1]) >= prior_high and recent_high > 0
                    and float(c.iloc[-1]) > float(o.iloc[-1])):
                breakdown["breakout"] = True
                breakout_score = 15.0
        score = rsi_score + st_score + ema_score + adx_score + rise_score + breakout_score
        return round(min(score, 100.0), 2), breakdown

    @classmethod
    def _scan_phase_for_side(cls, info: dict | None, min_score: float,
                             side: str = "short") -> tuple[str, str]:
        """Classify a SUB scan row for the requested trade side."""
        if str(side or "short").lower() != "long":
            return cls._scan_phase(info, min_score)
        info = info if isinstance(info, dict) else {}
        score = float(info.get("score", 0.0) or 0.0)
        st = int(float(info.get("supertrend", 0) or 0))
        ema_bullish = bool(info.get("ema_bullish", False))
        rsi = float(info.get("rsi", 50.0) or 50.0)
        rise = float(info.get("rise_pct", 0.0) or 0.0)
        strong_floor = max(float(min_score), 70.0)
        if (score >= strong_floor and (st > 0 or ema_bullish)
                and rsi >= 50.0 and rise >= 0.0):
            return "BULL", "BULLISH"
        if score >= float(min_score) and (st > 0 or ema_bullish):
            return "WEAK BULL", "BULLISH"
        return "NEUTRAL", "NEUTRAL"

    @staticmethod
    def _bear_exhaustion(df: pd.DataFrame, breakdown: dict | None = None) -> dict:
        """Detect a stretched, tired bear leg that is risky to short.

        A high bearish score and an exhausted bearish move can coexist. Short
        entries are dangerous when RSI is deeply oversold, price is stretched
        far below EMA20, ADX is already fading, a lower wick rejects the low,
        volume climaxes, or the 10-bar drop is extreme. The score is a warning
        and, when the guard is enabled, an entry veto.
        """
        result = {
            "score": 0.0, "exhausted": False, "reasons": [],
            "rsi": 0.0, "stretch_pct": 0.0, "adx_delta": 0.0,
            "vol_ratio": 0.0, "lower_wick_pct": 0.0, "close_pos": 0.5,
        }
        if df is None or len(df) < 30:
            return result
        d = df.iloc[:-1]
        if len(d) < 25:
            return result
        try:
            o = d["open"].astype(float)
            h = d["high"].astype(float)
            l = d["low"].astype(float)
            c = d["close"].astype(float)
            v = (d["volume"].astype(float) if "volume" in d
                 else pd.Series(0.0, index=d.index))
            ema20 = c.ewm(span=20, adjust=False).mean()
            close = float(c.iloc[-1])
            ema = float(ema20.iloc[-1])
            stretch = max(0.0, (ema - close) / ema * 100.0) if ema > 0 else 0.0
            tr = pd.concat([
                h - l,
                (h - c.shift(1)).abs(),
                (l - c.shift(1)).abs(),
            ], axis=1).max(axis=1)
            atr = float(tr.rolling(14, min_periods=14).mean().iloc[-1])
            atr_pct = (atr / close * 100.0) if close > 0 and atr > 0 else 0.0
            # Recompute ADX's last two readings to see whether trend strength
            # is fading rather than merely high.
            up = h.diff()
            down = l.diff().abs()
            plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=d.index)
            minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=d.index)
            tr14 = tr.rolling(14, min_periods=14).sum()
            plus_di = 100 * (plus_dm.rolling(14, min_periods=14).sum()
                             / tr14.replace(0, np.nan))
            minus_di = 100 * (minus_dm.rolling(14, min_periods=14).sum()
                              / tr14.replace(0, np.nan))
            dx = 100 * ((plus_di - minus_di).abs()
                        / (plus_di + minus_di).replace(0, np.nan))
            adx = dx.rolling(14, min_periods=14).mean()
            adx_now = float(adx.iloc[-1]) if pd.notna(adx.iloc[-1]) else 0.0
            adx_prev = float(adx.iloc[-2]) if len(adx) >= 2 and pd.notna(adx.iloc[-2]) else adx_now
            adx_delta = adx_now - adx_prev
            vol_avg = float(v.tail(20).mean()) if len(v) else 0.0
            vol_ratio = (float(v.iloc[-1]) / vol_avg) if vol_avg > 0 else 0.0
            bar_range = max(float(h.iloc[-1]) - float(l.iloc[-1]), 1e-12)
            body = abs(float(c.iloc[-1]) - float(o.iloc[-1]))
            lower_wick = min(float(o.iloc[-1]), float(c.iloc[-1])) - float(l.iloc[-1])
            lower_wick_pct = lower_wick / bar_range * 100.0
            close_pos = (float(c.iloc[-1]) - float(l.iloc[-1])) / bar_range
            rsi_raw = (breakdown or {}).get("rsi", 50.0)
            rsi = 50.0 if rsi_raw is None else float(rsi_raw)
            drop_raw = (breakdown or {}).get("drop", 0.0)
            drop = 0.0 if drop_raw is None else float(drop_raw)
            reasons: list[str] = []
            score = 0.0
            if rsi <= 22.0:
                score += 30.0
                reasons.append(f"RSI {rsi:.0f}")
            if stretch >= 6.0:
                score += 20.0
                reasons.append(f"STRETCH {stretch:.1f}%")
            if adx_now >= 30.0 and adx_delta <= -1.5:
                score += 20.0
                reasons.append(f"ADX FADE {adx_delta:+.1f}")
            if (lower_wick_pct >= 45.0 and close_pos >= 0.5
                    and lower_wick >= body * 1.5 and atr_pct > 0):
                score += 15.0
                reasons.append("LOW REJECT")
            if drop >= 18.0:
                score += 20.0
                reasons.append(f"DROP {drop:.0f}%")
            if vol_ratio >= 2.0 and float(c.iloc[-1]) < float(o.iloc[-1]):
                score += 10.0
                reasons.append(f"VOL {vol_ratio:.1f}x")
            result.update({
                "score": round(min(score, 100.0), 1),
                "exhausted": score >= 60.0,
                "reasons": reasons,
                "rsi": round(rsi, 1),
                "stretch_pct": round(stretch, 2),
                "adx_delta": round(adx_delta, 2),
                "vol_ratio": round(vol_ratio, 2),
                "lower_wick_pct": round(lower_wick_pct, 1),
                "close_pos": round(close_pos, 2),
            })
        except Exception:
            return result
        return result

    @staticmethod
    def _scan_phase(info: dict | None, min_score: float = 45.0) -> tuple[str, str]:
        """Classify a scan row into a trading phase.

        The raw bearish score alone is too eager: a stale Supertrend plus ADX
        can put a market in the 50s while price is still above the EMA and RSI
        is bullish.  Main-market priority therefore needs a genuinely strong
        bearish setup, not just ``score >= min_score``.
        """
        info = info if isinstance(info, dict) else {}
        score = float(info.get("score", 0.0) or 0.0)
        st = int(float(info.get("supertrend", 0) or 0))
        ema_bearish = bool(info.get("ema_bearish", False))
        rsi = float(info.get("rsi", 50.0) or 50.0)
        drop = float(info.get("drop_pct", 0.0) or 0.0)
        strong_floor = max(float(min_score), 70.0)
        if (score >= strong_floor and (st < 0 or ema_bearish)
                and rsi <= 50.0 and drop >= 0.0):
            return "BEAR", "BEARISH"
        if score >= float(min_score) and (st < 0 or ema_bearish):
            return "WEAK BEAR", "BEARISH"
        if not ema_bearish and rsi >= 55.0 and drop <= 0.0:
            return "BULL", "BULLISH"
        return "NEUTRAL", "NEUTRAL"

    @classmethod
    def _sub_market_quality_score(cls, info: dict,
                                  cfg: dict | None = None) -> float:
        """Rank actionable setups for the configured SUB direction.

        Shorts prefer confirmed bearish trend/ADX while demoting exhausted
        moves. Longs use the bullish mirror so long-only rotation is not
        penalized as if it were a bearish scan.
        """
        info = info if isinstance(info, dict) else {}
        cfg = cfg or {}
        mode = cls._sub_direction_mode(cfg)
        side = str(info.get("side") or "").strip().lower()
        if side not in ("long", "short"):
            side = "long" if mode == "long" else "short"
        if mode != "both" and not cls._sub_side_allowed(cfg, side):
            side = "long" if mode == "long" else "short"
        info = cls._sub_side_info(
            info, side, float(cfg.get("min_score", 45.0) or 45.0))
        score = float(info.get("score", 0.0) or 0.0)
        phase = str(info.get("phase", "NEUTRAL") or "NEUTRAL").upper()
        bias = str(info.get("bias", "NEUTRAL") or "NEUTRAL").upper()
        adx = max(0.0, float(info.get("adx", 0.0) or 0.0))
        exhaustion = max(0.0, float(info.get("exhaustion", 0.0) or 0.0))
        veto = max(0.0, float(cfg.get("exhaustion_score", 60.0) or 60.0))
        priority = score
        if side == "long":
            priority += {"WEAK BULL": 8.0, "BULL": 14.0}.get(phase, -14.0)
            if bias != "BULLISH":
                priority -= 10.0
            priority += 5.0 if float(info.get("supertrend", 0.0) or 0.0) > 0 else -5.0
            priority += 3.0 if bool(info.get("ema_bullish", False)) else -3.0
        else:
            priority += {"WEAK BEAR": 8.0, "BEAR": 14.0}.get(phase, -14.0)
            if bias != "BEARISH":
                priority -= 10.0
            priority += 5.0 if float(info.get("supertrend", 0.0) or 0.0) < 0 else -5.0
            priority += 3.0 if bool(info.get("ema_bearish", False)) else -3.0
        priority += min(adx, 40.0) * 0.20
        atr_pct = max(0.0, float(info.get("atr_pct", 0.0) or 0.0))
        priority += min(atr_pct, 10.0) * 0.50
        if side == "short" and exhaustion >= veto:
            priority -= 1000.0 + exhaustion
        elif side == "short" and exhaustion > max(0.0, veto - 25.0):
            priority -= (exhaustion - max(0.0, veto - 25.0)) * 1.5
        return round(priority, 2)

    @classmethod
    def _sub_market_quality_key(cls, info: dict,
                                cfg: dict | None = None) -> tuple:
        """Sort key: actionable candidates first, then quality."""
        return (-cls._sub_market_quality_score(info, cfg),
                -float((info or {}).get("score", 0.0) or 0.0))

    def _effective_phase(self, info: dict | None,
                        min_score: float = 45.0) -> tuple[str, str]:
        """Return the confirmed phase already attached to a scan row, else
        classify it directly. Confirmation lives in the scanner so every
        consumer (picker, entry gates, reporting) sees the same stable phase."""
        if isinstance(info, dict):
            phase = str(info.get("phase") or "").strip().upper()
            bias = str(info.get("bias") or "").strip().upper()
            if phase and bias:
                return phase, bias
        return self._scan_phase(info, min_score)

    @staticmethod
    def _phase_bias(phase: str) -> str:
        phase = str(phase or "").strip().upper()
        if phase in ("BEAR", "WEAK BEAR"):
            return "BEARISH"
        if phase in ("BULL", "WEAK BULL"):
            return "BULLISH"
        return "NEUTRAL"

    def _phase_confirm(self, sym: str, df: pd.DataFrame, info: dict,
                       min_score: float, phase_cfg: dict,
                       side: str = "short") -> tuple[str, str]:
        """Confirm a phase change against the last 3/6 closed bars.

        A phase only changes when the new label appears in at least 2 of the 3
        most recent closed bars, or 4 of the last 6. This normalizes the phase
        signal and suppresses one-bar noise; until confirmed, the previously
        accepted phase is held.
        """
        side = str(side or "short").strip().lower()
        if side not in ("long", "short"):
            side = "short"
        state_key = str(sym) if side == "short" else f"{sym}:{side}"
        proposed, prop_bias = self._scan_phase_for_side(
            info, min_score, side)
        cfg = phase_cfg or {}
        if not bool(cfg.get("sub_market_phase_confirm_enabled", True)):
            self.sub_market_phase_state[state_key] = proposed
            return proposed, prop_bias
        short_n = max(2, int(cfg.get("sub_market_phase_confirm_bars", 3) or 3))
        short_need = max(1, min(short_n,
                                int(cfg.get("sub_market_phase_confirm_min", 2) or 2)))
        long_n = max(short_n, int(cfg.get("sub_market_phase_confirm_long_bars", 6) or 6))
        long_need = max(1, min(long_n,
                               int(cfg.get("sub_market_phase_confirm_long_min", 4) or 4)))
        history: list[str] = []
        for offset in range(long_n):
            sub = df.iloc[:-offset] if offset else df
            if len(sub) < 31:
                break
            try:
                if side == "long":
                    score, bd = self._bullish_score(sub)
                else:
                    score, bd = self._bearish_score(sub)
            except Exception:
                break
            row = {
                "score": score,
                "supertrend": int(bd.get("st", 0) or 0),
                "rsi": float(bd.get("rsi", 50.0) or 50.0),
            }
            if side == "long":
                row["ema_bullish"] = bool(bd.get("ema_bullish", False))
                row["rise_pct"] = float(bd.get("rise_pct", 0.0) or 0.0)
            else:
                row["ema_bearish"] = bool(bd.get("ema", False))
                row["drop_pct"] = float(bd.get("drop", 0.0) or 0.0)
            bar_phase, _ = self._scan_phase_for_side(
                row, min_score, side)
            history.append(bar_phase)

        def confirmed(window: int, need: int) -> bool:
            sample = history[:window]
            return (len(sample) >= window
                    and sum(1 for item in sample if item == proposed) >= need)

        prev = self.sub_market_phase_state.get(state_key)
        if proposed == prev:
            accepted = proposed
        elif confirmed(short_n, short_need) or confirmed(long_n, long_need):
            accepted = proposed
        else:
            accepted = prev or "NEUTRAL"
        self.sub_market_phase_state[state_key] = accepted
        return accepted, self._phase_bias(accepted)

    async def _scan_all_markets(self, max_markets: int = 40,
                                symbols: list[str] | None = None,
                                must_include: list[str] | None = None,
                                min_score: float = 45.0,
                                phase_cfg: dict | None = None) -> dict[str, dict]:
        """Fetch 1h OHLCV for every active USDT swap and rank by bearish score.
        When ``symbols`` is provided, only those markets are scanned. Markets in
        ``must_include`` are always scanned even when the scan list is capped."""
        if phase_cfg is None:
            phase_cfg = self._sub_market_config()
        markets = getattr(self.exchange, "markets", {}) or {}
        if symbols is not None:
            symbols = [str(s) for s in symbols]
        else:
            symbols = [
                str(sym) for sym, spec in markets.items()
                if spec.get("active", True) and spec.get("swap")
                and str(spec.get("settle", "")).lower() == str(self.settle).lower()
            ]
        tickers: dict = {}
        try:
            tickers = await self.exchange.fetch_tickers() or {}
        except Exception:
            tickers = {}

        def _quote_vol(sym: str) -> float:
            t = tickers.get(sym) or {}
            qv = t.get("quoteVolume")
            if qv is not None:
                try:
                    return float(qv)
                except (TypeError, ValueError):
                    pass
            info = t.get("info") or {}
            base = info.get("baseVolume")
            last = t.get("last") or info.get("last") or 0
            if base is not None:
                try:
                    return float(base) * float(last)
                except (TypeError, ValueError):
                    return 0.0
            return 0.0

        ordered = sorted(set(symbols), key=_quote_vol, reverse=True)
        required = [str(s) for s in (must_include or []) if str(s)]
        selected = ordered[:max_markets]
        for sym in required:
            if sym not in selected:
                selected.append(sym)
        symbols = selected
        results: dict[str, dict] = {}
        scan_errors: dict[str, str] = {}
        sem = asyncio.Semaphore(4)

        async def scan_one(sym: str) -> None:
            async with sem:
                try:
                    rows = await self.exchange.fetch_ohlcv(
                        sym, timeframe="1h", limit=120)
                    if not rows or len(rows) < 40:
                        return
                    df = pd.DataFrame(
                        rows, columns=["ts", "open", "high", "low", "close", "volume"])
                    df = df.drop_duplicates(subset="ts").sort_values("ts")
                    # KDJ traffic-light timing: primary on configured TF
                    # (default 1h), fallback to 30m if primary is unavailable.
                    # Timing-only signal; scan scoring still uses the 1h df.
                    kdj_df = df
                    kdj_tf = str(phase_cfg.get("sub_market_kdj_tf", "1h") or "1h")
                    try:
                        krows = await self.exchange.fetch_ohlcv(
                            sym, timeframe=kdj_tf, limit=120)
                        if krows and len(krows) >= 3:
                            kdj_df = pd.DataFrame(
                                krows, columns=["ts", "open", "high", "low",
                                                "close", "volume"])
                            kdj_df = kdj_df.drop_duplicates(
                                subset="ts").sort_values("ts")
                        else:
                            # Primary TF returned too little data; try 30m fallback.
                            fb_rows = await self.exchange.fetch_ohlcv(
                                sym, timeframe="30m", limit=120)
                            if fb_rows and len(fb_rows) >= 3:
                                kdj_df = pd.DataFrame(
                                    fb_rows, columns=["ts", "open", "high",
                                                      "low", "close", "volume"])
                                kdj_df = kdj_df.drop_duplicates(
                                    subset="ts").sort_values("ts")
                    except Exception:
                        pass
                    sub_mode = self._sub_direction_mode(phase_cfg)
                    short_score, short_bd = self._bearish_score(df)
                    long_score, long_bd = self._bullish_score(df)
                    price = float(df["close"].astype(float).iloc[-1])
                    closes = df["close"].astype(float).iloc[-24:]
                    vols = df["volume"].astype(float).iloc[-24:]
                    volume_usdt = float((closes * vols).sum())
                    # ATR% for volatility ranking (higher ATR = more movement to reach TP/SL)
                    highs_arr = df["high"].astype(float).to_numpy()[1:]
                    lows_arr = df["low"].astype(float).to_numpy()[1:]
                    closes_arr = df["close"].astype(float).to_numpy()
                    prev_close = closes_arr[:-1]
                    trs = np.maximum(
                        highs_arr - lows_arr,
                        np.maximum(np.abs(highs_arr - prev_close),
                                   np.abs(lows_arr - prev_close)))
                    atr_14 = float(np.mean(trs[-14:])) if len(trs) >= 14 else float(np.mean(trs)) if len(trs) else 0.0
                    atr_pct = (atr_14 / price * 100.0) if price > 0 else 0.0

                    def _side_row(side_name: str) -> dict:
                        breakdown = long_bd if side_name == "long" else short_bd
                        score = long_score if side_name == "long" else short_score
                        exhaustion = (
                            self._bear_exhaustion(df, short_bd)
                            if side_name == "short" else
                            {"score": 0.0, "exhausted": False,
                             "reasons": [], "stretch_pct": 0.0,
                             "adx_delta": 0.0, "vol_ratio": 0.0})
                        row = {
                            "side": side_name,
                            "direction_mode": sub_mode,
                            "score": score,
                            "short_score": short_score,
                            "long_score": long_score,
                            "price": round(price, 6),
                            "volume_usdt": round(volume_usdt, 2),
                            "rsi": float(breakdown.get("rsi", 50.0) or 50.0),
                            "supertrend": breakdown["st"],
                            "ema_bearish": bool(short_bd.get("ema", False)),
                            "ema_bullish": bool(
                                long_bd.get("ema_bullish", False)),
                            "adx": breakdown["adx"],
                            "drop_pct": float(
                                breakdown.get(
                                    "drop", breakdown.get("rise_pct", 0.0))
                                or 0.0),
                            "rise_pct": float(
                                breakdown.get("rise_pct", 0.0) or 0.0),
                            "peak_reject": bool(
                                breakdown.get("peak_reject", False)),
                            "peak_dist_pct": float(
                                breakdown.get("peak_dist_pct", 0.0) or 0.0),
                            "bars_since_high": int(
                                breakdown.get("bars_since_high", 999) or 999),
                            "exhaustion": exhaustion["score"],
                            "exhausted": bool(exhaustion["exhausted"]),
                            "exhaust_reasons": list(exhaustion["reasons"]),
                            "exhaust_stretch_pct": exhaustion["stretch_pct"],
                            "exhaust_adx_delta": exhaustion["adx_delta"],
                            "exhaust_vol_ratio": exhaustion["vol_ratio"],
                            "atr_pct": round(atr_pct, 4),
                        }
                        row["phase"], row["bias"] = self._phase_confirm(
                            sym, df, row, min_score, phase_cfg,
                            side=side_name)
                        return row

                    side_rows = {
                        side_name: _side_row(side_name)
                        for side_name in self._sub_allowed_sides(phase_cfg)
                    }
                    if sub_mode == "both":
                        side = max(
                            side_rows,
                            key=lambda item: self._sub_market_quality_score(
                                side_rows[item], phase_cfg))
                    else:
                        side = sub_mode
                    kdj_context = traffic_kdj_context(kdj_df)
                    # Causal 15m ATR-spike monitor so the SUB phase shows a
                    # SPIKE line just like the MAIN phase (slope-gated). It is
                    # computed BEFORE the traffic sequence so the light sees
                    # the same spike evidence the board displays.
                    atr_context = None
                    try:
                        rows15 = await self.exchange.fetch_ohlcv(
                            sym, timeframe="15m", limit=120)
                        if rows15 and len(rows15) >= 20:
                            df15 = pd.DataFrame(
                                rows15,
                                columns=["ts", "open", "high", "low",
                                         "close", "volume"])
                            df15 = df15.drop_duplicates(
                                subset="ts").sort_values("ts")
                            atr_context = traffic_atr_spike_context(df15)
                    except Exception:
                        atr_context = None
                    raw_evidence = {
                        **self._traffic_kdj_fields(kdj_context),
                        **self._traffic_atr_spike_fields(atr_context),
                    }
                    for row in side_rows.values():
                        row.update(raw_evidence)
                    # Populate the per-market feature lookup table so the
                    # indicator snapshot and exit logic reuse the same computed
                    # values (no recompute, no drift between consumers).
                    try:
                        _f15 = df15 if "df15" in dir() else None
                    except Exception:
                        _f15 = None
                    try:
                        self._build_sub_feature_lookup(
                            sym,
                            {"1h": df, "15m": _f15, "kdj_df": kdj_df},
                            phase_cfg,
                        )
                    except Exception:
                        pass
                    info = dict(side_rows[side])
                    info["side_views"] = {
                        key: dict(row) for key, row in side_rows.items()}
                    traffic_scope = (f"SUB:{sym}" if side == "short"
                                     else f"SUB_LONG:{sym}")
                    traffic = self._phase_sequence_for_side(
                        traffic_scope, info["phase"], side, advance=True,
                        kdj=kdj_context, atr_spike=atr_context)
                    traffic_fields = self._traffic_info_fields(traffic)
                    info.update(traffic_fields)
                    info["side_views"][side].update(traffic_fields)
                    results[sym] = info
                except Exception as exc:
                    scan_errors[str(sym)] = f"{type(exc).__name__}: {exc}"
                    return

        await asyncio.gather(*(scan_one(sym) for sym in symbols))
        try:
            sample = ", ".join(f"{k}={v}" for k, v in
                               list(scan_errors.items())[:4])
            with open(str(SUB_DEBUG_LOG), "a") as _sf:
                _sf.write(f"[DEBUG {time.time()}] SUB_SCAN attempted={len(symbols)} "
                          f"ok={len(results)} errors={len(scan_errors)}"
                          f" sample=[{sample}]\n")
        except OSError:
            pass
        for info in results.values():
            info["rank_score"] = self._sub_market_quality_score(
                info, phase_cfg)
        ranked = dict(sorted(
            results.items(),
            key=lambda kv: (bool(kv[1].get("exhausted", False)),
                            -float(kv[1].get("rank_score", 0.0) or 0.0),
                            -float(kv[1].get("score", 0.0) or 0.0))))
        for slot in self.sub_market_slots.values():
            if slot.get("status") != "open":
                continue
            info = results.get(str(slot.get("market", "")))
            entry = float(slot.get("entry_price", 0.0) or 0.0)
            size = float(slot.get("size", 0.0) or 0.0)
            if info and entry > 0 and size > 0:
                self._refresh_sub_slot_upnl(
                    slot, float(info.get("price", 0.0)))
        self.sub_market_scan = ranked
        self.sub_market_scan_ts = time.time()
        return ranked

    def _sub_market_strategy_timeframes(self) -> set[str]:
        """Return the frames needed by the enabled strategy pool.

        The sub-market feed is evaluated with the same plugins as the main
        engine. Fetch only the timeframes those plugins declare, plus the
        three frames passed to every ``evaluate`` call.
        """
        needed = {"1m", "5m", "15m"}
        try:
            plugins = list(self._enabled_plugins())
        except Exception:
            return needed
        for _key, plugin in plugins:
            meta = getattr(plugin, "META", None)
            timeframe = str(getattr(meta, "timeframe", "") or "").strip()
            if timeframe:
                needed.add(timeframe)
            for confirm in getattr(meta, "confirm_timeframes", ()) or ():
                confirm = str(confirm or "").strip()
                if confirm:
                    needed.add(confirm)
        return needed

    async def _fetch_sub_market_frames(
            self, market: str) -> dict[str, pd.DataFrame]:
        """Fetch the OHLCV frames needed to run strategies on one market."""
        limits = {
            "1m": 250, "5m": 120, "15m": 120, "30m": 120,
            "1h": 120, "2h": 120, "4h": 120, "6h": 100,
            "12h": 80, "1d": 40,
        }
        timeframes = sorted(self._sub_market_strategy_timeframes())

        async def fetch_one(timeframe: str):
            try:
                rows = await self.exchange.fetch_ohlcv(
                    market, timeframe=timeframe,
                    limit=limits.get(timeframe, 120))
                if not rows or len(rows) < 2:
                    return timeframe, None
                frame = pd.DataFrame(
                    rows,
                    columns=["timestamp", "open", "high", "low", "close", "volume"])
                frame = frame.drop_duplicates(
                    subset="timestamp").sort_values("timestamp")
                return timeframe, frame
            except Exception as exc:
                logger.debug(
                    "Sub-market %s %s frame failed: %s", market, timeframe, exc)
                return timeframe, None

        rows = await asyncio.gather(*(fetch_one(tf) for tf in timeframes))
        return {tf: frame for tf, frame in rows if frame is not None}

    def _sub_market_strategy_context(
            self, frames: dict[str, pd.DataFrame], info: dict) -> dict | None:
        """Build the strategy context for a sub-market candidate."""
        df_1m = frames.get("1m")
        if df_1m is None or len(df_1m) < 30:
            return None
        try:
            from sim.feature_cache import build_feature_cache
            cache = build_feature_cache(df_1m.reset_index(drop=True))
        except Exception as exc:
            logger.debug("Sub-market feature cache failed: %s", exc)
            return None
        price = float(info.get("price", 0.0) or 0.0)
        if price <= 0:
            price = float(df_1m["close"].iloc[-1])
        side = str(info.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        if side not in ("long", "short"):
            side = SUB_MARKET_SIDE
        is_long = side == "long"
        phase, bias = self._effective_phase(info, float(info.get("min_score", 45.0) or 45.0))
        lookback_high = float(df_1m["high"].tail(60).max())
        phase_correct = bias == ("BULLISH" if is_long else "BEARISH")
        return {
            "price": price,
            "lookback_high": lookback_high,
            "strict": True,
            "relaxed": True,
            "macro_pass": True,
            "side": side,
            "bull_regime": True if is_long else bias != "BEARISH",
            "market_state": (1 if is_long and phase_correct else
                             4 if not is_long and phase_correct else 0),
            "phase": phase,
            "phase_caps": {
                "phase": phase,
                "bias": bias,
                "short_max": 0 if is_long else (5 if phase_correct else 1),
                "long_max": (5 if phase_correct else 1) if is_long else 0,
            },
            "builtin_triggers": set(),
            "feature_cache": cache,
            "tf_sr": {},
            "price_reaction": self._sub_price_reaction_context(
                str(info.get("market", "")), price, side,
                df_1m=df_1m),
            "frames": {
                "5m": frames.get("5m"),
                "15m": frames.get("15m"),
                "1h": frames.get("1h"),
                "4h": frames.get("4h"),
                "1d": frames.get("1d"),
            },
            "profile_proximity": 0.0,
        }

    def _sub_market_swing_context(
            self, frames: dict[str, pd.DataFrame], info: dict) -> dict | None:
        """Build strategy context for swing (HTF close-of-candle) entries."""
        tf = str(info.get("swing_tf", "1h"))
        df = frames.get(tf)
        if df is None or len(df) < 60:
            return None
        try:
            from sim.feature_cache import build_feature_cache
            cache = build_feature_cache(df.reset_index(drop=True))
        except Exception as exc:
            logger.debug("Swing feature cache failed: %s", exc)
            return None
        price = float(info.get("price", 0.0) or 0.0)
        if price <= 0:
            price = float(df["close"].iloc[-1])
        phase, bias = self._effective_phase(info, 45.0)
        lookback_high = float(df["high"].tail(120).max())
        return {
            "price": price,
            "lookback_high": lookback_high,
            "strict": True,
            "relaxed": True,
            "macro_pass": True,
            "bull_regime": bias != "BEARISH",
            "market_state": 4 if bias == "BEARISH" else 0,
            "phase": phase,
            "phase_caps": {
                "phase": phase,
                "bias": bias,
                "short_max": 5 if bias == "BEARISH" else 3,
                "long_max": 5 if bias != "BEARISH" else 2,
            },
            "builtin_triggers": set(),
            "feature_cache": cache,
            "tf_sr": {},
            "frames": frames,
            "profile_proximity": 0.0,
            "swing": True,
        }

    def _evaluate_sub_market_strategy_frames(
            self, frames: dict[str, pd.DataFrame], info: dict,
            allow_long: bool = False,
            allowed_sides: tuple[str, ...] | None = None) -> dict | None:
        """Run the enabled strategy pool and return the best trigger.

        SUB scalper sleeves honor the configured short/long/both mode. Swing
        callers can keep the legacy ``allow_long=True`` dual-side behavior.
        Each accepted strategy's side is preserved on the candidate so entry,
        timing, SL/TP and exits adapt per side.
        """
        if allowed_sides is None:
            allowed_sides = (("short", "long") if allow_long
                             else self._sub_allowed_sides(info))
        sides = tuple(dict.fromkeys(
            str(side).strip().lower() for side in allowed_sides
            if str(side).strip().lower() in ("short", "long")))
        if not sides:
            sides = ("short",)
        if len(sides) > 1:
            min_score = float((info or {}).get("min_score", 45.0) or 45.0)
            aligned: list[str] = []
            for side in sides:
                row = self._sub_side_info(info, side, min_score)
                phase = self._normalized_phase(row.get("phase") or "")
                bias = str(row.get("bias") or "").strip().upper()
                if side == "long":
                    ready = (phase in ("BULL", "WEAK BULL")
                             and bias == "BULLISH")
                else:
                    ready = (phase in ("BEAR", "WEAK BEAR")
                             and bias == "BEARISH")
                if ready:
                    aligned.append(side)
            if aligned:
                sides = tuple(aligned)
        contexts: dict[str, dict] = {}
        min_score = float((info or {}).get("min_score", 45.0) or 45.0)
        for side in sides:
            side_info = self._sub_side_info(info, side, min_score)
            ctx = self._sub_market_strategy_context(frames, side_info)
            if ctx is not None:
                contexts[side] = ctx
        if not contexts:
            dash_logger.info("[SUB STRATEGY] %s context is None", info.get("market", "?"))
            return None
        df_1m = frames.get("1m")
        df_5m = frames.get("5m")
        df_15m = frames.get("15m")
        matches: list[dict] = []
        nearest: list[tuple] = []
        seen_matches: set[tuple[str, str]] = set()
        try:
            plugins = list(self._enabled_plugins())
        except Exception:
            return None
        for desired_side in sides:
            ctx = contexts.get(desired_side)
            if ctx is None:
                continue
            for key, plugin in plugins:
                try:
                    evaluator = (getattr(plugin, "evaluate_sr", None)
                                 or getattr(plugin, "evaluate", None))
                    if evaluator is None:
                        continue
                    signal = evaluator(df_1m, df_5m, df_15m, ctx)
                except Exception as exc:
                    logger.debug(
                        "Sub-market strategy %s failed for %s: %s",
                        key, info.get("market", "?"), exc)
                    continue
                side = str(getattr(signal, "side", SUB_MARKET_SIDE)
                           or SUB_MARKET_SIDE).lower()
                if side != desired_side or side not in sides:
                    continue
                if side in ("long", "short"):
                    nearest.append((float(getattr(signal, "proximity_pct", -100.0) or -100.0),
                                    str(key),
                                    bool(getattr(signal, "trigger", False)),
                                    float(getattr(signal, "desirability", 0.0) or 0.0)))
                if not bool(getattr(signal, "trigger", False)):
                    continue
                desirability = float(getattr(signal, "desirability", 0.0) or 0.0)
                if desirability <= 0.0:
                    continue
                match_key = (str(key), side)
                if match_key in seen_matches:
                    continue
                seen_matches.add(match_key)
                profile = self.strategy_pool.get(key)
                matches.append({
                    "strategy": str(key),
                    "side": side,
                    "entry_type": str(getattr(signal, "entry_type", "") or ""),
                    "sr_level": str(getattr(signal, "sr_level", "") or ""),
                    "desirability": desirability,
                    "signal_proximity": float(
                        getattr(signal, "proximity_pct", 0.0) or 0.0),
                    "weight": int(getattr(profile, "weight", 0) or 0),
                    "tier": int(getattr(profile, "tier", 5) or 5),
                })
        if not matches:
            nearest.sort(reverse=True)
            preview = ", ".join(
                f"{k}(trig={t},des={d:.1f},prox={px:.0f})"
                for px, k, t, d in nearest[:3])
            dash_logger.info(
                "[SUB STRATEGY] %s no strategy matched sides=%s (%d plugins checked) nearest=[%s]",
                info.get("market", "?"), ",".join(sides), len(plugins), preview)
            _mk = str(info.get("market", "?"))
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] SUB_NO_MATCH {_mk} plugins={len(plugins)} nearest=[{preview}]\n")
            return None
        return max(matches, key=lambda row: (
            row["desirability"], row["signal_proximity"],
            row["weight"], -row["tier"]))

    @staticmethod
    def _sub_market_entry_timing(
            frames: dict[str, pd.DataFrame], info: dict,
            signal: dict, cfg: dict | None = None) -> dict:
        """Confirm the 1m/5m tape agrees with the signal before entry.

        Dual-side mirror of the main-market timing gate:

        SHORT: last completed 1m candle is bearish, closes below EMA9, and
        makes a lower high/lower close or breaks the prior low. The 5m tape
        must not still be strongly bullish (and RSI not overbought).

        LONG: last completed 1m candle is bullish, closes above EMA9, and
        makes a higher low/higher close or breaks the prior high. The 5m tape
        must not still be strongly bearish (and RSI not oversold).

        BOUNCE entries get an extra rejection check (upper wick + lower-half
        close for SHORT; lower wick + upper-half close for LONG).
        """
        cfg = cfg or {}
        side = str((signal or {}).get("side", SUB_MARKET_SIDE)
                    or SUB_MARKET_SIDE).strip().lower()
        is_long = side == "long"
                # Grid mode: bypass entry timing - bounce entries allowed
        return {"ok": True, "reason": "entry timing off (grid mode)", "meta": {}}
        frames = frames if isinstance(frames, dict) else {}
        df_1m = frames.get("1m")
        df_5m = frames.get("5m")
        if df_1m is None or len(df_1m) < 25:
            return {"ok": False, "reason": "1m timing data missing", "meta": {}}
        d1 = df_1m.iloc[:-1].copy()
        if len(d1) < 20:
            return {"ok": False, "reason": "1m timing warmup", "meta": {}}
        o1 = d1["open"].astype(float)
        h1 = d1["high"].astype(float)
        l1 = d1["low"].astype(float)
        c1 = d1["close"].astype(float)
        ema9_1 = c1.ewm(span=9, adjust=False).mean()
        tr1 = pd.concat([
            h1 - l1,
            (h1 - c1.shift(1)).abs(),
            (l1 - c1.shift(1)).abs(),
        ], axis=1).max(axis=1)
        atr1 = float(tr1.rolling(14, min_periods=14).mean().iloc[-1])
        atr1 = atr1 if math.isfinite(atr1) and atr1 > 0 else 0.0

        last_open = float(o1.iloc[-1])
        last_high = float(h1.iloc[-1])
        last_low = float(l1.iloc[-1])
        last_close = float(c1.iloc[-1])
        prev_close = float(c1.iloc[-2])
        prev_high = float(h1.iloc[-2])
        prev_low = float(l1.iloc[-2])
        ema9_now = float(ema9_1.iloc[-1])

        bullish_1m = last_close > last_open
        above_ema = last_close > ema9_now
        higher_high = last_high >= prev_high - 1e-12
        higher_close = last_close > prev_close
        broke_prev_high = last_close > prev_high
        rolled_up = (higher_high and higher_close) or broke_prev_high

        bearish_1m = last_close < last_open
        below_ema = last_close < ema9_now
        lower_high = last_high <= prev_high + 1e-12
        lower_close = last_close < prev_close
        broke_prev_low = last_close < prev_low
        rolled_over = (lower_high and lower_close) or broke_prev_low

        if is_long:
            if not (bullish_1m and (above_ema or rolled_up)):
                return {
                    "ok": False,
                    "reason": "1m bounce still falling",
                    "meta": {
                        "timing_reason": "1m bounce still falling",
                        "timing_close": last_close,
                        "timing_ema9": ema9_now,
                    },
                }
        else:
            if not (bearish_1m and (below_ema or rolled_over)):
                return {
                    "ok": False,
                    "reason": "1m bounce still rising",
                    "meta": {
                        "timing_reason": "1m bounce still rising",
                        "timing_close": last_close,
                        "timing_ema9": ema9_now,
                    },
                }

        # 5m confirmation is side-aware.
        rsi5_now = rsi5_prev = 50.0
        if df_5m is not None and len(df_5m) >= 25:
            d5 = df_5m.iloc[:-1].copy()
            if len(d5) >= 20:
                o5 = d5["open"].astype(float)
                c5 = d5["close"].astype(float)
                ema9_5 = c5.ewm(span=9, adjust=False).mean()
                delta5 = c5.diff()
                gain5 = delta5.clip(lower=0.0).rolling(14, min_periods=14).mean()
                loss5 = (-delta5).clip(lower=0.0).rolling(14, min_periods=14).mean()
                rs5 = gain5 / loss5.replace(0.0, np.nan)
                rsi5 = 100.0 - 100.0 / (1.0 + rs5)
                rsi5_now = float(rsi5.iloc[-1]) if pd.notna(rsi5.iloc[-1]) else 50.0
                rsi5_prev = float(rsi5.iloc[-2]) if pd.notna(rsi5.iloc[-2]) else 50.0
                five_bullish = (float(c5.iloc[-1]) > float(o5.iloc[-1])
                                 and float(c5.iloc[-1]) > float(ema9_5.iloc[-1])
                                 and rsi5_now > 60.0)
                five_bearish = (float(c5.iloc[-1]) < float(o5.iloc[-1])
                                 and float(c5.iloc[-1]) < float(ema9_5.iloc[-1])
                                 and rsi5_now < 40.0)
                if is_long:
                    if five_bearish:
                        return {
                            "ok": False,
                            "reason": "5m strongly bearish",
                            "meta": {"timing_reason": "5m strongly bearish"},
                        }
                    if rsi5_now < 30.0:
                        return {
                            "ok": False,
                            "reason": "5m RSI oversold < 30",
                            "meta": {"timing_reason": "5m RSI oversold",
                                     "timing_rsi5": rsi5_now},
                        }
                else:
                    if five_bullish:
                        return {
                            "ok": False,
                            "reason": "5m strongly bullish",
                            "meta": {"timing_reason": "5m strongly bullish"},
                        }
                    if rsi5_now > 70.0:
                        return {
                            "ok": False,
                            "reason": "5m RSI overbought > 70",
                            "meta": {"timing_reason": "5m RSI overbought",
                                     "timing_rsi5": rsi5_now},
                        }

        entry_type = str((signal or {}).get("entry_type", "") or "").upper()
        bounce_reject = str(cfg.get("bounce_reject", True)).strip().lower() not in (
            "0", "false", "no", "off", "")
        # Volatile mode: for high-ATR markets (>4%), relax timing gates.
        atr_pct_now = float(info.get("atr_pct", 0.0) or 0.0) * 100.0
        volatile_mode = atr_pct_now > 4.0
        if volatile_mode:
            if is_long:
                if not (bullish_1m and above_ema):
                    return {
                        "ok": False,
                        "reason": "1m volatile mode: not bullish above EMA9",
                        "meta": {"timing_reason": "volatile_mode_waiting",
                                 "timing_atr_pct": round(atr_pct_now, 2)},
                    }
            else:
                if not (bearish_1m and below_ema):
                    return {
                        "ok": False,
                        "reason": "1m volatile mode: not bearish below EMA9",
                        "meta": {"timing_reason": "volatile_mode_waiting",
                                 "timing_atr_pct": round(atr_pct_now, 2)},
                    }
        elif entry_type == "BOUNCE" and bounce_reject:
            bar_range = max(last_high - last_low, 1e-12)
            if is_long:
                lower_wick = min(last_open, last_close) - last_low
                upper_half = last_close >= last_low + bar_range * 0.4
                rejection = lower_wick >= bar_range * 0.20
                if not ((rejection or broke_prev_high) and upper_half):
                    return {
                        "ok": False,
                        "reason": "1m bounce rejection not confirmed (long)",
                        "meta": {"timing_reason": "1m bounce rejection not confirmed"},
                    }
            else:
                upper_wick = last_high - max(last_open, last_close)
                lower_half = last_close <= last_low + bar_range * 0.6
                rejection = upper_wick >= bar_range * 0.20
                if not ((rejection or broke_prev_low) and lower_half):
                    return {
                        "ok": False,
                        "reason": "1m bounce rejection not confirmed",
                        "meta": {"timing_reason": "1m bounce rejection not confirmed"},
                    }

        # Chase guard: don't enter when price already ran far in the trade's
        # direction. SHORT measures drop from the recent high; LONG measures
        # the run-up from the recent low.
        max_chase = float(cfg.get("max_chase_atr", 1.8) or 1.8)
        if is_long:
            recent_low = float(l1.tail(20).min())
            chase = max(0.0, last_close - recent_low)
            chase_atr = (chase / atr1) if atr1 > 0 else 0.0
            if atr1 > 0 and chase_atr > max_chase:
                return {
                    "ok": False,
                    "reason": f"price already {chase_atr:.1f} ATR above bounce low",
                    "meta": {"timing_reason": "already extended above bounce low",
                             "timing_chase_atr": round(chase_atr, 3)},
                }
            tag = "BOUNCE_UP"
            reason = "1m/5m bounce-up confirmed"
        else:
            recent_high = float(h1.tail(20).max())
            chase = max(0.0, recent_high - last_close)
            chase_atr = (chase / atr1) if atr1 > 0 else 0.0
            if atr1 > 0 and chase_atr > max_chase:
                return {
                    "ok": False,
                    "reason": f"price already {chase_atr:.1f} ATR below bounce high",
                    "meta": {"timing_reason": "already extended below bounce high",
                             "timing_chase_atr": round(chase_atr, 3)},
                }
            tag = "BOUNCE_DOWN"
            reason = "1m/5m bounce-down confirmed"

        return {
            "ok": True,
            "reason": reason,
            "meta": {
                "entry_timing": tag,
                "timing_reason": reason,
                "timing_side": side,
                "timing_atr": round(atr1, 8),
                "timing_ema9": round(ema9_now, 8),
                "timing_rsi5": round(rsi5_now, 2),
                "timing_chase_atr": round(chase_atr, 3),
            },
        }

    @staticmethod
    def _sub_market_funnel_confirm(
            frames: dict[str, pd.DataFrame], signal: dict,
            cfg: dict | None = None) -> dict:
        """Four-part confirmation gate for sub-market entries (dual-side).

        Mirrors the MAIN market 4/4 funnel for both sides. Entry fires on a
        fresh transition: the funnel must come from below 4/4 and hit 4/4 on
        this bar -- never on a stale setup that has been 4/4 for several bars.

        SHORT criteria:
          1. Candle  - 1m rejection: bearish close, upper wick >= 25% range,
                       close in lower half of range.
          2. Sweep   - price broke the prior 1m low.
          3. Volume  - entry 1m volume above the 20-candle average.
          4. Trend   - 5m tape not bullish and 5m RSI not rising.

        LONG criteria (bullish mirror, same as the main-market long funnel):
          1. Candle  - 1m bullish rejection/engulf: bullish close, lower wick
                       >= 25% range, close in upper half of range.
          2. Sweep   - price broke the prior 1m high (stop sweep above).
          3. Volume  - entry 1m volume above the 20-candle average.
          4. Trend   - 5m tape not bearish and 5m RSI not falling.
        """
        cfg = cfg or {}
        side = str((signal or {}).get("side", SUB_MARKET_SIDE)
                    or SUB_MARKET_SIDE).strip().lower()
        is_long = side == "long"
        enabled = str(cfg.get("sub_market_funnel_enabled", "1")).strip().lower() in (
            "1", "true", "yes", "on")
        if not enabled:
            return {"ok": True, "reason": "sub-market funnel off",
                    "meta": {"funnel_score": 4, "funnel_min_score": 0,
                             "fresh_44": True}}

        df_1m = frames.get("1m") if isinstance(frames, dict) else None
        df_5m = frames.get("5m") if isinstance(frames, dict) else None
        if df_1m is None or len(df_1m) < 25:
            return {"ok": False, "reason": "1m funnel data missing", "meta": {}}

        d1 = df_1m.iloc[:-1].copy()
        if len(d1) < 20:
            return {"ok": False, "reason": "1m funnel warmup", "meta": {}}

        o1 = d1["open"].astype(float)
        h1 = d1["high"].astype(float)
        l1 = d1["low"].astype(float)
        c1 = d1["close"].astype(float)
        v1 = d1["volume"].astype(float)

        last_open = float(o1.iloc[-1])
        last_high = float(h1.iloc[-1])
        last_low = float(l1.iloc[-1])
        last_close = float(c1.iloc[-1])
        prev_close = float(c1.iloc[-2])
        prev_low = float(l1.iloc[-2])
        prev_high = float(h1.iloc[-2])

        bar_range = max(last_high - last_low, 1e-12)
        vol_mult = float(cfg.get("sub_market_funnel_volume_mult", "1.0") or 1.0)

        def _candle_ok(o, hi, lo, cl, prev_cl, long_side: bool) -> bool:
            rng = max(hi - lo, 1e-12)
            if long_side:
                bullish = cl > o
                lower_wick = min(o, cl) - lo
                upper_half = cl >= lo + rng * 0.40
                rej = lower_wick >= rng * 0.25
                eng = bullish and o <= prev_cl and cl >= prev_cl
                return bool(bullish and upper_half and (rej or eng))
            bearish = cl < o
            upper_wick = hi - max(o, cl)
            lower_half = cl <= lo + rng * 0.60
            rej = upper_wick >= rng * 0.25
            eng = bearish and o >= prev_cl and cl <= prev_cl
            return bool(bearish and lower_half and (rej or eng))

        funnel_candle_ok = _candle_ok(
            last_open, last_high, last_low, last_close, prev_close, is_long)
        funnel_sweep_ok = bool(last_close > prev_high) if is_long else bool(
            last_close < prev_low)

        vol_avg = float(v1.rolling(20, min_periods=5).mean().iloc[-1])
        funnel_volume_ok = bool(float(v1.iloc[-1]) > vol_avg * vol_mult)

        funnel_trend_ok = True
        trend_reason = "5m n/a"
        if df_5m is not None and len(df_5m) >= 25:
            d5 = df_5m.iloc[:-1].copy()
            if len(d5) >= 20:
                o5 = d5["open"].astype(float)
                c5 = d5["close"].astype(float)
                ema9_5 = c5.ewm(span=9, adjust=False).mean()
                delta5 = c5.diff()
                gain5 = delta5.clip(lower=0.0).rolling(14, min_periods=14).mean()
                loss5 = (-delta5).clip(lower=0.0).rolling(14, min_periods=14).mean()
                rs5 = gain5 / loss5.replace(0.0, np.nan)
                rsi5 = 100.0 - 100.0 / (1.0 + rs5)
                rsi5_now = float(rsi5.iloc[-1]) if pd.notna(rsi5.iloc[-1]) else 50.0
                rsi5_prev = float(rsi5.iloc[-2]) if pd.notna(rsi5.iloc[-2]) else 50.0
                five_bullish = (float(c5.iloc[-1]) > float(o5.iloc[-1])
                                and float(c5.iloc[-1]) > float(ema9_5.iloc[-1]))
                five_bearish = (float(c5.iloc[-1]) < float(o5.iloc[-1])
                                and float(c5.iloc[-1]) < float(ema9_5.iloc[-1]))
                rsi_rising = rsi5_now > rsi5_prev + 0.5
                rsi_falling = rsi5_now < rsi5_prev - 0.5
                if is_long:
                    funnel_trend_ok = bool(not five_bearish and not rsi_falling)
                else:
                    funnel_trend_ok = bool(not five_bullish and not rsi_rising)
                trend_reason = (f"5m bullish={five_bullish} bearish={five_bearish} "
                                f"rsi_rising={rsi_rising} rsi_falling={rsi_falling}")

        flags = {
            "funnel_candle_ok": funnel_candle_ok,
            "funnel_sweep_ok": funnel_sweep_ok,
            "funnel_volume_ok": funnel_volume_ok,
            "funnel_trend_ok": funnel_trend_ok,
        }
        funnel_score = sum(1 for v in flags.values() if v)
        min_score = int(float(cfg.get("sub_market_funnel_min_score", "3") or 3))
        min_score = max(1, min(4, min_score))
        # Importance order: candle trigger > 5m trend veto > volume confirm >
        # sweep bonus. Core flags are mandatory; the sweep alone can complete
        # 4/4 but cannot rescue a missing core condition.
        core_map = {"candle": "funnel_candle_ok", "sweep": "funnel_sweep_ok",
                    "volume": "funnel_volume_ok", "trend": "funnel_trend_ok"}
        raw_core = cfg.get("sub_market_funnel_core_flags", "volume,trend")
        if isinstance(raw_core, (list, tuple)):
            core_names = [str(x).strip().lower() for x in raw_core]
        else:
            core_names = [x.strip().lower()
                          for x in str(raw_core or "").split(",") if x.strip()]
        core_names = [n for n in core_names if n in core_map]
        core_ok = all(bool(flags.get(core_map[n])) for n in core_names)

        prev_score = 0
        fresh = True
        if len(d1) >= 21:
            po1 = float(o1.iloc[-2])
            ph1 = float(h1.iloc[-2])
            pl1 = float(l1.iloc[-2])
            pc1 = float(c1.iloc[-2])
            pprev_close = float(c1.iloc[-3]) if len(d1) >= 3 else pc1
            pprev_low = float(l1.iloc[-3]) if len(d1) >= 3 else pl1
            pprev_high = float(h1.iloc[-3]) if len(d1) >= 3 else ph1
            pcandle_ok = _candle_ok(po1, ph1, pl1, pc1, pprev_close, is_long)
            psweep_ok = bool(pc1 > pprev_high) if is_long else bool(pc1 < pprev_low)
            pvol_avg = float(v1.rolling(20, min_periods=5).mean().iloc[-2])
            pvolume_ok = bool(float(v1.iloc[-2]) > pvol_avg * vol_mult)
            pscore = sum(1 for v in [pcandle_ok, psweep_ok,
                                      pvolume_ok, funnel_trend_ok] if v)
            prev_score = int(pscore)
            fresh = bool(pscore < min_score)

        ok = bool(funnel_score >= min_score and core_ok and fresh)
        side_tag = "LONG" if is_long else "SHORT"
        missing_core = [n for n in core_names if not flags.get(core_map[n])]
        if ok:
            reason = (f"sub-market {side_tag} funnel {funnel_score}/4 "
                      f"(min {min_score}/4, core ok) confirmed fresh "
                      f"(prev {prev_score}/4)")
        elif funnel_score >= min_score and missing_core:
            reason = (f"sub-market {side_tag} funnel {funnel_score}/4 missing "
                      f"core: {', '.join(missing_core)}")
        elif funnel_score >= min_score and core_ok and not fresh:
            reason = (f"sub-market {side_tag} funnel {funnel_score}/4 but prior "
                      f"bar was {prev_score}/4 (waiting for fresh transition)")
        else:
            reason = (f"sub-market {side_tag} funnel {funnel_score}/4 incomplete "
                      f"(need {min_score}/4 with core {','.join(core_names)})")
        flag_str = ",".join(k for k, v in flags.items() if v) or "none"
        meta = {
            "funnel_score": funnel_score,
            "funnel_min_score": min_score,
            "funnel_trend": trend_reason,
            "funnel_side": side,
            "fresh_44": fresh,
            "funnel_fresh": fresh,
            "funnel_prev_score": prev_score,
            "funnel_core": ",".join(core_names),
            "funnel_flags": flag_str,
        }
        meta.update(flags)
        return {"ok": ok, "reason": reason, "meta": meta}


    def _build_sub_feature_lookup(
            self, market: str, frames: dict[str, pd.DataFrame],
            cfg: dict | None = None) -> dict:
        """Build a once-per-market feature lookup table for the current scan
        cycle.

        Computes each feature (KDJ, ATR spike, RSI, ATR%, supertrend,
        exhaustion, volume) exactly once from the available frames so every
        consumer -- scoring, phase confirm, traffic light, entry timing, exit
        logic -- reads identical values instead of recomputing. Results are
        cached per market with a TTL of ``scan_interval_sec`` so a market
        scanned multiple times in one cycle does not recompute.

        Returns a dict keyed by feature name. Missing frames yield neutral
        defaults (never raise).
        """
        cfg = cfg or {}
        now = time.time()
        ttl = float(cfg.get("scan_interval_sec", 60) or 60)
        cached = self._sub_feature_lookup.get(market)
        if cached and (now - float(cached.get("_ts", 0.0) or 0.0)) < ttl:
            return cached

        features: dict[str, Any] = {"market": market, "_ts": now}
        df = (frames or {}).get("1h") or (frames or {}).get("1m") or (frames or {}).get("15m")
        df_15 = (frames or {}).get("15m")
        df_1m = (frames or {}).get("1m")

        # --- KDJ (traffic-light timing) ---
        # kdj_df is passed in already-fetched at the configured sub_market_kdj_tf
        # (default 1h) by the scan path; this builder never refetches.
        kdj_df = df
        kdj_tf = str(cfg.get("sub_market_kdj_tf", "1h") or "1h")
        try:
            krows = None
            # Prefer an already-fetched KDJ df stored on frames by the scan path.
            for key in ("kdj_df", "kdj_1h", "kdj_30m"):
                cand = (frames or {}).get(key)
                if isinstance(cand, pd.DataFrame) and len(cand) >= 3:
                    krows = cand
                    break
            if krows is None and df_15 is not None and len(df_15) >= 3:
                krows = df_15
            if krows is not None:
                kctx = traffic_kdj_context(krows)
                features.update({
                    "kdj_j": kctx.get("j"),
                    "kdj_prev_j": kctx.get("prev_j"),
                    "kdj_slope": kctx.get("slope"),
                    "kdj_trigger": bool(kctx.get("trigger", False)),
                    "kdj_proximity": kctx.get("proximity"),
                    "kdj_continuation": bool(kctx.get("continuation", False)),
                    "kdj_exhaustion": bool(kctx.get("exhaustion", False)),
                    "kdj_state": str(kctx.get("state", "NO_DATA")),
                    "kdj_bars": int(kctx.get("bars", 0) or 0),
                    "kdj_tf": kdj_tf,
                })
        except Exception:
            features.update({
                "kdj_j": None, "kdj_prev_j": None, "kdj_slope": 0.0,
                "kdj_trigger": False, "kdj_proximity": -100.0,
                "kdj_continuation": False, "kdj_exhaustion": False,
                "kdj_state": "NO_DATA", "kdj_bars": 0, "kdj_tf": kdj_tf,
            })

        # --- ATR spike (15m) ---
        try:
            atr_ctx = traffic_atr_spike_context(df_15) if df_15 is not None else {}
            features.update({
                "atr_spike": bool((atr_ctx or {}).get("atr_spike", False)),
                "atr_direction": str((atr_ctx or {}).get("atr_direction", "neutral")),
                "atr_magnitude": (atr_ctx or {}).get("atr_magnitude"),
                "atr_slope_pct": (atr_ctx or {}).get("atr_slope_pct"),
                "atr_slope_stiff": bool((atr_ctx or {}).get("atr_slope_stiff", False)),
            })
        except Exception:
            features.update({
                "atr_spike": False, "atr_direction": "neutral",
                "atr_magnitude": None, "atr_slope_pct": None,
                "atr_slope_stiff": False,
            })

        # --- RSI / ATR% / supertrend from the primary df ---
        if df is not None and len(df) >= 20:
            try:
                d = df.iloc[:-1]
                close = d["close"].astype(float)
                high = d["high"].astype(float)
                low = d["low"].astype(float)
                # RSI (14)
                delta = close.diff()
                gain = delta.clip(lower=0.0).rolling(14, min_periods=14).mean()
                loss = (-delta).clip(lower=0.0).rolling(14, min_periods=14).mean()
                rs = gain / loss.replace(0.0, np.nan)
                rsi = 100.0 - 100.0 / (1.0 + rs)
                features["rsi"] = float(rsi.iloc[-1]) if len(rsi) else 50.0
                # ATR% (14)
                tr = pd.concat([
                    high - low,
                    (high - close.shift(1)).abs(),
                    (low - close.shift(1)).abs(),
                ], axis=1).max(axis=1)
                atr = float(tr.rolling(14, min_periods=14).mean().iloc[-1])
                price = float(close.iloc[-1])
                features["atr_pct"] = (atr / price * 100.0) if (atr > 0 and price > 0) else 0.0
                features["close"] = price
            except Exception:
                features.setdefault("rsi", 50.0)
                features.setdefault("atr_pct", 0.0)
                features.setdefault("close", float(df["close"].iloc[-1]) if len(df) else 0.0)
        else:
            features.setdefault("rsi", 50.0)
            features.setdefault("atr_pct", 0.0)
            features.setdefault("close", 0.0)

        # Volume USDT (24h proxy from available volume)
        try:
            vol = (df or df_1m or pd.DataFrame())
            if vol is not None and len(vol) >= 2:
                v = vol["volume"].astype(float)
                c = vol["close"].astype(float)
                features["volume_usdt"] = float((v.tail(24) * c.tail(24)).sum())
            else:
                features["volume_usdt"] = 0.0
        except Exception:
            features["volume_usdt"] = 0.0

        features["_built"] = now
        self._sub_feature_lookup[market] = features
        return features

    @staticmethod
    def _sub_market_indicator_snapshot(
            frames: dict[str, pd.DataFrame], info: dict,
            market: str | None = None, cfg: dict | None = None) -> dict:
        """Return completed-candle indicators used by the Governor cell.

        Prefers the per-market feature lookup table (built once per cycle) so
        ATR%, RSI and volume are not recomputed here. Falls back to direct
        computation when no lookup is available.
        """
        cfg = cfg or {}
        lookup = {}
        if market:
            try:
                lookup = self._build_sub_feature_lookup(market, frames, cfg)
            except Exception:
                lookup = {}
        snap = {
            "atr_pct": float(lookup.get("atr_pct", 0.0) or 0.0),
            "rsi": float(lookup.get("rsi", 50.0) or 50.0),
            "supertrend": float((info or {}).get("supertrend", 0.0) or 0.0),
            "volume_ratio": 0.0,
            "kdj_state": str(lookup.get("kdj_state", "NO_DATA") or "NO_DATA"),
            "kdj_exhaustion": bool(lookup.get("kdj_exhaustion", False)),
            "kdj_continuation": bool(lookup.get("kdj_continuation", False)),
            "atr_spike": bool(lookup.get("atr_spike", False)),
            "atr_direction": str(lookup.get("atr_direction", "neutral")),
        }
        df = (frames or {}).get("1m")
        if df is None or len(df) < 20:
            return snap
        try:
            volume = df["volume"].astype(float)
            base = float(volume.tail(20).mean())
            if base > 0 and math.isfinite(base):
                snap["volume_ratio"] = min(
                    VOLUME_RATIO_CAP, float(volume.iloc[-1]) / base)
        except (KeyError, TypeError, ValueError, IndexError):
            pass
        return snap

    def _universal_sub_priors(self) -> dict[str, tuple[int, float]]:
        """SOL S/R entry-type priors shared by every SUB market."""
        cache = getattr(self, "_sub_universal_priors", None)
        if cache is not None:
            return cache
        priors: dict[str, tuple[int, float]] = {}
        try:
            data = json.loads(SUB_MARKET_PRIORS_FILE.read_text(encoding="utf-8"))
            for cell, payload in (data.get("cells") or {}).items():
                if not isinstance(payload, dict):
                    continue
                trades = int(payload.get("n", 0) or 0)
                wr = float(payload.get("wr", 0.0) or 0.0)
                if trades > 0:
                    priors[str(cell)] = (trades, wr)
        except (OSError, ValueError, TypeError):
            priors = {}
        self._sub_universal_priors = priors
        return priors

    def _main_governor_priors(self) -> dict[str, tuple[int, float]]:
        """SOL evidence used as the starting prior for a new SUB market.

        Three layers, weakest to strongest:
        1. the embedded legacy pooled priors;
        2. the SOL one-year universal S/R priors;
        3. SOL's live Governor cells, which are the freshest evidence.
        A SUB market's own bucket always wins once it has local samples.
        """
        priors: dict[str, tuple[int, float]] = {}
        governor = getattr(self, "governor", None)
        if governor is None:
            return priors
        priors.update(getattr(governor, "priors", {}) or {})
        priors.update(self._universal_sub_priors())
        for cell, bucket in (getattr(governor, "buckets", {}) or {}).items():
            trades = int(getattr(bucket, "trades", 0) or 0)
            if trades > 0:
                priors[str(cell)] = (trades, float(getattr(bucket, "wr", 0.0)))
        return priors

    @staticmethod
    def _sub_market_governor_path(market: str) -> Path:
        slug = re.sub(r"[^A-Za-z0-9]+", "_", str(market)).strip("_").lower()
        return SUB_MARKET_GOVERNOR_DIR / f"{slug or 'market'}.json"

    def _sub_market_governor(self, market: str) -> Governor | None:
        """Load a market-local Governor seeded with SOL priors."""
        key = str(market or "").upper()
        if not key:
            return None
        cache = getattr(self, "_sub_market_governors", None)
        if cache is None:
            cache = {}
            self._sub_market_governors = cache
        main_market = str(getattr(self, "market", "") or "").upper()
        main_governor = getattr(self, "governor", None)
        if main_governor is not None and key == main_market:
            cache[key] = main_governor
            return main_governor
        governor = cache.get(key)
        if governor is None:
            governor = Governor()
            governor.priors.update(self._main_governor_priors())
            path = self._sub_market_governor_path(key)
            if path.is_file():
                governor.load(path)
            cache[key] = governor
        else:
            # SOL keeps learning while a SUB market is cached. Refresh the
            # fallback priors, but never overwrite the market's own buckets.
            governor.priors.update(self._main_governor_priors())
        return governor

    def _save_sub_market_governor(self, market: str) -> None:
        governor = (getattr(self, "_sub_market_governors", {}) or {}).get(
            str(market or "").upper())
        if governor is None:
            return
        try:
            path = self._sub_market_governor_path(market)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            governor.save(tmp)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except OSError:
            pass

    def _sub_market_governor_verdict(
            self, market: str, strategy_key: str, entry_type: str,
            cfg: dict | None, signal: dict | None = None) -> Any:
        """Grade a SUB signal with that market's Governor, capped by config."""
        cfg = cfg or {}
        if str(cfg.get("governor_sizing", True)).strip().lower() in (
                "0", "false", "no", "off", ""):
            return None
        governor = self._sub_market_governor(market)
        if governor is None:
            return None
        profile = (getattr(self, "strategy_pool", {}) or {}).get(strategy_key)
        timeframe = str(getattr(profile, "timeframe", "") or "1h")
        cap = float(_sub_market_leverage_cap(cfg))
        payload = signal or {}
        gov_side = str(payload.get("side", SUB_MARKET_SIDE)
                        or SUB_MARKET_SIDE).strip().lower()
        if gov_side not in ("long", "short"):
            gov_side = SUB_MARKET_SIDE
        cap = float(_sub_market_leverage_cap(cfg))
        kwargs: dict[str, float] = {}
        atr_pct = float(payload.get("atr_pct", 0.0) or 0.0)
        rsi = float(payload.get("rsi", 0.0) or 0.0)
        supertrend = float(payload.get("supertrend", 0.0) or 0.0)
        volume = float(payload.get("volume_ratio", 0.0) or 0.0)
        if atr_pct > 0:
            kwargs["atr_pct"] = atr_pct
        if 0.0 < rsi <= 100.0:
            kwargs["rsi"] = rsi
        if supertrend != 0.0:
            kwargs["supertrend"] = supertrend
        if volume > 0:
            kwargs["volume"] = volume
        verdict = governor.evaluate(
            gov_side, timeframe, str(entry_type or ""),
            max_leverage=cap, **kwargs)
        min_own = int(cfg.get("governor_min_own_trades", 5) or 5)
        main_governor = getattr(self, "governor", None)
        if (main_governor is not None
                and str(market or "").upper()
                != str(getattr(self, "market", "") or "").upper()
                and int(getattr(verdict, "trades", 0) or 0) < min_own):
            # Until the market has its own sample, SOL evidence is the safer
            # fallback. Local buckets take over automatically at min_own.
            fallback = main_governor.evaluate(
                gov_side, timeframe, str(entry_type or ""),
                max_leverage=cap, **kwargs)
            if int(getattr(fallback, "trades", 0) or 0) > int(
                    getattr(verdict, "trades", 0) or 0):
                fallback.source = "SOL_PRIOR"
                verdict = fallback
        if int(getattr(verdict, "trades", 0) or 0) < 5:
            # Do not boost a cell before it has the minimum evidence sample.
            verdict.size_mult = min(1.0, float(verdict.size_mult))
        return verdict

    def _sub_market_governor_record(
            self, slot: dict, exit_price: float) -> None:
        """Learn from a closed SUB trade in that market's own ledger."""
        market = str((slot or {}).get("market", "") or "").upper()
        strategy_key = str((slot or {}).get("strategy", "") or "")
        entry = float((slot or {}).get("entry_price", 0.0) or 0.0)
        if not market or not strategy_key or entry <= 0 or exit_price <= 0:
            return
        slot_side = str((slot or {}).get("side", SUB_MARKET_SIDE)
                         or SUB_MARKET_SIDE).strip().lower()
        if slot_side not in ("long", "short"):
            slot_side = SUB_MARKET_SIDE
        risk = float((slot or {}).get("risk_per_unit", 0.0) or 0.0)
        if risk <= 0:
            initial_sl = float((slot or {}).get("initial_sl_price", 0.0) or 0.0)
            risk = abs(initial_sl - entry) if initial_sl > 0 else 0.0
        if risk <= 0:
            sl_pct = float((slot or {}).get("sl_pct", 0.0) or 0.0)
            risk = entry * sl_pct / 100.0 if sl_pct > 0 else 0.0
        if risk <= 0:
            return
        reward_r = ((float(exit_price) - entry) if slot_side == "long"
                    else (entry - float(exit_price))) / risk
        if not math.isfinite(reward_r):
            return
        governor = self._sub_market_governor(market)
        if governor is None:
            return
        profile = (getattr(self, "strategy_pool", {}) or {}).get(strategy_key)
        timeframe = str(getattr(profile, "timeframe", "") or "1h")
        atr_pct = float((slot or {}).get("entry_atr_pct", 0.0) or 0.0)
        verdict = governor.record(
            slot_side, timeframe,
            str((slot or {}).get("entry_type", "") or ""),
            reward_r, atr=atr_pct * entry if atr_pct > 0 else 0.0,
            rsi=float((slot or {}).get("entry_rsi", 0.0) or 0.0),
            supertrend=float((slot or {}).get("entry_supertrend", 0.0) or 0.0),
            volume=float((slot or {}).get("entry_volume_ratio", 0.0) or 0.0),
            price=entry)
        if market == str(getattr(self, "market", "") or "").upper():
            self._governor_persist()
        else:
            self._save_sub_market_governor(market)
        dash_logger.info(
            f"🧭 [SUB GOVERNOR] {market} {verdict.cell} n={verdict.trades} "
            f"WR={verdict.wr:.1f}% avgR={verdict.avg_r:+.2f} "
            f"-> L{verdict.level} cap {verdict.leverage:.0f}x "
            f"size x{verdict.size_mult:.2f}")

    def _sub_market_sol_priors_snapshot(self) -> dict:
        try:
            data = json.loads(SUB_MARKET_PRIORS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {"loaded": False, "cells": {}}
        cells = data.get("cells") if isinstance(data, dict) else {}
        cells = cells if isinstance(cells, dict) else {}
        window = data.get("window") if isinstance(data, dict) else {}
        return {
            "loaded": bool(cells),
            "source": str(data.get("source", "SOL/USDT:USDT")),
            "trades": int(data.get("trades", 0) or 0),
            "window_days": int((window or {}).get("days", 0) or 0),
            "cells": {str(key): dict(row) for key, row in cells.items()
                      if isinstance(row, dict)},
        }

    def _sub_market_training_snapshot(self, cfg: dict,
                                      picked_market: str = "",
                                      main_info: dict | None = None) -> dict:
        """Compact TRAINED / TRAINING / MISSING view for the board."""
        cfg = cfg or {}
        markets: list[str] = []
        for sym in cfg.get("sub_markets", []) or []:
            markets.append(str(sym).upper())
        markets.extend(str(slot.get("market", "")).upper()
                       for slot in self.sub_market_slots.values()
                       if slot.get("status") == "open" and slot.get("market"))
        if picked_market:
            markets.append(str(picked_market).upper())
        active = self._sub_market_training_active()
        markets.extend(active)
        ordered: list[str] = []
        for key in markets:
            if key and key not in ordered:
                ordered.append(key)
        statuses: dict[str, dict] = {}
        try:
            store = self._sub_market_training()
            for key in ordered:
                row = store.market(key)
                statuses[key] = {
                    "status": str(row.get("status") or "untrained"),
                    "trained_sides": list(store.trained_sides(key)),
                    "days": int(row.get("days", 0) or 0),
                    "bars": int(row.get("bars", 0) or 0),
                    "trades": int(row.get("trades", 0) or 0),
                    "wr": float(row.get("wr", 0.0) or 0.0),
                    "avg_r": float(row.get("avg_r", 0.0) or 0.0),
                    "trained_at": float(row.get("trained_at", 0.0) or 0.0),
                    "reason": str(row.get("reason", "") or ""),
                }
        except Exception:
            statuses = {}
        trained = sum(1 for row in statuses.values()
                      if row.get("status") == "trained")
        return {
            "enabled": bool(cfg.get("train_enabled", True)),
            "require": bool(cfg.get("train_require", True)),
            "days": int(cfg.get("train_days", 31) or 31),
            "active": active,
            "trained_count": trained,
            "markets": statuses,
        }

    def _sub_market_training(self) -> sub_training.TrainingStore:
        store = getattr(self, "_sub_training_store", None)
        if store is None:
            store = sub_training.TrainingStore(SUB_MARKET_TRAINING_FILE)
            store.load()
            self._sub_training_store = store
        return store

    def _sub_market_training_gate(self, market: str,
                                  cfg: dict | None,
                                  side: str | None = None) -> tuple[bool, str]:
        """Return whether a SUB market is trained for the requested side(s)."""
        cfg = cfg or {}
        if not bool(cfg.get("train_enabled", False)):
            return True, "disabled"
        if not bool(cfg.get("train_require", False)):
            return True, "gate-off"
        try:
            store = self._sub_market_training()
        except Exception:
            return True, "store-unavailable"
        key = str(market or "").upper()
        if side is not None:
            sides = (str(side).strip().lower(),)
            if store.is_trained_for(key, sides):
                return True, "trained"
            return False, store.status(key)
        else:
            sides = self._sub_allowed_sides(cfg)
        if store.is_trained_for(key, sides):
            return True, "trained"
        trained = store.trained_sides(key)
        if any(item in trained for item in sides):
            missing = [item for item in sides if item not in trained]
            return True, f"partial:{','.join(missing)}"
        return False, store.status(key)

    def _sub_market_training_status(self, market: str) -> dict:
        try:
            return self._sub_market_training().market(market)
        except Exception:
            return {}

    def _sub_market_training_active(self) -> list[str]:
        tasks = getattr(self, "_sub_training_tasks", None) or {}
        active = []
        for market, task in list(tasks.items()):
            if task is None or task.done():
                tasks.pop(market, None)
            else:
                active.append(str(market))
        self._sub_training_tasks = tasks
        return active

    def _schedule_sub_market_training(self, market: str,
                                      cfg: dict | None) -> bool:
        """Start one background month-training job for ``market``.

        CPU work runs in a worker thread; fetching is awaited on the loop.
        At most one market trains at a time so the sniper keeps its cadence.
        """
        cfg = cfg or {}
        if not bool(cfg.get("train_enabled", False)):
            return False
        key = str(market or "").upper()
        main = str(getattr(self, "market", "") or "").upper()
        if not key or key == main:
            return False
        active = self._sub_market_training_active()
        if key in active:
            return False
        if active:
            return False
        try:
            store = self._sub_market_training()
        except Exception:
            return False
        if store.is_trained_for(key, self._sub_allowed_sides(cfg)):
            return False
        loop = store.next_loop()
        store.mark_training(key, int(cfg.get("train_days", 31) or 31), loop)
        task = asyncio.create_task(self._train_sub_market_background(
            key, cfg, loop))
        tasks = getattr(self, "_sub_training_tasks", None)
        if tasks is None:
            tasks = {}
            self._sub_training_tasks = tasks
        tasks[key] = task
        dash_logger.info(
            f"🎓 [SUB TRAIN] {key} started loop {loop} "
            f"({int(cfg.get('train_days', 31) or 31)}d paper window)")
        return True

    async def _train_sub_market_background(self, market: str,
                                           cfg: dict, loop: int) -> None:
        try:
            summary = await self._train_sub_market_month(market, cfg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                self._sub_market_training().mark_failed(
                    market, str(exc), loop)
            except Exception:
                pass
            logger.warning("Sub-market training failed for %s: %s", market, exc)
            return
        try:
            self._sub_market_training().mark_trained(market, summary, loop)
        except Exception:
            pass
        dash_logger.info(
            f"✅ [SUB TRAIN] {market} loop {loop}: "
            f"{summary.get('trades', 0)} paper trades, "
            f"WR {summary.get('wr', 0.0):.1f}%, "
            f"avgR {summary.get('avg_r', 0.0):+.2f}")

    async def _train_sub_market_month(self, market: str,
                                      cfg: dict) -> dict:
        """Backtest one causal month and write evidence to the local Governor."""
        key = str(market or "").upper()
        main = str(getattr(self, "market", "") or "").upper()
        if not key or key == main:
            raise RuntimeError("MAIN market cannot be trained as a SUB market")
        days = sub_training.normalize_days(cfg.get("train_days", 31), 31)
        df = await sub_training.fetch_training_candles(
            self.exchange, key, days)
        coverage = sub_training.training_coverage(df, days)
        if not coverage.get("ok"):
            raise RuntimeError(coverage.get("reason") or "insufficient history")
        plugins: dict[str, dict] = {}
        try:
            for strategy_key, _plugin in self._enabled_plugins():
                profile = (getattr(self, "strategy_pool", {}) or {}).get(
                    strategy_key)
                plugins[str(strategy_key)] = {
                    "timeframe": str(getattr(profile, "timeframe", "1h") or "1h"),
                }
        except Exception:
            plugins = {}
        if not plugins:
            raise RuntimeError("no enabled strategies for training")
        from sim.feature_cache import build_feature_cache
        work = df.reset_index(drop=True)
        cache = await asyncio.to_thread(build_feature_cache, work)
        allowed_sides = self._sub_allowed_sides(cfg)
        records_by_side: dict[str, list[dict]] = {}
        for side in allowed_sides:
            simulator = (sub_training.simulate_long_training
                         if side == "long" else
                         sub_training.simulate_short_training)
            records_by_side[side] = await asyncio.to_thread(
                simulator, work, dict(cfg), plugins, cache)
        records = [record for side in allowed_sides
                   for record in records_by_side.get(side, [])]
        governor = self._sub_market_governor(key)
        if governor is None:
            raise RuntimeError("market Governor unavailable")
        wins = 0
        reward_sum = 0.0
        by_strategy: dict[str, int] = {}
        side_summaries: dict[str, dict] = {}
        for rec_side in allowed_sides:
            side_records = records_by_side.get(rec_side, [])
            side_wins = 0
            side_reward = 0.0
            side_strategies: dict[str, int] = {}
            for rec in side_records:
                reward = float(rec.get("reward_r", 0.0) or 0.0)
                side_wins += 1 if reward > 0 else 0
                side_reward += reward
                strategy = str(rec.get("strategy", "") or "")
                side_strategies[strategy] = side_strategies.get(strategy, 0) + 1
            side_count = len(side_records)
            side_summaries[rec_side] = {
                "trades": side_count,
                "wins": side_wins,
                "wr": round(100.0 * side_wins / side_count, 2) if side_count else 0.0,
                "avg_r": round(side_reward / side_count, 4) if side_count else 0.0,
                "strategies": dict(sorted(side_strategies.items())),
            }
        completed_sides = [
            side for side in allowed_sides
            if side_summaries.get(side, {}).get("trades", 0) > 0
        ]
        if not completed_sides:
            raise RuntimeError(
                "SUB training produced no paper trades for configured side(s): "
                + ",".join(allowed_sides))
        for rec in records:
            entry = float(rec.get("price", 0.0) or 0.0)
            atr_pct = float(rec.get("atr_pct", 0.0) or 0.0)
            governor.record(
                str(rec.get("side", SUB_MARKET_SIDE) or SUB_MARKET_SIDE),
                str(rec.get("timeframe", "1h") or "1h"),
                str(rec.get("entry_type", "") or ""),
                float(rec.get("reward_r", 0.0) or 0.0),
                atr=atr_pct * entry if entry > 0 else 0.0,
                rsi=float(rec.get("rsi", 0.0) or 0.0),
                supertrend=float(rec.get("supertrend", 0.0) or 0.0),
                volume=float(rec.get("volume_ratio", 0.0) or 0.0),
                price=entry)
            wins += 1 if float(rec.get("reward_r", 0.0) or 0.0) > 0 else 0
            reward_sum += float(rec.get("reward_r", 0.0) or 0.0)
            strategy = str(rec.get("strategy", "") or "")
            by_strategy[strategy] = by_strategy.get(strategy, 0) + 1
        self._save_sub_market_governor(key)
        trades = len(records)
        return {
            "days": days,
            "bars": int(coverage.get("bars", len(work))),
            "span_days": float(coverage.get("span_days", 0.0)),
            "coverage_pct": float(coverage.get("coverage_pct", 0.0)),
            "start_ts": int(coverage.get("start_ts", 0) or 0),
            "end_ts": int(coverage.get("end_ts", 0) or 0),
            "trades": trades,
            "wins": wins,
            "wr": round(100.0 * wins / trades, 2) if trades else 0.0,
            "avg_r": round(reward_sum / trades, 4) if trades else 0.0,
            "strategies": dict(sorted(by_strategy.items())),
            "trained_sides": completed_sides,
            "side_summaries": side_summaries,
        }

    def _sub_market_training_targets(self, ranked: dict[str, dict],
                                     cfg: dict) -> list[str]:
        """Choose which un-trained markets deserve a training slot next."""
        if not bool(cfg.get("train_enabled", False)):
            return []
        main = str(getattr(self, "market", "") or "").upper()
        targets: list[str] = []
        if str(cfg.get("sub_markets_mode", "auto")) == "custom":
            for sym in cfg.get("sub_markets", []) or []:
                key = str(sym).upper()
                if key and key != main:
                    targets.append(key)
        else:
            ordered = sorted(
                (ranked or {}).items(),
                key=lambda item: self._sub_market_quality_key(item[1], cfg))
            for sym, info in ordered:
                key = str(sym).upper()
                if not key or key == main or not isinstance(info, dict):
                    continue
                min_score = float(cfg.get("min_score", 45.0) or 45.0)
                eligible = False
                for side in self._sub_allowed_sides(cfg):
                    row = self._sub_side_info(info, side, min_score)
                    if float(row.get("score", 0.0) or 0.0) < min_score:
                        continue
                    phase = str(row.get("phase") or "")
                    wanted = (("BULL", "WEAK BULL") if side == "long"
                              else ("BEAR", "WEAK BEAR"))
                    if phase not in wanted:
                        continue
                    if (side == "short"
                            and bool(cfg.get("exhaustion_guard", True))
                            and float(row.get("exhaustion", 0.0) or 0.0)
                            >= float(cfg.get("exhaustion_score", 60.0) or 60.0)):
                        continue
                    eligible = True
                    break
                if not eligible:
                    continue
                targets.append(key)
        try:
            store = self._sub_market_training()
        except Exception:
            return []
        active = set(self._sub_market_training_active())
        out: list[str] = []
        for key in targets:
            if key in active or store.is_trained_for(
                    key, self._sub_allowed_sides(cfg)):
                continue
            if key not in out:
                out.append(key)
        return out[:int(cfg.get("train_markets_per_loop", 1) or 1)]

    async def _sub_market_short_strategy_signal(
            self, market: str, info: dict, cfg: dict | None = None) -> dict | None:
        """Fetch SUB frames and require a fresh signal on an allowed side."""
        cfg = cfg or {}
        allowed, _status = self._sub_market_training_gate(market, cfg)
        if not allowed:
            logger.debug("Sub-market %s waiting for training (%s)",
                         market, _status)
            return None
        frames = await self._fetch_sub_market_frames(market)
        if not frames:
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] SUB_FRAMES_EMPTY {market} timeframes={list(self._sub_market_strategy_timeframes())}\n")
            logger.debug("Sub-market %s no frames fetched", market)
            return None
        candidate = dict(info or {})
        candidate["market"] = market
        candidate["direction_mode"] = self._sub_direction_mode(cfg)
        allowed_sides = self._sub_allowed_sides(cfg)
        signal = self._evaluate_sub_market_strategy_frames(
            frames, candidate, allowed_sides=allowed_sides)
        if not signal:
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _n1 = len(frames.get("1m")) if frames.get("1m") is not None else -1
                _n5 = len(frames.get("5m")) if frames.get("5m") is not None else -1
                _n15 = len(frames.get("15m")) if frames.get("15m") is not None else -1
                _df.write(f"[DEBUG {time.time()}] SUB_NO_STRATEGY {market} 1m={_n1} 5m={_n5} 15m={_n15}\n")
            logger.debug("Sub-market %s no strategy signal", market)
            return None
        signal_side = str(signal.get("side", SUB_MARKET_SIDE)
                          or SUB_MARKET_SIDE).strip().lower()
        side_trained, training_status = self._sub_market_training_gate(
            market, cfg, side=signal_side)
        if not side_trained:
            self._schedule_sub_market_training(market, cfg)
            logger.debug("Sub-market %s %s side waiting for training (%s)",
                         market, signal_side, training_status)
            return None
        timing = self._sub_market_entry_timing(frames, candidate, signal, cfg)
        if not timing.get("ok"):
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] TIMING_FAIL {market} reason={timing.get('reason')}\n")
            logger.debug(
                "Sub-market %s entry delayed: %s", market, timing.get("reason"))
            return None
        signal.update(timing.get("meta") or {})
        signal["timing_reason"] = str(timing.get("reason") or "")

        funnel = self._sub_market_funnel_confirm(frames, signal, cfg)
        dash_logger.info(
            "[SUB FUNNEL] %s score=%d/%d ok=%s reason=%s",
            market, funnel.get("meta", {}).get("funnel_score", 0),
            funnel.get("meta", {}).get("funnel_min_score", 4),
            funnel.get("ok"), funnel.get("reason"))
        if not funnel.get("ok"):
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _meta = funnel.get("meta", {}) or {}
                _df.write(f"[DEBUG {time.time()}] FUNNEL_FAIL {market} "
                          f"score={_meta.get('funnel_score',0)}/4 "
                          f"min={_meta.get('funnel_min_score',3)} "
                          f"fresh={bool(_meta.get('funnel_fresh',False))} "
                          f"flags={_meta.get('funnel_flags','none')} "
                          f"core={_meta.get('funnel_core','')} "
                          f"reason={funnel.get('reason')}\n")
            logger.debug(
                "Sub-market %s entry delayed: %s", market, funnel.get("reason"))
            return None
        try:
            _fm = funnel.get("meta") or {}
            with open(str(SUB_DEBUG_LOG), "a") as _pf:
                _pf.write(f"[DEBUG {time.time()}] SUB_FUNNEL_OK {market} "
                          f"side={str(signal.get('side','')).lower()} "
                          f"strategy={signal.get('strategy','')} "
                          f"entry={signal.get('entry_type','')} "
                          f"score={_fm.get('funnel_score',0)}/4 "
                          f"min={_fm.get('funnel_min_score',3)} "
                          f"flags={_fm.get('funnel_flags','none')}\n")
        except OSError:
            pass
        signal.update(funnel.get("meta") or {})
        signal["funnel_reason"] = str(funnel.get("reason") or "")
        snapshot = self._sub_market_indicator_snapshot(
            frames, candidate,
            market=market, cfg=cfg)
        signal.update(snapshot)
        if not self._sub_side_allowed(cfg, signal_side):
            logger.debug("Sub-market %s rejected disallowed strategy side %s",
                         market, signal_side)
            return None
        # RSI and ATR are timing/volatility context, not permission gates.
        # Traffic permission plus the timing/funnel checks above own entry.
        verdict = self._sub_market_governor_verdict(
            market, str(signal.get("strategy", "") or ""),
            str(signal.get("entry_type", "") or ""), cfg, signal)
        if verdict is not None:
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] GOVERNOR {market} cell={verdict.cell} level={verdict.level} wr={verdict.wr} avg_r={getattr(verdict,'avg_r','?')}\n")
            signal.update({
                "governor_cell": str(verdict.cell),
                "governor_level": int(verdict.level),
                "governor_leverage": float(verdict.leverage),
                "governor_size_mult": float(verdict.size_mult),
                "governor_wr": float(verdict.wr),
                "governor_trades": int(verdict.trades),
                "governor_source": str(verdict.source),
                "governor_market": str(market).upper(),
            })
        return signal

    # ------------------------------------------------------------------
    # Sub-market auto-sniper (multi-market bearish trend rotation)
    # ------------------------------------------------------------------
    def _sub_market_config(self) -> dict:
        """Read auto-sniper configuration: persisted JSON overrides env."""
        config_schema = "vultr.sub-market-config.v3"
        cfg = {
            "schema": config_schema,
            "enabled": os.getenv("SUB_MARKET_AUTO_SNIPE", "0").strip().lower()
                       in ("1", "true", "yes", "on"),
            "direction_mode": os.getenv(
                "SUB_MARKET_DIRECTION_MODE", "short"),
            "main_market": os.getenv("SUB_MARKET_MAIN", DEFAULT_MARKET),
            "sub_market_auto_pick": os.getenv("SUB_MARKET_AUTO_PICK", "1").strip().lower()
                                    in ("1", "true", "yes", "on"),
            # Autonomous mode: when ON the engine self-computes SL/TP (ATR),
            # entry size (risk % of ATR), leverage (governor + vol scale) and
            # ladder range/chunks (ATR-scaled) — no manual params to tune.
            "autonomous_mode": os.getenv("SUB_MARKET_AUTONOMOUS_MODE", "1").strip().lower()
                                in ("1", "true", "yes", "on"),
            "sub_market_pool_limit": int(
                os.getenv("SUB_MARKET_POOL_LIMIT", "10") or 10),
            "sub_market_candidate_pools": {
                "metals": ["XAU/USDT:USDT", "XAG/USDT:USDT", "XAUT/USDT:USDT", "PAXG/USDT:USDT"],
                "company": ["SOXL/USDT:USDT", "SNDK/USDT:USDT", "SKHYNIX/USDT:USDT", "MU/USDT:USDT", "QQQ/USDT:USDT", "NVDA/USDT:USDT", "SOXS/USDT:USDT", "SKHY/USDT:USDT", "EWY/USDT:USDT", "OPENAI/USDT:USDT", "SPCX/USDT:USDT", "SPY/USDT:USDT", "INTC/USDT:USDT", "DRAM/USDT:USDT", "SAMSUNG/USDT:USDT", "CRCL/USDT:USDT", "ORCL/USDT:USDT", "AVGO/USDT:USDT", "MSTR/USDT:USDT", "COIN/USDT:USDT", "TSLA/USDT:USDT"],
                "altcoins_memecoins": ["ZEC/USDT:USDT", "XRP/USDT:USDT", "DOGE/USDT:USDT", "HYPE/USDT:USDT", "NEAR/USDT:USDT", "ANT/USDT:USDT", "SUI/USDT:USDT", "EDEN/USDT:USDT", "LINK/USDT:USDT", "LTC/USDT:USDT", "BNB/USDT:USDT", "PEPE/USDT:USDT", "UNI/USDT:USDT", "BZ/USDT:USDT", "AAVE/USDT:USDT", "WLD/USDT:USDT", "SNXX/USDT:USDT", "PUMP/USDT:USDT", "AVAX/USDT:USDT", "BCH/USDT:USDT", "INJ/USDT:USDT", "O/USDT:USDT", "TRUMP/USDT:USDT", "ONDO/USDT:USDT", "PIEVERSE/USDT:USDT", "XLM/USDT:USDT", "BTW/USDT:USDT", "TAO/USDT:USDT", "TRX/USDT:USDT", "ADA/USDT:USDT", "BR/USDT:USDT", "INIT/USDT:USDT", "ETC/USDT:USDT", "CL/USDT:USDT", "TIA/USDT:USDT", "WLFI/USDT:USDT", "STRK/USDT:USDT"],
            },
            "min_score": float(os.getenv("SUB_MARKET_MIN_SCORE", "45") or 45),
            "switch_score_gap": float(os.getenv("SUB_MARKET_SWITCH_GAP", "12") or 12),
            "scan_interval_sec": int(os.getenv("SUB_MARKET_SCAN_INTERVAL", "60") or 60),
            "cooldown_sec": int(os.getenv("SUB_MARKET_COOLDOWN", "300") or 300),
            "max_markets": int(os.getenv("SUB_MARKET_MAX_MARKETS", "3") or 60),
            "strategy_checks": int(
                os.getenv("SUB_MARKET_STRATEGY_CHECKS", "3") or 12),
            "risk_pct": float(os.getenv("SUB_MARKET_RISK_PCT", "0.5") or 0.5),
            "risk_mode": os.getenv("SUB_MARKET_RISK_MODE", "adaptive"),
            "risk_vol_ref_pct": float(os.getenv("SUB_MARKET_RISK_VOL_REF_PCT", "2.0") or 2.0),
            "budget_pct": float(os.getenv("SUB_MARKET_BUDGET_PCT", "60") or 60),
            "slot_margin_pct": float(
                os.getenv("SUB_MARKET_SLOT_MARGIN_PCT", "20") or 20),
            "sl_pct": float(os.getenv("SUB_MARKET_SL_PCT", "5.0") or 5.0),
            "tp_pct": float(os.getenv("SUB_MARKET_TP_PCT", "4.0") or 4.0),
            "exit_score": float(os.getenv("SUB_MARKET_EXIT_SCORE", "25") or 25),
            "leverage": int(os.getenv("SUB_MARKET_LEVERAGE", "5") or 5),
            "sub_market_long_max_leverage": int(
                os.getenv("SUB_MARKET_LONG_MAX_LEVERAGE", "2") or 2),
            "exit_probe": os.getenv("SUB_MARKET_EXIT_PROBE", "0").strip().lower()
                          in ("1", "true", "yes", "on"),
            "entry_timing": os.getenv("SUB_MARKET_ENTRY_TIMING", "1").strip().lower()
                            in ("1", "true", "yes", "on"),
            "bounce_reject": os.getenv("SUB_MARKET_BOUNCE_REJECT", "1").strip().lower()
                             in ("1", "true", "yes", "on"),
            "governor_sizing": os.getenv("SUB_MARKET_GOVERNOR_SIZING", "1").strip().lower()
                               in ("1", "true", "yes", "on"),
            "governor_min_own_trades": int(
                os.getenv("SUB_MARKET_GOVERNOR_MIN_OWN_TRADES", "5") or 5),
            "volatility_guard": os.getenv("SUB_MARKET_VOLATILITY_GUARD", "1").strip().lower()
                                in ("1", "true", "yes", "on"),
            "max_atr_pct": float(os.getenv("SUB_MARKET_MAX_ATR_PCT", "2.5") or 2.5),
            "atr_sl_mult": float(os.getenv("SUB_MARKET_ATR_SL_MULT", "1.5") or 1.5),
            "max_sl_pct": float(os.getenv("SUB_MARKET_MAX_SL_PCT", "6.0") or 6.0),
            # ATR-based SL/TP mode (autonomous default): sizes SL from ATR14
            # on sl_atr_tf so stops widen in volatile alt/meme moves and
            # tighten in calm ones — no hardcoded % to tune. TP1 always equals
            # SL distance (1R); kept separate from max_sl_pct cap.
            "sl_mode": os.getenv("SUB_MARKET_SL_MODE", "atr_based"),
            "sl_atr_tf": os.getenv("SUB_MARKET_SL_ATR_TF", "4h"),
            "sl_atr_mult": float(os.getenv("SUB_MARKET_SL_ATR_MULT", "1.5") or 1.5),
            "sl_atr_floor_pct": float(
                os.getenv("SUB_MARKET_SL_ATR_FLOOR_PCT", "1.0") or 1.0),
            "sl_atr_cap_pct": float(
                os.getenv("SUB_MARKET_SL_ATR_CAP_PCT", "6.0") or 6.0),
            "max_chase_atr": float(
                os.getenv("SUB_MARKET_MAX_CHASE_ATR", "6.0") or 6.0),
            "sub_market_funnel_enabled": os.getenv(
                "SUB_MARKET_FUNNEL_ENABLED", "1").strip().lower()
                in ("1", "true", "yes", "on"),
            "sub_market_funnel_min_score": float(
                os.getenv("SUB_MARKET_FUNNEL_MIN_SCORE", "2") or 2),
            "sub_market_funnel_core_flags": os.getenv(
                "SUB_MARKET_FUNNEL_CORE", "volume,trend"),
            "sub_market_funnel_volume_mult": float(
                os.getenv("SUB_MARKET_FUNNEL_VOLUME_MULT", "1.0") or 1.0),
            "sub_market_phase_confirm_enabled": os.getenv(
                "SUB_PHASE_CONFIRM", "1").strip().lower()
                in ("1", "true", "yes", "on"),
            "sub_market_phase_confirm_bars": int(
                os.getenv("SUB_PHASE_CONFIRM_BARS", "3") or 3),
            "sub_market_phase_confirm_min": int(
                os.getenv("SUB_PHASE_CONFIRM_MIN", "2") or 2),
            "sub_market_phase_confirm_long_bars": int(
                os.getenv("SUB_PHASE_CONFIRM_LONG_BARS", "6") or 6),
            "sub_market_phase_confirm_long_min": int(
                os.getenv("SUB_PHASE_CONFIRM_LONG_MIN", "4") or 4),
            "sub_market_min_volume_usdt": float(
                os.getenv("SUB_MARKET_MIN_VOLUME_USDT", "2000000") or 2000000),
            "sub_market_rsi_floor": float(
                os.getenv("SUB_MARKET_RSI_FLOOR", "60") or 60),
            "sub_market_phase_mode": os.getenv(
                "SUB_MARKET_PHASE_MODE", "confirm_flex"),
            "sub_market_hold_phase": os.getenv(
                "SUB_MARKET_HOLD_PHASE", "bearish"),
            "sub_market_kdj_tf": os.getenv(
                "SUB_MARKET_KDJ_TF", "1h"),
            "sub_market_phase_exit_grace_scans": int(
                os.getenv("SUB_MARKET_PHASE_EXIT_GRACE", "2") or 2),
            "sub_market_max_hold_min": float(
                os.getenv("SUB_MARKET_MAX_HOLD_MIN", "0") or 0),
            "sub_market_spread_guard": os.getenv(
                "SUB_MARKET_SPREAD_GUARD", "1").strip().lower()
                in ("1", "true", "yes", "on"),
            "sub_market_max_spread_pct": float(
                os.getenv("SUB_MARKET_MAX_SPREAD_PCT", "0.5") or 0.5),
            "sub_market_spread_fail_open": os.getenv(
                "SUB_MARKET_SPREAD_FAIL_OPEN", "0").strip().lower()
                in ("1", "true", "yes", "on"),
            "sub_market_max_slippage_pct": float(
                os.getenv("SUB_MARKET_MAX_SLIPPAGE_PCT", "1.0") or 1.0),
            "sub_market_exchange_tp": os.getenv(
                "SUB_MARKET_EXCHANGE_TP", "1").strip().lower()
                in ("1", "true", "yes", "on"),
            "exhaustion_guard": os.getenv(
                "SUB_MARKET_EXHAUSTION_GUARD", "1").strip().lower()
                in ("1", "true", "yes", "on"),
            "exhaustion_score": float(
                os.getenv("SUB_MARKET_EXHAUSTION_SCORE", "60") or 60),
            "train_enabled": os.getenv(
                "SUB_TRAIN_ENABLED", "0").strip().lower()
                in ("1", "true", "yes", "on"),
            "train_require": os.getenv(
                "SUB_TRAIN_REQUIRE", "0").strip().lower()
                in ("1", "true", "yes", "on"),
            "train_days": sub_training.normalize_days(
                os.getenv("SUB_TRAIN_DAYS", "31"), 31),
            "train_markets_per_loop": int(
                os.getenv("SUB_TRAIN_MARKETS_PER_LOOP", "1") or 1),
        }
        try:
            if SUB_MARKET_CONFIG_FILE.is_file():
                saved = json.loads(SUB_MARKET_CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    migrated = False
                    if (not saved.get("schema")
                            and int(saved.get("leverage", 5) or 5) == 3):
                        saved["leverage"] = 5
                        saved["schema"] = config_schema
                        migrated = True
                    cfg.update(saved)
                    if migrated:
                        tmp = SUB_MARKET_CONFIG_FILE.with_suffix(".json.tmp")
                        tmp.write_text(json.dumps(saved, indent=2) + "\n",
                                       encoding="utf-8")
                        os.chmod(tmp, 0o600)
                        os.replace(tmp, SUB_MARKET_CONFIG_FILE)
        except (OSError, ValueError):
            pass
        # "auto" follows the trained engine market so the two selectors stay
        # aligned when the operator changes the main market in the TUI.
        if str(cfg.get("main_market", "")).strip().lower() == "auto":
            cfg["main_market"] = str(getattr(self, "market", DEFAULT_MARKET))
        # Normalize sub-market selection.
        cfg["sub_markets_mode"] = str(cfg.get("sub_markets_mode", "custom")).strip().lower()
        if cfg["sub_markets_mode"] not in ("auto", "custom"):
            cfg["sub_markets_mode"] = "auto"
        raw = cfg.get("sub_markets", [])
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split(",") if x.strip()]
        elif not isinstance(raw, list):
            raw = []
        # Canonicalize the typed mapping and derive the flat scan list from it
        # (metals / company / altcoins_memecoins), so the two never drift.
        types = cfg.get("sub_market_types")
        typed: list[str] = []
        normalized_types: dict[str, list[str]] = {}
        if isinstance(types, dict):
            for raw_type, entry in types.items():
                pool_type = _canonical_sub_market_type(raw_type)
                symbols = _sub_market_pool_symbols(entry)
                if not pool_type or not symbols:
                    continue
                bucket = normalized_types.setdefault(pool_type, [])
                for symbol in symbols:
                    if symbol not in bucket:
                        bucket.append(symbol)
                    if symbol not in typed:
                        typed.append(symbol)
        cfg["sub_market_types"] = normalized_types
        combined = typed or raw
        cfg["sub_markets"] = ([str(x).strip().upper() for x in combined if str(x).strip()]
                              or ["XAU/USDT:USDT", "SKHYNIX/USDT:USDT", "DOGE/USDT:USDT"])
        cfg["sub_market_auto_pick"] = str(
            cfg.get("sub_market_auto_pick", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        pools = cfg.get("sub_market_candidate_pools")
        if not isinstance(pools, dict):
            pools = {}
        normalized_pools: dict[str, list[str]] = {}
        for raw_type, raw_symbols in pools.items():
            pool_type = _canonical_sub_market_type(raw_type)
            symbols = _sub_market_pool_symbols(raw_symbols)
            if not pool_type or not symbols:
                continue
            bucket = normalized_pools.setdefault(pool_type, [])
            for symbol in symbols:
                if symbol not in bucket:
                    bucket.append(symbol)
        cfg["sub_market_candidate_pools"] = normalized_pools
        # Cap candidates scanned per type to avoid scan lag (max 10 default).
        cfg["sub_market_pool_limit"] = max(
            1, min(30, int(cfg.get("sub_market_pool_limit", 10) or 10)))
        cfg["sub_market_funnel_min_score"] = max(
            1.0, min(4.0, float(cfg.get("sub_market_funnel_min_score", 2) or 2)))
        core = cfg.get("sub_market_funnel_core_flags", "volume,trend")
        if isinstance(core, (list, tuple)):
            core = ",".join(str(x) for x in core)
        cfg["sub_market_funnel_core_flags"] = str(
            core or "volume,trend").strip().lower()
        cfg["sub_market_phase_confirm_bars"] = max(
            2, min(20, int(cfg.get("sub_market_phase_confirm_bars", 3) or 3)))
        cfg["sub_market_phase_confirm_min"] = max(
            1, min(cfg["sub_market_phase_confirm_bars"],
                   int(cfg.get("sub_market_phase_confirm_min", 2) or 2)))
        cfg["sub_market_phase_confirm_long_bars"] = max(
            cfg["sub_market_phase_confirm_bars"],
            min(40, int(cfg.get("sub_market_phase_confirm_long_bars", 6) or 6)))
        cfg["sub_market_phase_confirm_long_min"] = max(
            1, min(cfg["sub_market_phase_confirm_long_bars"],
                   int(cfg.get("sub_market_phase_confirm_long_min", 4) or 4)))
        cfg["sub_market_rsi_floor"] = max(
            SHORT_ENTRY_RSI_FLOOR,
            min(100.0, float(cfg.get("sub_market_rsi_floor", 60.0) or 60.0)))
        cfg["risk_pct"] = max(0.05, min(5.0, float(cfg.get("risk_pct", 1.0) or 1.0)))
        cfg["direction_mode"] = governor_mod.normalize_direction_mode(
            str(cfg.get("direction_mode", "short") or "short"), "short")
        cfg["budget_pct"] = max(
            5.0, min(100.0, float(cfg.get("budget_pct", 60.0) or 60.0)))
        cfg["slot_margin_pct"] = max(
            1.0, min(100.0, float(cfg.get("slot_margin_pct", 20.0) or 20.0)))
        cfg["sl_pct"] = max(0.25, min(10.0, float(cfg.get("sl_pct", 5.0) or 5.0)))
        cfg["tp_pct"] = max(0.5, min(25.0, float(cfg.get("tp_pct", 4.0) or 4.0)))
        cfg["exit_score"] = max(0.0, min(100.0, float(cfg.get("exit_score", 25) or 25)))
        cfg["sub_market_phase_mode"] = str(
            cfg.get("sub_market_phase_mode", "confirm_flex")
            or "confirm_flex").strip().lower()
        if cfg["sub_market_phase_mode"] not in ("confirm_flex", "strict"):
            cfg["sub_market_phase_mode"] = "confirm_flex"
        cfg["sub_market_hold_phase"] = str(
            cfg.get("sub_market_hold_phase", "bearish")
            or "bearish").strip().lower()
        if cfg["sub_market_hold_phase"] not in ("bearish", "any"):
            cfg["sub_market_hold_phase"] = "bearish"
        # KDJ timeframe for the traffic-light exhaustion guard.
        _kdj_tf = str(cfg.get("sub_market_kdj_tf", "30m") or "30m").strip().lower()
        if _kdj_tf not in TF_SECONDS:
            logger.warning("sub_market_kdj_tf=%s not in TF_SECONDS; defaulting to 30m", _kdj_tf)
            _kdj_tf = "30m"
        cfg["sub_market_kdj_tf"] = _kdj_tf
        cfg["sub_market_phase_exit_grace_scans"] = max(
            1, min(10, int(cfg.get("sub_market_phase_exit_grace_scans", 2) or 2)))
        cfg["sub_market_max_hold_min"] = max(
            0.0, min(4320.0, float(cfg.get("sub_market_max_hold_min", 0) or 0)))
        cfg["sub_market_spread_guard"] = str(
            cfg.get("sub_market_spread_guard", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["sub_market_spread_fail_open"] = str(
            cfg.get("sub_market_spread_fail_open", False)).strip().lower() in (
                "1", "true", "yes", "on")
        cfg["sub_market_max_spread_pct"] = max(
            0.01, min(5.0, float(cfg.get("sub_market_max_spread_pct", 0.5) or 0.5)))
        cfg["sub_market_max_slippage_pct"] = max(
            0.0, min(5.0, float(cfg.get("sub_market_max_slippage_pct", 1.0) or 1.0)))
        cfg["sub_market_exchange_tp"] = str(
            cfg.get("sub_market_exchange_tp", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["leverage"] = _sub_market_leverage_cap(cfg)
        cfg["sub_market_long_max_leverage"] = max(
            1, min(20, int(cfg.get("sub_market_long_max_leverage", 2) or 2)))
        # Swing sleeves are retired from the active book. Keep the legacy
        # config keys readable but force the allocation off so persisted old
        # settings cannot reopen extra slots.
        cfg["swing_enabled"] = False
        cfg["swing_tf"] = str(cfg.get("swing_tf", "1h") or "1h").strip().lower()
        if cfg["swing_tf"] not in ("1h", "4h", "15m"):
            cfg["swing_tf"] = "1h"
        cfg["swing_hold_hours"] = max(
            1, min(720, int(cfg.get("swing_hold_hours", 48) or 48)))
        cfg["swing_sl_atr_mult"] = max(
            0.5, min(10.0, float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0)))
        cfg["swing_tp_atr_mult"] = max(
            0.5, min(20.0, float(cfg.get("swing_tp_atr_mult", 4.0) or 4.0)))
        cfg["swing_risk_pct"] = max(
            0.05, min(10.0, float(cfg.get("swing_risk_pct", 1.0) or 1.0)))
        cfg["swing_min_score"] = max(
            1.0, min(100.0, float(cfg.get("swing_min_score", 45.0) or 45.0)))
        cfg["swing_auto_pick"] = str(
            cfg.get("swing_auto_pick", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["swing_budget_pct"] = max(
            5.0, min(100.0, float(cfg.get("swing_budget_pct", 30.0) or 30.0)))
        cfg["swing_slot_margin_pct"] = max(
            1.0, min(100.0, float(cfg.get("swing_slot_margin_pct", 10.0) or 10.0)))
        cfg["swing_leverage"] = max(1, min(20, int(cfg.get("swing_leverage", 3) or 3)))
        cfg["swing_long_max_leverage"] = max(
            1, min(20, int(cfg.get("swing_long_max_leverage", 2) or 2)))
        cfg["swing_pool_limit"] = max(
            1, min(30, int(cfg.get("swing_pool_limit", 10) or 10)))
        cfg["strategy_checks"] = max(
            1, min(40, int(cfg.get("strategy_checks", 12) or 12)))
        cfg["entry_timing"] = str(cfg.get("entry_timing", True)).strip().lower() not in (
            "0", "false", "no", "off", "")
        cfg["bounce_reject"] = str(cfg.get("bounce_reject", True)).strip().lower() not in (
            "0", "false", "no", "off", "")
        cfg["governor_sizing"] = str(
            cfg.get("governor_sizing", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["governor_min_own_trades"] = max(
            1, min(50, int(cfg.get("governor_min_own_trades", 5) or 5)))
        cfg["volatility_guard"] = str(
            cfg.get("volatility_guard", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["max_atr_pct"] = max(
            0.1, min(20.0, float(cfg.get("max_atr_pct", 2.5) or 2.5)))
        cfg["atr_sl_mult"] = max(
            0.5, min(5.0, float(cfg.get("atr_sl_mult", 1.5) or 1.5)))
        cfg["max_sl_pct"] = max(
            0.5, min(20.0, float(cfg.get("max_sl_pct", 6.0) or 6.0)))
        cfg["max_chase_atr"] = max(
            0.5, min(6.0, float(cfg.get("max_chase_atr", 1.8) or 1.8)))
        cfg["exhaustion_guard"] = str(
            cfg.get("exhaustion_guard", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["exhaustion_score"] = max(
            0.0, min(100.0, float(cfg.get("exhaustion_score", 60) or 60)))
        cfg["train_enabled"] = str(
            cfg.get("train_enabled", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["train_require"] = str(
            cfg.get("train_require", True)).strip().lower() not in (
                "0", "false", "no", "off", "")
        cfg["train_days"] = sub_training.normalize_days(
            cfg.get("train_days", 31), 31)
        cfg["train_markets_per_loop"] = max(
            1, min(5, int(cfg.get("train_markets_per_loop", 1) or 1)))
        return cfg

    def _validate_sub_market_volume(self, cfg: dict, ranked: dict[str, dict]) -> None:
        """Validate that user-selected sub-markets meet the volume barrier.

        Logs clear warnings for any curated sub-market that is missing from
        scan results or below the 10M USDT volume gate, so the operator knows
        to swap it out rather than wondering why no entries fire.
        """
        min_vol = float(cfg.get("sub_market_min_volume_usdt", 10000000) or 10000000)
        selected = cfg.get("sub_markets", []) or []
        if not selected:
            return
        eligible: list[tuple[str, float]] = []
        low_volume: list[tuple[str, float]] = []
        missing: list[str] = []
        for sym in selected:
            info = ranked.get(sym)
            if not isinstance(info, dict):
                missing.append(sym)
                continue
            vol_usdt = float(info.get("volume_usdt", 0.0) or 0.0)
            if vol_usdt >= min_vol:
                eligible.append((sym, vol_usdt))
            else:
                low_volume.append((sym, vol_usdt))
        if eligible:
            dash_logger.info(
                "[SUB VOLUME] eligible sub-markets: %s",
                ", ".join(f"{s}(${v:,.0f})" for s, v in eligible))
        if low_volume:
            payload = ", ".join(f"{s}(${v:,.0f})" for s, v in low_volume)
            dash_logger.warning(
                "[SUB VOLUME] below $%.0fM 24h volume (swap these out): %s",
                min_vol / 1e6, payload)
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] SUB_VOLUME_LOW {payload}\n")
        if missing:
            payload = ", ".join(missing)
            dash_logger.warning(
                "[SUB VOLUME] missing from scan (not tradeable this cycle): %s",
                payload)
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] SUB_VOLUME_MISSING {payload}\n")

    def _sub_market_is_available(
            self, sym: str, ranked: dict[str, dict] | None = None) -> bool:
        """True when ``sym`` is an active USDT perpetual swap we can trade.

        Uses the exchange's loaded market map when present, and falls back to
        the latest scan result while markets are still loading. Returns True
        only when nothing can disprove availability, so a transient scan gap
        never disables a valid operator-selected market.
        """
        sym = str(sym or "").strip().upper()
        if not sym:
            return False
        markets = getattr(self.exchange, "markets", {}) or {}
        if markets:
            spec = markets.get(sym)
            if not isinstance(spec, dict):
                return False
            return (bool(spec.get("active", True))
                    and bool(spec.get("swap"))
                    and str(spec.get("settle", "")).lower()
                    == str(self.settle).lower())
        if isinstance(ranked, dict):
            return sym in ranked
        return True

    def _resolve_custom_sub_markets(
            self, cfg: dict,
            ranked: dict[str, dict] | None = None) -> tuple[list[str], list[str]]:
        """Split operator-selected markets into usable vs. unavailable ones.

        Unavailable (delisted/inactive/wrong-settle or missing from the latest
        scan) markets are disabled for the cycle instead of raising, so the
        remaining selected markets keep trading and the bot never errors on a
        stale symbol.
        """
        requested = [str(s).strip().upper() for s in (cfg.get("sub_markets") or [])
                     if str(s).strip()]
        usable: list[str] = []
        disabled: list[str] = []
        for sym in requested:
            if self._sub_market_is_available(sym, ranked):
                usable.append(sym)
            else:
                disabled.append(sym)
        if disabled:
            dash_logger.warning(
                "[SUB CUSTOM] unavailable/inactive markets disabled: %s",
                ", ".join(disabled))
            try:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(
                        f"[DEBUG {time.time()}] SUB_CUSTOM_DISABLED "
                        f"{', '.join(disabled)} usable="
                        f"{', '.join(usable) or 'none'}\n")
            except OSError:
                pass
        return usable, disabled

    def _auto_pick_sub_markets(
            self, cfg: dict, ranked: dict[str, dict],
            main_bias: str, main_phase: str = "") -> list[str]:
        """Pick the best market for each configured type pool.

        The configured short/long/both mode ranks each pool. The per-market
        traffic light and strategy funnel own actual permission/timing.
        """
        pools = self._sub_market_type_pools(cfg)
        if not pools:
            return list(cfg.get("sub_markets", []) or [])
        main_key = str(main_phase or main_bias or "NEUTRAL").strip().upper()
        min_score = float(cfg.get("min_score", 45.0) or 45.0)
        mode = self._sub_direction_mode(cfg)
        allowed_sides = self._sub_allowed_sides(cfg)
        picks: list[str] = []
        detail: list[str] = []
        for pool_type, symbols in pools.items():
            best_sym = ""
            best_key: tuple[float, float, float] = (float("-inf"),) * 3
            best_phase = ""
            best_side = allowed_sides[0]
            exhausted_skipped: list[str] = []
            for sym in symbols:
                info = ranked.get(sym)
                if not isinstance(info, dict):
                    continue
                for side in allowed_sides:
                    row = self._sub_side_info(info, side, min_score)
                    phase = self._normalized_phase(row.get("phase") or "NEUTRAL")
                    # Skip KDJ-exhausted markets -- they are not tradable.
                    # This is the "snipe the tradable market" filter: only
                    # non-exhausted setups are eligible for auto-pick.
                    if bool(row.get("exhausted")) or bool(
                            row.get("kdj_exhaustion")):
                        exhausted_skipped.append(f"{sym}:{side}")
                        continue
                    score = float(row.get("score", 0.0) or 0.0)
                    wanted_weak = "WEAK BULL" if side == "long" else "WEAK BEAR"
                    phase_priority = 2.0 if phase == wanted_weak else 1.0
                    quality = self._sub_market_quality_score(row, cfg)
                    key = (quality, score, phase_priority)
                    if key > best_key:
                        best_key = key
                        best_sym = str(sym)
                        best_phase = f"{side.upper()}:{phase}"
                        best_side = side
            if best_sym:
                picks.append(best_sym)
                detail.append(
                    f"{pool_type}={best_sym.split('/')[0]}({best_phase})")
            elif exhausted_skipped:
                # Every market in this pool was exhausted; log so the
                # operator can see why the pool produced no pick.
                try:
                    skipped = ", ".join(exhausted_skipped[:5])
                    with open(str(SUB_DEBUG_LOG), "a") as _df:
                        _df.write(
                            f"[DEBUG {time.time()}] SUB_AUTOPICK_SKIP "
                            f"{pool_type}=all exhausted ({skipped})\n"
                        )
                except OSError:
                    pass
            if best_sym:
                picks.append(best_sym)
                detail.append(
                    f"{pool_type}={best_sym.split('/')[0]}({best_phase})")
        if picks:
            cfg["sub_markets"] = picks
            dash_logger.info(
                "[SUB AUTOPICK] mode=%s main=%s -> %s",
                mode, main_key, ", ".join(detail))
            try:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(f"[DEBUG {time.time()}] SUB_AUTOPICK "
                              f"main={main_key} {', '.join(detail)}\n")
            except OSError:
                pass
        else:
            cfg["sub_markets"] = []
            try:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(f"[DEBUG {time.time()}] SUB_AUTOPICK_EMPTY "
                              f"main={main_key} ranked={len(ranked)} "
                              f"pools={len(pools)}\n")
            except OSError:
                pass
        return picks

    @staticmethod
    def _sub_market_type_pools(cfg: dict | None) -> dict[str, list[str]]:
        """Return canonical SUB type pools from candidate and typed configs."""
        cfg = cfg if isinstance(cfg, dict) else {}
        pools: dict[str, list[str]] = {}
        for source in (cfg.get("sub_market_candidate_pools"),
                       cfg.get("sub_market_types")):
            if not isinstance(source, dict):
                continue
            for raw_type, raw_value in source.items():
                pool_type = _canonical_sub_market_type(raw_type)
                symbols = _sub_market_pool_symbols(raw_value)
                if not pool_type or not symbols:
                    continue
                bucket = pools.setdefault(pool_type, [])
                for symbol in symbols:
                    if symbol not in bucket:
                        bucket.append(symbol)
        return pools

    @staticmethod
    def _sub_market_type_for_symbol(
            symbol: str, pools: dict[str, list[str]]) -> str:
        key = str(symbol or "").strip().upper()
        for pool_type, symbols in (pools or {}).items():
            if key in symbols:
                return str(pool_type)
        return ""

    def _build_sub_phase_views(self, cfg: dict, scan: dict[str, dict],
                               main_market: str = "",
                               active_market: str = "") -> list[dict]:
        """Build the three rotating SUB phase views (one per market type)."""
        cfg = cfg if isinstance(cfg, dict) else {}
        pools = self._sub_market_type_pools(cfg)
        scan_by_symbol = {
            str(sym).strip().upper(): (str(sym), info)
            for sym, info in (scan or {}).items()
            if str(sym).strip()
        }
        symbol_types = {
            symbol: pool_type
            for pool_type, symbols in pools.items()
            for symbol in symbols
        }
        open_by_type: dict[str, tuple[int, dict]] = {}
        for slot_no, slot in sorted((self.sub_market_slots or {}).items()):
            if not isinstance(slot, dict) or slot.get("status") != "open":
                continue
            symbol = str(slot.get("market") or "").strip().upper()
            pool_type = symbol_types.get(symbol)
            if pool_type and pool_type not in open_by_type:
                open_by_type[pool_type] = (int(slot_no), slot)

        excluded = {str(active_market or "").strip().upper()}
        min_score = float(cfg.get("min_score", 45.0) or 45.0)
        allowed_sides = self._sub_allowed_sides(cfg)
        views: list[dict] = []
        for pool_type, label in SUB_PHASE_VIEW_TYPES:
            open_slot = open_by_type.get(pool_type)
            slot_no = open_slot[0] if open_slot else None
            slot = open_slot[1] if open_slot else {}
            symbol = str(slot.get("market") or "").strip().upper()
            info: dict = {}
            view_side = str(slot.get("side") or allowed_sides[0]).strip().lower()
            if view_side not in allowed_sides:
                view_side = allowed_sides[0]
            if not symbol:
                candidates: list[tuple[float, float, str, dict, str]] = []
                for candidate in pools.get(pool_type, []):
                    clean = str(candidate).strip().upper()
                    if not clean or clean in excluded:
                        continue
                    row = scan_by_symbol.get(clean)
                    if not row:
                        continue
                    row_info = row[1] if isinstance(row[1], dict) else {}
                    for side in allowed_sides:
                        scored = self._sub_side_info(row_info, side, min_score)
                        quality = self._sub_market_quality_score(scored, cfg)
                        candidates.append((
                            float(quality),
                            float(scored.get("score", 0.0) or 0.0),
                            clean,
                            scored,
                            side,
                        ))
                if candidates:
                    candidates.sort(key=lambda item: (-item[0], -item[1]))
                    _quality, _score, symbol, info, view_side = candidates[0]
            else:
                row = scan_by_symbol.get(symbol)
                raw_info = row[1] if row and isinstance(row[1], dict) else {}
                if raw_info:
                    info = self._sub_side_info(raw_info, view_side, min_score)

            if symbol:
                if info:
                    info = self._sub_side_info(info, view_side, min_score)
                phase, bias = self._effective_phase(info, min_score)
                if not info and slot:
                    phase = self._normalized_phase(slot.get("phase") or "NEUTRAL")
                    bias = str(slot.get("bias") or self._phase_bias(phase))
                ctx_info = info
                if slot and str(info.get("atr_state") or "NO_DATA") == "NO_DATA":
                    ctx_info = {**slot, **info}
                kdj = self._traffic_kdj_from_info(ctx_info)
                atr_ctx = self._traffic_atr_spike_from_info(ctx_info)
                scope = (f"SUB_LONG:{symbol}" if view_side == "long"
                         else f"SUB:{symbol}")
                light = self._phase_sequence_for_side(
                    scope, phase, view_side, advance=False, kdj=kdj,
                    atr_spike=atr_ctx)
            else:
                phase, bias = "NEUTRAL", "NEUTRAL"
                light = self._advance_traffic_light(None, "NEUTRAL")

            kdj_state = str(light.get("kdj_state") or "NO_DATA")
            kdj_j = light.get("kdj_j")
            kdj_slope = light.get("kdj_slope")
            kdj_continuation = bool(light.get("kdj_continuation", False))
            kdj_exhaustion = bool(light.get("kdj_exhaustion", False))
            reasons = info.get("exhaust_reasons") or []
            if not isinstance(reasons, (list, tuple)):
                reasons = [reasons] if reasons else []
            views.append({
                "type": pool_type,
                "label": label,
                "market": symbol,
                "side": view_side,
                "slot_id": (self._sub_slot_name(slot_no)
                            if slot_no is not None else ""),
                "active": bool(open_slot),
                "phase": phase,
                "bias": bias,
                "raw_phase": str(light.get("raw_phase") or phase),
                "score": float(info.get("score",
                                        slot.get("last_score", 0.0)) or 0.0),
                "rsi": float(info.get("rsi", slot.get("entry_rsi", 0.0)) or 0.0),
                "supertrend": int(float(info.get(
                    "supertrend", slot.get("entry_supertrend", 0.0)) or 0.0)),
                "adx": float(info.get("adx", 0.0) or 0.0),
                "drop_pct": float(info.get("drop_pct", 0.0) or 0.0),
                "strategy": str(info.get("strategy")
                                or slot.get("strategy") or ""),
                "entry_type": str(info.get("entry_type")
                                  or slot.get("entry_type") or ""),
                "exhaustion": float(info.get("exhaustion", 0.0) or 0.0),
                "exhausted": bool(info.get("exhausted", False)),
                "exhaust_reasons": [str(item) for item in reasons],
                "light": str(light.get("light") or "RED"),
                "sequence_met": bool(light.get("sequence_met", False)),
                "permission_allowed": bool(
                    light.get("permission_allowed", False)),
                "entry_allowed": bool(light.get("entry_allowed", False)),
                "scale_allowed": bool(light.get("scale_allowed", False)),
                "reason": str(light.get("reason") or ""),
                "kdj_state": kdj_state,
                "kdj_j": kdj_j,
                "kdj_slope": kdj_slope,
                "kdj_continuation": kdj_continuation,
                "kdj_exhaustion": kdj_exhaustion,
                "kdj": {
                    "state": kdj_state,
                    "j": kdj_j,
                    "slope": kdj_slope,
                    "continuation": kdj_continuation,
                    "exhaustion": kdj_exhaustion,
                },
                "atr_state": str(info.get("atr_state")
                                 or slot.get("atr_state") or "NO_DATA"),
                "atr_spike": bool(info.get("atr_spike",
                                           slot.get("atr_spike", False))),
                "atr_direction": str(info.get("atr_direction")
                                     or slot.get("atr_direction") or "neutral"),
                "atr_magnitude": (info.get("atr_magnitude")
                                  if info.get("atr_magnitude") is not None
                                  else slot.get("atr_magnitude")),
                "atr_slope_pct": (info.get("atr_slope_pct")
                                  if info.get("atr_slope_pct") is not None
                                  else slot.get("atr_slope_pct")),
                "atr_slope_stiff": bool(info.get("atr_slope_stiff",
                                                slot.get("atr_slope_stiff", False))),
                "atr_atr_pct": (info.get("atr_atr_pct")
                                if info.get("atr_atr_pct") is not None
                                else slot.get("atr_atr_pct")),
                "atr_bars": int(info.get("atr_bars",
                                         slot.get("atr_bars", 0)) or 0),
            })
        return views

    async def _price_reaction_relearn_loop(self) -> None:
        """Periodically refetch recent 1m history and rebuild the learned
        price-reaction zones (watchlist + summary).

        The live PriceReactionTracker auto-reloads when the files change, so
        zone levels and fixed trust ratings refresh from fresh past data
        without restarting the engine.
        """
        if os.getenv("PRICE_REACTION_RELEARN_ENABLED", "1").lower() not in (
                "1", "true", "yes", "on"):
            return
        try:
            hours = float(os.getenv("PRICE_REACTION_RELEARN_HOURS", "6"))
        except ValueError:
            hours = 6.0
        try:
            days = int(float(os.getenv("PRICE_REACTION_RELEARN_DAYS", "30")))
        except ValueError:
            days = 30
        days = max(7, min(days, 60))
        interval = max(1800.0, hours * 3600.0)
        # Give the engine a moment to settle before the first fetch.
        await asyncio.sleep(min(interval, 120.0))
        while True:
            try:
                market = str(getattr(self, "market", "") or DEFAULT_MARKET)
                df = await sub_training.fetch_training_candles(
                    self.exchange, market, days)
                if df is None or len(df) < 500:
                    dash_logger.info(
                        "[PRICE REACTION] relearn skipped: fetch returned %s rows",
                        len(df) if df is not None else 0)
                else:
                    def _run():
                        from live.price_reaction_learner import (
                            PriceReactionLearner, ReactionConfig)
                        cfg = ReactionConfig()
                        learner = PriceReactionLearner(cfg)
                        summary = learner.scan(df, market=market)
                        current_price = learner.last_price
                        watchlist = learner.watchlist(
                            top_n=30,
                            current_price=current_price,
                        )
                        # Read existing merged map BEFORE overwriting, so a full
                        # historical map (e.g. 100+ price range from a full-year
                        # backtest) is not clobbered by a recent-only relearn.
                        existing_path = Path(cfg.watchlist_file)
                        summary_path = existing_path.with_name(
                            "price_reaction_summary.json")
                        legacy_path = existing_path.with_name(
                            "price_reaction_watchlist.json")
                        old_zones = {}
                        existing = {"market": market}
                        for source in (legacy_path, summary_path, existing_path):
                            try:
                                loaded = json.loads(source.read_text(encoding="utf-8"))
                            except (OSError, ValueError):
                                continue
                            if not isinstance(loaded, dict):
                                continue
                            for meta_key in ("min_reversal", "near_n"):
                                if (meta_key not in existing
                                        and loaded.get(meta_key) is not None):
                                    existing[meta_key] = loaded[meta_key]
                            for zone in (loaded.get("zones")
                                         or loaded.get("watchlist") or []):
                                try:
                                    old_zones[round(float(zone["zone_center"]), 2)] = zone
                                except (KeyError, TypeError, ValueError):
                                    continue
                        if not old_zones:
                            ENGINE.logger.debug(
                                "price reaction merge: no existing map to merge into")

                        # Merge newly scanned zones into the old zones. Zones are
                        # deduplicated by center price; the entry with more touches
                        # / higher score wins. next_lower fields survive because
                        # they are carried on the winning zone dict.
                        merged = dict(old_zones)
                        for z in watchlist:
                            key = round(z["zone_center"], 2)
                            cur = merged.get(key)
                            if cur is None or (
                                z["touches"], z["score"]
                            ) > (cur["touches"], cur["score"]):
                                merged[key] = z
                        merged_zones = sorted(
                            merged.values(), key=lambda z: -z["score"]
                        )
                        merged_count = len(merged_zones)
                        merged_range = (
                            f"{min(z['zone_center'] for z in merged_zones):.2f}-"
                            f"{max(z['zone_center'] for z in merged_zones):.2f}"
                            if merged_zones else "none")
                        added = sum(
                            1 for z in watchlist
                            if round(float(z["zone_center"]), 2) not in old_zones)
                        merged_payload = {
                            "zones": merged_zones,
                            "market": existing.get("market", market),
                            "min_reversal": existing.get("min_reversal", 0.55),
                            "top_n": len(merged_zones),
                            "current_price": current_price,
                            "near_n": existing.get("near_n", 0),
                            "generated_at": __import__("time").time(),
                        }
                        existing_path.write_text(
                            json.dumps(merged_payload, indent=2), encoding="utf-8"
                        )
                        # Keep the summary file in sync with the watchlist.
                        summary_path.write_text(
                            json.dumps(merged_payload, indent=2), encoding="utf-8"
                        )
                        return summary, current_price, watchlist, merged_count, merged_range, added
                    (summary, current_price, watchlist,
                     merged_count, merged_range, added) = await asyncio.to_thread(
                         _run)
                    dash_logger.info(
                        "[PRICE REACTION] relearn merged +%d total=%d "
                        "range=$%s from %s rows (last %sd); price=$%.2f",
                        added, merged_count, merged_range, len(df), days,
                        float(current_price or 0))
                    try:
                        if self._price_reaction is not None:
                            self._price_reaction.reload()
                    except Exception:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Price reaction relearn failed: %s", exc)
            await asyncio.sleep(interval)

    async def _sub_market_sniper_loop(self) -> None:
        """Background task: scan bearish sub-markets and manage dedicated
        short sleeves without moving the trained main engine market."""
        dash_logger.info("[SUB SNIPER] loop started auto_snipe=%s", 
                         bool(self._sub_market_config().get("enabled", False)))
        cfg = self._sub_market_config()
        self.sub_market_auto_snipe = bool(cfg["enabled"])
        self.sub_market_main_market = str(cfg["main_market"])
        self.sub_market_snipe_cooldown = 0.0
        self.sub_market_scan_interval = max(30, int(cfg["scan_interval_sec"]))
        last_scan_at = time.time()
        while True:
            try:
                cfg = self._sub_market_config()
                self.sub_market_auto_snipe = bool(cfg["enabled"])
                self.sub_market_main_market = str(cfg["main_market"])
                self.sub_market_scan_interval = max(
                    30, int(cfg.get("scan_interval_sec", 60) or 60))
                # Operator-selected custom markets get their month of data
                # even while auto-snipe is off; one market trains at a time.
                if (bool(cfg.get("train_enabled", False))
                        and str(cfg.get("sub_markets_mode", "auto")) == "custom"):
                    for target in self._sub_market_training_targets({}, cfg):
                        if self._schedule_sub_market_training(target, cfg):
                            break
                pending_ladders = self._sub_has_pending_ladders()
                if pending_ladders:
                    await self._monitor_sub_market_ladders(cfg)
                now = time.time()
                scan_due = (
                    now - last_scan_at >= float(self.sub_market_scan_interval))
                fast_sleep = 3.0 if pending_ladders else min(
                    5.0, float(self.sub_market_scan_interval))
                if self.sub_market_auto_snipe:
                    if scan_due:
                        await self._sub_market_autopilot_tick()
                        last_scan_at = time.time()
                    await asyncio.sleep(fast_sleep)
                elif self.sub_market_open_count():
                    if scan_due:
                        await self._sub_market_manage_only_tick()
                        last_scan_at = time.time()
                    await asyncio.sleep(fast_sleep)
                else:
                    last_scan_at = time.time()
                    await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                dash_logger.error("sub-market sniper loop error", exc_info=True)
                try:
                    import traceback as _tb
                    with open(str(SUB_DEBUG_LOG), "a") as _ef:
                        _ef.write(f"[DEBUG {time.time()}] SUB_LOOP_ERROR "
                                  f"{type(exc).__name__}: {exc}\n")
                        _ef.write(_tb.format_exc() + "\n")
                except OSError:
                    pass
                await asyncio.sleep(5.0)

    async def _sub_market_autopilot_tick(self) -> None:
        """Scan bearish markets and manage the dedicated sub-market sleeves.

        The main engine market never moves here. Copier mirroring therefore
        stays pinned to the trained main market while SUB slots 11-13 can trade
        independent short sleeves on sniped sub-markets.
        """
        dash_logger.info("[SUB SNIPER] autopilot tick start enabled=%s", 
                         bool(self._sub_market_config().get("enabled", False)))
        with open(str(SUB_DEBUG_LOG), "a") as _df:
            _df.write(f"[DEBUG {time.time()}] autopilot tick start enabled={bool(self._sub_market_config().get('enabled', False))}\n")
        cfg = self._sub_market_config()
        main = self.sub_market_main_market or DEFAULT_MARKET
        enabled = bool(cfg["enabled"])
        open_markets = [str(slot.get("market", "")) for slot in self.sub_market_slots.values()
                        if slot.get("status") == "open" and slot.get("market")]
        if not enabled and not open_markets:
            return
        custom_mode = str(cfg.get("sub_markets_mode", "auto")) == "custom"
        auto_pick_active = (bool(cfg.get("sub_market_auto_pick", False))
                             and not custom_mode)
        custom_usable: list[str] = []
        if custom_mode:
            # Custom selection is authoritative: check each market is a live
            # USDT swap and disable unavailable ones instead of erroring.
            custom_usable, _custom_disabled = self._resolve_custom_sub_markets(cfg)
            if not custom_usable and (cfg.get("sub_market_candidate_pools") or {}):
                auto_pick_active = True
                dash_logger.warning(
                    "[SUB CUSTOM] no usable custom markets; falling back to "
                    "auto-pick for this cycle")
        scan_symbols: list[str] | None = None
        if custom_mode and custom_usable:
            scan_symbols = list(custom_usable)
        # Auto-pick: also scan every candidate pool so we can compare trends to
        # the main market and pick the most de-correlated market per type.
        if auto_pick_active:
            pools = cfg.get("sub_market_candidate_pools") or {}
            limit = int(cfg.get("sub_market_pool_limit", 10) or 10)
            extra: list[str] = []
            for v in pools.values():
                extra.extend((v or [])[:limit])   # max `limit` per type, no lag
            scan_symbols = list(dict.fromkeys((scan_symbols or []) + extra))
        scan_max = (len(scan_symbols) if scan_symbols
                    else int(cfg["max_markets"]))
        ranked = await self._scan_all_markets(
            max_markets=max(scan_max, int(cfg["max_markets"])),
            symbols=scan_symbols,
            must_include=list(open_markets),
            min_score=float(cfg["min_score"]), phase_cfg=cfg)
        dash_logger.info("[SUB SNIPER] scan returned %d ranked markets", len(ranked) if ranked else 0)
        if not ranked:
            return

        # Train missing SUB markets from their own month of paper candles.
        # This runs in the background and never blocks the scan/manager tick.
        if cfg.get("train_enabled", False):
            for target in self._sub_market_training_targets(ranked, cfg):
                if self._schedule_sub_market_training(target, cfg):
                    break

        # Sub-market picking is independent of the main market phase.
        # Each sub-market is evaluated on its own score/phase/quality.
        direction_mode = self._sub_direction_mode(cfg)
        # Auto-pick one qualified market per configured type.
        if auto_pick_active:
            picked = self._auto_pick_sub_markets(cfg, ranked, "", "")
        elif custom_mode:
            # Re-check against the fresh scan: a market that returned no
            # candles this cycle is disabled instead of erroring.
            picked, _disabled = self._resolve_custom_sub_markets(cfg, ranked)
        else:
            picked = list(cfg.get("sub_markets", []) or [])
        picked_set = {str(s).upper() for s in picked}
        # Validate the markets we will actually use this cycle (after auto-pick,
        # cfg["sub_markets"] holds the picks), not a stale typed list.
        self._validate_sub_market_volume(cfg, ranked)

        # Manage already-open sleeves first (SL/TP/trailing/exhaustion exits).
        await self._manage_sub_market_slots(ranked, cfg)
        if not enabled:
            dash_logger.info("[SUB SNIPER] auto-snipe disabled, managing open sleeves only")
            return
        if custom_mode and not picked_set and not auto_pick_active:
            dash_logger.warning(
                "[SUB CUSTOM] no usable custom markets configured; entries "
                "paused (open sleeves managed)")
            return

        # 35% total notional cap across all sub-market sleeves.
        portfolio_cap = float(self.portfolio_notional_limit())
        sub_cap = portfolio_cap * 0.35
        current_sub_notional = self.sub_market_total_notional()
        dash_logger.info(
            "[SUB SNIPER] sub notional $%.2f / cap $%.2f (35%%)",
            current_sub_notional, sub_cap)
        # Enforce cap on existing positions: trim over-cap sleeves (worst PnL first).
        if current_sub_notional > sub_cap:
            open_slots = [s for s in self.sub_market_slots.values()
                          if s.get("status") == "open"]
            open_slots.sort(key=lambda s: float(s.get("unrealized_pnl", 0.0) or 0.0))
            for slot in open_slots:
                if current_sub_notional <= sub_cap:
                    break
                sym_close = str(slot.get("market", ""))
                close_info = ranked.get(sym_close, {})
                cur_price = float(close_info.get("price", slot.get("sl_price", 0.0)) or slot.get("sl_price", 0.0))
                if cur_price <= 0:
                    cur_price = float(slot.get("sl_price", 0.0) or 0.0)
                self.sub_market_close_slot(int(slot["slot_no"]), cur_price)
                # Paper sleeves have no exchange order to reconcile; clear the
                # slot immediately so it returns to the free pool instead of
                # getting stuck in 'closing'.
                if slot.get("paper") or self.dry_run:
                    self.sub_market_slot_clear(int(slot["slot_no"]))
                current_sub_notional = self.sub_market_total_notional()
                dash_logger.info(
                    "[SUB CAP] trimmed %s (over cap), notional now $%.2f / cap $%.2f",
                    sym_close, current_sub_notional, sub_cap)
        if current_sub_notional >= sub_cap:
            dash_logger.info("[SUB SNIPER] sub-market notional cap reached, no new entries")
            return

        now = time.time()
        existing = {str(slot.get("market", "")) for slot in self.sub_market_slots.values()
                    if slot.get("status") == "open"}
        candidate_cache: dict[str, dict | None] = {}
        strategy_checks = 0

        async def candidate_for(sym: str, info: dict) -> dict | None:
            """Return a confirmed candidate after strategy, timing and traffic."""
            if sym in candidate_cache:
                return candidate_cache[sym]
            candidate_cache[sym] = None
            if not isinstance(info, dict):
                return None
            # SUB entry trigger: orange (WEAK BEAR) or green (BEAR) traffic light.
            # Strategy signals are for MAIN market only; they do not gate SUB entries.
            side = str(info.get("side", SUB_MARKET_SIDE) or SUB_MARKET_SIDE).strip().lower()
            if side not in ("long", "short"):
                side = SUB_MARKET_SIDE
            if not self._sub_side_allowed(cfg, side):
                return None
            # Enforce the 24h quote-volume gate (previously only logged as a
            # warning, so illiquid markets like PEPE with $3 volume still
            # opened and were immediately slippage-aborted).
            min_vol = float(
                cfg.get("sub_market_min_volume_usdt", 10000000) or 10000000)
            vol_usdt = float(info.get("volume_usdt", 0.0) or 0.0)
            if vol_usdt < min_vol:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(
                        f"[DEBUG {time.time()}] SUB_VOLUME_REJECT {sym} "
                        f"vol={vol_usdt:.0f} min={min_vol:.0f}\n")
                return None
            side_info = self._sub_side_info(
                info, side, float(cfg["min_score"]))
            phase, bias = self._effective_phase(
                side_info, float(cfg["min_score"]))

            # Side-specific training gate for the determined side.
            side_trained, _training_status = self._sub_market_training_gate(
                sym, cfg, side=side)
            if not side_trained:
                self._schedule_sub_market_training(sym, cfg)
                return None

            # Fetch frames for timing/funnel/KDJ-ATR evidence (no strategy signal needed)
            frames = await self._fetch_sub_market_frames(sym)
            if not frames:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(f"[DEBUG {time.time()}] SUB_FRAMES_EMPTY {sym}\n")
                return None

            scope = f"SUB_LONG:{sym}" if side == "long" else f"SUB:{sym}"
            traffic = self._phase_sequence_for_side(
                scope, phase, side, advance=True,
                kdj=self._traffic_kdj_from_info(side_info),
                atr_spike=self._traffic_atr_spike_from_info(side_info))

            light = str(traffic.get("light", "RED")).upper()
            kdj_continuation = bool(traffic.get("kdj_continuation"))
            kdj_exhaustion = bool(traffic.get("kdj_exhaustion"))
            kdj_support = kdj_continuation and not kdj_exhaustion
            transition = str(traffic.get("transition", ""))
            is_fresh = transition in ("1->2", "2->3", "->2")

            # Orange = first probe entry. Requires fresh transition or KDJ alignment.
            if light == "ORANGE":
                if not (is_fresh or kdj_support):
                    with open(str(SUB_DEBUG_LOG), "a") as _df:
                        _df.write(f"[DEBUG {time.time()}] SUB_TRAFFIC_STALE {sym} side={side} phase={phase} light={light} transition={transition} kdj={kdj_support}\n")
                    return None
            elif light == "GREEN":
                pass  # Green = confirmed trend, entry + scale-in allowed
            else:
                # RED light: in "both" direction mode, allow a fresh probe when
                # the phase favors the side and KDJ is not exhausted. This lets
                # trend-aligned sub-market setups enter without waiting for the
                # bear-oriented WEAK BEAR -> BEAR sequence to complete.
                mode = self._sub_direction_mode(cfg)
                is_long = side == "long"
                exhausted = bool(kdj_exhaustion)
                favorable = (
                    (is_long and phase in ("BULL", "WEAK BULL"))
                    or ((not is_long) and phase in ("BEAR", "WEAK BEAR"))
                )
                if mode == "both" and favorable and not exhausted:
                    light = "ORANGE"
                    traffic["light"] = "ORANGE"
                    traffic["permission_allowed"] = True
                    traffic["entry_allowed"] = True
                    traffic["reason"] = (
                        f"ORANGE: {phase} favorable for {side}; "
                        "fresh probe allowed (both mode).")
                else:
                    with open(str(SUB_DEBUG_LOG), "a") as _df:
                        _df.write(f"[DEBUG {time.time()}] SUB_TRAFFIC_BLOCK {sym} side={side} phase={phase} light={light} reason={traffic.get('reason')}\n")
                    return None

            # Traffic permission check
            permitted = bool(traffic.get("permission_allowed")
                             or traffic.get("entry_allowed", False))
            if not permitted:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(f"[DEBUG {time.time()}] SUB_TRAFFIC_BLOCK {sym} side={side} phase={phase} light={light} reason={traffic.get('reason')} perm={traffic.get('permission_allowed')} entry={traffic.get('entry_allowed')}\n")
                dash_logger.info(
                    "[SUB CANDIDATE] %s blocked: side=%s phase=%s light=%s reason=%s",
                    sym, side, phase, traffic.get("light"), traffic.get("reason"))
                return None
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] SUB_TRAFFIC_PASS {sym} side={side} phase={phase} light={traffic.get('light')} perm={traffic.get('permission_allowed')}\\n")
            side_info["phase"] = phase
            side_info["bias"] = bias
            side_info.update(self._traffic_info_fields(traffic))

            # Build signal from traffic light trigger (strategy is for MAIN only)
            signal = {
                "side": side,
                "market": sym,
                "entry_type": "TRAFFIC",
                "strategy": "SUB_TRAFFIC",
                "phase": phase,
                "bias": bias,
            }
            signal.update(side_info)
            signal.update(traffic)
            signal["timing_reason"] = f"traffic {light}"
            signal["side"] = side

            # Entry timing (market-structure gate, not strategy)
            timing = self._sub_market_entry_timing(frames, signal, cfg)
            if not timing.get("ok"):
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(f"[DEBUG {time.time()}] TIMING_FAIL {sym} reason={timing.get('reason')}\n")
                return None
            signal.update(timing.get("meta") or {})
            signal["timing_reason"] = str(timing.get("reason") or "")

            # Funnel confirmation (market-structure gate, not strategy)
            funnel = self._sub_market_funnel_confirm(frames, signal, cfg)
            if not funnel.get("ok"):
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _meta = funnel.get("meta", {}) or {}
                    _df.write(f"[DEBUG {time.time()}] FUNNEL_FAIL {sym} score={_meta.get('funnel_score',0)}/4 min={_meta.get('funnel_min_score',3)} reason={funnel.get('reason')}\n")
                return None
            signal.update(funnel.get("meta") or {})
            signal["funnel_reason"] = str(funnel.get("reason") or "")

            # Governor sets base leverage; vote can increase it for remaining chunks.
            verdict = self._sub_market_governor_verdict(
                sym, str(signal.get("strategy", "") or ""),
                str(signal.get("entry_type", "") or ""), cfg, signal)
            if verdict is not None:
                signal.update({
                    "governor_cell": str(verdict.cell),
                    "governor_level": int(verdict.level),
                    "governor_leverage": float(verdict.leverage),
                    "governor_size_mult": float(verdict.size_mult),
                    "governor_wr": float(verdict.wr),
                    "governor_trades": int(verdict.trades),
                    "governor_source": str(verdict.source),
                })

            side_info["side"] = side
            side_info.update(self._traffic_info_fields(traffic))
            merged = dict(side_info)
            merged.update(signal)
            merged["market"] = sym
            merged["side"] = side
            try:
                _rx_px = float(merged.get("price") or 0.0)
                if _rx_px > 0:
                    merged["price_reaction"] = self._sub_price_reaction_context(
                        sym, _rx_px, side)
                    if merged["price_reaction"].get("enabled"):
                        _pr = merged["price_reaction"]
                        dash_logger.info(
                            "[SUB REACTION] %s zone=%.4f bias=%s conf=%.2f "
                            "next_low=%.4f reach=%s",
                            sym, _pr.get("zone_center", 0.0), _pr.get("bias"),
                            _pr.get("confirmation_score", 0.0),
                            _pr.get("next_lower_center") or 0.0,
                            _pr.get("next_lower_reach_probability"))
            except Exception:
                pass
            candidate_cache[sym] = merged
            return merged

        # The operator may allow a probe-only main book to be released when a
        # clearly stronger sub-market appears. Full/stage-2 main positions are
        # never touched: the trained market keeps priority until it is flat or
        # genuinely strong bearish again. The replacement must also pass the
        # same bearish-phase + SHORT strategy confirmation as a normal snipe.
        ordered = sorted(ranked.items(),
                         key=lambda item: self._sub_market_quality_key(item[1], cfg))
        best_sym, best_info = next(iter(ordered), ("", {}))
        best_score = float((best_info or {}).get("score", 0.0) or 0.0)
        if (bool(cfg.get("exit_probe")) and best_sym and best_sym != main
                and best_sym != str(self.market)
                and best_score >= float(cfg["min_score"]) + float(cfg["switch_score_gap"])):
            best_candidate = await candidate_for(best_sym, best_info)
            if best_candidate:
                released = await self._close_probe_exposure()
                if released:
                    await self._manage_sub_market_slots(ranked, cfg)

        # Per-cycle diagnostics: break down why candidates are skipped so
        # silent filters are explainable.
        exhaustion_thr = float(cfg.get("exhaustion_score", 60.0) or 60.0)
        pass_score = pass_exhaust = pass_cool = 0
        pass_rsi = 0
        for _sym, _info in ordered:
            if not isinstance(_info, dict):
                continue
            for _side in self._sub_allowed_sides(cfg):
                _row = self._sub_side_info(
                    _info, _side, float(cfg["min_score"]))
                if float(_row.get("score", 0.0) or 0.0) < float(cfg["min_score"]):
                    continue
                pass_score += 1
                if (_side == "short"
                        and float(_row.get("exhaustion", 0.0) or 0.0) >= exhaustion_thr):
                    continue
                pass_exhaust += 1
                _phase = self._normalized_phase(_row.get("phase") or "")
                _ready = (("BULL", "WEAK BULL") if _side == "long"
                          else ("BEAR", "WEAK BEAR"))
                if _phase not in _ready:
                    continue
                pass_rsi += 1
                break
            _last = float(self.sub_market_last_exit.get(_sym, 0.0) or 0.0)
            if now - _last < float(cfg["cooldown_sec"]):
                continue
            pass_cool += 1
        dash_logger.info(
            "[SUB SCAN] pass_score=%d exhaust=%d phase=%d cooldown=%d / total=%d existing=%d exhaust_thr=%.0f mode=%s",
            pass_score, pass_exhaust, pass_rsi, pass_cool, len(ordered),
            len(existing), exhaustion_thr, direction_mode)

        for sym, info in ordered:
            if self.sub_market_slot_available() is None:
                break
            if strategy_checks >= int(cfg.get("strategy_checks", 12) or 12):
                break
            if auto_pick_active and str(sym).upper() not in picked_set:
                continue
            if sym in existing or sym == main or sym == str(self.market):
                continue
            if not isinstance(info, dict):
                continue
            last_exit = float(self.sub_market_last_exit.get(sym, 0.0) or 0.0)
            if now - last_exit < float(cfg["cooldown_sec"]):
                continue
            train_ok, _train_status = self._sub_market_training_gate(sym, cfg)
            if not train_ok:
                self._schedule_sub_market_training(sym, cfg)
                continue
            strategy_checks += 1
            with open(str(SUB_DEBUG_LOG), "a") as _df:
                _df.write(f"[DEBUG {time.time()}] REACHES_CANDIDATE_FOR {sym} score={info.get('score',0):.1f} phase={info.get('phase','?')} bias={info.get('bias','?')} rsi={info.get('rsi',0):.1f} exh={info.get('exhaustion',0):.1f} atr={info.get('atr_pct',0):.4f}\n")
            candidate = await candidate_for(sym, info)
            if not candidate:
                with open(str(SUB_DEBUG_LOG), "a") as _df:
                    _df.write(f"[DEBUG {time.time()}] NO_CANDIDATE {sym} score={info.get('score',0):.1f} phase={info.get('phase','?')} bias={info.get('bias','?')} rsi={info.get('rsi',0):.1f} exh={info.get('exhaustion',0):.1f} atr={info.get('atr_pct',0):.4f}\n")
                continue
            dash_logger.info(
                "[SUB OPEN] %s score %.1f strategy-confirmed passing all filters, opening...",
                sym, candidate.get("score", 0.0))
            result = await self._open_sub_market_slot(sym, candidate, cfg)
            if result.get("status") == "ok":
                existing.add(sym)

        # ---- Swing sleeve entries (slots 16-20, HTF close-of-candle) ----
        if bool(cfg.get("swing_enabled", False)):
            swing_cfg = {
                "swing_tf": cfg.get("swing_tf", "1h"),
                "swing_min_score": cfg.get("swing_min_score", 45.0),
                "swing_pool_limit": cfg.get("swing_pool_limit", 10),
            }
            swing_picked = list(picked_set)
            if cfg.get("swing_auto_pick", True) and pools:
                limit = int(cfg.get("swing_pool_limit", 10) or 10)
                extra = []
                for v in pools.values():
                    extra.extend((v or [])[:limit])
                swing_picked = list(dict.fromkeys(list(picked_set) + extra))
            swing_existing = {
                str(slot.get("market", ""))
                for slot in self.sub_market_slots.values()
                if slot.get("status") == "open" and slot.get("type") == "swing"}
            swing_checks = 0
            for sym, info in ordered:
                if self.swing_slot_available() is None:
                    break
                if swing_checks >= int(cfg.get("strategy_checks", 12) or 12):
                    break
                if str(sym).upper() not in {m.upper() for m in swing_picked}:
                    continue
                if sym in swing_existing or sym == main or sym == str(self.market):
                    continue
                if not isinstance(info, dict):
                    continue
                _score = float(info.get("score", 0.0) or 0.0)
                if max(_score, 100.0 - _score) < float(cfg["swing_min_score"]):
                    continue
                last_exit = float(self.sub_market_last_exit.get(sym, 0.0) or 0.0)
                if now - last_exit < float(cfg["cooldown_sec"]):
                    continue
                swing_checks += 1
                candidate = await self._swing_entry_signal(sym, info, cfg)
                if not candidate:
                    with open(str(SUB_DEBUG_LOG), "a") as _df:
                        _df.write(f"[DEBUG {time.time()}] SWING_NO_CANDIDATE "
                                  f"{sym} score={info.get('score',0):.1f} "
                                  f"phase={info.get('phase','?')} "
                                  f"bias={info.get('bias','?')}\n")
                    continue
                dash_logger.info(
                    "[SWING OPEN] %s score %.1f swing-confirmed, opening...",
                    sym, candidate.get("score", 0.0))
                result = await self._open_swing_slot(sym, candidate, cfg)
                if result.get("status") == "ok":
                    swing_existing.add(sym)

    async def _swing_entry_signal(
            self, sym: str, info: dict, cfg: dict) -> dict | None:
        """Evaluate a swing candidate on HTF close-of-candle confirmation."""
        tf = str(cfg.get("swing_tf", "1h"))
        frames = await self._fetch_sub_market_frames(sym)
        df = frames.get(tf)
        if df is None or len(df) < 60:
            return None
        # Close-of-candle gate: act only on the last *closed* HTF bar.
        # _fetch_sub_market_frames returns completed candles; the last row
        # is the most recent closed bar (fetch_ohlcv excludes the live bar).
        ctx = self._sub_market_swing_context(frames, info)
        if ctx is None:
            return None
        # Pass HTF as the primary timeframe so SR strategies evaluate on it.
        swing_frames = dict(frames)
        swing_frames["1m"] = df
        swing_frames["5m"] = None
        swing_frames["15m"] = None
        signal = self._evaluate_sub_market_strategy_frames(
            swing_frames, info, allowed_sides=self._sub_allowed_sides(cfg))
        if not signal:
            return None
        side = str(signal.get("side", SUB_MARKET_SIDE)).strip().lower()
        if side not in ("long", "short"):
            return None
        score = float(info.get("score", 0.0) or 0.0)
        if max(score, 100.0 - score) < float(cfg["swing_min_score"]):
            return None
        signal["side"] = side
        signal["market"] = sym
        signal["price"] = float(info.get("price", 0.0) or 0.0)
        signal["tf"] = tf
        return signal

    async def _open_swing_slot(self, market: str, info: dict,
                               cfg: dict) -> dict:
        """Open a swing sleeve (slots 16-20) with HTF-sized SL/TP."""
        slot_no = self.swing_slot_available()
        if slot_no is None:
            return {"status": "error", "message": "No swing slot available."}
        price = float(info.get("price", 0.0) or 0.0)
        if price <= 0:
            return {"status": "error", "message": "No valid market price."}
        side = str(info.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        if not self._sub_side_allowed(cfg, side):
            return {"status": "error",
                    "message": "Swing side is blocked by SUB direction mode."}
        is_long = side == "long"
        atr_pct = float(info.get("atr_pct", 0.0) or 0.0)
        # Swing stops are ATR-multiplied and wider than scalp stops.
        sl_pct = atr_pct * float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0) * 100.0
        sl_pct = max(sl_pct, 1.0)  # floor 1%
        sl_pct = min(float(cfg.get("swing_max_sl_pct", 10.0) or 10.0), sl_pct)
        tp_pct = sl_pct * (
            float(cfg.get("swing_tp_atr_mult", 4.0) or 4.0)
            / max(float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0), 1e-9))
        if is_long:
            sl_price = price * (1.0 - sl_pct / 100.0)
            tp_price = price * (1.0 + tp_pct / 100.0)
        else:
            sl_price = price * (1.0 + sl_pct / 100.0)
            tp_price = price * (1.0 - tp_pct / 100.0)
        requested_leverage = int(cfg.get("swing_leverage", 3) or 3)
        if is_long:
            requested_leverage = max(
                1, min(requested_leverage,
                       int(cfg.get("swing_long_max_leverage", 2) or 2)))
        equity = float(getattr(self, "account_equity", 0.0) or 0.0)
        free = float(getattr(self, "free_margin", 0.0) or 0.0)
        budget = self.swing_budget_state(free, requested_leverage, cfg)
        if budget["notional_cap"] <= 0:
            return {
                "status": "error",
                "message": (
                    "Shared SWING budget exhausted: "
                    f"${budget['used_margin']:.2f} used of "
                    f"${budget['total_budget']:.2f} "
                    f"({budget['budget_pct']:.0f}% of free margin)."),
            }
        risk_usd = max(
            0.0, equity * float(cfg["swing_risk_pct"]) / 100.0)
        notional = min(risk_usd / max(sl_pct / 100.0, 1e-9),
                       budget["notional_cap"])
        if notional <= 0:
            return {"status": "error", "message": "No swing margin budget."}
        market_spec = (getattr(self.exchange, "markets", {}) or {}).get(market)
        contract_size = float(
            market_spec.get("contractSize") or 1.0) if market_spec else 1.0
        min_amount = float(
            ((market_spec.get("limits") or {}).get("amount") or {}).get("min")
            or 0.0) if market_spec else 0.0
        raw_amount = notional / max(price * contract_size, 1e-9)
        try:
            size = float(self.exchange.amount_to_precision(market, raw_amount))
            if size < min_amount and min_amount > 0:
                size = float(self.exchange.amount_to_precision(market, min_amount))
        except Exception:
            size = raw_amount
        if size <= 0:
            return {"status": "error", "message": "Contract size is invalid."}
        notional = size * price * contract_size
        if notional > budget["notional_cap"] * 1.01:
            return {"status": "error",
                    "message": "Minimum order exceeds the shared SWING margin cap."}
        if not self.dry_run:
            try:
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, market, int(SUB_MARKET_MAX_LEVERAGE),
                    require_flat=False)
                self.trade_setup_ready = True
                self.trade_setup_market = market
                self.trade_setup_leverage = int(SUB_MARKET_MAX_LEVERAGE)
            except Exception as exc:
                return {"status": "error",
                        "message": f"Swing market setup failed: {exc}"}
        try:
            order = await self.exchange.create_order(
                market, "market", "buy" if is_long else "sell", size, None,
                {"reduceOnly": False})
        except Exception as exc:
            return {"status": "error", "message": f"Swing entry rejected: {exc}"}
        entry_price = float((order or {}).get("average")
                            or (order or {}).get("price") or price)
        filled = float((order or {}).get("filled")
                       or (order or {}).get("amount") or size)
        if filled <= 0:
            filled = size
        slip_pct = abs(entry_price / price - 1.0) * 100.0
        max_slip = float(cfg.get("swing_max_slippage_pct", 2.0) or 2.0)
        if slip_pct > max_slip:
            try:
                await self.exchange.create_order(
                    market, "market", "sell" if is_long else "buy", filled,
                    None, {"reduceOnly": True})
            except Exception:
                logger.error("Swing slippage abort close failed for slot %s",
                             slot_no)
            self.sub_market_last_exit[market] = time.time()
            self.swing_slot_clear(slot_no)
            return {"status": "error",
                    "message": (f"Swing slippage {slip_pct:.3f}% > "
                                f"{max_slip:.3f}%; position closed.")}
        self.swing_slot_open_slot(
            slot_no, market, entry_price, filled, sl_price,
            contract_size=contract_size, tp2_price=round(
                entry_price * (1.0 + 2.0 * tp_pct / 100.0) if is_long
                else entry_price * (1.0 - 2.0 * tp_pct / 100.0), 8),
            leverage=requested_leverage, be_price=entry_price, side=side)
        slot = self.swing_slots[slot_no]
        slot.update({"tp_price": tp_price, "paper": self.dry_run,
                     "order_id": str((order or {}).get("id") or ""),
                     "sl_pct": sl_pct, "last_score": score,
                     "tp2_price": slot.get("tp2_price"),
                     "leverage": requested_leverage,
                     "be_price": entry_price, "be_active": False,
                     "initial_sl_price": sl_price,
                     "risk_per_unit": abs(sl_price - entry_price),
                     "entry_margin": round(notional / max(requested_leverage, 1), 4),
                     "budget_pct": budget["budget_pct"],
                     "slot_margin_pct": budget["slot_margin_pct"],
                     "status": "open",
                     "strategy": str(info.get("strategy", "") or ""),
                     "entry_type": str(info.get("entry_type", "") or ""),
                     "entry_atr_pct": round(atr_pct, 4),
                     "entry_rsi": float(info.get("rsi", 0.0) or 0.0),
                     "opened_at": time.time()})
        self._save_sub_market_slots()
        try:
            with open(str(SUB_DEBUG_LOG), "a") as _sg:
                _sg.write(f"[DEBUG {time.time()}] SWING_OPEN {market} "
                          f"side={side} leverage={requested_leverage}x "
                          f"strategy={slot.get('strategy','')} "
                          f"entry={slot.get('entry_type','')} "
                          f"sl_pct={sl_pct:.2f}% tp_pct={tp_pct:.2f}%\n")
        except OSError:
            pass
        return {"status": "ok", "slot": slot_no, "paper": self.dry_run}

    def swing_slot_clear(self, slot_no):
        slot = self.sub_market_slots.get(slot_no)
        if slot:
            slot.update({'market': '', 'side': SUB_MARKET_SIDE,
                         'entry_price': 0.0, 'size': 0.0, 'notional': 0.0,
                         'unrealized_pnl': 0.0, 'status': 'empty',
                         'opened_at': 0.0, 'sl_price': 0.0, 'tp_price': 0.0,
                         'tp2_price': 0.0, 'leverage': 0, 'be_price': 0.0,
                         'be_active': False, 'order_id': None,
                         'stop_order_id': None, 'contract_size': 1.0,
                         'sl_pct': 0.0, 'last_score': 0.0, 'strategy': '',
                         'signal': '', 'entry_type': '',
                         'signal_proximity': 0.0, 'entry_timing': '',
                         'timing_reason': '', 'initial_sl_price': 0.0,
                         'risk_per_unit': 0.0, 'entry_margin': 0.0,
                         'budget_pct': 0.0, 'slot_margin_pct': 0.0,
                         'entry_atr_pct': 0.0, 'entry_rsi': 0.0,
                         'entry_supertrend': 0.0, 'entry_volume_ratio': 0.0,
                         'governor_cell': '', 'governor_level': 0,
                         'governor_leverage': 0, 'governor_size_mult': 1.0,
                         'governor_wr': 0.0, 'governor_trades': 0,
                         'governor_source': '', 'governor_market': '',
                         'paper': False, 'exit_reason': '', 'roll_id': '',
                         'type': 'swing', 'tf': '1h'})
            self._save_sub_market_slots()

    async def _sub_market_manage_only_tick(self) -> None:
        """Manage already-open sleeves even when auto-snipe is switched off."""
        open_markets = [str(slot.get("market", "")) for slot in self.sub_market_slots.values()
                        if slot.get("status") == "open" and slot.get("market")]
        if not open_markets:
            return
        ranked = await self._scan_all_markets(
            max_markets=len(open_markets), symbols=open_markets,
            must_include=open_markets, phase_cfg=self._sub_market_config())
        if ranked:
            await self._manage_sub_market_slots(ranked, self._sub_market_config())

    def _sub_slot_cap(self, slot: dict, cfg: dict) -> float:
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        cap = float(
            slot.get("entry_cap", 0.0)
            or slot.get("governor_leverage", 0.0)
            or (cfg or {}).get("leverage", 1)
            or 1.0)
        return max(1.0, cap)

    def _sub_governor_base_leverage(self, slot: dict, cfg: dict) -> float:
        cap = self._sub_slot_cap(slot, cfg)
        base = float(slot.get("governor_base_leverage", 0.0) or 0.0)
        if base <= 0:
            # Legacy SUB rows stored the approved cap in vote_governor_leverage.
            # Use the actual entry leverage as their increase-only baseline.
            base = float(
                slot.get("vote_leverage_at_entry", 0.0)
                or slot.get("entry_lev", 0.0)
                or slot.get("leverage", 0.0)
                or 1.0)
        return min(cap, max(1.0, base))

    def _sub_vote_target_leverage(self, slot: dict, cfg: dict) -> float:
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        base = self._sub_governor_base_leverage(slot, cfg)
        cap = self._sub_slot_cap(slot, cfg)
        return float(self.vote_boosted_leverage(side, base, cap))

    def _sub_vote_resize_target_qty(self, slot: dict, price: float,
                                    cfg: dict) -> float:
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        entry = float(slot.get("entry_price", 0.0) or 0.0)
        mark_price = float(price or 0.0) or entry
        contract_size = float(slot.get("contract_size", 1.0) or 1.0)
        current = max(0.0, float(slot.get("size", 0.0) or 0.0))
        allocated_margin = float(slot.get("entry_margin", 0.0) or 0.0)
        if allocated_margin <= 0:
            actual_lev = float(
                slot.get("entry_lev", 0.0)
                or slot.get("leverage", 0.0)
                or 1.0)
            allocated_margin = (
                current * entry * contract_size / max(actual_lev, 1e-9))
        if allocated_margin <= 0 or mark_price <= 0:
            return current
        target_leverage = self._sub_vote_target_leverage(slot, cfg)
        raw = (allocated_margin * target_leverage
               / max(mark_price * contract_size, 1e-9))
        market = str(slot.get("market", "") or "")
        live_path = not (bool(slot.get("paper")) or bool(self.dry_run))
        min_amount = 0.0
        if live_path and market:
            spec = (getattr(self.exchange, "markets", {}) or {}).get(market) or {}
            min_amount = float(
                ((spec.get("limits") or {}).get("amount") or {}).get("min")
                or 0.0)
            try:
                target = float(self.exchange.amount_to_precision(market, raw))
            except Exception:
                target = raw
        else:
            target = round(raw, 8)
        if min_amount > 0 and target < min_amount:
            target = min_amount
        if target <= 0 or not math.isfinite(target):
            target = current
        return target

    @staticmethod
    def _sub_vote_leverage_peak(slot: dict, cap: float) -> float:
        """Return the highest effective SUB leverage already applied."""
        margin = float(slot.get("entry_margin", 0.0) or 0.0)
        notional = float(slot.get("notional", 0.0) or 0.0)
        applied = notional / margin if margin > 0 else 0.0
        peak = max(
            float(slot.get("vote_leverage_peak", 0.0) or 0.0),
            float(slot.get("vote_leverage_at_entry", 0.0) or 0.0),
            float(slot.get("entry_lev", 0.0) or 0.0),
            float(slot.get("leverage", 0.0) or 0.0),
            applied,
        )
        return max(0.0, min(float(cap), peak))

    async def _sub_strategy_proximity_live(
            self, slot: dict, info: dict, price: float,
            frames_cache: dict[str, dict]) -> float | None:
        """Evaluate an open SUB trade's strategy for its current proximity.

        Only called when the vote budget is about to grow, so the OHLCV fetch
        is skipped on ordinary sweeps.
        """
        key = str(slot.get("strategy", "") or "").strip()
        market = str(slot.get("market", "") or "")
        if not key or not market:
            return None
        plugin = (getattr(self, "plugin_strategies", {}) or {}).get(key)
        if plugin is None:
            return None
        frames = frames_cache.get(market)
        if frames is None:
            try:
                frames = await self._fetch_sub_market_frames(market)
            except Exception:
                frames = {}
            frames_cache[market] = frames or {}
        if not frames:
            return None
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        context_info = dict(info or {})
        context_info["market"] = market
        context_info["side"] = side
        context_info["price"] = float(
            price or context_info.get("price", 0.0) or 0.0)
        ctx = self._sub_market_strategy_context(frames, context_info)
        if ctx is None:
            return None
        ctx["price"] = float(price or ctx.get("price") or 0.0)
        evaluator = (getattr(plugin, "evaluate_sr", None)
                     or getattr(plugin, "evaluate", None))
        if evaluator is None:
            return None
        try:
            signal = evaluator(
                frames.get("1m"), frames.get("5m"), frames.get("15m"), ctx)
            value = float(getattr(signal, "proximity_pct", -100.0))
            return value if math.isfinite(value) else None
        except Exception as exc:
            logger.debug(
                "SUB vote-resize proximity %s %s failed: %s",
                key, market, exc)
            return None

    async def _resize_sub_market_slots_for_vote(
            self, ranked: dict[str, dict], cfg: dict) -> None:
        """Ratchet open SUB effective leverage up with directional vote strength.

        The Governor/phase ceiling stays fixed and structural margin is never
        resized by vote. Active SUB trades may only increase leverage, never
        shrink, and only while the opening strategy's proximity is not above
        100% (still in range).
        """
        if (not ENGINE.VOTE_POSITION_RESIZE_ENABLED
                or getattr(self, "daily_pnl_rest", False)
                or getattr(self, "safety_halt", False)):
            return
        now = time.time()
        if (now - float(getattr(self, "_last_sub_vote_resize_sweep", 0.0) or 0.0)
                < ENGINE.VOTE_POSITION_RESIZE_INTERVAL_SECS):
            return
        self._last_sub_vote_resize_sweep = now
        changed = False
        frames_cache: dict[str, dict] = {}

        for slot_no, slot in list(self.sub_market_slots.items()):
            if (slot.get("status") != "open"
                    or slot.get("type") == "swing"
                    or bool(slot.get("tp1_hit", False))):
                continue
            market = str(slot.get("market", "") or "")
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).strip().lower()
            if side not in ("long", "short") or not market:
                continue
            raw_info = (ranked or {}).get(market) or {}
            price = float((raw_info or {}).get("price", 0.0) or 0.0)
            if price <= 0:
                price = float(slot.get("entry_price", 0.0) or 0.0)
            if price <= 0:
                continue
            sl_price = float(slot.get("sl_price", 0.0) or 0.0)
            if sl_price > 0 and ((side == "long" and price <= sl_price)
                                 or (side == "short" and price >= sl_price)):
                continue
            current = float(slot.get("size", 0.0) or 0.0)
            entry = float(slot.get("entry_price", 0.0) or 0.0)
            contract_size = float(slot.get("contract_size", 1.0) or 1.0)
            if current <= 0 or entry <= 0:
                continue
            exposure = current * entry * contract_size
            allocated_margin = float(slot.get("entry_margin", 0.0) or 0.0)
            if allocated_margin <= 0:
                actual_lev = max(1.0, float(
                    slot.get("entry_lev", 0.0)
                    or slot.get("leverage", 0.0) or 1.0))
                allocated_margin = round(exposure / actual_lev, 4)
                slot["entry_margin"] = allocated_margin
                changed = True
            if allocated_margin <= 0:
                continue
            cap = self._sub_slot_cap(slot, cfg)
            actual_lev = exposure / allocated_margin
            if float(slot.get("governor_base_leverage", 0.0) or 0.0) <= 0:
                slot["governor_base_leverage"] = round(min(
                    cap, max(1.0, actual_lev)), 4)
                changed = True
            if float(slot.get("vote_leverage_at_entry", 0.0) or 0.0) <= 0:
                slot["vote_leverage_at_entry"] = round(
                    min(cap, max(0.0, actual_lev)), 4)
                changed = True
            peak = self._sub_vote_leverage_peak(slot, cap)
            current_leverage = self._sub_vote_target_leverage(slot, cfg)
            # Increase-only ratchet: a lower vote never shrinks the lease.
            if current_leverage <= peak + 1e-6:
                if float(slot.get("vote_leverage_peak", 0.0) or 0.0) != peak:
                    slot["vote_leverage_peak"] = round(peak, 4)
                    changed = True
                continue
            # Strategy range gate: no leverage growth past 100% proximity.
            prox = await self._sub_strategy_proximity_live(
                slot, raw_info if isinstance(raw_info, dict) else {},
                price, frames_cache)
            if prox is not None and math.isfinite(prox) and prox > 100.0:
                dash_logger.info(
                    "[SUB VOTE RESIZE] %s leverage %.2fx held: strategy %s "
                    "proximity %.0f%% over range",
                    self._sub_slot_name(slot_no), current_leverage,
                    str(slot.get("strategy", "") or "-"), prox)
                continue

            target = self._sub_vote_resize_target_qty(slot, price, cfg)
            delta = target - current
            if delta <= max(1e-12, current * 1e-9):
                continue
            delta_pct = delta / max(current, 1e-12) * 100.0
            if delta_pct < ENGINE.VOTE_POSITION_RESIZE_MIN_DELTA_PCT:
                continue
            if (now - float(slot.get("last_vote_resize_at", 0.0) or 0.0)
                    < ENGINE.VOTE_POSITION_RESIZE_INTERVAL_SECS):
                continue

            try:
                portfolio_cap = float(self.portfolio_notional_limit())
            except Exception:
                portfolio_cap = 0.0
            if portfolio_cap > 0:
                sub_cap = portfolio_cap * 0.35
                other = sum(
                    float(row.get("notional", 0.0) or 0.0)
                    for number, row in self.sub_market_slots.items()
                    if number != slot_no and row.get("status") == "open")
                remaining = max(0.0, sub_cap - other)
                cap_qty = remaining / max(price * contract_size, 1e-9)
                target = min(target, cap_qty)
                if not (bool(slot.get("paper")) or bool(self.dry_run)):
                    free = max(0.0, float(self.free_margin)
                               - ENGINE.MIN_FREE_MARGIN_USD)
                    exchange_lev = max(float(SUB_MARKET_MAX_LEVERAGE), 1.0)
                    free_qty = free * exchange_lev / max(
                        price * contract_size, 1e-9)
                    target = min(target, current + max(0.0, free_qty))
                delta = target - current
                if delta <= 0 or (delta / max(current, 1e-12) * 100.0
                                  < ENGINE.VOTE_POSITION_RESIZE_MIN_DELTA_PCT):
                    continue

            if slot.get("ladder_rungs"):
                if self._resize_sub_ladder_for_vote(
                        slot_no, slot, target, price,
                        current_leverage, cfg, now):
                    changed = True
                continue

            live_path = not (bool(slot.get("paper")) or bool(self.dry_run))
            fill_price = price
            filled_qty = delta
            if live_path:
                try:
                    filled_qty = float(
                        self.exchange.amount_to_precision(market, filled_qty))
                except Exception:
                    pass
                if filled_qty <= 0 or not math.isfinite(filled_qty):
                    continue
                old_stop = slot.get("stop_order_id")
                old_tp = slot.get("tp_order_id")
                try:
                    if old_stop:
                        await self.exchange.cancel_order(
                            str(old_stop), market, params={"trigger": True})
                    if old_tp:
                        await self.exchange.cancel_order(str(old_tp), market)
                    slot["stop_order_id"] = None
                    slot["tp_order_id"] = None
                    from live.copier_trading import prepare_copier_account
                    await prepare_copier_account(
                        self.exchange, market, SUB_MARKET_MAX_LEVERAGE,
                        require_flat=False)
                    open_side = "buy" if side == "long" else "sell"
                    order = await self.exchange.create_order(
                        market, "market", open_side, filled_qty, None,
                        {"reduceOnly": False,
                         "_copier_trade_id": f"sub:{slot_no}"})
                    if ENGINE.order_rejected(order):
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
                        "[SUB VOTE RESIZE] %s order failed: %s", market, exc)
                    if not await self._arm_sub_market_stop(slot_no):
                        logger.error(
                            "[SUB VOTE RESIZE] %s stop re-arm failed after "
                            "resize error; flattening position", market)
                        await self._close_sub_market_slot(
                            slot_no, "VOTE_RESIZE_STOP_FAILED", price)
                        changed = True
                        continue
                    await self._arm_sub_market_tp(slot_no, cfg)
                    continue

            old_qty = current
            new_qty = old_qty + filled_qty
            new_entry = ((entry * old_qty + fill_price * filled_qty)
                         / max(new_qty, 1e-12))
            if new_qty <= 1e-12:
                await self._close_sub_market_slot(
                    slot_no, "VOTE_ZERO", fill_price,
                    already_flat=bool(live_path))
                changed = True
                continue
            new_notional = new_qty * new_entry * contract_size
            allocated_margin = max(
                float(slot.get("entry_margin", 0.0) or 0.0), 1e-12)
            effective_lev = min(
                cap, max(0.0, new_notional / allocated_margin))
            peak_after = max(
                float(slot.get("vote_leverage_peak", 0.0) or 0.0),
                min(current_leverage, effective_lev))
            slot.update({
                "size": new_qty,
                "entry_price": round(new_entry, 8),
                "notional": round(new_notional, 4),
                "leverage": round(effective_lev, 4),
                "entry_lev": round(effective_lev, 4),
                "governor_base_leverage": round(
                    self._sub_governor_base_leverage(slot, cfg), 4),
                "vote_leverage_peak": round(peak_after, 4),
                "last_vote_resize_at": now,
            })
            if live_path:
                if not await self._arm_sub_market_stop(slot_no):
                    logger.error(
                        "[SUB VOTE RESIZE] %s stop re-arm failed after resize; "
                        "flattening position", market)
                    await self._close_sub_market_slot(
                        slot_no, "VOTE_RESIZE_STOP_FAILED", fill_price)
                    changed = True
                    continue
                if not await self._arm_sub_market_tp(slot_no, cfg):
                    logger.warning(
                        "[SUB VOTE RESIZE] %s TP re-arm failed; protective "
                        "stop remains active", market)
            changed = True
            dash_logger.info(
                "[SUB VOTE RESIZE] %s %s leverage %.2fx (peak %.2fx): "
                "%.8g -> %.8g @ %.8g",
                self._sub_slot_name(slot_no), market,
                current_leverage,
                float(slot.get("vote_leverage_peak") or 0.0),
                old_qty, new_qty, fill_price)

        if changed:
            self._save_sub_market_slots()


    # ------------------------------------------------------------------
    # Sub-market residue clearing: close exchange positions that have no
    # tracked sub-market slot (orphaned positions). Runs before any new
    # entries so residue is cleared before the sniper considers fresh picks.
    # ------------------------------------------------------------------
    async def _clear_sub_market_residue(self, cfg: dict,
                                        ranked: dict | None = None) -> None:
        """Close exchange positions with no tracked sub-market slot (residue).

        Rules:
        1. Only clear on sub-market eligible markets (scanned ranked pool /
           configured sub_markets) to avoid touching anything outside SUB.
        2. Only clear if no open/closing sub slot tracks that market.
        3. Cancel resting stop/TP orders on the residue market first.
        4. Close with reduceOnly market order; log as RESIDUE for audit.
        5. Never clear main-book tracked markets (main market / DEFAULT_MARKET).
        """
        if self.dry_run:
            return
        # Restrict residue clearing to the known SUB universe. If we have no
        # eligible-market evidence this cycle, do nothing (fail safe).
        eligible_sub = {str(k).upper() for k in (ranked or {}) if k}
        try:
            for m in (cfg.get("sub_markets") or []):
                if m:
                    eligible_sub.add(str(m).upper())
        except Exception:
            pass
        if not eligible_sub:
            return
        try:
            all_positions = await self.exchange.fetch_positions() or []
        except Exception:
            logger.debug("SUB residue: could not fetch positions")
            return

        # Build set of markets already tracked by open sub slots.
        # A sleeve being closed (status='closing') still owns its exchange
        # position; never treat it as untracked residue.
        tracked_sub = {
            str(slot.get("market", "")).upper()
            for slot in self.sub_market_slots.values()
            if slot.get("status") in ("open", "closing") and slot.get("market")
        }

        # Build set of markets tracked by main-book open slots so we never
        # close a main position as sub residue. PhysicalSlot has no per-slot
        # ``market`` field; all main slots trade ``self.market`` (e.g.
        # SOL/USDT:USDT). Always protect the main market: main-book positions
        # are managed by the main entry/exit logic, never by the sub-market
        # residue clearer. This also covers restarts where no slot is yet
        # occupied but exchange positions still exist.
        tracked_main = {str(self.market).upper()} if self.market else set()
        try:
            tracked_main.add(str(DEFAULT_MARKET).upper())
        except Exception:
            pass

        for row in all_positions:
            try:
                market = str(row.get("symbol", ""))
                contracts = abs(
                    float(row.get("contracts", row.get("size", 0)) or 0))
                if contracts <= 1e-12:
                    continue
                market_up = market.upper()
                # Skip main-book markets entirely.
                if market_up in tracked_main:
                    continue
                # Only clear positions on markets in the SUB universe that are
                # not owned by an open/closing sleeve.
                if market_up in eligible_sub and market_up not in tracked_sub:
                    side = str(row.get("side", "")).lower()
                    entry_px = float(row.get("entryPrice") or 0)
                    await self._close_sub_market_residue(
                        market, contracts, side, entry_px)
            except Exception:
                continue

    async def _close_sub_market_residue(
            self, market: str, size: float, side: str,
            entry_px: float) -> None:
        """Close one residue position with rules."""
        try:
            # Cancel resting stop/TP orders on the residue market first.
            try:
                open_orders = await self.exchange.fetch_open_orders(market) or []
                for order in open_orders or []:
                    try:
                        await self.exchange.cancel_order(
                            str(order.get("id")), market)
                    except Exception:
                        pass
            except Exception:
                pass

            # Close with reduceOnly market order.
            close_side = "sell" if side == "long" else "buy"
            order = await self.exchange.create_order(
                market, "market", close_side, size, None,
                {"reduceOnly": True})
            exit_price = float(
                (order or {}).get("average")
                or (order or {}).get("price") or 0)

            dash_logger.info(
                "[SUB RESIDUE CLEAR] %s side=%s size=%.4f entry=%.4f "
                "exit=%.4f — no tracked sub slot, position closed",
                market, side, size, entry_px, exit_price)
        except Exception as exc:
            logger.error("SUB residue clear failed for %s: %s", market, exc)

    async def _manage_sub_market_slots(self, ranked: dict[str, dict],
                                       cfg: dict) -> None:
        adopted = False
        for slot in self.sub_market_slots.values():
            if self._adopt_legacy_sub_ladder_state(slot):
                adopted = True
        if adopted:
            self._save_sub_market_slots()
        live_markets = [str(slot.get("market", "")) for slot in self.sub_market_slots.values()
                        if slot.get("status") in ("open", "closing")
                        and not slot.get("paper") and slot.get("market")]
        positions: dict[str, float] | None = None
        if live_markets and not self.dry_run:
            try:
                rows = await self.exchange.fetch_positions(live_markets)
                positions = {}
                for row in rows or []:
                    sym = str(row.get("symbol", ""))
                    if not sym:
                        continue
                    contracts = abs(float(row.get("contracts", row.get("size", 0)) or 0))
                    if contracts > 1e-12:
                        positions[sym] = positions.get(sym, 0.0) + contracts
                self._refresh_live_market_position_lookup(rows, positions)
            except Exception:
                positions = None

        # Clear residue first: close exchange positions with no tracked slot.
        await self._clear_sub_market_residue(cfg, ranked=ranked)

        await self._resize_sub_market_slots_for_vote(ranked, cfg)
        await self._monitor_sub_market_ladders(cfg, ranked=ranked)

        for slot_no in list(self.sub_market_slots):
            slot = self.sub_market_slots.get(slot_no) or {}
            # Finalize slots stuck in 'closing' so they return to the free
            # pool. Paper sleeves clear immediately; live sleeves clear once
            # the exchange no longer reports a matching position.
            if slot.get("status") == "closing":
                market_c = str(slot.get("market", ""))
                if slot.get("paper") or self.dry_run:
                    await self._forget_sub_live_trade(
                        slot_no, verified_flat=True)
                    self.sub_market_slot_clear(slot_no)
                    continue
                if positions is None:
                    # Could not verify against the exchange this cycle; keep
                    # the slot 'closing' and retry on the next tick.
                    continue
                if market_c not in positions:
                    await self._forget_sub_live_trade(
                        slot_no, verified_flat=True)
                    self.sub_market_slot_clear(slot_no)
                    continue
                # Close order may have failed or been partial; slot is stuck
                # in "closing" with a live exchange position. Reset to "open"
                # so TP1/SL/trail management resumes instead of leaving the
                # position orphaned and unmanaged.
                slot["status"] = "open"
                self._save_sub_market_slots()
                dash_logger.warning(
                    "[SUB SLOT REOPEN] %s slot %s was 'closing' but exchange "
                    "position still open — resetting to 'open' for TP/SL/"
                    "trail management.", market_c, slot_no)
                continue
            if slot.get("status") != "open":
                continue
            market = str(slot.get("market", ""))
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).strip().lower()
            is_long = side == "long"
            raw_info = ranked.get(market) or {}
            info = (self._sub_side_info(
                raw_info, side, float(cfg.get("min_score", 45.0) or 45.0))
                if isinstance(raw_info, dict) and raw_info else {})
            if str(info.get("atr_state") or "NO_DATA") != "NO_DATA":
                for _key in ("atr_state", "atr_spike", "atr_direction",
                             "atr_magnitude", "atr_slope_pct",
                             "atr_slope_stiff", "atr_atr_pct", "atr_bars"):
                    if _key in info:
                        slot[_key] = info.get(_key)
            price = float(info.get("price", 0.0) or 0.0)
            score = float(info.get("score", 0.0) or 0.0)
            entry = float(slot.get("entry_price", 0.0) or 0.0)
            size = float(slot.get("size", 0.0) or 0.0)
            contract_size = float(slot.get("contract_size", 1.0) or 1.0)
            # ---- Adopt orphan positions: exchange has a position but slot lost its entry ----
            if entry <= 0 and size <= 0:
                live_pos = self._live_market_position_for(market, side)
                if live_pos and float(live_pos.get("contracts", 0) or 0) > 1e-12:
                    # Exchange reports a position but our slot lost its entry data.
                    # Adopt it so SL/TP/trail management can resume.
                    ex_entry = float(live_pos.get("entry_price") or 0.0)
                    ex_size = float(live_pos.get("contracts") or 0.0)
                    if ex_entry > 0 and ex_size > 0:
                        slot["entry_price"] = round(ex_entry, 8)
                        slot["size"] = round(ex_size, 8)
                        slot["notional"] = round(ex_entry * ex_size * contract_size, 4)
                        slot["opened_at"] = float(live_pos.get("fetched_at", time.time()) or time.time())
                        entry = slot["entry_price"]
                        size = slot["size"]
                        # Repair SL/TP levels for the adopted position
                        sl_pct = float(cfg.get("sl_pct", 2.0) or 2.0)
                        tp_pct = float(cfg.get("tp_pct", sl_pct) or sl_pct)
                        if is_long:
                            slot["sl_price"] = round(entry * (1.0 - sl_pct / 100.0), 8)
                            slot["tp_price"] = round(entry * (1.0 + tp_pct / 100.0), 8)
                            slot["tp2_price"] = round(entry * (1.0 + 2.0 * tp_pct / 100.0), 8)
                        else:
                            slot["sl_price"] = round(entry * (1.0 + sl_pct / 100.0), 8)
                            slot["tp_price"] = round(entry * (1.0 - tp_pct / 100.0), 8)
                            slot["tp2_price"] = round(entry * (1.0 - 2.0 * tp_pct / 100.0), 8)
                        slot["sl_pct"] = sl_pct
                        slot["be_price"] = entry
                        slot["be_active"] = False
                        self._save_sub_market_slots()
                        dash_logger.warning(
                            "[SUB ORPHAN ADOPT] %s slot %s adopted exchange position "
                            "entry=%.4f size=%.4f — slot had no entry data",
                            market, slot_no, entry, size)
                        ENGINE.trace(
                            "sub_orphan_adopt", market=market, side=side, slot=slot_no,
                            entry=entry, size=size, reason="adopted exchange position with no slot entry")
                else:
                    # Exchange has no position and slot has no entry — truly orphaned.
                    if slot.get("status") == "open":
                        dash_logger.warning(
                            "[SUB ORPHAN CLEAR] %s slot %s open but no exchange position "
                            "and no entry data — clearing slot", market, slot_no)
                        self.sub_market_slot_clear(slot_no)
                        continue

            if entry > 0:
                # Repair persisted SL/TP levels for the slot's side so a
                # surviving sleeve always has a valid protective trigger.
                sl_pct = float(cfg.get("sl_pct", 2.0) or 2.0)
                # Params are master: honor the configured tp_pct instead of
                # forcing TP1 == SL. Falls back to SL only when unset.
                tp_pct = float(cfg.get("tp_pct", sl_pct) or sl_pct)
                sl_price = float(slot.get("sl_price", 0.0) or 0.0)
                tp_price = float(slot.get("tp_price", 0.0) or 0.0)
                healed = False
                if is_long:
                    if not (0.0 < sl_price < entry):
                        slot["sl_price"] = round(entry * (1.0 - sl_pct / 100.0), 8)
                        healed = True
                    if not (tp_price > entry):
                        slot["tp_price"] = round(entry * (1.0 + tp_pct / 100.0), 8)
                        healed = True
                    if not slot.get("tp2_price"):
                        slot["tp2_price"] = round(
                            entry * (1.0 + 2.0 * tp_pct / 100.0), 8)
                        healed = True
                else:
                    if sl_price < entry:
                        slot["sl_price"] = round(entry * (1.0 + sl_pct / 100.0), 8)
                        healed = True
                    if not (0.0 < tp_price < entry):
                        slot["tp_price"] = round(entry * (1.0 - tp_pct / 100.0), 8)
                        healed = True
                    if not slot.get("tp2_price"):
                        slot["tp2_price"] = round(
                            entry * (1.0 - 2.0 * tp_pct / 100.0), 8)
                        healed = True
                if float(slot.get("sl_pct", 0.0) or 0.0) <= 0:
                    slot["sl_pct"] = sl_pct
                    healed = True
                if not slot.get("leverage"):
                    slot["leverage"] = int(cfg.get("leverage", 0) or 0)
                    healed = True
                if not slot.get("be_price"):
                    slot["be_price"] = entry
                    healed = True
                current_sl = float(slot.get("sl_price", 0.0) or 0.0)
                if is_long:
                    new_be_active = bool(current_sl >= entry > 0)
                else:
                    new_be_active = bool(0 < current_sl <= entry)
                if bool(slot.get("be_active", False)) != new_be_active:
                    slot["be_active"] = new_be_active
                    healed = True
                if healed:
                    self._save_sub_market_slots()
            if price > 0 and entry > 0 and size > 0:
                self._refresh_sub_slot_upnl(slot, price)
                slot["last_score"] = score
            # ---- Swing sleeve management (HTF close-of-candle, wider stops) ----
            # ---- BE / trailing / runner logic (sub-market scalper) ----
            sl_pct_cfg = float(cfg.get("sl_pct", 5.0) or 5.0)
            tp_pct_cfg = float(cfg.get("tp_pct", 4.0) or 4.0)
            be_trigger_pct = float(cfg.get("be_trigger_pct", 90.0) or 90.0)
            trail_activation_pct = float(cfg.get("trail_activation_pct", 50.0) or 50.0)
            trail_distance_pct = float(cfg.get("trail_distance_pct", 25.0) or 25.0)
            tp1_close_pct = float(cfg.get("tp1_close_pct", 50.0) or 50.0)
            tp2_pct_cfg = float(cfg.get("tp2_pct", 10.0) or 10.0)

            tp1_distance_pct = tp_pct_cfg  # distance from entry to TP1
            # BE trigger price: entry moved toward TP1 by be_trigger_pct%
            if is_long:
                be_trigger_px = entry + (entry * tp1_distance_pct / 100.0) * (be_trigger_pct / 100.0)
                trail_activation_px = entry + (entry * tp1_distance_pct / 100.0) * (trail_activation_pct / 100.0)
            else:
                be_trigger_px = entry - (entry * tp1_distance_pct / 100.0) * (be_trigger_pct / 100.0)
                trail_activation_px = entry - (entry * tp1_distance_pct / 100.0) * (trail_activation_pct / 100.0)

            sl_price = float(slot.get("sl_price", 0.0) or 0.0)
            tp_now = float(slot.get("tp_price", 0.0) or 0.0)
            tp2_price = float(slot.get("tp2_price", 0.0) or 0.0)
            be_active = bool(slot.get("be_active", False))
            tp1_hit = bool(slot.get("tp1_hit", False))

            # Set TP2 (runner) if not set
            if entry > 0 and not tp2_price:
                if is_long:
                    slot["tp2_price"] = round(entry * (1.0 + tp2_pct_cfg / 100.0), 8)
                else:
                    slot["tp2_price"] = round(entry * (1.0 - tp2_pct_cfg / 100.0), 8)
                tp2_price = float(slot["tp2_price"])
                self._save_sub_market_slots()

            # BE activation: price reaches be_trigger_pct% of TP1 distance → move SL to entry
            if entry > 0 and price > 0 and not be_active:
                be_hit = (price >= be_trigger_px) if is_long else (price <= be_trigger_px)
                if be_hit:
                    if is_long:
                        slot["sl_price"] = round(entry, 8)
                    else:
                        slot["sl_price"] = round(entry, 8)
                    slot["be_price"] = entry
                    slot["be_active"] = True
                    slot["sl_pct"] = 0.0
                    self._save_sub_market_slots()
                    dash_logger.info(
                        "[SUB BE] %s side=%s entry=%.4f be=%.4f price=%.4f "
                        "(BE at %.0f%% of TP1)", market, side, entry, entry,
                        price, be_trigger_pct)
                    ENGINE.trace(
                        "post_tp1_lock", market=market, side=side, entry=entry,
                        price=price, reason="sub breakeven activated",
                        be_price=entry, be_trigger_pct=be_trigger_pct,
                        sl_price=entry)
                    be_active = True
                    sl_price = entry

            # Smart candle-structure trailing stop (sub-market scalper)
            # Trail SL at recent swing low/high (structure), tightening only
            # on confirmed retests. Won't stop the runner early on noise wicks.
            trail_lookback = int(cfg.get("trail_lookback", 30) or 30)
            struct_sl = None
            try:
                frames = await self._fetch_sub_market_frames(market)
                df_1m = frames.get("1m")
                if df_1m is not None and len(df_1m) >= max(5, trail_lookback):
                    if is_long:
                        struct_sl = float(df_1m["low"].astype(float).tail(trail_lookback).min())
                    else:
                        struct_sl = float(df_1m["high"].astype(float).tail(trail_lookback).max())
            except Exception as exc:
                logger.debug("Sub-market struct trail frames failed for %s: %s", market, exc)

            if entry > 0 and price > 0 and struct_sl and struct_sl > 0:
                # Trail activates along with TP1 (at the TP1 price), not before.
                # After TP1 partial close (SL at BE), the trail keeps lifting the
                # runner's stop toward structure so the runner isn't given back.
                trail_active = (price >= tp_now) if is_long else (0 < price <= tp_now)
                if trail_active and tp_now > 0:
                    trail_tighten_pct = float(cfg.get("trail_tighten_pct", 10.0) or 10.0)
                    if is_long:
                        # Smart structure trail: tighten SL toward the recent swing low on each
                        # retest, but never closer than trail_tighten_pct% below price (noise
                        # buffer) and never more than trail_tighten_pct% of the gap per cycle,
                        # so the runner is not stopped early by a wick.
                        price_floor = price * (1.0 - trail_tighten_pct / 100.0)
                        target = max(struct_sl, price_floor)
                        if sl_price > 0:
                            gap = target - sl_price
                            if gap > 0:
                                new_sl = sl_price + gap * (trail_tighten_pct / 100.0)
                                new_sl = max(new_sl, price_floor)
                            else:
                                new_sl = sl_price
                        else:
                            new_sl = target
                        if new_sl > sl_price + 1e-9:
                            slot["sl_price"] = round(new_sl, 8)
                            slot["sl_pct"] = round(abs(new_sl - entry) / entry * 100.0, 4) if entry > 0 else 0.0
                            self._save_sub_market_slots()
                            dash_logger.info(
                                "[SUB TRAIL-STRUCT] %s side=%s price=%.4f sl=%.4f "
                                "(struct low %d candles, tighten %.1f%%)", market, side,
                                price, new_sl, trail_lookback, trail_tighten_pct)
                    else:
                        # Mirror for shorts: lower SL toward the recent swing high on each
                        # retest, never closer than trail_tighten_pct% above price.
                        price_ceiling = price * (1.0 + trail_tighten_pct / 100.0)
                        target = min(struct_sl, price_ceiling)
                        if sl_price > 0:
                            gap = target - sl_price
                            if gap < 0:
                                new_sl = sl_price + gap * (trail_tighten_pct / 100.0)
                                new_sl = min(new_sl, price_ceiling)
                            else:
                                new_sl = sl_price
                        else:
                            new_sl = target
                        if new_sl < sl_price - 1e-9:
                            slot["sl_price"] = round(new_sl, 8)
                            slot["sl_pct"] = round(abs(new_sl - entry) / entry * 100.0, 4) if entry > 0 else 0.0
                            self._save_sub_market_slots()
                            dash_logger.info(
                                "[SUB TRAIL-STRUCT] %s side=%s price=%.4f sl=%.4f "
                                "(struct high %d candles, tighten %.1f%%)", market, side,
                                price, new_sl, trail_lookback, trail_tighten_pct)

            # TP1 partial close: close tp1_close_pct% at TP1, move SL to BE,
            # remaining runs to TP2 (final)
            if entry > 0 and price > 0 and not tp1_hit:
                tp1_hit_now = (price >= tp_now) if is_long else (0 < price <= tp_now)
                if tp1_hit_now and tp_now > 0:
                    close_pct = tp1_close_pct / 100.0
                    close_size = size * close_pct
                    remaining_size = size - close_size
                    # Partial close at TP1: reduce-only order on exchange,
                    # then update slot for the remaining runner position.
                    if close_size > 0 and not self.dry_run and not slot.get("paper"):
                        try:
                            close_side = "buy" if is_long else "sell"
                            await self.exchange.create_order(
                                market, "market", close_side,
                                close_size, None, {"reduceOnly": True})
                        except Exception as exc:
                            dash_logger.error(
                                "[SUB TP1 PARTIAL] %s close failed: %s",
                                market, exc)
                    elif close_size > 0:
                        # Paper mode: just reduce the tracked size
                        pass
                    # Update slot for remaining runner position
                    slot["size"] = remaining_size
                    slot["notional"] = round(
                        remaining_size * price * contract_size, 4)
                    slot["tp1_hit"] = True
                    slot["be_price"] = entry
                    slot["be_active"] = True
                    # Remaining SL moves to entry (BE) after TP1
                    slot["sl_price"] = round(entry, 8)
                    slot["sl_pct"] = 0.0
                    # Remaining target is TP2 (final runner)
                    slot["tp_price"] = round(tp2_price, 8) if tp2_price else slot.get("tp_price")
                    self._save_sub_market_slots()
                    dash_logger.info(
                        "[SUB TP1] %s side=%s entry=%.4f tp1=%.4f price=%.4f "
                        "close=%.4f remain=%.4f sl=BE=%.4f tp2=%.4f",
                        market, side, entry, tp_now, price, close_size,
                        remaining_size, entry, tp2_price)
                    ENGINE.trace(
                        "tp1_hit", market=market, side=side, entry=entry,
                        price=price, reason="sub TP1 partial close",
                        tp1_price=tp_now, close_size=close_size,
                        remaining_size=remaining_size, sl_price=entry,
                        tp2_price=tp2_price)
                    tp1_hit = True
                    sl_price = entry
                    tp_now = tp2_price if tp2_price else tp_now
                    # Don't continue - let trailing/runner logic handle the rest
            if slot.get("type") == "swing":
                # Max hold: swing_hold_hours
                max_hold_h = float(cfg.get("swing_hold_hours", 48) or 48)
                opened_at = float(slot.get("opened_at", 0.0) or 0.0)
                if self._time_stops_active() and max_hold_h > 0 and opened_at > 0:
                    held_h = (time.time() - opened_at) / 3600.0
                    if held_h >= max_hold_h:
                        dash_logger.info(
                            "[SWING EXIT] %s max hold %.0f h reached — closing "
                            "to rescan", market, max_hold_h)
                        ENGINE.trace(
                            "time_stop", market=market, side=side,
                            entry=entry, price=price or entry,
                            reason="swing max hold reached",
                            max_hold_h=max_hold_h, held_h=held_h)
                        await self._close_sub_market_slot(
                            slot_no, "MAX_HOLD", price or entry)
                        continue

                # SL/TP hits (after BE/trailing/runner updates)
                sl_now = float(slot.get("sl_price", 0.0) or 0.0)
                tp_now = float(slot.get("tp_price", 0.0) or 0.0)
                if price > 0 and entry > 0:
                    if is_long:
                        hit_sl = sl_now > 0 and price <= sl_now
                        hit_tp = tp_now > 0 and price >= tp_now
                    else:
                        hit_sl = sl_now > 0 and price >= sl_now
                        hit_tp = tp_now > 0 and 0 < price <= tp_now
                    if hit_sl:
                        ENGINE.trace(
                            "stop_loss", market=market, side=side,
                            entry=entry, price=price,
                            reason="swing SL hit",
                            sl_price=sl_now, tp_price=tp_now)
                        await self._close_sub_market_slot(
                            slot_no, "SL", price)
                        continue
                    if hit_tp:
                        ENGINE.trace(
                            "tp2_hit", market=market, side=side,
                            entry=entry, price=price,
                            reason="swing TP hit",
                            sl_price=sl_now, tp_price=tp_now)
                        await self._close_sub_market_slot(
                            slot_no, "TP", price)
                        continue
                # Swing trend fade: close when HTF phase flips away from side.
                # Swing holds through minor noise: 3 scans grace.
                has_phase = bool(info) and any(
                    k in info for k in ("supertrend", "ema_bearish", "rsi"))
                want_bias = "BULLISH" if is_long else "BEARISH"
                if has_phase:
                    held_phase, held_bias = self._effective_phase(
                        info, float(cfg.get("swing_min_score", 45.0) or 45.0))
                    slot["phase"] = held_phase
                    slot["bias"] = held_bias
                    if held_bias != want_bias:
                        slot["swing_phase_fade_count"] = int(
                            slot.get("swing_phase_fade_count", 0) or 0) + 1
                    else:
                        slot["swing_phase_fade_count"] = 0
                    if int(slot.get("swing_phase_fade_count", 0) or 0) >= 3:
                        dash_logger.info(
                            "[SWING EXIT] %s phase=%s bias=%s after %d scans "
                            "(HTF trend faded) — closing to rescan",
                            market, held_phase, held_bias,
                            int(slot.get("swing_phase_fade_count", 0) or 0))
                        ENGINE.trace(
                            "stop_loss", market=market, side=side,
                            entry=entry, price=price or entry,
                            reason="swing phase faded",
                            phase=held_phase, bias=held_bias,
                            fade_count=int(slot.get("swing_phase_fade_count", 0) or 0))
                        await self._close_sub_market_slot(
                            slot_no, f"SWING_PHASE_FADED_{held_phase}",
                            price or entry)
                        continue
                # Repair SL/TP for swing using ATR-multiplied levels
                atr_pct = float(info.get("atr_pct", 0.0) or 0.0)
                sl_pct = atr_pct * float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0) * 100.0
                sl_pct = max(sl_pct, 1.0)
                if entry > 0:
                    sl_price = float(slot.get("sl_price", 0.0) or 0.0)
                    tp_price = float(slot.get("tp_price", 0.0) or 0.0)
                    healed = False
                    if is_long:
                        if not (0.0 < sl_price < entry):
                            tp_pct2 = sl_pct * (
                                float(cfg.get("swing_tp_atr_mult", 4.0) or 4.0)
                                / max(float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0), 1e-9))
                            slot["sl_price"] = round(
                                entry * (1.0 - sl_pct / 100.0), 8)
                            slot["tp_price"] = round(
                                entry * (1.0 + tp_pct2 / 100.0), 8)
                            healed = True
                        if not slot.get("tp2_price"):
                            tp_pct2 = sl_pct * (
                                float(cfg.get("swing_tp_atr_mult", 4.0) or 4.0)
                                / max(float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0), 1e-9))
                            slot["tp2_price"] = round(
                                entry * (1.0 + 2.0 * tp_pct2 / 100.0), 8)
                            healed = True
                    else:
                        if sl_price < entry:
                            tp_pct2 = sl_pct * (
                                float(cfg.get("swing_tp_atr_mult", 4.0) or 4.0)
                                / max(float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0), 1e-9))
                            slot["sl_price"] = round(
                                entry * (1.0 + sl_pct / 100.0), 8)
                            slot["tp_price"] = round(
                                entry * (1.0 - tp_pct2 / 100.0), 8)
                            healed = True
                        if not slot.get("tp2_price"):
                            tp_pct2 = sl_pct * (
                                float(cfg.get("swing_tp_atr_mult", 4.0) or 4.0)
                                / max(float(cfg.get("swing_sl_atr_mult", 2.0) or 2.0), 1e-9))
                            slot["tp2_price"] = round(
                                entry * (1.0 - 2.0 * tp_pct2 / 100.0), 8)
                            healed = True
                    if healed:
                        self._save_sub_market_slots()
                continue  # skip scalp-specific exit logic
            # Hold the sleeve only while the market stays bearish. WEAK BEAR
            # still counts as bearish; a fade to NEUTRAL/BULL for a few cycles
            # closes the sleeve so the sniper can rescan for a fresh market.
            # Skip when the scan row lacks phase inputs (avoid false fades).
            hold_phase = str(cfg.get("sub_market_hold_phase", "bearish")
                             or "bearish").strip().lower()
            has_phase_fields = bool(info) and any(
                key in info for key in
                ("supertrend", "ema_bearish", "ema_bullish", "rsi"))
            want_bias = "BULLISH" if is_long else "BEARISH"
            if has_phase_fields and hold_phase == "bearish":
                held_phase, held_bias = self._effective_phase(
                    info, float(cfg.get("min_score", 45.0) or 45.0))
                slot["phase"] = held_phase
                slot["bias"] = held_bias
                if held_bias != want_bias:
                    slot["phase_fade_count"] = int(
                        slot.get("phase_fade_count", 0) or 0) + 1
                else:
                    slot["phase_fade_count"] = 0
                grace = max(1, int(
                    cfg.get("sub_market_phase_exit_grace_scans", 2) or 2))
                if int(slot.get("phase_fade_count", 0) or 0) >= grace:
                    dash_logger.info(
                        "[SUB EXIT] %s side=%s phase=%s bias=%s after %d scans "
                        "(trend faded) — closing to rescan",
                        market, side, held_phase, held_bias,
                        int(slot.get("phase_fade_count", 0) or 0))
                    ENGINE.trace(
                        "stop_loss", market=market, side=side,
                        entry=entry, price=price or entry,
                        reason="sub phase faded",
                        phase=held_phase, bias=held_bias,
                        fade_count=int(slot.get("phase_fade_count", 0) or 0))
                    await self._close_sub_market_slot(
                        slot_no, f"PHASE_FADED_{held_phase}", price or entry)
                    continue
            else:
                slot["phase_fade_count"] = 0

            # Optional hard hold limit so a stale sleeve cannot pin a slot
            # forever. 0 disables it; a live sleeve still exits on its stop.
            max_hold = float(cfg.get("sub_market_max_hold_min", 0.0) or 0.0)
            opened_at = float(slot.get("opened_at", 0.0) or 0.0)
            if self._time_stops_active() and max_hold > 0 and opened_at > 0:
                held_min = (time.time() - opened_at) / 60.0
                if held_min >= max_hold:
                    dash_logger.info(
                        "[SUB EXIT] %s max hold %.0f min reached — closing to rescan",
                        market, max_hold)
                    ENGINE.trace(
                        "time_stop", market=market, side=side,
                        entry=entry, price=price or entry,
                        reason="sub max hold reached",
                        max_hold_min=max_hold, held_min=held_min)
                    await self._close_sub_market_slot(
                        slot_no, "MAX_HOLD", price or entry)
                    continue

            # A stretched bear leg that has flipped Supertrend is no longer a
            # safe short. Exit an existing sleeve before exhaustion becomes a
            # reversal loss.
            if (not is_long and info and price > 0
                    and float(info.get("exhaustion", 0.0) or 0.0)
                    >= min(100.0, float(cfg.get("exhaustion_score", 60.0) or 60.0) + 15.0)
                    and int(float(info.get("supertrend", -1) or -1)) >= 0):
                ENGINE.trace(
                    "stop_loss", market=market, side=side, entry=entry,
                    price=price, reason="sub bear exhaustion",
                    exhaustion_score=float(info.get("exhaustion", 0.0) or 0.0))
                await self._close_sub_market_slot(slot_no, "BEAR_EXHAUSTION", price)
                continue
            if slot.get("paper"):
                if not info:
                    continue
                sl_now = float(slot.get("sl_price", 0.0) or 0.0)
                tp_now = float(slot.get("tp_price", 0.0) or 0.0)
                if is_long:
                    hit_sl = price > 0 and sl_now > 0 and price <= sl_now
                    hit_tp = tp_now > 0 and price >= tp_now
                else:
                    hit_sl = price >= sl_now > 0
                    hit_tp = 0 < price <= tp_now
                if hit_sl:
                    ENGINE.trace(
                        "stop_loss", market=market, side=side, entry=entry,
                        price=price, reason="paper SL hit",
                        sl_price=sl_now, tp_price=tp_now)
                    await self._close_sub_market_slot(slot_no, "SL", price)
                elif hit_tp:
                    ENGINE.trace(
                        "tp2_hit", market=market, side=side, entry=entry,
                        price=price, reason="paper TP hit",
                        sl_price=sl_now, tp_price=tp_now)
                    await self._close_sub_market_slot(slot_no, "TP", price)
                elif score < float(cfg["exit_score"]):
                    ENGINE.trace(
                        "stop_loss", market=market, side=side, entry=entry,
                        price=price, reason="paper trend faded",
                        score=score, exit_score=float(cfg["exit_score"]))
                    await self._close_sub_market_slot(slot_no, "TREND_FADED", price)
                else:
                    await self._scale_sub_market_slot(
                        slot_no, price, info, cfg)
                continue

            if positions is not None:
                if market not in positions:
                    # The exchange-side stop or a manual exit already flattened it.
                    ENGINE.trace(
                        "stop_loss", market=market, side=side, entry=entry,
                        price=price or entry, reason="sub flattened (exchange/manual close)",
                        already_flat=True)
                    await self._close_sub_market_slot(
                        slot_no, "FLATTENED", price or entry, already_flat=True)
                    continue
            else:
                # Batch position fetch failed; verify this market individually
                # so a slot whose exchange position is gone still gets flattened.
                try:
                    rows = await self.exchange.fetch_positions([market]) or []
                    still_open = any(
                        str(r.get("symbol", r.get("market", "")) or "") == market
                        and abs(float(r.get("contracts", r.get("size", 0)) or 0)) > 1e-12
                        for r in rows)
                    if not still_open:
                        ENGINE.trace(
                            "stop_loss", market=market, side=side, entry=entry,
                            price=price or entry, reason="sub flattened (exchange/manual close)",
                            already_flat=True)
                        await self._close_sub_market_slot(
                            slot_no, "FLATTENED", price or entry, already_flat=True)
                        continue
                except Exception:
                    # Can't verify this cycle; skip and retry next tick.
                    pass
            if not info:
                continue
            tp_now = float(slot.get("tp_price", 0.0) or 0.0)
            hit_tp = (tp_now > 0 and price >= tp_now) if is_long else (
                0 < price <= tp_now)
            if hit_tp:
                ENGINE.trace(
                    "tp2_hit", market=market, side=side, entry=entry,
                    price=price, reason="sub live TP hit",
                    tp_price=tp_now)
                await self._close_sub_market_slot(slot_no, "TP", price)
            elif score < float(cfg["exit_score"]):
                ENGINE.trace(
                    "stop_loss", market=market, side=side, entry=entry,
                    price=price, reason="sub live trend faded",
                    score=score, exit_score=float(cfg["exit_score"]))
                await self._close_sub_market_slot(slot_no, "TREND_FADED", price)
            else:
                await self._scale_sub_market_slot(slot_no, price, info, cfg)
                if not slot.get("stop_order_id"):
                    await self._arm_sub_market_stop(slot_no)

    async def _scale_sub_market_slot(self, slot_no: int, price: float,
                                     info: dict, cfg: dict) -> bool:
        """Scale a confirmed 1x ORANGE probe only while GREEN is active."""
        slot = self.sub_market_slots.get(slot_no) or {}
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        if (slot.get("status") != "open" or slot.get("type") == "swing"
                or not self._sub_side_allowed(cfg, side)):
            return False
        if int(slot.get("scale_stage", 0) or 0) != 1:
            return False
        market = str(slot.get("market", "") or "")
        if not market or price <= 0:
            return False
        side_info = self._sub_side_info(
            info, side, float(cfg.get("min_score", 45.0) or 45.0))
        raw_phase = self._normalized_phase(side_info.get("phase") or "NEUTRAL")
        scope = f"SUB_LONG:{market}" if side == "long" else f"SUB:{market}"
        traffic = self._phase_sequence_for_side(
            scope, raw_phase, side, advance=True,
            kdj=self._traffic_kdj_from_info(side_info),
            atr_spike=self._traffic_atr_spike_from_info(side_info))
        if not traffic.get("scale_allowed"):
            dash_logger.info(
                "[SUB SCALE HELD] %s phase=%s light=%s — %s",
                self._sub_slot_name(slot_no), raw_phase,
                traffic.get("light"), traffic.get("reason"))
            return False

        current_leverage = float(
            slot.get("entry_lev") or slot.get("leverage") or 1.0)
        approved_cap = float(self._sub_slot_cap(slot, cfg))

        entry_margin = float(slot.get("entry_margin", 0.0) or 0.0)
        if entry_margin <= 0:
            initial_notional = float(slot.get("notional", 0.0) or 0.0)
            entry_margin = initial_notional / max(current_leverage, 1.0)
        if entry_margin <= 0:
            return False
        contract_size = float(slot.get("contract_size", 1.0) or 1.0)
        current_size = float(slot.get("size", 0.0) or 0.0)
        if current_size <= 0:
            return False

        # Scale toward the vote-boosted effective leverage, never above the
        # approved cap and never below leverage already applied.
        target_leverage = min(
            approved_cap,
            max(current_leverage, self._sub_vote_target_leverage(slot, cfg)),
        )
        target_notional = entry_margin * target_leverage
        try:
            portfolio_cap = float(self.portfolio_notional_limit())
        except Exception:
            portfolio_cap = 0.0
        if portfolio_cap > 0:
            sub_cap = portfolio_cap * 0.35
            other_notional = sum(
                float(row.get("notional", 0.0) or 0.0)
                for number, row in self.sub_market_slots.items()
                if number != slot_no and row.get("status") == "open")
            target_notional = min(target_notional,
                                  max(0.0, sub_cap - other_notional))

        current_mark_notional = current_size * price * contract_size
        if target_notional <= current_mark_notional:
            slot["scale_stage"] = 2
            self._save_sub_market_slots()
            return False
        raw_add = ((target_notional - current_mark_notional)
                   / max(price * contract_size, 1e-9))
        if raw_add <= 0:
            return False

        live_path = not (bool(slot.get("paper")) or bool(self.dry_run))
        exchange_leverage = int(SUB_MARKET_MAX_LEVERAGE)
        if live_path:
            from live.copier_trading import prepare_copier_account
            try:
                additional_qty = float(
                    self.exchange.amount_to_precision(market, raw_add))
            except Exception as exc:
                logger.warning(
                    "Sub-market scale sizing failed for %s: %s", market, exc)
                return False
        else:
            additional_qty = round(raw_add, 8)
        if additional_qty <= 0 or not math.isfinite(additional_qty):
            return False
        fill_price = price

        # Always set the market leverage first, immediately before the
        # execution command. Exposure is controlled by notional, never by
        # steering the exchange leverage between 1x and the governor cap.
        if live_path:
            try:
                await prepare_copier_account(
                    self.exchange, market, exchange_leverage,
                    require_flat=False)
                self.trade_setup_ready = True
                self.trade_setup_market = market
                self.trade_setup_leverage = exchange_leverage
                with open(str(SUB_DEBUG_LOG), "a") as _lf:
                    _lf.write(
                        f"[DEBUG {time.time()}] SUB_LEVERAGE ok "
                        f"market={market} exchange_leverage={exchange_leverage}x "
                        f"effective_cap={approved_cap:g}x\n")
            except Exception as exc:
                try:
                    with open(str(SUB_DEBUG_LOG), "a") as _le:
                        _le.write(
                            f"[DEBUG {time.time()}] SUB_LEVERAGE_FAIL "
                            f"market={market} exchange_leverage={exchange_leverage}x "
                            f"reason={type(exc).__name__}: {exc}\n")
                except OSError:
                    pass
                logger.warning(
                    "Sub-market leverage setup failed for %s: %s",
                    market, exc)
                return False

        if live_path:
            old_stop_id = slot.get("stop_order_id")
            if old_stop_id:
                try:
                    await self.exchange.cancel_order(
                        str(old_stop_id), market, params={"trigger": True})
                except Exception as exc:
                    logger.warning(
                        "Sub-market scale held: could not cancel old stop for "
                        "slot %s: %s", slot_no, exc)
                    return False
                slot["stop_order_id"] = None
                self._save_sub_market_slots()
            try:
                open_side = "buy" if side == "long" else "sell"
                order = await self.exchange.create_order(
                    market, "market", open_side, additional_qty, None,
                    {"reduceOnly": False,
                     "_copier_trade_id": f"sub:{slot_no}"})
                if ENGINE.order_rejected(order):
                    raise RuntimeError("exchange rejected scale-in order")
                fill_price = float(
                    (order or {}).get("average") or (order or {}).get("price")
                    or price)
                filled_add = float(
                    (order or {}).get("filled") or (order or {}).get("amount")
                    or additional_qty)
                if filled_add > 0 and math.isfinite(filled_add):
                    additional_qty = filled_add
            except Exception as exc:
                logger.error(
                    "Sub-market scale order failed for slot %s: %s", slot_no, exc)
                if slot.get("stop_order_id") is None:
                    await self._arm_sub_market_stop(slot_no)
                return False

        old_entry = float(slot.get("entry_price", 0.0) or 0.0)
        final_size = current_size + additional_qty
        weighted_entry = (
            (old_entry * current_size + fill_price * additional_qty)
            / max(final_size, 1e-9))
        final_notional = final_size * weighted_entry * contract_size
        actual_leverage = max(0.0, min(
            approved_cap, final_notional / max(entry_margin, 1e-9)))

        if live_path:
            old_tp_id = slot.get("tp_order_id")
            if old_tp_id:
                try:
                    await self.exchange.cancel_order(str(old_tp_id), market)
                except Exception as exc:
                    logger.warning(
                        "Sub-market old TP cancel failed for slot %s: %s",
                        slot_no, exc)
                slot["tp_order_id"] = None

        governor_base = self._sub_governor_base_leverage(slot, cfg)
        entry_vote_lev = float(
            slot.get("vote_leverage_at_entry", 0.0)
            or slot.get("entry_lev", 0.0) or 1.0)
        slot.update({
            "entry_price": round(weighted_entry, 8),
            "size": round(final_size, 8),
            "notional": round(final_notional, 4),
            "entry_lev": round(actual_leverage, 4),
            "leverage": round(actual_leverage, 4),
            "market_leverage": float(exchange_leverage),
            "scale_stage": 2,
            "risk_per_unit": round(
                abs(float(slot.get("sl_price", 0.0) or 0.0) - weighted_entry), 8),
            "last_scale_at": time.time(),
            "scale_cap": approved_cap,
            "governor_base_leverage": round(governor_base, 4),
            "vote_governor_leverage": round(governor_base, 4),
            "vote_leverage_at_entry": round(entry_vote_lev, 4),
            "vote_leverage_peak": round(max(
                float(slot.get("vote_leverage_peak", 0.0) or 0.0),
                actual_leverage), 4),
            "vote_base_notional": 0.0,
            "vote_budget_at_entry": 0.0,
            "vote_budget_peak": 0.0,
            "last_vote_resize_at": time.time(),
        })
        self._save_sub_market_slots()

        if live_path:
            await self._arm_sub_market_stop(slot_no)
            await self._arm_sub_market_tp(slot_no, cfg)

        dash_logger.info(
            "[SUB SCALE] %s %s +%g -> %g @ %.6g | %gx -> %.2fx / cap %gx",
            self._sub_slot_name(slot_no), market, additional_qty,
            float(slot.get("size", 0.0) or 0.0), fill_price,
            current_leverage, float(slot.get("entry_lev", 0.0) or 0.0),
            approved_cap)
        return True

    async def _arm_sub_market_stop(self, slot_no: int) -> bool:
        slot = self.sub_market_slots.get(slot_no) or {}
        if slot.get("status") != "open" or slot.get("paper"):
            return False
        market = str(slot.get("market", ""))
        size = float(slot.get("size", 0.0) or 0.0)
        sl_price = float(slot.get("sl_price", 0.0) or 0.0)
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        if not market or size <= 0 or sl_price <= 0:
            return False
        old_stop_id = slot.get("stop_order_id")
        if old_stop_id:
            try:
                await self.exchange.cancel_order(
                    str(old_stop_id), market, params={"trigger": True})
            except Exception as exc:
                logger.warning(
                    "Sub-market SL replace held for slot %s: %s", slot_no, exc)
                try:
                    live_ids = {
                        str(o.get("id")) for o in await self.list_price_orders()}
                except Exception:
                    return False
                if str(old_stop_id) in live_ids:
                    return False
            slot["stop_order_id"] = None
            self._save_sub_market_slots()
        try:
            sl_price = float(self.exchange.price_to_precision(market, sl_price))
            # SHORT: buy-stop above entry. LONG: sell-stop below entry.
            close_side = "sell" if side == "long" else "buy"
            order = await self.exchange.create_order(
                market, "market", close_side, size, None,
                {"stopLossPrice": sl_price, "reduceOnly": True})
            slot["stop_order_id"] = str(order.get("id") or "")
            self._save_sub_market_slots()
            return bool(slot["stop_order_id"])
        except Exception as exc:
            logger.warning("Sub-market SL arm failed for slot %s: %s", slot_no, exc)
            return False

    def _adopt_legacy_sub_ladder_state(self, slot: dict) -> bool:
        """Backfill ladder metadata for an already-open legacy SUB position.

        Older saves predate ladder metadata. Treat the open position as one
        filled entry chunk so the ledger shows ``1/1`` plus the configured
        entry-relative band, and so later vote growth ratchets into pending
        chunks instead of jumping straight to a full market resize.
        """
        if not isinstance(slot, dict) or slot.get("status") != "open":
            return False
        try:
            size = float(slot.get("size", 0.0) or 0.0)
            entry_price = float(slot.get("entry_price", 0.0) or 0.0)
        except (TypeError, ValueError):
            return False
        if size <= 0 or entry_price <= 0:
            return False
        changed = False
        rungs = slot.get("ladder_rungs")
        if not isinstance(rungs, list):
            rungs = []
            slot["ladder_rungs"] = rungs
            changed = True
        if not rungs:
            contract_size = float(slot.get("contract_size", 1.0) or 1.0)
            opened_at = float(slot.get("opened_at", 0.0) or 0.0)
            rungs.append({
                "idx": 0,
                "price": round(entry_price, 10),
                "size": round(size, 10),
                "notional": round(size * entry_price * contract_size, 4),
                "margin": round(float(slot.get("entry_margin", 0.0) or 0.0), 4),
                "order_id": str(slot.get("order_id") or ""),
                "mode": "market",
                "filled": True,
                "filled_at": opened_at,
                "filled_price": round(entry_price, 10),
                "filled_size": round(size, 10),
                "placed_at": opened_at,
                "last_attempt_at": 0.0,
                "contract_size": contract_size,
            })
            changed = True
        filled_count = sum(
            1 for rung in rungs
            if isinstance(rung, dict) and rung.get("filled"))
        total = int(float(slot.get("ladder_total_chunks", 0) or 0))
        if total <= 0:
            total = max(1, len(rungs))
            slot["ladder_total_chunks"] = total
            changed = True
        index = int(float(slot.get("ladder_chunk_index", 0) or 0))
        if index <= 0:
            slot["ladder_chunk_index"] = min(total, max(1, filled_count))
            changed = True
        if int(float(slot.get("ladder_max_chunks", 0) or 0)) <= 0:
            slot["ladder_max_chunks"] = total
            changed = True
        lower = float(slot.get("ladder_lower_band", 0.0) or 0.0)
        upper = float(slot.get("ladder_upper_band", 0.0) or 0.0)
        if lower <= 0 or upper <= 0:
            settings = self._sub_ladder_settings(self._sub_market_config())
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).strip().lower()
            if side not in ("long", "short"):
                side = SUB_MARKET_SIDE
            lower, upper = ENGINE.entry_ladder_band_prices(
                entry_price, side,
                settings["lower_band_pct"],
                settings["upper_band_pct"])
            slot["ladder_lower_band"] = float(lower)
            slot["ladder_upper_band"] = float(upper)
            changed = True
        if float(slot.get("ladder_anchor_price", 0.0) or 0.0) <= 0:
            slot["ladder_anchor_price"] = float(entry_price)
            changed = True
        return changed

    @staticmethod
    def _sub_ladder_settings(cfg: dict | None = None,
                             atr_pct: float | None = None) -> dict:
        """Resolve SUB ladder settings, sharing MAIN controls by default.

        Band width and min step scale with volatility (atr_pct) when provided:
        wider bands/steps in fast markets (auto-adjust range, fewer chunks per
        percent), tighter in calm markets. Chunk count auto-adjusts as
        band_width / min_step.
        """
        cfg = cfg or {}

        def pick(keys: tuple[str, ...], fallback: float) -> float:
            for key in keys:
                if key not in cfg or cfg.get(key) in (None, ""):
                    continue
                try:
                    value = float(cfg.get(key))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(value):
                    return value
            return float(fallback)

        preferred = pick(("sub_ladder_entry_count", "ladder_entry_count"),
                         getattr(ENGINE, "LADDER_ENTRY_COUNT", 30))
        lower = pick(("sub_ladder_lower_band_pct", "ladder_lower_band_pct"),
                     getattr(ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 1.0))
        upper = pick(("sub_ladder_upper_band_pct", "ladder_upper_band_pct"),
                     getattr(ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 4.0))
        min_step = pick(("sub_ladder_min_step_pct", "ladder_min_step_pct"),
                        getattr(ENGINE, "LADDER_ENTRY_MIN_STEP_PCT", 0.05))
        # Volatility-scaled band/step: widen spacing when ATR% exceeds the
        # reference vol so rungs aren't stacked on top of each other in a
        # fast move; tighten back in calm markets.
        vol_scale = 1.0
        if atr_pct and atr_pct > 0:
            ref_vol = float(
                cfg.get("risk_vol_ref_pct", 2.0) or 2.0)
            if ref_vol > 0:
                vol_scale = max(0.5, min(2.0, atr_pct / ref_vol))
        lower = lower * vol_scale
        upper = upper * vol_scale
        min_step = min_step * vol_scale
        return {
            "preferred_count": max(1, min(100, int(preferred))),
            "lower_band_pct": max(0.0, min(50.0, lower)),
            "upper_band_pct": max(0.0, min(50.0, upper)),
            "min_step_pct": max(0.0, min(10.0, min_step)),
        }

    def _sub_market_constraints(self, market: str,
                                reference_price: float) -> dict:
        """Read the SUB pair's lot, tick and minimum-notional constraints."""
        min_qty = 0.0
        amount_step = 0.0
        price_tick = 0.0
        contract_size = 1.0
        min_notional = max(
            0.0, float(getattr(ENGINE, "MIN_ENTRY_NOTIONAL", 0.0) or 0.0))
        try:
            exchange = getattr(self, "exchange", None)
            spec = {}
            if exchange is not None:
                market_fn = getattr(exchange, "market", None)
                if callable(market_fn):
                    spec = market_fn(market) or {}
                else:
                    spec = (getattr(exchange, "markets", {}) or {}).get(market) or {}
            spec = spec if isinstance(spec, dict) else {}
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
            amount_step = self._precision_to_step(
                precision.get("amount"), 0.0)
            price_tick = self._precision_to_step(
                precision.get("price"), 0.0)
            cost_min = float(cost_limits.get("min") or 0.0)
            if math.isfinite(cost_min) and cost_min > 0:
                min_notional = max(min_notional, cost_min)
        except Exception:
            pass
        qty_step = max(min_qty, amount_step)
        if qty_step <= 0 or not math.isfinite(qty_step):
            qty_step = 1e-8
        unit_notional = max(
            float(reference_price or 0.0) * contract_size * qty_step, 1e-9)
        min_rung_lots = 1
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

    _sub_atr_cache: dict[str, dict] = {}

    async def _sub_atr_pct_for_tf(self, market: str, tf: str, price: float) -> float:
        """Compute ATR14 as a % of price for a given timeframe.

        Used for ATR-based SL/TP (auto-adjust to volatility instead of a
        hardcoded %). Cached per market|tf for one scan cycle so repeated
        entries don't refetch the same candles.
        """
        if price <= 0:
            return 0.0
        now = time.time()
        key = f"{market}|{tf}"
        cache = getattr(self, "_sub_atr_cache", {})
        entry = cache.get(key)
        if entry and now - float(entry.get("ts", 0.0)) < 300.0:
            return float(entry.get("atr_pct", 0.0))
        exchange = getattr(self, "exchange", None)
        atr_pct = 0.0
        if exchange is not None and hasattr(exchange, "fetch_ohlcv"):
            try:
                rows = await exchange.fetch_ohlcv(market, tf, None, 100)
                if rows and len(rows) >= 15:
                    highs = [float(r[2]) for r in rows]
                    lows = [float(r[3]) for r in rows]
                    closes = [float(r[4]) for r in rows]
                    trs = []
                    for i in range(1, len(rows)):
                        tr = max(
                            highs[i] - lows[i],
                            abs(highs[i] - closes[i - 1]),
                            abs(lows[i] - closes[i - 1]),
                        )
                        trs.append(tr)
                    if trs:
                        atr = sum(trs[-14:]) / min(14, len(trs))
                        atr_pct = (atr / price * 100.0) if price > 0 else 0.0
            except Exception:
                atr_pct = 0.0
        if not hasattr(self, "_sub_atr_cache"):
            self._sub_atr_cache = {}
        self._sub_atr_cache[key] = {"atr_pct": atr_pct, "ts": now}
        return atr_pct

    def _sub_adaptive_risk_pct(self, cfg: dict, atr_pct: float) -> float:
        """Effective entry risk % of equity.

        Base risk_pct is lowered by default (0.5%) and, in adaptive mode,
        scaled down in volatile markets (current ATR% above the reference
        vol) so a wide stop never forces an oversized position. Calm
        markets keep full base size; volatile markets shrink it.
        """
        base = float(cfg.get("risk_pct", 0.5) or 0.5)
        if str(cfg.get("risk_mode", "adaptive")).strip().lower() != "adaptive":
            return max(0.05, base)
        ref_vol = float(cfg.get("risk_vol_ref_pct", 2.0) or 2.0)
        cur = float(atr_pct or 0.0)
        if cur > 0 and ref_vol > 0:
            scale = min(1.0, ref_vol / cur)
        else:
            scale = 1.0
        return max(0.05, base * scale)

    def _build_sub_ladder_plan(self, market: str, side: str, anchor: float,
                               total_qty: float, allocated_margin: float,
                               cfg: dict,
                               atr_pct: float | None = None) -> dict:
        """Split a SUB target size into unique-price market-order rungs."""
        settings = self._sub_ladder_settings(cfg, atr_pct=atr_pct)
        constraints = self._sub_market_constraints(market, anchor)
        min_qty = float(constraints["min_qty"])
        qty_step = float(constraints["qty_step"])
        price_tick = float(constraints["price_tick"])
        contract_size = float(constraints["contract_size"])
        min_rung_lots = int(constraints["min_rung_lots"])
        total_qty = float(total_qty or 0.0)
        anchor = float(anchor or 0.0)
        if anchor <= 0 or total_qty <= 0:
            return {"ok": False, "message": "SUB ladder target is invalid."}
        if min_qty > 0 and total_qty + 1e-9 < min_qty:
            return {
                "ok": False,
                "message": (
                    "Minimum exchange order exceeds the leverage-sized SUB "
                    f"target (${total_qty * anchor * contract_size:.2f})."),
            }
        total_lots = int(math.floor(total_qty / qty_step + 1e-9))
        if total_lots < min_rung_lots:
            return {
                "ok": False,
                "message": (
                    "Minimum exchange order exceeds the leverage-sized SUB "
                    f"target (${total_qty * anchor * contract_size:.2f})."),
            }

        side = "long" if str(side).lower() == "long" else "short"
        lower_pct = settings["lower_band_pct"]
        upper_pct = settings["upper_band_pct"]
        if side == "long":
            lower_pct, upper_pct = upper_pct, lower_pct
        preferred = int(settings["preferred_count"])
        min_step_pct = float(settings["min_step_pct"])
        min_step_price = max(
            anchor * min_step_pct / 100.0, price_tick, 1e-9)
        _, lower_price, upper_price = self._ladder_rung_prices(
            anchor, side, preferred, lower_pct, upper_pct, 0.0, 0.0,
            min_step_pct, price_tick=price_tick)
        band_width = max(0.0, float(upper_price) - float(lower_price))
        max_by_price = (
            max(1, int(math.floor(band_width / min_step_price + 1e-9)) + 1)
            if band_width > 0 else 1
        )
        max_by_budget = max(1, total_lots // max(1, min_rung_lots))
        active_count = max(
            0, min(preferred, max_by_budget, max_by_price))
        if active_count <= 0:
            return {
                "ok": False,
                "message": "No acceptable SUB ladder chunk count for this pair.",
            }

        def lot_slices(count: int) -> list[int]:
            base_lots, extra = divmod(total_lots, max(1, count))
            return [base_lots + (1 if idx < extra else 0)
                    for idx in range(count)]

        rung_prices, lower_price, upper_price = self._ladder_rung_prices(
            anchor, side, active_count, lower_pct, upper_pct, 0.0, 0.0,
            min_step_pct, price_tick=price_tick)
        if len(rung_prices) < active_count:
            active_count = len(rung_prices)
        if active_count <= 0:
            return {
                "ok": False,
                "message": "SUB ladder band has no unique price levels.",
            }
        slices = lot_slices(active_count)
        base_leverage = max(
            float(getattr(self, "base_leverage", SUB_MARKET_MAX_LEVERAGE)
                  or SUB_MARKET_MAX_LEVERAGE), 1.0)
        rungs: list[dict] = []
        for idx, (rung_price, rung_lots) in enumerate(
                zip(rung_prices, slices)):
            rung_qty = round(rung_lots * qty_step, 10)
            rung_notional = round(
                rung_qty * rung_price * contract_size, 4)
            rungs.append({
                "idx": idx,
                "price": round(float(rung_price), 10),
                "size": rung_qty,
                "notional": rung_notional,
                "margin": round(rung_notional / base_leverage, 4),
                "order_id": None,
                "mode": "market",
                "filled": False,
                "filled_at": 0.0,
                "filled_price": 0.0,
                "filled_size": 0.0,
                "placed_at": time.time(),
                "last_attempt_at": 0.0,
                "contract_size": contract_size,
            })
        if not rungs:
            return {
                "ok": False,
                "message": "No SUB ladder rungs were created.",
            }
        target_notional = round(
            sum(float(r.get("notional", 0.0) or 0.0) for r in rungs), 4)
        effective_leverage = (
            target_notional / allocated_margin
            if allocated_margin > 0 else float(max(allocated_margin, 0.0)))
        return {
            "ok": True,
            "rungs": rungs,
            "requested_count": preferred,
            "effective_count": len(rungs),
            "max_chunks": len(rungs),
            "lower": float(lower_price),
            "upper": float(upper_price),
            "anchor": float(anchor),
            "target_notional": target_notional,
            "effective_leverage": float(effective_leverage),
            "qty_step": qty_step,
            "price_tick": price_tick,
            "contract_size": contract_size,
            "min_qty": min_qty,
        }

    def _apply_sub_ladder_aggregate(self, slot: dict) -> None:
        """Aggregate filled rungs and move the conditional stop with the VWAP."""
        rungs = slot.get("ladder_rungs") or []
        if not isinstance(rungs, list):
            return
        filled = [r for r in rungs if isinstance(r, dict) and r.get("filled")]
        if not filled:
            return
        contract_size = float(slot.get("contract_size", 1.0) or 1.0)
        total_size = sum(
            float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            for r in filled)
        if total_size <= 0:
            return
        weighted_entry = sum(
            float(r.get("filled_price", 0.0) or r.get("price", 0.0) or 0.0)
            * float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            for r in filled) / total_size
        filled_notional = sum(
            float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            * float(r.get("filled_price", 0.0) or r.get("price", 0.0) or 0.0)
            * float(r.get("contract_size", contract_size) or contract_size)
            for r in filled)
        allocated_margin = max(
            0.0, float(slot.get("entry_margin", 0.0) or 0.0))
        actual_leverage = (
            filled_notional / allocated_margin
            if allocated_margin > 0 else 1.0)
        cap = max(
            1.0, float(slot.get("entry_cap", 0.0)
                       or slot.get("governor_leverage", 0.0) or 1.0))
        effective_leverage = max(0.0, min(cap, actual_leverage))
        slot["entry_price"] = round(weighted_entry, 10)
        slot["size"] = round(total_size, 10)
        slot["notional"] = round(filled_notional, 4)
        slot["entry_lev"] = round(effective_leverage, 4)
        slot["leverage"] = round(effective_leverage, 4)
        slot["scale_stage"] = 2
        total_chunks = max(
            len(rungs), int(slot.get("ladder_total_chunks", 0) or 0))
        filled_count = len(filled)
        slot["ladder_total_chunks"] = total_chunks
        slot["ladder_chunk_index"] = (
            min(total_chunks, filled_count + 1)
            if filled_count < total_chunks else total_chunks)
        slot["vote_leverage_peak"] = round(max(
            float(slot.get("vote_leverage_peak", 0.0) or 0.0),
            effective_leverage), 4)

        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        is_long = side == "long"
        sl_pct = max(0.0, float(slot.get("sl_pct", 0.0) or 0.0))
        tp_pct = max(0.0, float(slot.get("tp_pct", 0.0) or 0.0))
        tp2_pct = max(0.0, float(slot.get("tp2_pct", 0.0) or 0.0))
        if sl_pct > 0:
            slot["sl_price"] = round(
                weighted_entry * (1.0 - sl_pct / 100.0 if is_long
                                  else 1.0 + sl_pct / 100.0), 10)
        if tp_pct > 0:
            slot["tp_price"] = round(
                weighted_entry * (1.0 + tp_pct / 100.0 if is_long
                                  else 1.0 - tp_pct / 100.0), 10)
        if tp2_pct > 0:
            slot["tp2_price"] = round(
                weighted_entry * (1.0 + tp2_pct / 100.0 if is_long
                                  else 1.0 - tp2_pct / 100.0), 10)
        slot["be_price"] = round(weighted_entry, 10)
        slot["risk_per_unit"] = round(
            abs(float(slot.get("sl_price", 0.0) or 0.0) - weighted_entry), 10)

    def _resize_sub_ladder_for_vote(self, slot_no: int, slot: dict,
                                    target_qty: float, price: float,
                                    current_leverage: float, cfg: dict,
                                    now: float) -> bool:
        """Grow pending SUB chunks when the directional vote raises leverage."""
        rungs = slot.get("ladder_rungs") or []
        if not isinstance(rungs, list) or not rungs:
            return False
        market = str(slot.get("market", "") or "")
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        is_long = side == "long"
        anchor = float(slot.get("ladder_anchor_price", 0.0) or 0.0)
        anchor = anchor or float(slot.get("entry_price", 0.0) or 0.0) or float(price)
        allocated_margin = float(slot.get("entry_margin", 0.0) or 0.0)
        if not market or anchor <= 0 or allocated_margin <= 0 or price <= 0:
            return False
        settings = self._sub_ladder_settings(cfg)
        constraints = self._sub_market_constraints(market, anchor)
        qty_step = float(constraints["qty_step"])
        price_tick = float(constraints["price_tick"])
        contract_size = float(constraints["contract_size"])
        min_rung_lots = int(constraints["min_rung_lots"])
        preferred = int(settings["preferred_count"])
        min_step_pct = float(settings["min_step_pct"])
        lower = float(slot.get("ladder_lower_band", 0.0) or 0.0)
        upper = float(slot.get("ladder_upper_band", 0.0) or 0.0)
        if lower <= 0 or upper <= 0:
            lower_pct = settings["lower_band_pct"]
            upper_pct = settings["upper_band_pct"]
            if is_long:
                lower_pct, upper_pct = upper_pct, lower_pct
            _, lower, upper = self._ladder_rung_prices(
                anchor, side, preferred, lower_pct, upper_pct, 0.0, 0.0,
                min_step_pct, price_tick=price_tick)

        raw_rungs = [dict(r) for r in rungs if isinstance(r, dict)]
        filled_rungs = [r for r in raw_rungs if r.get("filled", False)]
        pending_rungs = [r for r in raw_rungs if not r.get("filled", False)]
        filled_qty = sum(
            float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            for r in filled_rungs)
        filled_notional = sum(
            float(r.get("filled_size", 0.0) or r.get("size", 0.0) or 0.0)
            * float(r.get("filled_price", 0.0) or r.get("price", 0.0) or 0.0)
            * contract_size for r in filled_rungs)
        old_pending_qty = sum(
            float(r.get("size", 0.0) or 0.0) for r in pending_rungs)
        old_count = len(raw_rungs)
        old_planned_qty = filled_qty + old_pending_qty

        grid, lower, upper = self._ladder_rung_prices(
            anchor, side, preferred, 0.0, 0.0, lower, upper,
            min_step_pct, price_tick=price_tick)
        band_width = abs(float(upper) - float(lower))
        min_step_price = max(
            anchor * min_step_pct / 100.0, price_tick, 1e-9)
        full_max_by_price = max(
            1, int(math.floor(band_width / min_step_price + 1e-9)) + 1)
        unit_notional = max(
            anchor * contract_size * qty_step, 1e-9)
        target_lots = max(
            0, int(math.floor(float(target_qty) / qty_step + 1e-9)))
        filled_lots = max(
            0, int(math.floor(filled_qty / qty_step + 1e-9)))
        budget_notional = allocated_margin * max(
            1.0, float(current_leverage))
        remaining_budget_lots = max(0, int(math.floor(
            max(0.0, budget_notional - filled_notional)
            / unit_notional + 1e-9)))
        pending_target_lots = max(0, target_lots - filled_lots)
        pending_lots = min(pending_target_lots, remaining_budget_lots)
        max_by_budget_total = (
            len(filled_rungs) + pending_lots // max(1, min_rung_lots))
        old_max_chunks = int(slot.get("ladder_max_chunks", 0) or 0)
        new_max_chunks = max(
            old_max_chunks, len(filled_rungs),
            min(preferred, max_by_budget_total, full_max_by_price))
        max_changed = old_max_chunks != new_max_chunks
        slot["ladder_max_chunks"] = new_max_chunks
        if new_max_chunks <= 0:
            return max_changed

        min_gap = max(
            float(price) * min_step_pct / 100.0, price_tick, 1e-9)
        taken = [float(r.get("price", 0.0) or 0.0) for r in raw_rungs]
        eligible = []
        for grid_price in grid:
            if any(abs(grid_price - seen) < 1e-9 for seen in taken):
                continue
            if is_long:
                if grid_price > float(price) - min_gap + 1e-9:
                    continue
            elif grid_price < float(price) + min_gap - 1e-9:
                continue
            eligible.append(float(grid_price))
        eligible.sort(reverse=is_long)
        max_pending_count = max(0, new_max_chunks - len(filled_rungs))
        max_pending_by_budget = pending_lots // max(1, min_rung_lots)
        desired_pending_count = min(
            max_pending_count, max_pending_by_budget,
            len(pending_rungs) + len(eligible))
        if (desired_pending_count < len(pending_rungs)
                or desired_pending_count <= 0):
            return max_changed
        add_count = desired_pending_count - len(pending_rungs)
        new_prices = eligible[:add_count]
        if len(new_prices) < add_count:
            return max_changed

        pending_all = list(pending_rungs)
        for new_price in new_prices:
            pending_all.append({
                "idx": 0,
                "price": round(float(new_price), 10),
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
                "last_attempt_at": 0.0,
                "contract_size": contract_size,
            })
        pending_all.sort(
            key=lambda r: float(r.get("price", 0.0) or 0.0), reverse=is_long)
        base_lots, extra_lots = divmod(pending_lots, len(pending_all))
        if base_lots < min_rung_lots:
            return max_changed
        for idx, rung in enumerate(pending_all):
            lots = base_lots + (1 if idx < extra_lots else 0)
            rung_qty = round(lots * qty_step, 10)
            rung_price = float(rung.get("price", 0.0) or 0.0)
            rung_notional = round(
                rung_qty * rung_price * contract_size, 4)
            rung["size"] = rung_qty
            rung["notional"] = rung_notional
            rung["margin"] = round(rung_notional / max(
                SUB_MARKET_MAX_LEVERAGE, 1.0), 4)
            rung["contract_size"] = contract_size

        all_rungs = filled_rungs + pending_all
        all_rungs.sort(
            key=lambda r: float(r.get("price", 0.0) or 0.0), reverse=is_long)
        for idx, rung in enumerate(all_rungs):
            rung["idx"] = idx
        slot["ladder_rungs"] = all_rungs
        slot["ladder_lower_band"] = float(lower)
        slot["ladder_upper_band"] = float(upper)
        slot["ladder_anchor_price"] = float(anchor)
        slot["ladder_total_chunks"] = len(all_rungs)
        slot["ladder_max_chunks"] = max(new_max_chunks, len(all_rungs))
        slot["ladder_chunk_index"] = (
            min(len(all_rungs), len(filled_rungs) + 1)
            if pending_all else len(all_rungs))
        slot["last_vote_resize_at"] = now
        planned_leverage = (
            float(target_qty) * anchor / allocated_margin)
        slot["vote_leverage_peak"] = round(max(
            float(slot.get("vote_leverage_peak", 0.0) or 0.0),
            min(float(current_leverage), planned_leverage)), 4)
        planned_qty = filled_qty + pending_lots * qty_step
        dash_logger.info(
            "[SUB VOTE RESIZE] %s %s ladder lev %.2fx: %d -> %d chunks, "
            "planned %.8g -> %.8g",
            self._sub_slot_name(slot_no), market,
            float(current_leverage), old_count, len(all_rungs),
            old_planned_qty, float(planned_qty))
        return True

    def _sub_has_pending_ladders(self) -> bool:
        for slot in (self.sub_market_slots or {}).values():
            if slot.get("status") != "open":
                continue
            rungs = slot.get("ladder_rungs") or []
            if any(isinstance(r, dict) and not r.get("filled")
                   for r in rungs):
                return True
        return False

    async def _sub_ladder_mark_price(self, market: str,
                                     ranked: dict[str, dict] | None) -> float:
        raw = (ranked or {}).get(market) if isinstance(ranked, dict) else {}
        try:
            price = float((raw or {}).get("price", 0.0) or 0.0)
        except (TypeError, ValueError):
            price = 0.0
        if price > 0:
            return price
        exchange = getattr(self, "exchange", None)
        if exchange is not None and not self.dry_run:
            try:
                ticker = await exchange.fetch_ticker(market)
                ticker = ticker if isinstance(ticker, dict) else {}
                info = ticker.get("info") or {}
                for value in (
                        ticker.get("last"), ticker.get("close"),
                        ticker.get("markPrice"), info.get("last"),
                        info.get("markPrice")):
                    try:
                        price = float(value or 0.0)
                    except (TypeError, ValueError):
                        price = 0.0
                    if price > 0:
                        return price
                bid = float(ticker.get("bid") or 0.0)
                ask = float(ticker.get("ask") or 0.0)
                if bid > 0 and ask > 0:
                    return (bid + ask) / 2.0
            except Exception as exc:
                logger.debug("SUB ladder ticker failed for %s: %s", market, exc)
        return 0.0

    async def _monitor_sub_market_ladders(
            self, cfg: dict, ranked: dict[str, dict] | None = None) -> int:
        """Market-order the next SUB ladder rung when live price reaches it."""
        filled_count = 0
        now = time.time()
        for slot_no in list(self.sub_market_slots.keys()):
            slot = self.sub_market_slots.get(slot_no) or {}
            if slot.get("status") != "open":
                continue
            rungs = slot.get("ladder_rungs") or []
            if not isinstance(rungs, list) or not rungs:
                continue
            pending = [r for r in rungs
                       if isinstance(r, dict) and not r.get("filled")]
            if not pending:
                continue
            rung = pending[0]
            if now - float(rung.get("last_attempt_at", 0.0) or 0.0) < 3.0:
                continue
            if (not self.dry_run and not slot.get("paper")
                    and float(slot.get("size", 0.0) or 0.0) > 0
                    and not slot.get("stop_order_id")):
                # Never grow an unprotected live sleeve. The manager loop
                # re-arms a missing conditional stop before the next chunk.
                continue
            market = str(slot.get("market", "") or "")
            if not market:
                continue
            tick_price = await self._sub_ladder_mark_price(market, ranked)
            if tick_price <= 0:
                continue
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).strip().lower()
            rung_price = float(rung.get("price", 0.0) or 0.0)
            anchor = float(slot.get("ladder_anchor_price", 0.0) or 0.0) or float(
                slot.get("entry_price", 0.0) or 0.0)
            # Anchor guard: a rung only fires once live price has moved from
            # the anchor entry to the rung. This stops below-anchor short /
            # above-anchor long rungs from filling at the entry price (the
            # repeated same-price fill bug).
            if anchor > 0:
                if rung_price < anchor:
                    hit = tick_price <= rung_price
                elif rung_price > anchor:
                    hit = tick_price >= rung_price
                else:
                    hit = False
            else:
                hit = (
                    (side == "short" and tick_price >= rung_price)
                    or (side == "long" and tick_price <= rung_price)
                )
            if not hit:
                continue
            if await self._execute_sub_ladder_rung(
                    slot_no, rung, tick_price, cfg):
                filled_count += 1
        return filled_count

    async def _execute_sub_ladder_rung(
            self, slot_no: int, rung: dict, tick_price: float,
            cfg: dict | None = None) -> bool:
        """Place one SUB ladder chunk as a market order and refresh protection."""
        slot = self.sub_market_slots.get(slot_no) or {}
        if (slot.get("status") != "open" or rung.get("filled")
                or float(rung.get("size", 0.0) or 0.0) <= 0):
            return False
        market = str(slot.get("market", "") or "")
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        order_side = "buy" if side == "long" else "sell"
        rung_qty = float(rung.get("size", 0.0) or 0.0)
        rung["last_attempt_at"] = time.time()
        fill_price = float(tick_price)
        filled_qty = rung_qty
        order_id = ""
        try:
            if not self.dry_run:
                from live.copier_trading import prepare_copier_account
                await prepare_copier_account(
                    self.exchange, market, SUB_MARKET_MAX_LEVERAGE,
                    require_flat=False)
                self.trade_setup_ready = True
                self.trade_setup_market = market
                self.trade_setup_leverage = int(SUB_MARKET_MAX_LEVERAGE)
                order = await self.exchange.create_order(
                    market, "market", order_side, rung_qty, None,
                    {"reduceOnly": False,
                     "_copier_trade_id": f"sub:{slot_no}:ladder"})
                if ENGINE.order_rejected(order):
                    raise RuntimeError("exchange rejected SUB ladder order")
                order_id = str((order or {}).get("id") or "")
                if not order_id:
                    raise RuntimeError("exchange returned no order id")
                got = (order or {}).get("filled")
                if got is not None:
                    got_qty = float(got)
                    if math.isfinite(got_qty) and got_qty > 0:
                        filled_qty = got_qty
                average = ((order or {}).get("average")
                           or (order or {}).get("price")
                           or (order or {}).get("fill_price"))
                if average:
                    fill_price = float(average)
                elif callable(getattr(self.exchange, "fetch_order", None)):
                    fetched = await self.exchange.fetch_order(order_id, market)
                    average = ((fetched or {}).get("average")
                               or (fetched or {}).get("price")
                               or (fetched or {}).get("fill_price"))
                    if average:
                        fill_price = float(average)
            else:
                order_id = f"sub-paper-ladder-{slot_no}-{int(time.time()*1000)}"
        except Exception as exc:
            dash_logger.info(
                "[SUB LADDER] %s rung order failed: %s", market, exc)
            return False

        rung["filled"] = True
        rung["filled_at"] = time.time()
        rung["filled_price"] = float(fill_price)
        rung["filled_size"] = float(filled_qty)
        rung["order_id"] = order_id
        if not slot.get("order_id"):
            slot["order_id"] = order_id
        self._apply_sub_ladder_aggregate(slot)
        self._save_sub_market_slots()
        if not self.dry_run and not slot.get("paper"):
            if self._record_sub_live_trade(slot):
                self.save_statistics()
        all_filled = all(r.get("filled") for r in (slot.get("ladder_rungs") or []))
        dash_logger.info(
            "[SUB LADDER] %s rung %d filled @%.8g size %.8g -> entry %.8g "
            "size %.8g (%s)",
            self._sub_slot_name(slot_no), int(rung.get("idx", 0)) + 1,
            fill_price, filled_qty, float(slot.get("entry_price", 0.0) or 0.0),
            float(slot.get("size", 0.0) or 0.0),
            "ALL FILLED" if all_filled else
            f"{slot.get('ladder_chunk_index', 0)}/{slot.get('ladder_total_chunks', 0)}")
        if self.dry_run:
            return True
        if not await self._arm_sub_market_stop(slot_no):
            logger.error(
                "[SUB LADDER] %s stop re-arm failed after chunk; flattening",
                market)
            await self._close_sub_market_slot(
                slot_no, "LADDER_STOP_FAILED", fill_price)
            return False
        return True

    async def _arm_sub_market_tp(self, slot_no: int, cfg: dict) -> bool:
        slot = self.sub_market_slots.get(slot_no) or {}
        if (slot.get("status") != "open" or slot.get("paper")
                or not bool((cfg or {}).get("sub_market_exchange_tp", True))):
            return False
        market = str(slot.get("market", "") or "")
        size = float(slot.get("size", 0.0) or 0.0)
        tp_price = float(slot.get("tp_price", 0.0) or 0.0)
        side = str(slot.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        if not market or size <= 0 or tp_price <= 0:
            return False
        old_tp = slot.get("tp_order_id")
        if old_tp:
            try:
                await self.exchange.cancel_order(str(old_tp), market)
            except Exception as exc:
                logger.warning(
                    "Sub-market TP replace held for slot %s: %s", slot_no, exc)
                return False
            slot["tp_order_id"] = None
            self._save_sub_market_slots()
            return False
    async def _sub_market_spread_ok(self, market: str,
                                    cfg: dict) -> tuple[bool, float, str]:
        """Return (ok, spread_pct, reason) for a live SUB entry.

        Illiquid alts can show a wide or inverted book for seconds; a market
        order then pays that spread. Fail closed by default so a missing book
        never becomes a blind entry.
        """
        if not bool(cfg.get("sub_market_spread_guard", True)):
            return True, 0.0, "guard off"
        try:
            book = await self.exchange.fetch_order_book(market, limit=5)
            bids = (book or {}).get("bids") or []
            asks = (book or {}).get("asks") or []
            if not bids or not asks:
                raise ValueError("empty order book")
            bid = float(bids[0][0])
            ask = float(asks[0][0])
            if bid <= 0 or ask <= 0 or ask < bid:
                raise ValueError(f"invalid book bid={bid} ask={ask}")
            mid = (bid + ask) / 2.0
            spread_pct = (ask - bid) / mid * 100.0
            limit = float(cfg.get("sub_market_max_spread_pct", 0.5) or 0.5)
            return spread_pct <= limit, spread_pct, (
                f"spread {spread_pct:.3f}% vs max {limit:.3f}%")
        except Exception as exc:
            fail_open = bool(cfg.get("sub_market_spread_fail_open", False))
            return fail_open, 0.0, f"spread check failed: {exc}"

    async def _open_sub_market_slot(self, market: str, info: dict,
                                    cfg: dict) -> dict:
        # Daily profit guard: target reached (or rest active) blocks NEW sub
        # entries for the rest of the UTC day. Open sleeves keep running.
        try:
            self._daily_pnl_rest_reset_if_new_day()
            daily_target_hit = False
            if bool(getattr(self, "daily_pnl_stop_enabled", True)):
                target_usd = self._daily_pnl_target_usd()
                daily_target_hit = (
                    target_usd > 0
                    and float(getattr(self, "daily_realized_pnl", 0.0) or 0.0)
                    >= target_usd)
                if daily_target_hit:
                    self.daily_pnl_rest = True
            if getattr(self, "daily_pnl_rest", False) or daily_target_hit:
                return {"status": "error",
                        "message": "Daily PnL target reached; new SUB entries "
                                   "paused for today."}
        except Exception:
            pass
        slot_no = self.sub_market_slot_available(market)
        if slot_no is None:
            return {"status": "error", "message": "No sub-market slot available."}
        price = float(info.get("price", 0.0) or 0.0)
        if price <= 0:
            return {"status": "error", "message": "No valid market price."}
        side = str(info.get("side", SUB_MARKET_SIDE)
                   or SUB_MARKET_SIDE).strip().lower()
        if not self._sub_side_allowed(cfg, side):
            mode_label = {"short": "SHORT-only", "long": "LONG-only",
                          "both": "BOTH"}.get(
                              self._sub_direction_mode(cfg), "SHORT-only")
            return {"status": "error",
                    "message": (
                        f"Sub-market direction is {mode_label}; "
                        f"{side or 'unknown'} entries are blocked.")}
        is_long = side == "long"
        info = self._sub_side_info(
            info, side, float(cfg.get("min_score", 45.0) or 45.0))
        raw_phase = self._normalized_phase(info.get("phase") or "NEUTRAL")
        scope = f"SUB_LONG:{market}" if is_long else f"SUB:{market}"
        traffic = self._phase_sequence_for_side(
            scope, raw_phase, side, advance=True,
            kdj=self._traffic_kdj_from_info(info),
            atr_spike=self._traffic_atr_spike_from_info(info))
        permitted = bool(traffic.get("permission_allowed")
                         or traffic.get("entry_allowed", False))
        if not permitted:
            # In "both" direction mode, allow a fresh probe on the phase
            # that favors the chosen side (BULL/WEAK BULL for LONG,
            # BEAR/WEAK BEAR for SHORT) when KDJ is not exhausted on that
            # side. This lets trend-aligned sub-market setups enter without
            # waiting for the bear-oriented sequence to complete.
            mode = self._sub_direction_mode(cfg)
            if mode == "both":
                exhausted = bool(traffic.get("kdj_exhaustion")
                                 or traffic.get("exhaustion"))
                favorable = (
                    (is_long and raw_phase in ("BULL", "WEAK BULL"))
                    or ((not is_long)
                        and raw_phase in ("BEAR", "WEAK BEAR"))
                )
                if favorable and not exhausted:
                    permitted = True
                    traffic["permission_allowed"] = True
                    traffic["entry_allowed"] = True
                    traffic["light"] = "ORANGE"
                    traffic["reason"] = (
                        f"ORANGE: {raw_phase} favorable for {side}; "
                        "fresh probe allowed (both mode).")
        if not permitted:
            return {
                "status": "error",
                "message": (
                    "Traffic light blocked SUB entry: "
                    f"phase={raw_phase} light={traffic.get('light')} "
                    f"({traffic.get('reason')})."),
            }
        # RSI is advisory context; traffic permission + timing/funnel own entry.
        info.update(self._traffic_info_fields(traffic))
        info.update({
            "phase": raw_phase,
            "bias": self._phase_bias(raw_phase),
        })
        if not self.dry_run:
            spread_ok, spread_pct, spread_reason = await self._sub_market_spread_ok(
                market, cfg)
            if not spread_ok:
                dash_logger.info(
                    "[SUB SPREAD] %s entry blocked: %s", market, spread_reason)
                return {"status": "error",
                        "message": f"Spread guard: {spread_reason}"}
            info["entry_spread_pct"] = round(spread_pct, 4)
        base_sl_pct = float(cfg["sl_pct"])
        base_tp_pct = float(cfg["tp_pct"])
        atr_pct = float(info.get("atr_pct", 0.0) or 0.0)
        # SL/TP mode: "fixed_pct" uses the configured sl_pct/tp_pct; "atr_based"
        # sizes the stop from ATR on the chosen timeframe so stops widen in
        # volatile markets and tighten in calm ones (auto-adjust, not hardcoded).
        # TP1 always equals SL distance (1R); TP2 runner is configured separately.
        sl_mode = str(cfg.get("sl_mode", "fixed_pct")).strip().lower()
        sl_atr_tf = str(cfg.get("sl_atr_tf", "4h") or "4h")
        sl_atr_mult = float(cfg.get("sl_atr_mult", 1.5) or 1.5)
        sl_atr_floor_pct = float(cfg.get("sl_atr_floor_pct", 1.0) or 1.0)
        sl_atr_cap_pct = float(cfg.get("sl_atr_cap_pct", 6.0) or 6.0)
        _max_sl = float(cfg.get("max_sl_pct", 6.0) or 6.0)
        if sl_mode == "atr_based":
            atr_pct = await self._sub_atr_pct_for_tf(market, sl_atr_tf, price)
            sl_pct = atr_pct * sl_atr_mult
            sl_pct = max(sl_atr_floor_pct, min(sl_atr_cap_pct, sl_pct))
            sl_pct = min(_max_sl, sl_pct)
        else:
            _configured_sl = float(cfg.get("sl_pct", 5.0) or 5.0)
            _floor_sl_pct = max(
                0.0, float(getattr(ENGINE, "ENTRY_MIN_SL_PCT", 0.0) or 0.0) * 100.0)
            sl_pct = max(_configured_sl, _floor_sl_pct)
            sl_pct = min(_max_sl, sl_pct)
        # TP1 == SL: TP1 distance always equals SL distance (params are master).
        tp_pct = sl_pct
        # Side-aware protective trigger: SHORT stop above / TP below;
        # LONG stop below / TP above. Wrong-side prices make Gate reject the
        # trigger and leave the position unprotected.
        if is_long:
            sl_price = price * (1.0 - sl_pct / 100.0)
            tp_price = price * (1.0 + tp_pct / 100.0)
        else:
            sl_price = price * (1.0 + sl_pct / 100.0)
            tp_price = price * (1.0 - tp_pct / 100.0)
        requested_leverage = max(1, min(
            int(SUB_MARKET_MAX_LEVERAGE), int(cfg["leverage"])))
        governor_leverage = int(info.get("governor_leverage", 0) or 0)
        governor_active = ("governor_level" in info
                           or bool(str(info.get("governor_source", "") or "")))
        approved_cap = requested_leverage
        approved_cap = max(1, int(approved_cap))
        governor_base = 1.0
        if governor_active and governor_leverage > 0:
            governor_base = float(min(
                approved_cap, max(1, governor_leverage)))
        # Exchange leverage is always 5x isolated (set immediately before each
        # order). Effective leverage comes from notional vs allocated margin,
        # so the sleeve can express fractional 0.1x-5x sizing like the main book.
        exchange_leverage = int(SUB_MARKET_MAX_LEVERAGE)
        leverage = 1.0
        try:
            with open(str(SUB_DEBUG_LOG), "a") as _sg:
                _sg.write(f"[DEBUG {time.time()}] SUB_SIGNAL {market} "
                          f"side={side} entry_lev={leverage}x cap={approved_cap}x "
                          f"strategy={info.get('strategy','')} "
                          f"entry={info.get('entry_type','')} "
                          f"funnel={info.get('funnel_score','?')}/4 "
                          f"flags={info.get('funnel_flags','none')} "
                          f"atr={atr_pct*100:.2f}% rsi={float(info.get('rsi',0.0) or 0.0):.1f}\n")
        except OSError:
            pass
        governor_mult = max(
            0.5, min(1.5, float(info.get("governor_size_mult", 1.0) or 1.0)))
        equity = float(getattr(self, "account_equity", 0.0) or 0.0)
        free = float(getattr(self, "free_margin", 0.0) or 0.0)
        budget = self.sub_market_budget_state(free, 1, cfg)
        if budget["notional_cap"] <= 0:
            return {
                "status": "error",
                "message": (
                    "Shared SUB budget exhausted: "
                    f"${budget['used_margin']:.2f} used of "
                    f"${budget['total_budget']:.2f} "
                    f"({budget['budget_pct']:.0f}% of free margin)."),
            }
        allocated_margin = max(
            0.0, float(budget.get("allowed_margin", 0.0) or 0.0))
        planned_leverage = float(self.vote_boosted_leverage(
            side, governor_base, approved_cap))
        leverage = planned_leverage
        signal_fields = {
            "side": side,
            "strategy": str(info.get("strategy", "") or ""),
            "signal": str(info.get("strategy", "") or ""),
            "entry_type": str(info.get("entry_type", "") or ""),
            "signal_proximity": float(
                info.get("signal_proximity", 0.0) or 0.0),
            "entry_timing": str(info.get("entry_timing", "") or ""),
            "timing_reason": str(info.get("timing_reason", "") or ""),
            "entry_atr_pct": atr_pct,
            "entry_rsi": float(info.get("rsi", 0.0) or 0.0),
            "entry_supertrend": float(info.get("supertrend", 0.0) or 0.0),
            "entry_volume_ratio": float(info.get("volume_ratio", 0.0) or 0.0),
            "atr_state": str(info.get("atr_state") or "NO_DATA"),
            "atr_spike": bool(info.get("atr_spike", False)),
            "atr_direction": str(info.get("atr_direction") or "neutral"),
            "atr_magnitude": info.get("atr_magnitude"),
            "atr_slope_pct": info.get("atr_slope_pct"),
            "atr_slope_stiff": bool(info.get("atr_slope_stiff", False)),
            "atr_atr_pct": info.get("atr_atr_pct"),
            "atr_bars": int(info.get("atr_bars", 0) or 0),
            "governor_cell": str(info.get("governor_cell", "") or ""),
            "governor_level": int(info.get("governor_level", 0) or 0),
            "governor_leverage": float(governor_base),
            "entry_lev": float(leverage),
            "entry_cap": float(approved_cap),
            "market_leverage": float(exchange_leverage),
            "scale_stage": (
                1 if leverage < approved_cap - 1e-9 else 2),
            "governor_size_mult": governor_mult,
            "governor_base_leverage": float(governor_base),
            "vote_governor_leverage": float(governor_base),
            "vote_leverage_at_entry": float(leverage),
            "vote_leverage_peak": float(leverage),
            "vote_base_notional": 0.0,
            "vote_budget_at_entry": 0.0,
            "vote_budget_peak": 0.0,
            "governor_wr": float(info.get("governor_wr", 0.0) or 0.0),
            "governor_trades": int(info.get("governor_trades", 0) or 0),
            "governor_source": str(info.get("governor_source", "") or ""),
            "governor_market": str(info.get("governor_market", market) or market).upper(),
        }
        strategy_key = signal_fields["strategy"]
        profile = (getattr(self, "strategy_pool", {}) or {}).get(strategy_key)
        tp1_r = float(getattr(profile, "tp1_r", 0.0) or 0.0)
        tp2_r = float(getattr(profile, "tp2_r", 0.0) or 0.0)

        def tp2_for(entry: float) -> float:
            if entry <= 0:
                return 0.0
            if tp1_r > 0 and tp2_r > tp1_r:
                if is_long:
                    tp1_price = entry * (1.0 + tp_pct / 100.0)
                    return round(entry + (tp1_price - entry) * (tp2_r / tp1_r), 8)
                tp1_price = entry * (1.0 - tp_pct / 100.0)
                return round(entry - (entry - tp1_price) * (tp2_r / tp1_r), 8)
            if is_long:
                return round(entry * (1.0 + 2.0 * tp_pct / 100.0), 8)
            return round(entry * (1.0 - 2.0 * tp_pct / 100.0), 8)

        if self.dry_run:
            risk_pct = self._sub_adaptive_risk_pct(cfg, atr_pct)
            risk_usd = max(0.0, equity * risk_pct / 100.0)
            risk_notional = risk_usd / max(sl_pct / 100.0, 1e-9)
            capacity_notional = budget["notional_cap"] * planned_leverage
            notional = min(risk_notional, capacity_notional)
            if notional <= 0:
                return {"status": "error", "message": "No paper margin budget."}
            size = notional / price
            effective_lev = (
                notional / allocated_margin if allocated_margin > 0 else 1.0)
            effective_lev = max(0.0, min(float(approved_cap), effective_lev))
            self.sub_market_open_slot(
                slot_no, market, price, size, sl_price,
                tp2_price=tp2_for(price), leverage=effective_lev, be_price=price,
                side=side)
            slot = self.sub_market_slots[slot_no]
            slot.update({"tp_price": tp_price, "paper": True,
                         "order_id": f"sub-paper-{slot_no}-{time.time_ns()}",
                         "sl_pct": sl_pct, "last_score": float(info.get("score", 0.0) or 0.0),
                         "tp2_price": tp2_for(price), "leverage": effective_lev,
                         "entry_lev": float(effective_lev),
                         "entry_cap": float(approved_cap),
                         "market_leverage": float(exchange_leverage),
                         "scale_stage": (
                             1 if effective_lev < approved_cap - 1e-9 else 2),
                         "be_price": price, "be_active": False,
                         "initial_sl_price": sl_price,
                         "risk_per_unit": abs(sl_price - price),
                         "entry_margin": round(allocated_margin, 4),
                         "governor_base_leverage": float(governor_base),
                         "vote_governor_leverage": float(governor_base),
                         "vote_leverage_at_entry": float(effective_lev),
                         "vote_leverage_peak": float(effective_lev),
                         "vote_base_notional": 0.0,
                         "vote_budget_at_entry": 0.0,
                         "vote_budget_peak": 0.0,
                         "budget_pct": budget["budget_pct"],
                         "slot_margin_pct": budget["slot_margin_pct"],
                         "status": "open", **signal_fields})
            slot["entry_lev"] = float(effective_lev)
            slot["leverage"] = float(effective_lev)
            slot["vote_leverage_at_entry"] = float(effective_lev)
            slot["vote_leverage_peak"] = float(effective_lev)
            slot["entry_cap"] = float(approved_cap)
            slot["market_leverage"] = float(exchange_leverage)
            slot["entry_margin"] = round(allocated_margin, 4)
            slot["scale_stage"] = (
                1 if effective_lev < approved_cap - 1e-9 else 2)
            self._adopt_legacy_sub_ladder_state(slot)
            self._save_sub_market_slots()
            return {"status": "ok", "slot": slot_no, "paper": True}

        market_spec = (getattr(self.exchange, "markets", {}) or {}).get(market)
        if (not market_spec or not market_spec.get("active", True)
                or not market_spec.get("swap")
                or str(market_spec.get("settle", "")).lower() != str(self.settle).lower()):
            return {"status": "error", "message": "Not an active USDT perpetual market."}
        try:
            balance = await self.exchange.fetch_balance({"settle": self.settle})
            account = balance.get(self.settle.upper()) or {}
            free = float(account.get("free") or 0.0)
            equity = float(account.get("total") or equity or 0.0)
        except Exception as exc:
            return {"status": "error", "message": f"Balance check failed: {exc}"}
        if free <= 0 or equity <= 0:
            return {"status": "error", "message": "No free margin for a sub-market sleeve."}
        budget = self.sub_market_budget_state(free, 1, cfg)
        if budget["notional_cap"] <= 0:
            return {
                "status": "error",
                "message": (
                    "Shared SUB budget exhausted: "
                    f"${budget['used_margin']:.2f} used of "
                    f"${budget['total_budget']:.2f} "
                    f"({budget['budget_pct']:.0f}% of free margin)."),
            }
        allocated_margin = max(
            0.0, float(budget.get("allowed_margin", 0.0) or 0.0))

        contract_size = float(market_spec.get("contractSize") or 1.0)
        limits = ((market_spec.get("limits") or {}).get("amount") or {})
        min_amount = float(limits.get("min") or 0.0)
        risk_pct = self._sub_adaptive_risk_pct(cfg, atr_pct)
        risk_usd = max(0.0, equity * risk_pct / 100.0)
        risk_notional = risk_usd / max(sl_pct / 100.0, 1e-9)
        target_notional = min(
            risk_notional, budget["notional_cap"] * planned_leverage)
        raw_amount = target_notional / max(price * contract_size, 1e-9)
        try:
            size = float(self.exchange.amount_to_precision(market, raw_amount))
        except Exception as exc:
            return {"status": "error", "message": f"Contract sizing failed: {exc}"}
        if size <= 0 or not math.isfinite(size):
            return {"status": "error", "message": "Contract size is invalid."}
        if min_amount > 0 and size < min_amount:
            return {
                "status": "error",
                "message": (
                    "Minimum exchange order exceeds the leverage-sized SUB "
                    f"target (${target_notional:.2f})."),
            }
        notional = size * price * contract_size
        if notional > target_notional * 1.01:
            return {"status": "error",
                    "message": "Order exceeds the approved SUB leverage size."}
        ladder = self._build_sub_ladder_plan(
            market, side, price, size, allocated_margin, cfg,
            atr_pct=atr_pct)
        if not ladder.get("ok"):
            return {"status": "error",
                    "message": str(ladder.get("message") or
                                   "SUB ladder sizing failed.")}
        planned_effective = max(0.0, min(
            float(approved_cap),
            float(ladder.get("effective_leverage", 0.0) or 0.0)))
        effective_lev = planned_effective

        try:
            # First step of every trade execution: fix the exchange market to
            # 5x isolated. Notional sizing below carries the 0.1x-5x effective
            # leverage (probe scales toward the governor cap on GREEN).
            from live.copier_trading import prepare_copier_account
            await prepare_copier_account(
                self.exchange, market, exchange_leverage, require_flat=False)
            self.trade_setup_ready = True
            self.trade_setup_market = market
            self.trade_setup_leverage = exchange_leverage
            try:
                with open(str(SUB_DEBUG_LOG), "a") as _sf:
                    _sf.write(f"[DEBUG {time.time()}] SUB_SETUP ok market={market} "
                              f"side={side} market_leverage={exchange_leverage}x "
                              f"entry_lev={effective_lev:g}x cap={approved_cap}x\n")
            except OSError:
                pass
        except Exception as exc:
            try:
                with open(str(SUB_DEBUG_LOG), "a") as _ef:
                    _ef.write(f"[DEBUG {time.time()}] SUB_SETUP_FAIL market={market} "
                              f"side={side} market_leverage={exchange_leverage}x "
                              f"reason={type(exc).__name__}: {exc}\n")
            except OSError:
                pass
            return {"status": "error",
                    "message": f"Market setup failed: {exc}"}

        # Pre-flight: ask the exchange for current exposure on this market so
        # we never stack onto an untracked position or leave stale orders
        # behind. Positions may be keyed by symbol/market and amount/contracts
        # depending on the exchange endpoint shape.
        try:
            fetch_positions = getattr(self.exchange, "fetch_positions", None)
            if callable(fetch_positions):
                positions = await fetch_positions([market]) or []
                for pos in positions:
                    if not isinstance(pos, dict):
                        continue
                    pos_market = str(pos.get("symbol", pos.get("market", "")) or "")
                    if pos_market != market:
                        continue
                    if float(pos.get("contracts", pos.get("amount", 0.0) or 0.0)) > 0:
                        return {"status": "error",
                                "message": f"Open position already on {market}."}
        except Exception as exc:
            logger.debug("SUB pre-flight position query failed for %s: %s", market, exc)
        try:
            fetch_open_orders = getattr(self.exchange, "fetch_open_orders", None)
            if callable(fetch_open_orders):
                open_orders = await fetch_open_orders(market) or []
                for order in open_orders:
                    try:
                        await self.exchange.cancel_order(order.get("id"), market)
                    except Exception:
                        pass
        except Exception as exc:
            logger.debug("SUB pre-flight open-order cancel failed for %s: %s", market, exc)

        order = None
        first_rung = ladder["rungs"][0]
        entry_qty = float(first_rung.get("size", size) or size)
        try:
            order = await self.exchange.create_order(
                market, "market", "buy" if is_long else "sell", entry_qty,
                None, {"reduceOnly": False})
            if ENGINE.order_rejected(order):
                raise RuntimeError("exchange rejected market entry order")
        except Exception as exc:
            return {"status": "error", "message": f"Entry rejected: {exc}"}
        entry_price = float((order or {}).get("average")
                            or (order or {}).get("price") or price)
        filled = float((order or {}).get("filled")
                       or (order or {}).get("amount") or entry_qty)
        if filled <= 0 or not math.isfinite(filled):
            filled = entry_qty
        if price > 0:
            slip_pct = abs(entry_price / price - 1.0) * 100.0
            max_slip = float(cfg.get("sub_market_max_slippage_pct", 1.0) or 1.0)
            if slip_pct > max_slip:
                try:
                    await self.exchange.create_order(
                        market, "market", "sell" if is_long else "buy", filled,
                        None, {"reduceOnly": True})
                except Exception:
                    logger.error(
                        "Sub-market slippage abort close failed for slot %s",
                        slot_no)
                self.sub_market_last_exit[market] = time.time()
                self.sub_market_slot_clear(slot_no)
                dash_logger.info(
                    "[SUB SLIP] %s fill %.3f%% > %.3f%% — immediate close",
                    market, slip_pct, max_slip)
                return {"status": "error",
                        "message": (f"Fill slippage {slip_pct:.3f}% > "
                                    f"{max_slip:.3f}%; position closed.")}
            slot_extra = {"entry_slippage_pct": round(slip_pct, 4)}
        else:
            slot_extra = {}
        first_rung.update({
            "filled": True,
            "filled_at": time.time(),
            "filled_price": float(entry_price),
            "filled_size": float(filled),
            "order_id": str((order or {}).get("id") or ""),
        })
        if is_long:
            sl_price = entry_price * (1.0 - sl_pct / 100.0)
            tp_price = entry_price * (1.0 + tp_pct / 100.0)
        else:
            sl_price = entry_price * (1.0 + sl_pct / 100.0)
            tp_price = entry_price * (1.0 - tp_pct / 100.0)
        tp2_price = tp2_for(entry_price)
        if entry_price > 0 and tp2_price > 0:
            tp2_pct = (
                (tp2_price / entry_price - 1.0) * 100.0 if is_long
                else (1.0 - tp2_price / entry_price) * 100.0)
        else:
            tp2_pct = 2.0 * tp_pct
        filled_notional = filled * entry_price * contract_size
        effective_lev = (
            filled_notional / allocated_margin if allocated_margin > 0 else 1.0)
        effective_lev = max(0.0, min(float(approved_cap), effective_lev))
        self.sub_market_open_slot(
            slot_no, market, entry_price, filled, sl_price,
            contract_size=contract_size, tp2_price=tp2_price,
            leverage=effective_lev, be_price=entry_price, side=side)
        slot = self.sub_market_slots[slot_no]
        slot.update({"tp_price": tp_price, "paper": False,
                     "order_id": str((order or {}).get("id") or ""),
                     "sl_pct": sl_pct, "tp_pct": float(tp_pct),
                     "tp2_pct": float(max(0.0, tp2_pct)),
                     "last_score": float(info.get("score", 0.0) or 0.0),
                     "tp2_price": tp2_price, "leverage": effective_lev,
                     "entry_lev": float(effective_lev),
                     "entry_cap": float(approved_cap),
                     "market_leverage": float(exchange_leverage),
                     "scale_stage": 2,
                     "be_price": entry_price, "be_active": False,
                     "initial_sl_price": sl_price,
                     "risk_per_unit": abs(sl_price - entry_price),
                     "entry_margin": round(allocated_margin, 4),
                     "governor_base_leverage": float(governor_base),
                     "vote_governor_leverage": float(governor_base),
                     "vote_leverage_at_entry": float(planned_effective),
                     "vote_leverage_peak": float(planned_effective),
                     "vote_base_notional": 0.0,
                     "vote_budget_at_entry": 0.0,
                     "vote_budget_peak": 0.0,
                     "budget_pct": budget["budget_pct"],
                     "slot_margin_pct": budget["slot_margin_pct"],
                     "ladder_rungs": ladder["rungs"],
                     "ladder_total_chunks": len(ladder["rungs"]),
                     "ladder_max_chunks": int(ladder.get("max_chunks", 0) or 0),
                     "ladder_chunk_index": 1,
                     "ladder_lower_band": float(ladder.get("lower", 0.0) or 0.0),
                     "ladder_upper_band": float(ladder.get("upper", 0.0) or 0.0),
                     "ladder_anchor_price": float(price),
                     "status": "open", **signal_fields, **slot_extra})
        slot["entry_lev"] = float(effective_lev)
        slot["leverage"] = float(effective_lev)
        slot["vote_leverage_at_entry"] = float(planned_effective)
        slot["vote_leverage_peak"] = float(planned_effective)
        slot["entry_cap"] = float(approved_cap)
        slot["market_leverage"] = float(exchange_leverage)
        slot["entry_margin"] = round(allocated_margin, 4)
        slot["scale_stage"] = 2
        self._apply_sub_ladder_aggregate(slot)
        if not await self._arm_sub_market_stop(slot_no):
            closed_ok = False
            try:
                await self.exchange.create_order(
                    market, "market", "sell" if is_long else "buy", filled,
                    None, {"reduceOnly": True})
                closed_ok = True
            except Exception:
                logger.error("Sub-market emergency close failed for slot %s", slot_no)
            if closed_ok:
                self.sub_market_last_exit[market] = time.time()
                await self._forget_sub_live_trade(slot_no)
                self.sub_market_slot_clear(slot_no)
                return {"status": "error",
                        "message": "Protective stop failed; entry closed."}
            # The close could not be confirmed. Keep the sleeve bookkeeping so
            # the manager can retry the exchange stop instead of orphaning it.
            self._save_sub_market_slots()
            return {"status": "error",
                    "message": "Protective stop failed; position retained for re-arming."}
        # TP managed by engine exit loop via market orders; no limit order
        # rests on the exchange for sub-market sleeves. Only conditional SL
        # remains on the market.
        slot["tp_order_id"] = None
        self._save_sub_market_slots()
        if self._record_sub_live_trade(slot):
            self.save_statistics()
        dash_logger.info(
            f"🪜 [{self._sub_slot_name(slot_no)}] {side.upper()} {market} @ "
            f"${entry_price:.6g} size {filled:g} "
            f"chunk {slot.get('ladder_chunk_index', 0)}/"
            f"{slot.get('ladder_total_chunks', 0)} "
            f"range ${slot.get('ladder_lower_band', 0.0):.6g}-"
            f"${slot.get('ladder_upper_band', 0.0):.6g} "
            f"SL ${slot.get('sl_price', sl_price):.6g} "
            f"TP ${slot.get('tp_price', tp_price):.6g}")
        ENGINE.trace(
            "entry", market=market, side=side, entry=entry_price,
            price=entry_price, reason="sub market entry",
            size=filled, sl_price=sl_price, tp_price=tp_price,
            tp2_price=tp2_price, leverage=effective_lev,
            score=float(info.get("score", 0.0) or 0.0),
            strategy=str(info.get("strategy", "") or ""),
            entry_type=str(info.get("entry_type", "") or ""),
            sl_pct=float(sl_pct), tp_pct=float(tp_pct),
            phase=str(info.get("phase", "") or ""),
            budget_pct=float(budget.get("budget_pct", 0.0) or 0.0))
        return {"status": "ok", "slot": slot_no, "market": market}

    def _book_sub_market_close(self, slot_no: int, slot: dict, *,
                               reason: str, exit_price: float,
                               gross_pnl: float, fees: float,
                               net_pnl: float | None = None) -> float:
        """Journal a closed SUB sleeve and fold its net PnL into daily stats.

        Shared by the reduceOnly close path and the already-flat path so an
        exchange-side stop or manual close is never dropped from statistics.
        """
        market = str(slot.get("market", "") or "")
        size = float(slot.get("size", 0.0) or 0.0)
        entry = float(slot.get("entry_price", 0.0) or 0.0)
        net = ((float(gross_pnl) - float(fees)) if net_pnl is None
               else float(net_pnl))
        self._sub_market_governor_record(dict(slot), float(exit_price))
        try:
            risk_per_unit = float(slot.get("risk_per_unit", 0.0) or 0.0)
            if risk_per_unit <= 0:
                initial_sl = float(slot.get("initial_sl_price", 0.0) or 0.0)
                risk_per_unit = (abs(initial_sl - entry) if initial_sl > 0
                                 else entry * float(slot.get("sl_pct", 0.0) or 0.0)
                                 / 100.0)
            strategy_key = str(slot.get("strategy", "") or "SUB_AUTO")
            tf = str(slot.get("tf", "") or "1h")
            mode = "paper" if bool(slot.get("paper", False)) else "live"
            self._journal_trade(
                strategy=strategy_key, side=str(slot.get(
                    "side", SUB_MARKET_SIDE) or SUB_MARKET_SIDE),
                tf=tf, sr_level="",
                entry=entry, exit_price=float(exit_price), size=size,
                sl_dist=risk_per_unit, gross_usd=float(gross_pnl),
                fees_usd=float(fees),
                mfe_r=0.0, mae_r=0.0, pnl_usd=net,
                exit_reason=str(reason or "SUB_EXIT"),
                entry_ts=float(slot.get("opened_at", 0.0) or 0.0),
                exit_ts=time.time(), slot_no=int(slot_no),
                mode=mode,
                atr=float(slot.get("entry_atr_pct", 0.0) or 0.0) * entry,
                rsi=float(slot.get("entry_rsi", 0.0) or 0.0),
                supertrend=float(slot.get("entry_supertrend", 0.0) or 0.0),
                volume=float(slot.get("entry_volume_ratio", 0.0) or 0.0),
                entry_type=str(slot.get("entry_type", "") or ""))
            # Fold SUB net realized PnL into the daily target, mirroring MAIN.
            try:
                self._daily_pnl_reset_if_new_day()
                if self.daily_pnl_stop_enabled:
                    self.daily_realized_pnl += net
            except Exception:
                pass
            # Daily profit guard: a small win triggers daily rest.
            try:
                self._check_daily_pnl_rest(net, "SUB")
            except Exception:
                pass
        except Exception as exc:
            ENGINE.logger.debug(f"sub-market shared journal failed: {exc}")
        return net

    async def _close_sub_market_slot(self, slot_no: int, reason: str,
                                     exit_price: float | None = None,
                                     *, already_flat: bool = False) -> bool:
        slot = self.sub_market_slots.get(slot_no) or {}
        if slot.get("status") != "open":
            return False
        market = str(slot.get("market", ""))
        size = float(slot.get("size", 0.0) or 0.0)
        entry = float(slot.get("entry_price", 0.0) or 0.0)
        contract_size = float(slot.get("contract_size", 1.0) or 1.0)
        if already_flat:
            # Position already flattened on the exchange (manual close or
            # exchange-side stop). Free the slot immediately without sending
            # a stray reduceOnly order — but first read the real close from
            # the live-market lookup table and book it, so an exchange-side
            # stop is journaled and counted in daily PnL instead of $0.
            side_now = str(slot.get("side", SUB_MARKET_SIDE)
                           or SUB_MARKET_SIDE).lower()
            live = await self._lookup_live_market_close(
                market, side_now,
                entry_ts=float(slot.get("opened_at", 0.0) or 0.0),
                entry_price=entry, size=size)
            if live and float(live.get("exit_price", 0.0) or 0.0) > 0:
                exit_price = float(live["exit_price"])
                gross_pnl = float(live.get("gross_pnl", 0.0) or 0.0)
                fees = float(live.get("fees", 0.0) or 0.0)
                net_pnl = float(live.get("realized_pnl", 0.0) or 0.0)
            else:
                if exit_price is None or exit_price <= 0:
                    exit_price = entry
                closed = self.sub_market_close_slot(slot_no, float(exit_price))
                gross_pnl = float(
                    (closed or {}).get("unrealized_pnl", 0.0) or 0.0)
                fees = (entry * size * contract_size
                        * float(ENGINE.MAKER_FEE_PCT)
                        + float(exit_price) * size * contract_size
                        * float(ENGINE.TAKER_FEE_PCT))
                net_pnl = gross_pnl - fees
            self._book_sub_market_close(
                slot_no, slot, reason=reason, exit_price=float(exit_price),
                gross_pnl=gross_pnl, fees=fees, net_pnl=net_pnl)
            self.sub_market_last_exit[market] = time.time()
            await self._forget_sub_live_trade(slot_no, verified_flat=True)
            self.sub_market_slot_clear(slot_no)
            dash_logger.info(
                "[SUB FLATTENED] %s slot %s already flat — booked PnL "
                "$%+.2f (entry %s exit %s source %s)",
                market, slot_no, float(net_pnl), f"{entry:.6g}",
                f"{float(exit_price):.6g}",
                "live_market" if live else "mark")
            return True

        if not slot.get("paper") and size > 0 and market:
            # Cancel any resting exchange TP even when the position is already
            # flat, so a leftover reduce-only order can never linger.
            tp_id = slot.get("tp_order_id")
            if tp_id:
                try:
                    await self.exchange.cancel_order(str(tp_id), market)
                    slot["tp_order_id"] = None
                except Exception:
                    pass
        if not slot.get("paper") and size > 0 and market:
            # Cancel the slot's protective stop so it doesn't fight the close.
            stop_id = slot.get("stop_order_id")
            if stop_id:
                try:
                    await self.exchange.cancel_order(
                        str(stop_id), market, params={"trigger": True})
                    slot["stop_order_id"] = None
                except Exception:
                    pass

            # ALWAYS send a reduceOnly close order to the exchange first.
            # Only clear the slot internally after the exchange confirms the
            # close (order accepted) or rejects it because the position is
            # already gone. Never clear a live slot without attempting the
            # exchange close — that leaves orphaned residue on Gate.io.
            try:
                close_side = "sell" if str(
                    slot.get("side", SUB_MARKET_SIDE)
                    or SUB_MARKET_SIDE).lower() == "long" else "buy"
                order = await self.exchange.create_order(
                    market, "market", close_side, size, None,
                    {"reduceOnly": True})
                exit_price = float((order or {}).get("average")
                                   or (order or {}).get("price") or exit_price or entry)

                # Post-close verification: confirm the exchange position is
                # actually gone before freeing the slot internally.
                try:
                    rows = await self.exchange.fetch_positions([market]) or []
                    still_open = any(
                        str(r.get("symbol", r.get("market", "")) or "") == market
                        and abs(float(r.get("contracts", r.get("size", 0)) or 0)) > 1e-12
                        for r in rows)
                    if not still_open:
                        dash_logger.info(
                            "[SUB CLOSE-CONFIRMED] %s slot %s exchange position "
                            "verified flat after reduceOnly close.",
                            market, slot_no)
                    else:
                        dash_logger.warning(
                            "[SUB CLOSE-RESIDUE] %s slot %s exchange still "
                            "reports position after close order — keeping slot "
                            "open for retry.", market, slot_no)
                        await self._arm_sub_market_stop(slot_no)
                        return False
                except Exception:
                    # If we can't verify, trust the accepted close order.
                    pass

            except Exception as exc:
                # Exchange close failed — check if it's because position
                # is already gone (user closed manually or exchange stop hit).
                err_msg = str(exc).lower()
                if ("no position" in err_msg or "position not found" in err_msg
                        or "insufficient" in err_msg):
                    try:
                        rows = await self.exchange.fetch_positions([market]) or []
                        still_open = any(
                            str(r.get("symbol", r.get("market", "")) or "") == market
                            and abs(float(r.get("contracts", r.get("size", 0)) or 0)) > 1e-12
                            for r in rows)
                        if not still_open:
                            dash_logger.info(
                                "[SUB FLATTENED] %s slot %s exchange position "
                                "already closed (close rejected) — marking empty.",
                                market, slot_no)
                            await self._forget_sub_live_trade(
                                slot_no, verified_flat=True)
                            self.sub_market_slot_clear(slot_no)
                            return True
                    except Exception:
                        pass
                logger.error("Sub-market close failed for slot %s: %s", slot_no, exc)
                await self._arm_sub_market_stop(slot_no)
                return False
        if exit_price is None or exit_price <= 0:
            exit_price = entry
        closed = self.sub_market_close_slot(slot_no, float(exit_price))
        pnl = float((closed or {}).get("unrealized_pnl", 0.0) or 0.0)
        contract_size = float(slot.get("contract_size", 1.0) or 1.0)
        fees = (entry * size * contract_size * float(ENGINE.MAKER_FEE_PCT)
                + float(exit_price) * size * contract_size
                * float(ENGINE.TAKER_FEE_PCT))
        self._book_sub_market_close(
            slot_no, slot, reason=reason, exit_price=float(exit_price),
            gross_pnl=pnl, fees=fees, net_pnl=pnl - fees)
        self.sub_market_last_exit[market] = time.time()
        await self._forget_sub_live_trade(slot_no)
        self.sub_market_slot_clear(slot_no)
        dash_logger.info(
            f"🚪 [{self._sub_slot_name(slot_no)}] CLOSED {market} reason {reason} "
            f"PnL ${pnl:+.2f} (entry ${entry:.6g} exit ${float(exit_price):.6g})")
        return True

    async def _close_probe_exposure(self) -> bool:
        """Close an all-probe book so the autopilot may rotate markets.

        Returns False without touching anything when any position is a full
        (non-probe) entry; the market must then be changed manually.
        """
        if bool(getattr(self, "long_bull_active", False)):
            return False
        occupied = [slot for slot in self.slots.values()
                    if getattr(slot, "occupied", False)]
        if not occupied:
            return not self._has_open_exposure()
        if any(not bool(getattr(slot, "reduced", False)) for slot in occupied):
            return False
        for slot in occupied:
            await self.close_slot(slot, reason="PROBE_SWITCH")
        return not self._has_open_exposure()

    # ------------------------------------------------------------------
    # Governor (v14.10 beta): per-cell evidence, leverage ladder, auditor
    # ------------------------------------------------------------------
    @staticmethod
    def _learning_mode(dry_run: bool, shadow: bool = False) -> str:
        """Paper is its own learning mode, never disguised as live."""
        if shadow:
            return "shadow"
        return "paper" if dry_run else "live"

    def _init_governor(self) -> None:
        self._market_data_dir = self._market_data_directory(self.market)
        self._market_data_dir.mkdir(parents=True, exist_ok=True)
        default_market = str(self.market) == DEFAULT_MARKET
        priors = (PKG_DIR / "strategy_pool" / "governor_priors.json"
                  if default_market else None)
        self.governor = Governor.from_priors(priors)
        try:
            self.governor.priors.update(self._universal_sub_priors())
        except Exception:
            pass
        legacy_state = PKG_DIR / "strategy_pool" / "governor_state.json"
        state_path = (legacy_state if default_market else
                      self._market_data_dir / "governor_state.json")
        self.governor_file = str(os.getenv("V14_GOVERNOR_STATE_PATH") or state_path)
        self.governor_config_file = str(
            PKG_DIR / "strategy_pool" / "governor_config.json")
        self.governor.load(self.governor_file)
        self._governor_config_mtime = 0.0
        self._governor_config = governor_mod.default_config()
        self._reload_governor_config(force=True)
        self._governor_last = {}
        self._slot_sr = {}
        self._strat_entry_meta = {}
        # Latest raw plugin signal plus the current-phase dispatch verdict.
        # This is refreshed before base-engine hard gates so the dashboard can
        # explain both "signal present" and "why it is/isn't triggerable".
        self._strategy_signal_state: Dict[str, Dict[str, Any]] = {}
        self._journal_mode = self._learning_mode(
            bool(getattr(self, "dry_run", False)),
            shadow=os.getenv("SHADOW_MODE", "").lower() in (
                "1", "true", "yes"))
        self._journal_path = None
        self._learning_last_clean = 0.0
        self._learning_interval = float(os.getenv(
            "LEARNING_CLEAN_INTERVAL_SECS", "900"))
        # Data-manager audit counters surfaced on the board.
        self._saved_total = 0            # rows this run appended to trade_data.csv
        self._clean_kept = 0             # quality rows the cleaner kept
        self._clean_dropped = 0          # noise rows the cleaner removed
        self._clean_total = 0            # rows the cleaner examined
        self._clean_at = 0.0             # unix time of last clean
        self._data_rows = 0              # current row count in trade_data.csv
        self._data_shadow = 0            # current shadow rows on disk
        self._data_paper = 0             # current paper/dry-run rows on disk
        self._data_live = 0              # current live rows on disk
        self._root_csv_sig_cache: Optional[set] = None  # parsed-once signature set
        # Live, data-derived strategy stats (WR/DD/frequency) read from the
        # canonical trade_data.csv beside this module.
        self._csv_stats_sig: Optional[tuple] = None
        self._csv_stats_at = 0.0
        self._csv_stats_cache: Dict[str, Dict[str, float]] = {}
        self._gov_dirty = 0
        self._gov_save_at = 0.0
        # Cap trade_data.csv size; when full, lowest-quality rows are evicted
        # to make room for newer (potentially higher-quality) evidence.
        self.MAX_TRADE_DATA_ROWS = int(os.getenv("MAX_TRADE_DATA_ROWS", "10000"))

    @staticmethod
    def _market_slug(market: str) -> str:
        return re.sub(r"[^A-Za-z0-9]+", "_", str(market)).strip("_").lower()

    def _market_data_directory(self, market: str) -> Path:
        return PKG_DIR / "market_data" / self._market_slug(market)

    def _root_trade_data_path(self) -> Path:
        # Shared learning feed: main and sub markets all append to one
        # canonical trade_data.csv. Governor/slot state stays per market, but
        # strategy evidence must be universal so a market switch cannot fork
        # the data the next cycle trains on.
        return Path(os.getenv("V14_TRADE_DATA_PATH")
                    or (PKG_DIR / "trade_data.csv"))

    def _reload_governor_config(self, force: bool = False) -> dict:
        """Reload operator-edited WR tiers when the config file changes."""
        path = Path(getattr(self, "governor_config_file", ""))
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        if not force and mtime and mtime == getattr(
                self, "_governor_config_mtime", 0.0):
            return dict(getattr(self, "_governor_config", {})
                        or governor_mod.default_config())
        config = governor_mod.load_config(path)
        self._governor_config_mtime = mtime
        self._governor_config = dict(config)
        # Apply operator execution parameters to the shared base engine.
        # TP1 is 1R, so this minimum SL/TP1 movement controls both legs.
        try:
            min_sl_pct = max(0.0, min(25.0, float(
                config.get("entry_min_sl_pct", 0.0))))
            ENGINE.ENTRY_MIN_SL_PCT = min_sl_pct / 100.0
            self.entry_fixed_sl_pct = _resolve_fixed_sl_pct(config)
            ENGINE.ENTRY_MIN_SPACING_ATR = max(0.0, min(20.0, float(
                config.get("entry_spacing_atr", 2.0))))
            ENGINE.ENTRY_SAME_DIRECTION_GAP_PCT = max(0.0, min(50.0, float(
                config.get("entry_same_direction_gap_pct", 1.5))))
            ENGINE.ENTRY_OPPOSITE_DIRECTION_GAP_PCT = max(0.0, min(50.0, float(
                config.get("entry_opposite_direction_gap_pct", 1.5))))
        except (TypeError, ValueError):
            pass
        try:
            ENGINE.LADDER_ENTRY_COUNT = max(1, min(100, int(float(
                config.get("ladder_entry_count", 30)))))
            ENGINE.LADDER_ENTRY_LOWER_BAND_PCT = max(0.0, min(50.0, float(
                config.get("ladder_lower_band_pct", 1.0))))
            ENGINE.LADDER_ENTRY_UPPER_BAND_PCT = max(0.0, min(50.0, float(
                config.get("ladder_upper_band_pct", 4.0))))
        except (TypeError, ValueError):
            pass
        return config

    def _direction_mode(self) -> str:
        """Operator-selected MAIN direction: short (default), long, or both."""
        config = getattr(self, "_governor_config", None) or {}
        mode = str(config.get("direction_mode", "") or "").strip().lower()
        if mode not in governor_mod.DIRECTION_MODES:
            mode = governor_mod.normalize_direction_mode(mode, "short")
        return mode

    def _side_allowed(self, side: str) -> bool:
        """True when the configured direction mode permits ``side``."""
        mode = self._direction_mode()
        side = str(side or "").strip().lower()
        if side not in ("long", "short"):
            return False
        if mode == "both":
            return True
        return side == mode

    def _strategy_timeframe(self, strat_key: str) -> str:
        strat = self.strategy_pool.get(strat_key)
        return str(getattr(strat, "timeframe", "") or "?")

    def _current_sr_level(self, strat_key: str) -> str:
        tf = self._strategy_timeframe(strat_key)
        return str((self._slot_sr.get(tf) or {}).get("sr_level") or "")

    async def _backfill_slot_entry_types(self) -> None:
        """Rebuild SIG for positions restored from state that predates it.

        Replays the strategy's own timeframe up to the entry bar, so legacy
        rows show the entry type that actually fired instead of a blank.
        """
        tf_secs = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600,
                   "4h": 14400, "1d": 86400}
        touched = False
        for slot in list(self.slots.values()):
            if not slot.occupied:
                continue
            # A real live entry is authoritative; only legacy/backfilled rows
            # are replayed so a restart never rewrites a value the engine saw.
            if str(getattr(slot, "_beta_sig_source", "") or "") == "live":
                continue
            strat_key = str(slot.active_strat_key or "")
            plugin = self.plugin_strategies.get(strat_key)
            tf = self._strategy_timeframe(strat_key)
            span = tf_secs.get(tf, 0)
            if plugin is None or not span or not slot.entry_time:
                continue
            try:
                bar_ms = span * 1000
                entry_ms = int(float(slot.entry_time) * 1000)
                # Include the candle containing the entry timestamp. ``done()``
                # drops it, so the classifier sees the last *closed* bar the
                # live signal was actually computed from.
                entry_bar = (entry_ms // bar_ms) * bar_ms
                since = entry_bar - bar_ms * 302
                rows = await self.exchange.fetch_ohlcv(
                    self.market, timeframe=tf, since=since, limit=320)
                rows = [row for row in rows if int(row[0]) <= entry_bar]
                if len(rows) < 30:
                    continue
                frame = pd.DataFrame(
                    rows, columns=["ts", "open", "high", "low", "close", "volume"])
                frame = frame.drop_duplicates(subset="ts").sort_values("ts")
                ctx = {"frames": {tf: frame}, "_tf": tf, "tf_sr": {}}
                signal = plugin.evaluate_sr(frame, frame, frame, ctx)
                entry_type = str(getattr(signal, "entry_type", "") or "").upper()
                if signal.trigger and entry_type:
                    slot._beta_entry_type = entry_type
                    slot._beta_sig_source = "backfill"
                    touched = True
                    ENGINE.dash_logger.info(
                        f"🧩 [SIG BACKFILL] SLOT-{int(slot.slot_no):02d} "
                        f"{strat_key} {entry_type} reconstructed from {tf} entry bar")
            except Exception as exc:
                ENGINE.logger.debug(
                    f"entry-type backfill failed for slot {slot.slot_no}: {exc}")
        if touched:
            try:
                self.save_statistics()
            except Exception:
                pass


    # ------------------------------------------------------------------
    # GATE/FILTER AGENT — VWAP gate, governor cell verdict, spread/TP-room
    #                   guards, entry_direction_gate
    # ------------------------------------------------------------------
    def _governor_verdict(self, side: str, strat_key: str,
                          cap_lev: float, price: float = 0.0) -> Any:
        """Governor verdict for this strategy's (side, TF, entry_type) cell.

        The current signal's ATR/RSI/Supertrend/volume are passed in when the
        snapshot is available so the Governor grades the actual setup, not just
        the cell's historical averages.
        """
        tf = self._strategy_timeframe(strat_key)
        meta = self._strat_entry_meta.get(strat_key) or {}
        entry_type = str(meta.get("entry_type", "") or "")
        fields = ("atr", "rsi", "supertrend", "volume")
        known = any(float(meta.get(f, 0.0) or 0.0) != 0.0 for f in fields)
        if not known:
            verdict = self.governor.evaluate(side, tf, entry_type,
                                             max_leverage=cap_lev)
        else:
            atr = float(meta.get("atr", 0.0) or 0.0)
            atr_pct = (atr / float(price)) if (atr > 0 and price > 0) else 0.0
            verdict = self.governor.evaluate(
                side, tf, entry_type, max_leverage=cap_lev,
                atr_pct=atr_pct,
                rsi=float(meta.get("rsi", 0.0) or 0.0),
                supertrend=float(meta.get("supertrend", 0.0) or 0.0),
                volume=float(meta.get("volume", 0.0) or 0.0))

        # Apply price reaction as a size multiplier filter/confirmation.
        tracker = getattr(self, "_price_reaction", None)
        _rx_ctx = (tracker.get_context(price, side)
                   if tracker is not None and price > 0 else None)
        if _rx_ctx is not None:
            rx_mult = tracker.size_multiplier(price, side)
            verdict.size_mult = float(verdict.size_mult) * float(rx_mult)
            if _rx_ctx.confirmation_score < 0.25 and _rx_ctx.touches >= 5:
                verdict.warnings = tuple(list(verdict.warnings) + [
                    f"price_reaction: {_rx_ctx.bias} zone {_rx_ctx.zone_center:.2f} "
                    f"confirmation {_rx_ctx.confirmation_score:.2f} "
                    f"(continue {_rx_ctx.continue_rate*100:.0f}%)"
                ])
            elif _rx_ctx.in_zone:
                verdict.warnings = tuple(list(verdict.warnings) + [
                    f"price_reaction: {_rx_ctx.bias} zone {_rx_ctx.zone_center:.2f} "
                    f"confirmation {_rx_ctx.confirmation_score:.2f}"
                ])

        return verdict

    def _governor_gate(self, verdict: Any) -> tuple[bool, str]:
        """Governor as a hard entry-quality gate for LIVE entries.

        The Governor filters the raw strategy signal that was fed to it and
        only lets a *quality* signal through. Until a cell has enough samples
        (``GOVERNOR_HARD_GATE_MIN_TRADES``), it cannot veto -- the live book
        still needs data -- and simply scales leverage/size. Once the cell has
        evidence, the gate blocks cells whose win rate is below the floor.
        """
        if os.getenv("GOVERNOR_HARD_GATE", "true").lower() not in (
                "1", "true", "yes", "on"):
            return True, ""
        try:
            n = int(getattr(verdict, "trades", 0) or 0)
            wr = float(getattr(verdict, "wr", 0.0) or 0.0)
            lev = float(getattr(verdict, "leverage", 0.0) or 0.0)
        except Exception:
            return True, ""
        min_trades = int(float(os.getenv("GOVERNOR_HARD_GATE_MIN_TRADES", "25")))
        # L1 of the evidence ladder is 50% WR, so the gate must not silently
        # veto the floor it just granted.
        min_wr = float(os.getenv("GOVERNOR_HARD_GATE_MIN_WR", "0") or 0.0)
        if min_wr <= 0.0:
            # Follow the operator-edited L1 floor instead of duplicating 50%.
            min_wr = governor_mod.wr_floor_for_level(1)
        if n <= 0:
            return True, "no evidence yet (probe)"
        if n < min_trades:
            return True, f"low sample n={n}<{min_trades} (advisory only)"
        # An untagged entry-type cell ("SHORT|-") means the signal fired away from
        # any level. That is missing context, not evidence of a weak setup, so
        # the Governor may only scale it -- it never vetoes on an empty tag.
        # Tagged cells (BOUNCE/BREAKOUT/...) keep the full veto.
        cell = str(getattr(verdict, "cell", "") or "")
        if cell.endswith("|-") or cell.endswith("|"):
            return True, (f"untagged S/R cell (no level): leverage only "
                          f"WR {wr:.1f}% (n={n})")
        # A cell that trails the WR floor but is not clearly broken gets a
        # 1x *probe* instead of a full veto. Shadow evidence pools fast and
        # sits near 50%, so a binary floor starves the live book (4 trades in
        # two months). The probe is capped at 1x below; only a cell that is
        # both below the floor by a clear margin and losing money is vetoed.
        avg_r = float(getattr(verdict, "avg_r", 0.0) or 0.0)
        # Only a clearly broken cell may veto: deep below the floor AND
        # losing money AND enough samples to trust the estimate. Everything
        # else trades as a 1x probe so the live book keeps learning instead
        # of being starved by noisy early shadow evidence.
        margin = float(os.getenv("GOVERNOR_GATE_MARGIN", "12.0"))
        if n < max(min_trades, 25):
            return True, (f"probe 1x low sample n={n} WR {wr:.1f}% "
                          f"(advisory)")
        if wr < min_wr - margin and avg_r < -0.5:
            return (False,
                    f"cell {getattr(verdict, 'cell', '?')} vetoed: "
                    f"WR {wr:.1f}% < {min_wr - margin:.1f}% and avgR {avg_r:+.2f}")
        if lev <= 0.0:
            return True, (f"probe 1x WR {wr:.1f}% (n={n}) below floor "
                          f"{min_wr:.1f}%")

        # Price reaction filter: block entries into strong continuation zones.
        if (os.getenv("PRICE_REACTION_BLOCK", "false").lower() in
                ("1", "true", "yes", "on")
                and self._price_reaction is not None
                and self.current_price > 0):
            _allowed, _reason = self._price_reaction.filter_reason(
                self.current_price, side)
            if not _allowed:
                return False, _reason

        return True, f"quality pass WR {wr:.1f}% (n={n})"

    def entry_direction_gate(self, direction: str,
                             price: Optional[float] = None) -> Dict[str, Any]:
        """Vote gate: the S/R trigger owns entry, the vote sizes/limits it.

        The base gate blocks a short outright when the aggregate vote reads
        long, which leaves S/R short setups unable to trade in a bullish
        tape. The S/R strategies arm on their own completed-candle rejection
        or defence, so a single vote is a *sizing* input, not a veto:

        * long  -> needs the vote to not favour short; leverage from the vote
        * short -> the vote favours short: full 1x..5x
        * short -> the vote favours long (shielded long): 1x probe only
        """
        gate = super().entry_direction_gate(direction, price)
        if gate.get("allowed"):
            return gate
        if direction != "short":
            return gate
        px = float(price if price is not None
                   else getattr(self, "current_price", 0.0) or 0.0)
        max_lev = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        regime = self.directional_regime()
        state = str(regime.get("state", "neutral"))
        net = float(regime.get("net", 0.0) or 0.0)
        if self.vwap_side(px) != "below":
            return gate
        # ``all`` preserves the original behaviour (probe on long or neutral),
        # ``long`` keeps the S/R exception for a bullish vote only, and ``off``
        # restores the base hard gate. This lets a replay measure probe churn
        # without editing the strategy catalog.
        probe_mode = os.getenv("ENTRY_GATE_SHORT_PROBE_MODE", "all").strip().lower()
        if state == "long" and probe_mode in ("all", "long"):
            return {"allowed": True, "mode": "probe",
                    "leverage": float(getattr(ENGINE, "ENTRY_GATE_PROBE_LEV", 1.0)),
                    "reason": (f"short 1x probe vs long vote {net:+.2f} "
                               f"(S/R trigger armed)"),
                    "vwap_side": "below", "vote_state": state, "net": net,
                    "max_lev": max_lev}
        if state == "neutral" and probe_mode == "all":
            return {"allowed": True, "mode": "probe",
                    "leverage": float(getattr(ENGINE, "ENTRY_GATE_PROBE_LEV", 1.0)),
                    "reason": (f"short 1x probe (vote {state} {net:+.2f}, "
                               f"S/R trigger armed)"),
                    "vwap_side": "below", "vote_state": state, "net": net,
                    "max_lev": max_lev}
        return gate

    def _snapshot_entry_meta(self, strat_key: str,
                             side: Optional[str] = None) -> None:
        """Freeze the strategy's TF + S/R cell at signal time.

        Preserve the ``side`` captured from the raw signal so the Governor
        records the correct (side, TF, S/R) cell when the trade closes.
        """
        prior = self._strat_entry_meta.get(strat_key) or {}
        fresh = {
            "tf": self._strategy_timeframe(strat_key),
            # Preserve the strategy/replay level captured at trigger time; only
            # fall back to the generic ladder when the signal carried none.
            "sr": prior.get("sr", "") or self._current_sr_level(strat_key),
            "side": str(side or prior.get("side") or "short").lower(),
            "phase": str(self.phase_caps().get("phase", "") or ""),
        }
        # Keep signal-time context captured by the plugin/replay dispatcher.
        for field in ("entry_type", "atr", "rsi", "supertrend", "volume",
                      "fng", "liquidation", "desirability", "traffic_eligible"):
            if field in prior:
                fresh[field] = prior[field]
        self._strat_entry_meta[strat_key] = fresh

    def _indicator_snapshot(self, strat_key: str, price: float) -> dict:
        """Capture ATR, RSI and Supertrend for the strategy's TF at entry.

        Reads the last completed candle of the strategy's timeframe dataframe
        and returns ``{"atr": float, "rsi": float, "supertrend": float}``.
        Zeroes are returned when data is missing so the trade is still
        journaled (the Governor treats zeros as unknown).
        """
        tf = self._strategy_timeframe(strat_key)
        df = None
        for attr in ("cached_df_5m_24h", "_live_df_15m", "cached_df_1h",
                     "cached_df_4h", "cached_df_1d"):
            cand = getattr(self, attr, None)
            if cand is None:
                continue
            if attr == "cached_df_5m_24h" and tf == "5m":
                df = cand
                break
            if attr == "_live_df_15m" and tf == "15m":
                df = cand
                break
            if attr == "cached_df_1h" and tf == "1h":
                df = cand
                break
            if attr == "cached_df_4h" and tf == "4h":
                df = cand
                break
            if attr == "cached_df_1d" and tf == "1d":
                df = cand
                break
        if df is None or len(df) < 15:
            return {"atr": 0.0, "rsi": 0.0, "supertrend": 0.0,
                    "volume": 0.0}
        d = df.iloc[:-1]  # completed candles only
        try:
            from live.strategies._sr_common import atr, rsi
        except Exception:
            from strategies._sr_common import atr, rsi
        atr_series = atr(d, 14).to_numpy(float)
        rsi_series = rsi(d["close"], 14).to_numpy(float)
        atr_val = float(atr_series[-1]) if len(atr_series) and np.isfinite(atr_series[-1]) else 0.0
        rsi_val = float(rsi_series[-1]) if len(rsi_series) and np.isfinite(rsi_series[-1]) else 0.0
        # Supertrend (14, 3.0) on the last completed candle.
        h = d["high"].to_numpy(float)
        l = d["low"].to_numpy(float)
        c = d["close"].to_numpy(float)
        hl2 = (h + l) / 2.0
        tr = np.maximum(np.maximum(h - l, np.abs(h - np.r_[np.nan, c[:-1]])),
                        np.abs(l - np.r_[np.nan, c[:-1]]))
        atr_s = pd.Series(tr).rolling(14, min_periods=14).mean().to_numpy(float)
        mult = 3.0
        basic_upper = hl2 + mult * atr_s
        basic_lower = hl2 - mult * atr_s
        n = len(c)
        fu = np.full(n, np.nan)
        fl = np.full(n, np.nan)
        st = np.full(n, np.nan)
        direction = np.full(n, 1)  # 1 = up, -1 = down
        for i in range(14, n):
            prev_fu = fu[i - 1] if np.isfinite(fu[i - 1]) else basic_upper[i - 1]
            prev_fl = fl[i - 1] if np.isfinite(fl[i - 1]) else basic_lower[i - 1]
            prev_c = c[i - 1]
            # Final bands
            if basic_upper[i] < prev_fu or prev_c > prev_fu:
                fu[i] = basic_upper[i]
            else:
                fu[i] = prev_fu
            if basic_lower[i] > prev_fl or prev_c < prev_fl:
                fl[i] = basic_lower[i]
            else:
                fl[i] = prev_fl
            # Direction + ST value
            if i == 14:
                direction[i] = 1 if c[i] > fu[i] else -1
            else:
                if direction[i - 1] == 1:
                    if c[i] < fl[i]:
                        direction[i] = -1
                    else:
                        direction[i] = 1
                else:
                    if c[i] > fu[i]:
                        direction[i] = 1
                    else:
                        direction[i] = -1
            st[i] = fl[i] if direction[i] == 1 else fu[i]
        # Store the Supertrend *direction* (+1 bullish / -1 bearish) so the
        # Governor can tier on trend agreement; the raw band is price-level
        # dependent and would always be positive.
        st_val = float(direction[-1]) if n > 14 else 0.0
        # Volume is stored as a normalized ratio (current / recent average),
        # never as a raw base-asset number, so it stays comparable across
        # timeframes and market activity levels.
        vol_ratio = 0.0
        if "volume" in d.columns and len(d):
            vols = d["volume"].astype(float)
            vol_val = float(vols.iloc[-1])
            if len(vols) >= 21:
                baseline = float(vols.iloc[-21:-1].mean())
            elif len(vols) > 1:
                baseline = float(vols.iloc[:-1].mean())
            else:
                baseline = 0.0
            if baseline > 0:
                vol_ratio = vol_val / baseline
                if not np.isfinite(vol_ratio):
                    vol_ratio = 0.0
                elif VOLUME_RATIO_CAP > 0:
                    vol_ratio = min(vol_ratio, VOLUME_RATIO_CAP)
        return {"atr": round(atr_val, 6), "rsi": round(rsi_val, 4),
                "supertrend": round(st_val, 6),
                "volume": round(float(vol_ratio), 4)}

    def _market_context(self) -> tuple:
        """Read live FNG + liquidation context for Governor tier context.

        Returns (fng:int, liquidation:str) where liquidation is one of:
        "LONG>SHORT", "SHORT>LONG", "NEUTRAL", "UNKNOWN". Reads values
        exposed on the engine by the market data feeder (fng_value,
        liq_long_24h/liq_short_24h); defaults to unknown when absent.
        """
        fng = int(getattr(self, "fng_value", 0) or 0)
        long_usd = float(getattr(self, "liq_long_24h", 0.0) or 0.0)
        short_usd = float(getattr(self, "liq_short_24h", 0.0) or 0.0)
        if long_usd > short_usd * 1.05:
            liq = "LONG>SHORT"
        elif short_usd > long_usd * 1.05:
            liq = "SHORT>LONG"
        elif long_usd > 0 or short_usd > 0:
            liq = "NEUTRAL"
        else:
            liq = "NO_DATA"
        return fng, liq

    # ------------------------------------------------------------------
    # DATA MANAGER — trade CSV persistence (root + journal), governor
    #                state load/save, data-cleaner hook
    # ------------------------------------------------------------------
    def _journal_obj(self, mode: Optional[str] = None) -> TradeJournal:
        """Journal placed beside the run's stats file (isolated per replay)."""
        mode = str(mode or self._journal_mode)
        # The journal is part of the shared learning feed too; keep it beside
        # the canonical stats file so every market writes the same rows.
        journal_stats = getattr(self, "stats_file", None)
        path = journal_path_for(journal_stats, mode)
        if (self._journal_path is None or str(path) != self._journal_path
                or getattr(self, "_journal_mode_cached", None) != mode):
            self._journal_path = str(path)
            self._journal_mode_cached = mode
            self._journal = TradeJournal(path)
        return self._journal

    def _journal_trade(self, *, strategy: str, side: str, tf: str,
                       sr_level: str, entry: float, exit_price: float,
                       size: float, sl_dist: float, gross_usd: float,
                       fees_usd: float, mfe_r: float, mae_r: float,
                       pnl_usd: float, exit_reason: str,
                       entry_ts: float, exit_ts: Optional[float] = None,
                       slot_no: Optional[int] = None,
                       mode: Optional[str] = None,
                       atr: float = 0.0, rsi: float = 0.0,
                       supertrend: float = 0.0,
                       volume: float = 0.0,
                       fng: int = 0,
                       liquidation: str = "",
                       entry_type: str = "",
                       phase: Optional[str] = None) -> Optional[float]:
        """Append one closed trade (live or shadow) to the learning journal.

        ``mode`` defaults to the engine's run mode, but the shadow book always
        passes ``mode="shadow"`` so shadow rows stay tagged even inside a live
        session. The Governor only consumes ``live`` rows; the shadow book is
        raw strategy evidence gathered with every filter/gate bypassed.
        """
        mode = str(mode or self._journal_mode)
        if entry <= 0 or exit_price <= 0 or size <= 0 or sl_dist <= 0:
            return None
        exit_ts = float(exit_ts or ENGINE.time.time())
        entry_ts = float(entry_ts or exit_ts)
        risk_usd = float(sl_dist) * float(size)
        gross_r = float(gross_usd) / max(risk_usd, 1e-9)
        net_r = float(pnl_usd) / max(risk_usd, 1e-9)
        quality = trade_quality(gross_r, net_r, fees_usd, mfe_r, pnl_usd)
        # Phase is a signal-time context, not an exit-time observation. Callers
        # pass the phase captured when the trade triggered; the current phase is
        # only a fallback for legacy rows.
        phase = str(phase or self.phase_caps().get("phase", ""))
        record = TradeRecord(
            trade_id=f"{mode}-{strategy}-{int(entry_ts)}-{slot_no or 0}",
            mode=mode,
            strategy=strategy,
            side=side,
            timeframe=tf,
            sr_level=sr_level,
            atr=float(atr or 0.0),
            rsi=float(rsi or 0.0),
            supertrend=float(supertrend or 0.0),
            volume=float(volume or 0.0),
            fng=int(fng or 0),
            liquidation=str(liquidation or ""),
            entry_type=str(entry_type or ""),
            phase=phase,
            entry_ts=entry_ts,
            exit_ts=exit_ts,
            entry_price=round(float(entry), 6),
            exit_price=round(float(exit_price), 6),
            size=round(float(size), 4),
            notional=round(float(entry) * float(size), 4),
            sl_dist=round(float(sl_dist), 6),
            gross_r=round(gross_r, 6),
            reward_r=round(net_r, 6),
            fees_usd=round(float(fees_usd), 6),
            mfe_r=round(float(mfe_r), 6),
            mae_r=round(float(mae_r), 6),
            quality=quality,
            pnl_usd=round(float(pnl_usd), 6),
            exit_reason=str(exit_reason or "MANUAL"),
            hold_min=round(max(0.0, (exit_ts - entry_ts) / 60.0), 3),
        )
        try:
            self._journal_obj(mode).append(record)
        except Exception as exc:
            ENGINE.logger.debug(f"journal append failed: {exc}")
        # Trade-data CSV saved beside slot_engine.py (beta/); governor and
        # data-cleaner read from here as the fetching location. A replay that
        # restarts re-journals the same closed trade, so dedup on the
        # trade_id signature before appending: the root CSV must stay clean
        # enough for the Governor to learn from without a full rebuild.
        try:
            self._append_root_trade_csv(record, slot_no)
        except Exception as exc:
            ENGINE.logger.debug(f"root trade_data.csv append failed: {exc}")
        return net_r

    _ROOT_CSV_HEADER = [
        "timestamp", "mode", "strategy", "side", "timeframe", "sr_level",
        "atr", "rsi", "supertrend", "volume", "fng", "liquidation", "entry_type", "phase", "entry_ts", "exit_ts",
        "entry_price", "exit_price", "size", "notional", "sl_dist",
        "gross_r", "reward_r", "fees_usd", "mfe_r", "mae_r", "quality",
        "pnl_usd", "exit_reason", "hold_min", "slot_no", "run_id",
    ]

    def _root_csv_seen(self, path: Path) -> set[tuple]:
        """Return the (mode, strategy, entry_ts, slot_no) signatures on disk.

        Parsed once and cached in memory. Re-scanning the whole CSV on every
        append is O(rows^2) and dominated a one-year replay; the cache is
        updated incrementally by ``_append_root_trade_csv``.
        """
        if self._root_csv_sig_cache is not None:
            return self._root_csv_sig_cache
        seen: set[tuple] = set()
        if path.exists():
            try:
                import csv as _csv
                with path.open("r", newline="", encoding="utf-8") as fh:
                    for row in _csv.DictReader(fh):
                        try:
                            seen.add((str(row.get("run_id") or ""),
                                      str(row.get("mode") or ""),
                                      str(row.get("strategy") or ""),
                                      int(float(row.get("entry_ts") or 0)),
                                      str(row.get("slot_no") or "")))
                        except (TypeError, ValueError):
                            continue
            except Exception:
                seen = set()
        self._root_csv_sig_cache = seen
        return seen

    def _append_root_trade_csv(self, record: TradeRecord,
                               slot_no: Optional[int]) -> None:
        import csv as _csv
        root_csv = self._root_trade_data_path()
        run_id = str(os.getenv("V14_RUN_ID", "") or "")
        sig = (run_id, str(record.mode), str(record.strategy),
               int(float(record.entry_ts)), str(slot_no or ""))
        seen = self._root_csv_seen(root_csv)
        if sig in seen:
            return
        # Enforce the row cap with an outcome-agnostic stratified sample.
        self._evict_lowest_quality(root_csv)
        new_file = (not root_csv.exists()) or root_csv.stat().st_size == 0
        with root_csv.open("a", newline="", encoding="utf-8") as fh:
            w = _csv.writer(fh)
            if new_file:
                w.writerow(self._ROOT_CSV_HEADER)
            w.writerow([
                record.exit_ts, record.mode, record.strategy, record.side,
                record.timeframe, record.sr_level,
                record.atr, record.rsi, record.supertrend, record.volume,
                record.fng, record.liquidation, record.entry_type, record.phase,
                record.entry_ts, record.exit_ts, record.entry_price,
                record.exit_price, record.size, record.notional,
                record.sl_dist, record.gross_r, record.reward_r,
                record.fees_usd, record.mfe_r, record.mae_r, record.quality,
                record.pnl_usd, record.exit_reason, record.hold_min,
                slot_no or "", run_id,
            ])
        seen.add(sig)
        self._saved_total += 1
        self._data_rows += 1
        if str(record.mode) == "shadow":
            self._data_shadow += 1
        elif str(record.mode) == "paper":
            self._data_paper += 1
        else:
            self._data_live += 1


    def _evict_lowest_quality(self, root_csv: Path) -> None:
        """If trade_data.csv exceeds MAX_TRADE_DATA_ROWS, keep a fair sample.

        Selection is intentionally outcome-agnostic: live rows are protected,
        shadow rows are stratified by strategy/side/entry-type and sampled
        evenly across time. Ranking by quality/reward made the learning set a
        99%-winner echo chamber even though the replay was ~45% WR.
        """
        cap = int(self.MAX_TRADE_DATA_ROWS)
        if cap <= 0 or not root_csv.exists():
            return
        # Evict in batches instead of re-reading and rewriting the file on
        # every single append, which made a long replay quadratic.
        batch = max(100, min(1000, cap // 10))
        if int(getattr(self, "_data_rows", 0)) < cap + batch:
            return
        import csv as _csv
        rows = []
        try:
            with root_csv.open("r", newline="", encoding="utf-8") as fh:
                reader = _csv.DictReader(fh)
                fields = list(reader.fieldnames or [])
                for row in reader:
                    rows.append(row)
        except Exception:
            return
        total = len(rows)
        if total <= cap:
            return
        # Outcome-agnostic stratified sample: never evict by PnL/quality, or
        # the learning set turns into a winner-only echo chamber.
        kept = fair_sample_rows(rows, cap)
        try:
            with root_csv.open("w", newline="", encoding="utf-8") as fh:
                w = _csv.DictWriter(fh, fieldnames=fields)
                w.writeheader()
                for row in kept:
                    w.writerow(row)
            self._root_csv_sig_cache = None  # force re-parse next append
            self._data_rows = len(kept)
            self._data_shadow = sum(
                1 for row in kept if str(row.get("mode")) == "shadow")
            self._data_paper = sum(
                1 for row in kept if str(row.get("mode")) == "paper")
            self._data_live = (len(kept) - self._data_shadow
                               - self._data_paper)
        except Exception as exc:
            ENGINE.logger.debug(f"quality eviction failed: {exc}")

    def _governor_persist(self, force: bool = False) -> None:
        """Persist the Governor in batches; in-memory state is authoritative."""
        self._gov_dirty = int(getattr(self, "_gov_dirty", 0)) + 1
        now = float(time.time())
        if not force and self._gov_dirty < 25 and now - float(
                getattr(self, "_gov_save_at", 0.0)) < 15.0:
            return
        try:
            self.governor.save(self.governor_file)
            self._gov_dirty = 0
            self._gov_save_at = now
        except Exception:
            pass

    def _merged_journal(self) -> TradeJournal:
        """Journal that folds the root trade_data.csv into a single feed.

        The data cleaner and Governor must read the same root CSV that live
        and shadow trades append to, beside ``slot_engine.py``. We copy those
        rows into a per-run journal so the existing cleaner/rebuild logic
        (which only knows one journal) can run unchanged.
        """
        journal = self._journal_obj()
        root_csv = self._root_trade_data_path()
        if not root_csv.exists():
            return journal
        try:
            import csv as _csv
            existing = journal.rows()
            seen = {str(r.get("trade_id") or "") for r in existing}
            import time as _t
            with root_csv.open("r", newline="", encoding="utf-8") as fh:
                reader = _csv.DictReader(fh)
                for row in reader:
                    mode = str(row.get("mode") or "live")
                    tid = (f"{mode}-{row.get('strategy','')}-"
                           f"{int(float(row.get('entry_ts') or 0))}-"
                           f"{row.get('slot_no') or 0}")
                    if tid in seen:
                        continue
                    seen.add(tid)
                    journal.append(TradeRecord(
                        trade_id=tid,
                        mode=mode,
                        strategy=str(row.get("strategy") or ""),
                        side=str(row.get("side") or ""),
                        timeframe=str(row.get("timeframe") or ""),
                        sr_level=str(row.get("sr_level") or ""),
                        atr=float(row.get("atr") or 0.0),
                        rsi=float(row.get("rsi") or 0.0),
                        supertrend=float(row.get("supertrend") or 0.0),
                        volume=float(row.get("volume") or 0.0),
                        fng=int(float(row.get("fng") or 0)),
                        liquidation=str(row.get("liquidation") or ""),
                        entry_type=str(row.get("entry_type") or ""),
                        phase=str(row.get("phase") or ""),
                        entry_ts=float(row.get("entry_ts") or 0.0),
                        exit_ts=float(row.get("exit_ts") or 0.0),
                        entry_price=float(row.get("entry_price") or 0.0),
                        exit_price=float(row.get("exit_price") or 0.0),
                        size=float(row.get("size") or 0.0),
                        notional=float(row.get("notional") or 0.0),
                        sl_dist=float(row.get("sl_dist") or 0.0),
                        gross_r=float(row.get("gross_r") or 0.0),
                        reward_r=float(row.get("reward_r") or 0.0),
                        fees_usd=float(row.get("fees_usd") or 0.0),
                        mfe_r=float(row.get("mfe_r") or 0.0),
                        mae_r=float(row.get("mae_r") or 0.0),
                        quality=float(row.get("quality") or 0.0),
                        pnl_usd=float(row.get("pnl_usd") or 0.0),
                        exit_reason=str(row.get("exit_reason") or ""),
                        hold_min=float(row.get("hold_min") or 0.0),
                    ))
        except Exception as exc:
            ENGINE.logger.debug(f"root csv merge failed: {exc}")
        return journal

    def _maybe_clean_learning(self) -> None:
        """Periodically drop noisy rows so the next boot learns only quality."""
        now = float(ENGINE.time.time())
        if now - self._learning_last_clean < self._learning_interval:
            return
        self._learning_last_clean = now
        journal = self._merged_journal()
        try:
            result = rebuild_governor(journal, out_path=self.governor_file)
            if result.get("cells"):
                self.governor.load(self.governor_file)
            cleaned = result.get("cleaned", {}) or {}
            self._clean_kept = int(cleaned.get("kept", 0))
            self._clean_total = int(cleaned.get("total", 0))
            dropped = cleaned.get("dropped", {}) or {}
            self._clean_dropped = sum(int(v) for v in dropped.values()) if isinstance(
                dropped, dict) else int(dropped or 0)
            self._clean_at = now
            ENGINE.dash_logger.info(
                f"🧹 [LEARNING] kept {self._clean_kept}/"
                f"{self._clean_total} quality trades; "
                f"dropped {self._clean_dropped}")
        except Exception as exc:
            ENGINE.logger.debug(f"journal clean failed: {exc}")
        self._record_data_counts()

    def _record_data_counts(self) -> None:
        """Refresh on-disk trade-data counts for the board."""
        import csv as _csv
        root_csv = self._root_trade_data_path()
        total = live = shadow = paper = 0
        if root_csv.exists():
            try:
                with root_csv.open("r", newline="", encoding="utf-8") as fh:
                    for row in _csv.DictReader(fh):
                        total += 1
                        mode = str(row.get("mode"))
                        if mode == "shadow":
                            shadow += 1
                        elif mode == "paper":
                            paper += 1
                        else:
                            live += 1
            except Exception:
                pass
        self._data_rows = total
        self._data_live = live
        self._data_shadow = shadow
        self._data_paper = paper

    def _governor_record(self, slot: Any, exit_price: float,
                         reason: str = "MANUAL") -> None:
        """Learn from a completed trade and persist the cell ledger."""
        key = getattr(slot, "active_strat_key", None)
        if not key or not getattr(slot, "entry_price", 0.0):
            return
        dist = float(getattr(slot, "sl_dist", 0.0) or 0.0)
        if dist <= 0:
            return
        entry = float(slot.entry_price)
        exit_price = float(exit_price or entry)
        size = float(getattr(slot, "size", 0.0) or 0.0)
        meta = self._strat_entry_meta.pop(key, {})
        entry_size = float(meta.get("size") or size)
        side = str(meta.get("side") or getattr(slot, "direction", "")
                   or "short").lower()
        if side not in ("long", "short"):
            side = "short"
        entry_type = str(meta.get("entry_type")
                         or getattr(slot, "_beta_entry_type", "") or "")
        partial = float(getattr(slot, "tp1_realized_usd", 0.0) or 0.0)
        # Direction-aware PnL. Longs previously used the short formula, which
        # inverted their reward_r and poisoned Governor evidence.
        if side == "long":
            gross_usd = (exit_price - entry) * size + partial
        else:
            gross_usd = (entry - exit_price) * size + partial
        fees = (entry * entry_size * float(ENGINE.MAKER_FEE_PCT)
                + exit_price * entry_size * float(ENGINE.TAKER_FEE_PCT))
        pnl_usd = gross_usd - fees
        risk_usd = dist * max(entry_size, 0.1)
        # Accumulate realized live PnL for the daily stop target.
        try:
            self._daily_pnl_reset_if_new_day()
            if self.daily_pnl_stop_enabled:
                self.daily_realized_pnl += float(pnl_usd)
        except Exception:
            pass
        # Daily profit guard: a small win triggers daily rest.
        try:
            self._check_daily_pnl_rest(float(pnl_usd), "MAIN")
        except Exception:
            pass
        reward_r = pnl_usd / max(risk_usd, 1e-9)
        mfe_r = (float(getattr(slot, "mfe", 0.0)) / 100.0 * entry) / dist
        mae_r = (float(getattr(slot, "mae", 0.0)) / 100.0 * entry) / dist
        entry_ts = float(getattr(slot, "entry_time", 0.0) or 0.0)
        tf = meta.get("tf") or self._strategy_timeframe(key)
        sr_level = meta.get("sr", "")
        self._journal_trade(
            strategy=key, side=side, tf=tf, sr_level=sr_level,
            entry=entry, exit_price=exit_price, size=entry_size,
            sl_dist=dist, gross_usd=gross_usd, fees_usd=fees,
            mfe_r=mfe_r, mae_r=mae_r, pnl_usd=pnl_usd,
            exit_reason=reason or "MANUAL",
            entry_ts=entry_ts, slot_no=getattr(slot, "slot_no", None),
            atr=float(meta.get("atr", 0.0) or 0.0),
            rsi=float(meta.get("rsi", 0.0) or 0.0),
            supertrend=float(meta.get("supertrend", 0.0) or 0.0),
            volume=float(meta.get("volume", 0.0) or 0.0),
            fng=int(meta.get("fng", 0) or 0),
            liquidation=str(meta.get("liquidation", "") or ""),
            entry_type=entry_type,
            phase=str(meta.get("phase", "") or ""))
        try:
            self._telemetry_close(
                "live", int(getattr(slot, "slot_no", 0) or 0),
                exit=round(float(exit_price), 6),
                exit_reason=str(reason or "MANUAL"),
                pnl_usd=round(float(pnl_usd), 4),
                fees_usd=round(float(fees), 4),
                reward_r=round(float(reward_r), 4),
                mfe_r=round(float(mfe_r), 4), mae_r=round(float(mae_r), 4))
        except Exception as exc:
            ENGINE.logger.debug(f"live telemetry close failed: {exc}")
        verdict = self.governor.record(side, tf, entry_type,
                                       reward_r,
                                       atr=float(meta.get("atr", 0.0) or 0.0),
                                       rsi=float(meta.get("rsi", 0.0) or 0.0),
                                       supertrend=float(meta.get("supertrend", 0.0) or 0.0),
                                       volume=float(meta.get("volume", 0.0) or 0.0),
                                       price=float(entry))
        # Record live price reaction at the entry zone for online learning.
        if exit_price > 0 and entry > 0 and self._price_reaction is not None:
            move_pct = abs(exit_price - entry) / entry
            if side == "short":
                # Price moved down = continuation in our favor; up = against us
                if exit_price < entry * 0.997:
                    rxn = "CONTINUE"
                elif exit_price > entry * 1.003:
                    rxn = "BOUNCE"  # price bounced up against short
                else:
                    rxn = "CHOP"
            else:
                if exit_price > entry * 1.003:
                    rxn = "CONTINUE"
                elif exit_price < entry * 0.997:
                    rxn = "BOUNCE"
                else:
                    rxn = "CHOP"
            self._price_reaction.record_reaction(
                zone_center=float(entry),
                side=side,
                reaction=rxn,
                move_pct=move_pct,
                price=float(exit_price),
            )
        # The strategy row is rendered from this cache. Refresh it with the
        # post-exit evidence so its Governor tier and sample count change on
        # the next dashboard snapshot, not only after another entry.
        self._governor_last[key] = verdict
        self.governor.record_warning(verdict)
        try:
            self._governor_persist()
        except Exception:
            pass
        ENGINE.dash_logger.info(
            f"🧭 [GOVERNOR] {verdict.cell} n={verdict.trades} "
            f"WR={verdict.wr:.1f}% avgR={verdict.avg_r:+.2f} "
            f"-> L{verdict.level} cap {verdict.leverage:.0f}x")

    async def _on_slot_closed(self, slot, reason: str) -> None:
        """Record Governor evidence only after the base close was confirmed."""
        # Cancel any unfilled ladder rungs for this slot.
        if getattr(slot, "slot_no", None) is not None:
            try:
                cancelled = await self._cancel_ladder_rungs(int(slot.slot_no))
                if cancelled:
                    ENGINE.dash_logger.info(
                        f"🪜 [LADDER CANCEL] SLOT-{slot.slot_no:02d}: cancelled "
                        f"{cancelled} unfilled rung(s) on close ({reason}).")
            except Exception:
                pass
        if getattr(slot, "occupied", False) and getattr(slot, "active_strat_key", None):
            try:
                self._governor_record(slot, self.current_price, reason)
            except Exception as exc:
                ENGINE.logger.debug(f"governor record failed: {exc}")

    # ------------------------------------------------------------------
    # Shared slot book: every slot can host a long or a short, one side only
    # ------------------------------------------------------------------
    # ---- timeframe-scaled stops (live and replay share this path) ----------
    def _tf_atr_ref(self, strat_key: str, slot) -> float:
        tf = self._strategy_timeframe(strat_key)
        frames = {
            "5m": getattr(self, "cached_df_5m_24h", None),
            "15m": getattr(self, "_live_df_15m", None),
            "1h": getattr(self, "cached_df_1h", None),
            "4h": getattr(self, "cached_df_4h", None),
            "1d": getattr(self, "cached_df_1d", None),
        }
        df = frames.get(tf)
        ref = 0.0
        if df is not None and len(df) >= 16:
            # Recomputing ATR over the whole cumulative frame on every bar is
            # O(n^2) across a one-year replay. The frame only grows when a new
            # candle completes, so memoise the ATR-14 by (tf, length).
            cache = getattr(self, "_atr_ref_cache", None)
            if cache is None:
                cache = {}
                self._atr_ref_cache = cache
            key = (tf, len(df))
            cached = cache.get(key)
            if cached is not None:
                ref = cached
            else:
                d = df.iloc[:-1] if len(df) > 1 else df
                # Only the tail matters for the last ATR value; cap the window
                # so the cost is constant regardless of history length.
                tail = d.iloc[-64:] if len(d) > 64 else d
                prev_close = tail["close"].shift(1)
                tr = pd.concat([
                    tail["high"] - tail["low"],
                    (tail["high"] - prev_close).abs(),
                    (tail["low"] - prev_close).abs(),
                ], axis=1).max(axis=1)
                # Simple mean of the last 14 true ranges, matching the previous
                # rolling(14).mean() value at the final index.
                tr_tail = tr.tail(14)
                if len(tr_tail):
                    ref = float(tr_tail.mean())
                cache[key] = ref
        if ref <= 0:
            ref = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        # Never use a smaller reference than the slot's own class; this keeps
        # the 1x probe from taking a hair-thin stop in a 1d setup.
        return max(0.0, ref)

    def _beta_atr_source(self, strat_key: str) -> str:
        return {"1d": "1d", "4h": "4h", "1h": "1h",
                "15m": "15m", "5m": "5m"}.get(
                    self._strategy_timeframe(strat_key), "1h")

    # ------------------------------------------------------------------
    # Pre-entry ATR-based TP room check
    # ------------------------------------------------------------------
    def _beta_sl_dist(self, strat_key: str, slot, price: float) -> float:
        """ATR-scaled stop distance on the strategy's own timeframe."""
        atr_ref = self._tf_atr_ref(strat_key, slot)
        if atr_ref <= 0:
            atr_ref = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        mult = float(getattr(self, "sl_atr_mult_override", 0.0) or 0.0)
        if mult <= 0:
            mult = float(slot.sl_atr_mult if slot.sl_atr_mult and slot.sl_atr_mult > 0
                         else getattr(ENGINE, "MAX_SL_ATR_MULT", 1.35))
        safe = max(0.60, round(mult * atr_ref, 2))
        # Keep the stop at least one breathing-room ATR away from lookback high
        lookback = float(getattr(slot, "lookback_high", 0.0) or 0.0) or price
        safe = max(safe, max(0.60, 1.2 * atr_ref))
        # TP-room must use the same 5% minimum stop as the actual entry path.
        min_sl_pct = float(getattr(ENGINE, "ENTRY_MIN_SL_PCT", 0.05) or 0.0)
        return round(max(safe, float(price) * min_sl_pct), 2)

    def _beta_levels_between(self, low: float, high: float, levels) -> bool:
        """True when any level sits strictly inside (low, high)."""
        for lv in levels or ():
            try:
                lv = float(lv)
            except (TypeError, ValueError):
                continue
            if low < lv < high:
                return True
        return False

    def _beta_tp_room_ok(self, strat_key: str, slot, price: float,
                         side: str = "short") -> bool:
        """Block entry when an S/R level lies between entry and TP1.

        Stop = ATR(strategy TF) * mult. TP1 = entry +/- tp1_r * stop.
        For a short the path runs down, so a support between entry and TP1
        can reverse price before TP1. For a long the path runs up, so a
        resistance between entry and TP1 does the same. No clean room -> no
        entry.
        """
        if os.getenv("BETA_TP_ROOM_CHECK", "true").lower() not in (
                "1", "true", "yes", "on"):
            return True
        tp1_r = float(getattr(slot, "tp1_r", 1.5) or 1.5)
        sl_dist = self._beta_sl_dist(strat_key, slot, price)
        if sl_dist <= 0 or price <= 0:
            return True
        ctx = {"_tf": self._strategy_timeframe(strat_key)}
        srmap = self._slot_sr.get(ctx["_tf"], {}) or {}
        resistances = list(srmap.get("sr_resistances") or ())
        supports = list(srmap.get("sr_supports") or ())
        if side == "long":
            tp1 = round(price + tp1_r * sl_dist, 2)
            blocked = self._beta_levels_between(price, tp1, resistances)
        else:
            tp1 = round(price - tp1_r * sl_dist, 2)
            blocked = self._beta_levels_between(tp1, price, supports)
        if blocked:
            # Advisory only: the vote stack is the sole hard gate. A level
            # inside the TP1 path just means the first target may tag early;
            # BE at 0.2R still protects the position, so don't starve entries.
            ENGINE.dash_logger.info(
                f"⚠️ [{strat_key}] TP1 path crosses S/R ({side} "
                f"{price:.2f}->{tp1:.2f}); entering on vote approval.")
        return True

    def update_order_book_depth(self, bids, asks, mid: float = 0.0) -> None:
        """Keep the integer-grouped display ladder.

        The depth feed is pre-grouped to whole numbers, so it cannot supply a
        real spread. The true touch comes from the main loop's REST ticker
        fetch instead; this override is retained so the base remains the sole
        owner of the display ladder.
        """
        return super().update_order_book_depth(bids, asks, mid)

    def _spread_ok(self, price: float, side: str) -> bool:
        """Bid/ask spread check before entry.

        Require mark between best bid and best ask and the spread within a
        configurable ceiling so entries don't cross a wide, toxic book.
        Longs enter at bid, shorts at ask. Uses the true touch captured in
        ``update_order_book_depth``; falls back to the integer ladders only
        when no real touch is available.
        """
        if os.getenv("BETA_SPREAD_CHECK", "true").lower() not in (
                "1", "true", "yes", "on"):
            return True
        best_bid = float(getattr(self, "_book_best_bid", 0.0) or 0.0)
        best_ask = float(getattr(self, "_book_best_ask", 0.0) or 0.0)
        if best_bid <= 0 or best_ask <= 0 or best_ask <= best_bid:
            # No real touch available; the display ladder is integer-grouped
            # and would fake a wide spread, so skip rather than block on it.
            return True
        touch_age = ENGINE.time.time() - float(
            getattr(self, "_book_touch_ts", 0.0) or 0.0)
        if touch_age > 30.0:
            # Stale touch; skip rather than block a good entry on old data.
            return True
        mid = (best_bid + best_ask) / 2.0
        spread_pct = (best_ask - best_bid) / mid
        max_spread = float(os.getenv("BETA_MAX_SPREAD_PCT", "0.005"))
        if spread_pct > max_spread:
            ENGINE.dash_logger.info(
                f"🛑 [SPREAD BLOCK] spread {spread_pct*100:.3f}% > "
                f"{max_spread*100:.3f}% (bid {best_bid}, ask {best_ask})")
            return False
        return True

    # ------------------------------------------------------------------
    # TELEMETRY — per-trade indicator trace saved on trigger + close
    # ------------------------------------------------------------------
    # Every live/shadow entry snapshots the indicator state at the moment the
    # signal fires (``_telemetry_open``) and stores it in a per-slot cache.
    # While the trade is open the exit tick samples the same indicators into
    # a movement trace once per ``TELEMETRY_SAMPLE_SECS``; on close the full
    # record (entry snapshot + trace + outcome) is appended to a JSONL file so
    # the losing-trade pattern analysis has the entry state and the path it
    # travelled, not just the final R.
    _TELEMETRY_FIELDS = (
        "ts", "mode", "strategy", "side", "tf", "sr_level", "slot_no",
        "phase", "market_state", "price", "vwap_dist_pct", "rsi_1h",
        "macro_adx_1h", "macro_atr_1h", "atr_ref", "fng", "depth_imbalance",
        "depth_thin_side", "bid_usd", "ask_usd", "entry", "sl", "sl_dist",
        "tp1", "tp2", "size", "notional", "leverage", "upnl_r", "mfe_r",
        "mae_r",
    )

    def _init_telemetry(self) -> None:
        self._telem_enabled = os.getenv(
            "TELEMETRY_ENABLED", "true").lower() in ("1", "true", "yes", "on")
        self._telem_dir = PKG_DIR / "data"
        self._telem_path = self._telem_dir / "trade_telemetry.jsonl"
        self._telem_samples: Dict[str, list] = {}
        self._telem_last_sample: Dict[str, float] = {}
        self._telem_saved = 0
        self._telem_sample_secs = float(os.getenv(
            "TELEMETRY_SAMPLE_SECS", "30"))

    def _telemetry_key(self, purpose: str, ident: Any) -> str:
        return f"{purpose}:{ident}"

    def _telemetry_indicator_snapshot(self, strat_key: str = "") -> dict:
        """Freeze the indicator state the signal/exit saw at this instant."""
        price = float(getattr(self, "current_price", 0.0) or 0.0)
        vwap = float(getattr(self, "rolling_vwap_24h", 0.0) or 0.0)
        vwap_dist = ((price / vwap - 1.0) * 100.0) if vwap > 0 else 0.0
        atr_ref = 0.0
        try:
            atr_ref = float(self._tf_atr_ref(strat_key, None)) if strat_key else 0.0
        except Exception:
            atr_ref = 0.0
        if atr_ref <= 0:
            atr_ref = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        return {
            "phase": str((self.phase_caps() or {}).get("phase", "")),
            "market_state": int(getattr(self, "market_state", 0) or 0),
            "price": round(price, 6),
            "vwap_dist_pct": round(vwap_dist, 4),
            "rsi_1h": round(float(getattr(self, "rsi_1h", 0.0) or 0.0), 3),
            "macro_adx_1h": round(
                float(getattr(self, "macro_adx_1h", 0.0) or 0.0), 3),
            "macro_atr_1h": round(
                float(getattr(self, "macro_atr_1h", 0.0) or 0.0), 4),
            "atr_ref": round(atr_ref, 4),
            "fng": getattr(self, "fng_value", None),
            "depth_imbalance": round(
                float(getattr(self, "depth_imbalance", 0.0) or 0.0), 4),
            "depth_thin_side": str(getattr(self, "depth_thin_side", "") or ""),
            "bid_usd": round(float(getattr(self, "depth_bid_usd", 0.0) or 0.0), 2),
            "ask_usd": round(float(getattr(self, "depth_ask_usd", 0.0) or 0.0), 2),
        }

    def _telemetry_open(self, purpose: str, ident: Any, **fields) -> None:
        """Save the entry snapshot when a trade/signal triggers."""
        if not self._telem_enabled:
            return
        key = self._telemetry_key(purpose, ident)
        strat_key = str(fields.get("strategy") or "")
        snap = self._telemetry_indicator_snapshot(strat_key)
        snap.update({"ts": float(ENGINE.time.time()),
                     "mode": str(fields.get("mode") or self._journal_mode),
                     **{k: fields[k] for k in fields if k not in snap}})
        self._telem_samples[key] = [snap]
        self._telem_last_sample[key] = snap["ts"]
        # Persist the entry snapshot immediately. A crash/restart while the
        # trade is still open would otherwise lose the trigger state; the
        # close record later carries the movement trace and outcome.
        try:
            self._telemetry_write({**snap, "event": "open"})
        except Exception as exc:
            ENGINE.logger.debug(f"telemetry open write failed: {exc}")
        ENGINE.dash_logger.info(
            f"🗒️  [TELEMETRY] {purpose} {ident} {strat_key or '-'} "
            f"{fields.get('side', '')} captured @ ${snap['price']:.2f}")

    def _telemetry_sample(self, purpose: str, ident: Any,
                          upnl_r: float = 0.0) -> None:
        """Append an intermediate indicator point while the trade is open."""
        if not self._telem_enabled:
            return
        key = self._telemetry_key(purpose, ident)
        trace = self._telem_samples.get(key)
        if not trace:
            return
        now = float(ENGINE.time.time())
        if now - self._telem_last_sample.get(key, 0.0) < self._telem_sample_secs:
            return
        self._telem_last_sample[key] = now
        first = trace[0]
        snap = self._telemetry_indicator_snapshot(str(first.get("strategy") or ""))
        snap.update({"ts": now, "mode": first.get("mode"),
                     "strategy": first.get("strategy"),
                     "side": first.get("side"), "tf": first.get("tf"),
                     "sr_level": first.get("sr_level"),
                     "slot_no": first.get("slot_no"),
                     "entry": first.get("entry"), "sl": first.get("sl"),
                     "sl_dist": first.get("sl_dist"), "upnl_r": round(upnl_r, 4)})
        trace.append(snap)

    def _telemetry_write(self, record: dict) -> None:
        """Append one JSONL record to the telemetry file.

        The file is rotated once it grows past ``TELEMETRY_MAX_MB`` (default
        256MB) so a long live/shadow session can never fill the disk. The
        previous file is kept as ``.1`` for one-generation history.
        """
        if not self._telem_dir.exists():
            self._telem_dir.mkdir(parents=True, exist_ok=True)
        try:
            limit = float(os.getenv("TELEMETRY_MAX_MB", "256")) * 1024 * 1024
            if (limit > 0 and self._telem_path.exists()
                    and self._telem_path.stat().st_size > limit):
                backup = self._telem_path.with_suffix(".jsonl.1")
                try:
                    if backup.exists():
                        backup.unlink()
                    self._telem_path.replace(backup)
                except OSError:
                    self._telem_path.write_text("", encoding="utf-8")
        except OSError:
            pass
        with self._telem_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")

    def _telemetry_close(self, purpose: str, ident: Any, **fields) -> None:
        """Write the entry snapshot + movement trace + outcome to disk."""
        if not self._telem_enabled:
            return
        key = self._telemetry_key(purpose, ident)
        trace = self._telem_samples.pop(key, None)
        self._telem_last_sample.pop(key, None)
        if not trace:
            return
        record = dict(trace[0])
        record.update(fields)
        record["trace"] = trace[1:]
        record["samples"] = len(trace)
        record["event"] = "close"
        try:
            self._telemetry_write(record)
            self._telem_saved += 1
        except Exception as exc:
            ENGINE.logger.debug(f"telemetry write failed: {exc}")

    def _telemetry_slot_r(self, slot: Any, price: float) -> float:
        try:
            dist = float(getattr(slot, "sl_dist", 0.0) or 0.0)
            entry = float(getattr(slot, "entry_price", 0.0) or 0.0)
            if dist <= 0 or entry <= 0:
                return 0.0
            if getattr(slot, "is_long", False) or str(
                    getattr(slot, "direction", "")).lower() == "long":
                return (price - entry) / dist
            return (entry - price) / dist
        except Exception:
            return 0.0

    # ------------------------------------------------------------------
    # SHADOW BOOK — free-learning simulator (bypasses every rule)
    # ------------------------------------------------------------------
    # Shadow trades never touch a physical slot, never hit the exchange, and
    # never obey the Governor, votes, VWAP gate, spread or TP-room checks.
    # They simply record what each strategy's raw signal did so the data
    # cleaner and Governor can learn from it. Up to SHADOW_MAX_POSITIONS
    # (default 500) can run simultaneously in the background.
    def _init_shadow_book(self) -> None:
        self._shadow_positions: Dict[int, dict] = {}
        self._shadow_seq = 0
        self._shadow_last_entry: Dict[str, float] = {}
        self._shadow_closed = 0
        self._shadow_wins = 0
        self._shadow_max = max(1, int(float(os.getenv(
            "SHADOW_MAX_POSITIONS", "500"))))
        self._shadow_notional_pct = float(os.getenv(
            "SHADOW_NOTIONAL_PCT", "0.02"))
        self._shadow_reentry_secs = float(os.getenv(
            "SHADOW_REENTRY_SECS", "300"))

    def _shadow_counts(self) -> tuple[int, int]:
        longs = sum(1 for pos in self._shadow_positions.values()
                    if pos["side"] == "long")
        return longs, len(self._shadow_positions) - longs

    def _shadow_atr(self, strat_key: str) -> float:
        try:
            atr_ref = self._tf_atr_ref(strat_key, None)
        except Exception:
            atr_ref = 0.0
        if atr_ref <= 0:
            atr_ref = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        return atr_ref

    async def set_copier_shadow_test_mode(self, enabled: bool) -> dict:
        """Route one shadow signal at a time to testnet without changing live mode."""
        enabled = bool(enabled)
        if enabled == bool(self.copier_shadow_test_mode):
            state = "enabled" if enabled else "disabled"
            return {"status": "ok", "message": f"Testnet shadow copier is already {state}."}
        if not enabled:
            if self._shadow_test_copy_id is not None:
                return {"status": "error",
                        "message": "Wait for the copied testnet shadow trade to close before disabling test mode."}
            previous = self._copier_test_previous_sandbox
            if previous is None:
                os.environ.pop("COPIER_TESTNET", None)
            else:
                os.environ["COPIER_TESTNET"] = previous
            self._copier_test_previous_sandbox = None
            self.copier_shadow_test_mode = False
            getattr(self, "_copier_setup_ready_users", set()).clear()
            return {"status": "ok", "message": "Testnet shadow copier disabled; live positions remain managed."}

        if not self.telegram or not self.telegram.enabled:
            return {"status": "error", "message": "Telegram copier registry is unavailable."}
        previous = os.getenv("COPIER_TESTNET")
        self._copier_test_previous_sandbox = previous
        os.environ["COPIER_TESTNET"] = "1"
        self.copier_shadow_test_mode = True
        getattr(self, "_copier_setup_ready_users", set()).clear()
        try:
            count = await self._prepare_active_copiers_for_signals()
            if count < 1:
                raise RuntimeError("no active copier seats with saved API keys")
        except Exception as exc:
            self.copier_shadow_test_mode = False
            if previous is None:
                os.environ.pop("COPIER_TESTNET", None)
            else:
                os.environ["COPIER_TESTNET"] = previous
            self._copier_test_previous_sandbox = None
            getattr(self, "_copier_setup_ready_users", set()).clear()
            return {"status": "error",
                    "message": f"Testnet copier preflight failed: {exc}"}
        self.copier_shadow_test_mode = True
        return {"status": "ok",
                "message": (f"Testnet shadow signal copy armed for {count} copier(s); "
                            f"one raw shadow signal at a time (may differ from live-entry "
                            f"filters), max "
                            f"{ENGINE.COPIER_SHADOW_TEST_CAP_USDT:g} USDT per entry. "
                            "Existing live positions remain managed; new live entries "
                            "and scale-ins are paused until test mode is disabled.")}

    def _queue_shadow_test_copy(self, pos: dict) -> None:
        if (not self.copier_shadow_test_mode
                or self._shadow_test_copy_id is not None):
            return
        self._shadow_test_copy_id = int(pos["id"])
        try:
            self._shadow_test_copy_task = asyncio.create_task(
                self._open_shadow_test_copy(pos))
        except RuntimeError:
            self._shadow_test_copy_id = None

    async def _open_shadow_test_copy(self, pos: dict) -> None:
        trade_id = f"shadow:{self.market}:{int(pos['id'])}"
        entry_side = "buy" if pos["side"] == "long" else "sell"
        stop_side = "sell" if pos["side"] == "long" else "buy"
        try:
            entry_id = f"shadow-entry-{int(pos['id'])}"
            await self._mirror_master_order(
                self.market, "market", entry_side, float(pos["size"]), None,
                {"reduceOnly": False},
                {"id": entry_id, "price": float(pos["entry"])},
                source_trade_id=trade_id)
            stop_id = f"shadow-stop-{int(pos['id'])}"
            await self._mirror_master_order(
                self.market, "market", stop_side, float(pos["size"]), None,
                {"reduceOnly": True, "stopLossPrice": float(pos["sl"])},
                {"id": stop_id, "price": float(pos["entry"])},
                source_trade_id=trade_id)
            from live.copier_wallet import CopierWallet
            open_count = sum(
                1 for user_id in self.telegram.load_user_registry()
                if any(row.get("trade_id") == trade_id
                       for row in CopierWallet().open_copier_positions(user_id)))
            if not open_count:
                raise RuntimeError("no testnet copier position was recorded")
            pos["testnet_copy_stop_id"] = stop_id
            self._shadow_test_copy_open = True
            ENGINE.dash_logger.info(
                f"🧪 [TESTNET COPY OPEN] shadow #{pos['id']} {pos['side']} "
                f"{pos['strategy']} at ${pos['entry']:.4f}; entry cap "
                f"${ENGINE.COPIER_SHADOW_TEST_CAP_USDT:g} USDT")
        except Exception as exc:
            self._shadow_test_copy_id = None
            self._shadow_test_copy_open = False
            ENGINE.logger.error("Testnet shadow copier entry failed: %s", exc)

    def _queue_shadow_test_exit(self, pos: dict, exit_price: float,
                                reason: str) -> None:
        if (not self.copier_shadow_test_mode or not self._shadow_test_copy_open
                or int(pos.get("id", -1)) != self._shadow_test_copy_id):
            return
        try:
            asyncio.create_task(self._close_shadow_test_copy(
                pos, float(exit_price), str(reason)))
        except RuntimeError:
            ENGINE.logger.error("No event loop for testnet shadow copier exit")

    async def _close_shadow_test_copy(self, pos: dict, exit_price: float,
                                      reason: str) -> None:
        trade_id = f"shadow:{self.market}:{int(pos['id'])}"
        try:
            stop_id = pos.get("testnet_copy_stop_id")
            if stop_id:
                await self._mirror_master_cancel(
                    str(stop_id), self.market, {"trigger": True})
            exit_side = "sell" if pos["side"] == "long" else "buy"
            await self._mirror_master_order(
                self.market, "market", exit_side, float(pos["size"]), None,
                {"reduceOnly": True},
                {"id": f"shadow-exit-{int(pos['id'])}-{time.time_ns()}",
                 "price": exit_price}, source_trade_id=trade_id)
            from live.copier_wallet import CopierWallet
            open_trades = [
                row for user_id in self.telegram.load_user_registry()
                for row in CopierWallet().open_copier_positions(user_id)
                if row.get("trade_id") == trade_id]
            if open_trades:
                raise RuntimeError("copier exit did not verify flat")
            ENGINE.dash_logger.info(
                f"🧪 [TESTNET COPY CLOSE] shadow #{pos['id']} {reason} "
                f"at ${exit_price:.4f}")
            self._shadow_test_copy_open = False
            self._shadow_test_copy_id = None
        except Exception as exc:
            ENGINE.logger.error("Testnet shadow copier exit failed: %s", exc)

    def _try_open_shadow(self, strat_key: str, side: str, sr_level: str,
                         tp1_r: float, tp2_r: float, price: float,
                         entry_type: str = "") -> None:
        """Open a rule-free shadow trade from a raw strategy signal."""
        if os.getenv("SHADOW_BOOK_ENABLED", "true").lower() not in (
                "1", "true", "yes", "on"):
            return
        if price <= 0:
            return
        if len(self._shadow_positions) >= self._shadow_max:
            return
        now = float(ENGINE.time.time())
        if now - self._shadow_last_entry.get(strat_key, 0.0) < self._shadow_reentry_secs:
            return
        atr_ref = self._shadow_atr(strat_key)
        sl_dist = max(0.60, round(1.2 * atr_ref, 2))
        notional = max(0.1 * price,
                       float(getattr(self, "account_equity", 0.0) or 0.0)
                       * self._shadow_notional_pct)
        size = max(0.1, round(notional / (price + 1e-9), 1))
        if side == "long":
            sl = round(price - sl_dist, 2)
            tp1 = round(price + tp1_r * sl_dist, 2)
            tp2 = round(price + tp2_r * sl_dist, 2)
        else:
            sl = round(price + sl_dist, 2)
            tp1 = round(price - tp1_r * sl_dist, 2)
            tp2 = round(price - tp2_r * sl_dist, 2)
        try:
            snap = self._indicator_snapshot(strat_key, price)
        except Exception:
            snap = {}
        try:
            fng_value, liq_value = self._market_context()
        except Exception:
            fng_value, liq_value = 0, "UNKNOWN"
        self._shadow_seq += 1
        self._shadow_positions[self._shadow_seq] = {
            "id": self._shadow_seq, "strategy": strat_key, "side": side,
            "sr_level": sr_level or "-", "tf": self._strategy_timeframe(strat_key),
            "entry": price, "size": size, "sl_dist": sl_dist,
            "sl": sl, "tp1": tp1, "tp2": tp2,
            "tp1_r": float(tp1_r), "tp2_r": float(tp2_r),
            "time_stop_min": float(getattr(
                self.strategy_pool.get(strat_key), "time_stop_min", 720.0) or 720.0),
            "entry_ts": now, "entry_type": entry_type,
            "phase": str(self.phase_caps().get("phase", "") or ""),
            "atr": float(snap.get("atr", 0.0) or 0.0),
            "rsi": float(snap.get("rsi", 0.0) or 0.0),
            "supertrend": float(snap.get("supertrend", 0.0) or 0.0),
            "volume": float(snap.get("volume", 0.0) or 0.0),
            "fng": int(fng_value or 0), "liquidation": str(liq_value or ""),
            "mfe_r": 0.0, "mae_r": 0.0,
        }
        self._queue_shadow_test_copy(self._shadow_positions[self._shadow_seq])
        self._shadow_last_entry[strat_key] = now
        try:
            self._telemetry_open(
                "shadow", int(self._shadow_seq),
                strategy=strat_key, side=side,
                tf=self._strategy_timeframe(strat_key),
                sr_level=sr_level or "-", slot_no=0,
                entry=price, sl=sl, sl_dist=sl_dist, tp1=tp1, tp2=tp2,
                size=size, notional=round(size * price, 2),
                leverage=1.0, mode="shadow",
                entry_type=str(entry_type or ""))
        except Exception as exc:
            ENGINE.logger.debug(f"shadow telemetry open failed: {exc}")
        ENGINE.dash_logger.info(
            f"👻 [SHADOW OPEN] #{self._shadow_seq} {strat_key} {side.upper()} "
            f"@ ${price:.2f} | SL ${sl:.2f} TP1 ${tp1:.2f} | "
            f"L/S/T {self._shadow_counts()[0]}/{self._shadow_counts()[1]}/"
            f"{len(self._shadow_positions)}")

    def _close_shadow(self, pos: dict, exit_price: float, reason: str) -> None:
        self._queue_shadow_test_exit(pos, exit_price, reason)
        entry = float(pos["entry"])
        size = float(pos["size"])
        dist = float(pos["sl_dist"])
        if pos["side"] == "long":
            gross = (exit_price - entry) * size
        else:
            gross = (entry - exit_price) * size
        fees = (entry * size * float(ENGINE.MAKER_FEE_PCT)
                + exit_price * size * float(ENGINE.TAKER_FEE_PCT))
        pnl = gross - fees
        self._shadow_closed += 1
        if pnl > 0:
            self._shadow_wins += 1
        try:
            self._journal_trade(
                strategy=pos["strategy"], side=pos["side"], tf=pos["tf"],
                sr_level=pos["sr_level"], entry=entry, exit_price=exit_price,
                size=size, sl_dist=dist, gross_usd=gross, fees_usd=fees,
                mfe_r=pos["mfe_r"], mae_r=pos["mae_r"], pnl_usd=pnl,
                exit_reason=reason, entry_ts=pos["entry_ts"],
                slot_no=None, mode="shadow",
                atr=float(pos.get("atr", 0.0) or 0.0),
                rsi=float(pos.get("rsi", 0.0) or 0.0),
                supertrend=float(pos.get("supertrend", 0.0) or 0.0),
                volume=float(pos.get("volume", 0.0) or 0.0),
                fng=int(pos.get("fng", 0) or 0),
                liquidation=str(pos.get("liquidation", "") or ""),
                entry_type=str(pos.get("entry_type", "") or ""),
                phase=str(pos.get("phase", "") or ""))
        except Exception as exc:
            ENGINE.logger.debug(f"shadow journal failed: {exc}")
        try:
            self._telemetry_close(
                "shadow", int(pos["id"]), exit=round(float(exit_price), 6),
                exit_reason=reason, pnl_usd=round(float(pnl), 4),
                fees_usd=round(float(fees), 4),
                reward_r=round(float(pnl / max(dist * size, 1e-9)), 4),
                mfe_r=round(float(pos.get("mfe_r", 0.0)), 4),
                mae_r=round(float(pos.get("mae_r", 0.0)), 4))
        except Exception as exc:
            ENGINE.logger.debug(f"shadow telemetry close failed: {exc}")
        # Record the shadow close as a price-reaction observation at the
        # entry zone so online reaction learning builds up while live
        # entries are gated / traffic-starved. Reaction log only -- never
        # the live Governor cells.
        try:
            if self._price_reaction is not None and entry > 0 and exit_price > 0:
                _move_pct = abs(exit_price - entry) / entry
            _side = str(pos.get("side", SUB_MARKET_SIDE) or SUB_MARKET_SIDE).lower()
            if _side == "short":
                _rxn = ("CONTINUE" if exit_price < entry * 0.997
                        else "BOUNCE" if exit_price > entry * 1.003 else "CHOP")
            else:
                _rxn = ("CONTINUE" if exit_price > entry * 1.003
                        else "BOUNCE" if exit_price < entry * 0.997 else "CHOP")
            self._price_reaction.record_reaction(
                zone_center=entry, side=_side, reaction=_rxn,
                move_pct=_move_pct, price=exit_price)
        except Exception:
            pass
        # Shadow outcomes never touch the live Governor cells. The shadow
        # journal is aggregated offline into the universal SR scenario, which
        # seeds fresh live cells as *priors*; live strategies then train on
        # their own live closes only. This keeps live sizing from overfitting
        # to rule-free shadow evidence.
        ENGINE.dash_logger.info(
            f"👻 [SHADOW CLOSE] #{pos['id']} {pos['strategy']} "
            f"{pos['side'].upper()} {reason} ${pnl:+.2f} "
            f"({pnl / max(dist * size, 1e-9):+.2f}R) | active "
            f"{len(self._shadow_positions) - 1}")

    def manage_shadow_exits(self, price: float) -> None:
        """Tick the rule-free shadow book; no Governor, no slot, no exchange."""
        if not self._shadow_positions or price <= 0:
            return
        now = float(ENGINE.time.time())
        for sid in list(self._shadow_positions):
            pos = self._shadow_positions.get(sid)
            if pos is None:
                continue
            entry = float(pos["entry"])
            dist = float(pos["sl_dist"])
            long = pos["side"] == "long"
            favorable = ((price - entry) if long else (entry - price)) / max(dist, 1e-9)
            decisive = ((price - entry) if long else (entry - price)) / max(entry, 1e-9) * 100.0
            pos["mfe_r"] = max(pos["mfe_r"], favorable)
            pos["mae_r"] = max(pos["mae_r"], -decisive / max(dist / entry * 100.0, 1e-9))
            hit_sl = price <= pos["sl"] if long else price >= pos["sl"]
            hit_tp1 = price >= pos["tp1"] if long else price <= pos["tp1"]
            hit_tp2 = price >= pos["tp2"] if long else price <= pos["tp2"]
            reason = ""
            exit_price = price
            if hit_sl:
                reason, exit_price = "SL", pos["sl"]
            elif hit_tp2:
                reason, exit_price = "TP2", pos["tp2"]
            elif hit_tp1:
                reason, exit_price = "TP1", pos["tp1"]
            elif (now - pos["entry_ts"]) / 60.0 >= pos.get("time_stop_min", 720.0):
                reason = "TIME_STOP"
            try:
                self._telemetry_sample("shadow", int(sid), favorable)
            except Exception:
                pass
            if reason:
                self._shadow_positions.pop(sid, None)
                self._close_shadow(pos, exit_price, reason)

    def _init_beta_exits(self) -> None:
        """Live exit policy: fixed params SL/TP geometry, no time-based cuts."""
        self._beta_short_early_exit_adv = float(
            os.getenv("BETA_SHORT_EARLY_EXIT_ADV_PCT", "999.0"))
        self._beta_short_early_exit_mins = float(
            os.getenv("BETA_SHORT_EARLY_EXIT_MINS", "0"))
        self.time_stops_enabled = os.getenv(
            "TIME_STOPS_ENABLED", "false").strip().lower() in (
                "1", "true", "yes", "on")
        self.entry_fixed_sl_pct = _resolve_fixed_sl_pct(
            getattr(self, "_governor_config", None))
        # Fixed geometry replaces the legacy 10x-ATR stop that could widen a
        # MAIN stop far beyond the operator's 5% setting.
        self.sl_atr_exact = False
        self.sl_atr_mult_override = 0.0
        self.sl_atr_source = "1h"
        # The legacy 30-min adverse cut read this module global directly.
        ENGINE.SHORT_EARLY_EXIT_ADV_PCT = 999.0
        ENGINE.SHORT_EARLY_EXIT_MINS = 0.0
        ENGINE.TIME_STOPS_ENABLED = self.time_stops_enabled

    def _time_stops_active(self) -> bool:
        return bool(getattr(self, "time_stops_enabled", False))

    @staticmethod
    def _fixed_stop_target(entry: float, side: str, pct: float) -> float:
        entry = float(entry or 0.0)
        pct = float(pct or 0.0)
        if entry <= 0 or pct <= 0:
            return 0.0
        sign = -1.0 if str(side or "").lower() == "long" else 1.0
        return round(entry * (1.0 + sign * pct / 100.0), 8)

    async def _enforce_fixed_stops(self) -> None:
        """Tighten legacy/wide stops to the fixed live SL percentage."""
        pct = max(0.0, float(getattr(self, "entry_fixed_sl_pct", 0.0) or 0.0))
        if pct <= 0:
            return
        main_changed = False
        for slot in list(self.slots.values()):
            if not getattr(slot, "occupied", False):
                continue
            if bool(getattr(slot, "tp1_hit", False)):
                continue
            entry = float(getattr(slot, "entry_price", 0.0) or 0.0)
            current_sl = float(getattr(slot, "sl_price", 0.0) or 0.0)
            side = str(getattr(slot, "direction", "short") or "short").lower()
            target = self._fixed_stop_target(entry, side, pct)
            if entry <= 0 or current_sl <= 0 or target <= 0:
                continue
            protected = (current_sl <= entry) if side != "long" else (
                current_sl >= entry)
            if protected:
                continue
            wider = current_sl > target if side != "long" else current_sl < target
            if not wider:
                continue
            old_state = {
                "sl_price": current_sl,
                "sl_dist": float(getattr(slot, "sl_dist", 0.0) or 0.0),
                "tp1_price": float(getattr(slot, "tp1_price", 0.0) or 0.0),
                "tp2_price": float(getattr(slot, "tp2_price", 0.0) or 0.0),
            }
            new_dist = abs(target - entry)
            slot.sl_price = round(target, 2)
            slot.sl_dist = round(new_dist, 2)
            sign = 1.0 if side == "long" else -1.0
            tp1_r = float(getattr(slot, "tp1_r", 1.0) or 1.0)
            tp2_r = float(getattr(slot, "tp2_r", 1.5) or 1.5)
            slot.tp1_price = round(entry + sign * tp1_r * new_dist, 2)
            slot.tp2_price = round(entry + sign * tp2_r * new_dist, 2)
            slot.be_active = False
            await self.arm_slot_exchange_stop(slot)
            armed = (bool(getattr(self, "dry_run", False))
                     or bool(getattr(slot, "stop_order_id", None))
                     or bool(getattr(ENGINE, "MASTER_STOP_ONLY", False)))
            if not armed:
                for attr, value in old_state.items():
                    setattr(slot, attr, value)
                dash_logger.warning(
                    "[SL FIX] SLOT-%02d re-arm failed; keeping old geometry for retry",
                    int(getattr(slot, "slot_no", 0) or 0))
                continue
            main_changed = True
            dash_logger.info(
                "[SL FIX] SLOT-%02d %s SL %.6g -> %.6g (fixed %.2f%%)",
                int(getattr(slot, "slot_no", 0) or 0), side,
                current_sl, slot.sl_price, pct)
        if main_changed:
            self.save_statistics()

        for slot_no, slot in list(self.sub_market_slots.items()):
            if slot.get("status") != "open" or slot.get("paper"):
                continue
            entry = float(slot.get("entry_price", 0.0) or 0.0)
            current_sl = float(slot.get("sl_price", 0.0) or 0.0)
            side = str(slot.get("side", SUB_MARKET_SIDE)
                       or SUB_MARKET_SIDE).lower()
            target = self._fixed_stop_target(entry, side, pct)
            if entry <= 0 or current_sl <= 0 or target <= 0:
                continue
            protected = (0 < current_sl <= entry) if side != "long" else (
                current_sl >= entry)
            if protected:
                continue
            wider = current_sl > target if side != "long" else current_sl < target
            if not wider:
                continue
            old_state = {
                "sl_price": current_sl,
                "sl_pct": float(slot.get("sl_pct", 0.0) or 0.0),
                "risk_per_unit": float(slot.get("risk_per_unit", 0.0) or 0.0),
                "be_active": bool(slot.get("be_active", False)),
            }
            slot["sl_price"] = round(target, 8)
            slot["sl_pct"] = pct
            slot["risk_per_unit"] = round(abs(target - entry), 8)
            slot["be_active"] = False
            armed = await self._arm_sub_market_stop(slot_no)
            if not armed:
                slot.update(old_state)
                self._save_sub_market_slots()
                dash_logger.warning(
                    "[SL FIX] %s re-arm failed; keeping old geometry for retry",
                    self._sub_slot_name(slot_no))
                continue
            dash_logger.info(
                "[SL FIX] %s %s SL %.6g -> %.6g (fixed %.2f%%)",
                self._sub_slot_name(slot_no), side, current_sl,
                slot["sl_price"], pct)

    def _beta_short_early_exit(self, slot, tick_price: float,
                               elapsed_mins: float) -> bool:
        adv = float(getattr(self, "_beta_short_early_exit_adv", 999.0))
        mins = float(getattr(self, "_beta_short_early_exit_mins", 0.0))
        if mins <= 0 or adv >= 999.0:
            return False
        return (elapsed_mins <= mins and slot.entry_price > 0
                and tick_price >= slot.entry_price * (1.0 + adv / 100.0))

    def _init_shared_slots(self) -> None:
        """Every slot is a shared book slot: long or short may occupy it.

        Pure hedge mode: the legacy dedicated LONG_ONLY slot is dissolved and
        its budget/leverage folded into the shared book, so every slot can
        host either direction. The base engine is cleared of any long overlay.
        """
        self._shared_slot_book = True
        self.long_bull_active = False
        dual_layout = os.getenv("SLOT_LAYOUT", "dual").strip().lower() in (
            "dual", "2slot", "2-slot", "2")
        for slot_no, slot in list(self.slots.items()):
            if getattr(slot, "reserved_for", None) == "LONG_ONLY" and not dual_layout:
                self.slots.pop(slot_no, None)

    def slot_notional_limit(self) -> float:
        """Hard cap: one slot may never exceed 1/5 of the 5x notional book."""
        equity = max(0.0, float(self.account_equity))
        return min(super().slot_notional_limit(), equity)

    def portfolio_notional_limit(self) -> float:
        """Hard cap: the five shared slots may hold at most 5x equity notional."""
        equity = max(0.0, float(self.account_equity))
        return min(super().portfolio_notional_limit(), equity * float(self.base_leverage))

    # ---- Hedge-mode overrides: no cross-side exclusivity -------------------
    def long_short_conflict(self, direction: str) -> bool:
        """Pure hedge mode: a long and a short may coexist in separate slots."""
        return False

    def has_open_short(self) -> bool:
        return any(s.occupied for s in self.slots.values())

    def has_open_long(self) -> bool:
        return any(str(getattr(s, "direction", "")).lower() == "long"
                   for s in self.slots.values() if s.occupied)

    @staticmethod
    def is_long_slot(slot) -> bool:
        return False

    def _slot_reserved_opposite(self, slot, direction: str) -> bool:
        """Respect LONG_ONLY / SHORT_ONLY reservations for slot routing.

        The live book keeps ``is_long_slot`` at False because the base engine
        also uses it for the legacy long_bull overlay (close/stop/dashboard
        paths). Slot routing must still honour the dedicated sides, so read
        ``reserved_for`` directly here.
        """
        reserved = getattr(slot, "reserved_for", None)
        if direction == "long":
            return reserved == "SHORT_ONLY"
        if direction == "short":
            return reserved == "LONG_ONLY"
        return bool(reserved)

    def short_slots(self):
        return list(self.slots.values())

    def _governor_record_persist(self) -> None:
        self._governor_persist()

    def _strategy_signal(self, plugin, key, df_1m, df_5m, df_15m,
                         current_price, lookback_high, strict, relaxed,
                         builtin_triggers) -> Any:
        """Call the plugin's S/R-aware entry point when it provides one."""
        ctx = self._plugin_context(df_1m, current_price, lookback_high,
                                   strict, relaxed, builtin_triggers)
        profile = self.strategy_pool[key]
        ctx["profile_proximity"] = float(profile.proximity_pct)
        ctx["_tf"] = self._strategy_timeframe(key)
        evaluator = getattr(plugin, "evaluate_sr", None)
        if evaluator is not None:
            signal = evaluator(df_1m, df_5m, df_15m, ctx)
        else:
            signal = plugin.evaluate(df_1m, df_5m, df_15m, ctx)
        # Persist the reading on every evaluation. The shadow feed calls this
        # for every enabled strategy each cycle, so the desk's PROX column
        # stays live even when the full entry loop returns early.
        try:
            profile.proximity_pct = float(signal.proximity_pct)
        except Exception:
            pass
        return signal

    # ------------------------------------------------------------------
    # ENTRY AGENT — signal validation, spread check, slot selection,
    #               allocate_and_enter dispatch (hedge mode: long+short)
    # ------------------------------------------------------------------
    def _independent_entry_keys(self) -> set[str]:
        """PRICE_REACTION is the standalone fixed-trust entry signal."""
        return {"PRICE_REACTION"}

    def _plugin_triggers(self, df_1m, df_5m, df_15m, triggers,
                         current_price, lookback_high, strict, relaxed):
        """Dispatch plugin signals for the side(s) PARAMS permits.

        Shadow research is intentionally separate: ``_feed_shadow_book`` and
        ``_try_open_shadow`` still record raw LONG and SHORT signals. The live
        and paper MAIN slots accept only SHORT (default), LONG, or BOTH,
        according to the operator's ``direction_mode`` setting.
        """
        # Strategy trigger + funnel are the timing layer. Traffic owns
        # permission; while the funnel is unconfirmed the desk is in WAIT.
        # PRICE_REACTION is an independent zone-touch signal and is evaluated
        # even when the funnel is unconfirmed.
        base_triggers = super()._plugin_triggers(
            df_1m, df_5m, df_15m, triggers, current_price, lookback_high,
            strict, relaxed)
        long_strict = bool(getattr(self, "funnel_pass_strict_long", False))
        long_relaxed = bool(getattr(self, "funnel_pass_relaxed_long", False))
        mode = self._direction_mode()
        fresh: list[str] = []
        builtin = set(triggers)
        for key, plugin in list(self._enabled_plugins()):
            profile = self.strategy_pool[key]
            if profile.in_position:
                continue
            is_price_reaction = str(key).upper() == "PRICE_REACTION"
            if (not (strict or relaxed) and not (long_strict or long_relaxed)
                    and not is_price_reaction):
                continue
            signal = self._strategy_signal(plugin, key, df_1m, df_5m, df_15m,
                                           current_price, lookback_high,
                                           strict, relaxed, builtin)
            profile.proximity_pct = float(signal.proximity_pct)
            # The strategy trigger is the timing layer. Desirability and S/R
            # labels are advisory; traffic already owns entry permission.
            if not signal.trigger:
                continue
            sr_level = str(getattr(signal, "sr_level", "") or "")
            side = str(getattr(signal, "side", "short") or "short").lower()
            if side not in ("long", "short") or not self._side_allowed(side):
                ENGINE.logger.debug(
                    "MAIN direction_mode=%s ignored signal: %s side=%s",
                    mode, key, side)
                continue
            # Price reaction must align with trend: shorts only in a bearish
            # directional regime, longs only in a bullish regime. This keeps
            # zone-touch entries from trading against the aggregate trend.
            if is_price_reaction:
                regime = self.directional_regime()
                state = regime.get("state", "neutral")
                if side == "short" and state != "short":
                    ENGINE.logger.debug(
                        "MAIN price_reaction blocked: short zone touch but "
                        "regime=%s (not bearish)", state)
                    continue
                if side == "long" and state != "long":
                    ENGINE.logger.debug(
                        "MAIN price_reaction blocked: long zone touch but "
                        "regime=%s (not bullish)", state)
                    continue
            side_funnel_ok = ((strict or relaxed) if side == "short"
                              else (long_strict or long_relaxed))
            if not side_funnel_ok and not is_price_reaction:
                continue
            desirability = float(getattr(signal, "desirability", 0.0) or 0.0)
            self._strat_entry_meta[key] = {"tf": self._strategy_timeframe(key),
                                           "sr": sr_level,
                                           "side": side,
                                           "desirability": desirability,
                                           "traffic_eligible": True,
                                           "entry_type": str(getattr(signal, "entry_type", "") or "")}
            self.strategy_pool[key].desirability = desirability
            if key not in fresh:
                fresh.append(key)
        ordered = [key for key in base_triggers if key in fresh]
        for key in fresh:
            if key not in ordered:
                ordered.append(key)
        return ordered

    # ------------------------------------------------------------------
    # EXIT AGENT — SL/TP/BE/trailing, close_slot, manage_slot_exits
    # ------------------------------------------------------------------
    async def manage_slot_exits(self, price: float):
        """Run the base exit loop but suppress the legacy early-exit cut.

        The rule-free shadow book is ticked here too: it is independent of the
        physical slots, so it needs its own exit pass on every price tick.
        """
        # Daily profit guard: rest for remaining UTC hours, resume next day.
        self._daily_pnl_rest_reset_if_new_day()
        if getattr(self, "daily_pnl_rest", False):
            # Daily target reached: block NEW entries only. Never force-close
            # open trades early — tighten in-profit stops and let winners run.
            try:
                self._preserve_profit_stops_daily_pnl()
            except Exception:
                pass
        await self._enforce_fixed_stops()
        ENGINE.TIME_STOPS_ENABLED = self._time_stops_active()
        ENGINE.SHORT_EARLY_EXIT_ADV_PCT = 999.0
        try:
            self.manage_shadow_exits(price)
        except Exception as exc:
            ENGINE.logger.debug(f"shadow exit tick failed: {exc}")
        # TELEMETRY: sample the indicator path of every open live slot.
        for slot in list(self.slots.values()):
            if not slot.occupied:
                continue
            try:
                self._telemetry_sample(
                    "live", int(getattr(slot, "slot_no", 0) or 0),
                    self._telemetry_slot_r(slot, price))
            except Exception:
                pass
        return await super().manage_slot_exits(price)

    def evaluate_and_route_signals(self, df_1m, df_5m, df_15m):
        try:
            self._reload_governor_config()
        except Exception as exc:
            ENGINE.logger.debug(f"governor config reload failed: {exc}")
        try:
            self._refresh_tf_sr(df_15m)
        except Exception as exc:
            ENGINE.logger.debug(f"sr refresh failed: {exc}")
        # Refresh plugin proximity and raw signal availability before the base
        # engine applies macro/funnel early returns. This keeps the desk honest:
        # it shows what can trigger in the current phase, even while entries
        # are temporarily blocked by a funnel or directional gate.
        try:
            ref = getattr(self, "cached_df_1h", None)
            lookback_high = (float(ref["high"].tail(24).max())
                             if ref is not None and len(ref) else float(self.current_price))
            self._refresh_plugin_signal_state(
                df_1m, df_5m, df_15m, float(self.current_price),
                lookback_high, bool(getattr(self, "funnel_pass_strict", False)),
                bool(getattr(self, "funnel_pass_relaxed", False)))
        except Exception as exc:
            ENGINE.logger.debug(f"plugin proximity refresh failed: {exc}")
        try:
            self._maybe_clean_learning()
        except Exception as exc:
            ENGINE.logger.debug(f"sr refresh failed: {exc}")
        try:
            self._feed_shadow_book(df_1m, df_5m, df_15m)
        except Exception as exc:
            ENGINE.logger.debug(f"shadow feed failed: {exc}")
        return super().evaluate_and_route_signals(df_1m, df_5m, df_15m)

    def _feed_shadow_book(self, df_1m, df_5m, df_15m) -> None:
        """Open rule-free shadow trades from every enabled strategy signal.

        This runs independently of the live dispatch: filters, gates, votes,
        cooldowns, slot occupancy and the Governor are all irrelevant. Every
        fresh raw signal becomes a shadow position until the 500-position cap.
        """
        if os.getenv("SHADOW_BOOK_ENABLED", "true").lower() not in (
                "1", "true", "yes", "on"):
            return
        price = float(self.current_price or 0.0)
        if price <= 0:
            return
        lookback_high = best = 0.0
        df = getattr(self, "cached_df_1h", None)
        if df is not None and len(df):
            try:
                best = float(df["high"].tail(24).max())
            except Exception:
                best = 0.0
        lookback_high = best or price
        strict = bool(getattr(self, "funnel_pass_strict", False))
        relaxed = bool(getattr(self, "funnel_pass_relaxed", False))
        for key, plugin in list(self._shadow_plugins()):
            profile = self.strategy_pool[key]
            try:
                signal = self._strategy_signal(
                    plugin, key, df_1m, df_5m, df_15m, price,
                    lookback_high, strict, relaxed, set())
            except Exception as exc:
                ENGINE.logger.debug(f"shadow signal {key} failed: {exc}")
                continue
            if not signal.trigger or signal.desirability <= 0.0:
                continue
            side = str(getattr(signal, "side", "short") or "short").lower()
            sr_level = str(getattr(signal, "sr_level", "") or "")
            entry_type = str(getattr(signal, "entry_type", "") or "")
            self._try_open_shadow(
                key, side, sr_level, float(profile.tp1_r),
                float(profile.tp2_r), price, entry_type=entry_type)

    # ------------------------------------------------------------------
    # Traffic-light phase sequence (RED -> ORANGE -> GREEN)
    # ------------------------------------------------------------------
    @staticmethod
    def _normalized_phase(phase: str) -> str:
        value = str(phase or "").strip().upper().replace("_", " ")
        if value in ("BEAR", "BEARISH"):
            return "BEAR"
        if value in ("WEAK BEAR", "WEAKBEAR", "WEAK BEARISH"):
            return "WEAK BEAR"
        if value in ("WEAK BULL", "WEAKBULL", "WEAK BULLISH"):
            return "WEAK BULL"
        if value in ("BULL", "BULLISH"):
            return "BULL"
        if value in ("CONSOLIDATION", "CONSOLIDATE", "RANGE", "RANGING"):
            return "CONSOLIDATION"
        return "NEUTRAL"

    @staticmethod
    def _traffic_kdj_fields(kdj: dict | None) -> dict:
        """Flatten a KDJ context into traffic-light trace and snapshot fields."""
        context = dict(kdj or {})

        def finite(key: str):
            try:
                value = float(context.get(key))
            except (TypeError, ValueError):
                return None
            return value if math.isfinite(value) else None

        return {
            "kdj_state": str(context.get("state") or "NO_DATA"),
            "kdj_j": finite("j"),
            "kdj_prev_j": finite("prev_j"),
            "kdj_slope": finite("slope"),
            "kdj_trigger": bool(context.get("trigger", False)),
            "kdj_proximity": finite("proximity"),
            "kdj_continuation": bool(context.get("continuation", False)),
            "kdj_exhaustion": bool(context.get("exhaustion", False)),
            "kdj_bars": int(context.get("bars", 0) or 0),
        }

    @classmethod
    def _traffic_kdj_evidence(cls, kdj: dict | None) -> str:
        """Human-readable KDJ evidence attached to the lamp reason."""
        fields = cls._traffic_kdj_fields(kdj)
        state = fields["kdj_state"]
        if state == "NO_DATA" or fields["kdj_j"] is None:
            return "KDJ unavailable"
        j_value = float(fields["kdj_j"])
        slope = float(fields["kdj_slope"] or 0.0)
        direction = "falling" if slope < -0.25 else (
            "rising" if slope > 0.25 else "flat")
        detail = {
            "BEAR_EXHAUSTION": "bear exhaustion",
            "PEAK_ROLLOVER": "peak rollover / continuation",
            "BEAR_CONTINUATION": "bear continuation",
            "BULL_PRESSURE": "bull pressure",
            "NEUTRAL": "no continuation edge",
        }.get(state, state.lower().replace("_", " "))
        return f"KDJ J {j_value:.1f} {direction} ({detail})"


    @staticmethod
    def _traffic_atr_spike_fields(atr_spike: dict | None) -> dict:
        """Flatten a 15m ATR-spike context into traffic-light trace fields."""
        context = dict(atr_spike or {})

        def finite(key: str):
            try:
                value = float(context.get(key))
            except (TypeError, ValueError):
                return None
            return value if math.isfinite(value) else None

        return {
            "atr_state": str(context.get("state") or "NO_DATA"),
            "atr_atr": finite("atr"),
            "atr_atr_pct": finite("atr_pct"),
            "atr_atr_avg": finite("atr_avg"),
            "atr_spike": bool(context.get("spike", False)),
            "atr_direction": str(context.get("direction") or "neutral"),
            "atr_magnitude": finite("magnitude"),
            "atr_slope_pct": finite("slope_pct"),
            "atr_slope_stiff": bool(context.get("slope_stiff", False)),
            "atr_close": finite("close"),
            "atr_open": finite("open"),
            "atr_bars": int(context.get("bars", 0) or 0),
        }

    @classmethod
    def _traffic_atr_spike_evidence(cls, atr_spike: dict | None) -> str:
        """Human-readable ATR-spike evidence attached to the lamp reason."""
        fields = cls._traffic_atr_spike_fields(atr_spike)
        state = fields["atr_state"]
        if state == "NO_DATA" or fields["atr_atr"] is None:
            return "ATR unavailable"
        atr_val = float(fields["atr_atr"])
        atr_pct = float(fields["atr_atr_pct"] or 0.0)
        magnitude = float(fields["atr_magnitude"] or 1.0)
        direction = str(fields["atr_direction"] or "neutral")
        spike = bool(fields["atr_spike"])
        detail = {
            "ATR_SPIKE": "large 15m move",
            "ATR_ELEVATED": "elevated 15m volatility",
            "ATR_NORMAL": "normal 15m volatility",
        }.get(state, state.lower().replace("_", " "))
        tag = "SPIKE" if spike else "watch"
        return f"ATR {atr_val:.6f} ({atr_pct:.2f}%) {magnitude:.2f}x avg {direction} {tag} ({detail})"

    @staticmethod
    def _traffic_kdj_from_info(info: dict | None) -> dict:
        """Rebuild the KDJ context stored on a SUB scan row."""
        row = info if isinstance(info, dict) else {}
        return {
            "state": row.get("kdj_state") or "NO_DATA",
            "j": row.get("kdj_j"),
            "prev_j": row.get("kdj_prev_j"),
            "slope": row.get("kdj_slope"),
            "trigger": row.get("kdj_trigger", False),
            "proximity": row.get("kdj_proximity", -100.0),
            "continuation": row.get("kdj_continuation", False),
            "exhaustion": row.get("kdj_exhaustion", False),
            "bars": row.get("kdj_bars", 0),
        }

    @staticmethod
    def _traffic_atr_spike_from_info(info: dict | None) -> dict:
        """Rebuild the causal 15m ATR-spike context stored on a SUB row."""
        row = info if isinstance(info, dict) else {}
        return {
            "state": row.get("atr_state") or "NO_DATA",
            "atr": row.get("atr_atr"),
            "atr_pct": row.get("atr_atr_pct"),
            "atr_avg": row.get("atr_atr_avg"),
            "spike": bool(row.get("atr_spike", False)),
            "direction": row.get("atr_direction", "neutral"),
            "magnitude": row.get("atr_magnitude"),
            "slope_pct": row.get("atr_slope_pct"),
            "slope_stiff": bool(row.get("atr_slope_stiff", False)),
            "close": row.get("atr_close"),
            "open": row.get("atr_open"),
            "bars": int(row.get("atr_bars", 0) or 0),
        }

    @staticmethod
    def _traffic_info_fields(traffic: dict | None) -> dict:
        """Fields copied from a traffic-light state onto a SUB scan row."""
        state = dict(traffic or {})
        return {
            "traffic_light": state.get("light", "RED"),
            "traffic_sequence_met": bool(state.get("sequence_met", False)),
            "traffic_permission_allowed": bool(
                state.get("permission_allowed", False)),
            "traffic_entry_allowed": bool(state.get("entry_allowed", False)),
            "traffic_scale_allowed": bool(state.get("scale_allowed", False)),
            "traffic_reason": str(state.get("reason", "") or ""),
            "traffic_transition": str(state.get("transition", "") or ""),
            "kdj_state": state.get("kdj_state", "NO_DATA"),
            "kdj_j": state.get("kdj_j"),
            "kdj_prev_j": state.get("kdj_prev_j"),
            "kdj_slope": state.get("kdj_slope"),
            "kdj_trigger": bool(state.get("kdj_trigger", False)),
            "kdj_proximity": state.get("kdj_proximity"),
            "kdj_continuation": bool(state.get("kdj_continuation", False)),
            "kdj_exhaustion": bool(state.get("kdj_exhaustion", False)),
            "kdj_bars": int(state.get("kdj_bars", 0) or 0),
            "atr_state": state.get("atr_state", "NO_DATA"),
            "atr_atr": state.get("atr_atr"),
            "atr_atr_pct": state.get("atr_atr_pct"),
            "atr_atr_avg": state.get("atr_atr_avg"),
            "atr_spike": bool(state.get("atr_spike", False)),
            "atr_direction": state.get("atr_direction", "neutral"),
            "atr_magnitude": state.get("atr_magnitude"),
            "atr_slope_pct": state.get("atr_slope_pct"),
            "atr_slope_stiff": bool(state.get("atr_slope_stiff", False)),
            "atr_close": state.get("atr_close"),
            "atr_open": state.get("atr_open"),
            "atr_bars": int(state.get("atr_bars", 0) or 0),
        }

    def _main_traffic_kdj(self) -> dict:
        """Return causal 1h KDJ evidence for the MAIN market."""
        for attr in ("cached_df_1h", "cached_df_4h"):
            context = traffic_kdj_context(getattr(self, attr, None))
            if context.get("has_data"):
                return context
        return traffic_kdj_context(None)


    def _main_traffic_atr_spike(self) -> dict:
        """Return causal 15m ATR-spike evidence for the MAIN market entry gate."""
        for attr in ("_live_df_15m", "cached_df_1h", "cached_df_4h"):
            context = traffic_atr_spike_context(getattr(self, attr, None))
            if context.get("has_data"):
                return context
        return traffic_atr_spike_context(None)

    @classmethod
    def _advance_traffic_light(cls, previous: dict | None,
                               raw_phase: str,
                               kdj: dict | None = None,
                               atr_spike: dict | None = None) -> dict:
        """Advance one market through RED -> ORANGE -> GREEN.

        GREEN is never granted from a raw BEAR label alone. ORANGE (WEAK BEAR)
        must first be observed after RED. Returning to BULL or CONSOLIDATION
        resets to RED. A GREEN -> WEAK BEAR (3 -> 2) degradation and a later
        WEAK BEAR -> BEAR (3 -> 2 -> 3) reclaim are decided by causal KDJ
        continuation vs bear-exhaustion evidence, plus a causal 15m ATR spike:
        a bearish ATR spike can confirm the 2 -> 3 reclaim, while a bullish
        ATR spike forces a full 3 -> 2 RED reset.
        """
        phase = cls._normalized_phase(raw_phase)
        prior = dict(previous or {})
        stage = int(prior.get("stage", 0) or 0)
        prior_phase = cls._normalized_phase(prior.get("raw_phase", ""))
        prior_light = str(prior.get("light", "") or "").upper()
        prior_retest = bool(prior.get("retest_from_green", False))
        kdj_fields = cls._traffic_kdj_fields(kdj)
        kdj_evidence = cls._traffic_kdj_evidence(kdj)
        atr_fields = cls._traffic_atr_spike_fields(atr_spike)
        atr_evidence = cls._traffic_atr_spike_evidence(atr_spike)
        atr_dir = str(atr_fields["atr_direction"] or "neutral")
        atr_spiked = bool(atr_fields["atr_spike"])

        def result(*, next_stage: int, light: str, reason: str,
                   retest_from_green: bool = False,
                   transition: str = "") -> dict:
            state = {
                "raw_phase": phase,
                "light": light,
                "stage": int(next_stage),
                "sequence_met": light in ("ORANGE", "GREEN"),
                "entry_allowed": light in ("ORANGE", "GREEN"),
                "scale_allowed": light == "GREEN" and phase == "BEAR",
                "permission_allowed": light in ("ORANGE", "GREEN"),
                "reason": reason,
                "retest_from_green": bool(retest_from_green),
                "transition": transition,
            }
            state.update(kdj_fields)
            state.update(atr_fields)
            return state

        # Scan/candidate/open consumers can call this more than once for the
        # same closed-bar phase. Preserve the lamp decision on a repeat call.
        if (prior and prior_phase == phase
                and prior_light in ("RED", "ORANGE", "GREEN")):
            held = dict(prior)
            # Preserve the lamp decision for repeat calls, but refresh causal
            # evidence when the caller supplies a fresh KDJ/ATR snapshot. This
            # lets an ORANGE book move between its 1x and 2x KDJ-supported entry
            # ceiling without re-running the traffic sequence.
            if kdj is not None:
                held.update(kdj_fields)
            if atr_spike is not None:
                held.update(atr_fields)
            held.setdefault("permission_allowed",
                            bool(held.get("entry_allowed", False)))
            return held

        if phase in ("BULL", "CONSOLIDATION", "NEUTRAL"):
            return result(
                next_stage=0, light="RED",
                reason=f"RED: {phase}; sequence reset, no new risk.",
                transition=f"RESET:{phase}",
            )

        if phase == "WEAK BEAR":
            degraded_from_green = bool(
                prior_light == "GREEN" or stage >= 2 or prior_phase == "BEAR")

            # ATR spike safety flip: a bullish spike invalidates bear momentum
            # and forces a full RED reset (2 -> 1 or 3 -> 1).
            if atr_spiked and atr_dir == "long":
                return result(
                    next_stage=0, light="RED",
                    reason=(f"RED: bullish ATR spike safety reset "
                            f"({atr_evidence}); bear momentum invalidated."),
                    retest_from_green=True, transition="->1",
                )

            # ATR spike fast flipper: a bearish spike flips up the ladder
            # without waiting for KDJ confirmation.
            if atr_spiked and atr_dir == "short":
                if stage >= 1:
                    # 2 -> 3: ORANGE to GREEN, scale-in allowed.
                    return result(
                        next_stage=2, light="GREEN",
                        reason=(f"GREEN: bearish ATR spike fast-flip 2 -> 3 "
                                f"({atr_evidence}); scale-in allowed."),
                        retest_from_green=True, transition="2->3",
                    )
                # 1 -> 2: RED to ORANGE, 1x SHORT probe allowed.
                return result(
                    next_stage=1, light="ORANGE",
                    reason=(f"ORANGE: bearish ATR spike fast-flip 1 -> 2 "
                            f"({atr_evidence}); 1x SHORT probe allowed."),
                    transition="1->2",
                )

            if not degraded_from_green:
                return result(
                    next_stage=1, light="ORANGE",
                    reason="ORANGE: weak bear confirmed; 1x SHORT probe allowed.",
                    transition="1->2",
                )
            if (kdj_fields["kdj_continuation"]
                    and not kdj_fields["kdj_exhaustion"]):
                return result(
                    next_stage=1, light="ORANGE",
                    reason=(f"ORANGE: 3 -> 2 bear continuation confirmed by "
                            f"{kdj_evidence} {atr_evidence}; "
                            "1x SHORT probe allowed."),
                    retest_from_green=True, transition="3->2",
                )
            if atr_spiked and atr_dir == "short":
                return result(
                    next_stage=1, light="ORANGE",
                    reason=(f"ORANGE: 3 -> 2 bear ATR spike held ({atr_evidence}); "
                            "1x SHORT probe allowed."),
                    retest_from_green=True, transition="3->2",
                )
            if kdj_fields["kdj_exhaustion"]:
                detail = "bear exhaustion rejects continuation"
            elif kdj_fields["kdj_state"] == "NO_DATA":
                detail = "no closed-bar KDJ confirmation"
            else:
                detail = "no KDJ continuation edge"
            return result(
                next_stage=0, light="RED",
                reason=(f"RED: 3 -> 2 {detail} ({kdj_evidence} {atr_evidence}); "
                        "restart the sequence or wait for KDJ/ATR confirmation."),
                retest_from_green=True, transition="3->2",
            )

        # Raw BEAR below: it can only become GREEN after WEAK BEAR was seen.
        if prior_phase == "WEAK BEAR" and prior_retest:
            # ATR spike safety flip: a bullish spike denies reclaim and forces
            # a full RED reset (3 -> 1).
            if atr_spiked and atr_dir == "long":
                return result(
                    next_stage=0, light="RED",
                    reason=(f"RED: 3 -> 2 -> 3 denied by bullish ATR spike "
                            f"({atr_evidence}); scale-in blocked."),
                    transition="3->1",
                )
            atr_bearish = bool(
                atr_spiked and atr_dir == "short")
            # ATR spike can flip 2 -> 3: a bearish spike confirms the reclaim
            # alongside (or instead of) KDJ continuation.
            if ((kdj_fields["kdj_continuation"]
                 and not kdj_fields["kdj_exhaustion"]) or atr_bearish):
                return result(
                    next_stage=2, light="GREEN",
                    reason=(f"GREEN: 3 -> 2 -> 3 reclaim confirmed by "
                            f"{kdj_evidence} {atr_evidence}; scale-in allowed."),
                    transition="3->2->3",
                )
            if kdj_fields["kdj_exhaustion"]:
                detail = "bear exhaustion denies reclaim"
            elif kdj_fields["kdj_state"] == "NO_DATA":
                detail = "no closed-bar KDJ confirmation"
            else:
                detail = "no KDJ continuation edge"
            return result(
                next_stage=0, light="RED",
                reason=(f"RED: 3 -> 2 -> 3 denied: {detail} "
                        f"({kdj_evidence} {atr_evidence}); scale-in stays blocked."),
                transition="3->2->3",
            )
        if prior_phase == "WEAK BEAR" and stage >= 1:
            # ATR spike fast flipper: bearish spike confirms ORANGE -> GREEN.
            if atr_spiked and atr_dir == "short":
                return result(
                    next_stage=2, light="GREEN",
                    reason=(f"GREEN: bearish ATR spike fast-flip 2 -> 3 "
                            f"({atr_evidence}); scale-in allowed."),
                    transition="2->3",
                )
            return result(
                next_stage=2, light="GREEN",
                reason="GREEN: BEAR confirmed after WEAK BEAR; scale-in allowed.",
                transition="1->2->3",
            )
        return result(
            next_stage=0, light="RED",
            reason="RED: WEAK BEAR step not confirmed; sequence held.",
            transition="3-HELD",
        )

    def _phase_sequence_state_path(self) -> Optional[Path]:
        path = getattr(self, "_phase_sequence_state_file", None)
        if path:
            return Path(path)
        data_dir = getattr(self, "_market_data_dir", None)
        if data_dir:
            return Path(data_dir) / "phase_sequences.json"
        return None

    def _load_phase_sequences(self) -> dict[str, dict]:
        """Restore the RED -> ORANGE -> GREEN sequence after a restart."""
        path = self._phase_sequence_state_path()
        if path is None or not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return {}
            saved_market = str(payload.get("market") or "")
            current_market = str(getattr(self, "market", "") or "")
            if saved_market and current_market and saved_market != current_market:
                return {}
            raw = payload.get("sequences") or {}
            if not isinstance(raw, dict):
                return {}
            return {
                str(scope).strip().upper(): dict(state)
                for scope, state in raw.items()
                if isinstance(state, dict)
            }
        except (OSError, ValueError, TypeError):
            logger.warning("Could not restore phase sequence state")
            return {}

    def _save_phase_sequences(self) -> None:
        """Persist phase sequence state atomically; best-effort and non-fatal."""
        path = self._phase_sequence_state_path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            payload = {
                "schema": "vultr.phase-sequences.v1",
                "market": str(getattr(self, "market", "") or ""),
                "saved_at": time.time(),
                "sequences": {
                    str(scope): dict(state)
                    for scope, state in self._phase_sequences_store().items()
                    if isinstance(state, dict)
                },
            }
            tmp.write_text(json.dumps(payload, indent=2) + "\n",
                           encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except OSError:
            logger.warning("Could not save phase sequence state")

    def _phase_sequences_store(self) -> dict[str, dict]:
        store = getattr(self, "_phase_sequences", None)
        if not isinstance(store, dict):
            store = {}
            self._phase_sequences = store
        return store

    def _phase_sequence(self, scope: str, raw_phase: str,
                        *, advance: bool = True,
                        kdj: dict | None = None,
                        atr_spike: dict | None = None) -> dict:
        """Return one scope's traffic light, optionally advancing its state."""
        key = str(scope or "MAIN").strip().upper()
        store = self._phase_sequences_store()
        prior = store.get(key)
        state = self._advance_traffic_light(prior, raw_phase, kdj=kdj,
                                            atr_spike=atr_spike)
        if advance:
            previous = store.get(key)
            store[key] = dict(state)
            if previous != store[key]:
                self._save_phase_sequences()
        return state

    def _phase_sequence_for_side(self, scope: str, raw_phase: str,
                                 side: str, *, advance: bool = True,
                                 kdj: dict | None = None,
                                 atr_spike: dict | None = None) -> dict:
        """Run the traffic sequence with directional KDJ/ATR evidence.

        The underlying state machine is written from the bearish perspective.
        LONG entries mirror the phase and evidence before advancing the same
        RED -> ORANGE -> GREEN progression, so leverage/scaling rules stay
        identical on both sides while each side keeps an independent state.
        """
        side = str(side or "short").strip().lower()
        if side != "long":
            return self._phase_sequence(
                scope, raw_phase, advance=advance,
                kdj=kdj, atr_spike=atr_spike)

        normalized = self._normalized_phase(raw_phase)
        mapped_phase = {
            "BULL": "BEAR", "WEAK BULL": "WEAK BEAR",
            "BEAR": "BULL", "WEAK BEAR": "WEAK BULL",
        }.get(normalized, "NEUTRAL")

        mapped_kdj = dict(kdj or {})
        try:
            j_now = float(mapped_kdj.get("j"))
            j_prev = float(mapped_kdj.get("prev_j", j_now))
            slope = float(mapped_kdj.get("slope", j_now - j_prev) or 0.0)
        except (TypeError, ValueError):
            j_now = j_prev = 50.0
            slope = 0.0
        if not math.isfinite(j_now):
            j_now = 50.0
        if not math.isfinite(j_prev):
            j_prev = j_now
        bull_exhaustion = bool(
            j_now >= 80.0
            or (j_prev >= 80.0 and slope < -0.25)
            or (j_now > 70.0 and slope < -0.5))
        # Two continuation rules: (1) big move -> steep rising J from any
        # height; (2) fallback -> J<=50 rising, or J<=20 rebounding.
        big_move_bull = bool(slope >= 1.5)
        fallback_bull = bool(
            (j_now <= 50.0 and slope > 0.25)
            or (j_now <= 20.0 and slope > 0.5))
        bull_continuation = bool(
            not bull_exhaustion
            and (big_move_bull or fallback_bull))
        mapped_kdj.update({
            "continuation": bull_continuation,
            "exhaustion": bull_exhaustion,
            "state": ("BEAR_EXHAUSTION" if bull_exhaustion else
                      "BEAR_CONTINUATION" if bull_continuation else
                      "NEUTRAL"),
        })

        mapped_atr = dict(atr_spike or {})
        direction = str(mapped_atr.get("direction") or "neutral").lower()
        mapped_atr["direction"] = {
            "long": "short", "short": "long",
        }.get(direction, direction)

        result = self._phase_sequence(
            scope, mapped_phase, advance=advance,
            kdj=mapped_kdj, atr_spike=mapped_atr)
        # Keep logs/UI honest without changing the proven state transitions.
        result = dict(result)
        result["side"] = "long"
        result["reason"] = (str(result.get("reason") or "")
                            .replace("bear", "bull")
                            .replace("Bear", "Bull")
                            .replace("SHORT", "LONG"))
        if str(result.get("kdj_state") or "") in (
                "BEAR_EXHAUSTION", "BEAR_CONTINUATION"):
            result["kdj_state"] = str(result["kdj_state"]).replace(
                "BEAR_", "BULL_")
        return result

    def _raw_phase_caps(self) -> dict:
        """Classify the current main-market phase without sequence gating."""
        state = int(getattr(self, "market_state", 0) or 0)
        bullish = bool(getattr(self, "bull_regime", False))
        gov_max = float(getattr(governor_mod, "GOVERNOR_MAX_LEVEL", 5) or 5)
        if bullish:
            return {"phase": "BULL", "bias": "BULLISH",
                    "short_max": 0.0, "long_max": 0.0}
        if state == 2:
            return {"phase": "CONSOLIDATION", "bias": "NEUTRAL",
                    "short_max": 0.0, "long_max": 0.0}
        h4_bear = bool(getattr(self, "h4_valid", False))
        h1_bear = bool(getattr(self, "h1_valid", False))
        d1_bear = bool(getattr(self, "d1_valid", False))
        strong_bear = bool(getattr(self, "macro_pass", False)
                           and d1_bear and h4_bear and h1_bear)
        if strong_bear:
            return {"phase": "BEAR", "bias": "BEARISH",
                    "short_max": gov_max, "long_max": 0.0}
        if state == 1 and (h4_bear or h1_bear):
            return {"phase": "WEAK BEAR", "bias": "BEARISH",
                    "short_max": 1.0, "long_max": 0.0}
        return {"phase": "CONSOLIDATION", "bias": "NEUTRAL",
                "short_max": 0.0, "long_max": 0.0}

    def _main_macro_phase(self) -> tuple[str, str]:
        """Return the macro-owned MAIN phase and bias.

        MAIN phase comes only from the 1D/4H/1H macro gates. KDJ is consumed
        later by the traffic light and never creates or replaces this phase.
        """
        caps = self._raw_phase_caps()
        phase = self._normalized_phase(caps.get("phase", "NEUTRAL"))
        bias = str(caps.get("bias") or self._phase_bias(phase) or "NEUTRAL")
        return phase, bias

    def phase_caps(self) -> dict:
        """Return raw phase caps plus the hard traffic-light decision.

        RED blocks. ORANGE passes the single permission gate to the strategy
        trigger/funnel timing layer and starts at 1x. GREEN only permits
        scaling an existing ORANGE probe.
        """
        caps = self._raw_phase_caps()
        mode = self._direction_mode()
        caps["direction_mode"] = mode
        light = self._phase_sequence(
            "MAIN", caps.get("phase", ""), advance=False,
            kdj=self._main_traffic_kdj(),
            atr_spike=self._main_traffic_atr_spike())
        caps.update(light)
        caps["permission_allowed"] = bool(light.get("entry_allowed", False))
        light_name = str(light.get("light", "RED") or "RED").upper()
        kdj_support = (bool(light.get("kdj_continuation"))
                       and not bool(light.get("kdj_exhaustion")))
        caps["kdj_support"] = kdj_support
        if light_name == "ORANGE":
            # ORANGE (yellow) MAIN probe: 2x when KDJ confirms continuation,
            # otherwise stay at 1x. MAIN-only (SUB keeps its own lever caps).
            caps["short_max"] = 2.0 if kdj_support else 1.0
        elif light_name != "GREEN":
            caps["short_max"] = 0.0
        else:
            # Confirmed GREEN MAIN book: MAIN minimum leverage is 2x.
            caps["short_max"] = max(
                MAIN_MIN_LEVERAGE, float(caps.get("short_max", 0.0) or 0.0))
        # Direction mode gates the allowed side(s). Default "short" preserves
        # the historical short-only book byte-for-byte.
        if mode == "long":
            caps["short_max"] = 0.0
        caps["short_allowed"] = mode in ("short", "both")
        caps["long_allowed"] = mode in ("long", "both")
        gov_max = float(getattr(governor_mod, "GOVERNOR_MAX_LEVEL", 5) or 5)
        phase_name = str(caps.get("phase", "") or "").upper()
        try:
            regime_state = str(self.directional_regime().get("state", "neutral"))
        except Exception:
            regime_state = "neutral"
        # Longs trade only with a bullish regime (Governor caps longs at 2x);
        # the bullish funnel mirror + entry gate still gate each entry.
        long_permitted = (mode in ("long", "both")
                          and (phase_name == "BULL" or regime_state == "long"))
        caps["long_permission_allowed"] = bool(long_permitted)
        caps["long_max"] = min(2.0, gov_max) if long_permitted else 0.0
        if mode == "long":
            caps["permission_allowed"] = False
        return caps

    def _fee_adjusted_pnl_components(
            self, entry: float, price: float, size: float, side: str,
            contract_size: float = 1.0) -> dict[str, float]:
        """Return gross PnL and round-trip maker/taker fees for one position."""
        if entry <= 0 or price <= 0 or size <= 0:
            return {
                "gross": 0.0, "entry_fee": 0.0, "exit_fee": 0.0,
                "fees": 0.0, "net": 0.0,
            }
        units = float(size) * float(contract_size or 1.0)
        gross = ((float(price) - float(entry)) * units
                 if str(side).lower() == "long"
                 else (float(entry) - float(price)) * units)
        entry_fee = float(entry) * units * float(ENGINE.MAKER_FEE_PCT)
        exit_fee = float(price) * units * float(ENGINE.TAKER_FEE_PCT)
        fees = entry_fee + exit_fee
        return {
            "gross": round(gross, 4),
            "entry_fee": round(entry_fee, 4),
            "exit_fee": round(exit_fee, 4),
            "fees": round(fees, 4),
            "net": round(gross - fees, 4),
        }

    def _refresh_sub_slot_upnl(
            self, slot: dict, price: float) -> float:
        """Persist SUB gross, fee, net PnL, and the mark used to value it."""
        entry = float(slot.get("entry_price", 0.0) or 0.0)
        size = float(slot.get("size", 0.0) or 0.0)
        contract_size = float(slot.get("contract_size", 1.0) or 1.0)
        side = str(slot.get("side", SUB_MARKET_SIDE) or SUB_MARKET_SIDE).lower()
        parts = self._fee_adjusted_pnl_components(
            entry, float(price), size, side, contract_size)
        slot["mark_price"] = round(float(price), 8)
        slot["unrealized_gross"] = parts["gross"]
        slot["unrealized_fees"] = parts["fees"]
        slot["unrealized_pnl"] = parts["net"]
        return parts["net"]

    def _sub_upnl_net(self, entry: float, price: float, size: float,
                      contract_size: float, side: str) -> float:
        """Sub-market unrealized PnL net of two-way maker/taker fees."""
        return self._fee_adjusted_pnl_components(
            entry, price, size, side, contract_size)["net"]

    def _daily_pnl_return_pct(self) -> float:
        """Current UTC-day realized PnL as a percentage of current equity."""
        equity = float(getattr(self, "account_equity", 0.0) or 0.0)
        if equity <= 0:
            equity = float(getattr(self, "free_margin", 0.0) or 0.0)
        if equity <= 0:
            return 0.0
        return float(getattr(self, "daily_realized_pnl", 0.0) or 0.0) / equity * 100.0

    def _daily_pnl_reset_if_new_day(self) -> None:
        """Reset daily realized PnL at each UTC day change, rolling unmet
        target into the next day's target via carryover (1% per day, if not
        gained, add to next day)."""
        current_utc_date = ENGINE.time.strftime("%Y-%m-%d",
                                                ENGINE.time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            # Compute unmet target as % of equity to carry over to next day
            if bool(getattr(self, "daily_pnl_carryover_enabled", True)):
                try:
                    equity = self._equity()
                    target_usd = self._daily_pnl_target_usd()
                    if equity > 0 and target_usd > 0:
                        realized = float(
                            getattr(self, "daily_realized_pnl", 0.0) or 0.0)
                        unmet = max(0.0, target_usd - realized)
                        # The unmet target already includes the prior carry.
                        # Set (do not add) so "1% per day, if not gained add
                        # to next day" stays linear instead of compounding.
                        carry_pct = unmet / equity * 100.0
                        self.daily_pnl_carryover_pct = round(carry_pct, 4)
                        ENGINE.trace(
                            "daily_pnl_carryover",
                            unmet_usd=round(unmet, 4),
                            carry_pct=round(carry_pct, 4),
                            new_carryover_pct=self.daily_pnl_carryover_pct,
                        )
                except Exception:
                    pass
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0

    def _daily_pnl_target_usd(self) -> float:
        """Daily PnL target in USD: pct of current account equity plus any
        unmet carryover from prior days (1% per day, if not gained, add to
        next day)."""
        equity = float(getattr(self, "account_equity", 0.0) or 0.0)
        if equity <= 0:
            equity = float(getattr(self, "free_margin", 0.0) or 0.0)
        target_pct = float(self.daily_pnl_target_pct) + float(
            getattr(self, "daily_pnl_carryover_pct", 0.0) or 0.0)
        return equity * (target_pct / 100.0)

    def _equity(self) -> float:
        """Current account equity, falling back to free margin."""
        equity = float(getattr(self, "account_equity", 0.0) or 0.0)
        if equity <= 0:
            equity = float(getattr(self, "free_margin", 0.0) or 0.0)
        return equity

    def _daily_pnl_rest_reset_if_new_day(self) -> None:
        """Clear daily_pnl_rest at UTC day change so trading resumes next day."""
        current_utc_date = ENGINE.time.strftime("%Y-%m-%d", ENGINE.time.gmtime())
        if self.daily_pnl_rest_date != current_utc_date:
            self.daily_pnl_rest_date = current_utc_date
            self.daily_pnl_rest = False

    def _check_daily_pnl_rest(self, pnl_usd: float, source: str) -> None:
        """Set daily_pnl_rest only when the day's realized PnL reaches the
        daily target (base % of equity + unmet carryover).

        When the target is reached, block NEW entries for the remaining UTC
        day. Open trades are never closed early; in-profit stops are tightened
        instead so winners can keep running to TP.
        """
        if not bool(getattr(self, "daily_pnl_stop_enabled", True)):
            return
        if self.daily_pnl_rest:
            return
        try:
            self._daily_pnl_reset_if_new_day()
        except Exception:
            pass
        equity = self._equity()
        if equity <= 0:
            return
        target_usd = self._daily_pnl_target_usd()
        if target_usd <= 0:
            return
        realized = float(getattr(self, "daily_realized_pnl", 0.0) or 0.0)
        if realized < target_usd:
            return
        self.daily_pnl_rest = True
        self.daily_pnl_stop_active = True
        try:
            self._preserve_profit_stops_daily_pnl()
        except Exception:
            pass
        pnl_pct = realized / equity * 100.0
        target_pct = target_usd / equity * 100.0
        ENGINE.trace(
            "daily_pnl_rest",
            source=source,
            pnl_usd=round(realized, 4),
            pnl_pct=round(pnl_pct, 4),
            pct_limit=round(target_pct, 4),
            target_usd=round(target_usd, 4),
            equity=round(equity, 2),
            action="block_new_entries_keep_open_trades",
        )
        try:
            ENGINE.dash_logger.info(
                f"[DAILY PNL TARGET] {source} day realized "
                f"${realized:+.2f} ({pnl_pct:.2f}% >= {target_pct:.2f}% target "
                f"${target_usd:.2f}): new entries paused, open trades keep "
                f"running (stops tightened).")
        except Exception:
            pass

    async def _close_all_for_daily_pnl_rest(self, price: float) -> None:
        """Close all open MAIN slots and SUB sleeves for daily profit rest."""
        for slot in list(self.slots.values()):
            if getattr(slot, "occupied", False):
                try:
                    await self.close_slot(slot, reason="DAILY_PNL_REST")
                except Exception as exc:
                    ENGINE.logger.debug(
                        f"daily pnl rest close MAIN slot {getattr(slot,'slot_no',None)} failed: {exc}")
        for slot_no in list(self.sub_market_slots.keys()):
            slot = self.sub_market_slots.get(slot_no)
            if slot and str(slot.get("status", "")).lower() == "open":
                try:
                    await self._close_sub_market_slot(
                        slot_no, "DAILY_PNL_REST",
                        float(price or self.current_price or 0.0) or None)
                except Exception as exc:
                    ENGINE.logger.debug(
                        f"daily pnl rest close SUB slot {slot_no} failed: {exc}")

    def _preserve_profit_stops_daily_pnl(self) -> None:
        # Daily PnL target hit: do NOT close open positions early. Instead
        # trail in-profit stops beyond breakeven so profit is preserved
        # while winners keep running to TP. Stop only tightens (never
        # loosens) and never gives back more than trail_pct below entry.
        price = float(self.current_price or 0.0)
        if price <= 0:
            return
        trail = float(self.daily_pnl_trail_pct) / 100.0

        # ---- MAIN slots (PhysicalSlot objects) ----
        try:
            for slot in list(self.slots.values()):
                if not getattr(slot, "occupied", False):
                    continue
                if getattr(slot, "active_strat_key", "") == "LONG_BULL":
                    continue
                entry = float(getattr(slot, "entry_price", 0.0) or 0.0)
                sl = float(getattr(slot, "sl_price", 0.0) or 0.0)
                direction = str(getattr(slot, "direction", "short") or "short")
                if entry <= 0 or sl <= 0:
                    continue
                if direction == "short":
                    # In profit when price < entry. Trail stop down toward
                    # price + trail offset; never below entry - trail_pct.
                    if price < entry:
                        candidate = price * (1.0 + trail)
                        floor = entry * (1.0 - trail)
                        new_sl = max(floor, candidate)
                        if new_sl < sl and new_sl > price:
                            setattr(slot, "sl_price", new_sl)
                else:
                    # Long: in profit when price > entry. Trail stop up
                    # toward price - trail offset; never above entry + trail.
                    if price > entry:
                        candidate = price * (1.0 - trail)
                        ceiling = entry * (1.0 + trail)
                        new_sl = min(ceiling, candidate)
                        if new_sl > sl and new_sl < price:
                            setattr(slot, "sl_price", new_sl)
        except Exception:
            pass

        # ---- SUB sleeves (dicts) ----
        # Each sleeve trades its own market, so use its own mark price (never
        # the main market price — that would move a sub stop to the wrong side
        # of entry and trigger an immediate exit).
        try:
            for slot in list(self.sub_market_slots.values()):
                if slot.get("status") != "open":
                    continue
                slot_price = float(slot.get("mark_price", 0.0) or 0.0)
                if slot_price <= 0:
                    continue
                entry = float(slot.get("entry_price", 0.0) or 0.0)
                sl = float(slot.get("sl_price", 0.0) or 0.0)
                side = str(slot.get("side", SUB_MARKET_SIDE)
                           or SUB_MARKET_SIDE).lower()
                if entry <= 0 or sl <= 0:
                    continue
                if side == "short":
                    if slot_price < entry:
                        candidate = slot_price * (1.0 + trail)
                        floor = entry * (1.0 - trail)
                        new_sl = max(floor, candidate)
                        if new_sl < sl and new_sl > slot_price:
                            slot["sl_price"] = new_sl
                else:
                    if slot_price > entry:
                        candidate = slot_price * (1.0 - trail)
                        ceiling = entry * (1.0 + trail)
                        new_sl = min(ceiling, candidate)
                        if new_sl > sl and new_sl < slot_price:
                            slot["sl_price"] = new_sl
        except Exception:
            pass

    def short_entry_gate_status(self, price: float) -> Dict[str, Any]:
        """Report the live entry gate: traffic permission + operational safety."""
        if getattr(self, "safety_halt", False):
            return {"ok": False, "reason": "SAFETY HALT", "mode": "block",
                    "light": "RED", "leverage": 0.0}
        if (getattr(self, "copy_paper_signals", False)
                and not getattr(self, "trade_setup_ready", False)):
            return {"ok": False, "reason": "SETUP NOT READY", "mode": "block",
                    "light": "RED", "leverage": 0.0}
        last_data = float(getattr(self, "last_market_data_time", 0.0) or 0.0)
        if last_data > 0:
            stale_secs = float(getattr(ENGINE, "MARKET_DATA_STALE_SECS", 30.0)
                               or 30.0)
            age = time.time() - last_data
            if age > stale_secs:
                return {"ok": False,
                        "reason": f"STALE DATA {age:.0f}s > {stale_secs:.0f}s",
                        "mode": "block", "light": "RED", "leverage": 0.0}
        caps = self.phase_caps()
        light = str(caps.get("light", "RED") or "RED").upper()
        permitted = bool(caps.get("permission_allowed")
                         or caps.get("entry_allowed", False))
        if not permitted:
            reason = ("WAIT SCALE ONLY" if light == "GREEN"
                      else "TRAFFIC RED")
            return {"ok": False, "reason": reason,
                    "mode": "scale" if light == "GREEN" else "block",
                    "light": light, "leverage": 0.0}
        # Daily PnL stop: once the day's realized PnL hits the target (% of
        # account equity), block NEW entries for the rest of the UTC day.
        # Do NOT close open positions early: let winners run to TP while
        # tightening in-profit stops toward breakeven to preserve profit.
        try:
            self._daily_pnl_reset_if_new_day()
            if self.daily_pnl_stop_enabled:
                target_usd = self._daily_pnl_target_usd()
                if target_usd > 0 and self.daily_realized_pnl >= target_usd:
                    self.daily_pnl_stop_active = True
                    self.daily_pnl_rest = True
                    self._preserve_profit_stops_daily_pnl()
                    return {"ok": False,
                            "reason": f"DAILY PNL TARGET HIT "
                                      f"(${self.daily_realized_pnl:+.2f} / "
                                      f"${target_usd:.2f})",
                            "mode": "block", "light": light,
                            "leverage": 0.0}
        except Exception:
            pass
        # Daily profit guard: rest blocks ALL new entries (incl. PRICE_REACTION)
        # for the remaining UTC hours; resume next day.
        if getattr(self, "daily_pnl_rest", False):
            return {"ok": False,
                    "reason": "DAILY PNL REST",
                    "mode": "block", "light": light,
                    "leverage": 0.0}
        return {"ok": True, "reason": f"TRAFFIC {light}",
                "mode": "normal", "light": light,
                "leverage": float(caps.get("short_max", 0.0) or 0.0)}

    async def update_macro_gates(self):
        """Refresh macro gates, then advance the main traffic-light sequence."""
        await super().update_macro_gates()
        try:
            raw_phase = self._raw_phase_caps().get("phase", "NEUTRAL")
            self._phase_sequence(
                "MAIN", raw_phase, advance=True,
                kdj=self._main_traffic_kdj(),
                atr_spike=self._main_traffic_atr_spike())
        except Exception as exc:
            ENGINE.logger.debug(f"main phase sequence update failed: {exc}")

    def _manage_long_bull(self, price: float, trigger: bool,
                          recovery: bool = False, confirm: bool = False) -> None:
        """Long overlay entries are disabled in the short/bear-only book."""
        return

    # ------------------------------------------------------------------
    # Governor hooks into dispatch/sizing
    # ------------------------------------------------------------------
    def stage_notional_factor(self, slot, stage_num: int) -> float:
        return super().stage_notional_factor(slot, stage_num)

    def select_conviction_slot(self, strat_key: str, price: float,
                               direction: str = "short",
                               strict: bool = False,
                               relaxed: bool = False):
        """Route only into slots that are switched ON."""
        parked = []
        try:
            for slot in self.slots.values():
                if (not getattr(slot, "occupied", False)
                        and not slot.reserved_for
                        and not self._slot_is_enabled(slot)):
                    slot.reserved_for = "__SWITCH_OFF__"
                    parked.append(slot)
            return super().select_conviction_slot(
                strat_key, price, direction=direction,
                strict=strict, relaxed=relaxed)
        finally:
            for slot in parked:
                if slot.reserved_for == "__SWITCH_OFF__":
                    slot.reserved_for = None

    # ------------------------------------------------------------------
    # SIGNAL REPLACEMENT — stronger confirmed signal may replace a weaker slot
    # ------------------------------------------------------------------
    def _confirmed_quality_score(self, strat_key: str, price: float,
                                 strict: bool, relaxed: bool) -> tuple[float, Any]:
        """Return (live conviction + Governor conviction, verdict)."""
        conviction = self.conviction_for_signal(strat_key, price, strict, relaxed)
        strat = self.strategy_pool[strat_key]
        base = float(getattr(strat, "last_conviction_score", 0.0) or 0.0)
        side = str((self._strat_entry_meta.get(strat_key) or {}).get("side") or "short")
        verdict = self._governor_verdict(
            side, strat_key,
            float(getattr(governor_mod, "GOVERNOR_MAX_LEVEL", 5) or 5),
            price=price)
        n = int(getattr(verdict, "trades", 0) or 0)
        wr = float(getattr(verdict, "wr", 0.0) or 0.0)
        level = int(getattr(verdict, "level", 0) or 0)
        avg_r = float(getattr(verdict, "avg_r", 0.0) or 0.0)
        sample = min(100, n) * 0.05
        confirmed = base + 0.40 * wr + 12.0 * level + 6.0 * avg_r + sample
        return confirmed, verdict

    def _slot_profit_r(self, slot, price: float) -> float:
        entry = float(getattr(slot, "entry_price", 0.0) or 0.0)
        dist = float(getattr(slot, "sl_dist", 0.0) or 0.0)
        if entry <= 0 or dist <= 0:
            return 0.0
        side = str(getattr(slot, "direction", "short") or "short").lower()
        move = (entry - price) if side == "short" else (price - entry)
        return move / dist

    def select_preempting_slot(self, strat_key: str, price: float,
                               strict: bool = False, relaxed: bool = False):
        """Evict a weaker confirmed trade for a stronger confirmed signal.

        A replacement must be the same side, no higher tier than the incoming
        strategy, at least ``SLOT_PREEMPTION_MIN_HOLD_MIN`` old, and below
        ``SLOT_PREEMPTION_MAX_PROFIT_R``. This prevents closing a runner just
        because another valid signal fired.
        """
        if not ENGINE.CONVICTION_PREEMPTION:
            return None
        strat = self.strategy_pool[strat_key]
        new_score, verdict = self._confirmed_quality_score(
            strat_key, price, strict, relaxed)
        ok, _reason = self._governor_gate(verdict)
        if not ok and not getattr(self, "traffic_gate_owned", False):
            return None
        side = str((self._strat_entry_meta.get(strat_key) or {}).get("side") or "short").lower()
        margin = float(os.getenv("SLOT_PREEMPTION_MARGIN", "8.0"))
        min_hold = float(os.getenv("SLOT_PREEMPTION_MIN_HOLD_MIN", "5.0"))
        max_profit_r = float(os.getenv("SLOT_PREEMPTION_MAX_PROFIT_R", "0.5"))
        now = time.time()
        candidates = []
        for slot in self.slots.values():
            if not getattr(slot, "occupied", False) or not getattr(slot, "active_strat_key", None):
                continue
            if str(getattr(slot, "direction", "short") or "short").lower() != side:
                continue
            if self.tier_rank(slot) < int(getattr(strat, "tier", 0) or 0):
                continue
            if (now - float(getattr(slot, "entry_time", 0.0) or 0.0)) / 60.0 < min_hold:
                continue
            if self._slot_profit_r(slot, price) >= max_profit_r:
                continue
            active_score = getattr(slot, "_beta_confirmed_score", None)
            if active_score is None:
                active_key = str(getattr(slot, "active_strat_key", "") or "")
                active_meta = self._strat_entry_meta.get(active_key) or {}
                active_side = str(active_meta.get("side") or getattr(slot, "direction", "short"))
                active_verdict = self._governor_verdict(
                    active_side, active_key, 5.0, price=price)
                active_base = float(getattr(slot, "conviction_score", 0.0) or 0.0)
                active_score = (active_base
                                + 0.40 * float(getattr(active_verdict, "wr", 0.0) or 0.0)
                                + 12.0 * int(getattr(active_verdict, "level", 0) or 0)
                                + 6.0 * float(getattr(active_verdict, "avg_r", 0.0) or 0.0)
                                + min(100, int(getattr(active_verdict, "trades", 0) or 0)) * 0.05)
            if new_score > float(active_score) + margin:
                candidates.append((float(active_score), slot))
        if not candidates:
            return None
        return min(candidates, key=lambda item: (item[0], item[1].entry_time))[1]

    def _resolve_side(self, strat_key: str, direction: str) -> str:
        """Resolve the real trade side for this entry.

        The base dispatch calls ``allocate_and_enter`` without a direction, so
        it silently defaults to ``"short"``. Every S/R strategy can fire long,
        so trusting that default would enter a long setup as a short. The side
        captured when the signal fired (``_strat_entry_meta``) always wins; the
        passed ``direction`` is only a fallback for callers that set it.
        """
        meta_side = str((self._strat_entry_meta.get(strat_key) or {}).get("side") or "")
        side = str(meta_side or direction or "short").strip().lower()
        return side or "short"

    def bottom_exhaustion(self) -> dict:
        """Score the last completed 4h bar for bottom-exhaustion evidence.

        Cached by (bar count, last stamp) so every entry attempt in one scan
        reuses the same read. The book half stays optional: the replay feed has
        no depth history, while the live ticker populates ``depth_*``.
        """
        df = getattr(self, "cached_df_4h", None)
        if df is None or len(df) < 30:
            return {"ok": False, "reason": "insufficient 4h history",
                    "score": 0.0, "label": "NO DATA", "evidence": ""}
        book = None
        depth_ts = float(getattr(self, "depth_last_update", 0.0) or 0.0)
        bid_usd = float(getattr(self, "depth_bid_usd", 0.0) or 0.0)
        ask_usd = float(getattr(self, "depth_ask_usd", 0.0) or 0.0)
        if depth_ts > 0 and bid_usd > 0 and ask_usd > 0:
            book = {
                "imbalance": float(getattr(self, "depth_imbalance", 0.0) or 0.0),
                "bid_usd": bid_usd,
                "ask_usd": ask_usd,
                "bid_wall_usd": float(getattr(self, "depth_bid_wall", 0.0) or 0.0),
                "ask_wall_usd": float(getattr(self, "depth_ask_wall", 0.0) or 0.0),
            }
        try:
            key = (len(df), int(df["timestamp"].iloc[-1]), int(depth_ts))
        except Exception:
            key = (len(df), 0, int(depth_ts))
        cached = getattr(self, "_bottom_cache", None)
        if cached and cached[0] == key:
            base = cached[1]
        else:
            try:
                base = bottom_detector.evaluate_frame(df, book=book)
            except Exception as exc:
                ENGINE.logger.debug(f"bottom detector failed: {exc}")
                base = {"ok": False, "reason": str(exc),
                        "score": 0.0, "label": "NO DATA", "evidence": ""}
            self._bottom_cache = (key, base)
        result = dict(base)
        rx = self._price_reaction_context()
        if rx.get("enabled"):
            result["price_reaction"] = {
                key_name: rx.get(key_name)
                for key_name in (
                    "zone_center", "zone_lo", "zone_hi", "bias", "in_zone",
                    "touches", "reversal_rate", "approach_dir",
                    "bottom_candidate", "bottom_confidence",
                    "next_lower_center", "next_lower_lo", "next_lower_hi",
                    "next_lower_touches", "next_lower_reversal_rate",
                    "next_lower_reach_probability", "next_lower_reach_attempts",
                    "next_lower_reached", "next_lower_reach_horizon_bars",
                    "next_lower_distance_pct",
                )
            }
        self.bottom_state = result
        return result

    async def allocate_and_enter(self, slot_no, strat_key, current_price,
                                 lookback_high, direction="short", **kwargs):
        slot = self.slots[slot_no]
        direction = self._resolve_side(strat_key, direction)
        mode = self._direction_mode()
        if not self._side_allowed(direction):
            ENGINE.dash_logger.info(
                f"[{strat_key}] MAIN entry blocked: direction_mode={mode} "
                f"does not allow {direction}.")
            return
        if not self._slot_is_enabled(slot):
            ENGINE.dash_logger.info(
                f"⚙️  [{strat_key}] Entry skipped: SLOT-{slot_no:02d} is switched OFF.")
            return
        # SHADOW MODE: no filters, no gates, no governor veto -- every signal
        # enters so we record raw strategy performance for governor learning.
        # Live mode keeps all filters/gates.
        shadow_bypass = bool(getattr(self, "_journal_mode", "") == "shadow")
        phase_ctx = self.phase_caps()
        # Freeze the signal's cell context first, then snapshot the indicators,
        # so the Governor can grade the actual setup rather than stale history.
        self._snapshot_entry_meta(strat_key, direction)
        try:
            self._strat_entry_meta[strat_key].update(
                self._indicator_snapshot(strat_key, current_price))
        except Exception as exc:
            ENGINE.logger.debug(f"indicator snapshot failed: {exc}")
        if not shadow_bypass:
            current_phase = str(phase_ctx.get("phase", "") or "")
            light = str(phase_ctx.get("light", "RED") or "RED")
            is_price_reaction = str(strat_key).upper() == "PRICE_REACTION"
            if direction == "long":
                # Longs use the long-side permission (bull regime), not the
                # bear traffic light, which is short-only by design.
                permitted = bool(phase_ctx.get("long_permission_allowed", False))
                gate_name = "long direction"
            else:
                permitted = bool(phase_ctx.get("permission_allowed")
                                 or phase_ctx.get("entry_allowed", False))
                gate_name = "phase traffic light"
            if not permitted and not is_price_reaction:
                ENGINE.dash_logger.info(
                    f"[{strat_key}] entry blocked by {gate_name}: "
                    f"side={direction} phase={current_phase or 'UNKNOWN'} "
                    f"light={light} ({phase_ctx.get('reason', 'sequence not met')}).")
                return
            if is_price_reaction and not permitted:
                ENGINE.dash_logger.info(
                    f"[{strat_key}] independent price-reaction trigger: "
                    f"bypassing phase traffic light {light} "
                    f"({phase_ctx.get('reason', 'sequence not met')}).")
            # Traffic permission is granted. The strategy trigger and funnel
            # are timing: wait for a confirmed setup instead of treating it
            # as another permission block. PRICE_REACTION is an independent
            # zone-touch signal and does not wait on the funnel.
            if direction == "long":
                funnel_ok = (bool(getattr(self, "funnel_pass_strict_long", False))
                             or bool(getattr(self, "funnel_pass_relaxed_long", False)))
            else:
                funnel_ok = (bool(getattr(self, "funnel_pass_strict", False))
                             or bool(getattr(self, "funnel_pass_relaxed", False)))
            if not funnel_ok and not is_price_reaction:
                ENGINE.dash_logger.info(
                    f"⏳ [{strat_key}] WAIT FUNNEL: traffic {light} allows "
                    "entry, waiting for trigger/funnel confirmation.")
                return
            # Technical context below is advisory once traffic has allowed the
            # entry. Only operational/account/risk safety may still stop it.
            bottom = self.bottom_exhaustion()
            block_score = float(os.getenv("BOTTOM_SHORT_BLOCK_SCORE", "65"))
            if (bottom.get("ok")
                    and bool(bottom.get("recovered", False))
                    and float(bottom.get("score", 0.0)) >= block_score):
                ENGINE.dash_logger.info(
                    f"[{strat_key}] bottom cluster advisory "
                    f"{float(bottom['score']):.0f}/100 "
                    f"({bottom.get('evidence') or 'oversold cluster'}).")
            entry_rsi = float(
                (self._strat_entry_meta.get(strat_key) or {}).get("rsi", 0.0)
                or 0.0)
            if (not math.isfinite(entry_rsi)
                    or entry_rsi <= SHORT_ENTRY_RSI_FLOOR):
                ENGINE.dash_logger.info(
                    f"[{strat_key}] RSI {entry_rsi:.1f} is advisory context "
                    f"(floor {SHORT_ENTRY_RSI_FLOOR:.0f}); traffic owns permission.")
        if shadow_bypass:
            verdict = type("V", (), {
                "cell": "SHADOW", "level": 0, "leverage": float(slot.max_lev),
                "size_mult": 1.0, "warnings": (), "cap": None,
                "wr": 0.0, "avg_r": 0.0, "trades": 0,
                "indicator_level": 0, "indicator_filters": ()})()
        else:
            caps = phase_ctx
            # MAIN minimum leverage is 2x. ORANGE (yellow) is the one exception:
            # 1x-2x, using 2x only when KDJ confirms continuation, else 1x. The
            # Governor-approved ceiling is recorded on the slot so a later
            # confirmed BEAR (GREEN) phase can scale into it.
            light_name = str(caps.get("light", "RED") or "RED").upper()
            kdj_support = (bool(caps.get("kdj_continuation"))
                           and not bool(caps.get("kdj_exhaustion")))
            if direction == "short":
                if light_name == "ORANGE":
                    # ORANGE probe: 2x when KDJ confirms continuation, else 1x.
                    main_entry_lev = 2.0 if kdj_support else 1.0
                else:
                    # GREEN / confirmed MAIN: floor at 1x, ceiling up to 5x
                    # via the Governor/slot cap -> 1-5x range.
                    main_entry_lev = 1.0
            else:
                main_entry_lev = 1.0
            side_cap = (caps["short_max"] if direction == "short"
                        else caps["long_max"])
            slot_cap = min(float(slot.max_lev), float(side_cap))
            verdict = self._governor_verdict(direction, strat_key, slot_cap,
                                             price=current_price)
        if not shadow_bypass:
            gate_ok, gate_reason = self._governor_gate(verdict)
            prefix = "advisory" if not gate_ok else "input"
            ENGINE.dash_logger.info(
                f"🧭 [GOVERNOR {prefix.upper()}] [{strat_key}] "
                f"{gate_reason or 'no veto'}")
        # Capture FNG + liquidation context for Governor tier context.
        try:
            _fng, _liq = self._market_context()
            self._strat_entry_meta[strat_key]["fng"] = _fng
            self._strat_entry_meta[strat_key]["liquidation"] = _liq
        except Exception as exc:
            ENGINE.logger.debug(f"market context snapshot failed: {exc}")
        self._governor_last[strat_key] = verdict
        if verdict.warnings:
            for warning in verdict.warnings:
                ENGINE.dash_logger.info(f"🧭 [GOVERNOR AUDIT] {warning} (info only)")
        if not shadow_bypass:
            # Pre-entry TP-room context is advisory under traffic ownership.
            try:
                if not self._beta_tp_room_ok(strat_key, slot, current_price,
                                             side=direction):
                    ENGINE.dash_logger.info(
                        f"[{strat_key}] TP-room advisory: S/R between entry "
                        "and TP1; timing remains allowed.")
            except Exception as exc:
                ENGINE.logger.debug(f"tp room check failed: {exc}")
            # Bid/ask spread check: block entries across a wide or inverted book.
            try:
                if not self._spread_ok(current_price, direction):
                    return
            except Exception as exc:
                ENGINE.logger.debug(f"spread check failed: {exc}")
        # Separate the Governor-owned base leverage from the approved
        # phase/slot ceiling. The vote may raise an aligned trade from the base
        # toward this ceiling, but never scale structural margin budget.
        if shadow_bypass:
            approved_ceiling = max(1.0, float(slot.max_lev))
            governor_base_lev = approved_ceiling
        else:
            floor_lev = float(main_entry_lev) if direction == "short" else 1.0
            # A legacy 1x tier slot must not silently lower a 2x approved MAIN
            # entry; at the same time the side cap remains a hard upper bound.
            approved_ceiling = max(
                1.0,
                floor_lev,
                min(float(slot_cap), max(float(slot.max_lev), floor_lev)),
            )
            approved_ceiling = min(
                approved_ceiling,
                max(floor_lev, float(side_cap), 1.0),
            )
            if verdict.leverage > 0:
                governor_base_lev = min(
                    approved_ceiling, float(verdict.leverage))
            elif int(getattr(verdict, "trades", 0) or 0) > 0:
                governor_base_lev = floor_lev
            else:
                governor_base_lev = min(approved_ceiling, floor_lev)
            governor_base_lev = max(
                1.0, min(approved_ceiling, governor_base_lev))
        original = slot.max_lev
        self._gov_mult = float(verdict.size_mult)
        slot.max_lev = approved_ceiling
        # The Governor owns leverage for this entry; the base engine must not
        # fall back to the legacy 1x-probe/full stage sizing.
        prev_gov_lev = bool(getattr(self, "_governor_owns_lev", False))
        prev_entry_lev = float(getattr(self, "_governor_entry_lev", 0.0) or 0.0)
        prev_entry_ceiling = float(getattr(
            self, "_governor_leverage_ceiling", 0.0) or 0.0)
        self._governor_owns_lev = True
        self._governor_entry_lev = float(governor_base_lev)
        self._governor_leverage_ceiling = float(approved_ceiling)
        prev_source = getattr(self, "sl_atr_source", "1h")
        prev_atr = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        tf_atr = self._tf_atr_ref(strat_key, slot)
        self.sl_atr_source = "1h"
        if tf_atr > 0:
            self.macro_atr_1h = tf_atr
        try:
            # ``bypass_entry_filter`` belongs to this override, not the base
            # dispatch: forwarding it twice raises TypeError on any caller
            # that passes it explicitly (probe entries, tests).
            kwargs.pop("bypass_entry_filter", None)
            ENGINE.dash_logger.info(
                f"🧭 [GOVERNOR] {strat_key} cell {verdict.cell} "
                f"L{verdict.level} (filters L{getattr(verdict, 'indicator_level', 0)}) "
                f"base {governor_base_lev:.1f}x -> vote cap "
                f"{approved_ceiling:.1f}x size x{verdict.size_mult:.2f}")
            result = await super().allocate_and_enter(
                slot_no, strat_key, current_price, lookback_high,
                direction=direction, bypass_entry_filter=shadow_bypass, **kwargs)
        finally:
            slot.max_lev = original
            self._gov_mult = 1.0
            self._governor_owns_lev = prev_gov_lev
            self._governor_entry_lev = prev_entry_lev
            self._governor_leverage_ceiling = prev_entry_ceiling
            self.sl_atr_source = prev_source
            self.macro_atr_1h = prev_atr
        if slot.occupied and slot.active_strat_key == strat_key:
            meta = self._strat_entry_meta.get(strat_key) or {}
            meta.update({"tf": meta.get("tf") or self._strategy_timeframe(strat_key),
                         "sr": meta.get("sr", ""), "size": float(slot.size),
                         "entry": float(slot.entry_price)})
            self._strat_entry_meta[strat_key] = meta
            slot._beta_entry_type = str(meta.get("entry_type", "") or "")
            slot._beta_sig_source = "live"
            slot._beta_confirmed_score = (
                float(getattr(slot, "conviction_score", 0.0) or 0.0)
                + 0.40 * float(getattr(verdict, "wr", 0.0) or 0.0)
                + 12.0 * int(getattr(verdict, "level", 0) or 0)
                + 6.0 * float(getattr(verdict, "avg_r", 0.0) or 0.0)
                + min(100, int(getattr(verdict, "trades", 0) or 0)) * 0.05)
            # TELEMETRY: snapshot the indicator state the instant the trade
            # triggered, before any bar moves the engine state.
            try:
                self._telemetry_open(
                    "live", int(slot_no),
                    strategy=strat_key,
                    side=str(meta.get("side") or direction or "short"),
                    tf=str(meta.get("tf") or self._strategy_timeframe(strat_key)),
                    sr_level=str(meta.get("sr") or ""),
                    slot_no=int(slot_no),
                    entry=round(float(slot.entry_price), 6),
                    sl=round(float(getattr(slot, "sl_price", 0.0) or 0.0), 6),
                    sl_dist=round(float(getattr(slot, "sl_dist", 0.0) or 0.0), 6),
                    tp1=round(float(getattr(slot, "tp1_price", 0.0) or 0.0), 6),
                    tp2=round(float(getattr(slot, "tp2_price", 0.0) or 0.0), 6),
                    size=round(float(slot.size or 0.0), 4),
                    notional=round(float(slot.size or 0.0)
                                   * float(slot.entry_price or 0.0), 2),
                    leverage=float(
                        getattr(slot, "entry_lev", 0.0)
                        or (1.0 if int(getattr(slot, "scale_stage", 0) or 0) == 1
                            else getattr(slot, "max_lev", 0.0) or 0.0)),
                    leverage_cap=float(
                        getattr(slot, "entry_cap", 0.0)
                        or approved_ceiling or 0.0),
                    mode=str(getattr(self, "_journal_mode", "live")),
                    entry_type=str(meta.get("entry_type") or ""),
                )
            except Exception as exc:
                ENGINE.logger.debug(f"telemetry open failed: {exc}")
        return result

    async def scale_in_slot(self, slot_no: int, current_price: float,
                            lookback_high: float):
        """Allow a 1x probe to scale when the traffic light is confirmed GREEN."""
        phase_ctx = self.phase_caps()
        light = str(phase_ctx.get("light", "RED") or "RED")
        slot = self.slots.get(slot_no)
        direction = str(getattr(slot, "direction", "short")
                        or "short").lower() if slot is not None else "short"
        if (light != "GREEN"
                or not bool(phase_ctx.get("scale_allowed", False))
                or not self._side_allowed(direction)
                or direction != "short"):
            strategy = (slot.active_strat_key
                        if slot is not None and getattr(slot, "occupied", False)
                        else "SLOT")
            mode = self._direction_mode()
            reason = (f"direction_mode={mode} blocks {direction}"
                      if not self._side_allowed(direction)
                      else "waiting for GREEN after ORANGE on a SHORT probe")
            ENGINE.dash_logger.info(
                f"[SCALE-IN HELD: SLOT-{int(slot_no):02d} | {strategy}] "
                f"light={light} side={direction}; {reason}.")
            return
        return await super().scale_in_slot(
            slot_no, current_price, lookback_high)

    def dashboard_snapshot(self) -> Dict[str, Any]:
        """Extend the read-only snapshot with the rule-free shadow book."""
        snap = super().dashboard_snapshot()
        main_macro_phase = "NEUTRAL"
        main_macro_bias = "NEUTRAL"
        try:
            main_macro_phase, main_macro_bias = self._main_macro_phase()
            snap["phase_confirmation"] = self._phase_sequence(
                "MAIN", main_macro_phase, advance=False,
                atr_spike=self._main_traffic_atr_spike())
        except Exception:
            snap["phase_confirmation"] = self._advance_traffic_light(
                None, "NEUTRAL")
        setup_ready = bool(getattr(self, "trade_setup_ready", False))
        snap["account_setup"] = {
            "market": str(self.market),
            "position_mode": "hedge",
            "margin_mode": "isolated",
            "leverage": int(getattr(self, "trade_setup_leverage", 5) or 5),
            "ready": setup_ready,
            "state": ("DRY" if self.dry_run else
                      ("READY" if setup_ready else "BLOCKED")),
        }
        # Strategy WR/DD/frequency come from the outcomes the engine actually
        # recorded, so the desk keeps updating itself as new trades land.
        try:
            self._apply_strategy_stats(snap.get("strategies") or [])
        except Exception as exc:
            ENGINE.logger.debug(f"strategy stats overlay failed: {exc}")
        # The base engine only reports trade statistics. Add the latest signal
        # evaluation so the Strategy Desk can explain readiness, the blocking
        # gate, and which S/R entry triggered (not just "waiting").
        try:
            self._apply_strategy_signals(snap.get("strategies") or [])
        except Exception as exc:
            ENGINE.logger.debug(f"strategy signal overlay failed: {exc}")
        # The base snapshot still labels every shared slot as short. Re-derive
        # each row from the slot's actual direction so ledger PnL, CAPITAL and
        # BROKER all agree, and so a long is never valued with the short formula.
        try:
            price = float(snap.get("price") or self.current_price or 0.0)
            long_upnl = short_upnl = 0.0
            long_contracts = short_contracts = 0.0
            long_open = short_open = 0
            main_entry_notional = 0.0
            main_gross = 0.0
            main_entry_fees = main_exit_fees = 0.0
            for row in snap.get("slots") or []:
                slot = self.slots.get(int(row.get("slot_no") or 0))
                occupied = bool(row.get("occupied"))
                direction = str(getattr(slot, "direction", "short")
                                or "short").lower() if slot else "short"
                row["long"] = bool(occupied and direction == "long")
                if not occupied:
                    continue
                entry = float(row.get("entry") or 0.0)
                size = float(row.get("size") or 0.0)
                sl_dist = float(row.get("sl_dist") or 0.0)
                if entry <= 0 or size <= 0 or price <= 0:
                    continue
                if row["long"]:
                    pnl_pct = (price / entry - 1.0) * 100.0
                    r_mult = (price - entry) / (sl_dist + 1e-9)
                    long_open += 1
                    long_contracts += size
                else:
                    pnl_pct = (entry - price) / entry * 100.0
                    r_mult = (entry - price) / (sl_dist + 1e-9)
                    short_open += 1
                    short_contracts += size
                parts = self._fee_adjusted_pnl_components(
                    entry, price, size, direction, float(
                        getattr(slot, "contract_size", 1.0) or 1.0)
                    if slot is not None else 1.0)
                main_entry_notional += entry * size
                main_gross += parts["gross"]
                main_entry_fees += parts["entry_fee"]
                main_exit_fees += parts["exit_fee"]
                upnl = parts["net"]
                row["gross_pnl_usd"] = parts["gross"]
                row["fees"] = parts["fees"]
                row["pnl_usd"] = round(upnl, 4)
                row["pnl_pct"] = round(pnl_pct, 4)
                row["r_mult"] = round(r_mult, 4)
                row["age_min"] = max(
                    0.0, (float(time.time()) - float(row.get("entry_time") or 0)) / 60.0)
                if row["long"]:
                    long_upnl += upnl
                else:
                    short_upnl += upnl
            # ---- include sub-market sleeve positions in broker totals ----
            sub_long_open = sub_short_open = 0
            sub_contracts = 0.0
            sub_upnl = 0.0
            sub_long_upnl = 0.0
            sub_short_upnl = 0.0
            sub_notional = 0.0
            sub_gross = sub_fees = 0.0
            sub_entry_fees = sub_exit_fees = 0.0
            for _slot in self.sub_market_slots.values():
                if str(_slot.get("status", "")).lower() != "open":
                    continue
                _side = str(_slot.get("side", SUB_MARKET_SIDE) or SUB_MARKET_SIDE).lower()
                _size = float(_slot.get("size", 0.0) or 0.0)
                _notional = float(_slot.get("notional", 0.0) or 0.0)
                _upnl = float(_slot.get("unrealized_pnl", 0.0) or 0.0)
                if _size <= 0:
                    continue
                _entry = float(_slot.get("entry_price", 0.0) or 0.0)
                _contract_size = float(_slot.get("contract_size", 1.0) or 1.0)
                _mark = float(_slot.get("mark_price", 0.0) or 0.0)
                if _entry > 0 and _mark > 0:
                    _parts = self._fee_adjusted_pnl_components(
                        _entry, _mark, _size, _side, _contract_size)
                    _upnl = _parts["net"]
                    _gross = _parts["gross"]
                    _entry_fee = _parts["entry_fee"]
                    _exit_fee = _parts["exit_fee"]
                    _fees = _parts["fees"]
                else:
                    _fees = float(_slot.get("unrealized_fees", 0.0) or 0.0)
                    _gross = _upnl + _fees
                    _entry_fee = _exit_fee = 0.0
                sub_contracts += _size
                sub_notional += (_notional or _entry * _size * _contract_size)
                sub_upnl += _upnl
                sub_gross += _gross
                sub_fees += _fees
                sub_entry_fees += _entry_fee
                sub_exit_fees += _exit_fee
                if _side == "long":
                    sub_long_open += 1
                    sub_long_upnl += _upnl
                else:
                    sub_short_open += 1
                    sub_short_upnl += _upnl
            broker = snap.get("broker") or {}
            total_net_upnl = long_upnl + short_upnl + sub_upnl
            total_entry_notional = main_entry_notional + sub_notional
            total_fees = main_entry_fees + main_exit_fees + sub_fees
            current_equity = float(
                snap.get("equity")
                or getattr(self, "account_equity", 0.0)
                or getattr(self, "free_margin", 0.0)
                or 0.0)
            upnl_pct = (total_net_upnl / current_equity * 100.0
                        if current_equity > 0 else 0.0)
            broker.update({
                "long_open": long_open + sub_long_open,
                "short_open": short_open + sub_short_open,
                "long_contracts": round(long_contracts, 4),
                "short_contracts": round(short_contracts, 4),
                "contracts": round(long_contracts + short_contracts + sub_contracts, 4),
                "sub_long_open": sub_long_open,
                "sub_short_open": sub_short_open,
                "sub_contracts": round(sub_contracts, 4),
                "sub_notional": round(sub_notional, 4),
                "sub_margin": round(self.sub_market_margin_used(), 4),
                "entry_notional": round(total_entry_notional, 4),
                "gross_upnl": round(main_gross + sub_gross, 4),
                "entry_fees": round(main_entry_fees + sub_entry_fees, 4),
                "exit_fees": round(main_exit_fees + sub_exit_fees, 4),
                "fees": round(total_fees, 4),
                "long_upnl": round(long_upnl + sub_long_upnl, 4),
                "short_upnl": round(short_upnl + sub_short_upnl, 4),
                "sub_upnl": round(sub_upnl, 4),
                "upnl": round(total_net_upnl, 4),
                "upnl_pct": round(upnl_pct, 4),
            })
            snap["broker"] = broker
            totals = snap.get("totals") or {}
            totals["upnl"] = round(long_upnl + short_upnl, 4)
            totals["daily_pct"] = round(self._daily_pnl_return_pct(), 4)
            totals["daily_pnl_rest"] = bool(getattr(self, "daily_pnl_rest", False))
            totals["net_upnl"] = round(total_net_upnl, 4)
            totals["net_upnl_pct"] = round(upnl_pct, 4)
            totals["fees"] = round(total_fees, 4)
            snap["totals"] = totals
        except Exception as exc:
            ENGINE.logger.debug(f"direction-aware snapshot failed: {exc}")
        try:
            longs, shorts = self._shadow_counts()
            snap["shadow"] = {
                "enabled": os.getenv("SHADOW_BOOK_ENABLED", "true").lower() in (
                    "1", "true", "yes", "on"),
                "active": len(self._shadow_positions),
                "long": int(longs), "short": int(shorts),
                "max": int(self._shadow_max),
                "closed": int(self._shadow_closed),
                "wins": int(self._shadow_wins),
                "open": [
                    {"id": p["id"], "strategy": p["strategy"],
                     "side": p["side"], "entry": p["entry"],
                     "tf": p["tf"], "sr": p["sr_level"],
                     "tp1": p["tp1"], "tp2": p["tp2"], "sl": p["sl"]}
                    for p in list(self._shadow_positions.values())[:50]
                ],
            }
        except Exception:
            snap["shadow"] = {"enabled": False, "active": 0, "long": 0,
                              "short": 0, "max": 0}
        try:
            snap["data"] = {
                "saved": int(getattr(self, "_saved_total", 0)),
                "clean_kept": int(getattr(self, "_clean_kept", 0)),
                "clean_dropped": int(getattr(self, "_clean_dropped", 0)),
                "clean_total": int(getattr(self, "_clean_total", 0)),
                "clean_at": float(getattr(self, "_clean_at", 0.0)),
                "rows": int(getattr(self, "_data_rows", 0)),
                "live": int(getattr(self, "_data_live", 0)),
                "paper": int(getattr(self, "_data_paper", 0)),
                "shadow": int(getattr(self, "_data_shadow", 0)),
                "telemetry": int(getattr(self, "_telem_saved", 0)),
                "telem_open": len(getattr(self, "_telem_samples", {}) or {}),
            }
        except Exception:
            snap["data"] = {}
        # Expose the Governor's indicator-aware tier so the Textual board can
        # show *why* a strategy is capped (ATR/RSI/Supertrend/volume filters),
        # not just the legacy evidence tier.
        try:
            from live.governor import LEVEL_REQS, GOVERNOR_TOL
            for row in snap.get("strategies") or []:
                verdict = self._governor_last.get(str(row.get("key") or ""))
                if verdict is None:
                    row["governor"] = None
                    continue
                row["governor"] = {
                    "cell": str(getattr(verdict, "cell", "")),
                    "source": str(getattr(verdict, "source", "")),
                    "level": int(getattr(verdict, "level", 0) or 0),
                    "indicator_level": int(getattr(verdict, "indicator_level", 0) or 0),
                    "leverage": float(getattr(verdict, "leverage", 0.0) or 0.0),
                    "trades": int(getattr(verdict, "trades", 0) or 0),
                    "wr": float(getattr(verdict, "wr", 0.0) or 0.0),
                    "avg_atr": float(getattr(verdict, "avg_atr", 0.0) or 0.0),
                    "avg_rsi": float(getattr(verdict, "avg_rsi", 0.0) or 0.0),
                    "avg_st": float(getattr(verdict, "avg_st", 0.0) or 0.0),
                    "avg_vol": float(getattr(verdict, "avg_vol", 0.0) or 0.0),
                    "filters": list(getattr(verdict, "indicator_filters", ()) or ()),
                }
            snap["governor"] = {
                "cells": len(self.governor.buckets),
                "tol": float(GOVERNOR_TOL),
                "direction_mode": self._direction_mode(),
                "entry_same_direction_gap_pct": float(getattr(
                    ENGINE, "ENTRY_SAME_DIRECTION_GAP_PCT", 1.5) or 0.0),
                "entry_opposite_direction_gap_pct": float(getattr(
                    ENGINE, "ENTRY_OPPOSITE_DIRECTION_GAP_PCT", 1.5) or 0.0),
                "ladder_entry_count": int(getattr(
                    ENGINE, "LADDER_ENTRY_COUNT", 30) or 30),
                "ladder_lower_band_pct": float(getattr(
                    ENGINE, "LADDER_ENTRY_LOWER_BAND_PCT", 1.0) or 0.0),
                "ladder_upper_band_pct": float(getattr(
                    ENGINE, "LADDER_ENTRY_UPPER_BAND_PCT", 4.0) or 0.0),
                "levels": {str(lev): {"trades": req[0], "wr": req[1]}
                           for lev, req in LEVEL_REQS.items()},
                # Pooled signal-type evidence shared by every strategy/TF.
                "cells_detail": [
                    {"cell": cell_key,
                     "trades": int(bucket.trades),
                     "wr": round(float(bucket.wr), 1),
                     "avg_r": round(float(bucket.avg_r), 3),
                     "avg_atr": round(float(bucket.avg_atr), 5),
                     "avg_rsi": round(float(bucket.avg_rsi), 1),
                     "avg_st": round(float(bucket.avg_st), 2),
                     "avg_vol": round(float(bucket.avg_vol), 2)}
                    for cell_key, bucket in sorted(
                        self.governor.buckets.items(),
                        key=lambda item: -item[1].trades)[:12]
                ],
            }
        except Exception:
            pass
        try:
            phase = self.phase_caps()
            ready = []
            raw = []
            for key, item in self._strategy_signal_state.items():
                if item.get("trigger"):
                    raw.append(key)
                if item.get("available"):
                    ready.append({
                        "key": key,
                        "side": item.get("side", ""),
                        "entry_type": item.get("entry_type", ""),
                        "sr_level": item.get("sr_level", ""),
                        "proximity_pct": float(item.get("proximity_pct", -100.0)),
                    })
            snap["signal_availability"] = {
                "phase": str(phase.get("phase", "")),
                "bias": str(phase.get("bias", "")),
                "raw_trigger_keys": sorted(raw),
                "ready": sorted(ready, key=lambda row: -row["proximity_pct"]),
                "ready_count": len(ready),
            }
        except Exception:
            snap["signal_availability"] = {"phase": "", "ready": [],
                                             "ready_count": 0}
        # Expose sub-market auto-sniper state so the Textual board can show
        # the active market (main vs sniped sub-market) and sniper status.
        try:
            sm_cfg = self._sub_market_config()
            sm_main = str(getattr(self, "sub_market_main_market",
                                  sm_cfg.get("main_market", DEFAULT_MARKET)))
            sm_scan = self.sub_market_scan or {}
            main_info = sm_scan.get(sm_main) if isinstance(sm_scan.get(sm_main), dict) else {}
            main_phase = main_macro_phase
            main_bias = main_macro_bias
            main_scan_phase, main_scan_bias = self._effective_phase(
                main_info, float(sm_cfg.get("min_score", 45)))
            picked_market = ""
            picked_strategy = ""
            picked_entry_type = ""
            picked_slot_no = None
            active_roll_id = ""
            picked_slot: dict = {}
            for slot_no, slot in sorted(self.sub_market_slots.items()):
                if slot.get("status") == "open" and slot.get("market"):
                    picked_market = str(slot.get("market"))
                    picked_strategy = str(slot.get("strategy", "") or "")
                    picked_entry_type = str(slot.get("entry_type", "") or "")
                    picked_slot_no = int(slot_no)
                    active_roll_id = str(slot.get("roll_id", "") or "")
                    picked_slot = dict(slot)
                    break
            if not picked_market:
                for sym, info in sm_scan.items():
                    if sym in (sm_main, str(self.market)):
                        continue
                    if isinstance(info, dict):
                        picked_market = str(sym)
                        break
            sub_info = sm_scan.get(picked_market) if picked_market else {}
            sub_info = sub_info if isinstance(sub_info, dict) else {}
            allowed_sub_sides = self._sub_allowed_sides(sm_cfg)
            sub_side = str(picked_slot.get("side")
                           or sub_info.get("side")
                           or allowed_sub_sides[0]).strip().lower()
            if sub_side not in ("long", "short"):
                sub_side = allowed_sub_sides[0]
            if sub_info:
                sub_info = self._sub_side_info(
                    sub_info, sub_side,
                    float(sm_cfg.get("min_score", 45.0) or 45.0))
            ctx_info = sub_info
            if (picked_slot
                    and str(sub_info.get("atr_state") or "NO_DATA") == "NO_DATA"):
                ctx_info = {**picked_slot, **sub_info}
            sub_phase, sub_bias = self._effective_phase(
                sub_info or picked_slot, float(sm_cfg.get("min_score", 45)))
            sub_scope = (f"SUB_LONG:{picked_market}" if sub_side == "long"
                         else f"SUB:{picked_market}")
            sub_light = self._phase_sequence_for_side(
                sub_scope, sub_phase, sub_side, advance=False,
                kdj=self._traffic_kdj_from_info(ctx_info),
                atr_spike=self._traffic_atr_spike_from_info(ctx_info),
            ) if picked_market else self._advance_traffic_light(None, "NEUTRAL")
            if not picked_strategy:
                picked_strategy = str(sub_info.get("strategy", "") or "")
                picked_entry_type = str(sub_info.get("entry_type", "") or "")
            active_sub_id = (self._sub_slot_name(picked_slot_no)
                             if picked_slot_no is not None else "")
            next_slot = self.sub_market_slot_available()
            picked_sub_id = (active_sub_id if active_sub_id else
                             (self._sub_slot_name(next_slot)
                              if next_slot is not None else ""))
            phase_views = self._build_sub_phase_views(
                sm_cfg, sm_scan, sm_main, str(self.market))
            snap["main_slots"] = {}
            for _slot_no in (1, 2):
                _slot = self.slots.get(_slot_no)
                if _slot is not None:
                    snap["main_slots"][f"slot_{_slot_no}"] = {
                        "budget_pct": round(
                            float(getattr(_slot, "budget_pct", 0.0) or 0.0) * 100.0, 2),
                        "max_lev": round(
                            float(getattr(_slot, "max_lev", 0.0) or 0.0), 2),
                    }
            snap["sub_market"] = {
                "active_market": str(self.market),
                "active_sub_id": active_sub_id,
                "active_roll_id": active_roll_id,
                "active_sub_market": picked_market if picked_slot_no is not None else "",
                "picked_sub_id": picked_sub_id,
                "roll_seq": int(getattr(self, "sub_market_roll_seq", 0) or 0),
                "main_market": sm_main,
                "auto_snipe": bool(getattr(self, "sub_market_auto_snipe", False)
                                   or sm_cfg.get("enabled", False)),
                "mode": str(sm_cfg.get("sub_markets_mode", "auto")),
                "direction_mode": self._sub_direction_mode(sm_cfg),
                "sub_markets": list(sm_cfg.get("sub_markets", [])),
                "min_score": float(sm_cfg.get("min_score", 45)),
                "leverage": int(sm_cfg.get("leverage", 5) or 5),
                "budget_pct": float(sm_cfg.get("budget_pct", 60)),
                "slot_margin_pct": float(sm_cfg.get("slot_margin_pct", 20)),
                "sl_pct": float(sm_cfg.get("sl_pct", 2.0) or 2.0),
                "tp_pct": float(sm_cfg.get("tp_pct", 2.0) or 2.0),
                "tp2_pct": float(sm_cfg.get("tp2_pct", 10.0) or 10.0),
                "margin_used": round(self.sub_market_margin_used(), 4),
                "margin_budget": round(
                    max(0.0, float(getattr(self, "free_margin", 0.0) or 0.0))
                    * float(sm_cfg.get("budget_pct", 60)) / 100.0, 4),
                "main_phase": main_phase,
                "main_bias": main_bias,
                "main_scan_phase": main_scan_phase,
                "main_scan_bias": main_scan_bias,
                "main_score": float(main_info.get("score", 0.0) or 0.0),
                "picked_market": picked_market,
                "picked_side": sub_side if picked_market else "",
                "picked_phase": sub_phase,
                "picked_bias": sub_bias,
                "picked_raw_phase": sub_light.get("raw_phase", sub_phase),
                "picked_light": sub_light.get("light", "RED"),
                "picked_sequence_met": bool(
                    sub_light.get("sequence_met", False)),
                "picked_permission_allowed": bool(
                    sub_light.get("permission_allowed", False)),
                "picked_entry_allowed": bool(
                    sub_light.get("entry_allowed", False)),
                "picked_scale_allowed": bool(
                    sub_light.get("scale_allowed", False)),
                "picked_light_reason": str(
                    sub_light.get("reason", "") or ""),
                "picked_kdj_state": str(
                    sub_light.get("kdj_state")
                    or sub_info.get("kdj_state") or "NO_DATA"),
                "picked_kdj_j": (sub_light.get("kdj_j")
                                  if sub_light.get("kdj_j") is not None
                                  else sub_info.get("kdj_j")),
                "picked_kdj_slope": (sub_light.get("kdj_slope")
                                      if sub_light.get("kdj_slope") is not None
                                      else sub_info.get("kdj_slope")),
                "picked_kdj_continuation": bool(
                    sub_light.get("kdj_continuation")
                    or sub_info.get("kdj_continuation", False)),
                "picked_kdj_exhaustion": bool(
                    sub_light.get("kdj_exhaustion")
                    or sub_info.get("kdj_exhaustion", False)),
                "atr_state": str(sub_info.get("atr_state")
                                 or picked_slot.get("atr_state") or "NO_DATA"),
                "atr_spike": bool(sub_info.get("atr_spike",
                                               picked_slot.get("atr_spike", False))),
                "atr_direction": str(sub_info.get("atr_direction")
                                     or picked_slot.get("atr_direction")
                                     or "neutral"),
                "atr_magnitude": (sub_info.get("atr_magnitude")
                                  if sub_info.get("atr_magnitude") is not None
                                  else picked_slot.get("atr_magnitude")),
                "atr_slope_pct": (sub_info.get("atr_slope_pct")
                                  if sub_info.get("atr_slope_pct") is not None
                                  else picked_slot.get("atr_slope_pct")),
                "atr_slope_stiff": bool(sub_info.get("atr_slope_stiff",
                                                     picked_slot.get("atr_slope_stiff", False))),
                "atr_atr_pct": (sub_info.get("atr_atr_pct")
                                if sub_info.get("atr_atr_pct") is not None
                                else picked_slot.get("atr_atr_pct")),
                "picked_score": float(sub_info.get("score", 0.0) or 0.0),
                "picked_strategy": picked_strategy,
                "picked_entry_type": picked_entry_type,
                "picked_exhaustion": float(sub_info.get("exhaustion", 0.0) or 0.0),
                "picked_exhausted": bool(sub_info.get("exhausted", False)),
                "picked_exhaust_reasons": list(sub_info.get("exhaust_reasons") or []),
                "exhaustion_guard": bool(sm_cfg.get("exhaustion_guard", True)),
                "exhaustion_score": float(sm_cfg.get("exhaustion_score", 60.0) or 60.0),
                "training": self._sub_market_training_snapshot(
                    sm_cfg, picked_market, main_info),
                "sol_priors": self._sub_market_sol_priors_snapshot(),
                "strategy_side": SUB_MARKET_SIDE,
                "phase_views": phase_views,
                "phase_view_interval_sec": 3,
                "scan": sm_scan,
                "scan_ts": self.sub_market_scan_ts,
                "slots": {str(slot_no): dict(slot) for slot_no, slot
                          in sorted(self.sub_market_slots.items())},
                "slots_open_count": self.sub_market_open_count(),
                "slots_total_notional": self.sub_market_total_notional(),
            }
        except Exception:
            snap["sub_market"] = {}
        # Price reaction zone context for the Textual board: current zone
        # level, bias, approach direction, and distance from current price.
        try:
            snap["price_reaction"] = self._price_reaction_context()
        except Exception:
            snap["price_reaction"] = {"enabled": False}
        return snap

    # ------------------------------------------------------------------
    # Slot on/off switches (retained {slot, strategy on/off} feature)
    # ------------------------------------------------------------------
    def _slot_switch_file(self) -> Path:
        return PKG_DIR / "strategy_pool" / "slots.json"

    def _init_slot_switches(self) -> None:
        disabled = _env_set("DISABLED_SLOTS") or set()
        self.slot_enabled: dict[int, bool] = {}
        try:
            saved = json.loads(self._slot_switch_file().read_text(encoding="utf-8"))
            for raw in saved.get("disabled", []):
                disabled.add(str(int(raw)))
        except (OSError, ValueError):
            pass
        for slot_no in self.slots:
            self.slot_enabled[int(slot_no)] = str(int(slot_no)) not in disabled

    async def set_market(self, market: str) -> dict:
        """Switch the bot market only after every account is flat and configured."""
        selected = str(market or "").strip()
        markets = getattr(self.exchange, "markets", {}) or {}
        spec = markets.get(selected)
        if (not spec or not spec.get("active", True) or not spec.get("swap")
                or str(spec.get("settle", "")).lower() != str(self.settle).lower()):
            return {"status": "error", "message": "Select an active USDT perpetual market."}
        if selected == self.market:
            return {"status": "ok", "message": f"Bot market is already {selected}."}
        if (self._has_open_exposure()
                or bool(getattr(self, "_shadow_positions", {}))):
            return {"status": "error",
                    "message": "Close all live and shadow trades before changing market."}
        if getattr(self, "waiting_queue", None):
            self.waiting_queue.clear()

        from live.copier_trading import prepare_copier_account
        from live.copier_wallet import CopierWallet
        from live.follower_vault import FollowerVault
        wallet = CopierWallet()
        if self.telegram and self.telegram.enabled:
            registry = self.telegram.load_user_registry()
            vault = FollowerVault()
            for user_id, row in registry.items():
                if (not isinstance(row, dict) or row.get("status") != "approved"
                        or row.get("slot") is None):
                    continue
                if wallet.open_copier_positions(user_id) or wallet.open_copier_order_ids(user_id):
                    return {"status": "error",
                            "message": f"Copier {user_id} has open exposure or protection."}
                keys = vault.get(user_id)
                if not keys:
                    return {"status": "error",
                            "message": f"Copier {user_id} has no saved API credentials."}
                follower = None
                try:
                    follower = ENGINE.ccxtpro.gate({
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
                    await prepare_copier_account(follower, selected, 5)
                except Exception as exc:
                    return {"status": "error",
                            "message": f"Copier {user_id} setup failed; market unchanged ({type(exc).__name__})."}
                finally:
                    if follower is not None:
                        try:
                            await follower.close()
                        except Exception:
                            pass

        if not self.dry_run:
            try:
                positions = await self.exchange.fetch_positions()
                if any(abs(float(row.get("contracts", row.get("size", 0)) or 0)) > 1e-12
                       for row in positions or []):
                    return {"status": "error",
                            "message": "Master account has an open futures position; market unchanged."}
                regular = await self.exchange.fetch_open_orders()
                native = getattr(self.exchange, "privateFuturesGetSettlePriceOrders", None)
                triggers = (await native({"settle": self.settle, "status": "open"})
                            if native else await self.exchange.fetch_open_orders(
                                None, params={"trigger": True}))
                if regular or triggers:
                    return {"status": "error",
                            "message": "Master account has open orders; market unchanged."}
                await prepare_copier_account(self.exchange, selected, 5)
            except Exception as exc:
                return {"status": "error",
                        "message": f"Master API setup failed; market unchanged ({type(exc).__name__})."}

        data_dir = self._market_data_directory(selected)
        has_history = ((data_dir / "governor_state.json").is_file()
                       or (data_dir / "trade_data.csv").is_file())
        data_dir.mkdir(parents=True, exist_ok=True)
        settings = {"schema": "vultr.market-settings.v1", "market": selected}
        temporary = MARKET_SETTINGS_FILE.with_suffix(".json.tmp")
        try:
            MARKET_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(settings, indent=2) + "\n",
                                 encoding="utf-8")
            os.chmod(temporary, 0o600)
            os.replace(temporary, MARKET_SETTINGS_FILE)
        except OSError as exc:
            return {"status": "error", "message": f"Could not save market setting: {exc}"}

        self.market = selected
        ENGINE.MARKET = selected
        self._market_data_dir = data_dir
        self._phase_sequence_state_file = Path(
            os.getenv("V14_PHASE_SEQUENCE_STATE_PATH")
            or (data_dir / "phase_sequences.json")
        )
        self._phase_sequences = self._load_phase_sequences()
        self.governor_file = str(data_dir / "governor_state.json")
        self.governor = Governor()
        if has_history:
            self.governor.load(self.governor_file)
        self._journal_path = None
        self._journal_mode_cached = None
        self._root_csv_sig_cache = None
        self._csv_stats_sig = None
        self._csv_stats_cache = {}
        self._strategy_signal_state = {}
        self._init_shadow_book()
        self.current_price = 0.0
        self.last_market_data_time = 0.0
        self.market_state = 0
        self._journal_mode = "shadow"
        prior_live = bool(not self.dry_run or getattr(self, "_pre_switch_live", False))
        if not has_history:
            # A market with no history starts in paper mode and must build its
            # own shadow evidence before any live order is allowed.
            self._pre_switch_live = prior_live
            resume_live = False
        else:
            resume_live = prior_live
        self.dry_run = not resume_live
        self._journal_mode = self._learning_mode(
            bool(self.dry_run),
            shadow=os.getenv("SHADOW_MODE", "").lower() in (
                "1", "true", "yes"))
        self._journal_path = None
        self._journal_mode_cached = None
        os.environ["DRY_RUN"] = "true" if self.dry_run else "false"
        self._persist_run_mode(resume_live)
        self._record_data_counts()
        return {"status": "ok",
                "message": f"Bot market set to {selected}; new market starts in shadow/paper mode.",
                "market": selected, "market_history": bool(has_history)}

    def _persist_slot_switches(self) -> None:
        try:
            disabled = sorted(str(n) for n, on in self.slot_enabled.items() if not on)
            self._slot_switch_file().write_text(
                json.dumps({"schema": "vultr.slot_switches.v1",
                            "disabled": disabled}, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _slot_is_enabled(self, slot: Any) -> bool:
        return bool(self.slot_enabled.get(int(slot.slot_no), True))

    def set_slot_enabled(self, slot_no: int, enabled: bool) -> dict:
        slot_no = int(slot_no)
        if slot_no not in self.slots:
            return {"status": "error", "message": f"unknown slot {slot_no}"}
        slot = self.slots[slot_no]
        if not enabled and getattr(slot, "occupied", False):
            return {"status": "error",
                    "message": f"SLOT-{slot_no:02d} has an open trade; close it first"}
        self.slot_enabled[slot_no] = bool(enabled)
        self._persist_slot_switches()
        state = "ENABLED" if enabled else "DISABLED"
        ENGINE.dash_logger.info(f"⚙️  [SLOT SWITCH] SLOT-{slot_no:02d} -> {state}")
        return {"status": "ok", "slot": slot_no, "enabled": bool(enabled),
                "message": f"SLOT-{slot_no:02d} {state.lower()}"}

    def slot_switch_rows(self) -> list[dict]:
        rows = []
        for slot_no in sorted(self.slots):
            slot = self.slots[slot_no]
            rows.append({
                "slot": int(slot_no),
                "enabled": self._slot_is_enabled(slot),
                "occupied": bool(getattr(slot, "occupied", False)),
                "long": False,
                "tier": int(getattr(slot, "tier", 0)),
                "max_lev": float(getattr(slot, "max_lev", 0.0)),
                "conviction": str(getattr(slot, "conviction", "")),
                "strat": str(getattr(slot, "active_strat_key", "") or ""),
            })
        return rows

    def _force_price_reaction_active(self) -> None:
        """Enforce the fixed-trust signal invariant after state reloads."""
        pr_profile = self.strategy_pool.get("PRICE_REACTION")
        if pr_profile is not None:
            pr_profile.enabled = True
            pr_profile.reduced = False

    def _enforce_strategy_cap(self) -> None:
        """Never run more than the configured number of live strategies.

        Launch selection and the bulk toggle both enforce the cap, but a
        pre-existing stats file can still contain more enabled flags. Keep a
        deterministic first-N set so a restart cannot bypass the limit.
        PRICE_REACTION is reserved because it is always active.
        """
        from live import strategy_pool as catalog
        self._force_price_reaction_active()
        enabled = sorted(key for key, profile in self.strategy_pool.items()
                         if getattr(profile, "enabled", False))
        if len(enabled) <= catalog.MAX_ENABLED_STRATEGIES:
            return
        required = ({"PRICE_REACTION"}
                    if "PRICE_REACTION" in self.strategy_pool else set())
        optional = [key for key in enabled if key not in required]
        keep = required | set(optional[:max(
            0, int(catalog.MAX_ENABLED_STRATEGIES) - len(required))])
        for key, profile in self.strategy_pool.items():
            profile.enabled = key in keep
        self._force_price_reaction_active()
        ENGINE.dash_logger.info(
            f"⚙️  [STRATEGY CAP] {len(enabled)} saved strategies exceeded "
            f"{catalog.MAX_ENABLED_STRATEGIES}; kept {len(keep)} enabled.")
        self.save_statistics()
        self._persist_live_selection()

    def _launch_selection(self) -> Optional[set[str]]:
        """The plugin set the launcher asked to run, or None when unconstrained."""
        enabled = _env_set("ENABLED_STRATEGIES")
        if enabled is None:
            from live import strategy_pool as catalog
            if catalog.selection_is_all_off():
                enabled = set()
            else:
                selected = {key for key in catalog.load_selection()
                            if key in self.plugin_strategies}
                enabled = selected or None
        if enabled is None:
            return None
        return set(enabled) & set(self.plugin_strategies)

    def _enforce_launch_selection(self) -> None:
        """Make an explicit launch selection beat stale saved live toggles.

        load_statistics() restores every saved on/off flag, which would let an
        old stats file override the strategies picked in start_bot. Re-apply
        the launcher's selection here unless the stats were saved for exactly
        the same selection (then the user's live toggles are intentional).
        """
        launch_selected = self._launch_selection()
        if launch_selected is None:
            return
        saved_selection = self._saved_strategy_selection()
        if saved_selection == launch_selected:
            # Keep the user's live on/off toggles, but never let non-plugin
            # placeholders or stale strategies outside this launch selection
            # run.
            for key, profile in self.strategy_pool.items():
                if (key not in self.plugin_strategies
                        or key not in launch_selected):
                    profile.enabled = False
            return
        # A different selection was launched: the launcher's choice wins over
        # stale toggles. Members of the new selection start enabled; everything
        # else, including base-engine placeholders, stays off.
        for key, profile in self.strategy_pool.items():
            profile.enabled = key in launch_selected

    def _install_plugin_pool(self) -> None:
        from live import strategy_pool as catalog
        profile_cls = type(next(iter(self.strategy_pool.values())))
        # The base engine evaluates all built-in keys before the plugin hook.
        # Keep those profiles registered as disabled placeholders so a selected
        # subset can live in strategies/ without breaking legacy dispatch code.
        base_pool = dict(self.strategy_pool)
        for profile in base_pool.values():
            profile.enabled = False
        # Pure v14.10: only the S/R plugins that actually live in strategies/
        # survive. The base engine's built-in v14.9 profiles stay constructed
        # (legacy dispatch still indexes them), but they are removed from the
        # exposed pool so the menu/dashboard show only the v14.10 set.
        for key in list(base_pool):
            if key not in self.plugin_strategies:
                del base_pool[key]
        for key, plugin in self.plugin_strategies.items():
            base_pool[key] = _profile_from_plugin(plugin.META, profile_cls)
            entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"].get(key)
            if entry:
                metrics = catalog.catalog_profile_metrics(entry, {
                    "win_rate": plugin.META.win_rate,
                    "max_dd": plugin.META.max_dd,
                })
                base_pool[key].win_rate = metrics["win_rate"]
                base_pool[key].max_dd = metrics["max_dd"]
                base_pool[key].annual_trades = metrics.get("annual_trades")
                if entry.get("name"):
                    base_pool[key].name = str(entry["name"])
        self.strategy_pool = base_pool
        for key, tier in self._tier_overrides().items():
            if key in self.strategy_pool:
                self.strategy_pool[key].tier = tier
        enabled = _env_set("ENABLED_STRATEGIES")
        # An explicit launch selection is authoritative for which strategies may
        # run. The stats file only remembers live on/off toggles; it must not
        # resurrect symbols the launcher did not select.
        launch_selected = None
        # The launcher writes strategy_pool/selection.json. Honour it when it
        # contains installed plugins so a validated subset actually runs.
        if enabled is None:
            if catalog.selection_is_all_off():
                enabled = set()
            else:
                selected = {key for key in catalog.load_selection()
                            if key in self.plugin_strategies}
                if selected:
                    enabled = selected
        if enabled is not None:
            launch_selected = set(enabled) & set(self.plugin_strategies)
        # Remember the scope the user launched with, independent of live
        # on/off toggles, so restarts can tell "same pool" from "new pool".
        self._selection_scope = launch_selected
        disabled = _env_set("DISABLED_STRATEGIES") or set()
        if enabled is not None:
            disabled = (set(self.plugin_strategies) - enabled) | disabled
        reduced = _env_set("REDUCED_STRATEGIES") or set()
        saved_states = self._saved_strategy_states()
        saved_selection = self._saved_strategy_selection()
        # Live on/off toggles are only meaningful for the selection they were
        # saved under. A different launch selection must win over old stats.
        reuse_saved_states = (launch_selected is None
                              or (saved_selection is not None
                                  and saved_selection == launch_selected))
        for key, plugin in self.plugin_strategies.items():
            meta = plugin.META
            profile = self.strategy_pool[key]
            profile.enabled = meta.default_enabled if enabled is None else key in enabled
            if key in disabled:
                profile.enabled = False
            if key in saved_states:
                if (reuse_saved_states
                        and (launch_selected is None
                             or key in launch_selected)):
                    profile.enabled = saved_states[key]
            if key in reduced:
                profile.reduced = True
        self._force_price_reaction_active()

    def _saved_strategy_states(self) -> Dict[str, bool]:
        """Read the last saved live on/off state, if the stats file exists."""
        try:
            with open(getattr(self, "stats_file", None)
                      or os.getenv("STATS_FILE", "/root/v14-bot/bot_statistics.json")) as f:
                strategies = json.load(f).get("strategies", {})
            return {key: bool(value["enabled"]) for key, value in strategies.items()
                    if "enabled" in value}
        except Exception:
            return {}

    def _saved_strategy_selection(self) -> Optional[set[str]]:
        """Return the selection the saved on/off states were recorded under."""
        try:
            with open(getattr(self, "stats_file", None)
                      or os.getenv("STATS_FILE", "/root/v14-bot/bot_statistics.json")) as f:
                saved = json.load(f).get("strategy_selection")
            if not saved:
                return None
            return {str(key).strip() for key in saved if str(key).strip()}
        except Exception:
            return None

    def _saved_states_apply(self) -> bool:
        """True when saved on/off flags belong to this launch's selection."""
        scope = getattr(self, "_selection_scope", None)
        if scope is None:
            return True
        saved_scope = self._saved_strategy_selection()
        return saved_scope is not None and saved_scope == set(scope)

    def load_statistics(self) -> None:
        """Load stats, but never let stale toggles override launch selection."""
        before = {key: profile.enabled for key, profile in self.strategy_pool.items()}
        super().load_statistics()
        if not self._saved_states_apply():
            for key, profile in self.strategy_pool.items():
                if key in before:
                    profile.enabled = before[key]
        self._force_price_reaction_active()

    @staticmethod
    def _tier_overrides() -> Dict[str, int]:
        out: Dict[str, int] = {}
        for item in os.getenv("STRATEGY_TIER_OVERRIDES", "").split(","):
            if not item.strip() or ":" not in item:
                continue
            key, raw_tier = item.split(":", 1)
            try:
                out[key.strip()] = max(1, min(5, int(raw_tier.strip())))
            except ValueError:
                continue
        return out

    def _enabled_plugins(self) -> Iterable[tuple[str, Any]]:
        for key, plugin in self.plugin_strategies.items():
            if self.strategy_pool[key].enabled:
                yield key, plugin
    def _shadow_only_keys(self) -> set[str]:
        cache = getattr(self, "_shadow_only_cache", None)
        if cache is not None:
            return cache
        raw = os.getenv("SHADOW_ONLY_STRATEGIES", "").strip()
        if raw:
            keys = {part.strip().upper() for part in raw.split(",")
                    if part.strip()}
        else:
            try:
                from live.strategy_pool import load_shadow_only
                keys = set(load_shadow_only())
            except Exception:
                keys = set()
        self._shadow_only_cache = keys
        return keys

    def _shadow_plugins(self) -> Iterable[tuple[str, Any]]:
        """Enabled live strategies plus shadow-only SR trainers."""
        seen: set[str] = set()
        for key, plugin in self._enabled_plugins():
            seen.add(key)
            yield key, plugin
        for key, plugin in self.plugin_strategies.items():
            if key in seen or key not in self._shadow_only_keys():
                continue
            yield key, plugin

    def _refresh_plugin_strategies(self) -> None:
        """Pick up strategy files added after the engine started."""
        refreshed = discover_strategies(self.plugin_dir)
        refreshed.update(discover_strategies(SHADOW_STRATEGY_DIR))
        added = False
        for key, plugin in refreshed.items():
            if key in self.plugin_strategies:
                continue
            self.plugin_strategies[key] = plugin
            profile_cls = type(next(iter(self.strategy_pool.values())))
            meta = plugin.META
            self.strategy_pool[key] = _profile_from_plugin(meta, profile_cls)
            self.strategy_pool[key].enabled = False
            dash_logger = ENGINE.dash_logger
            dash_logger.info(f"🧩 [LIVE STRATEGY POOL] Registered {key}; enable it with the [G] shortcut.")
            added = True
        if added:
            self._force_price_reaction_active()
            self._enforce_strategy_cap()

    async def handle_socket_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._refresh_plugin_strategies()
        await super().handle_socket_client(reader, writer)

    def _sync_price_reaction_price(self) -> None:
        """Feed unique live prices into the tracker so approach direction works."""
        tracker = self._price_reaction
        price = float(getattr(self, "current_price", 0.0) or 0.0)
        if tracker is None or price <= 0:
            return
        last = float(getattr(self, "_price_reaction_last_price", 0.0) or 0.0)
        if abs(price - last) <= max(1e-9, price * 1e-8):
            return
        tracker.update_price(price)
        self._price_reaction_last_price = price

    def _price_reaction_context(self, df_1m=None) -> dict:
        if (df_1m is not None and self._price_reaction is not None
                and self.current_price > 0):
            self._price_reaction.update_market(df_1m, self.current_price)
        self._sync_price_reaction_price()
        ctx = self._price_reaction.get_context(
            self.current_price,
            str(getattr(self, "SUB_MARKET_SIDE", "short")),
        ) if (self._price_reaction is not None and self.current_price > 0) else None
        if ctx is None:
            return {"enabled": False}
        try:
            from live.strategies.price_reaction import idle_proximity
            prox_pct = idle_proximity(
                {"enabled": True, "zone_center": ctx.zone_center,
                 "zone_lo": ctx.zone_lo, "zone_hi": ctx.zone_hi,
                 "source": ctx.source},
                float(self.current_price or 0.0))
        except Exception:
            prox_pct = -100.0
        return {
            "enabled": True,
            "zone_center": ctx.zone_center,
            "zone_lo": ctx.zone_lo,
            "zone_hi": ctx.zone_hi,
            "proximity_pct": prox_pct,
            "touches": ctx.touches,
            "reversal_rate": ctx.reversal_rate,
            "bounce_rate": ctx.bounce_rate,
            "reject_rate": ctx.reject_rate,
            "continue_rate": ctx.continue_rate,
            "chop_rate": ctx.chop_rate,
            "bias": ctx.bias,
            "in_zone": ctx.in_zone,
            "approach_dir": ctx.approach_dir,
            "confirmation_score": ctx.confirmation_score,
            "size_multiplier": self._price_reaction.size_multiplier(
                self.current_price,
                str(getattr(self, "SUB_MARKET_SIDE", "short")),
            ),
            "reversal_confidence": ctx.reversal_confidence,
            "avg_volume_ratio": ctx.avg_volume_ratio,
            "avg_approach_speed": ctx.avg_approach_speed,
            "sweep_rate": ctx.sweep_rate,
            "breakout_risk": bool(ctx.breakout_risk),
            "tpo_count": ctx.tpo_count,
            "tpo_density": ctx.tpo_density,
            "tpo_accepted": bool(ctx.tpo_accepted),
            "source": ctx.source,
            "live_score": ctx.live_score,
            "delta_balance": ctx.delta_balance,
            "live_zone_count": ctx.live_zone_count,
            "current_confirms_learned": bool(ctx.current_confirms_learned),
            "live_zone_bias": ctx.live_zone_bias,
            "live_zone_center": ctx.live_zone_center,
            "learned_zone_bias": ctx.learned_zone_bias,
            "learned_zone_center": ctx.learned_zone_center,
            "bottom_candidate": ctx.bottom_candidate,
            "bottom_confidence": ctx.bottom_confidence,
            "next_lower_center": ctx.next_lower_center,
            "next_lower_lo": ctx.next_lower_lo,
            "next_lower_hi": ctx.next_lower_hi,
            "next_lower_touches": ctx.next_lower_touches,
            "next_lower_reversal_rate": ctx.next_lower_reversal_rate,
            "next_lower_reach_probability": ctx.next_lower_reach_probability,
            "next_lower_reach_attempts": ctx.next_lower_reach_attempts,
            "next_lower_reached": ctx.next_lower_reached,
            "next_lower_reach_horizon_bars": ctx.next_lower_reach_horizon_bars,
            "next_lower_distance_pct": ctx.next_lower_distance_pct,
        }

    def _sub_market_key(self, market: str) -> str:
        """Sanitize a market symbol into a filesystem-safe key."""
        return "".join(
            ch if ch.isalnum() else "_" for ch in str(market)).strip("_").upper()

    def _sub_price_reaction_tracker(self, market: str) -> PriceReactionTracker:
        """Lazy per-SUB-market tracker loading a market-specific map.

        Files: live/learning_data/price_reaction_<KEY>_(summary|watchlist).json
        and a per-market reaction log live_reactions_<KEY>.jsonl. If no map
        exists for the SUB symbol the tracker stays empty (zones=[]) so the
        context resolves neutral -- SOL zones are never reused here.
        """
        key = self._sub_market_key(market)
        tracker = self._sub_price_reaction_trackers.get(market)
        if tracker is not None:
            return tracker
        tracker = PriceReactionTracker(
            watchlist_path=f"live/learning_data/price_reaction_{key}_watchlist.json",
            reaction_log_path=f"live/learning_data/live_reactions_{key}.jsonl",
        )
        tracker.summary_path = (
            f"live/learning_data/price_reaction_{key}_summary.json")
        tracker.reload()
        self._sub_price_reaction_trackers[market] = tracker
        return tracker

    def _sub_price_reaction_context(self, market: str, price: float,
                                    side: str = SUB_MARKET_SIDE,
                                    df_1m: pd.DataFrame | None = None) -> dict:
        """Silent price-reaction context for a SUB market.

        Advisory/sizing input only: never a hard gate, never displayed.
        Uses the same latest-candle S/R detector as MAIN, with any learned map
        retained as fallback/support. Returns enabled=False only when neither a
        live level nor a learned map exists, so existing gates are unchanged.
        """
        if price <= 0 or not market:
            return {"enabled": False, "market": str(market)}
        try:
            tracker = self._sub_price_reaction_tracker(market)
            if df_1m is not None:
                tracker.update_market(df_1m, float(price))
            has_map = bool(tracker.zones or tracker.live_zones)
            if not has_map:
                return {"enabled": False, "market": str(market)}
            last_prices = getattr(self, "_sub_price_reaction_last_price", None)
            if not isinstance(last_prices, dict):
                last_prices = {}
                self._sub_price_reaction_last_price = last_prices
            last_price = float(last_prices.get(market, 0.0) or 0.0)
            if abs(float(price) - last_price) > max(
                    1e-9, float(price) * 1e-8):
                tracker.update_price(float(price))
                last_prices[market] = float(price)
            ctx = tracker.get_context(float(price), side)
        except Exception:
            return {"enabled": False, "market": str(market)}
        try:
            from live.strategies.price_reaction import idle_proximity
            prox_pct = idle_proximity(
                {"enabled": True, "zone_center": ctx.zone_center,
                 "zone_lo": ctx.zone_lo, "zone_hi": ctx.zone_hi,
                 "source": ctx.source},
                float(price or 0.0))
        except Exception:
            prox_pct = -100.0
        return {
            "enabled": True,
            "market": str(market),
            "zone_center": ctx.zone_center,
            "zone_lo": ctx.zone_lo,
            "zone_hi": ctx.zone_hi,
            "proximity_pct": prox_pct,
            "touches": ctx.touches,
            "reversal_rate": ctx.reversal_rate,
            "bounce_rate": ctx.bounce_rate,
            "reject_rate": ctx.reject_rate,
            "continue_rate": ctx.continue_rate,
            "chop_rate": ctx.chop_rate,
            "bias": ctx.bias,
            "in_zone": ctx.in_zone,
            "approach_dir": ctx.approach_dir,
            "confirmation_score": ctx.confirmation_score,
            "size_multiplier": tracker.size_multiplier(float(price), side),
            "source": ctx.source,
            "live_score": ctx.live_score,
            "delta_balance": ctx.delta_balance,
            "live_zone_count": ctx.live_zone_count,
            "current_confirms_learned": bool(ctx.current_confirms_learned),
            "live_zone_bias": ctx.live_zone_bias,
            "live_zone_center": ctx.live_zone_center,
            "learned_zone_bias": ctx.learned_zone_bias,
            "learned_zone_center": ctx.learned_zone_center,
            "bottom_candidate": ctx.bottom_candidate,
            "bottom_confidence": ctx.bottom_confidence,
            "next_lower_center": ctx.next_lower_center,
            "next_lower_lo": ctx.next_lower_lo,
            "next_lower_hi": ctx.next_lower_hi,
            "next_lower_reach_probability": ctx.next_lower_reach_probability,
            "next_lower_reach_attempts": ctx.next_lower_reach_attempts,
            "next_lower_reached": ctx.next_lower_reached,
            "next_lower_distance_pct": ctx.next_lower_distance_pct,
        }

    def _plugin_context(self, df_1m: pd.DataFrame, current_price: float,
                        lookback_high: float, strict: bool, relaxed: bool,
                        builtin_triggers: Iterable[str] = ()) -> dict[str, Any]:
        signature = (len(df_1m), int(df_1m["timestamp"].iloc[-1]))
        cache = getattr(self, "_plugin_feature_cache", None)
        if cache is None or getattr(self, "_plugin_cache_signature", None) != signature:
            from sim.feature_cache import build_feature_cache
            cache = build_feature_cache(df_1m)
            self._plugin_feature_cache = cache
            self._plugin_cache_signature = signature
        try:
            mode = str(self._direction_mode() or "").strip().lower()
        except Exception:
            mode = ""
        return {
            "price": current_price,
            "lookback_high": lookback_high,
            "strict": strict,
            "relaxed": relaxed,
            "side": mode if mode in ("long", "short") else "",
            "macro_pass": self.macro_pass,
            "bull_regime": bool(getattr(self, "bull_regime", False)),
            "market_state": int(getattr(self, "market_state", 0) or 0),
            "phase": str((self.phase_caps() or {}).get("phase", "")),
            "phase_caps": dict(self.phase_caps() or {}),
            "builtin_triggers": set(builtin_triggers),
            "feature_cache": cache,
            "tf_sr": dict(self._slot_sr),
            "price_reaction": self._price_reaction_context(df_1m),
            "frames": {
                "5m": getattr(self, "cached_df_5m_24h", None),
                "15m": getattr(self, "_live_df_15m", None),
                "1h": getattr(self, "cached_df_1h", None),
                "4h": getattr(self, "cached_df_4h", None),
                "1d": getattr(self, "cached_df_1d", None),
            },
        }

    def _refresh_tf_sr(self, df_15m=None) -> None:
        """Rebuild each cached timeframe's S/R ladder from completed candles."""
        from live.sr_levels import build_sr_map, label_for_price
        if df_15m is not None:
            self._live_df_15m = df_15m
        price = float(self.current_price or 0.0)
        frames = {
            "5m": getattr(self, "cached_df_5m_24h", None),
            "15m": df_15m if df_15m is not None else None,
            "1h": getattr(self, "cached_df_1h", None),
            "4h": getattr(self, "cached_df_4h", None),
            "1d": getattr(self, "cached_df_1d", None),
        }
        for tf, df in frames.items():
            if df is None or len(df) < 12:
                continue
            done = df.iloc[:-1] if len(df) > 1 else df
            srmap = build_sr_map(done, price, tf)
            self._slot_sr[tf] = {
                "sr_level": label_for_price(srmap, price),
                "sr_resistances": srmap.resistances,
                "sr_supports": srmap.supports,
            }

    def _plugin_update_proximity(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame,
                                 df_15m: pd.DataFrame, current_price: float,
                                 lookback_high: float, strict: bool,
                                 relaxed: bool) -> None:
        self._refresh_plugin_signal_state(
            df_1m, df_5m, df_15m, current_price, lookback_high,
            strict, relaxed)

    def _refresh_plugin_signal_state(self, df_1m, df_5m, df_15m,
                                     current_price: float,
                                     lookback_high: float,
                                     strict: bool, relaxed: bool) -> None:
        """Evaluate every discovered plugin for proximity and readiness.

        Permission is traffic-only. Trigger/funnel failures are timing waits;
        technical quality labels are informational and never render as blocks.
        """
        state: Dict[str, Dict[str, Any]] = {}
        phase = self.phase_caps()
        light = str(phase.get("light", "RED") or "RED").upper()
        permission = bool(phase.get("permission_allowed")
                          or phase.get("entry_allowed", False))
        for key, plugin in list(self.plugin_strategies.items()):
            profile = self.strategy_pool.get(key)
            if profile is None:
                continue
            ctx = self._plugin_context(df_1m, current_price, lookback_high,
                                       strict, relaxed)
            ctx["profile_proximity"] = float(profile.proximity_pct)
            try:
                evaluator = getattr(plugin, "evaluate_sr", None) or getattr(plugin, "evaluate")
                signal = evaluator(df_1m, df_5m, df_15m, ctx)
                proximity = float(signal.proximity_pct)
                side = str(getattr(signal, "side", "short") or "short").lower()
                trigger = bool(getattr(signal, "trigger", False))
                sr_level = str(getattr(signal, "sr_level", "") or "")
                reason = "READY"
                available = True
                is_independent = key in self._independent_entry_keys()
                direction_ok = self._side_allowed(side)
                if side == "long":
                    side_permission = bool(phase.get("long_permission_allowed", False))
                    side_funnel = (
                        bool(getattr(self, "funnel_pass_strict_long", False))
                        or bool(getattr(self, "funnel_pass_relaxed_long", False)))
                    side_light = "BULL" if side_permission else "RED"
                else:
                    side_permission = permission
                    side_funnel = bool(strict or relaxed)
                    side_light = light
                if not bool(getattr(profile, "enabled", False)):
                    available, reason = False, "OFF"
                elif profile.in_position:
                    available, reason = False, "OPEN"
                elif getattr(self, "safety_halt", False):
                    available, reason = False, "SAFETY HALT"
                elif (getattr(self, "copy_paper_signals", False)
                      and not getattr(self, "trade_setup_ready", False)):
                    available, reason = False, "SETUP NOT READY"
                elif not direction_ok:
                    available, reason = False, "DIRECTION OFF"
                elif not is_independent and not side_permission:
                    available, reason = (
                        False, "WAIT SCALE ONLY"
                        if (side == "short" and light == "GREEN")
                        else f"TRAFFIC {side_light}")
                elif not is_independent and not side_funnel:
                    available, reason = False, "WAIT FUNNEL"
                elif not trigger:
                    available, reason = False, "WAIT TRIGGER"
                else:
                    available, reason = True, "READY"
                profile.proximity_pct = proximity
                profile.signal_trigger = trigger
                profile.signal_side = side
                profile.signal_entry_type = str(getattr(signal, "entry_type", "") or "")
                profile.signal_sr_level = sr_level
                profile.signal_available = available
                profile.signal_reason = reason
                profile.signal_phase = str(phase.get("phase", ""))
                state[key] = {
                    "trigger": trigger, "available": available,
                    "reason": reason, "side": side,
                    "entry_type": profile.signal_entry_type,
                    "sr_level": sr_level, "proximity_pct": proximity,
                    "phase": profile.signal_phase,
                    "traffic_light": light,
                }
            except Exception as exc:
                profile.signal_trigger = False
                profile.signal_available = False
                profile.signal_reason = "ERROR"
                state[key] = {"trigger": False, "available": False,
                               "reason": "ERROR", "error": str(exc)[:160],
                               "phase": str(phase.get("phase", "")),
                               "traffic_light": light}
                ENGINE.logger.debug(f"strategy signal state {key} failed: {exc}")
        self._strategy_signal_state = state

    def _mark_triggered(self, keys: list[str]) -> None:
        """Record the strategies that emitted a fresh, dispatchable trigger."""
        now = time.time()
        for key in keys:
            profile = self.strategy_pool.get(key)
            if profile is not None:
                profile.triggered_at = now

    # ------------------------------------------------------------------
    # Live strategy management overlay
    # ------------------------------------------------------------------
    def strategy_menu_rows(self, sort_key: str = "", enabled_only: bool = False) -> list[dict]:
        rows = []
        for key, strat in self.strategy_pool.items():
            if enabled_only and not strat.enabled:
                continue
            rows.append({
                "key": key,
                "name": strat.name,
                "enabled": bool(strat.enabled),
                "in_position": bool(strat.in_position),
                "tier": int(strat.tier),
                "timeframe": getattr(strat, "timeframe", "?"),
                "tp1_r": float(strat.tp1_r),
                "tp2_r": float(strat.tp2_r),
                "win_rate": float(strat.win_rate),
                "max_dd": float(strat.max_dd),
                "annual_trades": self._annual_trade_count(key),
                "proximity_pct": float(getattr(strat, "proximity_pct", -100.0)),
                "phase": str(getattr(strat, "signal_phase", "") or
                              (self.phase_caps() or {}).get("phase", "")),
                "signal_trigger": bool(getattr(strat, "signal_trigger", False)),
                "signal_available": bool(getattr(strat, "signal_available", False)),
                "signal_reason": str(getattr(strat, "signal_reason", "WAITING") or "WAITING"),
                "signal_side": str(getattr(strat, "signal_side", "") or ""),
                "signal_entry_type": str(getattr(strat, "signal_entry_type", "") or ""),
                "signal_sr_level": str(getattr(strat, "signal_sr_level", "") or ""),
                "return_pct": self._catalog_metric(key, "return_pct"),
                "profit_factor": self._catalog_metric(key, "profit_factor"),
                "slots_5x": self._catalog_metric(key, "slots_5x"),
                "slots_4x": self._catalog_metric(key, "slots_4x"),
            })
        self._apply_strategy_stats(rows)
        if sort_key == "w":
            rows.sort(key=lambda row: (-row["win_rate"], row["key"]))
        elif sort_key == "d":
            rows.sort(key=lambda row: (row["max_dd"], row["key"]))
        elif sort_key == "r":
            rows.sort(key=lambda row: (-row["tp2_r"], -row["tp1_r"], row["key"]))
        elif sort_key == "p":
            rows.sort(key=lambda row: (-(row["return_pct"] if row["return_pct"] is not None else -1e9), row["key"]))
        elif sort_key == "f":
            rows.sort(key=lambda row: (-(row["annual_trades"] if row["annual_trades"] is not None else -1), row["key"]))
        elif sort_key == "5":
            rows.sort(key=lambda row: (-(row["slots_5x"] or 0), -(row["slots_4x"] or 0), row["key"]))
        elif sort_key == "4":
            rows.sort(key=lambda row: (-(row["slots_4x"] or 0), -(row["slots_5x"] or 0), row["key"]))
        else:
            rows.sort(key=lambda row: (not row["enabled"], row["key"]))
        return rows

    def _catalog_metric(self, key: str, field: str):
        """Return a single catalog metric for a strategy (or None)."""
        from live import strategy_pool as catalog
        entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"].get(key)
        if not entry:
            return None
        return catalog.catalog_metrics(entry).get(field)

    def _strategy_csv_stats(self, max_age: float = 60.0) -> Dict[str, Dict[str, float]]:
        """Per-strategy performance computed live from ``trade_data.csv``.

        The catalog's WR/DD/frequency are frozen at build time. The engine keeps
        appending real and shadow outcomes to the CSV, so the Strategy Desk must
        read the table it is actually producing. Results are cached until the
        file changes (or ``max_age`` elapses) to keep snapshot rendering cheap.
        """
        path = self._root_trade_data_path()
        try:
            stat = path.stat()
            signature = (str(path), int(stat.st_mtime_ns), int(stat.st_size))
        except OSError:
            return {}
        now = time.time()
        if (self._csv_stats_sig == signature
                and now - self._csv_stats_at < max_age):
            return self._csv_stats_cache

        samples: Dict[str, list[tuple[float, float]]] = {}
        first_ts = last_ts = 0.0
        try:
            with path.open("r", newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    key = str(row.get("strategy") or "").strip()
                    if not key:
                        continue
                    try:
                        pnl = float(row.get("pnl_usd") or 0.0)
                        ts = float(row.get("exit_ts") or row.get("timestamp") or 0.0)
                    except (TypeError, ValueError):
                        continue
                    samples.setdefault(key, []).append((ts, pnl))
                    if ts > 0:
                        first_ts = ts if first_ts <= 0 else min(first_ts, ts)
                        last_ts = ts if last_ts <= 0 else max(last_ts, ts)
        except OSError:
            return {}

        span_days = max(0.0, (last_ts - first_ts) / 86400.0)
        equity = max(1.0, float(getattr(self, "account_equity", 10000.0)
                                or 10000.0))
        stats: Dict[str, Dict[str, float]] = {}
        for key, rows in samples.items():
            n = len(rows)
            if n <= 0:
                continue
            wins = sum(1 for _, pnl in rows if pnl > 0.0)
            rows.sort(key=lambda item: item[0])
            cum = peak = dd_usd = 0.0
            for _, pnl in rows:
                cum += pnl
                peak = max(peak, cum)
                dd_usd = max(dd_usd, peak - cum)
            freq = int(round(n * 365.0 / span_days)) if span_days >= 1.0 else n
            stats[key] = {
                "trades": float(n),
                "win_rate": round(100.0 * wins / n, 2),
                "max_dd": round(dd_usd / equity * 100.0, 3),
                "dd_usd": round(dd_usd, 2),
                "annual_trades": float(freq),
            }

        self._csv_stats_cache = stats
        self._csv_stats_sig = signature
        self._csv_stats_at = now
        return stats

    def _apply_strategy_stats(self, rows: Iterable[dict]) -> None:
        """Overlay CSV-derived WR/DD/frequency onto strategy rows in place."""
        stats = self._strategy_csv_stats()
        if not stats:
            return
        for row in rows:
            entry = stats.get(str(row.get("key") or ""))
            if not entry:
                continue
            row["win_rate"] = entry["win_rate"]
            row["max_dd"] = entry["max_dd"]
            row["dd_usd"] = entry["dd_usd"]
            row["annual_trades"] = int(entry["annual_trades"])
            row["data_trades"] = int(entry["trades"])
            strat = self.strategy_pool.get(str(row.get("key") or ""))
            if strat is not None:
                strat.win_rate = float(entry["win_rate"])
                strat.max_dd = float(entry["max_dd"])
                strat.annual_trades = int(entry["annual_trades"])

    def _apply_strategy_signals(self, rows: Iterable[dict]) -> None:
        """Overlay the latest evaluated signal state onto strategy rows."""
        states = getattr(self, "_strategy_signal_state", {}) or {}
        for row in rows:
            key = str(row.get("key") or "")
            strat = self.strategy_pool.get(key)
            state = states.get(key) or {}
            if strat is not None:
                row["signal_trigger"] = bool(getattr(strat, "signal_trigger", False))
                row["signal_available"] = bool(getattr(strat, "signal_available", False))
                row["signal_reason"] = str(
                    getattr(strat, "signal_reason", "WAITING") or "WAITING")
                row["signal_side"] = str(getattr(strat, "signal_side", "") or "")
                row["signal_entry_type"] = str(
                    getattr(strat, "signal_entry_type", "") or "")
                row["signal_sr_level"] = str(
                    getattr(strat, "signal_sr_level", "") or "")
                row["signal_phase"] = str(getattr(strat, "signal_phase", "") or "")
            if not state:
                continue
            row["signal_trigger"] = bool(state.get("trigger", row.get("signal_trigger")))
            row["signal_available"] = bool(
                state.get("available", row.get("signal_available")))
            row["signal_reason"] = str(
                state.get("reason") or row.get("signal_reason") or "WAITING")
            row["signal_side"] = str(
                state.get("side") or row.get("signal_side") or "")
            row["signal_entry_type"] = str(
                state.get("entry_type") or row.get("signal_entry_type") or "")
            row["signal_sr_level"] = str(
                state.get("sr_level") or row.get("signal_sr_level") or "")
            row["signal_phase"] = str(
                state.get("phase") or row.get("signal_phase") or "")
            if state.get("proximity_pct") is not None:
                row["proximity_pct"] = float(state.get("proximity_pct"))

    def _annual_trade_count(self, key: str) -> Optional[int]:
        """Return the measured one-year trade frequency, or None when unknown."""
        from live import strategy_pool as catalog
        entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"].get(key)
        if not entry:
            return None
        return catalog.catalog_metrics(entry).get("annual_trades")

    def render_strategy_menu(self, sort_key: str = "") -> None:
        """Compact one-line strategy manager shown while the engine runs."""
        from live.strategy_pool import format_reward
        dash_logger = ENGINE.dash_logger
        C_BOLD = ENGINE.C_BOLD
        C_CYAN = ENGINE.C_CYAN
        C_GREEN = ENGINE.C_GREEN
        C_RED = ENGINE.C_RED
        C_YELLOW = ENGINE.C_YELLOW
        C_RESET = ENGINE.C_RESET
        rows = self.strategy_menu_rows(sort_key)
        enabled = sum(1 for row in rows if row["enabled"])
        label = {"w": "Win rate", "d": "Drawdown", "r": "TP2 reward/risk",
                 "p": "1Y PnL%", "f": "1Y frequency",
                 "5x": "5x slot count", "4x": "4x slot count"}.get(sort_key, "default")
        dash_logger.info("")
        dash_logger.info(f"{C_BOLD}{C_CYAN}==================== [LIVE STRATEGY MANAGEMENT] ===================={C_RESET}")
        count_col = C_GREEN if enabled else C_RED
        dash_logger.info(f" Enabled: {count_col}{enabled}/{len(rows)}{C_RESET} | Sort: {label}")
        dash_logger.info(f" [S] Win rate  [L] Drawdown  [T] Reward/Risk  [P] PnL%  [F] Frequency  [5X] 5x  [4X] 4x  [Q] Back")
        dash_logger.info("-" * 88)
        def color_by(value: float, good: float, warn: float, *, invert: bool = False) -> str:
            if invert:
                return C_GREEN if value <= good else (C_YELLOW if value <= warn else C_RED)
            return C_GREEN if value >= good else (C_YELLOW if value >= warn else C_RED)

        for index, row in enumerate(rows, 1):
            state = f"{C_BOLD}{C_GREEN}ON {C_RESET}" if row["enabled"] else f"{C_RED}OFF{C_RESET}"
            open_tag = f"{C_YELLOW}OPEN{C_RESET}" if row["in_position"] else "    "
            reward = format_reward(row["tp1_r"], row["tp2_r"])
            wr_text = f"{row['win_rate']:5.1f}%"
            dd_text = f"{row['max_dd']:5.2f}%"
            freq_text = "n/a" if row["annual_trades"] is None else str(row["annual_trades"])
            pnl_val = row.get("return_pct")
            pnl_text = "  n/a" if pnl_val is None else f"{float(pnl_val):+5.1f}"
            wr_col = color_by(row["win_rate"], 70.0, 55.0)
            dd_col = color_by(row["max_dd"], 5.0, 15.0, invert=True)
            rr_col = color_by(float(row["tp2_r"] or 0.0), 3.0, 2.0)
            pnl_col = color_by(float(pnl_val) if pnl_val is not None else -999.0, 20.0, 0.0)
            # Color only the value (already padded) so columns stay aligned.
            dash_logger.info(
                f" [{index:2d}] {state} {row['key']:<20} T{row['tier']} "
                f"WR={wr_col}{wr_text}{C_RESET} DD={dd_col}{dd_text}{C_RESET} "
                f"PnL={pnl_col}{pnl_text}%{C_RESET} Freq={freq_text:>4} "
                f"5x={row.get('slots_5x') or 0:>3} 4x={row.get('slots_4x') or 0:>3} "
                f"R={rr_col}{reward:<9}{C_RESET} {open_tag}"
            )
        dash_logger.info("-" * 88)
        dash_logger.info(" Number: toggle ON/OFF | E: enable all | V: disable all | Q: back to dashboard")
        dash_logger.info("=" * 88)

    def _has_live_credentials(self) -> bool:
        key = os.getenv("GATE_API_KEY", "") or getattr(self.exchange, "apiKey", "")
        secret = os.getenv("GATE_API_SECRET", "") or getattr(self.exchange, "secret", "")
        return bool(key and secret)

    @staticmethod
    def _read_live_credentials() -> tuple[str, str]:
        print("\n[LIVE] Gate API key (blank = use saved .env): ", end="", flush=True)
        api_key = input().strip()
        api_secret = getpass.getpass("[LIVE] Gate API secret (hidden): ").strip()
        return api_key, api_secret

    async def prompt_run_mode(self, target: str = "live") -> dict:
        """Switch run mode from the engine, prompting only for missing keys."""
        target = "dry" if str(target).lower().startswith("d") else "live"
        if getattr(self, "_run_mode_prompt_active", False):
            return {"status": "busy", "message": "Run-mode prompt already active"}
        # DRY->LIVE may auto-flatten simulated positions in set_run_mode;
        # real LIVE exposure still blocks the switch below.
        if self._has_open_exposure() and not (
                self.dry_run and target == "live"):
            message = "Close every slot and the long position before switching mode"
            ENGINE.dash_logger.info(f"⛔ [MODE] {message}")
            return {"status": "error", "message": message}

        api_key = api_secret = ""
        if target == "live" and not self._has_live_credentials():
            if not sys.stdin.isatty():
                message = ("Gate API credentials are required. Use the Textual "
                           "Board LIVE control or an interactive ANSI terminal.")
                ENGINE.dash_logger.info(f"🔴 [LIVE] {message}")
                return {"status": "needs_credentials", "message": message}
            self._run_mode_prompt_active = True
            self.cleanup_stdin_listener()
            ENGINE.dash_logger.info(
                "🔴 [LIVE] Enter Gate API credentials. The secret is hidden; "
                "blank fields use saved .env values.")
            try:
                api_key, api_secret = await asyncio.to_thread(
                    self._read_live_credentials)
            finally:
                self._run_mode_prompt_active = False
                self.setup_stdin_listener()
                self.last_dash_time = 0.0
            if not api_key and not api_secret:
                message = "No credentials entered; staying in DRY RUN"
                ENGINE.dash_logger.info(f"🟢 [LIVE] {message}")
                return {"status": "cancelled", "message": message}

        result = await self.set_run_mode(target, api_key, api_secret)
        prefix = "🔴" if target == "live" else "🟢"
        ENGINE.dash_logger.info(
            f"{prefix} [MODE] {result.get('message', result.get('status', ''))}")
        self.last_dash_time = 0.0
        return result

    async def toggle_strategy(self, key: str, enabled: bool) -> dict:
        return await self.process_control_action({
            "action": "strategy_enable" if enabled else "strategy_disable",
            "strategy": key,
        })

    async def _toggle_strategy_from_menu(self, key: str, enabled: bool) -> None:
        dash_logger = ENGINE.dash_logger
        try:
            result = await self.toggle_strategy(key, enabled)
            if result.get("message"):
                dash_logger.info(result["message"])
        except Exception as exc:
            dash_logger.info(f"Strategy change failed: {exc}")
        else:
            self._persist_live_selection()
        self._strategy_menu_refresh = True
        # Toggling must be visible immediately. The normal dashboard tick is
        # throttled, so clear that timestamp and repaint once the menu closes.
        self.last_dash_time = 0.0

    def _persist_live_selection(self) -> None:
        """Write live on/off state back to selection.json.

        selection.json is the single source of truth across restarts and hot
        updates. Without this write, a toggle made from the [G] menu only
        lived in bot_statistics.json and was lost on the next deploy.
        """
        from live import strategy_pool as catalog
        dash_logger = ENGINE.dash_logger
        try:
            enabled_keys = sorted(key for key, strat in self.strategy_pool.items()
                                  if getattr(strat, "enabled", False))
            if len(enabled_keys) > catalog.MAX_ENABLED_STRATEGIES:
                dash_logger.info(
                    f"⚙️  [POOL NOT SAVED] {len(enabled_keys)} enabled exceeds "
                    f"the {catalog.MAX_ENABLED_STRATEGIES}-strategy limit.")
                return
            if not enabled_keys:
                catalog.save_selection([], all_off=True)
                dash_logger.info("⚙️  [POOL SAVED] All strategies OFF; the next start stays idle.")
                return
            catalog.save_selection(enabled_keys)
            dash_logger.info(
                f"⚙️  [POOL SAVED] {len(enabled_keys)} strategies persisted for the next start."
            )
        except Exception as exc:
            dash_logger.info(f"Could not persist strategy pool: {exc}")

    async def set_all_strategies(self, enabled: bool) -> dict:
        dash_logger = ENGINE.dash_logger
        changed = []
        blocked = []
        if enabled:
            from live import strategy_pool as catalog
            already = sum(1 for strat in self.strategy_pool.values()
                          if strat.enabled)
            adding = sum(1 for strat in self.strategy_pool.values()
                         if not strat.enabled and not strat.in_position)
            error = catalog.limit_error(already, adding) if adding else ""
            if error:
                dash_logger.info(f"⚙️  [LIVE STRATEGY] {error}")
                return {"status": "error", "message": error,
                        "changed": [], "blocked": []}
        for key, strat in self.strategy_pool.items():
            if not enabled and str(key).upper() == "PRICE_REACTION":
                # PRICE_REACTION is always active and cannot be disabled.
                continue
            if strat.enabled == enabled:
                continue
            if not enabled and strat.in_position:
                blocked.append(key)
                continue
            strat.enabled = enabled
            if enabled:
                strat.reduced = False
            changed.append(key)
        if changed:
            self.save_statistics()
            self._persist_live_selection()
        state = "ENABLED" if enabled else "DISABLED"
        for key in changed:
            dash_logger.info(f"⚙️  [LIVE STRATEGY] {key} -> {state}")
        message = f"{len(changed)} strategies {state.lower()}"
        if blocked:
            message += f"; kept {len(blocked)} with open positions: {', '.join(blocked)}"
        self._strategy_menu_refresh = True
        return {"status": "ok", "message": message, "changed": changed, "blocked": blocked}

    def _handle_strategy_menu_input(self, raw: str) -> bool:
        """Consume input while the strategy overlay is open."""
        dash_logger = ENGINE.dash_logger
        command = raw.strip().lower()
        if not command:
            self._strategy_menu_refresh = True
            return True
        if command in ("q", "b", "back", "exit"):
            self._cancel_strategy_menu_digits()
            self._strategy_menu_open = False
            dash_logger.info("↩️  [LIVE STRATEGY] Returned to dashboard")
            return True
        # Digits are reserved for row toggles. The 5x/4x sorts need the X
        # suffix so row 4 and row 5 can always be toggled from this menu.
        sort_keys = {"s": "w", "l": "d", "t": "r", "p": "p", "f": "f",
                     "5x": "5", "4x": "4"}
        if command in sort_keys:
            self._cancel_strategy_menu_digits()
            self._strategy_menu_sort = sort_keys[command]
            self._strategy_menu_refresh = True
            self.render_strategy_overlay()
            return True
        if command in ("e", "all", "enable all"):
            self._cancel_strategy_menu_digits()
            asyncio.create_task(self.set_all_strategies(True))
            return True
        if command in ("v", "all off", "disable all"):
            self._cancel_strategy_menu_digits()
            asyncio.create_task(self.set_all_strategies(False))
            return True
        if command in ("f", "refresh"):
            self._cancel_strategy_menu_digits()
            self._strategy_menu_refresh = True
            self.render_strategy_overlay()
            return True
        if command.isdigit():
            self._queue_strategy_menu_digit(command)
            return True
        return True

    def _queue_strategy_menu_digit(self, digits: str) -> None:
        """Buffer row digits briefly so two-digit rows such as 25 work."""
        self._cancel_strategy_menu_digits()
        pending = (getattr(self, "_strategy_menu_digits", "") + digits)[-2:]
        self._strategy_menu_digits = pending
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._flush_strategy_menu_digits()
            return
        self._strategy_menu_digit_handle = loop.call_later(
            float(getattr(self, "_strategy_menu_digit_delay", 0.35)),
            self._flush_strategy_menu_digits,
        )

    def _cancel_strategy_menu_digits(self) -> None:
        handle = getattr(self, "_strategy_menu_digit_handle", None)
        if handle is not None:
            handle.cancel()
        self._strategy_menu_digit_handle = None

    def _flush_strategy_menu_digits(self) -> None:
        digits = getattr(self, "_strategy_menu_digits", "")
        self._strategy_menu_digits = ""
        self._strategy_menu_digit_handle = None
        if not digits.isdigit():
            return
        rows = self.strategy_menu_rows(getattr(self, "_strategy_menu_sort", ""))
        number = int(digits)
        if not 1 <= number <= len(rows):
            ENGINE.dash_logger.info(
                f"⚠️  [LIVE STRATEGY] Row {number} does not exist; choose 1-{len(rows)}")
            self._strategy_menu_refresh = True
            self.render_strategy_overlay()
            return
        row = rows[number - 1]
        coro = self._toggle_strategy_from_menu(row["key"], not row["enabled"])
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            asyncio.run(coro)
            return
        asyncio.create_task(coro)

    def open_strategy_menu(self) -> None:
        self._cancel_strategy_menu_digits()
        self._strategy_menu_open = True
        self._strategy_menu_sort = getattr(self, "_strategy_menu_sort", "")
        self._strategy_menu_refresh = True

    def render_strategy_overlay(self) -> None:
        if not getattr(self, "_strategy_menu_refresh", False):
            return
        self._strategy_menu_refresh = False
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
        sys.stdout._v14_dashboard_passthrough = True
        try:
            self.render_strategy_menu(getattr(self, "_strategy_menu_sort", ""))
        finally:
            sys.stdout._v14_dashboard_passthrough = False

    def vector_cache(self, df_1m: pd.DataFrame,
                     shared_cache: Mapping[str, Any] | None = None) -> Dict[str, Dict[str, Any]]:
        """Build plugin vectors once, sharing a feature cache across plugins."""
        shared: Dict[str, Any] = dict(shared_cache or {})
        cached_triggers = shared.get("triggers") or {}
        cached_prox = shared.get("prox") or {}
        active = [(key, plugin) for key, plugin in self._enabled_plugins()
                  if key not in cached_triggers or key not in cached_prox]
        if active and "_plugin_cache" not in shared:
            from sim.feature_cache import build_feature_cache
            shared["_plugin_cache"] = build_feature_cache(df_1m)
        out: Dict[str, Dict[str, Any]] = {}
        for key, plugin in self._enabled_plugins():
            if key in cached_triggers and key in cached_prox:
                continue
            out[key] = dict(plugin.vectorize(df_1m, shared_cache=shared))
        return out

    def on_stdin_data(self) -> None:
        """Route terminal input to the strategy overlay while it is open."""
        if not getattr(self, "_strategy_menu_open", False):
            return super().on_stdin_data()
        try:
            raw_bytes = os.read(sys.stdin.fileno(), 1024)
            if not raw_bytes:
                return
            text = raw_bytes.decode("utf-8", errors="ignore")
            if "\x1b" in text:
                self._handle_strategy_menu_input("q")
                return
            self._handle_strategy_menu_input(text)
        except Exception as exc:
            ENGINE.logger.error("Error handling strategy menu input: %s", exc)

    def intercept_stdin(self, raw_bytes: bytes) -> bool:
        """Open the Textual Board from the ANSI dashboard with [T]."""
        if getattr(self, "_display_handoff", False):
            return True
        if raw_bytes in (b"t", b"T"):
            try:
                asyncio.get_running_loop().create_task(self.switch_to_textual())
            except RuntimeError:
                pass
            return True
        return False

    def render_terminal_dashboard(self) -> None:
        """Keep the strategy overlay visible instead of repainting the dashboard."""
        if os.getenv("V14_HEADLESS", "").lower() in ("1", "true", "yes"):
            return
        if getattr(self, "_display_handoff", False):
            return
        if getattr(self, "_strategy_menu_open", False):
            self.render_strategy_overlay()
            return
        self.render_compact_dashboard()

    async def switch_to_textual(self) -> None:
        """Run the Board in this TTY while the engine keeps trading."""
        if (getattr(self, "_display_handoff", False)
                or os.getenv("V14_HEADLESS", "").lower() in ("1", "true", "yes")
                or os.getenv("V14_BOARD_CHILD")):
            return
        self._display_handoff = True
        self.cleanup_stdin_listener()
        self._strategy_menu_open = False
        env = os.environ.copy()
        env["V14_BOARD_PARENT"] = os.path.abspath(ROOT / "v14_board.py")
        env["V14_BOARD_CHILD"] = "1"
        env.pop("V14_ANSI_CONSOLE", None)
        try:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(ROOT / "v14_board.py"),
                "--socket", self.sock_path,
                cwd=str(ROOT), env=env,
            )
            returncode = await proc.wait()
            if returncode not in (0, 42):
                ENGINE.dash_logger.info(
                    f"Textual Board exited with code {returncode}; "
                    "returning to ANSI.")
        except Exception as exc:
            ENGINE.dash_logger.info(f"Could not start Textual Board: {exc}")
        finally:
            self._display_handoff = False
            self.last_dash_time = 0.0
            self.setup_stdin_listener()
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()

    @staticmethod
    def _fit_dashboard_line(text: str, width: int) -> str:
        """Clip a colored line to the terminal width without cutting ANSI codes."""
        if width <= 0:
            return ""
        try:
            from wcwidth import wcswidth
        except ImportError:
            wcswidth = None
        text = str(text)
        if wcswidth is not None:
            plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
            if wcswidth(plain) <= width:
                return text
        elif len(text) <= width:
            return text
        out = []
        visible = 0
        index = 0
        while index < len(text) and visible < width:
            if text[index] == "\x1b":
                match = re.match(r"\x1b\[[0-9;?]*[A-Za-z]", text[index:])
                if match:
                    out.append(match.group(0))
                    index += len(match.group(0))
                    continue
            char = text[index]
            if wcswidth is not None:
                char_width = wcswidth(char)
                cell_width = max(0, char_width) if char_width >= 0 else 1
            else:
                cell_width = 2 if ord(char) >= 0x1100 else 1
            if visible + cell_width > width:
                break
            out.append(char)
            visible += cell_width
            index += 1
        return "".join(out) + ENGINE.C_RESET

    @staticmethod
    def _sanitize_dashboard_text(text: str) -> str:
        """Collapse text to one physical line while preserving ANSI colors."""
        ansi = []

        def keep(match: re.Match) -> str:
            ansi.append(match.group(0))
            return f"\ue000{len(ansi) - 1}\ue001"

        protected = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", keep, str(text))
        protected = re.sub(r"[\x00-\x1f\x7f]+", " ", protected).rstrip()
        for index, sequence in enumerate(ansi):
            protected = protected.replace(f"\ue000{index}\ue001", sequence)
        return protected

    @staticmethod
    def _visible_len(text: str) -> int:
        """Return printable terminal cells, ignoring ANSI control sequences."""
        plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", str(text))
        try:
            from wcwidth import wcswidth
            value = wcswidth(plain)
            return max(0, value)
        except ImportError:
            return len(plain)

    @classmethod
    def _pad_dashboard_line(cls, text: str, width: int) -> str:
        """Right-pad a colored line to an exact visible cell width."""
        return str(text) + " " * max(0, width - cls._visible_len(text))

    @classmethod
    def _panel(cls, title: str, body: list[str], width: int,
               border: str = "", title_color: str = "",
               reset: str = "", minimum_body_rows: int = 0,
               height: int | None = None) -> list[str]:
        """Draw a fixed-size bordered panel.

        ``width`` and ``height`` are the master frame. The title and body are
        clipped/padded inside that frame, so changing data never resizes a box
        or moves its right border.
        """
        rows_wanted = max(1, (height - 2) if height is not None else len(body))
        rows_wanted = max(rows_wanted, int(minimum_body_rows))
        inner = max(4, width - 4)
        source = [cls._sanitize_dashboard_text(line) for line in body]
        body_rows = [cls._fit_dashboard_line(line, inner) for line in source[:rows_wanted]]
        body_rows.extend("" for _ in range(max(0, rows_wanted - len(body_rows))))
        safe_title = cls._fit_dashboard_line(
            cls._sanitize_dashboard_text(title), max(0, width - 4))
        title_cells = cls._visible_len(safe_title)
        top = f"{border}┌─{title_color}{safe_title}{reset}{border} " + "─" * max(
            0, width - title_cells - 4) + "┐" + reset
        rows = [top]
        for line in body_rows:
            body = cls._pad_dashboard_line(line, inner)
            rows.append(f"{border}│{reset} {body} {border}│{reset}")
        rows.append(f"{border}└" + "─" * max(0, width - 2) + "┘" + reset)
        return [cls._pad_dashboard_line(row, width) for row in rows]

    @classmethod
    def _two_panels(cls, left: list[str], right: list[str], width: int,
                    gutter: int = 1, height: int | None = None) -> list[str]:
        """Place two fixed panels side by side without varying the frame."""
        left_width = (width - gutter) // 2
        right_width = width - gutter - left_width
        left = cls._resize_panel(left, left_width)
        right = cls._resize_panel(right, right_width)
        row_count = max(len(left), len(right), int(height or 0))
        rows = []
        for index in range(row_count):
            left_row = left[index] if index < len(left) else " " * left_width
            right_row = right[index] if index < len(right) else " " * right_width
            rows.append(cls._pad_dashboard_line(left_row, left_width)
                        + " " * gutter
                        + cls._pad_dashboard_line(right_row, right_width))
        return rows

    @classmethod
    def _resize_panel(cls, rows: list[str], width: int) -> list[str]:
        resized = []
        for row in rows:
            text = cls._fit_dashboard_line(row, width)
            resized.append(cls._pad_dashboard_line(text, width))
        return resized

    @classmethod
    def _info_grid(cls, rows: list[tuple[str, str, str, str]],
                   panel_width: int, label_width: int = 8) -> list[str]:
        """Format two fixed-width label/value cells per row."""
        inner = max(10, panel_width - 4)
        left_width = max(18, (inner - 1) // 2)
        right_width = max(1, inner - left_width - 1)
        lines = []
        for left_label, left_value, right_label, right_value in rows:
            left = f"{left_label:<{label_width}} {left_value}"
            left = cls._pad_dashboard_line(
                cls._fit_dashboard_line(left, left_width), left_width)
            if right_label:
                right = f"{right_label:<{label_width}} {right_value}"
                right = cls._pad_dashboard_line(
                    cls._fit_dashboard_line(right, right_width), right_width)
                lines.append(left + right)
            else:
                lines.append(left)
        return lines

    def render_compact_dashboard(self) -> None:
        """Render a fixed-screen TUI that never relies on terminal scrollback."""
        now = ENGINE.time.time()
        if (now - self.last_dash_time) < 1.0:
            return
        self.last_dash_time = now
        self.record_notional_peak(self.current_price)

        size = shutil.get_terminal_size(fallback=(160, 40))
        # Leave the final terminal column unused. Writing an exact-width row
        # makes terminals auto-wrap, which pushes the right panel border out of
        # view and makes every box look open on its right side.
        width = max(24, int(size.columns) - 1)
        max_rows = max(12, int(size.lines) - 1)
        C = ENGINE
        bold, reset = C.C_BOLD, C.C_RESET
        green, red, yellow = C.C_GREEN, C.C_RED, C.C_YELLOW
        cyan, blue, gray = C.C_CYAN, C.C_BLUE, C.C_GRAY

        occupied_slots = [s for s in self.slots.values()
                          if s.occupied]
        total_risk_in_play = sum(
            s.budget_pct * ((1.0 if s.scale_stage == 1 else s.max_lev) / self.base_leverage)
            for s in occupied_slots)
        current_utc_date = ENGINE.time.strftime("%Y-%m-%d", ENGINE.time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0
        daily_pct = self._daily_pnl_return_pct()

        update_notice = ""
        status_file = os.path.join(C.LOG_DIR, "pending_update.txt")
        if os.path.exists(status_file):
            try:
                pending_ver = open(status_file, "r").read().strip()
                if pending_ver and pending_ver != self.engine_version:
                    update_notice = f" {yellow}>{reset}{bold} WAIT {pending_ver}{reset}"
                elif pending_ver == self.engine_version:
                    os.remove(status_file)
            except Exception:
                pass

        macro = (f"{green}OPEN{reset}" if self.macro_pass else
                 f"{yellow}FILTERED{reset}")
        if (not self.macro_pass
                and getattr(self, "macro_timing_safeguard_reasons", [])
                and not getattr(self, "macro_regime_invalidation_reasons", [])):
            macro = f"{yellow}SAFEGUARD{reset}"
        entry_gate = self.short_entry_gate_status(self.current_price)
        gate = (f"{green}PASS{reset}" if entry_gate["ok"] else
                f"{red}BLOCK {entry_gate['reason']}{reset}")
        funnel_score = sum([self.funnel_candle_ok, self.funnel_sweep_ok,
                            self.funnel_volume_ok, self.funnel_m15_ok])
        funnel_color = green if funnel_score == 4 else (cyan if funnel_score >= 2 else gray)
        funnel = f"{funnel_color}{funnel_score}/4{reset}"
        vwap_diff = ((self.current_price / self.rolling_vwap_24h - 1.0) * 100.0
                     if self.rolling_vwap_24h > 0 else 0.0)

        bot_wr = (self.total_win_trades / self.total_closed_trades * 100.0
                  if self.total_closed_trades > 0 else 0.0)
        realized_col = green if self.total_realized_pnl >= 0 else red
        daily_col = green if self.daily_realized_pnl >= 0 else red
        start_cap = (f" Start ${self.start_equity:,.2f}"
                     if self.start_equity_set and self.start_equity > 0 else "")
        rpnl = (self.account_equity - self.start_equity
                if self.start_equity_set and self.start_equity > 0 else
                self.total_realized_pnl)
        if self.start_margin_set and self.start_margin > 0:
            realized_pct = rpnl / self.start_margin * 100.0
        elif self.start_equity_set and self.start_equity > 0:
            realized_pct = rpnl / self.start_equity * 100.0
        else:
            realized_pct = 0.0

        short_contracts = round(sum(s.size for s in occupied_slots), 2)
        total_contracts = short_contracts
        total_entry_notional = self.current_portfolio_entry_notional()
        total_notional = self.current_portfolio_notional(self.current_price)
        total_margin = self.current_portfolio_margin()
        max_notional = self.portfolio_notional_limit()
        notional_util = total_notional / max_notional * 100.0 if max_notional > 0 else 0.0
        # Direction-aware UPNL with the same fee treatment as the broker
        # summary, so CAPITAL and BROKER can never disagree for a shared slot.
        def _slot_upnl(s) -> float:
            return self._fee_adjusted_pnl_components(
                s.entry_price, self.current_price, s.size,
                str(getattr(s, "direction", "short")),
                float(getattr(s, "contract_size", 1.0) or 1.0))["net"]

        upnl = sum(_slot_upnl(s) for s in occupied_slots)
        sub_open_slots = [
            slot for slot in getattr(self, "sub_market_slots", {}).values()
            if str(slot.get("status", "")).lower() == "open"
        ]
        sub_upnl = sum(
            float(slot.get("unrealized_pnl", 0.0) or 0.0)
            for slot in sub_open_slots)
        net_upnl = upnl + sub_upnl
        current_equity = float(
            getattr(self, "account_equity", 0.0)
            or getattr(self, "free_margin", 0.0)
            or 0.0)
        net_upnl_pct = (net_upnl / current_equity * 100.0
                        if current_equity > 0 else 0.0)
        upnl_col = green if net_upnl >= 0 else red
        notional_col = (green if notional_util < 80.0 else
                        yellow if notional_util < 100.0 else red)

        header = (
            f"{bold}{cyan}V14 {self.engine_version}{reset}{update_notice} | "
            f"{ENGINE.time.strftime('%H:%M:%S')} | {self.market} | "
            f"{'DRY RUN' if self.dry_run else 'LIVE'} | {self.file_date_str}")
        market_width = (width - 1) // 2 if width >= 110 else width
        capital_width = width - 1 - market_width if width >= 110 else width
        market_rows = [
            ("PX", f"{bold}${self.current_price:,.2f}{reset}",
             "VWAP", f"${self.rolling_vwap_24h:,.2f} ({vwap_diff:+.2f}%)"),
            ("ATR", f"${self.macro_atr_1h:,.2f}", "ADX", f"{self.macro_adx_1h:.1f}"),
            ("RSI", f"{getattr(self, 'rsi_1h', 50.0):.1f}", "", ""),
        ]
        market_lines = self._info_grid(market_rows, market_width)
        capital_rows = [
            ("EQUITY", f"{bold}${self.account_equity:,.2f}{reset}",
             "MARGIN", f"${self.start_margin:,.2f}" if self.start_margin_set else
                       (f"${self.start_equity:,.2f}" if self.start_equity_set else "—")),
            ("RPNL", f"{realized_col}${rpnl:+,.2f} ({realized_pct:+.2f}%){reset}",
             "DAY", f"{daily_col}${self.daily_realized_pnl:+,.2f} ({daily_pct:+.2f}%)"
                    f"{' STOP' if getattr(self,'daily_pnl_stop_active',False) else ''}"
                    f" /{self._daily_pnl_target_usd():.0f}{reset}"),
            ("NET UPNL", f"{upnl_col}${net_upnl:+,.2f} ({net_upnl_pct:+.2f}%){reset}",
             "WR", f"{bot_wr:.1f}% ({self.total_win_trades}/{self.total_closed_trades})"),
            ("RISK", f"{yellow}{total_risk_in_play*100:.1f}%{reset}/{C.MAX_PORTFOLIO_RISK_PCT*100:.1f}%",
             "NOTIONAL", f"{notional_col}${total_notional:,.2f}{reset} ({notional_util:.0f}%)"),
        ]
        capital_lines = self._info_grid(capital_rows, capital_width)
        macro_reasons = list(getattr(self, "macro_hold_reasons", []) or [])
        funnel_steps = [
            ("CANDLE", self.funnel_candle_ok),
            ("SWEEP", self.funnel_sweep_ok),
            ("VOL", self.funnel_volume_ok),
            ("15M", self.funnel_m15_ok),
        ]
        step_tags = ("C", "S", "V", "15m")
        funnel_detail = " ".join(
            f"{tag}{'✓' if ok else '·'}"
            for tag, (_name, ok) in zip(step_tags, funnel_steps))
        rsi_mode = getattr(self, "rsi_short_mode", "normal") or "normal"
        rsi_detail = getattr(self, "rsi_short_reason", "") or rsi_mode
        entry_detail = entry_gate["reason"] if not entry_gate["ok"] else "all filters pass"
        macro_detail = macro_reasons[0] if macro_reasons else "regime gate open"
        gate_rows = [
            ("MACRO", macro, "ENTRY", gate),
            ("FUNNEL", funnel, "RSI", f"{getattr(self, 'rsi_1h', 50.0):.1f} "
             f"{rsi_detail}"),
            ("STEPS", funnel_detail, "STATE", f"M{self.market_state}"),
            ("GATE", entry_detail, "WHY", macro_detail),
            ("SLOTS", f"{bold}{len(occupied_slots)}/{len(self.slots)}{reset}",
             "MARGIN", f"${total_margin:,.2f}"),
        ]
        gate_lines = self._info_grid(gate_rows, market_width)
        df_1h = getattr(self, "cached_df_1h", None)
        chart_width = market_width - 4
        chart = (self.render_micro_chart(
            list(df_1h[["open", "high", "low", "close"]].itertuples(
                index=False, name=None))[-12:], label="1H",
            max_chars=max(20, chart_width))
                 if df_1h is not None else "1H: waiting for candles")
        market_lines.append(chart)

        slot_lines = []
        for slot_no in sorted(self.slots):
            s = self.slots[slot_no]
            badge = f"SLOT-{s.slot_no:02d} {s.conviction}"
            if s.occupied and s.active_strat_key:
                strat = self.strategy_pool[s.active_strat_key]
                sign = 1.0 if str(getattr(s, "direction", "short")).lower() == "long" else -1.0
                pnl_pct = ((self.current_price - s.entry_price) * sign / s.entry_price * 100.0
                           if s.entry_price > 0 else 0.0)
                pnl_usd = (self.current_price - s.entry_price) * sign * s.size
                r_mult = ((self.current_price - s.entry_price) * sign / (s.sl_dist + 1e-9))
                pnl_col = green if pnl_usd >= 0 else red
                lev = float(getattr(s, "entry_lev", 0.0) or s.max_lev)
                stage = f"{lev:.1f}x"
                tp1 = "HIT" if s.tp1_hit else f"${s.tp1_price:.2f}"
                side_tag = "LONG" if sign > 0 else "SHORT"
                total_chunks = int(getattr(s, "ladder_total_chunks", 0) or 0)
                chunk_index = int(getattr(s, "ladder_chunk_index", 0) or 0)
                chunks_text = (f"{chunk_index}/{total_chunks}"
                               if total_chunks > 0 else "—")
                lower_band = float(getattr(s, "ladder_lower_band", 0.0) or 0.0)
                upper_band = float(getattr(s, "ladder_upper_band", 0.0) or 0.0)
                range_text = (f"${lower_band:.2f}-${upper_band:.2f}"
                              if lower_band > 0 and upper_band > 0 else "—")
                slot_lines.append(
                    f"{C.C_MAGENTA}{badge:<18}{reset} | CH {chunks_text:<5} "
                    f"RNG {range_text:<17} | {side_tag:<5} "
                    f"{strat.key:<16} {stage:>6} | sz {s.size:>5.2f} | "
                    f"{pnl_col}{pnl_pct:+.2f}% (${pnl_usd:+.2f} {r_mult:+.2f}R){reset} | "
                    f"SL ${s.sl_price:.2f} | T1 {tp1:<8} | T2 ${s.tp2_price:.2f} | "
                    f"{(now-s.entry_time)/60.0:.0f}m")
            else:
                budget_notional = (float(getattr(self, "account_equity", 0.0))
                                   * float(s.budget_pct)
                                   * float(getattr(s, "max_lev", 1.0)))
                slot_lines.append(
                    f"{gray}{badge} | STANDBY LIQUID{reset} | "
                    f"budget ${budget_notional:,.0f} "
                    f"({float(getattr(s, 'max_lev', 1.0)):.0f}x notional)")

        if size.lines < 34 and width >= 100:
            paired = []
            half = max(38, (width - 5) // 2)
            for index in range(0, len(slot_lines), 2):
                left = self._visible_pad(slot_lines[index], half)
                right = slot_lines[index + 1] if index + 1 < len(slot_lines) else ""
                paired.append(f"{left} | {right}")
            slot_lines = paired

        active_pool = [(key, strat) for key, strat in self.strategy_pool.items()
                       if strat.enabled]
        active_pool.sort(key=lambda item: (
            0 if item[1].in_position else 1 if item[1].proximity_pct >= 50.0 else
            2 if item[1].proximity_pct >= 10.0 else 3,
            -float(item[1].proximity_pct), item[0]))
        strategy_lines = []
        for key, strat in active_pool:
            if strat.in_position:
                state = f"{yellow}OPEN{reset}"
            elif bool(getattr(strat, "signal_available", False)):
                side = str(getattr(strat, "signal_side", "") or "").upper()
                etype = str(getattr(strat, "signal_entry_type", "") or "SIG")
                state = f"{green}READY {side}/{etype}{reset}"
            elif strat.is_paused:
                state = f"{yellow}PAUSED{reset}"
            elif strat.proximity_pct > 90.0:
                state = f"{red}EXHAUST{reset}"
            elif strat.proximity_pct >= 50.0:
                state = f"{green}STRIKE {strat.proximity_pct:+.0f}%{reset}"
            elif strat.proximity_pct >= 10.0:
                state = f"{cyan}APPROACH {strat.proximity_pct:+.1f}%{reset}"
            else:
                state = f"{gray}{strat.proximity_pct:+.1f}%{reset}"
            freq = strat.annual_trades if strat.annual_trades is not None else "n/a"
            strategy_lines.append(
                f"{key} T{strat.tier} {getattr(strat, 'timeframe', '?')} | "
                f"Freq: {freq} | WR {strat.win_rate:.1f}% DD {strat.max_dd:.2f}% | "
                f"R {strat.tp1_r:.1f}/{strat.tp2_r:.1f} | "
                f"P {getattr(strat, 'signal_phase', '') or '-'} | {state}")

        waiting = []
        if self.waiting_queue:
            waiting.append(f"WAITING {len(self.waiting_queue)}: " + ", ".join(
                item['strat'] for item in self.waiting_queue))
        disabled_count = len(self.strategy_pool) - len(active_pool)
        strategy_header = (
            f"STRATEGIES {len(active_pool)} ON / {len(self.strategy_pool)}"
            + (f" | {disabled_count} off" if disabled_count else ""))
        recent_events = list(getattr(C, "dash_events", ()).events)
        footer = (
            f"{gray}[1-7] close slot | [-] long | [B/X] broker x2 | "
            f"[R] reset x2 | [G] strategies | [M] live | [D] dry | [T] board{reset}")

        border = f"{bold}{C.C_BLUE}"
        ledger_body = slot_lines or [f"{gray}no physical slots registered{reset}"]
        body_limit = max(1, max_rows - 1)
        lines = [self._pad_dashboard_line(
            self._fit_dashboard_line(header, width), width)]

        def fixed_panel(title: str, body: list[str], panel_width: int,
                        height: int) -> list[str]:
            return self._panel(title, body, panel_width, border=border,
                               title_color=f"{bold}{cyan}", reset=reset,
                               height=height)

        def fixed_pair(left_title: str, left_body: list[str],
                       right_title: str, right_body: list[str],
                       height: int) -> list[str]:
            left_width = (width - 1) // 2
            right_width = width - 1 - left_width
            return self._two_panels(
                fixed_panel(left_title, left_body, left_width, height),
                fixed_panel(right_title, right_body, right_width, height),
                width, height=height)

        # Master layout: widths and heights come only from the viewport. Data
        # is clipped/padded inside each fixed panel, so no row can resize or
        # open a box while the bot is running.
        icons = {
            "market": "◈", "capital": "◆", "gates": "⚑", "execution": "▶",
            "slots": "▤", "strategies": "◉", "events": "◷",
        }
        sh_long, sh_short = self._shadow_counts()
        execution_body = [
            f"LONG SHORT SHARED | "
            f"OPEN {len(occupied_slots)} | WAITING {len(self.waiting_queue)}",
            f"{C.C_MAGENTA}SHADOW{reset} L={sh_long} S={sh_short} "
            f"Total={len(self._shadow_positions)}/{self._shadow_max}",
            f"{cyan}DATA{reset} saved={self._saved_total} "
            f"kept={self._clean_kept} clean={self._clean_dropped} "
            f"rows={self._data_rows} (L{self._data_live}/P{self._data_paper}/S{self._data_shadow}) "
            f"telem={getattr(self, '_telem_saved', 0)}",
            f"{gray}Ctrl+b d detach | [G] strategy desk{reset}",
        ]
        wide = width >= 110
        room = max(0, body_limit - len(lines))
        if size.lines <= 24:
            # Tiny terminals: reserve the slot ledger before assigning rows
            # to the upper panels. GATES gets five body rows so its entry
            # reason stays visible; MARKET/CAPITAL and EXECUTION share the
            # remaining fixed rows without ever opening a border.
            ledger_h = min(8, max(3, room - 13))
            upper_h = max(0, room - ledger_h)
            gate_h = min(7, max(3, upper_h - 3))
            market_h = max(3, upper_h - gate_h)
            layout = [
                ("pair", f"{icons['market']} MARKET", market_lines,
                 f"{icons['capital']} CAPITAL", capital_lines, market_h),
                ("pair", f"{icons['gates']} GATES", gate_lines,
                 f"{icons['execution']} EXECUTION", execution_body, gate_h),
                ("single", f"{icons['slots']} SLOT LEDGER", ledger_body, ledger_h),
            ]
        elif wide:
            # Fixed heights by terminal class. Larger screens can afford the
            # full ledger and a strategy/event stream below it.
            compact = size.lines < 30
            pair_h = 9 if room >= 36 else 8 if room >= 26 else 6
            market_h = gate_h = pair_h
            ledger_h = 8 if compact else min(13, max(5, room - pair_h * 2))
            if compact:
                market_h, gate_h, ledger_h = 6, 7, 8
            layout = [
                ("pair", f"{icons['market']} MARKET", market_lines,
                 f"{icons['capital']} CAPITAL", capital_lines, market_h),
                ("pair", f"{icons['gates']} GATES", gate_lines,
                 f"{icons['execution']} EXECUTION", execution_body, gate_h),
                ("single", f"{icons['slots']} SLOT LEDGER", ledger_body, ledger_h),
            ]
        else:
            pair_h = 7 if room >= 32 else 6 if room >= 24 else 5
            ledger_h = min(8, max(3, room - (pair_h * 2 + 7)))
            layout = [
                ("single", f"{icons['market']} MARKET", market_lines + capital_lines,
                 pair_h + 5),
                ("single", f"{icons['gates']} GATES", gate_lines, pair_h + 2),
                ("single", f"{icons['slots']} SLOT LEDGER", ledger_body, ledger_h),
            ]

        used = 0
        for item in layout:
            if item[0] == "pair":
                block = fixed_pair(item[1], item[2], item[3], item[4], item[5])
            else:
                block = fixed_panel(item[1], item[2], width, item[3])
            if used + len(block) > room:
                break
            lines.extend(block)
            used += len(block)

        # The remaining fixed-height rows belong to the desk/event stream.
        room = max(0, body_limit - len(lines))
        show_strategies = room >= 3
        show_events = room >= 7
        if show_strategies:
            desk_h = room if not show_events else max(3, room // 2)
            desk_h = min(desk_h, max(3, room))
            visible_rows = max(1, desk_h - 2)
            if visible_rows <= 1:
                strategy_body = [strategy_header]
            else:
                shown = strategy_lines[:visible_rows - 1]
                hidden = len(strategy_lines) - len(shown)
                strategy_body = [strategy_header] + shown
                if hidden > 0:
                    strategy_body.append(f"{gray}+{hidden} more strategies{reset}")
            if len(lines) + desk_h <= body_limit:
                lines.extend(fixed_panel(f"{icons['strategies']} STRATEGY DESK",
                                         strategy_body, width, desk_h))
            room = max(0, body_limit - len(lines))
        if show_events and room >= 3:
            event_h = room
            event_rows = recent_events[-max(1, event_h - 2):]
            lines.extend(fixed_panel(f"{icons['events']} EVENT STREAM",
                                     event_rows, width, event_h))
        if waiting:
            notice = f"{gray}{waiting[0]}{reset}"
            if len(lines) < body_limit:
                lines.append(self._pad_dashboard_line(
                    self._fit_dashboard_line(notice, width), width))
        lines = lines[:body_limit]
        footer_line = self._fit_dashboard_line(footer, width)
        lines.extend("" for _ in range(max(0, body_limit - len(lines))))
        lines.append(footer_line)
        lines = [self._fit_dashboard_line(line, width) for line in lines]
        C.dash_logger.info("\033[2J\033[H" + "\n".join(lines),
                           extra={"dashboard": True})

    async def process_control_action(self, action_data: dict) -> dict:
        """Add bulk live toggles used by the strategy overlay and socket menu."""
        action = action_data.get("action")
        if action in ("strategy_enable_all", "strategy_disable_all"):
            return await self.set_all_strategies(action == "strategy_enable_all")
        if action == "strategy_list_all":
            return {"status": "ok",
                    "strategies": self.strategy_menu_rows(
                        str(action_data.get("sort", "")).lower())}
        if action in ("slot_enable", "slot_disable", "slot_toggle"):
            try:
                slot_no = int(action_data.get("slot"))
            except (TypeError, ValueError):
                return {"status": "error", "message": "slot number required"}
            if action == "slot_toggle":
                enabled = not self.slot_enabled.get(slot_no, True)
            else:
                enabled = action == "slot_enable"
            return self.set_slot_enabled(slot_no, enabled)
        if action == "slot_list_all":
            return {"status": "ok", "slots": self.slot_switch_rows()}
        if action == "governor_state":
            return {"status": "ok", "governor": self.governor.to_dict()}
        if action == "governor_config_get":
            return {"status": "ok",
                    "config": governor_mod.load_config(self.governor_config_file)}
        if action == "governor_config_save":
            config = action_data.get("config")
            if not isinstance(config, dict):
                return {"status": "error", "message": "config object required"}
            applied = governor_mod.apply_config(config)
            path = Path(self.governor_config_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(applied, indent=2) + "\n", encoding="utf-8")
            self._reload_governor_config(force=True)
            levels = ", ".join(
                f"L{lev}:{applied['levels'][str(lev)]['min_wr']:.1f}%"
                for lev in range(1, 6))
            direction = str(applied.get("direction_mode", "short"))
            return {"status": "ok",
                    "message": (f"Governor thresholds saved · {levels} · "
                                f"direction {direction}"),
                    "config": applied}
        if action == "master_config_save":
            incoming = action_data.get("main_slots")
            if not isinstance(incoming, dict):
                return {"status": "error",
                        "message": "main_slots object required"}
            master_path = PKG_DIR / "strategy_pool" / "master.json"
            try:
                data = (json.loads(master_path.read_text(encoding="utf-8"))
                        if master_path.is_file() else {})
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            slots = data.get("main_slots")
            if not isinstance(slots, dict):
                slots = {}
            for key in ("slot_1", "slot_2"):
                entry = incoming.get(key)
                if not isinstance(entry, dict):
                    continue
                cur = slots.get(key) if isinstance(slots.get(key), dict) else {}
                try:
                    budget = float(entry.get("budget_pct",
                                             cur.get("budget_pct", 10.0)))
                    lev = float(entry.get("max_lev",
                                          cur.get("max_lev", 3.0)))
                except (TypeError, ValueError):
                    return {"status": "error",
                            "message": f"invalid numbers for {key}"}
                if not 0.0 <= budget <= 100.0:
                    return {"status": "error",
                            "message": "budget_pct must be 0..100"}
                if not 0.0 <= lev <= 125.0:
                    return {"status": "error",
                            "message": "max_lev must be 0..125"}
                cur["budget_pct"] = round(budget, 2)
                cur["max_lev"] = round(lev, 2)
                slots[key] = cur
            data["main_slots"] = slots
            master_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = master_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, master_path)
            # Apply immediately to the running slots so the board/slot ledger
            # reflects the new budget/leverage without an engine restart.
            budget_scale = float(os.getenv("SLOT_BUDGET_SCALE", "1.0") or 1.0)
            for key, slot_no in (("slot_1", 1), ("slot_2", 2)):
                entry = slots.get(key)
                slot = self.slots.get(slot_no)
                if not isinstance(entry, dict) or slot is None:
                    continue
                try:
                    slot.budget_pct = (float(entry.get("budget_pct", 0.0))
                                       / 100.0 * budget_scale)
                    slot.max_lev = float(entry.get("max_lev", 0.0))
                except (TypeError, ValueError):
                    continue
            return {"status": "ok",
                    "message": "Main slot budget/leverage saved and applied",
                    "main_slots": slots}
        if action == "market_options":
            options = []
            for symbol, row in (getattr(self.exchange, "markets", {}) or {}).items():
                if (row.get("active", True) and row.get("swap")
                        and str(row.get("settle", "")).lower()
                        == str(self.settle).lower()):
                    options.append(str(symbol))
            return {"status": "ok", "market": str(self.market),
                    "markets": sorted(set(options))}

        if action == "market_scan":
            max_markets = int(action_data.get("max_markets", 40) or 40)
            ranked = await self._scan_all_markets(max_markets=max_markets)
            return {
                "status": "ok",
                "message": f"Scanned {len(ranked)} markets",
                "scanned_at": self.sub_market_scan_ts,
                "markets": ranked,
                "top": list(ranked.items())[:5],
            }
        if action == "market_snipe":
            if self._has_open_exposure() or bool(getattr(self, "_shadow_positions", {})):
                return {"status": "error",
                        "message": "Close all live and shadow trades before snipe."}
            min_score = float(action_data.get("min_score", 45) or 45)
            ranked = await self._scan_all_markets(max_markets=60)
            if not ranked:
                return {"status": "error", "message": "No market data returned."}
            best_sym, best = next(iter(ranked.items()))
            if best.get("score", 0) < min_score:
                return {
                    "status": "error",
                    "message": f"No bearish market meets min_score {min_score} (best {best_sym} score {best.get('score')}).",
                    "markets": ranked,
                }
            return await self.set_market(best_sym)
        if action == "sub_market_config_get":
            return {"status": "ok",
                    "config": self._sub_market_config(),
                    "auto_snipe": bool(getattr(self, "sub_market_auto_snipe", False)),
                    "main_market": str(getattr(self, "sub_market_main_market",
                                               self._sub_market_config().get("main_market", DEFAULT_MARKET))),
                    "scan": self.sub_market_scan,
                    "scan_ts": self.sub_market_scan_ts,
                    "current_market": str(self.market)}
        if action == "sub_market_config_save":
            config = action_data.get("config")
            if not isinstance(config, dict):
                return {"status": "error", "message": "config object required"}
            try:
                merged = self._sub_market_config()
                merged.update(config)
                SUB_MARKET_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
                tmp = SUB_MARKET_CONFIG_FILE.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(merged, indent=2) + "\n",
                               encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, SUB_MARKET_CONFIG_FILE)
                # Apply enabled immediately without restart.
                enabled = bool(merged.get("enabled", False))
                self.sub_market_auto_snipe = enabled
                main_market = str(merged.get("main_market", DEFAULT_MARKET))
                if main_market.strip().lower() == "auto":
                    main_market = str(self.market)
                self.sub_market_main_market = main_market
                # Selected SUB markets start their 1-month paper training
                # immediately, even before the next scanner tick.
                saved_cfg = self._sub_market_config()
                if (bool(saved_cfg.get("train_enabled", True))
                        and str(saved_cfg.get("sub_markets_mode")) == "custom"):
                    for sym in (saved_cfg.get("sub_markets") or [])[
                            :int(saved_cfg.get("train_markets_per_loop", 1) or 1)]:
                        if self._schedule_sub_market_training(sym, saved_cfg):
                            break
                return {"status": "ok",
                        "message": "Sub-market auto-sniper config saved.",
                        "config": saved_cfg}
            except OSError as exc:
                return {"status": "error",
                        "message": f"Could not save sub-market config: {exc}"}
        if action == "sub_market_slots_get":
            slots = {}
            for slot_no in SUB_MARKET_SLOT_NOS:
                slot = self.sub_market_slots.get(slot_no, {})
                slots[str(slot_no)] = {
                    'slot_no': slot.get('slot_no'),
                    'market': slot.get('market', ''),
                    'side': slot.get('side', 'short'),
                    'entry_price': slot.get('entry_price', 0.0),
                    'size': slot.get('size', 0.0),
                    'notional': slot.get('notional', 0.0),
                    'unrealized_pnl': slot.get('unrealized_pnl', 0.0),
                    'status': slot.get('status', 'empty'),
                    'opened_at': slot.get('opened_at', 0.0),
                    'sl_price': slot.get('sl_price', 0.0),
                    'ladder_chunk_index': slot.get('ladder_chunk_index', 0),
                    'ladder_total_chunks': slot.get('ladder_total_chunks', 0),
                    'ladder_max_chunks': slot.get('ladder_max_chunks', 0),
                    'ladder_lower_band': slot.get('ladder_lower_band', 0.0),
                    'ladder_upper_band': slot.get('ladder_upper_band', 0.0),
                    'ladder_anchor_price': slot.get('ladder_anchor_price', 0.0),
                }
            return {"status": "ok",
                    "slots": slots,
                    "open_count": self.sub_market_open_count(),
                    "total_notional": self.sub_market_total_notional(),
                    "available": self.sub_market_slot_available()}
        if action == "sub_market_slots_open":
            market = str(action_data.get('market', '')).strip().upper()
            entry_price = float(action_data.get('entry_price', 0) or 0)
            size = float(action_data.get('size', 0) or 0)
            sl_price = float(action_data.get('sl_price', 0) or 0)
            if not market or entry_price <= 0 or size <= 0:
                return {"status": "error", "message": "market, entry_price, size required."}
            slot_no = self.sub_market_slot_available(market)
            if slot_no is None:
                return {"status": "error", "message": "No sub-market slot available."}
            ok = self.sub_market_open_slot(slot_no, market, entry_price, size, sl_price)
            if ok:
                return {"status": "ok", "message": f"Opened sub-market slot {slot_no} in {market}.",
                        "slot": slot_no}
            return {"status": "error", "message": f"Could not open sub-market slot {slot_no}."}
        if action == "sub_market_slots_close":
            slot_no = int(action_data.get('slot_no', 0) or 0)
            exit_price = float(action_data.get('exit_price', 0) or 0)
            if (slot_no not in SUB_MARKET_SLOT_NOS
                    and slot_no not in LEGACY_SUB_SLOT_NOS):
                return {"status": "error", "message": "Invalid sub-market slot number."}
            slot = self.sub_market_slots.get(slot_no) or {}
            if slot.get("status") != "open":
                return {"status": "error", "message": f"Slot {slot_no} is not open."}
            # Use the exchange-safe close path so a manual board close cancels
            # the protective stop and submits a reduce-only order. If that
            # fails the sleeve stays bookkept and its stop is re-armed.
            closed = await self._close_sub_market_slot(
                slot_no, "MANUAL", exit_price or None)
            if not closed:
                return {"status": "error",
                        "message": f"Close failed for slot {slot_no}; stop re-armed."}
            return {"status": "ok", "message": f"Closed sub-market slot {slot_no}.",
                    "slot": slot_no}
        return await super().process_control_action(action_data)


V14MultiSlotPortfolioEngine = PluginSlotEngine


async def main_async() -> None:
    engine = PluginSlotEngine()
    engine_task = None
    try:
        await engine.init()
        # Start the sub-market auto-sniper background task (flat-account only).
        asyncio.create_task(engine._sub_market_sniper_loop())
        # Periodically re-learn price-reaction zones from fresh 1m history.
        asyncio.create_task(engine._price_reaction_relearn_loop())
        textual_start = (
            DISPLAY_MODE == "textual"
            and sys.stdin.isatty()
            and not os.getenv("V14_HEADLESS")
            and not os.getenv("V14_BOARD_CHILD"))
        if textual_start:
            engine._display_handoff = True
        engine_task = asyncio.create_task(engine.run())
        if textual_start:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()
            env = os.environ.copy()
            env["V14_BOARD_PARENT"] = os.path.abspath(ROOT / "v14_board.py")
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(ROOT / "v14_board.py"),
                "--socket", engine.sock_path,
                cwd=str(ROOT), env=env,
            )
            try:
                returncode = await proc.wait()
            finally:
                if proc.returncode is None:
                    proc.terminate()
                    await proc.wait()
            engine._display_handoff = False
            if returncode == 42:
                ENGINE.dash_logger.info(
                    "🖥️  [VIEW] Switched to ANSI; press [T] to reopen the Board.")
            elif returncode != 0:
                ENGINE.dash_logger.info(
                    f"🖥️  [VIEW] Textual Board exited ({returncode}); using ANSI.")
            else:
                ENGINE.dash_logger.info(
                    "🖥️  [VIEW] Board closed; engine is still trading. "
                    "Press [T] to reopen it.")
            engine.last_dash_time = 0.0
            engine.setup_stdin_listener()
        await engine_task
    except KeyboardInterrupt:
        ENGINE.dash_logger.info("Bot stopped by user.")
        if engine_task is not None:
            engine_task.cancel()
        engine.save_statistics()
    except Exception as exc:
        ENGINE.logger.critical("Fatal error: %s", exc)
        if engine_task is not None:
            engine_task.cancel()
        engine.save_statistics()


def main() -> None:
    import asyncio
    import argparse

    global DISPLAY_MODE
    parser = argparse.ArgumentParser(description="V14 plugin slot engine")
    parser.add_argument("--ansi", action="store_true",
                        help="start with the ANSI console instead of Textual")
    parser.add_argument("--textual", action="store_true",
                        help="start with the cell Textual Board (default)")
    args, _unknown = parser.parse_known_args()
    if args.ansi:
        DISPLAY_MODE = "ansi"
    elif args.textual:
        DISPLAY_MODE = "textual"

    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        pass
    finally:
        # Batched Governor writes may leave <25 trades unsaved on shutdown.
        try:
            ENGINE._governor_persist(force=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
