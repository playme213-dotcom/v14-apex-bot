"""Focused tests for the OpenRouter tool-using coding agent (no live calls)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import agents.llm_code_agent as llm_mod
from agents import OpenRouterAgent
from agents.orchestrator import Orchestrator


def _reply(content="", calls=None):
    return {"choices": [{"message": {"content": content,
                                    "tool_calls": calls or []}}]}


def test_disabled_by_default():
    result = OpenRouterAgent().turn({})
    assert result.ok is True
    assert result.message == "LLM coding disabled"


def test_missing_api_key_fails_cleanly(monkeypatch):
    monkeypatch.setattr(llm_mod, "API_KEY", "")
    result = OpenRouterAgent().turn({"llm_code_enabled": True,
                                     "llm_task": "do work"})
    assert result.ok is False
    assert "OPENAI_API_KEY" in result.message


def test_protected_paths_are_denied(monkeypatch):
    monkeypatch.setattr(llm_mod, "API_KEY", "test-key")
    agent = OpenRouterAgent()
    for path in (".env", ".env.testnet", "id_rsa_key", ".git/config", "~/.ssh",
                 "../vultr_evil/x.py", "../../etc/passwd"):
        out = agent._tool("read_file", {"path": path})
        assert out.startswith("ERROR:")


def test_replace_requires_exactly_one_match(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_mod, "ROOT", tmp_path)
    target = tmp_path / "sample.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")
    agent = OpenRouterAgent()
    out = agent._tool("replace_in_file",
                      {"path": "sample.py", "find": "x = 1", "replace": "x = 2"})
    assert "occurs 2 times" in out
    out = agent._tool("replace_in_file",
                      {"path": "sample.py", "find": "x = 1\nx = 1",
                       "replace": "x = 2\nx = 2"})
    assert out.startswith("OK")
    assert target.read_text(encoding="utf-8") == "x = 2\nx = 2\n"


def test_failed_verification_rolls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_mod, "ROOT", tmp_path)
    target = tmp_path / "keep.py"
    target.write_text("original\n", encoding="utf-8")
    monkeypatch.setattr(llm_mod, "API_KEY", "test-key")
    agent = OpenRouterAgent(max_steps=2)
    replies = [
        _reply(calls=[{
            "id": "1", "type": "function",
            "function": {"name": "write_file",
                         "arguments": json.dumps(
                             {"path": "keep.py", "content": "broken\n"})}}]),
        _reply(content="FINAL: done"),
    ]
    monkeypatch.setattr(agent, "_chat", lambda messages, tools: replies.pop(0))
    monkeypatch.setattr(agent, "_verify", lambda: (False, "tests failed"))
    result = agent.turn({"llm_code_enabled": True, "llm_task": "edit"})
    assert result.ok is False
    assert "rolled back" in result.message
    assert target.read_text(encoding="utf-8") == "original\n"


def test_turn_applies_tool_call_and_verifies(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_mod, "ROOT", tmp_path)
    monkeypatch.setattr(llm_mod, "API_KEY", "test-key")
    agent = OpenRouterAgent(max_steps=3)
    replies = [
        _reply(calls=[{
            "id": "1", "type": "function",
            "function": {"name": "write_file",
                         "arguments": json.dumps(
                             {"path": "new.py", "content": "VALUE = 2\n"})}}]),
        _reply(content="FINAL: wrote new.py"),
    ]
    monkeypatch.setattr(agent, "_chat", lambda messages, tools: replies.pop(0))
    monkeypatch.setattr(agent, "_verify", lambda: (True, "tests passed"))
    context = {"llm_code_enabled": True, "llm_task": "add file"}
    result = agent.turn(context)
    assert result.ok is True
    assert result.changes == ["new.py"]
    assert (tmp_path / "new.py").read_text(encoding="utf-8") == "VALUE = 2\n"
    assert context["llm_code"]["changes"] == ["new.py"]


def test_no_edits_is_reported_not_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_mod, "ROOT", tmp_path)
    monkeypatch.setattr(llm_mod, "API_KEY", "test-key")
    agent = OpenRouterAgent(max_steps=2)
    monkeypatch.setattr(agent, "_chat", lambda m, t: _reply(content="FINAL: no-op"))
    result = agent.turn({"llm_code_enabled": True, "llm_task": "inspect"})
    assert result.ok is True
    assert "no code changes" in result.message


def test_orchestrator_wires_agent_and_defaults_off():
    loop = Orchestrator(llm_code_enabled=False)
    assert loop.llm_code_agent.name == "OpenRouterAgent"
    assert loop.llm_code_agent.model == llm_mod.DEFAULT_MODEL
    assert loop.llm_code_enabled is False


def test_colibri_tools_load_when_available():
    if llm_mod.colibri_tools is None:
        pytest.skip("colibri agent_tools not installed")
    backend = Path(llm_mod.colibri_tools.__file__).resolve().parent
    assert backend == Path(llm_mod.__file__).resolve().parent
    agent = OpenRouterAgent()
    assert "success" in agent._colibri_tool(
        "check_python_file", {"path": "agents/llm_code_agent.py"})


def test_colibri_shell_runs_safe_command():
    if llm_mod.colibri_tools is None:
        pytest.skip("colibri agent_tools not installed")
    agent = OpenRouterAgent()
    out = agent._colibri_tool("execute_terminal", {"command": "git status --porcelain"})
    assert '"status": "success"' in out


def test_colibri_shell_rejects_secret_and_risky_commands():
    if llm_mod.colibri_tools is None:
        pytest.skip("colibri agent_tools not installed")
    agent = OpenRouterAgent()
    assert agent._colibri_tool(
        "execute_terminal", {"command": "cat .env"}).startswith("ERROR")
    out = agent._colibri_tool("execute_terminal", {"command": "rm -rf agents"})
    assert "confirmation_required" in out


def test_colibri_patch_tracks_change_and_rolls_back(tmp_path, monkeypatch):
    if llm_mod.colibri_tools is None:
        pytest.skip("colibri agent_tools not installed")
    monkeypatch.setattr(llm_mod, "ROOT", tmp_path)
    monkeypatch.setattr(llm_mod, "API_KEY", "test-key")
    target = tmp_path / "mod.py"
    target.write_text("A = 1\n", encoding="utf-8")
    agent = OpenRouterAgent(max_steps=2)
    replies = [
        _reply(calls=[{
            "id": "1", "type": "function",
            "function": {"name": "patch_workspace_file",
                         "arguments": json.dumps(
                             {"path": "mod.py", "search_pattern": "A = 1",
                              "replacement": "A = 2"})}}]),
        _reply(content="FINAL: patched"),
    ]
    monkeypatch.setattr(agent, "_chat", lambda messages, tools: replies.pop(0))
    monkeypatch.setattr(agent, "_verify", lambda: (False, "tests failed"))
    result = agent.turn({"llm_code_enabled": True, "llm_task": "patch"})
    assert result.ok is False
    assert target.read_text(encoding="utf-8") == "A = 1\n"


def test_empty_tool_output_does_not_crash_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_mod, "ROOT", tmp_path)
    monkeypatch.setattr(llm_mod, "API_KEY", "test-key")
    agent = OpenRouterAgent(max_steps=2)
    replies = [
        _reply(calls=[{
            "id": "1", "type": "function",
            "function": {"name": "git_diff",
                         "arguments": json.dumps({"paths": []})}}]),
        _reply(content="FINAL: inspected"),
    ]
    monkeypatch.setattr(agent, "_chat", lambda messages, tools: replies.pop(0))
    result = agent.turn({"llm_code_enabled": True, "llm_task": "inspect"})
    assert result.ok is True
    assert "no code changes" in result.message


def test_shared_toolbox_is_available_to_every_agent():
    loop = Orchestrator()
    assert "read_file" in loop.toolbox.names
    out = loop.toolbox.call("read_file", {"path": "VERSION"})
    assert "v14." in out
    assert loop.toolbox.call("read_file", {"path": ".env"}).startswith("ERROR")


def test_llm_gate_only_runs_on_concrete_tasks():
    loop = Orchestrator()
    assert loop._llm_gate({}) == (False, "no failing test or planner action")
    run, reason = loop._llm_gate({"planner": {"plan": ["cut fee drag"]}})
    assert run is True and "planner action" in reason
    run, reason = loop._llm_gate({"failures": [{"test": "x"}]})
    assert run is True and "failing test" in reason
    fixed = Orchestrator(llm_task="tighten risk")
    assert fixed._llm_gate({}) == (True, "operator task")


def test_llm_job_is_action_first():
    loop = Orchestrator()
    job = loop._llm_job({"planner": {"plan": ["cut fee drag"]},
                         "strategy_study": {"metrics": {"fee_inclusive_pf": -0.8}}})
    assert "Implement exactly this one planner action now: cut fee drag" in job
    assert "at most 2 relevant files" in job
