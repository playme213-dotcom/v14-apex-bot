"""The Textual board sees complete engine facts through a read-only snapshot."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))

from test_strategy_plugins import _live_engine  # noqa: E402


def _snapshot(monkeypatch, tmp_path) -> dict:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.current_price = 123.0
    engine.account_equity = 10000.0
    engine.rolling_vwap_24h = 120.0
    engine.macro_adx_1h = 22.0
    engine.rsi_1h = 25.0
    engine.rsi_short_mode = "probe_up"
    engine.rsi_short_reason = "rising into 20-30: 1x probe (4/4)"
    engine.macro_hold_reasons = ["1H Close > EMA20"]
    engine.macro_timing_safeguard_reasons = ["pullback timing"]
    engine.funnel_candle_ok = True
    engine.funnel_sweep_ok = False
    engine.funnel_volume_ok = True
    engine.funnel_m15_ok = False
    engine.cached_df_1h = pd.DataFrame({
        "open": [100.0, 102.0], "high": [103.0, 104.0],
        "low": [98.0, 99.0], "close": [102.0, 100.0],
    })
    return engine.dashboard_snapshot()


def test_snapshot_covers_every_slot_and_strategy(monkeypatch, tmp_path) -> None:
    data = _snapshot(monkeypatch, tmp_path)
    assert len(data["slots"]) == 8
    assert {row["slot_no"] for row in data["slots"]} == set(range(1, 9))
    assert len(data["strategies"]) >= 2
    assert len(data["chart"]) == 2
    assert all("triggered_at" in row for row in data["strategies"])


def test_snapshot_exposes_last_strategy_trigger(monkeypatch, tmp_path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.strategy_pool["CVD_ACCEL_SNIPER"].triggered_at = 1700000000.0
    rows = {row["key"]: row for row in engine.dashboard_snapshot()["strategies"]}
    assert rows["CVD_ACCEL_SNIPER"]["triggered_at"] == 1700000000.0


def test_fresh_triggers_are_recorded_on_the_strategy_profile(
        monkeypatch, tmp_path) -> None:
    import time

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.strategy_pool["CVD_ACCEL_SNIPER"].triggered_at = 0.0
    before = time.time()
    engine._mark_triggered(["CVD_ACCEL_SNIPER"])
    stamp = engine.strategy_pool["CVD_ACCEL_SNIPER"].triggered_at
    assert before <= stamp <= time.time()
    rows = {row["key"]: row for row in engine.dashboard_snapshot()["strategies"]}
    assert rows["CVD_ACCEL_SNIPER"]["triggered_at"] == stamp


def test_snapshot_preserves_full_reasons_and_rsi_detail(monkeypatch, tmp_path) -> None:
    data = _snapshot(monkeypatch, tmp_path)
    assert data["macro_reasons"] == ["1H Close > EMA20"]
    assert data["safeguard_reasons"] == ["pullback timing"]
    assert data["rsi_reason"] == "rising into 20-30: 1x probe (4/4)"
    assert data["funnel"] == {
        "candle": True, "sweep": False, "volume": True, "m15": False,
        "strict": False, "relaxed": False,
    }


def test_snapshot_is_read_only(monkeypatch, tmp_path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    before = (engine.total_realized_pnl, engine.total_closed_trades,
              engine.slots[1].occupied, engine.strategy_pool[
                  "CVD_ACCEL_SNIPER"].enabled)
    engine.dashboard_snapshot()
    after = (engine.total_realized_pnl, engine.total_closed_trades,
             engine.slots[1].occupied, engine.strategy_pool[
                 "CVD_ACCEL_SNIPER"].enabled)
    assert after == before


def test_snapshot_ipc_status_action(monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    response = asyncio.run(engine.process_control_action({"action": "dashboard_snapshot"}))
    assert response["status"] == "ok"
    assert len(response["snapshot"]["slots"]) == 8
    assert "events" in response["snapshot"]


def test_close_long_is_confirmed_and_not_misrouted_as_short_slot(
        monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.long_bull_active = True
    engine.current_price = 123.0
    closed = []
    engine._close_long_bull = lambda price, reason: closed.append((price, reason))
    first = asyncio.run(engine.process_control_action({"action": "close_long"}))
    assert first["status"] == "pending_confirmation"
    assert closed == []
    second = asyncio.run(engine.process_control_action({"action": "close_long"}))
    assert second["status"] == "ok"
    assert closed and closed[0][1] == "SHORTCUT_CLOSE_LONG_SLOT"


def test_mode_switch_refuses_open_exposure(monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.dry_run = True
    engine.slots[1].occupied = True
    result = asyncio.run(engine.set_run_mode("live"))
    assert result["status"] == "error"
    assert "close every slot" in result["message"].lower()
    assert engine.dry_run


def test_mode_switch_to_dry_persists_supervisor_state(
        monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.dry_run = False
    persisted = []
    engine._persist_run_mode = lambda live, key="", secret="": persisted.append(live)
    engine.cleanup_all_exchange_triggers = lambda: asyncio.sleep(0)
    result = asyncio.run(engine.set_run_mode("dry"))
    assert result["status"] == "ok"
    assert engine.dry_run
    assert persisted == [False]
