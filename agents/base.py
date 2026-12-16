"""Base class and result type for V14 orchestrator agents."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentResult:
    """Outcome of a single agent turn."""

    agent: str
    ok: bool
    message: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
    changes: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.ok

    def as_dict(self) -> dict[str, Any]:
        return {"agent": self.agent, "ok": self.ok,
                "message": self.message, "detail": self.detail,
                "changes": self.changes}


class Agent:
    """Every specialist agent exposes a single ``turn(context)`` method.

    ``context`` is a shared dict carried through the orchestrator loop so
    agents can read each other's outputs (e.g. FixAgent reads TestAgent's
    failure list).
    """

    name: str = "agent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        raise NotImplementedError

    def log(self, context: dict[str, Any], message: str) -> None:
        context.setdefault("log", []).append(f"[{self.name}] {message}")
        print(f"[{self.name}] {message}")
