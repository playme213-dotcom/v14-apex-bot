"""TelegramAgent: guard the friendly client/admin TG bot.

Checks the observable contract the operator asked for:
  * client + admin inline-button menus
  * broadcast wiring with honest delivery counts
  * /deposit topup-hash prompt and verification path
  * read-only: no trade or market-selection commands
and runs the focused TG/Tron test files.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
TG = ROOT / "live" / "telegram_bot.py"
TESTS = ("tests/test_telegram_bot.py", "tests/test_tron_payments.py")
TRADE_WORDS = re.compile(
    r"\b(open_long|open_short|close_trade|place_order|create_order|"
    r"set_market|market_select|buy_now|sell_now)\b")


def _site_paths() -> str:
    parts = []
    for venv in (".venv-tui", ".venv"):
        for site in (ROOT / venv / "lib").glob("python*/site-packages"):
            parts.append(str(site))
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


class TelegramAgent(Agent):
    name = "TelegramAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        try:
            text = TG.read_text(encoding="utf-8")
        except OSError as exc:
            return AgentResult(self.name, False, f"cannot read TG bot: {exc}")
        checks = {
            "client_menu": "def client_menu_buttons" in text,
            "admin_menu": "def admin_menu_buttons" in text,
            "inline_buttons": "callback_data" in text,
            "broadcast": "async def handle_broadcast" in text,
            "broadcast_honest_count": "if delivered:" in text,
            "deposit_hash": "async def handle_deposit" in text,
            "deposit_button": f"{'{'}CB_MENU{'}'}:deposit" in text,
            "wallet_prompt": "Top up with TRX" in text,
            "read_only": TRADE_WORDS.search(text) is None,
        }
        missing = [k for k, ok in checks.items() if not ok]
        env = dict(os.environ)
        env["PYTHONPATH"] = _site_paths()
        target = context.get("telegram_tests") or TESTS
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *target],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300)
        tests_ok = proc.returncode == 0
        detail = {"checks": checks, "missing": missing,
                  "tests_ok": tests_ok,
                  "tests_tail": (proc.stdout or proc.stderr or "").strip().splitlines()[-1:]}
        ok = not missing and tests_ok
        msg = "TG bot contract green" if ok else (
            f"missing={missing} tests_ok={tests_ok}")
        self.log(context, msg)
        context["telegram"] = detail
        return AgentResult(self.name, ok, msg, detail=detail)
