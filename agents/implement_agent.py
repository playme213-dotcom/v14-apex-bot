"""ImplementAgent: verify the requested feature contract is present.

It does not invent new behaviour at runtime; it checks the concrete wiring the
operator asked for and reports any missing piece so the orchestrator can keep
looping instead of silently declaring success.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]


def _read(name: str) -> str:
    try:
        return (ROOT / name).read_text(encoding="utf-8")
    except OSError:
        return ""


class ImplementAgent(Agent):
    name = "ImplementAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        checks: dict[str, bool] = {}
        engine = _read("live/slot_engine.py")
        telegram = _read("live/telegram_bot.py")

        checks["sub_slots_short_only"] = (
            'if side == "long" and not allow_long:' in engine
            and "allow_long: bool = False" in engine
            and "slot['side'] = SUB_MARKET_SIDE" in engine)
        checks["main_bearish_priority"] = (
            "MAIN_BEARISH_PRIORITY" in engine
            and "main_is_bearish" in engine)
        checks["swing_dual_side"] = "allow_long=True" in engine
        checks["telegram_deposit"] = (
            '"/deposit"' in telegram or "/deposit" in telegram)
        checks["telegram_broadcast"] = "broadcast" in telegram.lower()
        checks["telegram_inline_buttons"] = (
            "InlineKeyboardButton" in telegram
            or "reply_markup" in telegram
            or "callback_data" in telegram)

        missing = [k for k, ok in checks.items() if not ok]
        ok = not missing
        detail = {"checks": checks, "missing": missing}
        if ok:
            self.log(context, "feature contract satisfied")
        else:
            self.log(context, f"missing: {', '.join(missing)}")
        context["implement"] = detail
        return AgentResult(self.name, ok,
                            "contract green" if ok else f"missing {missing}",
                            detail=detail)
