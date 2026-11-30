"""Standalone multi-slot engine driven by strategy plugins.

The slot engine owns capital, leverage, margin budgets, stop-loss placement,
take-profits, breakeven, trailing stops, and dispatch. Files in
``live/strategies`` only produce signals and optional preferred exit geometry.

Run live:
    python3 slot_engine.py

Replay one year through the same engine:
    python3 bot.py --engine live/slot_engine.py --run-id plugin_engine
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE_ENGINE = ROOT / "for_improvement" / "v14_multislot_engine_nextgen.py"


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

from live.strategy_api import Signal, StrategyMeta  # noqa: E402
from live.strategy_loader import discover_strategies  # noqa: E402


def _env_set(name: str) -> Optional[set[str]]:
    raw = os.getenv(name)
    if raw is None:
        return None
    return {item.strip() for item in raw.split(",") if item.strip()}


def _profile_from_plugin(meta: StrategyMeta, base_profile):
    profile = base_profile(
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
    profile.time_stop_min = meta.time_stop_min
    profile.trailing_start_r = meta.trailing_start_r
    profile.trailing_distance_r = meta.trailing_distance_r
    return profile


class PluginSlotEngine(ENGINE.V14MultiSlotPortfolioEngine):
    """Validated slot engine with a plugin-owned strategy pool."""

    def __init__(self, plugin_dir: Optional[str] = None):
        self.plugin_strategies = discover_strategies(plugin_dir)
        if not self.plugin_strategies:
            raise RuntimeError("no strategy plugins discovered")
        super().__init__()
        stats_path = os.getenv("STATS_FILE")
        if stats_path:
            self.stats_file = stats_path
            self.load_statistics()
        self._install_plugin_pool()

    def _install_plugin_pool(self) -> None:
        profile_cls = type(next(iter(self.strategy_pool.values())))
        # The base engine evaluates all built-in keys before the plugin hook.
        # Keep those profiles registered as disabled placeholders so a selected
        # subset can live in strategies/ without breaking legacy dispatch code.
        base_pool = dict(self.strategy_pool)
        for profile in base_pool.values():
            profile.enabled = False
        for key, plugin in self.plugin_strategies.items():
            base_pool[key] = _profile_from_plugin(plugin.META, profile_cls)
        self.strategy_pool = base_pool
        for key, tier in self._tier_overrides().items():
            if key in self.strategy_pool:
                self.strategy_pool[key].tier = tier
        enabled = _env_set("ENABLED_STRATEGIES")
        disabled = _env_set("DISABLED_STRATEGIES") or set()
        if enabled is not None:
            disabled = (set(self.plugin_strategies) - enabled) | disabled
        reduced = _env_set("REDUCED_STRATEGIES") or set()
        saved_states = self._saved_strategy_states()
        for key, plugin in self.plugin_strategies.items():
            meta = plugin.META
            profile = self.strategy_pool[key]
            profile.enabled = meta.default_enabled if enabled is None else key in enabled
            if key in disabled:
                profile.enabled = False
            if key in saved_states:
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

    @staticmethod
    def _tier_overrides() -> Dict[str, int]:
        out: Dict[str, int] = {}
        for item in os.getenv("STRATEGY_TIER_OVERRIDES", "").split(","):
            if not item.strip() or ":" not in item:
                continue
            key, raw_tier = item.split(":", 1)
            try:
                out[key.strip()] = max(1, min(4, int(raw_tier.strip())))
            except ValueError:
                continue
        return out

    def _enabled_plugins(self) -> Iterable[tuple[str, Any]]:
        for key, plugin in self.plugin_strategies.items():
            if self.strategy_pool[key].enabled:
                yield key, plugin

    def _refresh_plugin_strategies(self) -> None:
        """Pick up strategy files added after the engine started."""
        refreshed = discover_strategies()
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


V14MultiSlotPortfolioEngine = PluginSlotEngine


async def main_async() -> None:
    engine = PluginSlotEngine()
    try:
        await engine.init()
        await engine.run()
    except KeyboardInterrupt:
        ENGINE.dash_logger.info("Bot stopped by user.")
        engine.save_statistics()
    except Exception as exc:
        ENGINE.logger.critical("Fatal error: %s", exc)
        engine.save_statistics()


def main() -> None:
    import asyncio

    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
