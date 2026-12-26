"""Strategy Desk signal-status rendering tests."""

from types import SimpleNamespace

from live.slot_engine import PluginSlotEngine
from live.tui.app import (Board, COMPACT_SLOT_COLUMNS, SLOT_COLUMNS,
                          _main_macro_panel_phase, _phase_kdj_line,
                          _rotating_phase_view,
                          _phase_light_line, _phase_light_status,
                          _signal_summary_line, _strategy_detail_lines,
                          _slot_chunks_text, _slot_entry_notional,
                          _slot_notional_text,
                          _slot_vote_text,
                          _sub_direction_summary,
                          _sub_slot_leverage_text,
                          _strategy_state_compact, _strategy_status)


def _row(**overrides):
    row = {
        "key": "SR_EMA_1H",
        "enabled": True,
        "signal_available": True,
        "signal_side": "short",
        "signal_entry_type": "BOUNCE",
        "signal_reason": "READY",
        "signal_sr_level": "57.16",
        "proximity_pct": 82.0,
        "governor": {
            "source": "LIVE", "level": 3, "indicator_level": 4,
            "trades": 42, "wr": 51.2,
        },
    }
    row.update(overrides)
    return row


def test_ready_signal_status_includes_side_entry_sr_and_governor():
    status = _strategy_status(_row())

    assert "READY SHORT BOUNCE" in status
    assert "S/R 57.16" in status
    assert "G L3/F4" in status
    assert "n42" in status


def test_blocked_signal_status_reports_gate_reason():
    status = _strategy_status(_row(
        signal_available=False, signal_reason="TRAFFIC RED",
        proximity_pct=55.0))

    assert status.startswith("BLOCK TRAFFIC RED")
    assert "G L3/F4" in status


def test_wait_funnel_status_renders_wait_not_block():
    status = _strategy_status(_row(
        signal_available=False, signal_reason="WAIT FUNNEL",
        proximity_pct=55.0))

    assert status.startswith("WAIT FUNNEL SHORT BOUNCE")
    assert "BLOCK" not in status


def test_sub_direction_summary_reflects_both_mode_and_displayed_side():
    sm = {"direction_mode": "both", "picked_side": "long"}

    assert _sub_direction_summary(sm) == ("BOTH", "LONG")
    assert _sub_direction_summary(sm, {
        "side": "short", "active": True,
    }) == ("BOTH", "SHORT OPEN")
    assert _sub_direction_summary({"direction_mode": "short"}, None) == (
        "SHORT ONLY", "SHORT")


def test_only_traffic_or_operational_reasons_render_block():
    for reason in ("WAIT FUNNEL", "WAIT TRIGGER", "LOW DESIRABILITY",
                   "NO S/R", "VOLUME", "DIRECTION GATE", "SHORT ONLY"):
        status = _strategy_status(_row(
            signal_available=False, signal_reason=reason))
        assert not status.startswith("BLOCK"), (reason, status)

    for reason in ("TRAFFIC RED", "SAFETY HALT", "SETUP NOT READY"):
        status = _strategy_status(_row(
            signal_available=False, signal_reason=reason))
        assert status.startswith("BLOCK"), (reason, status)


def test_open_status_includes_conviction_and_compact_state_is_short():
    status = _strategy_status(_row(
        in_position=True, conviction="HIGH", signal_reason="OPEN"))

    assert status.startswith("OPEN SHORT BOUNCE")
    assert "C HIGH" in status
    assert _strategy_state_compact(_row(in_position=True)) == "OPEN S"


def test_compact_state_uses_readable_gate_names():
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="TRAFFIC RED")) == "BLK TRAFFIC"
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="WAIT FUNNEL")) == "WAIT FUNNEL"
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="VOLUME")) == "WAIT TIMING"
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="SAFETY HALT")) == "BLK HALT"


def test_signal_summary_reports_ready_and_waiting_states():
    ready = _signal_summary_line({"signal_availability": {
        "phase": "BEAR", "raw_trigger_keys": ["A", "B"],
        "ready": [{"key": "SR_EMA_1H", "side": "short",
                   "entry_type": "BOUNCE", "proximity_pct": 82.0}],
    }})
    waiting = _signal_summary_line({"signal_availability": {
        "phase": "BEAR", "raw_trigger_keys": ["A"], "ready": [],
    }})

    assert "READY 1" in ready
    assert "SR_EMA_1H SHORT BOUNCE" in ready
    assert "WAIT" in waiting
    assert "raw[/] 1" in waiting


