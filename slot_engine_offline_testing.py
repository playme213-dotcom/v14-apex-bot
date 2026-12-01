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
from feature_cache import build_feature_cache, load_cache, save_cache  # noqa: E402
from replay_market import SynchronizedMarket  # noqa: E402
from simulator import ReplayClock, SimulatedExchange  # noqa: E402
from live.strategy_api import Signal, StrategyMeta  # noqa: E402
from live.strategy_loader import discover_strategies  # noqa: E402

BASE_ENGINE = ROOT / "for_improvement" / "v14_multislot_engine_nextgen.py"
DEFAULT_STRATEGY_DIR = ROOT / "testing_strategies"
DEFAULT_CSV = ROOT / "SOL_USDT_1m_1year.csv"
DEFAULT_CACHE = ROOT / "sim" / "cache" / "offline_testing_features.npz"
OUT_DIR = ROOT / "sim" / "results"
LOG_DIR = ROOT / "sim" / "logs"
STATE_DIR = ROOT / "sim" / "state"

OFFLINE_DEFAULTS = {
    "MAX_TRADE_RISK_PCT": "1.75",
    "MAX_COMBINED_RISK_PCT": "5.5",
    "MAX_PORTFOLIO_NOTIONAL_PCT": "6.0",
    "MAX_SLOT_NOTIONAL_PCT": "6.0",
    "SLOT_TIME_STOP_MIN": "660",
    "TP2_R_MULT": "1.95",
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
    trailing_start = _env_float("SLOT_TRAILING_START_R", meta.trailing_start_r)
    trailing_distance = _env_float("SLOT_TRAILING_DISTANCE_R", meta.trailing_distance_r)
    if trailing_start <= 0 or trailing_distance <= 0:
        trailing_start = trailing_distance = 0.0
    profile = profile_cls(
        key=meta.key,
        name=meta.name,
        tier=meta.tier,
        weight=meta.weight,
        tp1_r=meta.tp1_r,
        tp2_r=meta.tp2_r,
        be_r=meta.be_r,
        win_rate=meta.win_rate,
        max_dd=meta.max_dd,
        domain=meta.description,
    )
    profile.sl_atr_cap = meta.sl_atr_mult
    profile.time_stop_min = _env_float("SLOT_TIME_STOP_MIN", meta.time_stop_min)
    profile.trailing_start_r = trailing_start
    profile.trailing_distance_r = trailing_distance
    return profile


class OfflineSlotEngine:
    """Small adapter that gives the base engine a testing-only plugin pool."""

    @staticmethod
    def build(base_cls, plugin_dir: Path, enabled: Optional[Iterable[str]] = None):
        plugins = discover_strategies(plugin_dir)
        if not plugins:
            raise RuntimeError(f"no strategy plugins found in {plugin_dir}")
        selected = {str(key).strip().upper() for key in (enabled or []) if str(key).strip()}
        missing = selected - set(plugins)
        if missing:
            raise RuntimeError(f"strategies not found in {plugin_dir}: {', '.join(sorted(missing))}")

        class Engine(base_cls):
            def __init__(self):
                self.plugin_strategies = plugins
                super().__init__()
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
                output = {}
                for key, plugin in self._enabled_plugins():
                    vectors = plugin.vectorize(df_1m, shared_cache=shared_cache)
                    output[key] = {
                        "trigger": np.asarray(vectors["trigger"], dtype=bool),
                        "proximity": np.asarray(vectors["proximity"], dtype=float),
                    }
                return output

        return Engine


def load_csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")
    df = pd.read_csv(path, usecols=["timestamp", "open", "high", "low", "close", "volume"])
    df = df.sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    return df


def ensure_cache(csv_path: Path, cache_path: Path, rebuild: bool, df: pd.DataFrame) -> dict:
    if cache_path.exists() and not rebuild:
        return load_cache(str(cache_path))
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[cache] building from {len(df):,} bars ...", flush=True)
    started = time.time()
    cache = build_feature_cache(df)
    save_cache(cache, str(cache_path))
    print(f"[cache] saved {cache_path} in {time.time() - started:.1f}s", flush=True)
    return cache


def _sync_engine_state(engine, exchange) -> None:
    engine.account_equity = max(1.0, exchange.equity())
    used_margin = sum(
        s.size * s.entry_price / engine.base_leverage
        for s in engine.slots.values() if s.occupied
    )
    if getattr(engine, "long_bull_active", False):
        used_margin += engine.long_bull_size * engine.long_bull_entry / engine.base_leverage
    engine.free_margin = max(0.0, engine.account_equity - used_margin)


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

    for directory in (OUT_DIR, LOG_DIR, STATE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    run_id = args.run_id or f"offline_{int(time.time())}"
    stats_file = STATE_DIR / f"offline_stats_{run_id}.json"
    events_file = OUT_DIR / f"offline_events_{run_id}.jsonl"
    summary_file = OUT_DIR / f"offline_summary_{run_id}.json"
    for path in (stats_file, events_file):
        if path.exists():
            path.unlink()

    cache = ensure_cache(csv_path, cache_path, args.build_cache, df)
    market = SynchronizedMarket(df)
    clock = ReplayClock(float(market.ts[start]), speed=args.speed)
    module = load_base_engine(clock, stats_file)
    import logging
    module.dash_logger.setLevel(logging.CRITICAL)
    Engine = OfflineSlotEngine.build(module.V14MultiSlotPortfolioEngine, strategy_dir, args.strategy)
    exchange = SimulatedExchange(df, clock, fee=args.fee, start_equity=args.equity,
                                 event_log=events_file, market=market,
                                 slippage_bps=args.slippage_bps,
                                 maker_fee=args.maker_fee)
    exchange.auto_trigger_fills = False

    engine = Engine()
    engine.exchange = exchange
    engine.stats_file = str(stats_file)
    engine.dry_run = False
    engine.account_equity = float(args.equity)
    engine.free_margin = float(args.equity)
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

    plugin_vectors = engine.vector_cache(df, shared_cache=cache)
    cache_close = cache["close"]
    cache_vwap = cache["vwap24"]
    cache_atr = cache["atr"]
    cache_adx = cache.get("adx")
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
        trigger_arr = vectors["trigger"]
        proximity_arr = vectors["proximity"]
        if len(trigger_arr) != len(df) or len(proximity_arr) != len(df):
            raise SystemExit(f"plugin {key} vectors are not aligned to the market")
        trig[key] = trigger_arr
        prox[key] = proximity_arr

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
    dispatch_counts = {k: 0 for k, p in engine.strategy_pool.items() if p.enabled}
    blocked_counts = {"macro": 0, "prox": 0, "pacing": 0, "cooldown": 0,
                      "no_slot": 0, "risk": 0, "vwap": 0, "preempted": 0}
    t0 = time.time()

    for i in range(start, stop + 1):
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
        if cache_adx is not None:
            engine.macro_adx_1h = float(cache_adx[i])
        engine.rolling_vwap_24h = float(cache_vwap[i])
        if "rsi" in cache:
            engine.rsi_1h = float(cache["rsi"][i])
        if "atr_ratio" in cache:
            engine.atr_ratio = float(cache["atr_ratio"][i])

        if args.enable_long_bull:
            engine.update_long_bull_regime(close_px)
            long_ok = (bool(cache_long_trigger[i]) and bool(long_session_ok[i]) and
                       (cache_adx is None or float(cache_adx[i]) >= args.long_min_adx) and
                       (cache_long_ok is None or bool(cache_long_ok[i])))
            engine._manage_long_bull(close_px, long_ok)

        short_regime_ok = bool(cache_macro[i]) and (
            cache_short_ok is None or bool(cache_short_ok[i])
        )
        if not short_regime_ok:
            blocked_counts["macro"] += 1
        else:
            engine.macro_pass = True
            strict = bool(funnel_strict[i])
            relaxed = bool(funnel_relaxed[i])
            for key, arr in prox.items():
                if key in engine.strategy_pool:
                    engine.strategy_pool[key].proximity_pct = float(arr[i])

            for slot in engine.slots.values():
                if slot.occupied and slot.scale_stage == 1 and slot.active_strat_key:
                    p = float(prox[slot.active_strat_key][i])
                    if strict and 50.0 <= p <= 90.0:
                        await engine.scale_in_slot(slot.slot_no, close_px, float(lookback[i]))

            if not (strict or relaxed):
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
                if not engine.short_entry_filter_ok(close_px):
                    blocked_counts["vwap"] += 1
                    continue
                p = float(prox[key][i])
                if p > 90.0 or p < 0.0:
                    continue
                if clock.time() - strat.last_exit_time < 900:
                    blocked_counts["cooldown"] += 1
                    continue
                if key not in ("OBI_ROUND_25", "OBI_ROUND_1") and not (strict or relaxed):
                    continue
                candidates.append(key)

            occupied_count = len(engine.short_slots())
            last_any_entry = max(
                [s.entry_time for s in engine.slots.values()
                 if s.occupied and not engine.is_long_slot(s)] or [0.0]
            )
            paced = (clock.time() - last_any_entry) < 10.0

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
                        if clock.time() - strat.last_exit_time < 900:
                            continue
                        if not engine.short_entry_filter_ok(close_px):
                            blocked_counts["vwap"] += 1
                            continue
                        p = float(prox[key][i])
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
                        before = len(engine.short_slots())
                        exchange.pending_entry_strategy = key
                        exchange.pending_entry_time = clock.time()
                        try:
                            await engine.allocate_and_enter(
                                target.slot_no, key, close_px, float(lookback[i]),
                                is_strict=strict)
                        finally:
                            exchange.pending_entry_strategy = None
                            exchange.pending_entry_time = None
                        if len(engine.short_slots()) > before:
                            dispatch_counts[key] += 1
                            entries_seen += 1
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
    summary = {
        "runner": "slot_engine_offline_testing.py",
        "engine": str(BASE_ENGINE),
        "strategy_dir": str(strategy_dir),
        "strategies": sorted(engine.plugin_strategies),
        "csv": str(csv_path),
        "cache": str(cache_path),
        "run_id": run_id,
        "bars_replayed": int(stop - start + 1),
        "start": str(df["datetime"].iloc[start]),
        "end": str(df["datetime"].iloc[stop]),
        "fee_per_side": args.fee,
        "slippage_bps": args.slippage_bps,
        "start_equity": args.equity,
        "end_equity": round(exchange.equity(), 2),
        "return_pct": round((exchange.equity() / args.equity - 1.0) * 100.0, 2),
        "closed_trades": closed,
        "wins": wins,
        "win_rate_pct": round((wins / closed * 100.0) if closed else 0.0, 2),
        "gross_pnl": round(gross, 4),
        "profit_factor": round(float(exits[exits["pnl"] > 0]["pnl"].sum() / losses), 3)
        if losses else None,
        "max_drawdown_pct": round(max_dd, 2),
        "entry_fills": int(entries_seen),
        "entries_by_strategy": dispatch_counts,
        "blocked_checks": blocked_counts,
        "fees_paid": round(float(exchange.fees_paid), 2),
        "event_log": str(events_file),
        "portfolio_curve": curve,
        "elapsed_secs": round(time.time() - t0, 2),
    }
    summary_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["summary_file"] = str(summary_file)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Offline slot-engine CSV replay")
    ap.add_argument("--strategy-dir", default=str(DEFAULT_STRATEGY_DIR),
                    help="folder containing test strategy plugins")
    ap.add_argument("--strategy", action="append", default=[],
                    help="only run this strategy key; repeat for multiple")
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
    ap.add_argument("--long-session-start", type=int, default=6)
    ap.add_argument("--long-session-end", type=int, default=12)
    ap.add_argument("--long-min-adx", type=float, default=25.0)
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    os.environ["ENABLE_LONG_BULL"] = "true" if args.enable_long_bull else "false"
    os.environ["BLOCK_RELAXED_ENTRIES"] = "true" if args.block_relaxed else "false"
    args.long_session_start = int(args.long_session_start)
    args.long_session_end = int(args.long_session_end)
    args.long_min_adx = float(args.long_min_adx)
    summary = asyncio.run(replay(args))
    if not args.quiet:
        print(json.dumps({k: v for k, v in summary.items() if k != "portfolio_curve"}, indent=2))


if __name__ == "__main__":
    main()
