"""The dashboard is a fixed-screen TUI, not scrolling log output."""
from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))

from test_strategy_plugins import _live_engine  # noqa: E402


def _frame(caplog, monkeypatch, tmp_path, columns: int, lines: int) -> str:
    import shutil
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.cached_df_1h = pd.DataFrame({
        "open": [100.0 + i for i in range(20)],
        "high": [101.5 + i for i in range(20)],
        "low": [99.0 + i for i in range(20)],
        "close": [100.5 + i for i in range(20)],
    })
    monkeypatch.setattr(shutil, "get_terminal_size",
                        lambda fallback=None: os.terminal_size((columns, lines)))
    caplog.set_level(logging.INFO, logger="v14_dashboard")
    engine.render_compact_dashboard()
    frames = [record.getMessage() for record in caplog.records
              if "\033[2J" in record.getMessage()]
    assert frames, "dashboard frame was not emitted"
    return frames[-1].replace("\033[2J\033[H", "")


def _plain(frame: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", frame)


def test_compact_dashboard_fits_a_24_row_terminal(caplog, monkeypatch, tmp_path) -> None:
    frame = _frame(caplog, monkeypatch, tmp_path, 120, 24)
    assert len(frame.splitlines()) <= 23
    plain = _plain(frame)
    assert "V14" in plain
    assert "SLOTS" in plain
    assert "STANDBY LIQUID" in plain
    # The emoji bars are two cells each and may trim candles to fit the box.
    assert "1H " in plain
    assert "close slot" in plain


def test_compact_dashboard_represents_every_physical_slot(
        caplog, monkeypatch, tmp_path) -> None:
    frame = _frame(caplog, monkeypatch, tmp_path, 200, 40)
    plain = _plain(frame)
    for slot_no in range(1, 9):
        assert f"SLOT-{slot_no:02d}" in plain


def test_dashboard_events_do_not_print_outside_the_frame(
        caplog, monkeypatch, tmp_path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    stream = logging.StreamHandler(sys.stdout)
    from for_improvement import slot_engine as base
    stream.addFilter(base._DashboardTerminalFilter())
    record = logging.LogRecord("v14_dashboard", logging.INFO, __file__, 1,
                               "ordinary event", (), None)
    assert not stream.filter(record)
    record.dashboard = True
    assert stream.filter(record)
    assert engine


def test_panel_layout_keeps_borders_and_footer_on_narrow_terminal(
        caplog, monkeypatch, tmp_path) -> None:
    frame = _frame(caplog, monkeypatch, tmp_path, 90, 30)
    plain = _plain(frame)
    assert "┌" in plain and "┐" in plain
    assert "└" in plain and "┘" in plain
    assert plain.splitlines()[-1].strip().startswith("[1-7]")
    assert len(frame.splitlines()) <= 29


def test_compact_dashboard_closes_boxes_at_20_rows(
        caplog, monkeypatch, tmp_path) -> None:
    for columns in (100, 120, 160):
        caplog.clear()
        frame = _plain(_frame(caplog, monkeypatch, tmp_path, columns, 20))
        assert len(frame.splitlines()) <= 19
        assert all(line.count("┌") == line.count("┐") for line in frame.splitlines())
        assert all(line.count("└") == line.count("┘") for line in frame.splitlines())
        assert "SLOT-01" in frame


def test_panel_layout_has_no_cut_box_in_short_terminal(
        caplog, monkeypatch, tmp_path) -> None:
    frame = _plain(_frame(caplog, monkeypatch, tmp_path, 120, 24))
    assert len(frame.splitlines()) <= 23
    assert all(line.count("┌") == line.count("┐") for line in frame.splitlines())
    assert sum(line.count("┌") for line in frame.splitlines()) == sum(
        line.count("└") for line in frame.splitlines())


def test_master_panel_geometry_does_not_move_with_long_text(
        caplog, monkeypatch, tmp_path) -> None:
    normal = _plain(_frame(caplog, monkeypatch, tmp_path, 120, 30))

    import shutil
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.cached_df_1h = pd.DataFrame({
        "open": [100.0 + i for i in range(20)],
        "high": [101.5 + i for i in range(20)],
        "low": [99.0 + i for i in range(20)],
        "close": [100.5 + i for i in range(20)],
    })
    engine.current_price = 123456789.12
    engine.account_equity = 987654321.09
    engine.rolling_vwap_24h = 111111111.11
    engine.rsi_1h = 12.3
    engine.rsi_short_reason = "a very long reason that must be clipped inside its cell"
    monkeypatch.setattr(shutil, "get_terminal_size",
                        lambda fallback=None: os.terminal_size((120, 30)))
    caplog.clear()
    engine.last_dash_time = 0.0
    engine.render_compact_dashboard()
    long_text = _plain([r.getMessage() for r in caplog.records
                        if "\033[2J" in r.getMessage()][-1]
                       .replace("\033[2J\033[H", ""))

    def corners(frame: str) -> list[tuple[int, int]]:
        return [(row, column) for row, line in enumerate(frame.splitlines())
                for column, char in enumerate(line) if char in "┌┐└┘"]

    assert corners(long_text) == corners(normal)
    for line in long_text.splitlines():
        assert line.count("┌") == line.count("┐")
        assert line.count("└") == line.count("┘")
        assert line.count("│") % 2 == 0


def test_panel_sanitizer_preserves_ansi_and_removes_physical_breaks() -> None:
    import importlib.util
    from live import slot_engine as live_engine

    text = "a\tb\nline\x1b[36m cyan\x1b[0m"
    sanitized = live_engine.PluginSlotEngine._sanitize_dashboard_text(text)
    assert "\x1b[36m" in sanitized
    assert "\x1b[0m" in sanitized
    assert "\n" not in sanitized and "\t" not in sanitized
    assert "a b line" in sanitized


def test_fixed_panel_uses_terminal_cells_for_emoji() -> None:
    from wcwidth import wcswidth
    from live import slot_engine as live_engine

    panel = live_engine.PluginSlotEngine._panel(
        "◈ CHART", ["🟩🟥🟩🟥🟩🟥"], 24,
        border="", title_color="", reset="", height=3)
    assert len(panel) == 3
    assert all(wcswidth(line) == 24 for line in panel)
    assert panel[0].endswith("┐")
    assert panel[1].endswith("│")
    assert panel[2].endswith("┘")


def test_gates_panel_shows_funnel_state_and_reason(
        caplog, monkeypatch, tmp_path) -> None:
    import shutil
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.funnel_candle_ok = True
    engine.funnel_sweep_ok = False
    engine.funnel_volume_ok = True
    engine.funnel_m15_ok = False
    engine.market_state = 2
    engine.macro_hold_reasons = ["1H Close > EMA20"]
    engine.rsi_short_mode = "probe_down"
    engine.rsi_short_reason = "1x probe"
    monkeypatch.setattr(shutil, "get_terminal_size",
                        lambda fallback=None: os.terminal_size((120, 24)))
    caplog.set_level(logging.INFO, logger="v14_dashboard")
    engine.last_dash_time = 0.0
    engine.render_compact_dashboard()
    frame = _plain([r.getMessage() for r in caplog.records
                    if "\033[2J" in r.getMessage()][-1]
                   .replace("\033[2J\033[H", ""))
    assert "⚑ GATES" in frame
    assert "STEPS" in frame and "C✓ S· V✓ 15m·" in frame
    assert "STATE" in frame and "M2" in frame
    assert "WHY" in frame and "1H Close > EMA20" in frame
    assert "SLOTS" in frame
