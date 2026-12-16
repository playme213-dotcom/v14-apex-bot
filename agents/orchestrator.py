"""Orchestrator: keep improving until the annual PnL target is met.

Inner loop: Test → Fix until the suite is green.
Outer loop: Telegram/Implement/Optimize/Strategy/Planner. The orchestrator does
NOT stop merely because tests pass, and a debug cycle bound never ends the run
before the target. It stops ONLY when PlannerAgent reports annual return >= the
operator target (default 100%). ``max_cycles`` is diagnostic only.
"""
from __future__ import annotations

import time
from typing import Any

from .base import AgentResult
from .test_agent import TestAgent
from .fix_agent import FixAgent
from .implement_agent import ImplementAgent
from .optimize_agent import OptimizeAgent
from .strategy_agent import StrategyAgent
from .telegram_agent import TelegramAgent
from .planner_agent import PlannerAgent
from .deploy_agent import DeployAgent


class Orchestrator:
    name = "Orchestrator"

    def __init__(self, *, deploy: bool = False, max_rounds: int = 4,
                 test_targets: list[str] | None = None,
                 target_annual_return_pct: float = 100.0,
                 max_cycles: int = 0,
                 cycle_sleep: float = 30.0) -> None:
        self.test_agent = TestAgent()
        self.fix_agent = FixAgent()
        self.implement_agent = ImplementAgent()
        self.optimize_agent = OptimizeAgent()
        self.strategy_agent = StrategyAgent()
        self.telegram_agent = TelegramAgent()
        self.planner_agent = PlannerAgent()
        self.deploy_agent = DeployAgent()
        self.deploy = deploy
        self.max_rounds = max(1, int(max_rounds))
        self.test_targets = test_targets
        self.target_annual_return_pct = float(target_annual_return_pct)
        self.max_cycles = max(0, int(max_cycles))
        self.cycle_sleep = max(0.0, float(cycle_sleep))

    def _banner(self, message: str) -> None:
        print(f"\n=== {self.name} :: {message} ===")

    def _green_suite(self, context: dict[str, Any]) -> tuple[bool, list[dict]]:
        rounds: list[dict[str, Any]] = []
        green = False
        for round_no in range(1, self.max_rounds + 1):
            self._banner(f"suite round {round_no}/{self.max_rounds}: TestAgent")
            test = self.test_agent.turn(context)
            rounds.append({"round": round_no, "test": test})
            if test.ok:
                green = True
                break
            self._banner(f"suite round {round_no}: FixAgent "
                         f"({len(context.get('failures') or [])} failures)")
            fix = self.fix_agent.turn(context)
            rounds[-1]["fix"] = fix
            if not fix.ok:
                self._banner("FixAgent hit a compile error")
                break
            if not fix.changes:
                self._banner("FixAgent found no mechanical repair this round")
                break
        return green, rounds

    def run(self) -> dict[str, Any]:
        context: dict[str, Any] = {
            "log": [],
            "test_targets": self.test_targets,
            "edited_files": [],
            "deploy": self.deploy,
            "target_annual_return_pct": self.target_annual_return_pct,
        }
        cycles: list[dict[str, Any]] = []
        satisfied = False
        cycle_no = 0
        while True:
            cycle_no += 1
            self._banner(
                f"cycle {cycle_no} (target {self.target_annual_return_pct:.0f}% "
                f"annual PnL, max_cycles={self.max_cycles or 'unbounded'})")
            green, rounds = self._green_suite(context)
            entry: dict[str, Any] = {"cycle": cycle_no, "green": green,
                                     "rounds": rounds}
            cycles.append(entry)
            if green:
                self._banner("TelegramAgent client/admin audit")
                telegram = self.telegram_agent.turn(context)
                entry["telegram"] = telegram
                self._banner("ImplementAgent contract check")
                implement = self.implement_agent.turn(context)
                entry["implement"] = implement
                self._banner("OptimizeAgent quality pass")
                optimize = self.optimize_agent.turn(context)
                entry["optimize"] = optimize
                self._banner("StrategyAgent profitability study")
                strategy = self.strategy_agent.turn(context)
                entry["strategy"] = strategy
                self._banner("PlannerAgent target evaluation")
                planner = self.planner_agent.turn(context)
                entry["planner"] = planner
                entry["plan"] = context.get("planner", {}).get("plan", [])
                if (self.deploy and planner.ok and telegram.ok
                        and implement.ok and optimize.ok and strategy.ok):
                    self._banner("DeployAgent Vultr sync")
                    entry["deploy"] = self.deploy_agent.turn(context)
                if planner.ok:
                    satisfied = True
                    self._banner(
                        f"target MET: annual return "
                        f"{context['planner']['annual']['annual_return_pct']:.2f}% "
                        f">= {self.target_annual_return_pct:.2f}%")
                    break
                self._banner("target not met; continuing improvement loop")

            if self.max_cycles and cycle_no >= self.max_cycles:
                self._banner(
                    f"debug max_cycles={self.max_cycles} reached but target is "
                    "unmet; continuing (target is the only stop condition)")
            if self.cycle_sleep:
                time.sleep(self.cycle_sleep)

        context["cycles"] = cycles
        return {
            "green": bool(cycles[-1].get("green")) if cycles else False,
            "satisfied": satisfied,
            "ok": satisfied,
            "target_annual_return_pct": self.target_annual_return_pct,
            "cycles": cycles,
            "context": context,
            "agents": {k: v.as_dict() for k, v in
                       (cycles[-1].items() if cycles else [])
                       if isinstance(v, AgentResult)},
        }
