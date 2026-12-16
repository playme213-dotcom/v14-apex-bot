"""Orchestrator: drive Test → Fix until green, then implement/optimize/deploy.

The loop never silently "succeeds": it exits only when the suite is green, or
when the iteration budget is exhausted. Every specialist is named by its job so
logs read like a small engineering team.
"""
from __future__ import annotations

from typing import Any

from .base import AgentResult
from .test_agent import TestAgent
from .fix_agent import FixAgent
from .implement_agent import ImplementAgent
from .optimize_agent import OptimizeAgent
from .strategy_agent import StrategyAgent
from .telegram_agent import TelegramAgent
from .deploy_agent import DeployAgent


class Orchestrator:
    name = "Orchestrator"

    def __init__(self, *, deploy: bool = False, max_rounds: int = 4,
                 test_targets: list[str] | None = None) -> None:
        self.test_agent = TestAgent()
        self.fix_agent = FixAgent()
        self.implement_agent = ImplementAgent()
        self.optimize_agent = OptimizeAgent()
        self.strategy_agent = StrategyAgent()
        self.telegram_agent = TelegramAgent()
        self.deploy_agent = DeployAgent()
        self.deploy = deploy
        self.max_rounds = max(1, int(max_rounds))
        self.test_targets = test_targets

    def _banner(self, message: str) -> None:
        print(f"\n=== {self.name} :: {message} ===")

    def run(self) -> dict[str, Any]:
        context: dict[str, Any] = {"log": [],
                                   "test_targets": self.test_targets,
                                   "edited_files": [],
                                   "deploy": self.deploy}
        rounds: list[dict[str, Any]] = []
        green = False
        for round_no in range(1, self.max_rounds + 1):
            self._banner(f"round {round_no}/{self.max_rounds}: TestAgent")
            test = self.test_agent.turn(context)
            rounds.append({"round": round_no, "test": test})
            if test.ok:
                green = True
                break
            self._banner(f"round {round_no}: FixAgent on {len(context['failures'])} failures")
            fix = self.fix_agent.turn(context)
            rounds[-1]["fix"] = fix
            if not fix.ok:
                self._banner("FixAgent hit a compile error; stopping")
                break
            if not fix.changes:
                self._banner("FixAgent found no mechanical repair; stopping to avoid a spin")
                break

        report: dict[str, Any] = {
            "green": green,
            "rounds": rounds,
            "context": context,
            "agents": {},
        }
        if not green:
            self._banner("suite still red; implementation/optimize/deploy skipped")
            return report

        self._banner("TelegramAgent client/admin audit")
        telegram = self.telegram_agent.turn(context)
        report["agents"]["telegram"] = telegram.as_dict()
        self._banner("ImplementAgent contract check")
        implement = self.implement_agent.turn(context)
        report["agents"]["implement"] = implement.as_dict()
        self._banner("OptimizeAgent quality pass")
        optimize = self.optimize_agent.turn(context)
        report["agents"]["optimize"] = optimize.as_dict()
        self._banner("StrategyAgent profitability study")
        strategy = self.strategy_agent.turn(context)
        report["agents"]["strategy"] = strategy.as_dict()
        if (self.deploy and telegram.ok and implement.ok
                and optimize.ok and strategy.ok):
            self._banner("DeployAgent Vultr sync")
            deploy = self.deploy_agent.turn(context)
            report["agents"]["deploy"] = deploy.as_dict()
        report["ok"] = bool(telegram.ok and implement.ok and optimize.ok
                            and strategy.ok)
        return report

