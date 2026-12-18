#!/usr/bin/env python3
"""Offline slot-engine replay for CSV simulation testing.

This runner deliberately does not import ``slot_engine.py`` and never opens a
live exchange connection. It loads the base multi-slot execution engine,
discovers strategy plugins from a testing folder, then replays a CSV through
the same slot allocation, preemption, and exit methods used in production.

Signals are computed once over the full CSV with ``sim.feature_cache`` and the
testing plugins' ``vectorize()`` hooks, so a one-year run stays practical. The
replay still calls the engine's real ``allocate_and_enter``, ``scale_in_slot``,
and ``manage_slot_exits`` paths.

Examples:
    python3 slot_engine_offline_testing.py --strategy-dir testing_strategies
    python3 slot_engine_offline_testing.py --strategy MY_STRATEGY --max-bars 5000
    python3 slot_engine_offline_testing.py --csv SOL_USDT_1m_1year.csv --start-index 15000
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Iterable, Mapping, Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sim"))

from clock_patch import patch_module_clock  # noqa: E402
from feature_cache import (build_feature_cache, load_cache, save_cache,  # noqa: E402
                           _tf_completed_arrays)
from replay_market import SynchronizedMarket  # noqa: E402
from sim.fng_loader import load_fear_greed_map, fng_for_ts  # noqa: E402
from sim.liquidation_loader import load_liquidation_map, rolling_liquidation_totals  # noqa: E402
from simulator import ReplayClock, SimulatedExchange  # noqa: E402
from live.strategy_api import Signal, StrategyMeta  # noqa: E402
from live.strategy_loader import discover_strategies  # noqa: E402

BASE_ENGINE = ROOT / "for_improvement" / "slot_engine.py"
DEFAULT_STRATEGY_DIR = ROOT / "testing_strategies"
DEFAULT_CSV = ROOT / "SOL_USDT_1m_1year.csv"
DEFAULT_CACHE = ROOT / "sim" / "cache" / "offline_testing_features.npz"
OUT_DIR = ROOT / "sim" / "results"
TF_RESULTS_DIR = OUT_DIR / "TF_base_test"
LOG_DIR = ROOT / "sim" / "logs"
STATE_DIR = ROOT / "sim" / "state"
SWEEP_TIMEFRAMES = ("15m", "30m", "1h", "2h", "4h", "6h", "12h")

OFFLINE_DEFAULTS = {
    "MAX_TRADE_RISK_PCT": "1.75",
    "MAX_COMBINED_RISK_PCT": "5.5",
    "MAX_PORTFOLIO_NOTIONAL_PCT": "6.0",
    "MAX_SLOT_NOTIONAL_PCT": "6.0",
    # Match the live main book: 3 shared slots with equal per-slot budgets.
    # Spacing already limits the main market to about three rungs, so pinning
    # the compact layout keeps offline tests aligned with production.
    "SLOT_LAYOUT": "governor3",
}
for _name, _value in OFFLINE_DEFAULTS.items():
    os.environ.setdefault(_name, _value)


def load_base_engine(clock: ReplayClock, stats_file: Path) -> object:
    """Load execution code only; no live socket, exchange, or slot_engine import."""
    os.environ["LOG_DIR"] = str(LOG_DIR)
    os.environ["STATS_FILE"] = str(stats_file)
    os.environ["DRY_RUN"] = "false"
    spec = importlib.util.spec_from_file_location("v14_offline_base_engine", BASE_ENGINE)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load base engine: {BASE_ENGINE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    patch_module_clock(module, clock)
    return module


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return float(default)


def _plugin_profile(meta: StrategyMeta, profile_cls):
    """Copy only strategy-owned fields into the engine profile.

    The strategy supplies identity, tier/weight, its locked timeframe, its TP1/TP2
    reward multiples, and its time stop. Breakeven, trailing and stop distance
    stay engine-owned and are resolved on the slot.
    """
    return profile_cls(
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


def _occupied_short_slots(engine) -> int:
    """Count occupied short slots, never the total pool capacity."""
    return sum(1 for slot in engine.short_slots() if slot.occupied)


def _reentry_cooldown_secs() -> float:
    """Match the live engine's same-strategy re-entry cooldown."""
    return max(0.0, float(os.getenv("STRATEGY_REENTRY_COOLDOWN_SECS", "900")))


def _neutralize_exchange_stops(engine) -> None:
    """Disarm Gate-only protective-stop plumbing in a simulated replay.

    The replay keeps ``dry_run=False`` so simulated market orders fill, but the
    base engine still tries to arm conditional stops through native Gate
    endpoints. ``SimulatedExchange`` has no price-order book, so the verification
    step fails and sets the "protective stop was not verified" safety halt,
    blocking every later entry. The replay's own SL/TP exit manager owns stops;
    these three hooks must be no-ops.
    """
    async def _noop(*_args, **_kwargs):
        return None

    engine.arm_slot_exchange_stop = _noop
    engine.arm_long_exchange_stop = _noop
    engine.rearm_exchange_master_stop_loss = _noop


def _isolate_trade_data(run_id: str) -> None:
    """Write replay evidence to a per-run CSV, not the deployed shared feed.

    Markets in one live/paper instance share ``trade_data.csv``; an offline
    historical audit is a separate research run and must not grow or skew the
    feed the deployed Governor rebuilds from.
    """
    if os.getenv("V14_TRADE_DATA_PATH"):
        return
    os.environ["V14_TRADE_DATA_PATH"] = str(
        STATE_DIR / f"trade_data_{run_id}.csv")


def _isolate_governor_state(run_id: str, legacy: Path) -> None:
    """Give each replay its own Governor file, seeded from the live state.

    Offline audits must not write their simulated cells back into the
    Governor that live trading reads, and two parallel audits must not race
    on the same JSON file.
    """
    if os.getenv("V14_GOVERNOR_STATE_PATH"):
        return
    target = STATE_DIR / f"{run_id}_governor.json"
    try:
        if legacy.is_file():
            target.write_bytes(legacy.read_bytes())
    except OSError:
        pass
    os.environ["V14_GOVERNOR_STATE_PATH"] = str(target)


def normalise_plugin_vectors(key: str, vectors: Mapping, bars: Optional[int]) -> dict:
    """Validate one plugin's vectorized output before it reaches the engine."""
    if not isinstance(vectors, Mapping):
        raise ValueError(f"plugin {key} vectorize() must return a mapping")
    missing = [name for name in ("trigger", "proximity") if name not in vectors]
    if missing:
        raise ValueError(f"plugin {key} vectorize() is missing {', '.join(missing)}")
    trigger = np.asarray(vectors["trigger"])
    proximity = np.asarray(vectors["proximity"], dtype=float)
    if trigger.ndim != 1 or proximity.ndim != 1:
        raise ValueError(f"plugin {key} vectors must be one-dimensional")
    if len(trigger) != len(proximity):
        raise ValueError(
            f"plugin {key} trigger/proximity lengths differ "
            f"({len(trigger):,} vs {len(proximity):,})")
    if bars is not None and (len(trigger) != bars or len(proximity) != bars):
        raise ValueError(
            f"plugin {key} vectors are not aligned to {bars:,} market bars "
            f"(trigger={len(trigger):,}, proximity={len(proximity):,})")
    bad = np.flatnonzero(~np.isfinite(proximity))
    if len(bad):
        finite = np.flatnonzero(np.isfinite(proximity))
        warmup_end = int(finite[0]) if len(finite) else len(proximity)
        if len(finite) and np.all(bad < warmup_end):
            trigger[:warmup_end] = False
            proximity[:warmup_end] = -100.0
            bad = np.array([], dtype=np.int64)
    if len(bad):
        raise ValueError(
            f"plugin {key} proximity contains NaN/Inf at bar {int(bad[0])}")
    return {"trigger": trigger.astype(bool), "proximity": proximity}


class OfflineSlotEngine:
    """Small adapter that gives the base engine a testing-only plugin pool."""

    @staticmethod
    def build(base_cls, plugin_dir: Path, enabled: Optional[Iterable[str]] = None,
              timeframe_override: Optional[str] = None):
        plugins = discover_strategies(plugin_dir)
        if not plugins:
            raise RuntimeError(f"no strategy plugins found in {plugin_dir}")
        selected = {str(key).strip().upper() for key in (enabled or []) if str(key).strip()}
        missing = selected - set(plugins)
        if missing:
            raise RuntimeError(f"strategies not found in {plugin_dir}: {', '.join(sorted(missing))}")
        if timeframe_override:
            from dataclasses import replace
            for key, plugin in list(plugins.items()):
                plugin.META = replace(plugin.META, timeframe=timeframe_override)

        class Engine(base_cls):
            def __init__(self):
                self.plugin_strategies = plugins
                super().__init__(plugin_dir)
                profile_cls = type(next(iter(self.strategy_pool.values())))
                base_pool = dict(self.strategy_pool)
                for profile in base_pool.values():
                    profile.enabled = False
                for key, plugin in self.plugin_strategies.items():
                    base_pool[key] = _plugin_profile(plugin.META, profile_cls)
                self.strategy_pool = base_pool
                for key, profile in self.strategy_pool.items():
                    profile.enabled = key in self.plugin_strategies and (
                        not selected or key in selected
                    )
                self._selection_scope = {k for k, p in self.strategy_pool.items() if p.enabled}

            def load_statistics(self) -> None:
                self._saved_active_slots = {}

            def _enabled_plugins(self):
                for key, plugin in self.plugin_strategies.items():
                    if self.strategy_pool[key].enabled:
                        yield key, plugin

            def vector_cache(self, df_1m: pd.DataFrame,
                             shared_cache: Optional[Mapping] = None) -> dict:
                # ``shared_vectors`` consults ``_plugin_cache`` first. Reuse the
                # cache loaded by the runner instead of rebuilding one per
                # plugin, which otherwise dominates every replay's runtime.
                shared_cache = dict(shared_cache or {})
                shared_cache.setdefault("_plugin_cache", shared_cache)
                output = {}
                for key, plugin in self._enabled_plugins():
                    try:
                        vectors = plugin.vectorize(df_1m, shared_cache=shared_cache)
                        bars = len(df_1m) if df_1m is not None else None
                        output[key] = normalise_plugin_vectors(key, vectors, bars)
                    except Exception as exc:
                        raise ValueError(f"invalid vectors from plugin {key}: {exc}") from exc
                return output

        return Engine


