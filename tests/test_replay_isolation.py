"""Offline audits must not write their Governor into the live state."""

import os
from pathlib import Path
from types import SimpleNamespace

import slot_engine_offline_testing as runner


def test_isolated_governor_state(monkeypatch, tmp_path):
    monkeypatch.delenv("V14_GOVERNOR_STATE_PATH", raising=False)
    legacy = tmp_path / "live_governor.json"
    legacy.write_text('{"schema": "vultr.governor.v2", "cells": {}}',
                      encoding="utf-8")
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path)
    runner._isolate_governor_state("audit_run", legacy)
    target = Path(os.environ["V14_GOVERNOR_STATE_PATH"])
    assert target == tmp_path / "audit_run_governor.json"
    assert target.read_text(encoding="utf-8") == legacy.read_text(encoding="utf-8")


def test_isolated_governor_state_respects_operator_override(monkeypatch):
    monkeypatch.setenv("V14_GOVERNOR_STATE_PATH", "/tmp/operator.json")
    runner._isolate_governor_state("audit_run", Path("/tmp/nope.json"))
    assert os.environ["V14_GOVERNOR_STATE_PATH"] == "/tmp/operator.json"


def test_isolated_trade_data_feed(monkeypatch, tmp_path):
    monkeypatch.delenv("V14_TRADE_DATA_PATH", raising=False)
    monkeypatch.setattr(runner, "STATE_DIR", tmp_path)
    runner._isolate_trade_data("audit_run")
    assert os.environ["V14_TRADE_DATA_PATH"] == str(
        tmp_path / "trade_data_audit_run.csv")


def test_isolated_trade_data_respects_operator_override(monkeypatch):
    monkeypatch.setenv("V14_TRADE_DATA_PATH", "/tmp/operator.csv")
    runner._isolate_trade_data("audit_run")
    assert os.environ["V14_TRADE_DATA_PATH"] == "/tmp/operator.csv"


def test_replay_neutralizes_gate_exchange_stops():
    """The simulated exchange only owns software SL/TP, never Gate stops."""
    import asyncio

    class DummyEngine:
        pass

    engine = DummyEngine()
    runner._neutralize_exchange_stops(engine)
    assert asyncio.run(engine.arm_slot_exchange_stop(None)) is None
    assert asyncio.run(engine.arm_long_exchange_stop()) is None
    assert asyncio.run(engine.rearm_exchange_master_stop_loss()) is None


def test_reentry_cooldown_matches_live_setting(monkeypatch):
    monkeypatch.setenv("STRATEGY_REENTRY_COOLDOWN_SECS", "3600")
    assert runner._reentry_cooldown_secs() == 3600.0
    monkeypatch.setenv("STRATEGY_REENTRY_COOLDOWN_SECS", "0")
    assert runner._reentry_cooldown_secs() == 0.0


def test_live_replay_slot_usage_uses_post_governor_leverage():
    slot_usage = {"TEST": {1: 0}}
    tier_slots = {5: 0, 4: 0, 3: 0, 2: 0, 1: 0}
    long_entries = {"x1": 0, "x2": 0}

    short_slot = SimpleNamespace(
        entry_cap=2.0, entry_lev=0.25, max_lev=5.0, direction="short")
    runner._record_slot_fill(
        slot_usage, tier_slots, long_entries, "TEST", 1, short_slot)

    long_slot = SimpleNamespace(
        entry_cap=2.0, entry_lev=0.25, max_lev=5.0, direction="long")
    runner._record_slot_fill(
        slot_usage, tier_slots, long_entries, "TEST", 2, long_slot)

    assert slot_usage["TEST"][1] == 1
    assert slot_usage["TEST"][2] == 1
    assert tier_slots[2] == 1
    assert tier_slots[5] == 0
    assert long_entries == {"x1": 0, "x2": 1}


def test_governor_replay_summary_exposes_slot_usage_contract():
    replay_source = (Path(__file__).parents[1] / "slot_engine_offline_testing.py").read_text(
        encoding="utf-8")
    assert "slot_usage_by_tier = {" in replay_source
    assert '"slot_usage": slot_usage,' in replay_source
    assert '"slot_usage_by_tier": slot_usage_by_tier,' in replay_source
