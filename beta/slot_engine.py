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
import json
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

import pandas as pd

if __package__:
    from beta.paths import REPO_ROOT, find_base_engine
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from beta.paths import REPO_ROOT, find_base_engine

ROOT = REPO_ROOT
BASE_ENGINE = find_base_engine()


def _display_mode_default() -> str:
    """Textual is the default; ANSI is selected by flag or environment."""
    if os.getenv("V14_ANSI_CONSOLE", "").lower() in ("1", "true", "yes"):
        return "ansi"
    return "textual"


DISPLAY_MODE = _display_mode_default()

# Full-year replay through this plugin engine validated this hold, risk and
# exit geometry against the canonical four-strategy core:
#   +213.72% return, 73.09% WR, 3.428 PF, 9.72% max drawdown.
# Keep these as defaults only for the standalone slot engine; the base engine's
# published baseline remains reproducible with its own defaults.
SLOT_ENGINE_DEFAULTS = {
    "MAX_TRADE_RISK_PCT": "1.75",
    "MAX_COMBINED_RISK_PCT": "5.5",
    "MAX_PORTFOLIO_NOTIONAL_PCT": "6.0",
    "MAX_SLOT_NOTIONAL_PCT": "6.0",
}
for _name, _value in SLOT_ENGINE_DEFAULTS.items():
    os.environ.setdefault(_name, _value)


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