def build_supertrend_filter(df: pd.DataFrame, timeframe: str = "4h",
                            period: int = 20, multiplier: float = 3.0,
                            direction: str = "bearish"
                            ) -> np.ndarray:
    """Return the completed Supertrend direction aligned to every 1m bar.

    Only fully closed candles are used. The direction at bar ``i`` therefore
    reflects the newest ``timeframe`` candle that had completed by the close of
    that 1m bar, with no lookahead.

    The trailing bands follow the canonical Supertrend recurrence: the final
    upper/lower band is only allowed to tighten unless price has crossed it.
    ``direction`` selects the bearish (short-filter) or bullish (long-filter)
    regime. A regime is active while price is on that side of the final line.
    """
    from sim.gold_features import completed_buckets

    frame, positions, _ = completed_buckets(df, timeframe)
    high = frame["high"].to_numpy(float)
    low = frame["low"].to_numpy(float)
    close = frame["close"].to_numpy(float)
    prev_close = np.r_[np.nan, close[:-1]]
    true_range = np.nanmax(np.vstack([
        high - low,
        np.abs(high - prev_close),
        np.abs(low - prev_close),
    ]), axis=0)
    atr = pd.Series(true_range).rolling(int(period)).mean().to_numpy(float)
    midpoint = (high + low) / 2.0
    basic_upper = midpoint + float(multiplier) * atr
    basic_lower = midpoint - float(multiplier) * atr
    upper = basic_upper.copy()
    lower = basic_lower.copy()
    # 0 means "not yet classified". It is deliberately neither bullish nor
    # bearish so warm-up bars cannot arm a long or short entry.
    trend = np.zeros(len(close), dtype=np.int8)
    for i in range(1, len(close)):
        if not np.isfinite(atr[i]):
            upper[i] = upper[i - 1]
            lower[i] = lower[i - 1]
            trend[i] = trend[i - 1]
            continue
        if not np.isfinite(upper[i - 1]) or not np.isfinite(lower[i - 1]):
            # The first ATR bar has no usable prior trailing band. Seed it from
            # that bar's raw bands instead of carrying NaN forward forever.
            upper[i] = basic_upper[i]
            lower[i] = basic_lower[i]
            trend[i] = 1 if close[i] >= midpoint[i] else -1
            continue
        upper[i] = (basic_upper[i] if basic_upper[i] < upper[i - 1]
                    or close[i - 1] > upper[i - 1] else upper[i - 1])
        lower[i] = (basic_lower[i] if basic_lower[i] > lower[i - 1]
                    or close[i - 1] < lower[i - 1] else lower[i - 1])
        if close[i] > upper[i - 1]:
            trend[i] = 1
        elif close[i] < lower[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    if direction == "bearish":
        selected = trend == -1
    elif direction == "bullish":
        selected = trend == 1
    else:
        raise ValueError(f"unknown Supertrend direction: {direction}")
    mapped = selected[np.maximum(positions, 0)]
    mapped[positions < 0] = False
    return mapped


def install_supertrend_entry_filter(engine, allowed: np.ndarray,
                                    blocked_counts: dict) -> None:
    """Gate short entries on the completed Supertrend direction."""
    original = engine.allocate_and_enter

    async def allocate_if_allowed(slot_no, strat_key, current_price, lookback_high,
                                  is_strict=False, consensus_leverage=0.0,
                                  bypass_entry_filter=False, volume_probe=False,
                                  **kwargs):
        index = int(getattr(engine, "_replay_bar_index", 0))
        if index >= len(allowed) or not bool(allowed[index]):
            blocked_counts["supertrend"] += 1
            return None
        return await original(
            slot_no, strat_key, current_price, lookback_high,
            is_strict=is_strict, consensus_leverage=consensus_leverage,
            bypass_entry_filter=bypass_entry_filter,
            volume_probe=volume_probe,
        )

    engine.allocate_and_enter = allocate_if_allowed


def install_htf_atr_stop(engine, atr_4h: np.ndarray, multiplier: float = 2.0) -> None:
    """Cap every short stop at ``multiplier`` times the completed 4H ATR."""
    engine.sl_atr_source = "4h"
    engine.sl_atr_mult_override = float(multiplier)
    engine.sl_atr_exact = True


def load_csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")
    df = pd.read_csv(path, usecols=["timestamp", "open", "high", "low", "close", "volume"])
    df = df.sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    return df


def ensure_cache(csv_path: Path, cache_path: Path, rebuild: bool, df: pd.DataFrame) -> dict:
    if cache_path.exists() and not rebuild:
        cache = load_cache(str(cache_path))
        validate_cache(cache, df, csv_path)
        return cache
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[cache] building from {len(df):,} bars ...", flush=True)
    started = time.time()
    cache = build_feature_cache(df)
    validate_cache(cache, df, csv_path)
    save_cache(cache, str(cache_path))
    print(f"[cache] saved {cache_path} in {time.time() - started:.1f}s", flush=True)
    return cache


def validate_cache(cache: Mapping, df: pd.DataFrame, csv_path: Path) -> None:
    """Fail fast when a reusable cache is stale or malformed.

    A cache built from a different CSV length otherwise replays silently with
    shifted indicators. The user must opt in to ``--build-cache`` after changing
    the market file.
    """
    expected = len(df)
    from sim.feature_cache import CACHE_SCHEMA

    schema = cache.get("cache_schema")
    if schema is None or not np.all(np.asarray(schema) == CACHE_SCHEMA):
        raise SystemExit(
            f"feature cache schema is stale; rebuild with --build-cache")
    required = ("close", "vwap24", "atr", "macro_pass", "lookback_high",
                "funnel_strict", "funnel_relaxed", "volume_profile_poc",
                "volume_profile_vah", "volume_profile_poc_prev")
    missing = [name for name in required if name not in cache]
    if missing:
        raise SystemExit(
            f"feature cache is missing {', '.join(missing)}; rebuild with --build-cache")
    def _scan(name: str, value) -> None:
        # Nested tables (e.g. ``sr`` -> {'5m': {'label': [...], 'r1': [...]}})
        # recurse until we reach arrays; a dict's own length is the number of
        # fields, not bars, so it must never be compared against ``expected``.
        if isinstance(value, dict):
            for key, sub in value.items():
                _scan(f"{name}.{key}", sub)
            return
        arr = np.asarray(value)
        if arr.ndim > 0 and arr.shape[0] != expected:
            malformed.append(f"{name} ({arr.shape[0]} bars)")

    malformed: list[str] = []
    for name, value in cache.items():
        _scan(name, value)
    if malformed:
        raise SystemExit(
            f"feature cache does not match {csv_path.name} ({expected:,} bars): "
            f"{', '.join(malformed[:5])}; rebuild with --build-cache")
    cache_ts = cache.get("ts")
    if cache_ts is not None and not np.array_equal(
            np.asarray(cache_ts, dtype=np.int64),
            df["timestamp"].to_numpy(dtype=np.int64)):
        raise SystemExit(
            f"feature cache timestamps do not match {csv_path.name}; rebuild with --build-cache")


def _sync_engine_state(engine, exchange) -> None:
    engine.account_equity = max(1.0, exchange.equity())
    used_margin = sum(
        s.size * s.entry_price / engine.base_leverage
        for s in engine.slots.values() if s.occupied
    )
    engine.free_margin = max(0.0, engine.account_equity - used_margin)


def _direction_trade_stats(exits: pd.DataFrame, direction: str,
                           start_equity: float) -> dict:
    """Return return and quality metrics for one direction's exit fills."""
    if exits.empty:
        subset = exits
    elif direction == "long":
        subset = exits[exits["strategy"] == "LONG_BULL"]
    else:
        subset = exits[exits["strategy"] != "LONG_BULL"]
    pnl = subset["pnl"] if not subset.empty else pd.Series(dtype=float)
    wins = int((pnl > 0).sum()) if not subset.empty else 0
    losses = abs(float(pnl[pnl <= 0].sum())) if not subset.empty else 0.0
    gross = float(pnl.sum()) if not subset.empty else 0.0
    return {
        "direction": direction,
        "return_pct": round(gross / max(float(start_equity), 1e-9) * 100.0, 2),
        "gross_pnl": round(gross, 4),
        "exit_fills": int(len(subset)),
        "unique_trades": int(subset["trade_id"].nunique()) if not subset.empty else 0,
        "wins": wins,
        "win_rate_pct": round(wins / len(subset) * 100.0, 2) if len(subset) else 0.0,
        "profit_factor": round(float(pnl[pnl > 0].sum() / losses), 3)
        if losses else None,
    }


async def replay(args) -> dict:
    csv_path = (ROOT / args.csv).resolve() if not Path(args.csv).is_absolute() else Path(args.csv)
    strategy_dir = (ROOT / args.strategy_dir).resolve() if not Path(args.strategy_dir).is_absolute() else Path(args.strategy_dir)
    cache_path = (ROOT / args.cache).resolve() if not Path(args.cache).is_absolute() else Path(args.cache)
    df = load_csv(csv_path)
    start = max(80, int(args.start_index))
    stop = len(df) - 1 if args.end_index is None else min(int(args.end_index), len(df) - 1)
    if args.max_bars:
        stop = min(stop, start + int(args.max_bars) - 1)
    if stop <= start:
        raise SystemExit("replay range is empty; check --start-index/--end-index/--max-bars")

    result_dir = TF_RESULTS_DIR if args.strategy_timeframe else OUT_DIR
    for directory in (result_dir, LOG_DIR, STATE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    run_id = args.run_id or f"offline_{int(time.time())}"
    _isolate_governor_state(
        run_id, ROOT / "for_improvement" / "strategy_pool" / "governor_state.json")
    _isolate_trade_data(run_id)
    stats_file = STATE_DIR / f"offline_stats_{run_id}.json"
    events_file = result_dir / f"offline_events_{run_id}.jsonl"
    summary_file = result_dir / f"offline_summary_{run_id}.json"
    for path in (stats_file, events_file):
        if path.exists():
            path.unlink()

    cache = ensure_cache(csv_path, cache_path, args.build_cache, df)
    fng_map = load_fear_greed_map(getattr(args, "fng_csv", "sim/fear_greed_history.csv"))
    liq_enabled = bool(getattr(args, "liq_enabled", False))
    liq_map = (load_liquidation_map(getattr(args, "liq_csv", "sim/liquidation_history.csv"))
               if liq_enabled else {})
    if liq_enabled and not liq_map:
        raise SystemExit("liquidation guard enabled but no hourly data loaded")
    market = SynchronizedMarket(df)
    clock = ReplayClock(float(market.ts[start]), speed=args.speed)
    # One structured decision-trace file per replay run (see the base engine's
    # trace() helper). Kept in result_dir so sweeps do not interleave.
    trace_file = result_dir / f"decision_trace_{run_id}.jsonl"
    try:
        trace_file.unlink()
    except OSError:
        pass
    os.environ["V14_TRACE_LOG"] = str(trace_file)
    module = load_base_engine(clock, stats_file)
    import logging
    module.dash_logger.setLevel(getattr(
        logging, os.getenv("V14_DASH_LOG_LEVEL", "CRITICAL").upper(),
        logging.CRITICAL))
    Engine = OfflineSlotEngine.build(module.V14MultiSlotPortfolioEngine, strategy_dir,
                                     args.strategy, args.strategy_timeframe)
    exchange = SimulatedExchange(df, clock, fee=args.fee, start_equity=args.equity,
                                 event_log=events_file, market=market,
                                 slippage_bps=args.slippage_bps,
                                 maker_fee=args.maker_fee)
    exchange.auto_trigger_fills = False

    engine = Engine()
    engine.exchange = exchange
    _neutralize_exchange_stops(engine)
    engine.stats_file = str(stats_file)
    engine.dry_run = False
    # Simulated fills are paper evidence, never live: the shared trade feed
    # must keep live buckets free of replay rows.
    engine._journal_mode = "paper"
    engine._journal_mode_cached = None
    engine._journal_path = None
    engine.account_equity = float(args.equity)
    engine.free_margin = float(args.equity)
    # PnL% basis: the capital the run started with. Matches the live engine's
    # start_equity baseline so reports are consistent.
    engine.start_equity = float(args.equity)
    engine.start_equity_set = True
    # The CSV feed replaces ``evaluate_and_route_signals``, so the base
    # engine's freshness stamp would otherwise stay at 0 and every dispatched
    # entry would be rejected as stale market data before the Governor is asked.
    engine.last_market_data_time = float(market.ts[start])
    engine.trade_setup_ready = True
    engine.sock_path = str(STATE_DIR / f"{run_id}.sock")
    engine.cmd_server = None
    engine.save_statistics = lambda: None
    engine.render_terminal_dashboard = lambda: None
    engine.reconcile_active_order_status = lambda: asyncio.sleep(0)
    engine.cached_df_1d = None
    engine.cached_df_4h = None
    engine.cached_df_1h = None
    engine.cached_df_5m_24h = None
    engine.last_htf_update_time = float("inf")
    engine.sl_atr_source = os.getenv("SL_ATR_SOURCE", "1h")
    if os.getenv("SL_ATR_MULT_OVERRIDE"):
        engine.sl_atr_mult_override = _env_float("SL_ATR_MULT_OVERRIDE", 0.0)
        engine.sl_atr_exact = True

    original_close_slot = engine.close_slot

    async def close_slot_logged(slot, reason="MANUAL"):
        old_reason = exchange.pending_exit_reason
        old_strategy = exchange.pending_exit_strategy
        old_entry_time = exchange.pending_exit_entry_time
        exchange.pending_exit_reason = reason
        exchange.pending_exit_strategy = slot.active_strat_key
        exchange.pending_exit_entry_time = slot.entry_time if slot.occupied else None
        try:
            return await original_close_slot(slot, reason=reason)
        finally:
            exchange.pending_exit_reason = old_reason
            exchange.pending_exit_strategy = old_strategy
            exchange.pending_exit_entry_time = old_entry_time

    engine.close_slot = close_slot_logged
    conviction_log = []
    _orig_conviction = engine.conviction_for_signal
    def _conviction_logged(*a, **k):
        conv = _orig_conviction(*a, **k)
        try:
            conviction_log.append((a[0], float(engine.strategy_pool[a[0]].last_conviction_score), conv))
        except Exception:
            pass
        return conv
    engine.conviction_for_signal = _conviction_logged

    cache_atr_4h = cache.get("h4_atr")

    plugin_vectors = {}
    try:
        plugin_vectors = engine.vector_cache(df, shared_cache=cache)
    except Exception as exc:
        raise SystemExit(str(exc)) from exc
    cache_close = cache["close"]
    cache_vwap = cache["vwap24"]
    cache_atr = cache["atr"]
    cache_atr_1d = cache.get("d1_atr")
    cache_low_4h = cache.get("h4_low_20")
    cache_adx = cache.get("adx")
    cache_vp_poc = cache.get("volume_profile_poc")
    cache_vp_vah = cache.get("volume_profile_vah")
    cache_vp_poc_prev = cache.get("volume_profile_poc_prev")
    cache_macro = cache["macro_pass"]
    cache_short_ok = cache.get("short_entry_ok")
    cache_bull = cache.get("bull_regime")
    cache_long_trigger = cache.get("long_trigger")
    cache_long_ok = cache.get("long_entry_ok")
    cache_state = cache.get("market_state_code")
    lookback = cache["lookback_high"]
    funnel_strict = cache["funnel_strict"]
    funnel_relaxed = cache["funnel_relaxed"]
    prox = {}
    trig = {}
    for key, vectors in plugin_vectors.items():
        trig[key] = vectors["trigger"]
        prox[key] = vectors["proximity"]

    cache_ts = cache.get("ts")
    long_session_ok = np.ones(len(cache_close), dtype=bool)
    if cache_ts is not None and args.enable_long_bull:
        utc_hour = ((cache_ts // 3600) % 24).astype(int)
        long_session_ok = ((utc_hour >= args.long_session_start) &
                           (utc_hour < args.long_session_end))

    curve = []
    peak_equity = float(args.equity)
    max_dd = 0.0
    entries_seen = 0
    consensus_entries = 0
    dispatch_counts = {k: 0 for k, p in engine.strategy_pool.items() if p.enabled}
    slot_usage = {k: {s: 0 for s in range(1, 12)} for k in engine.strategy_pool}
    long_entries = {"x1": 0, "x2": 0}
    oversold_probe_entries = 0
    long_was_active = False
    blocked_counts = {"macro": 0, "prox": 0, "pacing": 0, "cooldown": 0,
                      "no_slot": 0, "risk": 0, "vwap": 0, "preempted": 0,
                      "consensus_signal": 0, "consensus_unfiltered": 0,
                      "no_consensus_slot": 0, "long_open_blocks_short": 0,
                      "short_open_blocks_long": 0, "long_overridden_by_short": 0,
                      "invalid_proximity": 0, "supertrend": 0,
                      "long_supertrend": 0, "rsi_extreme_pause": 0}
    if getattr(args, "filter_4h_supertrend", False):
        filter_timeframe = getattr(args, "filter_supertrend_timeframe", "4h")
        trend_filter = build_supertrend_filter(
            df, filter_timeframe, getattr(args, "filter_4h_st_period", 20),
            getattr(args, "filter_4h_st_multiplier", 3.0))
        confirm_timeframe = getattr(args, "filter_supertrend_confirm_timeframe", None)
        if confirm_timeframe:
            trend_filter &= build_supertrend_filter(
                df, confirm_timeframe, getattr(args, "filter_4h_st_period", 20),
                getattr(args, "filter_4h_st_multiplier", 3.0))
        engine._supertrend_filter = trend_filter
        install_supertrend_entry_filter(engine, engine._supertrend_filter, blocked_counts)
    long_trend_filter = np.ones(len(df), dtype=bool)
    if getattr(args, "filter_long_supertrend", False):
        long_trend_filter = build_supertrend_filter(
            df, args.long_supertrend_timeframe, args.long_supertrend_period,
            args.long_supertrend_multiplier, direction="bullish")
        if args.long_supertrend_confirm_timeframe:
            long_trend_filter &= build_supertrend_filter(
                df, args.long_supertrend_confirm_timeframe,
                args.long_supertrend_period, args.long_supertrend_multiplier,
                direction="bullish")
    if getattr(args, "short_sl_4h_atr", None):
        if cache_atr_4h is None:
            raise SystemExit("4H ATR is unavailable in the feature cache")
        install_htf_atr_stop(engine, cache_atr_4h, args.short_sl_4h_atr)
    t0 = time.time()

    for i in range(start, stop + 1):
        engine._replay_bar_index = i
        exchange.set_bar(i, phase="open")
        bar = df.iloc[i]
        for px in (bar["open"], bar["high"], bar["low"]):
            engine.current_price = float(px)
            exchange.set_tick(float(px))
            if hasattr(engine, "manage_long_bull_exits"):
                engine.manage_long_bull_exits(float(px))
            await engine.manage_slot_exits(float(px))

        exchange.set_bar(i, phase="close")
        close_px = float(cache_close[i])
        engine.current_price = close_px
        exchange.set_tick(close_px)
        if cache_bull is not None:
            engine.bull_regime = bool(cache_bull[i])
        if cache_state is not None:
            engine.market_state = int(cache_state[i])
        _sync_engine_state(engine, exchange)
        engine.record_notional_peak(close_px)
        engine.macro_atr_1h = float(cache_atr[i])
        if cache_atr_4h is not None:
            engine.macro_atr_4h = float(cache_atr_4h[i])
        if cache_atr_1d is not None:
            engine.macro_atr_1d = float(cache_atr_1d[i])
        if cache_low_4h is not None:
            engine.macro_low_4h = float(cache_low_4h[i])
        if cache_adx is not None:
            engine.macro_adx_1h = float(cache_adx[i])
        if cache_vp_poc is not None:
            engine.volume_profile_poc_1h = float(cache_vp_poc[i])
        if cache_vp_vah is not None:
            engine.volume_profile_vah_1h = float(cache_vp_vah[i])
        if cache_vp_poc_prev is not None:
            engine.volume_profile_poc_prev_1h = float(cache_vp_poc_prev[i])
        engine.rolling_vwap_24h = float(cache_vwap[i])
        _vol_ratio = float(cache.get("volume_ratio", np.ones(len(df)))[i])
        engine.entry_volume_ratio = _vol_ratio
        engine.funnel_volume_ok = bool(_vol_ratio >= 0.85)
        engine.funnel_volume_ok_long = bool(_vol_ratio >= 0.85)
        if "rsi" in cache:
            engine.rsi_1h = float(cache["rsi"][i])
        if "atr_ratio" in cache:
            engine.atr_ratio = float(cache["atr_ratio"][i])

        # Liquidation flow must be current before either the long overlay or
        # the short dispatcher evaluates an entry. Updating it later in the
        # loop would let the first entry decision use the previous hour's data.
        if liq_map:
            totals = rolling_liquidation_totals(float(cache_ts[i]), liq_map)
            if totals is not None:
                liq_long, liq_short = totals
                engine.update_liquidation_flow(
                    liq_long, liq_short, ts=float(cache_ts[i]), source="xoomar")

        if args.enable_long_bull:
            long_signal_ok = (bool(cache_long_trigger[i]) and bool(long_session_ok[i]) and
                              (cache_adx is None or float(cache_adx[i]) >= args.long_min_adx) and
                              (cache_long_ok is None or bool(cache_long_ok[i])))
            long_ok = long_signal_ok and bool(long_trend_filter[i])
            if long_ok:
                liq_guard = engine.liquidation_entry_guard("long")
                if not liq_guard["ok"]:
                    engine.liq_blocked_longs += 1
                    long_ok = False
            if long_signal_ok and not long_ok:
                blocked_counts["long_supertrend"] += 1
            if engine.long_short_conflict("long"):
                if long_ok:
                    blocked_counts["short_open_blocks_long"] += 1
            else:
                engine.update_long_bull_regime(close_px)
                engine._manage_long_bull(close_px, long_ok)
            was_active = long_was_active
            long_was_active = bool(engine.long_bull_active)
            if long_was_active and not was_active:
                if float(getattr(engine, "long_bull_leverage", 0.0)) >= 1.5:
                    long_entries["x2"] += 1
                else:
                    long_entries["x1"] += 1

        short_regime_ok = bool(cache_macro[i]) and (
            cache_short_ok is None or bool(cache_short_ok[i])
        )
        # 1H RSI policy is owned by the base engine, shared verbatim with live.
        rsi_now = float(cache["rsi"][i]) if "rsi" in cache else 50.0
        short_decision = engine.short_entry_decision(close_px)
        short_entry_ok = short_decision["mode"] != "block"
        volume_probe = short_decision["mode"] == "volume_probe"
        engine.volume_probe_active = volume_probe
        rsi_mode = engine.update_rsi_short_policy(
            rsi_now,
            bool(short_entry_ok),
            bool(funnel_strict[i]),
            bool(funnel_relaxed[i]),
        )
        oversold_probe_only = rsi_mode in ("probe_down", "probe_up")
        if rsi_mode == "block":
            short_regime_ok = False
            if rsi_now <= 20.0:
                blocked_counts["rsi_extreme_pause"] += 1
        elif rsi_mode in ("probe_down", "probe_up"):
            short_regime_ok = True
        # Locked tight-filter preset (validated on 1-year SOL CSV):
        # --no-entry-filters --enable-macro-filter --enable-vwap-filter
        # --enable-funnel-filter --block-relaxed
        # Produces +200.74% return, 79.76% WR, PF 3.062, DD 13.28%.
        no_filters = bool(getattr(args, "no_entry_filters", False))
        macro_flag = getattr(args, "enable_macro_filter", None)
        vwap_flag = getattr(args, "enable_vwap_filter", None)
        funnel_flag = getattr(args, "enable_funnel_filter", None)
        if no_filters and macro_flag is None and vwap_flag is None and funnel_flag is None:
            # Only auto-enable the locked tight preset when none of the three
            # filter flags were explicitly passed on the CLI. Respect an
            # explicit True/False so the caller can bypass individual gates.
            args.enable_macro_filter = True
            args.enable_vwap_filter = True
            args.enable_funnel_filter = True
        if no_filters:
            args.block_relaxed = True
        if no_filters and not args.enable_macro_filter:
            short_regime_ok = True
        # RSI policy is applied after the no-filter preset so the locked
        # preset cannot silently bypass RSI <=20 or the 20-30 transition rule.
        if rsi_mode == "block":
            short_regime_ok = False
        elif rsi_mode in ("probe_down", "probe_up"):
            short_regime_ok = True
        enabled_short_keys = [
            key for key, profile in engine.strategy_pool.items()
            if profile.enabled and engine.is_short_strategy(key)
        ] if hasattr(engine, "is_short_strategy") else [
            key for key, profile in engine.strategy_pool.items() if profile.enabled
        ]
        raw_candidates = [
            key for key, arr in trig.items()
            if bool(arr[i]) and engine.strategy_pool[key].enabled
            and not engine.strategy_pool[key].in_position
            and 0.0 <= float(prox[key][i]) <= 90.0
        ]
        strict = bool(funnel_strict[i])
        relaxed = bool(funnel_relaxed[i])
        if getattr(args, "no_entry_filters", False):
            strict = True
            relaxed = True
            entry_filter_ok = True
            if getattr(args, "enable_macro_filter", False):
                short_regime_ok = bool(cache_macro[i]) and (
                    cache_short_ok is None or bool(cache_short_ok[i])
                )
            if getattr(args, "enable_vwap_filter", False):
                entry_filter_ok = engine.short_entry_filter_ok(close_px)
            else:
                volume_probe = False
            if getattr(args, "enable_funnel_filter", False):
                strict = bool(funnel_strict[i])
                relaxed = bool(funnel_relaxed[i])
        else:
            entry_filter_ok = engine.short_entry_filter_ok(close_px)
        consensus_keys, consensus_lev, consensus_votes, consensus_total = (
            engine.consensus_dispatch_candidates(
                raw_candidates, {key: float(arr[i]) for key, arr in prox.items()},
                enabled_short_keys,
            )
        )
        consensus_blocked = engine.consensus_requires_entry_block(
            entry_filter_ok, strict or relaxed, args.block_relaxed, strict)
        if oversold_probe_only or volume_probe:
            # A 20-30 band or ADX/profile override entry is a 1x probe only.
            # Consensus cannot upgrade it, so expose no fallback tier here.
            consensus_lev = 0.0
            consensus_keys = []
        if consensus_lev > 0 and not consensus_blocked:
            blocked_counts["consensus_unfiltered"] += 1
            consensus_keys = []
            # A consensus that the normal path did not need must not grant the
            # macro bypass either. Treat it as if no override was available.
            consensus_lev = 0.0
        elif consensus_lev > 0:
            blocked_counts["consensus_signal"] += 1
        long_blocks_short = False
        if engine.long_short_conflict("short") and (raw_candidates or consensus_keys):
            if strict or consensus_lev > 0:
                blocked_counts["long_overridden_by_short"] += 1
            else:
                long_blocks_short = True
                blocked_counts["long_open_blocks_short"] += 1
        engine.oversold_probe_only = oversold_probe_only
        engine.volume_probe_active = volume_probe
        # Update Fear & Greed state for this bar (daily forward-fill)
        fng_value, fng_cls = fng_for_ts(float(cache_ts[i]), fng_map)
        engine.update_fng(fng_value, fng_cls, float(cache_ts[i]))
        os.environ["FNG_ENABLED"] = "true" if getattr(args, "fng_enabled", False) else "false"
        os.environ["FNG_MAX_MULT"] = str(getattr(args, "fng_max_mult", 1.25))
        engine.macro_pass = bool(cache_macro[i])

        if not short_regime_ok and consensus_lev <= 0:
            blocked_counts["macro"] += 1
        else:
            prox_now = {key: float(arr[i]) for key, arr in prox.items()}
            for key, value in prox_now.items():
                if key in engine.strategy_pool:
                    engine.strategy_pool[key].proximity_pct = value

            for slot in engine.slots.values():
                if slot.occupied and slot.scale_stage == 1 and slot.active_strat_key:
                    p = float(prox[slot.active_strat_key][i])
                    if (strict and not oversold_probe_only and not volume_probe
                            and 50.0 <= p <= 90.0):
                        await engine.scale_in_slot(slot.slot_no, close_px, float(lookback[i]))

            if not (strict or relaxed) and consensus_lev <= 0:
                blocked_counts["prox"] += 1

            candidates = []
            for key, arr in trig.items():
                if not bool(arr[i]):
                    continue
                strat = engine.strategy_pool[key]
                if not strat.enabled or strat.in_position:
                    continue
                if args.block_relaxed and not strict:
                    continue
                if not entry_filter_ok:
                    blocked_counts["vwap"] += 1
                    continue
                p = prox_now[key]
                if not np.isfinite(p):
                    blocked_counts["invalid_proximity"] += 1
                    continue
                if p > 90.0 or p < 0.0:
                    continue
                if clock.time() - strat.last_exit_time < _reentry_cooldown_secs():
                    blocked_counts["cooldown"] += 1
                    continue
                if key not in ("OBI_ROUND_25", "OBI_ROUND_1") and not (strict or relaxed):
                    continue
                candidates.append(key)

            occupied_count = _occupied_short_slots(engine)
            last_any_entry = max(
                [s.entry_time for s in engine.slots.values()
                 if s.occupied and not engine.is_long_slot(s)] or [0.0]
            )
            paced = (clock.time() - last_any_entry) < 10.0

            engine.oversold_probe_only = oversold_probe_only
            engine.volume_probe_active = volume_probe
            if consensus_keys:
                if long_blocks_short:
                    consensus_keys = []
            if consensus_keys:
                consensus_keys.sort(key=lambda k: engine.strategy_pool[k].weight, reverse=True)
                for key in consensus_keys:
                    strat = engine.strategy_pool[key]
                    if clock.time() - strat.last_exit_time < _reentry_cooldown_secs():
                        continue
                    if not engine.has_free_short_slot():
                        break
                    target = engine.select_consensus_slot(consensus_lev)
                    if target is None:
                        blocked_counts["no_consensus_slot"] += 1
                        break
                    before = _occupied_short_slots(engine)
                    exchange.pending_entry_strategy = key
                    exchange.pending_entry_time = clock.time()
                    target_slot_before = target.slot_no
                    try:
                        await engine.allocate_and_enter(
                            target.slot_no, key, close_px, float(lookback[i]),
                            is_strict=strict, consensus_leverage=consensus_lev,
                            bypass_entry_filter=True, volume_probe=volume_probe,
                        )
                    finally:
                        exchange.pending_entry_strategy = None
                        exchange.pending_entry_time = None
                    if _occupied_short_slots(engine) > before:
                        dispatch_counts[key] += 1
                        entries_seen += 1
                        consensus_entries += 1
                        break
                    blocked_counts["risk"] += 1
                # Consensus entries are the only candidates when they exist.
                candidates = []

            if occupied_count >= len(engine.short_slots()):
                for key in candidates:
                    if not any(item["strat"] == key for item in engine.waiting_queue):
                        engine.waiting_queue.append(
                            {"strat": key, "time": clock.time(), "price": close_px}
                        )
                if candidates:
                    blocked_counts["no_slot"] += 1
            else:
                if engine.waiting_queue and not paced:
                    item = engine.waiting_queue.pop(0)
                    qkey = item["strat"]
                    qprox = float(prox.get(qkey, np.full(len(df), -100.0))[i])
                    if 0.0 <= qprox <= 90.0:
                        candidates = [qkey]
                    else:
                        candidates = [k for k in candidates if k != qkey]

                if candidates:
                    candidates.sort(key=lambda k: engine.strategy_pool[k].weight, reverse=True)
                    for key in candidates:
                        if paced:
                            blocked_counts["pacing"] += 1
                            break
                        strat = engine.strategy_pool[key]
                        if clock.time() - strat.last_exit_time < _reentry_cooldown_secs():
                            continue
                        if not entry_filter_ok:
                            blocked_counts["vwap"] += 1
                            continue
                        p = prox_now[key]
                        if not np.isfinite(p):
                            blocked_counts["invalid_proximity"] += 1
                            continue
                        if p > 90.0 or p < 0.0:
                            continue
                        if not engine.has_free_short_slot():
                            preempt = engine.select_preempting_slot(
                                key, close_px, strict=strict, relaxed=relaxed)
                            if preempt is not None:
                                score = engine.strategy_pool[key].last_conviction_score
                                await engine.preempt_slot(preempt)
                                preempt.conviction_score = score
                                blocked_counts["preempted"] += 1
                        target = engine.select_conviction_slot(
                            key, close_px, strict=strict, relaxed=relaxed)
                        if target is None:
                            blocked_counts["no_slot"] += 1
                            continue
                        target_slot_before = target.slot_no
                        before = _occupied_short_slots(engine)
                        exchange.pending_entry_strategy = key
                        exchange.pending_entry_time = clock.time()
                        try:
                            await engine.allocate_and_enter(
                                target.slot_no, key, close_px, float(lookback[i]),
                                is_strict=strict, volume_probe=volume_probe)
                        finally:
                            exchange.pending_entry_strategy = None
                            exchange.pending_entry_time = None
                        if _occupied_short_slots(engine) > before:
                            dispatch_counts[key] += 1
                            entries_seen += 1
                            slot_usage[key][target_slot_before] += 1
                            paced = True
                            break
                        blocked_counts["risk"] += 1

        engine.current_price = close_px
        exchange.set_tick(close_px)
        await engine.manage_slot_exits(close_px)

        equity_now = exchange.equity()
        peak_equity = max(peak_equity, equity_now)
        if peak_equity > 0:
            max_dd = max(max_dd, (peak_equity - equity_now) / peak_equity * 100.0)
        if i % 1440 == 0:
            curve.append([str(df["datetime"].iloc[i]), round(equity_now, 2)])
        if not args.quiet and (i - start) % 20000 == 0 and i > start:
            rate = (i - start + 1) / max(time.time() - t0, 1e-9)
            print(f"  replay {i}/{stop}  eq=${equity_now:,.2f}  "
                  f"open={len(exchange.positions)}  {rate:,.0f} bars/s", flush=True)

    final_px = float(df["close"].iloc[stop])
    engine.current_price = final_px
    exchange.set_tick(final_px)
    if getattr(engine, "long_bull_active", False):
        engine._close_long_bull(final_px, "REPLAY_END")
    for slot in list(engine.slots.values()):
        if slot.occupied:
            await engine.close_slot(slot, reason="REPLAY_END")
    exchange.close_all_positions(final_px, reason="REPLAY_END")

    fills = pd.DataFrame(exchange.fills)
    exits = fills[fills["kind"] == "exit"].copy() if not fills.empty else pd.DataFrame()
    closed = int(len(exits)) if not exits.empty else int(engine.total_closed_trades)
    wins = int((exits["pnl"] > 0).sum()) if not exits.empty else int(engine.total_win_trades)
    gross = float(exits["pnl"].sum()) if not exits.empty else 0.0
    losses = abs(float(exits[exits["pnl"] <= 0]["pnl"].sum())) if not exits.empty else 0.0
    # Aggregate slot usage by leverage tier across all strategies.
    tier_slots = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0}
    for key, per_slot in slot_usage.items():
        profile = engine.strategy_pool.get(key)
        for slot_no, count in per_slot.items():
            if not count:
                continue
            slot = engine.slots.get(int(slot_no))
            lev = int(round(slot.max_lev)) if slot is not None else (
                int(profile.tier) if profile is not None else 0)
            if lev in tier_slots:
                tier_slots[lev] += count
    slot_usage_by_tier = {
        "5x": tier_slots[5],
        "4x": tier_slots[4],
        "3x": tier_slots[3],
        "2x": tier_slots[2],
        "1x": tier_slots[1],
        "long_x1": long_entries["x1"],
        "long_x2": long_entries["x2"],
    }

    blocked_counts["fee_gate"] = int(getattr(engine, "fee_gate_blocks", 0))
    blocked_counts["entry_spacing"] = int(getattr(engine, "entry_spacing_blocks", 0))
    summary = {
        "runner": "slot_engine_offline_testing.py",
        "engine": str(BASE_ENGINE),
        "strategy_dir": str(strategy_dir),
        "strategies": sorted(engine.plugin_strategies),
        "enabled_strategies": sorted(
            key for key, profile in engine.strategy_pool.items() if profile.enabled
        ),
        "strategy_timeframes": {
            key: getattr(plugin.META, "timeframe", "?")
            for key, plugin in sorted(engine.plugin_strategies.items())
        },
        "long_overlay": {
            "enabled": bool(args.enable_long_bull),
            "atr_mode": getattr(module, "LONG_BULL_ATR_MODE", "legacy"),
            "method": getattr(module, "LONG_BULL_METHOD", "atr_base"),
            "sl_4h_atr": getattr(module, "LONG_BULL_SL_4H_ATR", 0.0),
            "tp1_4h_atr": getattr(module, "LONG_BULL_TP1_4H_ATR", 0.0),
            "tp_1d_atr": getattr(module, "LONG_BULL_TP_1D_ATR", 0.0),
            "tp1_trim_pct": getattr(module, "LONG_BULL_TP1_TRIM_PCT", 0.0),
            "budget_pct": getattr(module, "LONG_BULL_BUDGET_PCT", 0.0),
            "be_r": getattr(module, "LONG_BULL_BE_R", 0.0),
            "trail_start_r": getattr(module, "LONG_BULL_TRAIL_START_R", 0.0),
            "trail_distance_r": getattr(module, "LONG_BULL_TRAIL_DISTANCE_R", 0.0),
            "max_leverage": getattr(module, "LONG_BULL_MAX_LEVERAGE", 0.0),
        },
        "supertrend_filter": {
            "enabled": bool(getattr(args, "filter_4h_supertrend", False)),
            "timeframe": (getattr(args, "filter_supertrend_timeframe", "4h")
                          if getattr(args, "filter_4h_supertrend", False) else None),
            "confirm_timeframe": (getattr(args, "filter_supertrend_confirm_timeframe", None)
                                  if getattr(args, "filter_4h_supertrend", False) else None),
            "period": (getattr(args, "filter_4h_st_period", 20)
                       if getattr(args, "filter_4h_supertrend", False) else None),
            "multiplier": (getattr(args, "filter_4h_st_multiplier", 3.0)
                           if getattr(args, "filter_4h_supertrend", False) else None),
        },
        "long_supertrend_filter": {
            "enabled": bool(getattr(args, "filter_long_supertrend", False)),
            "timeframe": (args.long_supertrend_timeframe
                          if getattr(args, "filter_long_supertrend", False) else None),
            "confirm_timeframe": (args.long_supertrend_confirm_timeframe
                                  if getattr(args, "filter_long_supertrend", False) else None),
            "period": (args.long_supertrend_period
                       if getattr(args, "filter_long_supertrend", False) else None),
            "multiplier": (args.long_supertrend_multiplier
                           if getattr(args, "filter_long_supertrend", False) else None),
        },
        "entry_filters": {
            "disabled": bool(getattr(args, "no_entry_filters", False)),
            "macro_enabled": bool(getattr(args, "enable_macro_filter", False)),
            "vwap_enabled": bool(getattr(args, "enable_vwap_filter", False)),
            "funnel_enabled": bool(getattr(args, "enable_funnel_filter", False)),
        },
        "csv": str(csv_path),
        "cache": str(cache_path),
        "run_id": run_id,
        "bars_replayed": int(stop - start + 1),
        "start": str(df["datetime"].iloc[start]),
        "end": str(df["datetime"].iloc[stop]),
        "fee_per_side": args.fee,
        "slippage_bps": args.slippage_bps,
        "start_equity": args.equity,
        "sl_atr_mult_override": float(
            getattr(engine, "sl_atr_mult_override", 0.0) or 0.0),
        "sl_atr_exact": bool(getattr(engine, "sl_atr_exact", False)),
        "end_equity": round(exchange.equity(), 2),
        "return_pct": round((exchange.equity() / args.equity - 1.0) * 100.0, 2),
        "closed_trades": closed,
        "annual_trade_freq": round(
            closed * (525600.0 / max(int(stop - start + 1), 1)), 2),
        "wins": wins,
        "win_rate_pct": round((wins / closed * 100.0) if closed else 0.0, 2),
        "gross_pnl": round(gross, 4),
        "long": _direction_trade_stats(exits, "long", args.equity),
        "short": _direction_trade_stats(exits, "short", args.equity),
        "profit_factor": round(float(exits[exits["pnl"] > 0]["pnl"].sum() / losses), 3)
        if losses else None,
        "max_drawdown_pct": round(max_dd, 2),
        "entry_fills": int(entries_seen),
        "consensus_entries": int(consensus_entries),
        "entries_by_strategy": dispatch_counts,
        "slot_usage": slot_usage,
        "slot_usage_by_tier": slot_usage_by_tier,
        "conviction_stats": _conviction_stats(conviction_log),
        "blocked_checks": blocked_counts,
        "liquidation": {
            "enabled": bool(getattr(args, "liq_enabled", False)),
            "long_dominance": float(getattr(args, "liq_long_dominance", 0.80)),
            "short_dominance": float(getattr(args, "liq_short_dominance", 0.90)),
            "long_spike": float(getattr(args, "liq_long_spike", 3.0)),
            "short_spike": float(getattr(args, "liq_short_spike", 1.0)),
            "blocked_longs": int(getattr(engine, "liq_blocked_longs", 0)),
            "blocked_shorts": int(getattr(engine, "liq_blocked_shorts", 0)),
        },
        "fees_paid": round(float(exchange.fees_paid), 2),
        "event_log": str(events_file),
        "portfolio_curve": curve,
        "elapsed_secs": round(time.time() - t0, 2),
        "trace_metrics": (module.trace_metrics()
                          if hasattr(module, "trace_metrics") else {}),
        "trace_log": str(trace_file),
    }
    summary_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["summary_file"] = str(summary_file)
    return summary


def _build_tf_frames(df: pd.DataFrame) -> dict:
    """Build completed-candle 5m..1d frames once, then slice per bar."""
    from sim.gold_features import completed_buckets
    frames = {}
    ts = df["timestamp"].to_numpy(np.int64)
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    v = df["volume"].to_numpy(float)
    step = {"5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
    for tf, secs in step.items():
        bucket = ts // secs
        starts = np.searchsorted(bucket, np.unique(bucket), side="left")
        ends = np.r_[starts[1:], len(ts)]
        rows = []
        for a, b in zip(starts, ends):
            rows.append((int(ts[a]), o[a], h[a:b].max(), l[a:b].min(),
                         c[b - 1], v[a:b].sum()))
        frame = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low",
                                            "close", "volume"])
        frames[tf] = frame
    return frames


def _precompute_sr(frames: dict, closes: np.ndarray, ts: np.ndarray,
                   lo: int = 0, hi: int | None = None) -> dict:
    """Vectorised S/R ladder for every bar, cached per completed TF candle.

    ``build_sr_map`` rescans the pivot window in Python on every call, which
    costs minutes over a one-year replay. Pivots are found with rolling
    max/min (same rule as ``beta.sr_levels._pivots``), then each candle's
    ladder is resolved once and reused for every 1m bar inside that candle.
    """
    lookback = int(os.getenv("SR_PIVOT_LOOKBACK", "3"))
    window = int(os.getenv("SR_WINDOW", "180"))
    max_levels = int(os.getenv("SR_MAX_LEVELS", "3"))
    merge_pct = float(os.getenv("SR_MERGE_PCT", "0.0015"))
    band = float(os.getenv("SR_TAG_BAND_PCT", "0.0035"))
    out: dict[str, dict] = {}
    total = len(ts)
    lo = max(0, int(lo))
    hi = total - 1 if hi is None else min(int(hi), total - 1)
    span = range(lo, hi + 1)

    def _ladder(idx: int, highs, lows, is_piv_h, is_piv_l, price: float):
        lo = max(0, idx + 1 - window)
        h = highs[lo:idx + 1]
        l = lows[lo:idx + 1]
        piv_h = np.r_[h[is_piv_h[lo:idx + 1]], h.max()][::-1]
        piv_l = np.r_[l[is_piv_l[lo:idx + 1]], l.min()][::-1]
        resist: list[float] = []
        for v in piv_h:
            if v <= price:
                continue
            if any(abs(v - q) <= merge_pct * price for q in resist):
                continue
            resist.append(float(v))
        support: list[float] = []
        for v in piv_l:
            if v >= price:
                continue
            if any(abs(v - q) <= merge_pct * price for q in support):
                continue
            support.append(float(v))
        resist.sort()
        support.sort(reverse=True)
        resist = resist[:max_levels]
        support = support[:max_levels]
        best_label, best_dist = "", band
        for prefix, ladder in (("R", resist), ("S", support)):
            for rank, level in enumerate(ladder, 1):
                dist = abs(price - level) / max(price, 1e-9)
                allowed = band * (1.0 + 0.5 * (rank - 1))
                if dist <= allowed and dist <= best_dist:
                    best_label, best_dist = f"{prefix}{rank}", dist
        return best_label, tuple(resist), tuple(support)

    for tf, frame in frames.items():
        highs = frame["high"].to_numpy(float)
        lows = frame["low"].to_numpy(float)
        stamps = frame["timestamp"].to_numpy(np.int64)
        n = len(highs)
        if n < 2 * lookback + 2:
            out[tf] = {"label": [""] * len(ts), "resist": [()] * len(ts),
                       "support": [()] * len(ts)}
            continue
        k = 2 * lookback + 1
        roll_h = pd.Series(highs).rolling(k, center=True).max().to_numpy(float)
        roll_l = pd.Series(lows).rolling(k, center=True).min().to_numpy(float)
        is_piv_h = np.zeros(n, dtype=bool)
        is_piv_l = np.zeros(n, dtype=bool)
        is_piv_h[lookback:n - lookback] = (
            highs[lookback:n - lookback] >= roll_h[lookback:n - lookback] - 1e-9)
        is_piv_l[lookback:n - lookback] = (
            lows[lookback:n - lookback] <= roll_l[lookback:n - lookback] + 1e-9)

        # Exclude the still-forming TF candle. The live engine drops the last
        # row before building its S/R ladder; using side="right" here included
        # it and made replay levels differ from live levels.
        end_of = np.searchsorted(stamps, ts[lo:hi + 1], side="left") - 1
        # Full-length output so callers can index by the global bar number;
        # only the replayed range is actually resolved.
        labels: list[str] = [""] * total
        res_lists: list[tuple] = [()] * total
        sup_lists: list[tuple] = [()] * total
        candle_cache: dict[tuple[int, int], tuple] = {}
        for j, idx in enumerate(end_of):
            idx = int(idx)
            if idx < 0:
                continue
            # The ladder depends on price (levels above/below the current
            # price), so cache per candle *and* a 0.1% price bucket instead of
            # freezing the first 1m bar's ladder for the whole TF candle.
            price_now = float(closes[lo + j])
            bucket = int(round(price_now * 100.0))  # one-cent price bucket
            cache_key = (idx, bucket)
            hit = candle_cache.get(cache_key)
            if hit is None:
                hit = _ladder(idx, highs, lows, is_piv_h, is_piv_l,
                              price_now)
                candle_cache[cache_key] = hit
            label, resist, support = hit
            gi = lo + j
            labels[gi] = label
            res_lists[gi] = resist
            sup_lists[gi] = support
        out[tf] = {"label": labels, "resist": res_lists, "support": sup_lists}
    return out

_ENTRY_NAMES = {1: "BOUNCE", 2: "BREAKOUT", 3: "RETEST",
                4: "FAKEOUT", 5: "SWEEP"}


def _sr_side_level(key: str, sr_pre: dict, i: int, tf: str,
                   sides: dict | None = None,
                   etypes: dict | None = None) -> tuple[str, str, str]:
    """Resolve the S/R trade side + level for bar ``i`` from the precompute.

    The side comes from the strategy's own classify() result (stored in the
    feature cache), so a long breakout at resistance is not mislabelled short.
    The level label comes from the timeframe ladder so the Governor sees the
    same cell live and in replay.
    """
    table = sr_pre.get(tf) or {}
    labels = table.get("label") or []
    res = table.get("resist") or []
    sup = table.get("support") or []
    if not labels or i >= len(labels):
        return "short", "", ""
    label = str(labels[i] or "")
    code = int(sides.get(key, np.zeros(len(labels), dtype=np.int8))[i]) \
        if sides and key in sides else 0
    side = "long" if code > 0 else "short"
    if side == "long" and label.startswith("R"):
        label = "S" + label[1:]
    elif side == "short" and label.startswith("S"):
        label = "R" + label[1:]
    ecode = int(etypes.get(key, np.zeros(len(labels), dtype=np.int8))[i]) \
        if etypes and key in etypes else 0
    return side, label, _ENTRY_NAMES.get(ecode, "")


def _slice_frames(frames: dict, upto_ts: int, cache: dict | None = None) -> dict:
    """Return each TF frame truncated to candles completed at ``upto_ts``.

    The live engine only ever receives a bounded fetch (288 5m bars, 120 1h
    bars, and so on). Reproducing that window keeps each slice O(window)
    instead of copying the cumulative frame on every 1m bar, and the memo is
    keyed by timeframe so memory cannot grow with replay length.
    """
    windows = {"5m": 288, "15m": 300, "1h": 120, "4h": 120, "1d": 40}
    out = {}
    for tf, frame in frames.items():
        end = int(np.searchsorted(frame["timestamp"].to_numpy(np.int64),
                                  upto_ts, side="right"))
        if end <= 0:
            out[tf] = None
            continue
        start = max(0, end - int(windows.get(tf, 300)))
        if cache is not None:
            hit = cache.get(tf)
            if hit is not None and hit[0] == end:
                out[tf] = hit[1]
            else:
                sliced = frame.iloc[start:end]
                cache[tf] = (end, sliced)
                out[tf] = sliced
        else:
            out[tf] = frame.iloc[start:end]
    return out


def _record_slot_fill(slot_usage: dict, tier_slots: dict, long_entries: dict,
                      strat_key: str, slot_no: int, slot) -> None:
    """Record one confirmed entry against its actual slot and leverage class.

    Governor routing can cap leverage below the slot's configured tier. The
    base allocation stores that post-cap tier on ``slot.entry_cap`` while
    restoring ``slot.max_lev`` for later trades. Use the cap rather than the
    realized ratio (``entry_lev``), which can be below 1x after risk sizing.
    """
    slot_key = int(slot_no)
    per_slot = slot_usage.setdefault(strat_key, {})
    per_slot[slot_key] = int(per_slot.get(slot_key, 0)) + 1

    raw_lev = float(getattr(slot, "entry_cap", 0.0) or 0.0)
    if raw_lev <= 0.0:
        raw_lev = float(getattr(slot, "max_lev", 0.0) or 0.0)
    tier = int(round(raw_lev)) if raw_lev > 0.0 else 0
    direction = str(getattr(slot, "direction", "short") or "short").lower()
    if direction == "long":
        bucket = "x2" if raw_lev >= 1.5 else "x1"
        long_entries[bucket] = int(long_entries.get(bucket, 0)) + 1
    elif tier in tier_slots:
        tier_slots[tier] = int(tier_slots[tier]) + 1


async def replay_governor(args, engine_path: Optional[Path] = None) -> dict:
    """Replay the v14.10 beta Governor engine with the CSV in place of the feed.

    Both books are recorded on every run:
      * live   -- the Governor/filters/gates/votes decide, physical slots fill
      * shadow -- rule-free, up to 50 concurrent, raw strategy evidence

    The engine is *not* subclassed here: ``beta/slot_engine.py`` already owns
    the shared hedge book, the Governor gate, spread/TP-room checks and the
    shadow book. We only replace the market feed (``evaluate_and_route_signals``)
    with a replay dispatcher that calls the same entry/exit methods.
    """
    csv_path = (ROOT / args.csv).resolve() if not Path(args.csv).is_absolute() else Path(args.csv)
    strategy_dir = (ROOT / args.strategy_dir).resolve() if not Path(args.strategy_dir).is_absolute() else Path(args.strategy_dir)
    cache_path = (ROOT / args.cache).resolve() if not Path(args.cache).is_absolute() else Path(args.cache)
    df = load_csv(csv_path)
    start = max(80, int(args.start_index))
    stop = len(df) - 1 if args.end_index is None else min(int(args.end_index), len(df) - 1)
    if args.max_bars:
        stop = min(stop, start + int(args.max_bars) - 1)
    if stop <= start:
        raise SystemExit("replay range is empty; check --start-index/--end-index/--max-bars")

    for directory in (OUT_DIR, LOG_DIR, STATE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    run_id = args.run_id or f"gov_{int(time.time())}"
    _isolate_governor_state(
        run_id, ROOT / "beta" / "strategy_pool" / "governor_state.json")
    _isolate_trade_data(run_id)
    stats_file = STATE_DIR / f"offline_stats_{run_id}.json"
    events_file = OUT_DIR / f"offline_events_{run_id}.jsonl"
    summary_file = OUT_DIR / f"offline_summary_{run_id}.json"
    for path in (stats_file, events_file):
        if path.exists():
            path.unlink()
    # Per-run structured decision trace (base engine trace() helper).
    trace_file = OUT_DIR / f"decision_trace_{run_id}.jsonl"
    try:
        trace_file.unlink()
    except OSError:
        pass
    os.environ["V14_TRACE_LOG"] = str(trace_file)

    cache = ensure_cache(csv_path, cache_path, args.build_cache, df)
    market = SynchronizedMarket(df)
    clock = ReplayClock(float(market.ts[start]), speed=args.speed)

    os.environ["STATS_FILE"] = str(stats_file)
    os.environ["LOG_DIR"] = str(LOG_DIR)
    os.environ["DRY_RUN"] = "false"
    # Scope trade-data dedup to this replay: a fresh cycle must be able to
    # record its own trades (learning loop) while a single run still avoids
    # appending the same close twice.
    os.environ["V14_RUN_ID"] = run_id
    os.environ.setdefault("SLOT_LAYOUT", "governor3")
    os.environ.setdefault("SHADOW_BOOK_ENABLED", "true")
    # A one-year replay would otherwise write one telemetry sample per open
    # trade every 30s of replay time (hundreds of MB). Keep the entry/close
    # snapshots the learning loop needs and suppress the per-bar trace unless
    # the caller explicitly asked for it.
    os.environ.setdefault("TELEMETRY_SAMPLE_SECS", "86400")
    # Rebuilding the Governor from a growing multi-year CSV mid-replay is
    # O(rows^2) and stalls a one-year pass. The learn_loop rebuilds the state
    # between cycles, so keep the in-run cleaner out of the hot path.
    os.environ.setdefault("LEARNING_CLEAN_INTERVAL_SECS", "999999999")
    engine_path = Path(engine_path or (ROOT / "beta" / "slot_engine.py"))
    spec = importlib.util.spec_from_file_location(
        "v14_gov_engine", engine_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {engine_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    patch_module_clock(module, clock)
    # The base engine module (for_improvement/slot_engine.py) stamps
    # ``last_exit_time`` with real ``time.time()``. Patch it too so the
    # same-strategy re-entry cooldown compares against replay time, not
    # wall-clock (otherwise every strategy stays "on cooldown" for a year).
    base_mod = sys.modules.get("v14_slot_engine_base")
    if base_mod is not None:
        patch_module_clock(base_mod, clock)
    import logging as _logging
    _level = getattr(_logging, os.getenv("V14_DASH_LOG_LEVEL", "CRITICAL").upper(),
                     _logging.CRITICAL)
    module.ENGINE.dash_logger.setLevel(_level)
    if _level <= _logging.INFO and not any(
            isinstance(handler, _logging.StreamHandler)
            and getattr(handler, "stream", None) in (sys.stdout, sys.stderr)
            for handler in module.ENGINE.dash_logger.handlers):
        # The live dashboard logger normally writes to an ANSI/file sink. In an
        # offline replay a caller asking for INFO/DEBUG wants those reasons in
        # the terminal, so attach one stream handler.
        module.ENGINE.dash_logger.addHandler(_logging.StreamHandler())

    exchange = SimulatedExchange(df, clock, fee=args.fee, start_equity=args.equity,
                                 event_log=events_file, market=market,
                                 slippage_bps=args.slippage_bps,
                                 maker_fee=args.maker_fee)
    exchange.auto_trigger_fills = False

    engine = module.PluginSlotEngine(str(strategy_dir))
    # Honour --strategy: disable every strategy not explicitly requested.
    if args.strategy:
        wanted = {str(k).strip().upper() for k in args.strategy if str(k).strip()}
        for key in list(engine.strategy_pool.keys()):
            engine.strategy_pool[key].enabled = key in wanted
    engine.exchange = exchange
    _neutralize_exchange_stops(engine)
    engine.stats_file = str(stats_file)
    engine.dry_run = False
    # Simulated fills are paper evidence, never live: the shared trade feed
    # must keep live buckets free of replay rows.
    engine._journal_mode = "paper"
    engine._journal_mode_cached = None
    engine._journal_path = None
    engine.account_equity = float(args.equity)
    engine.free_margin = float(args.equity)
    engine.start_equity = float(args.equity)
    engine.start_equity_set = True
    engine.sock_path = str(STATE_DIR / f"{run_id}.sock")
    engine.cmd_server = None
    engine.save_statistics = lambda: None
    engine.render_terminal_dashboard = lambda: None
    engine.reconcile_active_order_status = lambda: asyncio.sleep(0)
    engine.cached_df_1d = None
    engine.cached_df_4h = None
    engine.cached_df_1h = None
    engine.cached_df_5m_24h = None
    engine.last_htf_update_time = float("inf")
    engine.sl_atr_source = os.getenv("SL_ATR_SOURCE", "1h")
    if os.getenv("SL_ATR_MULT_OVERRIDE"):
        engine.sl_atr_mult_override = _env_float("SL_ATR_MULT_OVERRIDE", 0.0)
        engine.sl_atr_exact = True

    original_close_slot = engine.close_slot

    async def close_slot_logged(slot, reason="MANUAL"):
        old = (exchange.pending_exit_reason, exchange.pending_exit_strategy,
               exchange.pending_exit_entry_time)
        exchange.pending_exit_reason = reason
        exchange.pending_exit_strategy = slot.active_strat_key
        exchange.pending_exit_entry_time = slot.entry_time if slot.occupied else None
        try:
            return await original_close_slot(slot, reason=reason)
        finally:
            (exchange.pending_exit_reason, exchange.pending_exit_strategy,
             exchange.pending_exit_entry_time) = old

    engine.close_slot = close_slot_logged


    # ``vector_cache`` skips keys already present in the shared cache, so read
    # the precomputed vectors straight from the cache instead.
    # Initialize trig/prox/sides/etypes inside this scope (plugin_vectors and
    # the per-bar trig/prox dicts are built in the outer runner() function).
    trig = {}
    prox = {}
    sides = {}
    etypes = {}
    # Merge cache vectors into trig/prox. Strategies missing from the cache
    # keep their vector_cache values from the outer scope if present.
    cached_trig = cache.get("triggers") or {}
    cached_prox = cache.get("prox") or {}
    cached_sides = cache.get("sides") or {}
    cached_etypes = cache.get("entry_types") or {}
    for _k, _v in cached_trig.items():
        trig[_k] = np.asarray(_v, dtype=bool)
    for _k, _v in cached_prox.items():
        prox[_k] = np.asarray(_v, dtype=float)
    for _k, _v in cached_sides.items():
        sides[_k] = np.asarray(_v, dtype=np.int8)
    for _k, _v in cached_etypes.items():
        etypes[_k] = np.asarray(_v, dtype=np.int8)
    # Ensure any strategy requested via --strategy has vectors computed, even
    # if plugin discovery did not include it (e.g. super().__init__() may have
    # overwritten plugin_strategies with live/strategies instead of the
    # requested testing_strategies directory).
    if args.strategy:
        for _want in args.strategy:
            _want = str(_want).strip().upper()
            if _want not in trig and _want in engine.plugin_strategies:
                _plugin = engine.plugin_strategies[_want]
                _vec = _plugin.vectorize(df, shared_cache=cache)
                trig[_want] = np.asarray(_vec["trigger"], dtype=bool)
                prox[_want] = np.asarray(_vec["proximity"], dtype=float)
                sides[_want] = np.zeros(len(cache["close"]), dtype=np.int8)
                etypes[_want] = np.zeros(len(cache["close"]), dtype=np.int8)
    cache_close = cache["close"]
    cache_vwap = cache["vwap24"]
    cache_atr = cache["atr"]
    cache_atr_4h = cache.get("h4_atr")
    cache_macro = cache["macro_pass"]
    # Production evaluate_and_route_signals gates shorts on the completed 12h
    # Supertrend (period 30, multiplier 4) via ``self.supertrend_4h``. Build
    # the same bearish mask once so the offline replay matches production.
    _prod_gates_on = os.getenv("V14_REPLAY_PRODUCTION_GATES", "1").lower() in (
        "1", "true", "yes", "on")
    prod_st_bear = None
    if _prod_gates_on and os.getenv("SUPERTREND_FILTER_ENABLED", "true").lower() in (
            "1", "true", "yes", "on"):
        prod_st_bear = build_supertrend_filter(df, "12h", 30, 4.0)
    cache_bull = cache.get("bull_regime")
    cache_state = cache.get("market_state_code")
    lookback = cache["lookback_high"]
    funnel_strict = cache["funnel_strict"]
    funnel_relaxed = cache["funnel_relaxed"]
    cache_ts = cache["ts"]
    fng_map = load_fear_greed_map(getattr(args, "fng_csv", "sim/fear_greed_history.csv"))
    liq_enabled = bool(getattr(args, "liq_enabled", False))
    liq_map = (load_liquidation_map(getattr(args, "liq_csv", "sim/liquidation_history.csv"))
               if liq_enabled else {})
    if liq_enabled and not liq_map:
        raise SystemExit("liquidation guard enabled but no hourly data loaded")

    frames = _build_tf_frames(df)
    sr_pre = _precompute_sr(frames, cache_close, cache_ts, lo=start, hi=stop)
    zeros = np.zeros(len(df))
    tf_ind = {}
    needed_tfs = {engine._strategy_timeframe(key)
                  for key, profile in engine.strategy_pool.items()
                  if profile.enabled}
    market_tf = None
    if any(_tf not in ("1m", "5m", "15m", "1h", "4h", "1d")
           for _tf in needed_tfs):
        market_tf = SynchronizedMarket(df)
    for _tf in ("1m", "5m", "15m", "1h", "4h", "1d", *sorted(needed_tfs)):
        values = {
            "atr": cache.get(f"tf_{_tf}_atr"),
            "rsi": cache.get(f"tf_{_tf}_rsi"),
            "st": cache.get(f"tf_{_tf}_st"),
            "vol": cache.get(f"tf_{_tf}_vol"),
        }
        if (market_tf is not None
                and any(value is None for value in values.values())
                and _tf != "1m"):
            # The shared cache only stores the four original decision
            # timeframes. A strategy may declare 30m/2h/6h/12h, so compute the
            # same completed-TF indicators and project them onto the 1m clock.
            projected = _tf_completed_arrays(market_tf, _tf) or {}
            values["atr"] = projected.get("atr")
            values["rsi"] = projected.get("rsi")
            values["st"] = projected.get("supertrend")
            values["vol"] = projected.get("volume")
        tf_ind[_tf] = {
            "atr": np.asarray(values["atr"] if values["atr"] is not None else zeros,
                             dtype=float),
            "rsi": np.asarray(values["rsi"] if values["rsi"] is not None else zeros,
                             dtype=float),
            "st": np.asarray(values["st"] if values["st"] is not None else zeros,
                            dtype=float),
            "vol": np.asarray(values["vol"] if values["vol"] is not None else zeros,
                             dtype=float),
        }
    curve = []
    slice_cache: dict = {}
    peak_equity = float(args.equity)
    max_dd = 0.0
    dispatch_counts = {k: 0 for k, p in engine.strategy_pool.items() if p.enabled}
    slot_usage = {k: {s: 0 for s in sorted(engine.slots)} for k in engine.strategy_pool}
    tier_slots = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0}
    long_entries = {"x1": 0, "x2": 0}
    blocked_counts = {"macro": 0, "governor": 0, "spread": 0, "tp_room": 0,
                      "cooldown": 0, "no_slot": 0, "vwap": 0, "prox": 0,
                      "in_position": 0, "live_signals": 0, "live_dispatches": 0,
                      "gate": 0, "safety_halt": 0, "supertrend": 0,
                      "funnel": 0}
    if getattr(args, "filter_4h_supertrend", False):
        filter_timeframe = getattr(args, "filter_supertrend_timeframe", "4h")
        trend_filter = build_supertrend_filter(
            df, filter_timeframe, getattr(args, "filter_4h_st_period", 20),
            getattr(args, "filter_4h_st_multiplier", 3.0))
        confirm_timeframe = getattr(args, "filter_supertrend_confirm_timeframe", None)
        if confirm_timeframe:
            trend_filter &= build_supertrend_filter(
                df, confirm_timeframe, getattr(args, "filter_4h_st_period", 20),
                getattr(args, "filter_4h_st_multiplier", 3.0))
        engine._supertrend_filter = trend_filter
        install_supertrend_entry_filter(engine, engine._supertrend_filter, blocked_counts)
    entries_seen = 0
    t0 = time.time()

    short_keys = [k for k, p in engine.strategy_pool.items() if p.enabled]
    shadow_keys = list(short_keys)

    for i in range(start, stop + 1):
        engine._replay_bar_index = i
        exchange.set_bar(i, phase="open")
        bar = df.iloc[i]
        for px in (bar["open"], bar["high"], bar["low"]):
            engine.current_price = float(px)
            exchange.set_tick(float(px))
            await engine.manage_slot_exits(float(px))

        exchange.set_bar(i, phase="close")
        close_px = float(cache_close[i])
        engine.current_price = close_px
        exchange.set_tick(close_px)
        _sync_engine_state(engine, exchange)
        if cache_bull is not None:
            engine.bull_regime = bool(cache_bull[i])
        if cache_state is not None:
            engine.market_state = int(cache_state[i])
        engine.macro_atr_1h = float(cache_atr[i])
        if cache_atr_4h is not None:
            engine.macro_atr_4h = float(cache_atr_4h[i])
        engine.rolling_vwap_24h = float(cache_vwap[i])
        _vol_ratio = float(cache.get("volume_ratio", np.ones(len(df)))[i])
        engine.entry_volume_ratio = _vol_ratio
        engine.funnel_volume_ok = bool(_vol_ratio >= 0.85)
        engine.funnel_volume_ok_long = bool(_vol_ratio >= 0.85)
        if "rsi" in cache:
            engine.rsi_1h = float(cache["rsi"][i])
        if liq_map:
            totals = rolling_liquidation_totals(float(cache_ts[i]), liq_map)
            if totals is not None:
                engine.update_liquidation_flow(totals[0], totals[1],
                                               ts=float(cache_ts[i]), source="xoomar")
        fng_value, fng_cls = fng_for_ts(float(cache_ts[i]), fng_map)
        engine.update_fng(fng_value, fng_cls, float(cache_ts[i]))
        engine.macro_pass = bool(cache_macro[i])

        sliced = _slice_frames(frames, int(cache_ts[i]), slice_cache)
        engine.cached_df_5m_24h = sliced["5m"]
        engine._live_df_15m = sliced["15m"]
        engine.cached_df_1h = sliced["1h"]
        engine.cached_df_4h = sliced["4h"]
        engine.cached_df_1d = sliced["1d"]
        # S/R ladders come from the vectorised precompute; rebuilding them
        # per bar with ``build_sr_map`` costs minutes over a one-year replay.
        slot_sr = {}
        for tf in ("5m", "15m", "1h", "4h", "1d"):
            tbl = sr_pre.get(tf) or {}
            labels = tbl.get("label")
            resists = tbl.get("resist")
            supports = tbl.get("support")
            slot_sr[tf] = {
                "sr_level": labels[i] if labels else "",
                "sr_resistances": resists[i] if resists else (),
                "sr_supports": supports[i] if supports else (),
            }
        engine._slot_sr = slot_sr
        engine._live_df_15m = sliced["15m"]

        now = clock.time()
        # The simulated clock advances to the decision timestamp; stamp the
        # freshness immediately before dispatch so the stale-data guard sees a
        # fresh feed exactly like the live websocket path.
        engine.last_market_data_time = float(now)
        strict = bool(funnel_strict[i])
        relaxed = bool(funnel_relaxed[i])
        prox_now = {k: float(a[i]) for k, a in prox.items()}

        # ---- Mirror the production evaluate_and_route_signals gates ----
        _short_regime_ok = True
        _prod_st_ok = True
        _oversold_probe = False
        if _prod_gates_on:
            engine.funnel_pass_strict = strict
            engine.funnel_pass_relaxed = relaxed
            if cache.get("h4_e20") is not None and cache.get("h4_e50") is not None:
                engine.h4_valid = bool(
                    float(cache["h4_e20"][i]) <= float(cache["h4_e50"][i]) * 1.015
                    and float(cache.get("h4_slope", zeros)[i]) <= 0.02)
            engine.macro_adx_1h = float(cache.get("adx", zeros)[i])
            _short_dec = engine.short_entry_decision(close_px)
            _short_ok = _short_dec["mode"] != "block"
            engine.volume_probe_active = (_short_dec["mode"] == "volume_probe")
            _rsi_now = float(cache["rsi"][i]) if "rsi" in cache else 50.0
            _rsi_mode = engine.update_rsi_short_policy(
                _rsi_now, _short_ok, strict, relaxed)
            _oversold_probe = _rsi_mode in ("probe_down", "probe_up")
            engine.oversold_probe_only = _oversold_probe
            # Production short_entry_decision is vote-only (logged, not a hard
            # block); macro_pass already carries the 4H/1D/1H/VWAP regime.
            _short_regime_ok = bool(cache_macro[i])
            if _rsi_mode == "block":
                _short_regime_ok = False
            elif _oversold_probe:
                _short_regime_ok = True
            _prod_st_ok = bool(prod_st_bear[i]) if prod_st_bear is not None else True

        # SHADOW: rule-free book opens from every raw signal. Side/level come
        # from the strategy's own S/R evaluation, but the trigger/proximity are
        # the precomputed vectors so a 1-year replay stays fast.
        if os.getenv("SHADOW_BOOK_ENABLED", "true").lower() in ("1", "true", "yes", "on"):
            for key in shadow_keys:
                arr = trig.get(key)
                if arr is None or not bool(arr[i]):
                    continue
                pval = prox_now.get(key, -100.0)
                if not np.isfinite(pval) or pval <= 0.0:
                    continue
                side, level, etype = _sr_side_level(
                    key, sr_pre, i, engine._strategy_timeframe(key),
                    sides, etypes)
                profile = engine.strategy_pool[key]
                try:
                    engine._try_open_shadow(key, side, level,
                                            float(profile.tp1_r),
                                            float(profile.tp2_r), close_px,
                                            entry_type=etype)
                except Exception:
                    pass

        for key in short_keys:
            arr = trig.get(key)
            if arr is None or not bool(arr[i]):
                continue
            blocked_counts["live_signals"] += 1
            profile = engine.strategy_pool[key]
            if profile.in_position:
                blocked_counts["in_position"] += 1
                continue
            p = prox_now.get(key, -100.0)
            if not np.isfinite(p):
                blocked_counts["prox"] += 1
                continue
            if now - profile.last_exit_time < _reentry_cooldown_secs():
                blocked_counts["cooldown"] += 1
                continue
            if _prod_gates_on:
                if not _short_regime_ok:
                    blocked_counts["macro"] += 1
                    continue
                if not _prod_st_ok and not _oversold_probe:
                    blocked_counts["supertrend"] += 1
                    continue
                if not (strict or relaxed):
                    blocked_counts["funnel"] += 1
                    continue
            # Side + S/R cell come from the live S/R ladder for this bar, the
            # same resolution the shadow book uses, so a bull setup is never
            # dispatched as a short.
            tf_now = engine._strategy_timeframe(key)
            side, sr, etype = _sr_side_level(key, sr_pre, i, tf_now,
                                             sides, etypes)
            profile.proximity_pct = p
            engine._strat_entry_meta[key] = {
                "tf": tf_now, "sr": sr or "", "side": side,
                "entry_type": etype,
                "atr": float(tf_ind[tf_now]["atr"][i]),
                "rsi": float(tf_ind[tf_now]["rsi"][i]),
                "supertrend": float(tf_ind[tf_now]["st"][i]),
                "volume": float(tf_ind[tf_now]["vol"][i]),
                "fng": int(fng_value or 0),
                "liquidation": str(getattr(engine, "liquidation_bias", "") or ""),
            }
            target = engine.select_conviction_slot(key, close_px, strict, relaxed)
            if target is None:
                blocked_counts["no_slot"] += 1
                continue
            blocked_counts["live_dispatches"] += 1
            if getattr(engine, "safety_halt", False):
                blocked_counts["safety_halt"] += 1
            try:
                _gate = engine.entry_direction_gate(side, close_px)
                if not _gate.get("allowed", True):
                    blocked_counts["gate"] += 1
            except Exception:
                pass
            exchange.pending_entry_strategy = key
            exchange.pending_entry_time = now
            fills_before = len(exchange.fills)
            try:
                await engine.allocate_and_enter(
                    target.slot_no, key, close_px, float(lookback[i]),
                    is_strict=strict)
            finally:
                exchange.pending_entry_strategy = None
                exchange.pending_entry_time = None
            if len(exchange.fills) > fills_before:
                dispatch_counts[key] = dispatch_counts.get(key, 0) + 1
                entries_seen += 1
                filled_slot = engine.slots.get(int(target.slot_no)) or target
                _record_slot_fill(
                    slot_usage, tier_slots, long_entries, key,
                    int(target.slot_no), filled_slot)

        engine.current_price = close_px
        exchange.set_tick(close_px)
        await engine.manage_slot_exits(close_px)

        equity_now = exchange.equity()
        peak_equity = max(peak_equity, equity_now)
        if peak_equity > 0:
            max_dd = max(max_dd, (peak_equity - equity_now) / peak_equity * 100.0)
        if i % 1440 == 0:
            curve.append([str(df["datetime"].iloc[i]), round(equity_now, 2)])
        if not args.quiet and (i - start) % 20000 == 0 and i > start:
            rate = (i - start + 1) / max(time.time() - t0, 1e-9)
            print(f"  gov replay {i}/{stop}  eq=${equity_now:,.2f}  "
                  f"open={len(exchange.positions)}  {rate:,.0f} bars/s", flush=True)

    final_px = float(df["close"].iloc[stop])
    engine.current_price = final_px
    exchange.set_tick(final_px)
    for slot in list(engine.slots.values()):
        if slot.occupied:
            await engine.close_slot(slot, reason="REPLAY_END")
    for pos in list(engine._shadow_positions.values()):
        engine._close_shadow(pos, final_px, "REPLAY_END")
    engine._shadow_positions.clear()
    exchange.close_all_positions(final_px, reason="REPLAY_END")

    fills = pd.DataFrame(exchange.fills)
    exits = fills[fills["kind"] == "exit"].copy() if not fills.empty else pd.DataFrame()
    closed = int(len(exits)) if not exits.empty else int(engine.total_closed_trades)
    wins = int((exits["pnl"] > 0).sum()) if not exits.empty else int(engine.total_win_trades)
    gross = float(exits["pnl"].sum()) if not exits.empty else 0.0
    losses = abs(float(exits[exits["pnl"] <= 0]["pnl"].sum())) if not exits.empty else 0.0

    root_csv = Path(module.__file__).resolve().parent / "trade_data.csv"
    shadow_rows = live_rows = 0
    if root_csv.exists():
        import csv as _csv
        with root_csv.open(encoding="utf-8") as fh:
            for row in _csv.DictReader(fh):
                if str(row.get("exit_ts") or "").strip() == "":
                    continue
                if str(row.get("mode")) == "shadow":
                    shadow_rows += 1
                else:
                    live_rows += 1

    blocked_counts["fee_gate"] = int(getattr(engine, "fee_gate_blocks", 0))
    blocked_counts["entry_spacing"] = int(getattr(engine, "entry_spacing_blocks", 0))
    slot_usage_by_tier = {
        "5x": tier_slots[5],
        "4x": tier_slots[4],
        "3x": tier_slots[3],
        "2x": tier_slots[2],
        "1x": tier_slots[1],
        "long_x1": long_entries["x1"],
        "long_x2": long_entries["x2"],
    }
    summary = {
        "runner": "slot_engine_offline_testing.py",
        "engine": str(engine_path),
        "mode": "governor",
        "strategy_dir": str(strategy_dir),
        "strategies": sorted(engine.plugin_strategies),
        "enabled_strategies": sorted(
            key for key, profile in engine.strategy_pool.items() if profile.enabled),
        "csv": str(csv_path),
        "run_id": run_id,
        "bars_replayed": int(stop - start + 1),
        "start": str(df["datetime"].iloc[start]),
        "end": str(df["datetime"].iloc[stop]),
        "start_equity": args.equity,
        "sl_atr_mult_override": float(
            getattr(engine, "sl_atr_mult_override", 0.0) or 0.0),
        "sl_atr_exact": bool(getattr(engine, "sl_atr_exact", False)),
        "end_equity": round(exchange.equity(), 2),
        "return_pct": round((exchange.equity() / args.equity - 1.0) * 100.0, 2),
        "closed_trades": closed,
        "annual_trade_freq": round(
            closed * (525600.0 / max(int(stop - start + 1), 1)), 2),
        "wins": wins,
        "win_rate_pct": round((wins / closed * 100.0) if closed else 0.0, 2),
        "gross_pnl": round(gross, 4),
        "profit_factor": round(float(exits[exits["pnl"] > 0]["pnl"].sum() / losses), 3)
        if losses else None,
        "max_drawdown_pct": round(max_dd, 2),
        "entry_fills": entries_seen,
        "entries_by_strategy": dispatch_counts,
        "slot_usage": slot_usage,
        "slot_usage_by_tier": slot_usage_by_tier,
        "blocked_checks": blocked_counts,
        "production_gates": bool(_prod_gates_on),
        "supertrend_filter": {
            "enabled": bool(getattr(args, "filter_4h_supertrend", False)),
            "timeframe": (getattr(args, "filter_supertrend_timeframe", "4h")
                          if getattr(args, "filter_4h_supertrend", False) else None),
            "confirm_timeframe": (getattr(args, "filter_supertrend_confirm_timeframe", None)
                                  if getattr(args, "filter_4h_supertrend", False) else None),
            "period": (getattr(args, "filter_4h_st_period", 20)
                       if getattr(args, "filter_4h_supertrend", False) else None),
            "multiplier": (getattr(args, "filter_4h_st_multiplier", 3.0)
                           if getattr(args, "filter_4h_supertrend", False) else None),
        },
        "shadow_book": {"closed": int(engine._shadow_closed),
                        "wins": int(engine._shadow_wins)},
        "trade_data_csv": str(root_csv),
        "recorded": {"live_rows": live_rows, "shadow_rows": shadow_rows},
        "fees_paid": round(float(exchange.fees_paid), 2),
        "event_log": str(events_file),
        "portfolio_curve": curve,
        "elapsed_secs": round(time.time() - t0, 2),
        "trace_metrics": (module.ENGINE.trace_metrics()
                          if hasattr(getattr(module, "ENGINE", None),
                                     "trace_metrics") else {}),
        "trace_log": str(trace_file),
    }
    summary_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["summary_file"] = str(summary_file)
    return summary


def _conviction_stats(log) -> dict:
    if not log:
        return {"n": 0}
    import numpy as np
    scores = np.array([r[1] for r in log], dtype=float)
    from collections import Counter
    classes = Counter(r[2] for r in log)
    return {
        "n": len(log),
        "score_min": round(float(scores.min()), 1),
        "score_mean": round(float(scores.mean()), 2),
        "score_p50": round(float(np.percentile(scores, 50)), 1),
        "score_p90": round(float(np.percentile(scores, 90)), 1),
        "score_max": round(float(scores.max()), 1),
        "classes": dict(classes),
    }


def format_report(summary: Mapping) -> str:
    """Canonical one-line single-strategy test report.

    Fields, in order: cumulative PnL %, win rate, max drawdown, annual trade
    frequency, then entry counts per leverage/slot class.
    """
    tiers = summary.get("slot_usage_by_tier", {}) or {}
    return (
        f"PnL%={summary.get('return_pct')}  "
        f"WR={summary.get('win_rate_pct')}%  "
        f"DD={summary.get('max_drawdown_pct')}%  "
        f"Freq/yr={summary.get('annual_trade_freq')}  "
        f"X5={tiers.get('5x', 0)} X4={tiers.get('4x', 0)} X3={tiers.get('3x', 0)} "
        f"X2={tiers.get('2x', 0)} X1={tiers.get('1x', 0)} "
        f"LongX1={tiers.get('long_x1', 0)} LongX2={tiers.get('long_x2', 0)}"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Offline slot-engine CSV replay")
    ap.add_argument("--strategy-dir", default=str(DEFAULT_STRATEGY_DIR),
                    help="folder containing test strategy plugins")
    ap.add_argument("--strategy", action="append", default=[],
                    help="only run this strategy key; repeat for multiple")
    ap.add_argument("--strategy-timeframe", choices=SWEEP_TIMEFRAMES, default=None,
                    help="override the plugin's locked timeframe for a TF sweep")
    ap.add_argument("--csv", default=str(DEFAULT_CSV))
    ap.add_argument("--cache", default=str(DEFAULT_CACHE))
    ap.add_argument("--build-cache", action="store_true",
                    help="rebuild the full-CSV signal cache before replaying")
    ap.add_argument("--fee", type=float, default=0.0005)
    ap.add_argument("--maker-fee", type=float, default=0.0002)
    ap.add_argument("--slippage-bps", type=float, default=0.0)
    ap.add_argument("--equity", type=float, default=220.0)
    ap.add_argument("--start-index", type=int, default=15000)
    ap.add_argument("--end-index", type=int, default=None)
    ap.add_argument("--max-bars", type=int, default=None)
    ap.add_argument("--speed", type=float, default=0.0)
    ap.add_argument("--enable-long-bull", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--block-relaxed", action="store_true")
    ap.add_argument("--no-entry-filters", action="store_true",
                    help="locked tight-filter preset: macro + VWAP/ADX + funnel + block-relaxed "
                         "(bypass by passing individual --enable-* flags)")
    ap.add_argument("--enable-macro-filter", action="store_true",
                    default=None,
                    help="with --no-entry-filters: re-enable only the macro regime gate")
    ap.add_argument("--enable-vwap-filter", action="store_true",
                    default=None,
                    help="with --no-entry-filters: re-enable only the VWAP/ADX entry gate")
    ap.add_argument("--enable-funnel-filter", action="store_true",
                    default=None,
                    help="with --no-entry-filters: re-enable only the funnel proximity gate")
    ap.add_argument("--filter-4h-supertrend", action="store_true",
                    help="require the completed Supertrend to be bearish")
    ap.add_argument("--filter-supertrend-timeframe", choices=SWEEP_TIMEFRAMES,
                    default="4h", help="timeframe used by --filter-4h-supertrend")
    ap.add_argument("--filter-supertrend-confirm-timeframe", choices=SWEEP_TIMEFRAMES,
                    default=None,
                    help="require both this timeframe and the primary to be bearish")
    ap.add_argument("--filter-long-supertrend", action="store_true",
                    help="require completed Supertrend bullishness before long entries")
    ap.add_argument("--long-supertrend-timeframe", choices=SWEEP_TIMEFRAMES,
                    default="12h")
    ap.add_argument("--long-supertrend-confirm-timeframe", choices=SWEEP_TIMEFRAMES,
                    default="4h")
    ap.add_argument("--long-supertrend-period", type=int, default=30)
    ap.add_argument("--long-supertrend-multiplier", type=float, default=4.0)
    ap.add_argument("--filter-4h-st-period", type=int, default=20)
    ap.add_argument("--filter-4h-st-multiplier", type=float, default=3.0)
    ap.add_argument("--short-sl-4h-atr", type=float, default=None,
                    help="use this many completed 4H ATRs as the short stop")
    ap.add_argument("--consensus-override", action="store_true",
                    help="allow filtered entries when >=50%% (1x) or >=75%% (2x) of enabled signals agree")
    ap.add_argument("--consensus-min-votes", type=int, default=2)
    ap.add_argument("--consensus-1x-pct", type=float, default=50.0)
    ap.add_argument("--consensus-2x-pct", type=float, default=75.0)
    ap.add_argument("--long-session-start", type=int, default=6)
    ap.add_argument("--long-session-end", type=int, default=12)
    ap.add_argument("--long-min-adx", type=float, default=20.0)
    ap.add_argument("--long-budget-pct", type=float, default=1.0)
    ap.add_argument("--long-max-leverage", type=float, default=2.0)
    ap.add_argument("--long-atr-mode", default="atr_base", choices=("legacy", "atr_base"))
    ap.add_argument("--long-method", default="atr_base",
                    choices=("atr_base", "structure", "chandelier"))
    ap.add_argument("--long-sl-4h-atr", type=float, default=1.5)
    ap.add_argument("--long-tp1-4h-atr", type=float, default=2.2)
    ap.add_argument("--long-tp-1d-atr", type=float, default=1.0)
    ap.add_argument("--long-tp1-trim-pct", type=float, default=0.33)
    ap.add_argument("--long-swing-buffer-4h-atr", type=float, default=0.25)
    ap.add_argument("--long-chandelier-1h-atr", type=float, default=3.0)
    ap.add_argument("--long-be-r", type=float, default=1.0)
    ap.add_argument("--long-trail-start-r", type=float, default=1.5)
    ap.add_argument("--long-trail-distance-r", type=float, default=0.75)
    ap.add_argument("--long-regime-confirm-bars", type=int, default=30)
    ap.add_argument("--long-min-hold-min", type=float, default=120.0)
    ap.add_argument("--fng-csv", type=str, default="sim/fear_greed_history.csv",
                    help="path to Fear & Greed history CSV")
    ap.add_argument("--fng-max-mult", type=float, default=1.25,
                    help="max FNG size/conviction multiplier")
    ap.add_argument("--fng-enabled", action="store_true",
                    help="enable Fear & Greed conviction/size throttle")
    ap.add_argument("--liq-csv", type=str, default="sim/liquidation_history.csv",
                    help="hourly liquidation history CSV")
    ap.add_argument("--liq-enabled", action="store_true",
                    help="enable liquidation-flow entry guard")
    ap.add_argument("--liq-long-dominance", type=float, default=0.80)
    ap.add_argument("--liq-short-dominance", type=float, default=0.80)
    ap.add_argument("--liq-long-spike", type=float, default=3.0)
    ap.add_argument("--liq-short-spike", type=float, default=3.0)
    ap.add_argument("--liq-block-longs", action="store_true",
                    help="also block longs on a long-liquidation cascade")
    ap.add_argument("--liq-block-shorts", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="block shorts when short liquidations dominate")
    ap.add_argument("--long-time-stop-min", type=float, default=720.0)
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--engine", choices=("base", "governor", "live"), default="governor",
                    help="governor = v14.10 beta engine (live + shadow recording)")
    args = ap.parse_args()
    if args.strategy_timeframe:
        os.environ["STRATEGY_TIMEFRAME_OVERRIDE"] = args.strategy_timeframe
    os.environ["ENABLE_LONG_BULL"] = "true" if args.enable_long_bull else "false"
    os.environ["BLOCK_RELAXED_ENTRIES"] = "true" if args.block_relaxed else "false"
    os.environ["SL_ATR_SOURCE"] = "4h" if args.short_sl_4h_atr else "1h"
    os.environ.pop("SL_ATR_MULT_OVERRIDE", None)
    if args.short_sl_4h_atr:
        os.environ["SL_ATR_MULT_OVERRIDE"] = str(args.short_sl_4h_atr)
    os.environ["BROKER_CONSENSUS_ENABLED"] = "true" if args.consensus_override else "false"
    os.environ["LIQ_ENABLED"] = "true" if getattr(args, "liq_enabled", False) else "false"
    os.environ["LIQ_LONG_DOMINANCE"] = str(getattr(args, "liq_long_dominance", 0.80))
    os.environ["LIQ_SHORT_DOMINANCE"] = str(getattr(args, "liq_short_dominance", 0.90))
    os.environ["LIQ_LONG_SPIKE"] = str(getattr(args, "liq_long_spike", 3.0))
    os.environ["LIQ_SHORT_SPIKE"] = str(getattr(args, "liq_short_spike", 1.0))
    os.environ["LIQ_BLOCK_LONGS_ON_CASCADE"] = "true" if getattr(args, "liq_block_longs", False) else "false"
    os.environ["LIQ_BLOCK_SHORTS_ON_SQUEEZE"] = "true" if getattr(args, "liq_block_shorts", True) else "false"
    os.environ["BROKER_CONSENSUS_MIN_VOTES"] = str(args.consensus_min_votes)
    os.environ["BROKER_CONSENSUS_1X_PCT"] = str(args.consensus_1x_pct)
    os.environ["BROKER_CONSENSUS_2X_PCT"] = str(args.consensus_2x_pct)
    os.environ["LONG_BULL_ATR_MODE"] = args.long_atr_mode
    os.environ["LONG_BULL_METHOD"] = args.long_method
    os.environ["LONG_BULL_BUDGET_PCT"] = str(args.long_budget_pct)
    os.environ["LONG_BULL_MAX_LEVERAGE"] = str(args.long_max_leverage)
    os.environ["LONG_BULL_SL_4H_ATR"] = str(args.long_sl_4h_atr)
    os.environ["LONG_BULL_TP1_4H_ATR"] = str(args.long_tp1_4h_atr)
    os.environ["LONG_BULL_TP_1D_ATR"] = str(args.long_tp_1d_atr)
    os.environ["LONG_BULL_TP1_TRIM_PCT"] = str(args.long_tp1_trim_pct)
    os.environ["LONG_BULL_SWING_BUFFER_4H_ATR"] = str(args.long_swing_buffer_4h_atr)
    os.environ["LONG_BULL_CHANDELIER_1H_ATR"] = str(args.long_chandelier_1h_atr)
    os.environ["LONG_BULL_BE_R"] = str(args.long_be_r)
    os.environ["LONG_BULL_TRAIL_START_R"] = str(args.long_trail_start_r)
    os.environ["LONG_BULL_TRAIL_DISTANCE_R"] = str(args.long_trail_distance_r)
    os.environ["LONG_BULL_REGIME_CONFIRM_BARS"] = str(args.long_regime_confirm_bars)
    os.environ["LONG_BULL_MIN_HOLD_MIN"] = str(args.long_min_hold_min)
    os.environ["LONG_BULL_TIME_STOP_MIN"] = str(args.long_time_stop_min)
    args.long_session_start = int(args.long_session_start)
    args.long_session_end = int(args.long_session_end)
    args.long_min_adx = float(args.long_min_adx)
    if args.engine == "base":
        summary = asyncio.run(replay(args))
    elif args.engine == "live":
        summary = asyncio.run(
            replay_governor(args, ROOT / "live" / "slot_engine.py"))
    else:
        summary = asyncio.run(replay_governor(args))
    if not args.quiet:
        print(json.dumps({k: v for k, v in summary.items() if k != "portfolio_curve"}, indent=2))
    print(format_report(summary), flush=True)


if __name__ == "__main__":
    main()