def test_dashboard_rows_receive_live_signal_state():
    fake = SimpleNamespace(
        strategy_pool={"SR_EMA_1H": SimpleNamespace(
            signal_trigger=True, signal_available=True,
            signal_reason="READY", signal_side="short",
            signal_entry_type="BOUNCE", signal_sr_level="57.16",
            signal_phase="BEAR")},
        _strategy_signal_state={"SR_EMA_1H": {
            "trigger": True, "available": False, "reason": "WAIT FUNNEL",
            "side": "short", "entry_type": "BOUNCE", "sr_level": "57.16",
            "proximity_pct": 71.5, "phase": "BEAR"}},
    )
    rows = [{"key": "SR_EMA_1H"}]

    PluginSlotEngine._apply_strategy_signals(fake, rows)

    assert rows[0]["signal_available"] is False
    assert rows[0]["signal_reason"] == "WAIT FUNNEL"
    assert rows[0]["signal_side"] == "short"
    assert rows[0]["signal_sr_level"] == "57.16"
    assert rows[0]["proximity_pct"] == 71.5


def test_status_expands_phase_governor_leverage_cooldown_and_live_sample():
    row = _row(signal_phase="BEAR", reentry_remaining_secs=180,
               live_closed_trades=5, live_win_trades=3)
    row["governor"]["leverage"] = 2.5

    status = _strategy_status(row)

    assert "PH BEAR" in status
    assert "2.5x" in status
    assert "CD 3m" in status
    assert "LIVE 3/5" in status


def test_strategy_detail_lines_cover_signal_governor_live_and_control():
    row = _row(signal_phase="BEAR", last_exit_reason="TP1")
    row["governor"].update({"leverage": 2.5, "avg_atr": 0.005,
                            "avg_rsi": 40.0, "avg_st": -0.2,
                            "avg_vol": 1300.0, "filters": ["ATR", "RSI"]})

    text = "\n".join(_strategy_detail_lines(row))

    assert "STATUS" in text and "READY SHORT BOUNCE" in text
    assert "SIGNAL" in text and "available True" in text
    assert "GOVERNOR" in text and "filters ATR, RSI" in text
    assert "PERFORMANCE" in text and "LIVE" in text
    assert "CONTROL" in text and "last TP1" in text


def test_slot_notional_uses_snapshot_or_size_times_entry():
    assert _slot_entry_notional({"notional": 325.5}, True) == 325.5
    assert _slot_entry_notional({"size": 2.0, "entry": 100.0}, True) == 200.0
    assert _slot_entry_notional({"size": 2.0, "entry": 100.0}, False) == 0.0
    assert _slot_notional_text({"notional": 2000.0}, True) == "$2,000"
    assert _slot_notional_text({"notional": 0.0}, False) == "—"


def test_slot_vote_text_separates_governor_vote_target_and_planned_leverage():
    assert _slot_vote_text({
        "governor_base_leverage": 2.0,
        "vote_leverage_at_entry": 2.0,
        "vote_leverage_peak": 2.0,
    }) == "2/2x"
    assert _slot_vote_text({
        "governor_base_leverage": 2.0,
        "vote_target_leverage": 4.03,
        "vote_leverage_at_entry": 1.051,
        "vote_leverage_peak": 1.051,
        "entry_lev": 0.2589,
    }) == "2/4.03/1.051x"
    assert _slot_vote_text({"entry_lev": 1.5}) == "1.5x"
    assert _slot_vote_text({}, False) == "—"


def test_compact_slot_columns_fit_80_column_pane_with_vote():
    keys = [key for key, _, _ in COMPACT_SLOT_COLUMNS]

    assert sum(width for _, width, _ in COMPACT_SLOT_COLUMNS) <= 75
    assert "GOV/VOTE/PLAN" in keys
    assert "CHUNKS" in keys
    assert "RANGE" in keys
    assert "EFF" in keys
    assert keys[:2] == ["SLOT", "GOV/VOTE/PLAN"]


def test_full_slot_table_keeps_vote_visible_beside_slot():
    keys = [key for key, _, _ in SLOT_COLUMNS]

    assert keys[:2] == ["SLOT", "GOV/VOTE/PLAN"]
    assert keys[2:4] == ["CHUNKS", "RANGE"]
    assert "EFF LEV" in keys


def test_slot_chunks_uses_configured_max_denominator():
    assert _slot_chunks_text({
        "ladder_chunk_index": 4,
        "ladder_total_chunks": 5,
        "ladder_max_chunks": 30,
    }) == "4/30"
    assert _slot_chunks_text({
        "ladder_chunk_index": 4,
        "ladder_total_chunks": 5,
        "ladder_max_chunks": 12,
    }) == "4/12"
    assert _slot_chunks_text({
        "ladder_chunk_index": 6,
        "ladder_total_chunks": 7,
    }) == "6/7"
    assert _slot_chunks_text({}) == "—"


def test_sub_slot_leverage_shows_probe_and_scale_cap():
    assert _sub_slot_leverage_text(
        {"entry_lev": 1.0, "entry_cap": 5.0}, True) == "1/5x"
    assert _sub_slot_leverage_text(
        {"entry_lev": 5.0, "entry_cap": 5.0}, True) == "5x"
    assert _sub_slot_leverage_text(
        {"entry_lev": 1.0, "entry_cap": 5.0}, False) == "—"


