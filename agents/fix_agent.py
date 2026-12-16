"""FixAgent: deterministic repairs that unblock the suite.

Covers the recurring, mechanical failures:
  * stale embedded ``FILES`` hashes in ``live/updater.py``
  * stale ``live/MANIFEST.sha256``
  * stray ``__pycache__`` / ``.pyc`` artefacts
  * byte-compiling edited sources before deploy
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]
UPDATER = ROOT / "live" / "updater.py"
MANIFEST = ROOT / "live" / "MANIFEST.sha256"
FILES_RE = re.compile(r"FILES: dict\[str, str\] = \{(.*?)\n\}", re.S)
HASH_RE = re.compile(r"^(\s*)'([^']+)':\s*'([0-9a-f]{64})',?\s*$")


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sync_manifest() -> list[str]:
    """Rewrite embedded hashes + MANIFEST.sha256 from the working tree."""
    text = UPDATER.read_text(encoding="utf-8")
    match = FILES_RE.search(text)
    if not match:
        return []
    changes: list[str] = []
    lines = []
    for line in match.group(1).splitlines():
        m = HASH_RE.match(line)
        if not m:
            lines.append(line)
            continue
        indent, name, old = m.groups()
        path = ROOT / name
        if not path.is_file():
            lines.append(line)
            continue
        new = _sha(path)
        if new != old:
            changes.append(name)
        lines.append(f"{indent}'{name}': '{new}',")
    if changes:
        rebuilt = "FILES: dict[str, str] = {\n" + "\n".join(lines) + "\n}"
        UPDATER.write_text(text[:match.start()] + rebuilt + text[match.end():],
                           encoding="utf-8")
    # Regenerate MANIFEST from the fresh embedded block.
    entries = []
    for line in lines:
        m = HASH_RE.match(line)
        if m:
            entries.append(f"{m.group(3)}  {m.group(2)}")
    if entries:
        MANIFEST.write_text("\n".join(sorted(entries)) + "\n", encoding="utf-8")
    return changes


def clear_pycache() -> int:
    removed = 0
    for d in ROOT.rglob("__pycache__"):
        if ".venv" in d.parts or "site-packages" in d.parts:
            continue
        for p in d.rglob("*"):
            try:
                p.unlink()
            except OSError:
                pass
        try:
            d.rmdir()
            removed += 1
        except OSError:
            pass
    for p in ROOT.rglob("*.pyc"):
        if ".venv" in p.parts:
            continue
        try:
            p.unlink()
        except OSError:
            pass
    return removed


def compile_python(paths: list[str]) -> list[str]:
    bad = []
    for name in paths:
        p = ROOT / name
        if not p.is_file():
            continue
        proc = subprocess.run([sys.executable, "-m", "py_compile", str(p)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            bad.append(name)
    return bad


class FixAgent(Agent):
    name = "FixAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        changes: list[str] = []
        drifted = sync_manifest()
        if drifted:
            changes.append(f"refreshed manifest hashes: {', '.join(drifted)}")
        removed = clear_pycache()
        if removed:
            changes.append(f"cleared {removed} __pycache__ dirs")
        edited = context.get("edited_files") or []
        bad = compile_python(edited) if edited else []
        if bad:
            return AgentResult(
                self.name, False, f"py_compile failed: {', '.join(bad)}",
                changes=changes, detail={"compile_errors": bad})
        self.log(context, "; ".join(changes) if changes else "no mechanical fixes needed")
        context["fix_changes"] = changes
        return AgentResult(self.name, True, "applied deterministic repairs",
                            changes=changes)
