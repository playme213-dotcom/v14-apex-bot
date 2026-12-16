"""Unit tests for the job-named orchestrator agents."""
from __future__ import annotations

import json

import pytest

from agents import PlannerAgent, StrategyAgent
import agents.planner_agent as planner_mod
import agents.strategy_agent as strategy_mod


def _write_summary(tmp_path, start_equity, end_equity):
    payload = {
        "start": "2025-01-01T00:00:00+00:00",
        "end": "2026-01-01T01:00:00+00:00",
        "start_equity": start_equity,
        "end_equity": end_equity,
        "return_pct": 100.0 * (end_equity / start_equity - 1.0),
        "closed_trades": 100,
        "win_rate_pct": 60.0,
        "profit_factor": 1.4,
        "max_drawdown_pct": 5.0,
    }
    (tmp_path / "offline_summary_test.json").write_text(
        json.dumps(payload), encoding="utf-8")


def test_planner_target_is_percent_and_blocks_below_100(tmp_path, monkeypatch):
    monkeypatch.setattr(planner_mod, "RESULTS", tmp_path)
    monkeypatch.setattr(planner_mod, "PLAN", tmp_path / "plan.json")
    _write_summary(tmp_path, 1000.0, 1500.0)
    context = {"target_annual_return_pct": 100.0,
               "strategy_study": {"metrics": {"return_pct": 50.0,
                                             "profit_factor": 1.4,
                                             "win_rate_pct": 60.0,
                                             "max_drawdown_pct": 5.0}}}
    result = PlannerAgent().turn(context)
    assert result.ok is False
    assert context["planner"]["annual"]["annual_return_pct"] == pytest.approx(50.0, abs=0.1)
    assert (tmp_path / "plan.json").is_file()


def test_planner_meets_100_percent_target(tmp_path, monkeypatch):
    monkeypatch.setattr(planner_mod, "RESULTS", tmp_path)
    monkeypatch.setattr(planner_mod, "PLAN", tmp_path / "plan.json")
    _write_summary(tmp_path, 1000.0, 2500.0)
    context = {"target_annual_return_pct": 100.0, "strategy_study": {}}
    result = PlannerAgent().turn(context)
    assert result.ok is True
    assert context["planner"]["annual"]["annual_return_pct"] == pytest.approx(150.0, abs=0.1)


def test_monitor_status_payload_reports_target():
    from agents.monitor import status_payload

    payload = status_payload()
    assert payload["target_annual_return_pct"] == 100.0
    assert "annual_return_pct" in payload
    assert "active_model" in payload
    assert "llm_enabled" in payload
    assert isinstance(payload["log_lines"], list)


def test_strategy_study_exposes_fee_inclusive_pf(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_mod, "RESULTS", tmp_path)
    monkeypatch.setattr(strategy_mod, "STUDY", tmp_path / "study.json")
    monkeypatch.setattr(strategy_mod, "POOL", tmp_path / "pool")
    monkeypatch.setattr(strategy_mod, "ROOT", tmp_path)
    payload = {
        "start": "2025-01-01T00:00:00+00:00",
        "end": "2026-01-01T01:00:00+00:00",
        "start_equity": 1000.0,
        "end_equity": 1030.0,
        "return_pct": 3.0,
        "closed_trades": 100,
        "win_rate_pct": 61.0,
        "profit_factor": 1.4,
        "max_drawdown_pct": 5.0,
        "gross_pnl": 12.0,
        "fees_paid": 10.0,
    }
    (tmp_path / "offline_summary_test.json").write_text(
        json.dumps(payload), encoding="utf-8")
    StrategyAgent().turn({})
    study = json.loads((tmp_path / "study.json").read_text(encoding="utf-8"))
    fee = study["fee_inclusive"]
    assert fee["net_pnl"] == pytest.approx(2.0)
    assert fee["fee_inclusive_pf"] == pytest.approx(0.2)
    # The broker-reported PF is preserved, not silently overwritten.
    assert fee["reported_profit_factor"] == pytest.approx(1.4)
    assert study["metrics"]["profit_factor"] == pytest.approx(1.4)
    assert "proxy" in fee["definition"]


def test_planner_blocks_and_records_negative_fee_inclusive_pf(tmp_path, monkeypatch):
    monkeypatch.setattr(planner_mod, "RESULTS", tmp_path)
    monkeypatch.setattr(planner_mod, "PLAN", tmp_path / "plan.json")
    payload = {
        "start": "2025-01-01T00:00:00+00:00",
        "end": "2026-01-01T01:00:00+00:00",
        "start_equity": 1000.0,
        "end_equity": 2500.0,
        "return_pct": 150.0,
        "closed_trades": 100,
        "win_rate_pct": 60.0,
        "profit_factor": 2.0,
        "max_drawdown_pct": 5.0,
        "gross_pnl": 5.0,
        "fees_paid": 10.0,
    }
    (tmp_path / "offline_summary_test.json").write_text(
        json.dumps(payload), encoding="utf-8")
    context = {"target_annual_return_pct": 100.0, "strategy_study": {}}
    result = PlannerAgent().turn(context)
    assert result.ok is False  # fee-inclusive edge is negative
    record = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert record["fee_inclusive"]["fee_inclusive_pf"] == pytest.approx(-0.5)
    assert record["fee_inclusive_blocked"] is True
    assert record["metrics"]["fee_inclusive_pf"] == pytest.approx(-0.5)
