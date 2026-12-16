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
    parser.add_argument("--tests", nargs="*", default=None,
                        help="pytest targets (default: tests/ testfiles/test_updater.py)")
    parser.add_argument("--json", action="store_true", help="emit JSON report")
    args = parser.parse_args()

    report = Orchestrator(deploy=args.deploy,
                          max_rounds=args.max_rounds,
                          test_targets=args.tests).run()
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print("\n--- agent log ---")
        for line in report["context"].get("log", []):
            print(line)
        print(f"\ngreen={report['green']} ok={report.get('ok', False)}")
    return 0 if report.get("ok", report["green"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
