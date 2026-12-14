#!/usr/bin/env python3
"""Launch the V14 Textual board.

The board is read-only except for explicit operator actions (close slot or
close broker). It talks to the engine over /tmp/v14_engine.sock and never
imports the trading loop, so closing the board cannot stop trading.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def _install(venv: Path) -> int:
    print(f"Creating board environment: {venv}")
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    pip = venv / "bin" / "pip"
    result = subprocess.run(
        [str(pip), "install", "-r", str(ROOT / "requirements-tui.txt")])
    if result.returncode != 0:
        print("\nInstall failed. Check network/proxy access to PyPI, then rerun:\n"
              f"  {venv / 'bin' / 'python'} -m pip install -r "
              f"{ROOT / 'requirements-tui.txt'}\n", file=sys.stderr)
        return result.returncode
    print("\nInstalled. Launch the board with:\n")
    print(f"  {venv / 'bin' / 'python'} {ROOT / 'v14_board.py'}\n")
    print("The trading bot uses this same interpreter; the Board remains fail-open.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="V14 Textual trading board")
    parser.add_argument("--install", action="store_true",
                        help="create the selected venv and install Textual there")
    parser.add_argument("--venv", default=str(ROOT / ".venv-tui"))
    parser.add_argument("--socket", default="/tmp/v14_engine.sock")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--layout", choices=("compact", "grid"), default="compact")
    args, remainder = parser.parse_known_args(argv)
    if args.install:
        return _install(Path(args.venv))
    try:
        from live.tui.app import main as board_main
    except ModuleNotFoundError as exc:
        if exc.name and (exc.name == "textual" or exc.name.startswith("textual.")):
            print(
                "Textual is not installed.\n\n"
                "Install the Board into the bot's single runtime:\n"
                "  /root/v14-bot/venv/bin/pip install -r requirements-tui.txt\n"
                "  /root/v14-bot/venv/bin/python v14_board.py\n\n"
                "For a headless terminal, use the ANSI fallback:\n"
                "  V14_ANSI_CONSOLE=1 python start_bot.py",
                file=sys.stderr,
            )
            return 2
        raise
    return board_main(["--socket", args.socket, "--interval", str(args.interval),
                       "--layout", args.layout,
                       *remainder])


if __name__ == "__main__":
    raise SystemExit(main())