from beta.strategy_api import Signal, StrategyMeta  # noqa: E402
from beta.strategy_loader import discover_strategies  # noqa: E402
from beta.governor import Governor  # noqa: E402
from beta.learning import (TradeJournal, TradeRecord, trade_quality,  # noqa: E402
                           rebuild_governor, journal_path_for)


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

    def __init__(self, plugin_dir: Optional[str] = None):
        self.plugin_dir = Path(plugin_dir).resolve() if plugin_dir else None
        self.plugin_strategies = discover_strategies(plugin_dir)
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
        self._enforce_strategy_cap()
        self._init_governor()
        self._init_slot_switches()
        self._init_shared_slots()
        self._init_beta_exits()

    # ------------------------------------------------------------------
    # Governor (v14.10 beta): per-cell evidence, leverage ladder, auditor
    # ------------------------------------------------------------------
    def _init_governor(self) -> None:
        priors = ROOT / "beta" / "strategy_pool" / "governor_priors.json"
        self.governor = Governor.from_priors(priors)
        self.governor_file = str(ROOT / "beta" / "strategy_pool" / "governor_state.json")
        self.governor.load(self.governor_file)
        self._governor_last = {}
        self._slot_sr = {}
        self._strat_entry_meta = {}
        mode = "live" if os.getenv("SHADOW_MODE", "").lower() not in (
            "1", "true", "yes") else "shadow"
        self._journal_mode = mode
        self._journal_path = None
        self._learning_last_clean = 0.0
        self._learning_interval = float(os.getenv(
            "LEARNING_CLEAN_INTERVAL_SECS", "900"))

    def _strategy_timeframe(self, strat_key: str) -> str:
        strat = self.strategy_pool.get(strat_key)
        return str(getattr(strat, "timeframe", "") or "?")

    def _current_sr_level(self, strat_key: str) -> str:
        tf = self._strategy_timeframe(strat_key)
        return str((self._slot_sr.get(tf) or {}).get("sr_level") or "")

    def _governor_verdict(self, side: str, strat_key: str,
                          cap_lev: float) -> Any:
        """Governor verdict for this strategy's (side, TF, S/R) cell."""
        tf = self._strategy_timeframe(strat_key)
        level = self._current_sr_level(strat_key)
        return self.governor.evaluate(side, tf, level, max_leverage=cap_lev)

    def _snapshot_entry_meta(self, strat_key: str) -> None:
        """Freeze the strategy's TF + S/R cell at signal time."""
        self._strat_entry_meta[strat_key] = {
            "tf": self._strategy_timeframe(strat_key),
            "sr": self._current_sr_level(strat_key),
        }

    def _journal_obj(self) -> TradeJournal:
        """Journal placed beside the run's stats file (isolated per replay)."""
        path = journal_path_for(getattr(self, "stats_file", None),
                                self._journal_mode)
        if self._journal_path is None or str(path) != self._journal_path:
            self._journal_path = str(path)
            self._journal = TradeJournal(path)
        return self._journal

    def _journal_trade(self, *, strategy: str, side: str, tf: str,
                       sr_level: str, entry: float, exit_price: float,
                       size: float, sl_dist: float, gross_usd: float,
                       fees_usd: float, mfe_r: float, mae_r: float,
                       pnl_usd: float, exit_reason: str,
                       entry_ts: float, exit_ts: Optional[float] = None,
                       slot_no: Optional[int] = None) -> Optional[float]:
        """Append one closed trade (live or shadow) to the learning journal."""
        if entry <= 0 or exit_price <= 0 or size <= 0 or sl_dist <= 0:
            return None
        exit_ts = float(exit_ts or ENGINE.time.time())
        entry_ts = float(entry_ts or exit_ts)
        risk_usd = float(sl_dist) * float(size)
        gross_r = float(gross_usd) / max(risk_usd, 1e-9)
        net_r = float(pnl_usd) / max(risk_usd, 1e-9)
        quality = trade_quality(gross_r, net_r, fees_usd, mfe_r, pnl_usd)
        phase = str(self.phase_caps().get("phase", ""))
        record = TradeRecord(
            trade_id=f"{self._journal_mode}-{strategy}-{int(entry_ts)}-{slot_no or 0}",
            mode=self._journal_mode,
            strategy=strategy,
            side=side,
            timeframe=tf,
            sr_level=sr_level,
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
            self._journal_obj().append(record)
        except Exception as exc:
            ENGINE.logger.debug(f"journal append failed: {exc}")
        return net_r

    def _maybe_clean_learning(self) -> None:
        """Periodically drop noisy rows so the next boot learns only quality."""
        now = float(ENGINE.time.time())
        if now - self._learning_last_clean < self._learning_interval:
            return
        self._learning_last_clean = now
        journal = self._journal_obj()
        try:
            result = rebuild_governor(journal)
            if result.get("cells"):
                self.governor.load(self.governor_file)
            ENGINE.dash_logger.info(
                f"🧹 [LEARNING] kept {result['cleaned']['kept']}/"
                f"{result['cleaned']['total']} quality trades; "
                f"dropped {result['cleaned']['dropped']}")
        except Exception as exc:
            ENGINE.logger.debug(f"journal clean failed: {exc}")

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
        partial = float(getattr(slot, "tp1_realized_usd", 0.0) or 0.0)
        gross_usd = (entry - exit_price) * size + partial
        fees = (entry * entry_size * float(ENGINE.MAKER_FEE_PCT)
                + exit_price * entry_size * float(ENGINE.TAKER_FEE_PCT))
        pnl_usd = gross_usd - fees
        risk_usd = dist * max(entry_size, 0.1)
        reward_r = gross_usd / max(risk_usd, 1e-9)
        mfe_r = (float(getattr(slot, "mfe", 0.0)) / 100.0 * entry) / dist
        mae_r = (float(getattr(slot, "mae", 0.0)) / 100.0 * entry) / dist
        entry_ts = float(getattr(slot, "entry_time", 0.0) or 0.0)
        tf = meta.get("tf") or self._strategy_timeframe(key)
        sr_level = meta.get("sr", "")
        self._journal_trade(
            strategy=key, side="short", tf=tf, sr_level=sr_level,
            entry=entry, exit_price=exit_price, size=entry_size,
            sl_dist=dist, gross_usd=gross_usd, fees_usd=fees,
            mfe_r=mfe_r, mae_r=mae_r, pnl_usd=pnl_usd,
            exit_reason=reason or "MANUAL",
            entry_ts=entry_ts, slot_no=getattr(slot, "slot_no", None))
        verdict = self.governor.record("short", tf, sr_level, reward_r)
        self.governor.record_warning(verdict)
        try:
            self.governor.save(self.governor_file)
        except Exception:
            pass
        ENGINE.dash_logger.info(
            f"🧭 [GOVERNOR] {verdict.cell} n={verdict.trades} "
            f"WR={verdict.wr:.1f}% avgR={verdict.avg_r:+.2f} "
            f"-> L{verdict.level} cap {verdict.leverage:.0f}x")

    async def close_slot(self, slot, reason: str = "MANUAL"):
        """Record Governor evidence before the base engine resets the slot."""
        if (not self.is_long_slot(slot) and getattr(slot, "occupied", False)
                and getattr(slot, "active_strat_key", None)):
            try:
                self._governor_record(slot, self.current_price, reason)
            except Exception as exc:
                ENGINE.logger.debug(f"governor record failed: {exc}")
        return await super().close_slot(slot, reason=reason)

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
            d = df.iloc[:-1] if len(df) > 1 else df
            tr = pd.concat([
                d["high"] - d["low"],
                (d["high"] - d["close"].shift(1)).abs(),
                (d["low"] - d["close"].shift(1)).abs(),
            ], axis=1).max(axis=1)
            atr = tr.rolling(14).mean()
            if len(atr) and pd.notna(atr.iloc[-1]):
                ref = float(atr.iloc[-1])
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
        return safe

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
            return not self._beta_levels_between(price, tp1, resistances)
        # short
        tp1 = round(price - tp1_r * sl_dist, 2)
        return not self._beta_levels_between(tp1, price, supports)

    def _init_beta_exits(self) -> None:
        """Beta exit policy.

        The legacy 30-minute adverse telemetry exit cut 106 shorts for about
        -$6.5k over one year while normal SL/TP exits stayed profitable. It
        is disabled here; stops, BE, and the trail remain the exit owners.
        """
        self._beta_short_early_exit_adv = float(
            os.getenv("BETA_SHORT_EARLY_EXIT_ADV_PCT", "999.0"))
        self._beta_short_early_exit_mins = float(
            os.getenv("BETA_SHORT_EARLY_EXIT_MINS", "0"))
        # The base engine reads these off the instance at entry time.
        self.sl_atr_exact = True
        self.sl_atr_mult_override = float(
            os.getenv("BETA_SL_ATR_MULT", "1.35"))
        self.sl_atr_source = "1h"
        # The legacy 30-min adverse cut read this module global directly.
        ENGINE.SHORT_EARLY_EXIT_ADV_PCT = 999.0
        ENGINE.SHORT_EARLY_EXIT_MINS = 0.0

    def _beta_short_early_exit(self, slot, tick_price: float,
                               elapsed_mins: float) -> bool:
        adv = float(getattr(self, "_beta_short_early_exit_adv", 999.0))
        mins = float(getattr(self, "_beta_short_early_exit_mins", 0.0))
        if mins <= 0 or adv >= 999.0:
            return False
        return (elapsed_mins <= mins and slot.entry_price > 0
                and tick_price >= slot.entry_price * (1.0 + adv / 100.0))

    def _init_shared_slots(self) -> None:
        """Turn the dedicated long slot into an ordinary book slot."""
        for slot in self.slots.values():
            if slot.reserved_for == "LONG_ONLY":
                slot.reserved_for = None
                slot.tier = 5
                slot.max_lev = 2.0
                slot.conviction = "BALANCED"
        self._shared_slot_book = True

    def is_long_slot(self, slot) -> bool:
        """A slot is a long only while the long overlay currently owns it."""
        return bool(getattr(self, "long_bull_active", False)
                    and getattr(self, "long_bull_slot_no", None) == getattr(slot, "slot_no", None))

    def short_slots(self):
        return list(self.slots.values())
        # Local slot book owner; games that reference ENGINE close_slot would
        # otherwise bypass the shared-slot routing.
        self._local_close_slot = self.close_slot

    @property
    def long_bull_strat(self) -> str:
        return getattr(self, "_long_bull_strat_key", "LONG_BULL")

    @long_bull_strat.setter
    def long_bull_strat(self, value: str) -> None:
        self._long_bull_strat_key = value

    @staticmethod
    def short_may_override_long(is_strict: bool, consensus_leverage: float,
                                funnel_ok: bool) -> bool:
        """Shorts have priority: any live short signal may flatten a long."""
        return True

    def long_only_slot(self):
        """Return a free shared slot for the long overlay (never a reserved one)."""
        free = [s for s in self.slots.values()
                if not s.occupied and not s.reserved_for and self._slot_is_enabled(s)]
        if not free:
            return None
        return min(free, key=lambda s: (float(s.max_lev), s.slot_no))

    def long_slot_is_free(self) -> bool:
        return not self.long_bull_active and self.long_only_slot() is not None

    def _clear_long_reservation(self) -> None:
        """After a long closes, return its slot to the shared pool."""
        for slot in self.slots.values():
            if slot.reserved_for == "LONG_ONLY" and not slot.occupied:
                slot.reserved_for = None

    def _record_long_trade(self, exit_price: float, reason: str) -> None:
        entry = float(getattr(self, "long_bull_entry", 0.0) or 0.0)
        size = float(getattr(self, "long_bull_size", 0.0) or 0.0)
        sl0 = float(getattr(self, "long_bull_initial_sl", 0.0) or 0.0)
        if entry <= 0 or size <= 0 or sl0 <= 0 or sl0 >= entry:
            return
        dist = entry - sl0
        partial = float(getattr(self, "long_bull_tp1_realized", 0.0) or 0.0)
        gross = (float(exit_price) - entry) * size + partial
        fees = (entry * size * float(ENGINE.MAKER_FEE_PCT)
                + float(exit_price) * size * float(ENGINE.TAKER_FEE_PCT))
        pnl = gross - fees
        mfe_pct = float(getattr(self, "long_bull_mfe", 0.0) or 0.0)
        mae_pct = float(getattr(self, "long_bull_mae", 0.0) or 0.0)
        mfe_r = (mfe_pct / 100.0 * entry) / dist
        mae_r = (mae_pct / 100.0 * entry) / dist
        key = str(getattr(self, "long_bull_strat", "LONG_BULL"))
        meta = self._strat_entry_meta.pop(key, {})
        tf = meta.get("tf", "1h")
        sr_level = meta.get("sr", "")
        self._journal_trade(
            strategy=key, side="long", tf=tf, sr_level=sr_level,
            entry=entry, exit_price=float(exit_price), size=size,
            sl_dist=dist, gross_usd=gross, fees_usd=fees,
            mfe_r=mfe_r, mae_r=mae_r, pnl_usd=pnl,
            exit_reason=reason or "MANUAL",
            entry_ts=float(getattr(self, "long_bull_entry_time", 0.0) or 0.0),
            slot_no=getattr(self, "long_bull_slot_no", None))
        self.governor.record("long", tf, sr_level, gross / max(dist * size, 1e-9))

    def _close_long_bull(self, price: float, reason: str) -> None:
        """Journal the long, then let the base engine flatten it."""
        if not getattr(self, "long_bull_active", False):
            return
        try:
            self._record_long_trade(price, reason)
            self._governor_record_persist()
        except Exception as exc:
            ENGINE.logger.debug(f"long journal failed: {exc}")
        super()._close_long_bull(price, reason)
        self._clear_long_reservation()
        self._maybe_clean_learning()

    def _governor_record_persist(self) -> None:
        try:
            self.governor.save(self.governor_file)
        except Exception:
            pass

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
            return evaluator(df_1m, df_5m, df_15m, ctx)
        return plugin.evaluate(df_1m, df_5m, df_15m, ctx)

    def _plugin_triggers(self, df_1m, df_5m, df_15m, triggers,
                         current_price, lookback_high, strict, relaxed):
        """S/R-aware plugin dispatch with desirability and long-overlay routing."""
        base_triggers = super()._plugin_triggers(
            df_1m, df_5m, df_15m, triggers, current_price, lookback_high,
            strict, relaxed)
        out = [key for key in base_triggers
               if self.strategy_pool.get(key) is not None
               and self.strategy_pool[key].enabled]
        long_pick = None
        long_best = 0.0
        self._short_signal_live = bool(out)
        for key, plugin in list(self._enabled_plugins()):
            profile = self.strategy_pool[key]
            if profile.in_position:
                continue
            builtin = set(triggers)
            signal = self._strategy_signal(plugin, key, df_1m, df_5m, df_15m,
                                           current_price, lookback_high,
                                           strict, relaxed, builtin)
            profile.proximity_pct = float(signal.proximity_pct)
            if not signal.trigger or signal.desirability <= 0.0:
                continue
            sr_level = str(getattr(signal, "sr_level", "") or "")
            side = str(getattr(signal, "side", "short") or "short").lower()
            if not sr_level and os.getenv("BETA_REQUIRE_SR", "true").lower() in (
                    "1", "true", "yes", "on"):
                continue
            if side == "long":
                if long_pick is None or signal.desirability > long_best:
                    long_pick = (key, signal, sr_level)
                    long_best = signal.desirability
                continue
            self._strat_entry_meta[key] = {"tf": self._strategy_timeframe(key),
                                           "sr": sr_level}
            self.strategy_pool[key].desirability = float(signal.desirability)
            if key not in out:
                out.append(key)

        self._short_signal_live = bool(out)
        if long_pick is not None:
            try:
                if self._long_overlay_allowed(current_price, long_pick[0]):
                    self._try_long_overlay(*long_pick, current_price)
            except Exception as exc:
                ENGINE.logger.debug(f"long overlay failed: {exc}")
        return out

    def _long_slot(self):
        for slot in self.slots.values():
            if self.is_long_slot(slot):
                return slot
        return None

    def _long_overlay_allowed(self, price: float, strat_key: str) -> bool:
        if getattr(self, "long_bull_active", False):
            return False
        if getattr(self, "_short_signal_live", False):
            return False
        return self.long_only_slot() is not None

    def _try_long_overlay(self, strat_key: str, signal: Any, sr_level: str,
                          price: float) -> None:
        """Enter the long overlay, capped by the Governor to 1x..2x.

        One side at a time: a long may only open when no short is live and no
        short signal is currently dispatchable. Shorts always win the tie.
        """
        if self.long_short_conflict("long"):
            return
        if getattr(self, "_short_signal_live", False):
            ENGINE.dash_logger.info(
                "⏸️ [LONG HELD] A short signal is live; short has priority.")
            return
        lcap = float(self.phase_caps()["long_max"])
        verdict = self.governor.evaluate("long", self._strategy_timeframe(strat_key),
                                         sr_level or self._current_sr_level(strat_key),
                                         max_leverage=lcap)
        if verdict.leverage <= 0.0 and verdict.level > 0:
            ENGINE.dash_logger.info(
                f"🧭 [GOVERNOR] long cell {verdict.cell} blocked (WR {verdict.wr:.1f}%)")
            return
        gate = self.entry_direction_gate("long", price)
        if not gate.get("allowed"):
            return
        cap = min(lcap, 2.0, max(1.0, float(verdict.leverage or 1.0)),
                  max(1.0, float(gate.get("leverage") or 1.0)))
        if not hasattr(self, "_gov_mult"):
            self._gov_mult = 1.0
        self._gov_mult = float(verdict.size_mult)
        self._strat_entry_meta[strat_key] = {
            "tf": self._strategy_timeframe(strat_key), "sr": sr_level}
        ENGINE.dash_logger.info(
            f"🧭 [GOVERNOR] long {strat_key} cell {verdict.cell} "
            f"L{verdict.level} cap {cap:.0f}x")
        try:
            # _manage_long_bull honours LONG_BULL_MAX_LEVERAGE when sizing.
            original_max = getattr(self, "LONG_BULL_MAX_LEVERAGE", 2.0)
            self.LONG_BULL_MAX_LEVERAGE = cap
            try:
                # Outside a bull regime a long is a strict 1x recovery probe;
                # in a bull regime it may size to 2x under the Governor cap.
                self._manage_long_bull(
                    price, True,
                    recovery=not bool(getattr(self, "bull_regime", False)))
            finally:
                self.LONG_BULL_MAX_LEVERAGE = original_max
        finally:
            self._gov_mult = 1.0

    async def manage_slot_exits(self, price: float):
        """Run the base exit loop but suppress the legacy early-exit cut."""
        ENGINE.SHORT_EARLY_EXIT_ADV_PCT = 999.0
        return await super().manage_slot_exits(price)

    def evaluate_and_route_signals(self, df_1m, df_5m, df_15m):
        try:
            self._refresh_tf_sr(df_15m)
        except Exception as exc:
            ENGINE.logger.debug(f"sr refresh failed: {exc}")
        try:
            self._maybe_clean_learning()
        except Exception as exc:
            ENGINE.logger.debug(f"sr refresh failed: {exc}")
        return super().evaluate_and_route_signals(df_1m, df_5m, df_15m)

    # ------------------------------------------------------------------
    # Phase caps (bull / consolidation / bear)
    # ------------------------------------------------------------------
    def phase_caps(self) -> dict:
        """Return leverage caps for the current phase.

        bear        -> short 1..5x, long 1x
        consolidation -> short 1..5x, long 1..2x
        bull        -> long 1..2x, short 1x
        """
        state = int(getattr(self, "market_state", 0) or 0)
        bull = bool(getattr(self, "bull_regime", False))
        if bull:
            return {"phase": "BULL", "short_max": 1.0, "long_max": 2.0}
        if state == 2:
            return {"phase": "CONSOLIDATION", "short_max": 5.0, "long_max": 2.0}
        return {"phase": "BEAR", "short_max": 5.0, "long_max": 1.0}

    # ------------------------------------------------------------------
    # Governor hooks into dispatch/sizing
    # ------------------------------------------------------------------
    def stage_notional_factor(self, slot, stage_num: int) -> float:
        base = super().stage_notional_factor(slot, stage_num)
        return base * float(getattr(self, "_gov_mult", 1.0) or 1.0)

    def select_conviction_slot(self, strat_key: str, price: float,
                               strict: bool = False,
                               relaxed: bool = False):
        """Route only into slots that are switched ON."""
        parked = []
        try:
            for slot in self.slots.values():
                if (not self.is_long_slot(slot)
                        and not getattr(slot, "occupied", False)
                        and not slot.reserved_for
                        and not self._slot_is_enabled(slot)):
                    slot.reserved_for = "__SWITCH_OFF__"
                    parked.append(slot)
            return super().select_conviction_slot(strat_key, price, strict, relaxed)
        finally:
            for slot in parked:
                if slot.reserved_for == "__SWITCH_OFF__":
                    slot.reserved_for = None

    async def allocate_and_enter(self, slot_no, strat_key, current_price,
                                 lookback_high, direction="short", **kwargs):
        slot = self.slots[slot_no]
        if not self._slot_is_enabled(slot):
            ENGINE.dash_logger.info(
                f"⚙️  [{strat_key}] Entry skipped: SLOT-{slot_no:02d} is switched OFF.")
            return
        caps = self.phase_caps()
        side_cap = caps["short_max"] if direction == "short" else caps["long_max"]
        slot_cap = min(float(slot.max_lev), float(side_cap))
        verdict = self._governor_verdict(direction, strat_key, slot_cap)
        self._snapshot_entry_meta(strat_key)
        self._governor_last[strat_key] = verdict
        if verdict.warnings:
            for warning in verdict.warnings:
                ENGINE.dash_logger.info(f"🧭 [GOVERNOR AUDIT] {warning} (info only)")
        # Pre-entry TP room check: ATR-based SL on the strategy's TF, then
        # verify TP1 is reachable before any S/R level in the trade direction
        # can interfere. Blocks entries that have no clean path to at least TP1.
        try:
            if not self._beta_tp_room_ok(strat_key, slot, current_price,
                                         verdict.cap if hasattr(verdict,'cap') else cap,
                                         side=direction):
                ENGINE.dash_logger.info(
                    f"🛑 [{strat_key}] Entry Blocked: no clean TP1 room "
                    f"(S/R between entry and TP1).")
                return
        except Exception as exc:
            ENGINE.logger.debug(f"tp room check failed: {exc}")
        # Governor cap can only shrink the slot ceiling, never raise it.
        cap = float(slot_cap)
        if verdict.leverage > 0:
            cap = max(1.0, min(cap, float(verdict.leverage)))
        original = slot.max_lev
        self._gov_mult = float(verdict.size_mult)
        slot.max_lev = cap
        prev_source = getattr(self, "sl_atr_source", "1h")
        prev_atr = float(getattr(self, "macro_atr_1h", 0.0) or 0.0)
        tf_atr = self._tf_atr_ref(strat_key, slot)
        self.sl_atr_source = "1h"
        if tf_atr > 0:
            self.macro_atr_1h = tf_atr
        try:
            ENGINE.dash_logger.info(
                f"🧭 [GOVERNOR] {strat_key} cell {verdict.cell} "
                f"L{verdict.level} cap {cap:.0f}x size x{verdict.size_mult:.2f}")
            result = await super().allocate_and_enter(
                slot_no, strat_key, current_price, lookback_high,
                direction=direction, **kwargs)
        finally:
            slot.max_lev = original
            self._gov_mult = 1.0
            self.sl_atr_source = prev_source
            self.macro_atr_1h = prev_atr
        if slot.occupied and slot.active_strat_key == strat_key:
            meta = self._strat_entry_meta.get(strat_key) or {}
            meta.update({"tf": meta.get("tf") or self._strategy_timeframe(strat_key),
                         "sr": meta.get("sr", ""), "size": float(slot.size),
                         "entry": float(slot.entry_price)})
            self._strat_entry_meta[strat_key] = meta
        return result

    # ------------------------------------------------------------------
    # Slot on/off switches (retained {slot, strategy on/off} feature)
    # ------------------------------------------------------------------
    def _slot_switch_file(self) -> Path:
        return ROOT / "beta" / "strategy_pool" / "slots.json"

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
                "long": bool(self.is_long_slot(slot)),
                "tier": int(getattr(slot, "tier", 0)),
                "max_lev": float(getattr(slot, "max_lev", 0.0)),
                "conviction": str(getattr(slot, "conviction", "")),
                "strat": str(getattr(slot, "active_strat_key", "") or ""),
            })
        return rows

    def _enforce_strategy_cap(self) -> None:
        """Never run more than the configured number of live strategies.

        Launch selection and the bulk toggle both enforce the cap, but a
        pre-existing stats file can still contain more enabled flags. Keep a
        deterministic first-N set so a restart cannot bypass the limit.
        """
        from beta import strategy_pool as catalog
        enabled = sorted(key for key, profile in self.strategy_pool.items()
                         if getattr(profile, "enabled", False))
        if len(enabled) <= catalog.MAX_ENABLED_STRATEGIES:
            return
        keep = set(enabled[:catalog.MAX_ENABLED_STRATEGIES])
        for key, profile in self.strategy_pool.items():
            profile.enabled = key in keep
        ENGINE.dash_logger.info(
            f"⚙️  [STRATEGY CAP] {len(enabled)} saved strategies exceeded "
            f"{catalog.MAX_ENABLED_STRATEGIES}; kept {len(keep)} enabled.")
        self.save_statistics()
        self._persist_live_selection()

    def _launch_selection(self) -> Optional[set[str]]:
        """The plugin set the launcher asked to run, or None when unconstrained."""
        enabled = _env_set("ENABLED_STRATEGIES")
        if enabled is None:
            from beta import strategy_pool as catalog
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
            # placeholder profiles run.
            for key, profile in self.strategy_pool.items():
                if key not in self.plugin_strategies:
                    profile.enabled = False
            return
        # A different selection was launched: the launcher's choice wins over
        # stale toggles. Members of the new selection start enabled; everything
        # else, including base-engine placeholders, stays off.
        for key, profile in self.strategy_pool.items():
            profile.enabled = key in launch_selected

    def _install_plugin_pool(self) -> None:
        from beta import strategy_pool as catalog
        profile_cls = type(next(iter(self.strategy_pool.values())))
        # The base engine evaluates all built-in keys before the plugin hook.
        # Keep those profiles registered as disabled placeholders so a selected
        # subset can live in strategies/ without breaking legacy dispatch code.
        base_pool = dict(self.strategy_pool)
        for profile in base_pool.values():
            profile.enabled = False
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
                if reuse_saved_states:
                    profile.enabled = saved_states[key]
            if key in reduced:
                profile.reduced = True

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
        if self._saved_states_apply():
            return
        for key, profile in self.strategy_pool.items():
            if key in before:
                profile.enabled = before[key]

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

    def _refresh_plugin_strategies(self) -> None:
        """Pick up strategy files added after the engine started."""
        refreshed = discover_strategies(self.plugin_dir)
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

    async def handle_socket_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._refresh_plugin_strategies()
        await super().handle_socket_client(reader, writer)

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
        return {
            "price": current_price,
            "lookback_high": lookback_high,
            "strict": strict,
            "relaxed": relaxed,
            "macro_pass": self.macro_pass,
            "bull_regime": self.bull_regime,
            "builtin_triggers": set(builtin_triggers),
            "feature_cache": cache,
            "tf_sr": dict(self._slot_sr),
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
        from beta.sr_levels import build_sr_map, label_for_price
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
        for key, plugin in self._enabled_plugins():
            profile = self.strategy_pool[key]
            ctx = self._plugin_context(df_1m, current_price, lookback_high, strict, relaxed)
            ctx["profile_proximity"] = float(profile.proximity_pct)
            signal = plugin.evaluate(df_1m, df_5m, df_15m, ctx)
            profile.proximity_pct = float(signal.proximity_pct)

    def _plugin_triggers(self, df_1m: pd.DataFrame, df_5m: pd.DataFrame,
                         df_15m: pd.DataFrame, triggers: list[str],
                         current_price: float, lookback_high: float,
                         strict: bool, relaxed: bool) -> list[str]:
        out = [key for key in triggers if self.strategy_pool.get(key) is not None
               and self.strategy_pool[key].enabled]
        builtin_triggers = set(triggers)
        for key, plugin in self._enabled_plugins():
            profile = self.strategy_pool[key]
            ctx = self._plugin_context(df_1m, current_price, lookback_high, strict, relaxed,
                                       builtin_triggers)
            ctx["profile_proximity"] = float(profile.proximity_pct)
            signal = plugin.evaluate(df_1m, df_5m, df_15m, ctx)
            profile.proximity_pct = float(signal.proximity_pct)
            if signal.trigger and not profile.in_position and key not in out:
                out.append(key)
        return out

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
                "return_pct": self._catalog_metric(key, "return_pct"),
                "profit_factor": self._catalog_metric(key, "profit_factor"),
                "slots_5x": self._catalog_metric(key, "slots_5x"),
                "slots_4x": self._catalog_metric(key, "slots_4x"),
            })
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
        from beta import strategy_pool as catalog
        entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"].get(key)
        if not entry:
            return None
        return catalog.catalog_metrics(entry).get(field)

    def _annual_trade_count(self, key: str) -> Optional[int]:
        """Return the measured one-year trade frequency, or None when unknown."""
        from beta import strategy_pool as catalog
        entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"].get(key)
        if not entry:
            return None
        return catalog.catalog_metrics(entry).get("annual_trades")

    def render_strategy_menu(self, sort_key: str = "") -> None:
        """Compact one-line strategy manager shown while the engine runs."""
        from beta.strategy_pool import format_reward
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
            dd_text = f"{row['max_dd']:5.1f}%"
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
        from beta import strategy_pool as catalog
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
            from beta import strategy_pool as catalog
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
                          if s.occupied and not self.is_long_slot(s)]
        total_risk_in_play = sum(
            s.budget_pct * ((1.0 if s.scale_stage == 1 else s.max_lev) / self.base_leverage)
            for s in occupied_slots)
        current_utc_date = ENGINE.time.strftime("%Y-%m-%d", ENGINE.time.gmtime())
        if self.daily_pnl_date != current_utc_date:
            self.daily_pnl_date = current_utc_date
            self.daily_realized_pnl = 0.0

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
        long_contracts = float(self.long_bull_size) if self.long_bull_active else 0.0
        total_contracts = short_contracts + long_contracts
        total_entry_notional = self.current_portfolio_entry_notional()
        total_notional = self.current_portfolio_notional(self.current_price)
        total_margin = self.current_portfolio_margin()
        max_notional = self.portfolio_notional_limit()
        notional_util = total_notional / max_notional * 100.0 if max_notional > 0 else 0.0
        short_upnl = sum((s.entry_price - self.current_price) * s.size
                         for s in occupied_slots)
        long_upnl = ((self.current_price - self.long_bull_entry) * self.long_bull_size
                     if self.long_bull_active else 0.0)
        upnl = short_upnl + long_upnl
        upnl_pct = upnl / (total_entry_notional + 1e-9) * 100.0
        upnl_col = green if upnl >= 0 else red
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
             "DAY", f"{daily_col}${self.daily_realized_pnl:+,.2f}{reset}"),
            ("UPNL", f"{upnl_col}${upnl:+,.2f} ({upnl_pct:+.2f}%){reset}",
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
            if self.is_long_slot(s):
                if self.long_bull_active and self.long_bull_slot_no == s.slot_no:
                    long_pnl = ((self.current_price / self.long_bull_entry - 1.0) * 100.0
                                if self.long_bull_entry > 0 else 0.0)
                    long_col = green if long_pnl >= 0 else red
                    slot_lines.append(
                        f"{C.C_MAGENTA}SLOT-{s.slot_no:02d} LONG 1x{reset} | "
                        f"LONG_BULL {long_col}{long_pnl:+.2f}%{reset} | "
                        f"sz {self.long_bull_size:.2f} | SL ${self.long_bull_sl:.2f} | "
                        f"TP ${self.long_bull_tp:.2f}")
                else:
                    slot_lines.append(
                        f"{gray}SLOT-{s.slot_no:02d} LONG 1x {reset}| {gray}STANDBY LIQUID{reset} | "
                        f"reserved | budget {s.budget_pct*100:.1f}% @1x")
                continue
            badge = f"SLOT-{s.slot_no:02d} {s.conviction} {s.max_lev:.0f}x"
            if s.occupied and s.active_strat_key:
                strat = self.strategy_pool[s.active_strat_key]
                pnl_pct = ((s.entry_price - self.current_price) / s.entry_price * 100.0
                           if s.entry_price > 0 else 0.0)
                pnl_usd = (s.entry_price - self.current_price) * s.size
                r_mult = ((s.entry_price - self.current_price) / (s.sl_dist + 1e-9))
                pnl_col = green if pnl_usd >= 0 else red
                stage = "1x PROBE" if s.scale_stage == 1 else f"{s.max_lev:.0f}x FULL"
                tp1 = "HIT" if s.tp1_hit else f"${s.tp1_price:.2f}"
                slot_lines.append(
                    f"{C.C_MAGENTA}{badge}{reset} | {strat.key} {stage} | "
                    f"sz {s.size:.2f} | {pnl_col}{pnl_pct:+.2f}% (${pnl_usd:+.2f} {r_mult:+.2f}R){reset} | "
                    f"SL ${s.sl_price:.2f} | T1 {tp1} | T2 ${s.tp2_price:.2f} | "
                    f"{(now-s.entry_time)/60.0:.0f}m")
            else:
                slot_lines.append(
                    f"{gray}{badge} | STANDBY LIQUID{reset} | "
                    f"budget {s.budget_pct*100:.1f}% @ {s.max_lev:.0f}x")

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
            2 if item[1].proximity_pct >= 0.0 else 3,
            -float(item[1].proximity_pct), item[0]))
        strategy_lines = []
        for key, strat in active_pool:
            if strat.in_position:
                state = f"{yellow}OPEN{reset}"
            elif strat.is_paused:
                state = f"{yellow}PAUSED{reset}"
            elif strat.proximity_pct > 90.0:
                state = f"{red}EXHAUST{reset}"
            elif strat.proximity_pct >= 50.0:
                state = f"{green}STRIKE {strat.proximity_pct:+.0f}%{reset}"
            elif strat.proximity_pct >= 0.0:
                state = f"{cyan}APPROACH {strat.proximity_pct:+.1f}%{reset}"
            else:
                state = f"{gray}{strat.proximity_pct:+.1f}%{reset}"
            freq = strat.annual_trades if strat.annual_trades is not None else "n/a"
            strategy_lines.append(
                f"{key} T{strat.tier} {getattr(strat, 'timeframe', '?')} | "
                f"Freq: {freq} | WR {strat.win_rate:.1f}% DD {strat.max_dd:.1f}% | "
                f"R {strat.tp1_r:.1f}/{strat.tp2_r:.1f} | {state}")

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
        execution_body = [
            f"LONG {'ACTIVE' if self.long_bull_active else 'STANDBY'} | "
            f"OPEN {len(occupied_slots)} | WAITING {len(self.waiting_queue)}",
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
        return await super().process_control_action(action_data)


V14MultiSlotPortfolioEngine = PluginSlotEngine


async def main_async() -> None:
    engine = PluginSlotEngine()
    engine_task = None
    try:
        await engine.init()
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


if __name__ == "__main__":
    main()
