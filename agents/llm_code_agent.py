"""OpenRouterAgent: a real tool-using coding agent inside the orchestrator.

OpenRouter is reached through the OpenAI-compatible endpoint in ``BASE_URL``
(default https://openrouter.ai/api/v1) with ``OPENAI_API_KEY``. The agent gets
read/search/write/replace/compile/test tools, works only inside the repo, backs
up every file it touches, and rolls back if the final verification fails.

Opt-in: ``--llm-code`` on the orchestrator, or standalone:
    python3 -m agents.llm_code_agent --task "fix X" --model openrouter/auto
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]

# Vendored richer tool backend (agents/agent_tools.py). The orchestrator stays
# functional without it; V14_AGENT_TOOLS_DIR is only a fallback location.
AGENTS_DIR = Path(__file__).resolve().parent
TOOL_DIRS = [AGENTS_DIR]
_override = os.getenv("V14_AGENT_TOOLS_DIR", "").strip()
if _override:
    TOOL_DIRS.append(Path(_override).expanduser())
colibri_tools = None
for _tool_dir in TOOL_DIRS:
    if not _tool_dir.is_dir():
        continue
    _inserted = str(_tool_dir) not in sys.path
    if _inserted:
        sys.path.insert(0, str(_tool_dir))
    try:
        import agent_tools as colibri_tools  # type: ignore
        colibri_tools.WORKSPACE_DIR = str(ROOT)
        colibri_tools.SCREENSHOT_DIR = str(ROOT / "screenshots")
        break
    except Exception:  # noqa: BLE001 - try the next tool directory
        colibri_tools = None
        if _inserted:
            sys.path.remove(str(_tool_dir))
BASE_URL = os.getenv("BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
DEFAULT_MODEL = os.getenv("V14_CODE_MODEL", "@preset/free-to-paid")
DENY_PARTS = {".git", ".venv", ".venv-tui", ".venv-tui-local", "__pycache__",
              "node_modules"}
DENY_NAMES = {".env", ".env.testnet", "id_rsa_key", ".v14_github_token"}
MAX_FILE_CHARS = 60000
MAX_TOOL_RESULT = 40000


def _safe_path(rel: str) -> Path:
    raw = str(rel or "").strip()
    if not raw or raw.startswith(("/", "~")):
        raise ValueError("path must be repo-relative")
    path = (ROOT / raw).resolve()
    try:
        path.relative_to(ROOT.resolve())
    except ValueError:
        raise ValueError("path escapes the repository") from None
    if any(part in DENY_PARTS for part in path.parts):
        raise ValueError("path is in a denied directory")
    if path.name in DENY_NAMES:
        raise ValueError("path is a protected secret")
    return path


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT.resolve()))


def _site_paths() -> str:
    parts = []
    for venv in (".venv-tui", ".venv"):
        for site in (ROOT / venv / "lib").glob("python*/site-packages"):
            parts.append(str(site))
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


TOOLS = [
    {"type": "function", "function": {
        "name": "list_files", "description": "List repo files matching a glob.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "glob, e.g. agents/*.py"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": "Read a repo text file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start": {"type": "integer", "description": "1-based first line"},
            "end": {"type": "integer", "description": "inclusive last line"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "search_text", "description": "Regex search in repo files.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "glob": {"type": "string", "description": "default **/*.py"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "replace_in_file", "description": "Exact-once replacement in a file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "find": {"type": "string"},
            "replace": {"type": "string"}}, "required": ["path", "find", "replace"]}}},
    {"type": "function", "function": {
        "name": "write_file", "description": "Write a complete repo text file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "compile_files", "description": "Run py_compile on repo Python files.",
        "parameters": {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"}}},
            "required": ["paths"]}}},
    {"type": "function", "function": {
        "name": "run_tests", "description": "Run focused pytest targets.",
        "parameters": {"type": "object", "properties": {
            "targets": {"type": "array", "items": {"type": "string"}}},
            "required": ["targets"]}}},
    {"type": "function", "function": {
        "name": "git_diff_stat", "description": "Show current uncommitted diff stat.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "git_diff", "description": "Show the full uncommitted diff for repo files.",
        "parameters": {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"}}}}}},
    {"type": "function", "function": {
        "name": "git_status", "description": "Show git status porcelain output.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "execute_terminal",
        "description": "Run a shell command inside the repo. Destructive commands "
                       "return confirmation_required and are NOT run.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"},
            "cwd": {"type": "string", "description": "repo-relative directory"},
            "timeout": {"type": "integer"}}, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "patch_workspace_file",
        "description": "Atomic exact-text patch; rejects ambiguous matches.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "search_pattern": {"type": "string"},
            "replacement": {"type": "string"},
            "replace_all": {"type": "boolean"}},
            "required": ["path", "search_pattern", "replacement"]}}},
    {"type": "function", "function": {
        "name": "edit_workspace_lines",
        "description": "Atomically replace a 1-based inclusive line range.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"},
            "new_content": {"type": "string"}},
            "required": ["path", "start_line", "end_line", "new_content"]}}},
    {"type": "function", "function": {
        "name": "grep_workspace", "description": "Grep repo files with a glob filter.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "file_pattern": {"type": "string"},
            "max_results": {"type": "integer"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "find_workspace_files", "description": "Find repo files by glob.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"}, "path": {"type": "string"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "check_python_file", "description": "AST-check a Python file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "run_project_checks", "description": "Run repo syntax/checks.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "run_pytest", "description": "Run pytest on a repo target.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "args": {"type": "string"},
            "timeout": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "inspect_project", "description": "Summarize repo layout and entry points.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}}}},
]


COLIBRI_TOOL_NAMES = {
    "execute_terminal", "patch_workspace_file", "edit_workspace_lines",
    "grep_workspace", "find_workspace_files", "check_python_file",
    "run_project_checks", "run_pytest", "inspect_project",
}


class ToolBox:
    """Shared repo-scoped tool access any orchestrator agent can call.

    The toolbox is intentionally thin: the same guards, backup/rollback and
    verification used by OpenRouterAgent apply to every caller.
    """

    def __init__(self, agent: "OpenRouterAgent") -> None:
        self.agent = agent

    @property
    def names(self) -> list[str]:
        return [t["function"]["name"] for t in TOOLS]

    def call(self, name: str, args: dict[str, Any] | None = None) -> str:
        return self.agent._tool(name, args or {})


class OpenRouterAgent(Agent):
    name = "OpenRouterAgent"

    def __init__(self, model: str = DEFAULT_MODEL, max_steps: int = 10) -> None:
        self.model = model
        self.max_steps = max(1, int(max_steps))
        self.backups: dict[Path, bytes] = {}
        self.changed: set[str] = set()

    # ------------------------------------------------------------- model
    def _chat(self, messages: list[dict], tools: list[dict]) -> dict:
        payload = json.dumps({
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.2,
            "max_tokens": 4096,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{BASE_URL}/chat/completions", data=payload,
            headers={
                "Authorization": f"Bearer {API_KEY}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/playme213-dotcom/v14-apex-bot",
                "X-Title": "V14 Apex Bot Orchestrator",
                "User-Agent": "v14-orchestrator/1.0",
            })
        last_error = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:800]
                last_error = f"HTTP {exc.code}: {body}"
                if exc.code not in (429, 500, 502, 503, 504):
                    raise ValueError(last_error) from exc
                time.sleep(2 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(2 * (attempt + 1))
        raise ValueError(last_error or "OpenRouter request failed")

    # ------------------------------------------------------------- tools
    def _backup(self, path: Path) -> None:
        if path not in self.backups and path.is_file():
            self.backups[path] = path.read_bytes()

    def _tool(self, name: str, args: dict[str, Any]) -> str:
        try:
            if name == "list_files":
                pattern = str(args.get("pattern") or "*")
                rows = sorted(str(p.relative_to(ROOT)) for p in ROOT.glob(pattern)
                              if p.is_file() and not any(
                                  part in DENY_PARTS for part in p.parts)
                              and p.name not in DENY_NAMES)
                return "\n".join(rows[:400])
            if name == "read_file":
                path = _safe_path(args.get("path"))
                if not path.is_file():
                    return f"ERROR: no such file {_rel(path)}"
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                start = max(1, int(args.get("start") or 1))
                end = int(args.get("end") or min(len(lines), start + 600))
                body = "\n".join(f"{n:>5}: {line}" for n, line in
                                 enumerate(lines[start - 1:end], start))
                return body[:MAX_TOOL_RESULT]
            if name == "search_text":
                pattern = re.compile(str(args.get("pattern") or ""))
                glob = str(args.get("glob") or "**/*.py")
                hits = []
                for path in ROOT.glob(glob):
                    if not path.is_file() or any(
                            part in DENY_PARTS for part in path.parts) or \
                            path.name in DENY_NAMES:
                        continue
                    try:
                        text = path.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    for n, line in enumerate(text.splitlines(), 1):
                        if pattern.search(line):
                            hits.append(f"{path.relative_to(ROOT)}:{n}: {line[:240]}")
                            if len(hits) >= 120:
                                break
                    if len(hits) >= 120:
                        break
                return "\n".join(hits) or "no matches"
            if name == "replace_in_file":
                path = _safe_path(args.get("path"))
                find = str(args.get("find") or "")
                replace = str(args.get("replace") or "")
                if not find:
                    return "ERROR: find text is empty"
                text = path.read_text(encoding="utf-8")
                count = text.count(find)
                if count != 1:
                    return f"ERROR: find text occurs {count} times; need exactly 1"
                self._backup(path)
                path.write_text(text.replace(find, replace, 1), encoding="utf-8")
                self.changed.add(_rel(path))
                return f"OK replaced once in {_rel(path)}"
            if name == "write_file":
                path = _safe_path(args.get("path"))
                content = str(args.get("content") or "")
                if len(content) > MAX_FILE_CHARS:
                    return "ERROR: content too large"
                self._backup(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
                self.changed.add(_rel(path))
                return f"OK wrote {_rel(path)}"
            if name == "compile_files":
                bad = []
                for rel in args.get("paths") or []:
                    path = _safe_path(rel)
                    proc = subprocess.run(
                        [sys.executable, "-m", "py_compile", str(path)],
                        capture_output=True, text=True)
                    if proc.returncode != 0:
                        bad.append((rel, proc.stderr.strip()[:400]))
                return "OK compiled" if not bad else json.dumps(bad)
            if name == "run_tests":
                env = dict(os.environ)
                env["PYTHONPATH"] = _site_paths()
                targets = [str(t) for t in (args.get("targets") or [])]
                proc = subprocess.run(
                    [sys.executable, "-m", "pytest", "-q", *targets],
                    cwd=str(ROOT), env=env, capture_output=True, text=True,
                    timeout=300)
                tail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-25:]
                return f"exit={proc.returncode}\n" + "\n".join(tail)
            if name == "git_diff_stat":
                proc = subprocess.run(["git", "diff", "--stat"], cwd=str(ROOT),
                                      capture_output=True, text=True)
                return (proc.stdout or proc.stderr or "")[:4000]
            if name == "git_diff":
                paths = [str(p) for p in (args.get("paths") or [])]
                for rel in paths:
                    _safe_path(rel)
                cmd = ["git", "diff", "--"] + paths if paths else ["git", "diff"]
                proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True,
                                      text=True)
                return ((proc.stdout or "") + (proc.stderr or ""))[:MAX_TOOL_RESULT]
            if name == "git_status":
                proc = subprocess.run(["git", "status", "--porcelain"],
                                      cwd=str(ROOT), capture_output=True,
                                      text=True)
                return (proc.stdout or proc.stderr or "")[:8000]
            if name in COLIBRI_TOOL_NAMES:
                return self._colibri_tool(name, args)
            return f"ERROR: unknown tool {name}"
        except Exception as exc:  # noqa: BLE001 - report to model
            return f"ERROR: {type(exc).__name__}: {exc}"

    def _guard_repo_path(self, rel: Any) -> str:
        path = _safe_path(str(rel or "."))
        return str(path)

    def _guard_command(self, command: str) -> str | None:
        lowered = command.lower()
        for token in (".env", "id_rsa", "id_ed25519", ".v14_github_token",
                      "wallet", "vault", "secrets"):
            if token in lowered:
                return f"ERROR: command references protected target '{token}'"
        return None

    def _colibri_tool(self, name: str, args: dict[str, Any]) -> str:
        if colibri_tools is None:
            return "ERROR: richer agent_tools backend is unavailable"
        try:
            colibri_tools.WORKSPACE_DIR = str(ROOT)
            work = dict(args or {})
            if name == "execute_terminal":
                command = str(work.get("command") or "")
                denied = self._guard_command(command)
                if denied:
                    return denied
                work.pop("confirm", None)  # never auto-confirm a risky command
                work["confirm"] = False
                if work.get("cwd"):
                    work["cwd"] = self._guard_repo_path(work.get("cwd"))
            for key in ("path", "relative_path", "file"):
                if work.get(key):
                    self._guard_repo_path(work.get(key))
            edit_path = work.get("path")
            if name in ("patch_workspace_file", "edit_workspace_lines",
                        "write_workspace_file") and edit_path:
                target = _safe_path(str(edit_path))
                if target.is_file():
                    self._backup(target)
            canonical, target, result = colibri_tools.dispatch_tool_call(name, work)
            if name in ("patch_workspace_file", "edit_workspace_lines",
                        "write_workspace_file") and isinstance(result, dict):
                if result.get("status") == "success" and result.get("changed"):
                    self.changed.add(_rel(_safe_path(str(edit_path))))
            if not isinstance(result, dict):
                return str(result)[:MAX_TOOL_RESULT]
            return json.dumps(result, default=str)[:MAX_TOOL_RESULT]
        except Exception as exc:  # noqa: BLE001 - report to model
            return f"ERROR: {type(exc).__name__}: {exc}"

    def _rollback(self) -> None:
        for path, payload in self.backups.items():
            try:
                path.write_bytes(payload)
            except OSError:
                pass
        self.changed.clear()

    def _verify(self) -> tuple[bool, str]:
        py = [rel for rel in self.changed if rel.endswith(".py")]
        if py:
            bad = []
            for rel in py:
                proc = subprocess.run(
                    [sys.executable, "-m", "py_compile", str(ROOT / rel)],
                    capture_output=True, text=True)
                if proc.returncode != 0:
                    bad.append(f"{rel}: {proc.stderr.strip()[:300]}")
            if bad:
                return False, "compile failed:\n" + "\n".join(bad)
        targets = []
        if any(rel.startswith("agents/") for rel in self.changed):
            targets = ["tests/test_agents.py",
                       "tests/test_experiment_agent.py",
                       "tests/test_llm_code_agent.py"]
        if any("telegram" in rel for rel in self.changed):
            targets += ["tests/test_telegram_bot.py"]
        if any("slot_engine" in rel for rel in self.changed):
            targets += ["tests/test_sub_market_sleeves.py"]
        if not targets:
            return True, "compiled"
        env = dict(os.environ)
        env["PYTHONPATH"] = _site_paths()
        proc = subprocess.run([sys.executable, "-m", "pytest", "-q", *targets],
                              cwd=str(ROOT), env=env, capture_output=True,
                              text=True, timeout=300)
        if proc.returncode != 0:
            tail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()[-12:]
            return False, "tests failed:\n" + "\n".join(tail)
        return True, "tests passed"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        if not context.get("llm_code_enabled"):
            return AgentResult(self.name, True, "LLM coding disabled")
        if not API_KEY:
            return AgentResult(self.name, False, "OPENAI_API_KEY is not set")
        task = str(context.get("llm_task") or "").strip()
        if not task:
            plan = (context.get("planner") or {}).get("plan") or []
            task = ("Improve the V14 paper bot toward the 100% annual target using "
                    "small, testable changes. Planner actions: " + " | ".join(plan))
        system = (
            "You are a coding agent for the V14 Apex trading bot. You are in a "
            "PAPER/DRY_RUN-only repository. Make minimal, reversible changes with "
            "the tools. Never touch .env, keys, wallets, vaults, .git, or venvs. "
            "Do not weaken tests or safety gates. You have a small step budget: "
            "spend at most 2 steps reading/searching, then make one minimal edit "
            "and verify it. Prefer config/strategy fixes over large rewrites. "
            "If no safe change is possible, reply 'FINAL: no change'. "
            "When done, reply with 'FINAL:' plus a short summary and changed files."
        )
        context_snapshot = {
            "planner": context.get("planner"),
            "strategy_metrics": (context.get("strategy_study") or {}).get("metrics"),
            "failing_tests": context.get("failures") or [],
        }
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": task + "\n\nContext:\n" +
             json.dumps(context_snapshot, default=str)[:12000]},
        ]
        self.log(context, f"OpenRouter coding session model={self.model}")
        final = ""
        try:
            for step in range(self.max_steps):
                reply = self._chat(messages, TOOLS)
                message = (reply.get("choices") or [{}])[0].get("message") or {}
                calls = message.get("tool_calls") or []
                content = message.get("content") or ""
                if content:
                    messages.append({"role": "assistant", "content": content})
                if not calls:
                    final = str(content)
                    break
                for call in calls:
                    fn = (call.get("function") or {})
                    name = str(fn.get("name") or "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    result = self._tool(name, args)
                    first_line = (result.splitlines() or ["(no output)"])[0]
                    self.log(context, f"tool {name} -> {first_line[:120]}")
                    messages.append({
                        "role": "tool", "tool_call_id": str(call.get("id") or ""),
                        "content": result[:MAX_TOOL_RESULT],
                    })
                if step == self.max_steps - 1:
                    final = "step budget exhausted"
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            self._rollback()
            return AgentResult(self.name, False, f"OpenRouter error: {exc}",
                                detail={"changed": []})
        if not self.changed:
            if final and not final.startswith("step budget exhausted"):
                return AgentResult(self.name, True,
                                    "job completed with no code changes",
                                    detail={"final": final[:2000], "changed": []})
            return AgentResult(self.name, False,
                                "model made no code changes",
                                detail={"final": final[:2000]})
        ok, verification = self._verify()
        if not ok:
            self._rollback()
            return AgentResult(self.name, False,
                                f"changes rolled back: {verification[:500]}",
                                detail={"final": final[:2000], "changed": []})
        changes = sorted(self.changed)
        self.log(context, f"verified changes: {', '.join(changes)}")
        context["llm_code"] = {"changes": changes, "verification": verification}
        return AgentResult(self.name, True,
                            f"verified {len(changes)} file(s): {', '.join(changes)}",
                            detail={"changes": changes, "verification": verification,
                                    "final": final[:2000]}, changes=changes)


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenRouter coding agent")
    parser.add_argument("--task", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--max-steps", type=int, default=10)
    args = parser.parse_args()
    agent = OpenRouterAgent(model=args.model, max_steps=args.max_steps)
    result = agent.turn({"llm_code_enabled": True, "llm_task": args.task})
    print(json.dumps(result.as_dict(), indent=2, default=str))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
