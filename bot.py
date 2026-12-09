#!/usr/bin/env python3
"""Run the V14 bot on the reusable one-year market simulator.

The simulator (``simulator.py``) owns all market data and the CCXT/Gate-style
exchange surface. This runner only loads the unmodified engine, feeds cached
signals through its real allocation/exits, and reports performance.

Examples:
  python3 bot.py --build-cache
  python3 bot.py --start-index 80 --run-id short_1y --quiet
  python3 bot.py --fee 0 --run-id short_1y_fee0 --quiet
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
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sim"))
from clock_patch import patch_module_clock  # noqa: E402
from feature_cache import build_feature_cache, load_cache, save_cache  # noqa: E402
from simulator import ReplayClock, SimulatedExchange, load_market  # noqa: E402


def load_engine(path: Path, log_dir: Path, stats_file: Path):
    os.environ["LOG_DIR"] = str(log_dir)
    os.environ["STATS_FILE"] = str(stats_file)
    os.environ["DRY_RUN"] = "false"
    if path.resolve() in {
        (ROOT / "live" / "slot_engine.py").resolve(),
        (ROOT / "slot_engine.py").resolve(),
    }:
        import live.slot_engine as slot_engine
        return slot_engine
    spec = importlib.util.spec_from_file_location("v14_fast_replay_engine", str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["v14_fast_replay_engine"] = mod
    spec.loader.exec_module(mod)
    return mod


STRATEGY_KEYS = [
    "CVD_ACCEL_SNIPER", "TAKER_DELTA_BURST", "MFI_STOCH", "FT_SNIPER",
    "CMO_SNIPER", "FT_STOCH", "HILBERT_CREST", "OBI_ROUND_25",
    "HYBRID_CMO_RIBBON", "HYBRID_WAV_RIBBON", "ELDER_RAY", "GLOBAL_CVD",
    "CARTER_SQZ", "MOM_PPO", "OBI_ROUND_1", "FRACTAL_WAV", "CYCLE_DPO",
    "CMO_VOLBAND", "WAVELET_OSC", "TREND_KST", "APEX_CONF", "PROP_VWAS",
]
CANDIDATE_DISABLED_STRATS = ",".join(
    k for k in STRATEGY_KEYS if k not in (
        "CVD_ACCEL_SNIPER", "TAKER_DELTA_BURST", "CARTER_SQZ", "PROP_VWAS",
    )
)
RUNTIME_CACHE_KEYS = [
    "close", "vwap24", "atr", "adx", "ts", "macro_pass", "lookback_high",
    "funnel_relaxed", "funnel_strict", "bull_regime", "long_trigger",
    "short_entry_ok", "long_entry_ok", "market_state_code",
    "bull_votes", "bear_votes", "rsi", "atr_ratio", "volume_ratio",
    "volume_profile_poc", "volume_profile_vah",
    "volume_profile_poc_prev", "cache_schema",
    *[f"prox__{k}" for k in STRATEGY_KEYS],
    *[f"trig__{k}" for k in STRATEGY_KEYS],
]


def ensure_cache(csv: Path, cache_path: Path, rebuild: bool, keys=None) -> dict:
    if cache_path.exists() and not rebuild:
        return load_cache(str(cache_path), keys=keys)
    df = pd.read_csv(csv, usecols=["timestamp", "open", "high", "low", "close", "volume"])
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    df = df.sort_values("datetime").drop_duplicates("datetime").reset_index(drop=True)
    print(f"[cache] building from {len(df):,} bars ...")
    t0 = time.time()
    cache = build_feature_cache(df)
    save_cache(cache, str(cache_path))
    print(f"[cache] saved {cache_path} in {time.time()-t0:.1f}s")
    return cache


def validate_cache(cache: dict, cache_path: Path, needs_long: bool) -> None:
    from sim.feature_cache import CACHE_SCHEMA

    schema = cache.get("cache_schema")
    if schema is None or not np.all(np.asarray(schema) == CACHE_SCHEMA):
        raise SystemExit(
            f"cache {cache_path} has a stale schema; rebuild it with --build-cache"
        )
    required = ["macro_pass", "funnel_relaxed", "funnel_strict",
                "volume_profile_poc", "volume_profile_vah",
                "volume_profile_poc_prev"]
    if needs_long:
        required += ["bull_regime", "long_trigger"]
    missing = [key for key in required if key not in cache]
    if missing:
        raise SystemExit(
            f"cache {cache_path} is missing {', '.join(missing)}; "
            "rebuild it with --build-cache"
        )


async def run(args) -> dict:
    csv = (ROOT / args.csv).resolve()
    engine_path = (ROOT / args.engine).resolve()
    cache_path = (ROOT / args.cache).resolve()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the validated bear-macro band reproducible when a cache is rebuilt.
    os.environ["MACRO_EMA_MAX"] = str(args.macro_ema_max)
    cache = ensure_cache(csv, cache_path, args.build_cache, keys=RUNTIME_CACHE_KEYS)
    validate_cache(cache, cache_path, args.enable_long_bull)

    market = load_market(str(csv))
    df = market.df.copy()
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    n = len(df)
    start = max(int(args.start_index), 80)
    stop = n - 1 if args.end_index is None else min(int(args.end_index), n - 1)
    if args.max_bars:
        stop = min(stop, start + int(args.max_bars) - 1)

    out_dir = ROOT / "sim" / "results"
    log_dir = ROOT / "sim" / "logs"
    state_dir = ROOT / "sim" / "state"
    for p in (out_dir, log_dir, state_dir):
        p.mkdir(parents=True, exist_ok=True)
    run_id = args.run_id or str(os.getpid())
    stats_file = state_dir / f"bot_statistics_fast_{run_id}.json"
    events_file = out_dir / f"fast_replay_events_{run_id}.jsonl"
    for f in (stats_file, events_file):
        if f.exists():
            f.unlink()

    clock = ReplayClock(float(market.ts[start]), speed=args.speed)
    module = load_engine(engine_path, log_dir, stats_file)
    runtime = getattr(module, "ENGINE", module)
    patch_module_clock(module, clock)
    if runtime is not module:
        patch_module_clock(runtime, clock)
    # The fast path evaluates vectorized signals; suppress the per-bar terminal
    # dashboard and entry notices so the year-long run stays I/O light.
    import logging
    runtime.dash_logger.setLevel(logging.CRITICAL)

    # Force this run to use its own persistent state, regardless of any value
    # cached while constructing the module.
    engine = module.V14MultiSlotPortfolioEngine()
    engine.stats_file = str(stats_file)
    engine.daily_pnl_date = runtime.time.strftime("%Y-%m-%d", runtime.time.gmtime())
    engine.daily_realized_pnl = 0.0
    engine.total_realized_pnl = 0.0
    engine.total_closed_trades = 0
    engine.total_win_trades = 0

    exch = SimulatedExchange(df, clock, fee=args.fee, start_equity=args.equity,
                             event_log=events_file, market=market,
                             slippage_bps=args.slippage_bps,
                             maker_fee=args.maker_fee)
    # The engine's own manage_slot_exits loop handles SL/TP in this replay.
    # Letting exchange conditional orders fill too would double-close.
    exch.auto_trigger_fills = False
    engine.exchange = exch
    engine.dry_run = False
    engine.account_equity = float(args.equity)
    engine.free_margin = float(args.equity)
    engine.sock_path = str(state_dir / f"fast_{run_id}.sock")
    engine.cmd_server = None
    engine.save_statistics = lambda: None
    engine.render_terminal_dashboard = lambda: None
    engine.reconcile_active_order_status = lambda: asyncio.sleep(0)
    original_close_slot = engine.close_slot

    async def close_slot_logged(slot, reason="MANUAL"):
        old_reason = exch.pending_exit_reason
        old_strategy = exch.pending_exit_strategy
        old_entry = exch.pending_exit_entry_time
        exch.pending_exit_reason = reason
        exch.pending_exit_strategy = slot.active_strat_key
        exch.pending_exit_entry_time = slot.entry_time if slot.occupied else None
        exch.pending_exit_entry_ts = getattr(slot, "entry_time", None)
        try:
            return await original_close_slot(slot, reason=reason)
        finally:
            exch.pending_exit_reason = old_reason
            exch.pending_exit_strategy = old_strategy
            exch.pending_exit_entry_time = old_entry

    engine.close_slot = close_slot_logged

    # Replay start is flat and has no live exchange state to reconcile.
    engine.cached_df_1d = engine.cached_df_4h = engine.cached_df_1h = engine.cached_df_5m_24h = None
    engine.last_htf_update_time = float("inf")

    cache_close = cache["close"]
    cache_vwap = cache["vwap24"]
    cache_atr = cache["atr"]
    cache_macro = cache["macro_pass"]
    cache_bull = cache.get("bull_regime")
    cache_long_trigger = cache.get("long_trigger")
    cache_adx = cache.get("adx")
    cache_short_ok = cache.get("short_entry_ok")
    cache_long_ok = cache.get("long_entry_ok")
    cache_state = cache.get("market_state_code")
    cache_vp_poc = cache.get("volume_profile_poc")
    cache_vp_vah = cache.get("volume_profile_vah")
    cache_vp_poc_prev = cache.get("volume_profile_poc_prev")
    cache_ts = cache.get("ts")
    long_session_ok = np.ones(len(cache_close), dtype=bool)
    if cache_ts is not None:
        utc_hour = ((cache_ts // 3600) % 24).astype(int)
        long_session_ok = ((utc_hour >= args.long_session_start) &
                           (utc_hour < args.long_session_end))
    lookback = cache["lookback_high"]
    prox = dict(cache["prox"])
    trig = dict(cache["triggers"])
    if getattr(engine, "plugin_strategies", None):
        plugin_vectors = engine.vector_cache(df, shared_cache=cache)
        for strategy_key, vectors in plugin_vectors.items():
            trigger_arr = np.asarray(vectors["trigger"], dtype=bool)
            proximity_arr = np.asarray(vectors["proximity"], dtype=float)
            if len(trigger_arr) != len(cache_close) or len(proximity_arr) != len(cache_close):
                raise SystemExit(f"plugin {strategy_key} vectors are not aligned to the market")
            trig[strategy_key] = trigger_arr
            prox[strategy_key] = proximity_arr
    funnel_relaxed = cache["funnel_relaxed"]
    funnel_strict = cache["funnel_strict"]

    curve = []
    peak_equity = float(args.equity)
    max_dd_live = 0.0
    dispatch_counts = {k: 0 for k in engine.strategy_pool if engine.strategy_pool[k].enabled}
    blocked_counts = {"macro": 0, "prox": 0, "pacing": 0, "cooldown": 0, "no_slot": 0,
                      "risk": 0, "vwap": 0, "other": 0}
    conviction_counts = {"RISKY": 0, "BALANCED": 0, "NORMAL": 0, "HIGH": 0}
    last_entry_time = -1e18
    last_strict = False

    t_start = time.time()
    for i in range(start, stop + 1):
        # 1) Simulate the 1m bar's price path for positions opened earlier.
        # New entries fill at this bar's close, so exits are managed before the
        # decision step and can never retroactively use this bar's high/low.
        exch.set_bar(i, phase="open")
        bar = df.iloc[i]
        for px in (bar["open"], bar["high"], bar["low"]):
            engine.current_price = float(px)
            exch.set_tick(float(px))
            if hasattr(engine, "manage_long_bull_exits"):
                engine.manage_long_bull_exits(float(px))
            await engine.manage_slot_exits(float(px))

        # 2) The bar is now closed. This is the shared decision boundary where
        # higher-timeframe candles update; entries fill at this bar's close.
        exch.set_bar(i, phase="close")
        close_px = float(cache_close[i])
        engine.current_price = close_px
        exch.set_tick(close_px)
        if cache_bull is not None:
            engine.bull_regime = bool(cache_bull[i])
        if cache_state is not None:
            engine.market_state = int(cache_state[i])
        if cache_vp_poc is not None:
            engine.volume_profile_poc_1h = float(cache_vp_poc[i])
        if cache_vp_vah is not None:
            engine.volume_profile_vah_1h = float(cache_vp_vah[i])
        if cache_vp_poc_prev is not None:
            engine.volume_profile_poc_prev_1h = float(cache_vp_poc_prev[i])
        # Project the cached, causal per-timeframe S/R label onto the engine so
        # the Governor learns real (side, TF, level) cells in replay too.
        sr_cache = cache.get("sr") or {}
        if sr_cache:
            slot_sr = {}
            for tf, table in sr_cache.items():
                label = table.get("label")
                if label is None:
                    continue
                slot_sr[tf] = {
                    "sr_level": str(label[i]),
                    "sr_resistances": (float(table["r1"][i]),) if "r1" in table else (),
                    "sr_supports": (float(table["s1"][i]),) if "s1" in table else (),
                }
            engine._slot_sr = slot_sr
        engine.account_equity = max(1.0, exch.equity())
        used_margin = sum(
            s.size * s.entry_price / engine.base_leverage
            for s in engine.slots.values() if s.occupied
        )
        if engine.long_bull_active:
            used_margin += (engine.long_bull_size * engine.long_bull_entry /
                            engine.base_leverage)
        engine.free_margin = max(0.0, engine.account_equity - used_margin)
        engine.record_notional_peak(close_px)
        engine.macro_atr_1h = float(cache_atr[i])
        if cache_adx is not None:
            engine.macro_adx_1h = float(cache_adx[i])
        engine.rolling_vwap_24h = float(cache_vwap[i])
        if "rsi" in cache:
            engine.rsi_1h = float(cache["rsi"][i])
        if "atr_ratio" in cache:
            engine.atr_ratio = float(cache["atr_ratio"][i])

        # The long overlay is a bull-regime strategy, not a short-macro
        # exception. Manage it before the short gate so it can trade when the
        # bearish macro filter is closed (which is true for every bull bar).
        if args.enable_long_bull:
            engine.update_long_bull_regime(close_px)
            long_ok = (bool(cache_long_trigger[i]) and bool(long_session_ok[i]) and
                       (cache_adx is None or float(cache_adx[i]) >= args.long_min_adx) and
                       (cache_long_ok is None or bool(cache_long_ok[i])))
            engine._manage_long_bull(close_px, long_ok)

        short_regime_ok = bool(cache_macro[i]) and (cache_short_ok is None or bool(cache_short_ok[i]))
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
        elif oversold_probe_only:
            short_regime_ok = True
        vote_only_entries = bool(getattr(engine, "VOTE_ONLY_ENTRIES", False))
        if vote_only_entries and rsi_mode != "block":
            # v14.10 beta: the directional vote/gate is the only hard direction
            # rule; the harness macro flag must not zero out every entry.
            short_regime_ok = True
        if not short_regime_ok:
            blocked_counts["macro"] += 1
        else:
            engine.macro_pass = True
            strict = bool(funnel_strict[i])
            relaxed = bool(funnel_relaxed[i])
            last_strict = strict

            # Update proximity before the scale-in loop; live evaluates signals
            # first and then checks probes for strict 4/4 scale-in.
            for key, arr in prox.items():
                if key in engine.strategy_pool:
                    engine.strategy_pool[key].proximity_pct = float(arr[i])

            for s in engine.slots.values():
                if s.occupied and s.scale_stage == 1 and s.active_strat_key:
                    p = float(prox[s.active_strat_key][i])
                    if (strict and not oversold_probe_only and not volume_probe
                            and 50.0 <= p <= 90.0):
                        await engine.scale_in_slot(s.slot_no, close_px, float(lookback[i]))

            if not (strict or relaxed):
                blocked_counts["prox"] += 1

            candidates = []
            for key, arr in trig.items():
                if key not in engine.strategy_pool or not bool(arr[i]):
                    continue
                strat = engine.strategy_pool[key]
                if not strat.enabled:
                    continue
                if strat.in_position:
                    continue
                if not short_entry_ok:
                    blocked_counts["vwap"] += 1
                    continue
                p = float(prox[key][i])
                if p > 90.0 or p < 0.0:
                    continue
                if clock.time() - strat.last_exit_time < 900:
                    blocked_counts["cooldown"] += 1
                    continue
                # OBI strategies are self-contained; others need the funnel.
                if key not in ("OBI_ROUND_25", "OBI_ROUND_1") and not (strict or relaxed):
                    continue
                candidates.append(key)

            occupied = [s for s in engine.slots.values()
                        if s.occupied and not engine.is_long_slot(s)]
            occupied_count = len(occupied)
            last_any_entry = max([s.entry_time for s in occupied] or [0.0])
            paced = (clock.time() - last_any_entry) < 10.0

            if occupied_count >= len(engine.slots):
                for key in candidates:
                    if not any(item["strat"] == key for item in engine.waiting_queue):
                        engine.waiting_queue.append({"strat": key, "time": clock.time(), "price": close_px})
                if candidates:
                    blocked_counts["no_slot"] += 1
            else:
                if engine.waiting_queue and not paced:
                    item = engine.waiting_queue.pop(0)
                    qkey = item["strat"]
                    qprox = float(prox.get(qkey, np.full(len(cache_close), -100.0))[i])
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
                        if not short_entry_ok:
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
                                blocked_counts["preempted"] = blocked_counts.get("preempted", 0) + 1
                        target = engine.select_conviction_slot(
                            key, close_px, strict=strict, relaxed=relaxed
                        )
                        if target is None:
                            blocked_counts["no_slot"] += 1
                            continue
                        before = sum(1 for s in engine.slots.values()
                                     if s.occupied and not engine.is_long_slot(s))
                        exch.pending_entry_strategy = key
                        exch.pending_entry_time = clock.time()
                        try:
                            await engine.allocate_and_enter(target.slot_no, key, close_px,
                                                            float(lookback[i]),
                                                            is_strict=strict,
                                                            volume_probe=volume_probe)
                        finally:
                            exch.pending_entry_strategy = None
                            exch.pending_entry_time = None
                        after = sum(1 for s in engine.slots.values()
                                    if s.occupied and not engine.is_long_slot(s))
                        if after > before:
                            dispatch_counts[key] += 1
                            slot_conviction = engine.slots[target.slot_no].conviction
                            conviction_counts[slot_conviction] = conviction_counts.get(slot_conviction, 0) + 1
                            last_entry_time = clock.time()
                            break
                        else:
                            blocked_counts["risk"] += 1

        # Entries just filled at the close. Manage them at that close price, but
        # do not replay this bar's high/low against them.
        engine.current_price = close_px
        exch.set_tick(close_px)
        await engine.manage_slot_exits(close_px)

        eq_now = exch.equity()
        peak_equity = max(peak_equity, eq_now)
        if peak_equity > 0:
            max_dd_live = max(max_dd_live, (peak_equity - eq_now) / peak_equity * 100.0)
        if i % 1440 == 0:
            curve.append([str(df["datetime"].iloc[i]), round(eq_now, 2)])
        if not args.quiet and (i - start) % 20000 == 0 and i > start:
            elapsed = time.time() - t_start
            rate = (i - start + 1) / max(elapsed, 1e-9)
            print(f"  {i:>7}/{stop}  {df['datetime'].iloc[i]}  eq=${exch.equity():,.2f}  "
                  f"open={len(exch.positions)}  {rate:,.0f} bars/s")

    final_px = float(df["close"].iloc[stop])
    engine.current_price = final_px
    exch.set_tick(final_px)
    if getattr(engine, "long_bull_active", False):
        engine._close_long_bull(final_px, "LONG_REPLAY_END")
    for s in list(engine.slots.values()):
        if s.occupied:
            await engine.close_slot(s, reason="REPLAY_END")
    exch.close_all_positions(final_px, reason="REPLAY_END")

    ev = pd.read_json(events_file, lines=True) if events_file.exists() else pd.DataFrame()
    exits = ev[ev["kind"] == "exit"] if not ev.empty else pd.DataFrame()
    entries = ev[ev["kind"] == "entry"] if not ev.empty else pd.DataFrame()
    trade_exits = pd.DataFrame()
    if not exits.empty and "trade_id" in exits.columns:
        trade_exits = exits.groupby("trade_id", as_index=False).agg(
            pnl=("pnl", "sum"), reason=("reason", "last"),
            strategy=("strategy", "last"), time=("bar_time", "last"),
            holding_min=("holding_min", "max"))
    by_strategy = []
    end_eq = exch.equity()
    closed = int(len(trade_exits)) if not trade_exits.empty else int(engine.total_closed_trades)
    wins = int((trade_exits["pnl"] > 0).sum()) if not trade_exits.empty else int(engine.total_win_trades)
    monthly = []
    by_reason = []
    by_strategy = []
    by_strategy_exits = []
    if not exits.empty:
        exits = exits.copy()
        exits["time"] = pd.to_datetime(exits["bar_time"], utc=True)
        exits["month"] = exits["time"].dt.strftime("%Y-%m")
        trade_rows = trade_exits.copy()
        trade_rows["time"] = pd.to_datetime(trade_rows["time"], utc=True)
        trade_rows["month"] = trade_rows["time"].dt.strftime("%Y-%m")
        monthly = trade_rows.groupby("month").agg(trades=("pnl", "size"), pnl=("pnl", "sum"),
                                                  wr=("pnl", lambda x: (x > 0).mean() * 100)).round(4).reset_index().to_dict("records")
        by_reason = exits.groupby("reason").agg(n=("pnl", "size"), pnl=("pnl", "sum")).round(4).reset_index().to_dict("records")
        if "strategy" in trade_rows.columns:
            by_strategy_exits = trade_rows.groupby("strategy").agg(
                trades=("pnl", "size"), pnl=("pnl", "sum"),
                wins=("pnl", lambda x: int((x > 0).sum())),
                wr=("pnl", lambda x: (x > 0).mean() * 100),
                avg_hold_min=("holding_min", "mean")).round(4).reset_index().to_dict("records")
        else:
            by_strategy_exits = []

    all_pnl = exits["pnl"].astype(float) if not exits.empty else pd.Series(dtype=float)
    wins_usd = float(all_pnl[all_pnl > 0].sum()) if len(all_pnl) else 0.0
    losses_usd = float(all_pnl[all_pnl <= 0].sum()) if len(all_pnl) else 0.0
    eq = pd.DataFrame(curve, columns=["time", "equity"])
    max_dd = max_dd_live
    summary = {
        "engine": str(engine_path), "engine_version": getattr(engine, "engine_version", "?"),
        "csv": str(csv), "bars_replayed": stop - start + 1,
        "start": str(df["datetime"].iloc[start]), "end": str(df["datetime"].iloc[stop]),
        "fee_per_side": args.fee, "maker_fee_per_side": args.maker_fee,
        "fee_model": "gate_taker_market", "slippage_bps": args.slippage_bps,
        "start_equity": args.equity, "end_equity": round(end_eq, 2),
        "return_pct": round((end_eq / args.equity - 1.0) * 100.0, 2),
        "closed_trades": closed, "wins": wins,
        "win_rate_pct": round((wins / closed * 100.0) if closed else 0.0, 2),
        "fees_paid": round(float(exch.fees_paid), 2),
        "gross_pnl": round(wins_usd + losses_usd, 4),
        "profit_factor": round(wins_usd / abs(losses_usd), 3) if losses_usd else None,
        "max_drawdown_pct": round(max_dd, 2),
        "notional_monitor": {
            "peak_notional": round(float(engine.peak_notional), 2),
            "peak_notional_utilization_pct": round(float(engine.peak_notional_utilization_pct), 2),
            "peak_effective_leverage": round(float(engine.peak_effective_leverage), 3),
            "peak_margin": round(float(engine.peak_margin), 2),
            "max_portfolio_notional_pct": float(engine.max_portfolio_notional_pct),
            "max_slot_notional_pct": float(engine.max_slot_notional_pct),
            "budget_rebalance_count": int(getattr(engine, "budget_rebalance_count", 0)),
            "budget_rebalance_trimmed_usd": round(float(getattr(engine, "budget_rebalance_trimmed_usd", 0.0)), 2),
            "budget_reclaim_count": int(getattr(engine, "budget_reclaim_count", 0)),
            "budget_reclaim_freed_usd": round(float(getattr(engine, "budget_reclaim_freed_usd", 0.0)), 2),
        },
        "entries_by_strategy": dict(sorted(dispatch_counts.items(), key=lambda kv: -kv[1])),
        "entries_by_conviction": conviction_counts,
        "blocked_checks": blocked_counts,
        "by_exit_reason": by_reason,
        "by_strategy": by_strategy,
        "by_strategy_exits": by_strategy_exits,
        "monthly": monthly,
        "elapsed_secs": round(time.time() - t_start, 2),
        "events_file": str(events_file),
    }
    summary_file = out_dir / f"fast_replay_summary_{run_id}.json"
    summary_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["summary_file"] = str(summary_file)
    if not args.quiet:
        print(json.dumps(summary, indent=2, default=str))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="for_improvement/slot_engine.py")
    ap.add_argument("--csv", default="SOL_USDT_1m_1year.csv")
    ap.add_argument("--cache", default="sim/cache/sol_1y_v14_features.npz")
    ap.add_argument("--build-cache", action="store_true")
    ap.add_argument("--fee", type=float, default=0.0005,
                    help="Gate taker fee per side (default 0.05%); market orders use this")
    ap.add_argument("--maker-fee", type=float, default=0.0002,
                    help="Gate maker fee per side (default 0.02%)")
    ap.add_argument("--slippage-bps", type=float, default=0.0)
    ap.add_argument("--equity", type=float, default=220.0)
    ap.add_argument("--start-index", type=int, default=80)
    ap.add_argument("--end-index", type=int, default=None)
    ap.add_argument("--max-bars", type=int, default=None)
    ap.add_argument("--speed", type=float, default=0.0)
    ap.add_argument("--run-id", default="short_1y")
    ap.add_argument("--min-qty", type=float, default=0.1)
    ap.add_argument("--min-notional", type=float, default=0.0)
    ap.add_argument("--time-stop", type=float, default=360.0)
    ap.add_argument("--early-time-stop", type=float, default=100000.0)
    ap.add_argument("--disable-strats", default=None,
                    help="Comma-separated strategies to disable; defaults to the legacy pool for the archive engine and to the selected plugin pool for slot_engine.py")
    ap.add_argument("--block-relaxed", action="store_true")
    ap.add_argument("--conviction-routing", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="Route triggered signals by broker-computed conviction slots "
                         "(default: the live engine setting)")
    ap.add_argument("--slot-layout", default="",
                    help="Slot book: conviction, 10, or 5 (legacy layouts remain reproducible)")
    ap.add_argument("--enable-long-bull", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--long-budget-pct", type=float, default=1.0)
    ap.add_argument("--long-sl-atr", type=float, default=1.5)
    ap.add_argument("--long-tp-r", type=float, default=3.0)
    ap.add_argument("--long-time-stop", type=float, default=720.0)
    ap.add_argument("--long-min-hold", type=float, default=120.0)
    ap.add_argument("--long-regime-confirm", type=int, default=30)
    ap.add_argument("--long-cooldown", type=float, default=5760.0)
    ap.add_argument("--long-min-adx", type=float, default=25.0)
    ap.add_argument("--long-session-start", type=int, default=6)
    ap.add_argument("--long-session-end", type=int, default=12)
    ap.add_argument("--sl-atr-mult", type=float, default=3.0)
    ap.add_argument("--short-min-vwap-dist-pct", type=float, default=1.0,
                    help="Block short entries closer than this %% to the 24H VWAP (0 disables)")
    ap.add_argument("--short-adx-min", type=float, default=22.0)
    ap.add_argument("--short-adx-max", type=float, default=40.0)
    ap.add_argument("--macro-ema-max", type=float, default=0.998,
                    help="Bearish macro EMA band used when building the replay cache")
    ap.add_argument("--short-allowed-states", default="")
    ap.add_argument("--strategy-tier-overrides", default="",
                    help="Comma list like TREND_KST:1 to change a strategy's preferred slot tier")
    ap.add_argument("--skip-tp1-small", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--be-lock-r", type=float, default=0.0)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    selected_engine = (ROOT / args.engine).resolve() in {
        (ROOT / "slot_engine.py").resolve(),
        (ROOT / "live" / "slot_engine.py").resolve(),
    }
    if args.disable_strats is not None:
        os.environ["DISABLED_STRATEGIES"] = args.disable_strats
    elif selected_engine:
        os.environ["DISABLED_STRATEGIES"] = ""
    else:
        os.environ["DISABLED_STRATEGIES"] = CANDIDATE_DISABLED_STRATS
    os.environ["BLOCK_RELAXED_ENTRIES"] = "true" if args.block_relaxed else "false"
    os.environ["ENABLE_LONG_BULL"] = "true" if args.enable_long_bull else "false"
    os.environ["LONG_BULL_BUDGET_PCT"] = str(args.long_budget_pct)
    os.environ["LONG_BULL_SL_ATR"] = str(args.long_sl_atr)
    os.environ["LONG_BULL_TP_R"] = str(args.long_tp_r)
    os.environ["LONG_BULL_TIME_STOP_MIN"] = str(args.long_time_stop)
    os.environ["LONG_BULL_MIN_HOLD_MIN"] = str(args.long_min_hold)
    os.environ["LONG_BULL_REGIME_CONFIRM_BARS"] = str(args.long_regime_confirm)
    os.environ["LONG_BULL_COOLDOWN_MIN"] = str(args.long_cooldown)
    os.environ["LONG_BULL_MIN_ADX"] = str(args.long_min_adx)
    os.environ["MAX_SL_ATR_MULT"] = str(args.sl_atr_mult)
    os.environ["SHORT_MIN_VWAP_DIST_PCT"] = str(args.short_min_vwap_dist_pct)
    os.environ["SHORT_ADX_MIN"] = str(args.short_adx_min)
    os.environ["SHORT_ADX_MAX"] = str(args.short_adx_max)
    os.environ["SHORT_ALLOWED_STATES"] = args.short_allowed_states
    os.environ["STRATEGY_TIER_OVERRIDES"] = args.strategy_tier_overrides
    os.environ["SKIP_TP1_SMALL"] = "true" if args.skip_tp1_small else "false"
    os.environ["BE_LOCK_R"] = str(args.be_lock_r)
    os.environ["MIN_ENTRY_QTY"] = str(args.min_qty)
    os.environ["MIN_ENTRY_NOTIONAL"] = str(args.min_notional)
    os.environ["TIME_STOP_MINUTES"] = str(args.time_stop)
    os.environ["EARLY_TIME_STOP_MINUTES"] = str(args.early_time_stop)
    if args.conviction_routing is not None:
        os.environ["CONVICTION_ROUTING"] = "true" if args.conviction_routing else "false"
    if args.slot_layout:
        os.environ["SLOT_LAYOUT"] = args.slot_layout
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
