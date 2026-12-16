"""Multi-agent orchestration package for the V14 Apex Bot.

Agents are named according to their jobs:
  - TestAgent    : runs the test suite and reports pass/fail + failures
  - FixAgent     : applies targeted patches to close failing tests
  - ImplementAgent: ships new features from an approved spec
  - OptimizeAgent: performance / risk tuning passes
  - MainMarketAgent: guards the trained main market/selector/priority
  - SubMarketAgent: guards SUB slots 11-15 and swing 16-20
  - CopyAgent    : audits the client copier mirror/side/rental path
  - ClientAgent  : drives the copier program like a human via Telegram
  - StrategyAgent: studies backtests/governor cells for profitability
  - ExperimentAgent: opt-in controlled offline replays per candidate key
  - PlannerAgent : annualises PnL and decides when the target is met
  - TelegramAgent: client/admin TG bot, buttons, broadcast, /deposit audit
  - DeployAgent  : compiles, syncs to Vultr, restarts tmux sessions
  - OpenRouterAgent: opt-in LLM coding agent with repo read/write/test tools
  - Orchestrator : drives the fix/test loop until green or max iterations
"""
from .base import Agent, AgentResult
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
from .planner_agent import PlannerAgent
from .telegram_agent import TelegramAgent
from .deploy_agent import DeployAgent
from .llm_code_agent import OpenRouterAgent
from .orchestrator import Orchestrator

__all__ = [
    "Agent", "AgentResult",
    "TestAgent", "FixAgent", "ImplementAgent", "OptimizeAgent",
    "MainMarketAgent", "SubMarketAgent", "CopyAgent", "ClientAgent",
    "StrategyAgent", "ExperimentAgent", "PlannerAgent", "TelegramAgent",
    "DeployAgent", "OpenRouterAgent",
    "Orchestrator",
]
