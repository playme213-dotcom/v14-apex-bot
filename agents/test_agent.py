"""TestAgent: run the pytest suite and surface structured failures."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGETS = ("tests/", "testfiles/test_updater.py")


def _site_paths() -> str:
    parts = []
    for venv in (".venv-tui", ".venv"):
        for site in (ROOT / venv / "lib").glob("python*/site-packages"):
            parts.append(str(site))
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


class TestAgent(Agent):
    """Runs pytest and reports pass/fail plus the failing node ids."""

    name = "TestAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        targets = list(context.get("test_targets") or DEFAULT_TARGETS)
        env = dict(os.environ)
        env["PYTHONPATH"] = _site_paths()
        cmd = [sys.executable, "-m", "pytest", "-q", *targets]
        self.log(context, f"running {' '.join(cmd[1:])}")
        try:
            proc = subprocess.run(
                cmd, cwd=str(ROOT), env=env, capture_output=True,
                text=True, timeout=int(context.get("test_timeout", 900)))
        except subprocess.TimeoutExpired:
            result = AgentResult(self.name, False, "pytest timed out")
            context["last_test"] = result
            return result
        output = (proc.stdout or "") + (proc.stderr or "")
        failures = sorted(set(re.findall(r"^FAILED\s+([^\s]+)", output, re.M)))
        summary = ""
        for line in reversed(output.splitlines()):
            if re.search(r"\b(passed|failed|error)\b", line):
                summary = line.strip()
                break
        ok = proc.returncode == 0
        context["failures"] = failures
        context["test_output"] = output
        context["last_test"] = AgentResult(
            self.name, ok, summary or f"exit={proc.returncode}",
            detail={"failures": failures, "returncode": proc.returncode})
        self.log(context, f"{'PASS' if ok else 'FAIL'} {summary}")
        return context["last_test"]