def test_phase_traffic_light_marks_only_the_active_stage():
    orange = _phase_light_line("ORANGE")
    assert "● ORANGE" in orange
    assert "○ RED" in orange
    assert "○ GREEN" in orange
    assert "● RED" not in orange
    assert "● GREEN" not in orange


def test_phase_traffic_light_status_blocks_red_and_limits_orange_entry():
    assert _phase_light_status()[0] == "NO TRADE"
    assert _phase_light_status(entry_allowed=True)[0] == "1x ENTRY"
    assert _phase_light_status(scale_allowed=True)[0] == "SCALE-IN"


def test_phase_panel_kdj_line_shows_continuation_and_exhaustion():
    continuation = _phase_kdj_line({
        "kdj_j": 62.4, "kdj_slope": -3.1,
        "kdj_continuation": True, "kdj_exhaustion": False,
    })
    assert "J 62.4" in continuation
    assert "FALLING" in continuation
    assert "CONTINUATION" in continuation

    exhaustion = _phase_kdj_line({
        "kdj_j": 16.0, "kdj_slope": 2.5,
        "kdj_continuation": False, "kdj_exhaustion": True,
    })
    assert "RISING" in exhaustion
    assert "BEAR EXHAUSTION" in exhaustion

    assert "NO DATA" in _phase_kdj_line({})


def test_main_phase_panel_uses_macro_phase_not_scan_label():
    phase, _color, detail = _main_macro_panel_phase({
        "phase_confirmation": {"raw_phase": "WEAK BEAR"},
        "sub_market": {"main_phase": "BULL"},
    })
    assert phase == "WEAK BEAR"
    assert "KDJ confirms" in detail

    phase, _color, detail = _main_macro_panel_phase({
        "phase_confirmation": {"raw_phase": "BULL"},
        "sub_market": {"main_phase": "WEAK BEAR"},
    })
    assert phase == "BULL"
    assert "SHORT entries are blocked" in detail


def test_rotating_sub_phase_view_cycles_each_pool_and_wraps():
    views = [
        {"label": "METALS", "market": "XAU/USDT:USDT"},
        {"label": "COMPANY", "market": "NVDA/USDT:USDT"},
        {"label": "ALT / MEMES", "market": "XRP/USDT:USDT"},
    ]
    sub_market = {"phase_views": views, "phase_view_interval_sec": 3}

    assert _rotating_phase_view(sub_market, now=0.1)[0]["label"] == "METALS"
    assert _rotating_phase_view(sub_market, now=3.1)[0]["label"] == "COMPANY"
    assert _rotating_phase_view(sub_market, now=6.1)[0]["label"] == "ALT / MEMES"
    assert _rotating_phase_view(sub_market, now=9.1)[0]["label"] == "METALS"


def test_sub_phase_panel_renders_the_selected_rotating_view(monkeypatch):
    monkeypatch.setattr("live.tui.app.time.monotonic", lambda: 3.2)
    views = [
        {"label": "METALS", "market": "XAU/USDT:USDT", "phase": "BEAR",
         "score": 81, "light": "GREEN", "entry_allowed": False,
         "scale_allowed": True, "kdj_state": "BEAR_CONTINUATION",
         "kdj_j": 60.0, "kdj_slope": -2.0, "kdj_continuation": True},
        {"label": "COMPANY", "market": "NVDA/USDT:USDT", "phase": "WEAK BEAR",
         "score": 74, "light": "ORANGE", "entry_allowed": True,
         "scale_allowed": False, "kdj_state": "BEAR_CONTINUATION",
         "kdj_j": 58.0, "kdj_slope": -1.0, "kdj_continuation": True,
         "strategy": "SR_BREAKOUT_1H", "entry_type": "BREAKOUT",
         "rsi": 64.0, "supertrend": -1, "adx": 27.0, "drop_pct": 4.2},
        {"label": "ALT / MEMES", "market": "XRP/USDT:USDT", "phase": "BEAR",
         "score": 70, "light": "RED"},
    ]
    data = {
        "market": "SOL/USDT:USDT",
        "phase_confirmation": {"raw_phase": "WEAK BEAR", "light": "ORANGE"},
        "sub_market": {
            "main_market": "SOL/USDT:USDT",
            "phase_views": views,
            "phase_view_interval_sec": 3,
        },
    }

    class FakeBoard:
        rendered: dict[str, str] = {}

        def _query_text(self, widget_id: str, value: object) -> None:
            self.rendered[widget_id] = str(value)

    board = FakeBoard()
    Board._render_phase(board, data)

    text = board.rendered["phase-sub-text"]
    assert "VIEW 2/3" in text
    assert "COMPANY" in text
    assert "NVDA/USDT:USDT" in text
    assert "WEAK BEAR" in text
    assert "SR_BREAKOUT_1H" in text
