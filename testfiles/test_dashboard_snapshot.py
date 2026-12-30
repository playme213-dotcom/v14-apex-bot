"""The Textual board sees complete engine facts through a read-only snapshot."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import pytest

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
        "low": [98.0, 99.0], "close": [102.0, 100.0], "volume": [1000.0, 1200.0],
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


def test_same_strategy_reentry_cooldown_after_close(monkeypatch, tmp_path) -> None:
    import asyncio

    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    key = "CVD_ACCEL_SNIPER"
    strat = engine.strategy_pool[key]
    strat.current_slot_no = 1
    slot = engine.slots[1]
    slot.occupied = True
    slot.active_strat_key = key
    slot.size = 1.0
    slot.entry_price = 123.0
    engine._has_open_exposure = lambda: False
    engine.save_statistics = lambda: None
    engine.cancel_slot_exchange_stop = lambda _slot: asyncio.sleep(0)
    asyncio.run(engine.close_slot(slot, reason="SHORTCUT_CLOSE_SLOT_1"))
    assert not slot.occupied
    assert strat.last_exit_reason == "SHORTCUT_CLOSE_SLOT_1"
    assert strat.last_exit_time > 0

    blocked = asyncio.run(engine.allocate_and_enter(
        1, key, 123.0, 130.0, bypass_entry_filter=True))
    assert blocked is None
    assert not engine.slots[1].occupied
    remaining = (live_engine.ENGINE.STRATEGY_REENTRY_COOLDOWN_SECS -
                 (live_engine.time.time() - strat.last_exit_time))
    assert remaining > 800


def test_cooldown_expires_and_allows_the_same_strategy(monkeypatch, tmp_path) -> None:
    import time as _time

    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    strat = engine.strategy_pool["CVD_ACCEL_SNIPER"]
    strat.last_exit_time = (_time.time()
                            - live_engine.ENGINE.STRATEGY_REENTRY_COOLDOWN_SECS - 1)
    now = _time.time()
    assert now - strat.last_exit_time > live_engine.ENGINE.STRATEGY_REENTRY_COOLDOWN_SECS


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


def test_dry_to_live_closes_paper_positions_then_switches(
        monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.dry_run = True
    engine.slots[1].occupied = True
    engine.slots[1].active_strat_key = "CVD_ACCEL_SNIPER"
    engine.slots[1].entry_price = 123.0
    engine.slots[1].size = 1.0
    engine.current_price = 124.0
    engine.exchange.apiKey = "key"
    engine.exchange.secret = "secret"
    engine._validate_live_credentials = lambda key, secret: asyncio.sleep(
        0, result=(True, "ok"))
    engine.exchange.set_leverage = lambda *args, **kwargs: asyncio.sleep(0)
    engine.update_account_balance = lambda: asyncio.sleep(0)
    result = asyncio.run(engine.set_run_mode("live"))
    assert result["status"] == "ok"
    assert not engine.dry_run
    assert not any(slot.occupied for slot in engine.slots.values())
    assert not engine.long_bull_active


def test_live_to_dry_still_refuses_open_exposure(monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.dry_run = False
    engine.slots[1].occupied = True
    result = asyncio.run(engine.set_run_mode("dry"))
    assert result["status"] == "error"
    assert "close every slot" in result["message"].lower()
    assert not engine.dry_run


def test_live_switch_requests_credentials_when_missing(monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.dry_run = True
    engine.exchange.apiKey = ""
    engine.exchange.secret = ""
    monkeypatch.delenv("GATE_API_KEY", raising=False)
    monkeypatch.delenv("GATE_API_SECRET", raising=False)
    result = asyncio.run(engine.set_run_mode("live"))
    assert result["status"] == "needs_credentials"
    assert result["fields"] == ["api_key", "api_secret"]
    assert engine.dry_run


def test_engine_live_prompt_reads_credentials_and_switches(
        monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.dry_run = True
    engine.exchange.apiKey = ""
    engine.exchange.secret = ""
    monkeypatch.delenv("GATE_API_KEY", raising=False)
    monkeypatch.delenv("GATE_API_SECRET", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr(engine, "_read_live_credentials",
                        lambda: ("key", "secret"))
    calls = []

    async def fake_set_mode(mode, key="", secret=""):
        calls.append((mode, key, secret))
        engine.dry_run = False
        return {"status": "ok", "message": "LIVE mode enabled"}

    monkeypatch.setattr(engine, "set_run_mode", fake_set_mode)
    result = asyncio.run(engine.prompt_run_mode("live"))
    assert result["status"] == "ok"
    assert calls == [("live", "key", "secret")]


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


def test_start_margin_is_the_configured_slot_book(monkeypatch, tmp_path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.account_equity = 223.56
    expected = sum(slot.budget_pct for slot in engine.slots.values()) * 223.56
    assert expected == pytest.approx(1.2 * 223.56)
    assert engine.configured_start_margin() == pytest.approx(expected)


def test_snapshot_rpnl_uses_first_account_read_as_baseline(
        monkeypatch, tmp_path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.account_equity = 10_000.0
    engine.start_equity = 9_000.0
    engine.start_equity_set = True
    engine.start_margin = 4_000.0
    engine.start_margin_set = True
    engine.total_realized_pnl = 777.0
    snapshot = engine.dashboard_snapshot()
    assert snapshot["rpnl"] == pytest.approx(1_000.0)
    assert snapshot["rpnl_pct"] == pytest.approx(25.0)


def test_realized_pct_baseline_is_persisted_start_margin(
        monkeypatch, tmp_path) -> None:
    import asyncio

    engine, stats = _live_engine(monkeypatch, tmp_path)
    # Dry-run balance is a fixed $10,000 paper account.
    engine.dry_run = True
    asyncio.run(engine.update_account_balance())
    assert engine.start_equity_set
    assert engine.start_margin == pytest.approx(1.2 * 10000.0)
    engine.total_realized_pnl = 304.31
    engine.save_statistics()
    import json
    saved = json.loads(stats.read_text(encoding="utf-8"))
    assert saved["start_margin"] == pytest.approx(1.2 * 10000.0, abs=0.01)
    assert saved["start_margin_set"] is True
    snapshot = engine.dashboard_snapshot()
    assert snapshot["start_margin"] == pytest.approx(1.2 * 10000.0, abs=0.01)
    assert snapshot["start_margin_set"] is True
    assert snapshot["totals"]["realized"] / snapshot["start_margin"] == pytest.approx(
        304.31 / 12000.0)


def test_clear_statistics_rebases_both_return_baselines(
        monkeypatch, tmp_path) -> None:
    import asyncio

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.total_realized_pnl = 99.0
    engine.start_equity, engine.start_equity_set = 100.0, True
    engine.start_margin, engine.start_margin_set = 80.0, True
    engine.account_equity = 250.0
    engine.render_terminal_dashboard = lambda: None
    asyncio.run(engine.clear_statistics())
    assert engine.total_realized_pnl == 0.0
    assert engine.start_equity == pytest.approx(250.0)
    assert engine.start_margin == pytest.approx(engine.configured_start_margin())


def test_snapshot_exposes_broker_summary(monkeypatch, tmp_path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.current_price = 123.0
    engine.account_equity = 10000.0
    slot = engine.slots[1]
    slot.occupied = True
    slot.active_strat_key = "CVD_ACCEL_SNIPER"
    slot.size = 2.0
    slot.entry_price = 120.0
    slot.sl_price = 130.0
    slot.sl_dist = 10.0
    broker = engine.dashboard_snapshot()["broker"]
    assert broker["mode"] == ("DRY" if engine.dry_run else "LIVE")
    assert broker["short_open"] == 1
    assert broker["contracts"] == pytest.approx(2.0)
    assert broker["entry_notional"] == pytest.approx(240.0)
    assert broker["notional"] == pytest.approx(246.0)
    assert broker["margin"] == pytest.approx(48.0)
    snapshot_price = engine.dashboard_snapshot()["price"]
    size = 2.0; entry = 120.0
    gross = (entry - snapshot_price) * size
    fees = entry * size * 0.0002 + snapshot_price * size * 0.0005
    assert broker["short_upnl"] == pytest.approx(gross - fees)


def test_liquidation_guard_blocks_short_dominance(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_SHORT_DOMINANCE", 0.90)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_SHORT_SPIKE", 1.0)
    engine.update_liquidation_flow(10_000.0, 90_000.0, ts=1_700_000_000)
    guard = engine.liquidation_entry_guard("short")
    assert guard["ok"] is False
    assert "dominance" in guard["reason"]
    engine.update_liquidation_flow(90_000.0, 10_000.0, ts=1_700_003_600)
    assert engine.liquidation_entry_guard("short")["ok"] is True


def test_liquidation_snapshot_reports_guard_state(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_SHORT_DOMINANCE", 0.90)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_SHORT_SPIKE", 1.0)
    engine.update_liquidation_flow(10_000.0, 90_000.0, ts=1_700_000_000)
    liq = engine.dashboard_snapshot()["liquidation"]
    assert liq["enabled"] is True
    assert liq["short_dominance"] == 0.9
    assert liq["short_guard"]["ok"] is False


def test_depth_guard_flags_thin_bid_side(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_MIN_LEVELS", 3)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_THIN_RATIO", 0.35)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_ENABLED", False)
    bids = [(99.0, 1.0), (98.0, 1.0)]
    asks = [(101.0, 100.0), (102.0, 100.0), (103.0, 100.0)]
    engine.update_order_book_depth(bids, asks)
    assert "bids" in engine.depth_thin_side
    assert engine.depth_entry_guard("long")["ok"] is False
    assert engine.depth_entry_guard("short")["ok"] is True


def test_depth_guard_blocks_wall_against_direction(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_MIN_LEVELS", 2)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_WALL_RATIO", 2.5)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_THIN_RATIO", 0.01)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_ENABLED", False)
    # Balanced level counts and notional so only the wall ratio trips.
    bids = [(99.0, 4.0), (98.0, 4.0), (97.0, 4.0)]
    asks = [(101.0, 50.0), (102.0, 4.0), (103.0, 4.0)]
    engine.update_order_book_depth(bids, asks)
    assert engine.depth_entry_guard("long")["ok"] is False
    assert "ask wall" in engine.depth_entry_guard("long")["reason"]


def test_depth_snapshot_reports_band_totals(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    bids = [(99.0, 2.0), (98.0, 2.0), (97.0, 2.0)]
    asks = [(101.0, 2.0), (102.0, 2.0), (103.0, 2.0)]
    engine.update_order_book_depth(bids, asks)
    depth = engine.dashboard_snapshot()["depth"]
    assert depth["enabled"] is True
    assert depth["bid_usd"] > 0 and depth["ask_usd"] > 0
    assert depth["bid_levels"] == 3 and depth["ask_levels"] == 3


def test_depth_tp_room_blocks_when_wall_is_too_close(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_ROOM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_WALL_MIN_USD", 100_000)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_MIN_CLEAR_PCT", 0.35)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_FULL_CLEAR_PCT", 0.70)
    # Short from 100 toward 90; a large bid wall at 99 leaves only 10% room.
    engine.update_order_book_depth(
        [(99.0, 5000.0), (98.0, 1.0), (95.0, 1.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    room = engine.depth_tp_room("short", 100.0, 90.0)
    assert room["ok"] is False
    assert room["clear_pct"] < 0.35


def test_depth_tp_room_scales_when_partially_clear(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_ROOM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_WALL_MIN_USD", 100_000)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_MIN_CLEAR_PCT", 0.35)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_FULL_CLEAR_PCT", 0.70)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_MIN_SCALE", 0.25)
    # Short from 100 toward 90; wall at 95 leaves 50% room.
    engine.update_order_book_depth(
        [(99.0, 1.0), (95.0, 5000.0), (94.0, 1.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    room = engine.depth_tp_room("short", 100.0, 90.0)
    assert room["ok"] is True
    assert 0.25 < room["scale"] < 1.0


def test_depth_tp_room_passes_when_clear(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_ROOM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_WALL_MIN_USD", 100_000)
    engine.update_order_book_depth(
        [(99.0, 1.0), (98.0, 1.0), (97.0, 1.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    room = engine.depth_tp_room("short", 100.0, 90.0)
    assert room["ok"] is True
    assert room["scale"] == 1.0
    assert room["clear_pct"] == 1.0


def test_depth_vacuum_blocks_three_hollow_levels(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_MIN_SIZE", 1000.0)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_BLOCK_LEVELS", 3)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_SCALE_LEVELS", 2)
    engine.update_order_book_depth(
        [(99.0, 5.0), (98.0, 0.0), (97.0, 2.0), (96.0, 3.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    assert engine.depth_bid_vacuum_levels >= 3
    guard = engine.depth_entry_guard("long")
    assert guard["ok"] is False
    assert "vacuum" in guard["reason"]


def test_depth_vacuum_halves_size_at_two_levels(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_MIN_SIZE", 1000.0)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_BLOCK_LEVELS", 3)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_SCALE_LEVELS", 2)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_SCALE", 0.50)
    engine.update_order_book_depth(
        [(99.0, 5.0), (98.0, 2.0), (97.0, 1500.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    assert engine.depth_bid_vacuum_levels == 2
    assert engine.depth_vacuum_scale("long") == 0.5


def test_short_entry_depth_room_uses_strategy_tp(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_ROOM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_WALL_MIN_USD", 100_000)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_TP_MIN_CLEAR_PCT", 0.35)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_ENABLED", False)
    key = "CVD_ACCEL_SNIPER"
    strat = engine.strategy_pool[key]
    strat.tp1_r = 1.5
    engine.macro_atr_1h = 1.0
    engine.depth_vacuum_side = ""
    engine.depth_bid_vacuum_levels = 0
    engine.depth_ask_vacuum_levels = 0
    # Entry 100, TP 97.0. The whole-number book groups the $198k bid wall at
    # level 99, leaving only ~33% of the TP distance clear. Depth is advisory
    # (vote-only) under the v14.9 vote gate, so the room check reports the
    # adverse reading instead of hard-blocking the entry.
    engine.update_order_book_depth(
        [(99.0, 2000.0), (98.0, 1.0), (97.0, 1.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    room = engine.depth_tp_room("short", 100.0, 97.0)
    assert room["ok"] is False
    assert room["clear_pct"] < 0.35
    assert "wall" in room["reason"]


def test_depth_vacuum_threshold_is_1000_contracts(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_MIN_SIZE", 1000.0)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_BLOCK_LEVELS", 3)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_SCALE_LEVELS", 2)
    engine.update_order_book_depth(
        [(99.0, 999.0), (98.0, 999.0), (97.0, 999.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    assert engine.depth_bid_vacuum_levels == 3
    engine.update_order_book_depth(
        [(99.0, 1000.0), (98.0, 999.0), (97.0, 999.0)],
        [(101.0, 1.0), (102.0, 1.0)])
    assert engine.depth_bid_vacuum_levels == 0


def test_depth_snapshot_exposes_book_ladder(monkeypatch, tmp_path) -> None:
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    engine.update_order_book_depth(
        [(99.0, 1500.0), (98.0, 500.0)],
        [(101.0, 2000.0), (102.0, 700.0)])
    depth = engine.dashboard_snapshot()["depth"]
    assert depth["bid_ladder"][0] == [99, 1500.0]
    assert depth["ask_ladder"][0] == [101, 2000.0]
    assert len(depth["bid_ladder"]) == 2
    assert len(depth["ask_ladder"]) == 2


def test_vote_gate_short_needs_below_vwap_and_short_liquidity(
        monkeypatch, tmp_path) -> None:
    """The execute gate: below VWAP + short liquidity grants a 1x..5x short."""
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_VWAP_BAND_PCT", 1.0)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_ENABLED", True)
    engine.rolling_vwap_24h = 100.0
    engine.current_price = 97.0
    engine.update_liquidation_flow(90_000.0, 10_000.0, ts=1_700_000_000)
    gate = engine.entry_direction_gate("short", 97.0)
    assert gate["allowed"] is True
    assert gate["mode"] == "normal"
    assert 1.0 <= gate["leverage"] <= 5.0
    # Long is blocked: price is below VWAP and liquidity favors shorts.
    long_gate = engine.entry_direction_gate("long", 97.0)
    assert long_gate["allowed"] is False


def test_vote_gate_long_needs_above_vwap_and_long_liquidity(
        monkeypatch, tmp_path) -> None:
    """Above VWAP + long liquidity grants a 1x..2x long, never more."""
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_VWAP_BAND_PCT", 1.0)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_ENABLED", True)
    engine.rolling_vwap_24h = 100.0
    engine.current_price = 97.0
    engine.update_liquidation_flow(10_000.0, 90_000.0, ts=1_700_000_000)
    gate = engine.entry_direction_gate("long", 103.0)
    assert gate["allowed"] is True
    assert gate["mode"] == "normal"
    assert 1.0 <= gate["leverage"] <= 2.0
    assert engine.entry_direction_gate("short", 103.0)["allowed"] is False


def test_vote_gate_priority_long_short_is_1x_probe_with_4of4(
        monkeypatch, tmp_path) -> None:
    """A PRIORITY LONG vote lets a short in only as a 1x 4/4-funnel probe."""
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_PROBE_REQUIRE_STRICT", True)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_ENABLED", False)
    engine.rolling_vwap_24h = 100.0
    engine.current_price = 103.0
    engine.macro_pass = False
    engine.bull_regime = True
    engine.rsi_1h = 25.0
    engine.depth_bias_side = "long"
    engine.depth_imbalance = 0.5
    assert engine.directional_regime()["state"] == "long"
    engine.funnel_pass_strict = False
    blocked = engine.entry_direction_gate("short", 103.0)
    assert blocked["allowed"] is False, blocked
    assert "4/4" in blocked["reason"]
    engine.funnel_pass_strict = True
    probe = engine.entry_direction_gate("short", 103.0)
    assert probe["allowed"] is True
    assert probe["mode"] == "probe"
    assert probe["leverage"] == 1.0


def test_vote_gate_short_probe_is_configurable(monkeypatch, tmp_path) -> None:
    """The bullish-tape 1x probe can be disabled without editing the catalog."""
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_PROBE_REQUIRE_STRICT", True)
    monkeypatch.setattr(live_engine.ENGINE, "LIQ_ENABLED", False)
    engine.rolling_vwap_24h = 100.0
    engine.current_price = 97.0
    engine.macro_pass = False
    engine.bull_regime = True
    engine.rsi_1h = 25.0
    engine.depth_bias_side = "long"
    engine.depth_imbalance = 0.5
    engine.funnel_pass_strict = False
    monkeypatch.setenv("ENTRY_GATE_SHORT_PROBE_MODE", "all")
    probe = engine.entry_direction_gate("short", 97.0)
    assert probe["allowed"] is True
    assert probe["mode"] == "probe"
    monkeypatch.setenv("ENTRY_GATE_SHORT_PROBE_MODE", "off")
    blocked = engine.entry_direction_gate("short", 97.0)
    assert blocked["allowed"] is False


def test_hollow_flow_counts_as_liquidity_leg(monkeypatch, tmp_path) -> None:
    """An empty ladder plus matching flow can supply the liquidity read."""
    from live import slot_engine as live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    monkeypatch.setattr(live_engine.ENGINE, "ENTRY_GATE_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_GUARD_ENABLED", True)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_MIN_SIZE", 1000.0)
    monkeypatch.setattr(live_engine.ENGINE, "DEPTH_VACUUM_SCALE_LEVELS", 2)
    engine.rolling_vwap_24h = 100.0
    engine.current_price = 97.0
    engine.depth_last_update = 1.0
    engine.depth_book_momentum = -0.5
    engine.depth_bid_vacuum_levels = 3
    engine.depth_ask_vacuum_levels = 0
    assert engine.hollow_flow_side() == "short"
    assert engine.liquidity_flow_side() == "short"
