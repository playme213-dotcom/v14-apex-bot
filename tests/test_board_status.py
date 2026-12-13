"""Strategy Desk signal-status rendering tests."""

from types import SimpleNamespace

from live.slot_engine import PluginSlotEngine
from live.tui.app import (_signal_summary_line, _strategy_state_compact,
                          _strategy_status)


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
        signal_available=False, signal_reason="DIRECTION GATE",
        proximity_pct=55.0))

    assert status.startswith("BLOCK DIRECTION GATE")
    assert "G L3/F4" in status


def test_open_status_includes_conviction_and_compact_state_is_short():
    status = _strategy_status(_row(
        in_position=True, conviction="HIGH", signal_reason="OPEN"))

    assert status.startswith("OPEN SHORT BOUNCE")
    assert "C HIGH" in status
    assert _strategy_state_compact(_row(in_position=True)) == "OPEN S"


def test_compact_state_uses_readable_gate_names():
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="DIRECTION GATE")) == "S/DIR GATE"
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="VOLUME")) == "S/VOLUME"
    assert _strategy_state_compact(_row(
        signal_available=False, signal_reason="LOW DESIRABILITY")) == "S/LOW DES"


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
            "trigger": True, "available": False, "reason": "DIRECTION GATE",
            "side": "short", "entry_type": "BOUNCE", "sr_level": "57.16",
            "proximity_pct": 71.5, "phase": "BEAR"}},
    )
    rows = [{"key": "SR_EMA_1H"}]

    PluginSlotEngine._apply_strategy_signals(fake, rows)

    assert rows[0]["signal_available"] is False
    assert rows[0]["signal_reason"] == "DIRECTION GATE"
    assert rows[0]["signal_side"] == "short"
    assert rows[0]["signal_sr_level"] == "57.16"
    assert rows[0]["proximity_pct"] == 71.5
