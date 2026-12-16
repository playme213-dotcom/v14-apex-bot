"""Focused tests for ExperimentAgent (no real backtest is executed)."""
from __future__ import annotations

import json

import pytest

import agents.experiment_agent as experiment_mod
from agents import ExperimentAgent


class _Proc:
    returncode = 0
    stdout = ""
    stderr = ""


def _fake_run_factory(summary_payload):
    """Stand-in for subprocess.run that writes the expected summary file."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        run_id = cmd[cmd.index("--run-id") + 1]
        path = experiment_mod.RESULTS / f"offline_summary_{run_id}.json"
        path.write_text(json.dumps(summary_payload), encoding="utf-8")
        return _Proc()

    fake_run.calls = calls
    return fake_run


@pytest.fixture()
def selection(tmp_path, monkeypatch):
    pool = tmp_path / "pool"
    results = tmp_path / "results"
    pool.mkdir()
    results.mkdir()
    (pool / "selection.json").write_text(json.dumps({
        "schema": "vultr.strategy_selection.v1",
        "enabled": ["SR_EMA_15M", "SR_SWING_4H"],
    }), encoding="utf-8")
    monkeypatch.setattr(experiment_mod, "POOL", pool)
    monkeypatch.setattr(experiment_mod, "RESULTS", results)
    monkeypatch.setattr(experiment_mod, "REPORT", results / "experiment_latest.json")
    return pool, results


def test_disabled_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment_mod, "REPORT", tmp_path / "experiment_latest.json")
    called = []
    monkeypatch.setattr(experiment_mod.subprocess, "run",
                        lambda *a, **k: called.append(a) or _Proc())
    result = ExperimentAgent().turn({})
    assert result.ok is True
    assert result.detail == {"enabled": False}
    assert called == []
    assert not (tmp_path / "experiment_latest.json").exists()


def test_fee_inclusive_score():
    metrics = experiment_mod.score_summary({
        "gross_pnl": 10.0, "fees_paid": 4.0, "profit_factor": 2.0,
    })
    assert metrics["net_pnl"] == pytest.approx(6.0)
    # gross loss = 10/(2-1)=10, gross profit=20, net=16, net PF=1.6
    assert metrics["fee_inclusive_profit_factor"] == pytest.approx(1.6)
    assert metrics["profit_factor"] == pytest.approx(2.0)


def test_fee_drag_can_zero_the_net_pf():
    metrics = experiment_mod.score_summary({
        "gross_pnl": 1.0, "fees_paid": 5.0, "profit_factor": 1.2,
    })
    assert metrics["net_pnl"] < 0
    # net PF < 1 means fees make the edge a net loser even at PF 1.2
    assert metrics["fee_inclusive_profit_factor"] == pytest.approx(0.2)


def test_enabled_runs_each_candidate_and_writes_report(selection, monkeypatch):
    pool, results = selection
    fake = _fake_run_factory({
        "closed_trades": 80, "win_rate_pct": 62.0, "return_pct": 4.0,
        "max_drawdown_pct": 7.0, "gross_pnl": 10.0, "fees_paid": 4.0,
        "profit_factor": 2.0,
    })
    monkeypatch.setattr(experiment_mod.subprocess, "run", fake)
    context = {"experiments_enabled": True, "experiment_timeout": 5}
    result = ExperimentAgent().turn(context)
    assert result.ok is True
    assert len(fake.calls) == 2
    for cmd in fake.calls:
        assert "--strategy" in cmd and "--run-id" in cmd
        assert "--start-index" in cmd and "--max-bars" in cmd
        assert cmd[cmd.index("--max-bars") + 1] == "0"
    report = json.loads((results / "experiment_latest.json").read_text())
    assert report["candidates"] == ["SR_EMA_15M", "SR_SWING_4H"]
    assert len(report["rows"]) == 2
    assert all(row["ok"] for row in report["rows"])
    assert all(row["eligible"] for row in report["rows"])
    assert context["experiment"]["rows"][0]["metrics"]["fee_inclusive_profit_factor"] == 1.6
    assert any("Keep:" in line for line in report["recommendations"])


def test_timeout_is_recorded_and_loop_survives(selection, monkeypatch):
    pool, results = selection

    def boom(cmd, **kwargs):
        raise experiment_mod.subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(experiment_mod.subprocess, "run", boom)
    context = {"experiments_enabled": True, "experiment_timeout": 1}
    result = ExperimentAgent().turn(context)
    assert result.ok is False
    report = json.loads((results / "experiment_latest.json").read_text())
    assert len(report["rows"]) == 2
    assert all(not row["ok"] for row in report["rows"])
    assert all("timed out" in row["error"] for row in report["rows"])
