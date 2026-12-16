"""OptimizeAgent: cheap, safe quality passes before deploy."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
CORE = ("live/slot_engine.py", "live/telegram_bot.py", "live/updater.py")


class OptimizeAgent(Agent):
    name = "OptimizeAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        notes: list[str] = []
        bad: list[str] = []
        for name in CORE:
            path = ROOT / name
            if not path.is_file():
                continue
            proc = subprocess.run(
                [sys.executable, "-m", "py_compile", str(path)],
                capture_output=True, text=True)
            if proc.returncode != 0:
                bad.append(name)
        if bad:
            self.log(context, f"compile errors: {', '.join(bad)}")
            return AgentResult(self.name, False,
                                f"compile errors: {', '.join(bad)}",
                                detail={"compile_errors": bad})
        engine = (ROOT / "live" / "slot_engine.py").read_text(encoding="utf-8")
        if "max_chase_atr\", 1.8" not in engine:
            notes.append("timing chase default is not 1.8 ATR")
        if "MAX_ATR_PCT\", \"2.5\"" not in engine:
            notes.append("SUB max ATR guard default is not 2.5%")
        log_path = ROOT / "logs" / "sub_debug.log"
        if log_path.is_file() and log_path.stat().st_size > 50 * 1024 * 1024:
            notes.append("logs/sub_debug.log exceeds 50MB; rotate it")
        self.log(context, "optimization pass clean" if not notes else "; ".join(notes))
        return AgentResult(self.name, True, "; ".join(notes) or "clean",
                            detail={"notes": notes})
