"""CLI: python3 -m agents [--deploy] [--max-rounds N] [--tests ...]."""
from __future__ import annotations

import argparse
import json

from .orchestrator import Orchestrator


def main() -> int:
    parser = argparse.ArgumentParser(description="V14 multi-agent orchestrator")
    parser.add_argument("--deploy", action="store_true",
                        help="sync + restart Vultr after a green suite")
    parser.add_argument("--max-rounds", type=int, default=4)
    parser.add_argument("--target-annual-return", type=float, default=100.0,
                        help="stop once annualised return reaches this percent")
    parser.add_argument("--max-cycles", type=int, default=0,
                        help="outer cycles; 0 = run until the target is met")
    parser.add_argument("--cycle-sleep", type=float, default=30.0,
                        help="seconds between outer cycles")
    parser.add_argument("--tests", nargs="*", default=None,
                        help="pytest targets (default: tests/ testfiles/test_updater.py)")
    parser.add_argument("--experiments", action="store_true",
                        help="opt-in ExperimentAgent offline replays")
    parser.add_argument("--experiment-timeout", type=float, default=900.0,
                        help="per-strategy backtest timeout in seconds")
    parser.add_argument("--llm-code", action="store_true",
                        help="enable the OpenRouter coding agent (costs tokens)")
    parser.add_argument("--llm-model", default=None,
                        help="OpenRouter model or @preset/slug")
    parser.add_argument("--llm-max-steps", type=int, default=10,
                        help="tool-call budget per LLM coding job")
    parser.add_argument("--llm-task", default="",
                        help="fixed coding job; empty = auto from planner")
    parser.add_argument("--llm-every", type=int, default=1,
                        help="run the LLM coding job every N green cycles")
    parser.add_argument("--json", action="store_true", help="emit JSON report")
    args = parser.parse_args()

    report = Orchestrator(deploy=args.deploy,
                          max_rounds=args.max_rounds,
                          test_targets=args.tests,
                          target_annual_return_pct=args.target_annual_return,
                          max_cycles=args.max_cycles,
                          cycle_sleep=args.cycle_sleep,
                          experiments_enabled=args.experiments,
                          experiment_timeout=args.experiment_timeout,
                          llm_code_enabled=args.llm_code,
                          llm_model=args.llm_model,
                          llm_max_steps=args.llm_max_steps,
                          llm_task=args.llm_task,
                          llm_every_cycles=args.llm_every).run()
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print("\n--- agent log ---")
        for line in report["context"].get("log", []):
            print(line)
        print(f"\ngreen={report['green']} "
              f"target_met={report.get('satisfied', False)} "
              f"cycles={len(report.get('cycles') or [])}")
    return 0 if report.get("ok", report["green"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
