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


def test_strategy_ledger_uses_newest_run_and_sorts_worst_first(tmp_path, monkeypatch):
    csv_path = tmp_path / "trade_data.csv"
    csv_path.write_text(
        "timestamp,strategy,pnl_usd,fees_usd,run_id\n"
        "10,OLD,1000.0,1.0,run_old\n"
        "20,X,2.0,0.5,run_new\n"
        "21,X,-2.0,0.5,run_new\n"
        "20,Y,5.0,0.1,run_new\n"
        "22,Y,1.0,0.1,run_new\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(strategy_mod, "TRADE_DATA", csv_path)

    ledger = strategy_mod.strategy_ledger()
    assert [row["strategy"] for row in ledger] == ["X", "Y"]
    worst, best = ledger
    assert worst["trades"] == 2
    assert worst["net_pnl"] == pytest.approx(0.0)
    assert worst["fees"] == pytest.approx(1.0)
    assert worst["win_rate_pct"] == pytest.approx(50.0)
    assert worst["losing_trades"] == 1
    assert worst["max_drawdown_usdt"] == pytest.approx(2.0)
    assert best["net_pnl"] == pytest.approx(6.0)
    assert best["win_rate_pct"] == pytest.approx(100.0)
    assert best["losing_trades"] == 0
    assert best["max_drawdown_usdt"] == pytest.approx(0.0)


def test_strategy_ledger_missing_csv_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_mod, "TRADE_DATA", tmp_path / "absent.csv")
    assert strategy_mod.strategy_ledger() == []


def test_strategy_study_ignores_codex_probe_summaries(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_mod, "RESULTS", tmp_path)
    monkeypatch.setattr(strategy_mod, "STUDY", tmp_path / "study.json")
    monkeypatch.setattr(strategy_mod, "POOL", tmp_path / "pool")
    monkeypatch.setattr(strategy_mod, "ROOT", tmp_path)
    monkeypatch.setattr(strategy_mod, "TRADE_DATA", tmp_path / "absent.csv")
    real = {
        "start": "2025-01-01T00:00:00+00:00",
        "end": "2026-01-01T01:00:00+00:00",
        "start_equity": 1000.0, "end_equity": 1030.0, "return_pct": 3.0,
        "closed_trades": 100, "win_rate_pct": 61.0, "profit_factor": 1.4,
        "max_drawdown_pct": 5.0, "gross_pnl": 12.0, "fees_paid": 10.0,
    }
    (tmp_path / "offline_summary_real.json").write_text(
        json.dumps(real), encoding="utf-8")
    (tmp_path / "offline_summary_codex_probe.json").write_text(
        json.dumps({"start_equity": 1.0, "end_equity": 1.0,
                    "closed_trades": 0}), encoding="utf-8")
    StrategyAgent().turn({})
    study = json.loads((tmp_path / "study.json").read_text(encoding="utf-8"))
    assert study["source"].endswith("offline_summary_real.json")


def test_strategy_ledger_can_pin_a_run_id(tmp_path, monkeypatch):
    csv_path = tmp_path / "trade_data.csv"
    csv_path.write_text(
        "timestamp,strategy,pnl_usd,fees_usd,run_id\n"
        "10,OLD,1.0,0.1,run_old\n"
        "30,NEW,2.0,0.1,run_new\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(strategy_mod, "TRADE_DATA", csv_path)
    rows = strategy_mod.strategy_ledger(run_id="run_old")
    assert [row["strategy"] for row in rows] == ["OLD"]
    assert rows[0]["net_pnl"] == pytest.approx(1.0)
    # Unknown run falls back to the newest timestamp instead of going empty.
    rows = strategy_mod.strategy_ledger(run_id="missing")
    assert [row["strategy"] for row in rows] == ["NEW"]


def test_strategy_study_includes_ledger_strategies(tmp_path, monkeypatch):
    monkeypatch.setattr(strategy_mod, "RESULTS", tmp_path)
    monkeypatch.setattr(strategy_mod, "STUDY", tmp_path / "study.json")
    monkeypatch.setattr(strategy_mod, "POOL", tmp_path / "pool")
    monkeypatch.setattr(strategy_mod, "ROOT", tmp_path)
    monkeypatch.setattr(strategy_mod, "TRADE_DATA", tmp_path / "trade_data.csv")
    (tmp_path / "trade_data.csv").write_text(
        "timestamp,strategy,pnl_usd,fees_usd,run_id\n"
        "20,X,2.0,0.5,run_new\n"
        "21,X,-2.0,0.5,run_new\n"
        "20,Y,5.0,0.1,run_new\n",
        encoding="utf-8",
    )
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
    (tmp_path / "offline_summary_run_new.json").write_text(
        json.dumps(payload), encoding="utf-8")
    StrategyAgent().turn({})
    study = json.loads((tmp_path / "study.json").read_text(encoding="utf-8"))
    assert [row["strategy"] for row in study["ledger_strategies"]] == ["X", "Y"]
    # Existing fields are untouched by the advisory ledger.
    assert study["metrics"]["profit_factor"] == pytest.approx(1.4)
