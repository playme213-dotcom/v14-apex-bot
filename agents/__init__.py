"""Multi-agent orchestration package for the V14 Apex Bot.

Agents are named according to their jobs:
  - TestAgent    : runs the test suite and reports pass/fail + failures
  - FixAgent     : applies targeted patches to close failing tests
  - ImplementAgent: ships new features from an approved spec
  - OptimizeAgent: performance / risk tuning passes
  - StrategyAgent: studies backtests/governor cells for profitability
  - PlannerAgent : annualises PnL and decides when the target is met
  - TelegramAgent: client/admin TG bot, buttons, broadcast, /deposit audit
  - DeployAgent  : compiles, syncs to Vultr, restarts tmux sessions
  - Orchestrator : drives the fix/test loop until green or max iterations
"""
from .base import Agent, AgentResult
from .test_agent import TestAgent
from .fix_agent import FixAgent
from .implement_agent import ImplementAgent
from .optimize_agent import OptimizeAgent
from .strategy_agent import StrategyAgent
from .planner_agent import PlannerAgent
from .telegram_agent import TelegramAgent
from .deploy_agent import DeployAgent
from .orchestrator import Orchestrator

__all__ = [
    "Agent", "AgentResult",
    "TestAgent", "FixAgent", "ImplementAgent", "OptimizeAgent",
    "StrategyAgent", "PlannerAgent", "TelegramAgent", "DeployAgent",
    "Orchestrator",
]
