"""CopyAgent: audit the client copier mirror path.

Focus: the copied side is derived correctly, copiers mirror the trained main
market only, rental/billing and flat-account gates hold, margin ratio is reused,
duplicates are idempotent, and protective orders are verified.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
TRADING = ROOT / "live" / "copier_trading.py"
WALLET = ROOT / "live" / "copier_wallet.py"
ENGINE = ROOT / "for_improvement" / "slot_engine.py"
TESTS = ("tests/test_copier_trading.py", "tests/test_copier_exit.py",
         "tests/test_copier_wallet.py")


def _site_paths() -> str:
    parts = []
    for venv in (".venv-tui", ".venv"):
        for site in (ROOT / venv / "lib").glob("python*/site-packages"):
            parts.append(str(site))
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _function_body(text: str, name: str) -> str:
    marker = f"def {name}("
    start = text.find(marker)
    if start < 0:
        return ""
    next_def = text.find("\n    def ", start + len(marker))
    next_async = text.find("\n    async def ", start + len(marker))
    ends = [x for x in (next_def, next_async) if x > 0]
    return text[start:min(ends) if ends else len(text)]


class CopyAgent(Agent):
    name = "CopyAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        trading = _read(TRADING)
        engine = _read(ENGINE)
        mirror = _function_body(engine, "_mirror_master_order")
        paper_protect = _function_body(engine, "_mirror_paper_slot_protection")
        checks = {
            "mirror_order": "async def mirror_source_order" in trading,
            "mirror_cancel": "async def mirror_source_cancel" in trading,
            "rental_gate": "def copier_rental_is_active" in trading,
            "flat_preflight": "async def _require_flat_account" in trading,
            "ratio_reuse": "wallet.copier_ratio" in trading,
            "side_mapping": '("short" if side == "buy" else "long")' in trading,
            "idempotent": "wallet.copier_order_id(user_id, source_order_id)" in trading,
            "protective_verified": "copier protective order was not verified" in trading,
            "engine_mirror_wired": "_mirror_master_order" in engine,
            "main_market_mirror": "self.market" in paper_protect,
            "no_sub_slots_in_mirror": "sub_market" not in mirror,
            "ledger": "record_copier_position" in trading,
        }
        missing = [k for k, ok in checks.items() if not ok]

        env = dict(os.environ)
        env["PYTHONPATH"] = _site_paths()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *TESTS],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            timeout=300)
        tests_ok = proc.returncode == 0
        detail = {
            "checks": checks,
            "missing": missing,
            "tests_ok": tests_ok,
            "tests_tail": (proc.stdout or proc.stderr or "").strip().splitlines()[-1:],
            "mirror_scope": "trained main market" if "self.market" in paper_protect
                            else "unknown",
        }
        ok = not missing and tests_ok
        msg = ("copier mirror contract green" if ok
               else f"copier mirror missing={missing} tests_ok={tests_ok}")
        self.log(context, msg)
        context["copy"] = detail
        return AgentResult(self.name, ok, msg, detail=detail)
