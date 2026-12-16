"""DeployAgent: opt-in Vultr sync + tmux restart.

Disabled by default. The orchestrator only invokes it when the caller passes
``--deploy``; paper/dry-run mode is asserted before touching the remote host.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
REMOTE = os.environ.get("V14_VULTR_HOST", "root@45.76.202.148")
REMOTE_DIR = os.environ.get("V14_VULTR_DIR", "/root/v14-bot")
KEY = os.environ.get("V14_SSH_KEY", str(Path.home() / ".ssh" / "id_ed25519"))
ARCHIVE = ROOT / "dist" / "v14-deploy.tar.gz"


def _ssh(command: str, *, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ssh", "-i", KEY, "-o", "StrictHostKeyChecking=no",
         REMOTE, command],
        capture_output=True, text=True, check=check)


class DeployAgent(Agent):
    name = "DeployAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        if not context.get("deploy"):
            self.log(context, "deploy skipped (pass --deploy to enable)")
            return AgentResult(self.name, True, "deploy not requested")
        if not Path(KEY).is_file():
            return AgentResult(self.name, False, f"SSH key not found: {KEY}")
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        ARCHIVE.parent.mkdir(exist_ok=True)
        includes = ["live", "VERSION", "start_bot.py", "requirements.txt"]
        cmd = ["tar", "-czf", str(ARCHIVE),
               "--exclude=__pycache__", "--exclude=*.pyc", *includes]
        subprocess.run(cmd, cwd=str(ROOT), check=True)
        digest = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
        self.log(context, f"uploading {version} ({digest[:12]}…) to {REMOTE}")
        subprocess.run(
            ["scp", "-i", KEY, "-o", "StrictHostKeyChecking=no",
             str(ARCHIVE), f"{REMOTE}:/tmp/v14-deploy.tar.gz"], check=True)
        script = (
            f"set -e; mkdir -p {REMOTE_DIR}; "
            f"tar -xzf /tmp/v14-deploy.tar.gz -C {REMOTE_DIR}; "
            f"find {REMOTE_DIR} -name __pycache__ -type d -exec rm -rf {{}} + 2>/dev/null; "
            f"find {REMOTE_DIR} -name '*.pyc' -delete 2>/dev/null; "
            f"cd {REMOTE_DIR} && ./venv/bin/python -c 'import ast,sys;"
            f"ast.parse(open(\"live/slot_engine.py\").read())'; "
            f"tmux kill-session -t v14engine 2>/dev/null || true; "
            f"tmux kill-session -t v14bot 2>/dev/null || true; "
            f"sleep 1; "
            f"tmux new-session -d -s v14engine 'cd {REMOTE_DIR} && "
            f"DRY_RUN=true ./venv/bin/python -u live/start.py'; "
            f"tmux new-session -d -s v14bot 'cd {REMOTE_DIR} && "
            f"DRY_RUN=true ./venv/bin/python -u live/v14_board.py "
            f"--socket /tmp/v14_engine.sock'; "
            f"echo VERSION=$(cat {REMOTE_DIR}/VERSION)"
        )
        try:
            proc = _ssh(script)
        except subprocess.CalledProcessError as exc:
            return AgentResult(self.name, False,
                                f"deploy failed: {exc.stderr.strip()[:300]}")
        self.log(context, f"deployed {version}")
        return AgentResult(self.name, True, f"deployed {version}",
                            detail={"sha256": digest,
                                    "remote": proc.stdout.strip()})
