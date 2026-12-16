"""MainMarketAgent: guard the trained main market and its priority rules."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "live" / "slot_engine.py"
SELECTION = ROOT / "live" / "strategy_pool" / "selection.json"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


class MainMarketAgent(Agent):
    name = "MainMarketAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        engine = _read(ENGINE)
        selection = {}
        try:
            selection = json.loads(SELECTION.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        selected = list(selection.get("enabled") or [])
        checks = {
            "default_market": "DEFAULT_MARKET" in engine,
            "main_market_config": '"main_market"' in engine,
            "auto_main_selector": 'strip().lower() == "auto"' in engine,
            "market_options_action": 'action == "market_options"' in engine,
            "active_market_serialized": '"active_market"' in engine,
            "main_bearish_priority": "MAIN_BEARISH_PRIORITY" in engine,
            "strategy_selection": bool(selected),
        }
        missing = [k for k, ok in checks.items() if not ok]
        detail = {
            "checks": checks,
            "missing": missing,
            "selected_strategies": selected,
            "selection_count": len(selected),
            "mode": "paper/DRY_RUN" if context.get("dry_run", True) else "live",
        }
        ok = not missing
        msg = ("main market contract green" if ok
               else f"main market missing: {missing}")
        self.log(context, msg + f" ({len(selected)} strategies selected)")
        context["main_market"] = detail
        return AgentResult(self.name, ok, msg, detail=detail)
