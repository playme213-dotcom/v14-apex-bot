"""SubMarketAgent: guard SUB slots 11-15 and swing 16-20 behaviour."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "live" / "slot_engine.py"
DEBUG = ROOT / "logs" / "sub_debug.log"


def _site_paths() -> str:
    parts = []
    for venv in (".venv-tui", ".venv"):
        for site in (ROOT / venv / "lib").glob("python*/site-packages"):
            parts.append(str(site))
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


class SubMarketAgent(Agent):
    name = "SubMarketAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        engine = (ENGINE.read_text(encoding="utf-8")
                  if ENGINE.is_file() else "")
        checks = {
            "slots_11_15": "for slot_no in range(11, 16)" in engine,
            "short_only_restore": "if 11 <= slot_no <= 15:" in engine,
            "short_only_entries": 'if side == "long" and not allow_long:' in engine,
            "swing_dual_side": "allow_long=True" in engine,
            "main_bearish_priority": "MAIN_BEARISH_PRIORITY" in engine,
            "training_gate": "_sub_market_training_gate" in engine,
            "auto_pick": "_auto_pick_sub_markets" in engine,
            "custom_selector": "sub_markets_mode" in engine,
            "active_market_display": '"active_market"' in engine,
        }
        missing = [k for k, ok in checks.items() if not ok]

        env = dict(os.environ)
        env["PYTHONPATH"] = _site_paths()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q",
             "tests/test_sub_market_sleeves.py"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            timeout=180)
        tests_ok = proc.returncode == 0

        recent = []
        try:
            recent = DEBUG.read_text(encoding="utf-8").splitlines()[-200:]
        except OSError:
            pass
        counts = {
            "NO_CANDIDATE": sum("NO_CANDIDATE" in line for line in recent),
            "FUNNEL_FAIL": sum("FUNNEL_FAIL" in line for line in recent),
            "SUB_FUNNEL_OK": sum("SUB_FUNNEL_OK" in line for line in recent),
            "TIMING_FAIL": sum("TIMING_FAIL" in line for line in recent),
        }
        detail = {"checks": checks, "missing": missing,
                  "tests_ok": tests_ok, "debug_tail_counts": counts,
                  "tests_tail": (proc.stdout or proc.stderr or "").strip().splitlines()[-1:]}
        ok = not missing and tests_ok
        msg = ("SUB market contract green" if ok
               else f"SUB market missing={missing} tests_ok={tests_ok}")
        self.log(context, msg + f" debug_tail={counts}")
        context["sub_market"] = detail
        return AgentResult(self.name, ok, msg, detail=detail)
