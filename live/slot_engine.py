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
import json
import os
import sys
import asyncio
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

import pandas as pd

if __package__:
    from live.paths import REPO_ROOT, find_base_engine
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from live.paths import REPO_ROOT, find_base_engine

ROOT = REPO_ROOT
BASE_ENGINE = find_base_engine()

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

from live.strategy_api import Signal, StrategyMeta  # noqa: E402
from live.strategy_loader import discover_strategies  # noqa: E402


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
        from live import strategy_pool as catalog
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
        from live import strategy_pool as catalog
        entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"].get(key)
        if not entry:
            return None
        return catalog.catalog_metrics(entry).get(field)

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
                 "5": "5x slot count", "4": "4x slot count"}.get(sort_key, "default")
        dash_logger.info("")
        dash_logger.info(f"{C_BOLD}{C_CYAN}==================== [LIVE STRATEGY MANAGEMENT] ===================={C_RESET}")
        count_col = C_GREEN if enabled else C_RED
        dash_logger.info(f" Enabled: {count_col}{enabled}/{len(rows)}{C_RESET} | Sort: {label}")
        dash_logger.info(f" [S] Win rate  [L] Drawdown  [T] Reward/Risk  [P] PnL%  [F] Frequency  [5] 5x  [4] 4x  [Q] Back")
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
        sort_keys = {"s": "w", "l": "d", "t": "r", "p": "p", "f": "f",
                     "5": "5", "4": "4"}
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
        self.render_strategy_menu(getattr(self, "_strategy_menu_sort", ""))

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

    def render_terminal_dashboard(self) -> None:
        """Keep the strategy overlay visible instead of repainting the dashboard."""
        if getattr(self, "_strategy_menu_open", False):
            self.render_strategy_overlay()
            return
        super().render_terminal_dashboard()

    async def process_control_action(self, action_data: dict) -> dict:
        """Add bulk live toggles used by the strategy overlay and socket menu."""
        action = action_data.get("action")
        if action in ("strategy_enable_all", "strategy_disable_all"):
            return await self.set_all_strategies(action == "strategy_enable_all")
        if action == "strategy_list_all":
            return {"status": "ok",
                    "strategies": self.strategy_menu_rows(
                        str(action_data.get("sort", "")).lower())}
        return await super().process_control_action(action_data)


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
