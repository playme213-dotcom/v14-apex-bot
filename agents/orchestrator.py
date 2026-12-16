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
from .main_market_agent import MainMarketAgent
from .sub_market_agent import SubMarketAgent
from .copy_agent import CopyAgent
from .client_agent import ClientAgent
from .strategy_agent import StrategyAgent
from .experiment_agent import ExperimentAgent
from .telegram_agent import TelegramAgent
from .planner_agent import PlannerAgent
from .deploy_agent import DeployAgent
from .llm_code_agent import OpenRouterAgent, ToolBox, DEFAULT_MODEL


class Orchestrator:
    name = "Orchestrator"

    def __init__(self, *, deploy: bool = False, max_rounds: int = 4,
                 test_targets: list[str] | None = None,
                 target_annual_return_pct: float = 100.0,
                 max_cycles: int = 0,
                 cycle_sleep: float = 30.0,
                 experiments_enabled: bool = False,
                 experiment_timeout: float = 900.0,
                 llm_code_enabled: bool = False,
                 llm_model: str | None = None,
                 llm_max_steps: int = 10,
                 llm_task: str = "",
                 llm_every_cycles: int = 1) -> None:
        self.test_agent = TestAgent()
        self.fix_agent = FixAgent()
        self.implement_agent = ImplementAgent()
        self.optimize_agent = OptimizeAgent()
        self.main_market_agent = MainMarketAgent()
        self.sub_market_agent = SubMarketAgent()
        self.copy_agent = CopyAgent()
        self.client_agent = ClientAgent()
        self.strategy_agent = StrategyAgent()
        self.experiment_agent = ExperimentAgent(timeout=experiment_timeout)
        self.telegram_agent = TelegramAgent()
        self.planner_agent = PlannerAgent()
        self.deploy_agent = DeployAgent()
        self.llm_code_agent = OpenRouterAgent(
            model=llm_model or DEFAULT_MODEL,
            max_steps=llm_max_steps)
        self.toolbox = ToolBox(self.llm_code_agent)
        self.deploy = deploy
        self.max_rounds = max(1, int(max_rounds))
        self.test_targets = test_targets
        self.target_annual_return_pct = float(target_annual_return_pct)
        self.max_cycles = max(0, int(max_cycles))
        self.cycle_sleep = max(0.0, float(cycle_sleep))
        self.experiments_enabled = bool(experiments_enabled)
        self.experiment_timeout = max(1.0, float(experiment_timeout))
        self.llm_code_enabled = bool(llm_code_enabled)
        self.llm_task = str(llm_task or "").strip()
        self.llm_every_cycles = max(1, int(llm_every_cycles))

    def _banner(self, message: str) -> None:
        print(f"\n=== {self.name} :: {message} ===")

    def _run_agent(self, agent: Any, context: dict[str, Any]) -> AgentResult:
        """A specialist exception must never end the improvement loop."""
        try:
            return agent.turn(context)
        except Exception as exc:  # noqa: BLE001 - resident loop is resilient
            self._banner(f"{agent.name} error: {exc}")
            return AgentResult(agent.name, False, f"error: {exc}",
                                detail={"error": repr(exc)})

    def _green_suite(self, context: dict[str, Any]) -> tuple[bool, list[dict]]:
        rounds: list[dict[str, Any]] = []
        green = False
        for round_no in range(1, self.max_rounds + 1):
            self._banner(f"suite round {round_no}/{self.max_rounds}: TestAgent")
            test = self._run_agent(self.test_agent, context)
            rounds.append({"round": round_no, "test": test})
            if test.ok:
                green = True
                break
            self._banner(f"suite round {round_no}: FixAgent "
                         f"({len(context.get('failures') or [])} failures)")
            fix = self._run_agent(self.fix_agent, context)
            rounds[-1]["fix"] = fix
            if not fix.ok:
                self._banner("FixAgent hit a compile error")
                break
            if not fix.changes:
                self._banner("FixAgent found no mechanical repair this round")
                break
        return green, rounds

    def _llm_gate(self, context: dict[str, Any]) -> tuple[bool, str]:
        """Only spend model tokens when there is a concrete job to do."""
        if self.llm_task:
            return True, "operator task"
        failures = context.get("failures") or []
        if failures:
            return True, f"{len(failures)} failing test(s)"
        plan = (context.get("planner") or {}).get("plan") or []
        if plan:
            return True, f"planner action: {str(plan[0])[:100]}"
        return False, "no failing test or planner action"

    def _llm_job(self, context: dict[str, Any]) -> str:
        """Pick one bounded, action-first job unless the operator set one."""
        if self.llm_task:
            return self.llm_task
        failures = context.get("failures") or []
        if failures:
            names = ", ".join(str(f.get("test") or f.get("name") or f)
                               for f in failures[:12])
            return (f"Fix these failing tests without weakening them: {names}. "
                    "Inspect at most 2 files, then edit and verify.")
        plan = (context.get("planner") or {}).get("plan") or []
        metrics = (context.get("strategy_study") or {}).get("metrics") or {}
        action = str(plan[0]) if plan else "Reduce fee-drag and negative carry."
        return (
            f"Implement exactly this one planner action now: {action}. "
            "Inspect at most 2 relevant files, then make one minimal testable "
            "edit, run focused tests, and finish. If no safe change is possible, "
            "reply FINAL: no change. Metrics: " + str(metrics)[:2000])

    def run(self) -> dict[str, Any]:
        context: dict[str, Any] = {
            "log": [],
            "test_targets": self.test_targets,
            "edited_files": [],
            "deploy": self.deploy,
            "target_annual_return_pct": self.target_annual_return_pct,
            "experiments_enabled": self.experiments_enabled,
            "experiment_timeout": self.experiment_timeout,
            "llm_code_enabled": self.llm_code_enabled,
            "llm_task": self.llm_task,
            "toolbox": self.toolbox,
        }
        self._banner(
            f"LLM coding {'ON' if self.llm_code_enabled else 'off'} "
            f"(model={self.llm_code_agent.model}, every={self.llm_every_cycles} "
            f"cycles, max_steps={self.llm_code_agent.max_steps})")
        cycles: list[dict[str, Any]] = []
        satisfied = False
        cycle_no = 0
        while True:
            cycle_no += 1
            self._banner(
                f"cycle {cycle_no} (target {self.target_annual_return_pct:.0f}% "
                f"annual PnL, max_cycles={self.max_cycles or 'unbounded'})")
            try:
                green, rounds = self._green_suite(context)
            except Exception as exc:  # noqa: BLE001
                green, rounds = False, [{"error": repr(exc)}]
            entry: dict[str, Any] = {"cycle": cycle_no, "green": green,
                                     "rounds": rounds}
            cycles.append(entry)
            if not green:
                self._banner("suite red; continuing without stopping")
            if green:
                self._banner("TelegramAgent client/admin audit")
                telegram = self._run_agent(self.telegram_agent, context)
                entry["telegram"] = telegram
                self._banner("MainMarketAgent main-book audit")
                main_market = self._run_agent(self.main_market_agent, context)
                entry["main_market"] = main_market
                self._banner("SubMarketAgent SUB/SWING audit")
                sub_market = self._run_agent(self.sub_market_agent, context)
                entry["sub_market"] = sub_market
                self._banner("CopyAgent client copier mirror audit")
                copy = self._run_agent(self.copy_agent, context)
                entry["copy"] = copy
                self._banner("ClientAgent human TG copier flow")
                client = self._run_agent(self.client_agent, context)
                entry["client"] = client
                self._banner("ImplementAgent contract check")
                implement = self._run_agent(self.implement_agent, context)
                entry["implement"] = implement
                self._banner("OptimizeAgent quality pass")
                optimize = self._run_agent(self.optimize_agent, context)
                entry["optimize"] = optimize
                self._banner("StrategyAgent profitability study")
                strategy = self._run_agent(self.strategy_agent, context)
                entry["strategy"] = strategy
                self._banner("PlannerAgent target evaluation")
                planner = self._run_agent(self.planner_agent, context)
                entry["planner"] = planner
                if context.get("experiments_enabled"):
                    self._banner("ExperimentAgent controlled offline replays")
                    experiment = self._run_agent(self.experiment_agent, context)
                    entry["experiment"] = experiment
                entry["plan"] = context.get("planner", {}).get("plan", [])
                if (self.deploy and planner.ok and telegram.ok
                        and main_market.ok and sub_market.ok
                        and copy.ok and client.ok
                        and implement.ok and optimize.ok and strategy.ok):
                    self._banner("DeployAgent Vultr sync")
                    entry["deploy"] = self._run_agent(self.deploy_agent, context)
                if planner.ok:
                    satisfied = True
                    self._banner(
                        f"target MET: annual return "
                        f"{context['planner']['annual']['annual_return_pct']:.2f}% "
                        f">= {self.target_annual_return_pct:.2f}%")
                    break
                self._banner("target not met; continuing improvement loop")
                if (self.llm_code_enabled
                        and (cycle_no - 1) % self.llm_every_cycles == 0):
                    should_run, reason = self._llm_gate(context)
                    if should_run:
                        self._banner(
                            f"OpenRouterAgent coding job ({reason}; "
                            f"model={self.llm_code_agent.model})")
                        context["llm_task"] = self._llm_job(context)
                        entry["llm_code"] = self._run_agent(
                            self.llm_code_agent, context)
                    else:
                        self._banner(f"LLM job skipped: {reason}")
                        entry["llm_code"] = {"skipped": reason}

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
