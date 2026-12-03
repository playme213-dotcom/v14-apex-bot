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
    assert "1H 12x" in plain
    assert "close slot" in plain


def test_compact_dashboard_represents_every_physical_slot(
        caplog, monkeypatch, tmp_path) -> None:
    frame = _frame(caplog, monkeypatch, tmp_path, 160, 30)
    plain = _plain(frame)
    for slot_no in range(1, 12):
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
    assert plain.splitlines()[-1].strip().startswith("[1-0]")
    assert len(frame.splitlines()) <= 29


def test_panel_layout_has_no_cut_box_in_short_terminal(
        caplog, monkeypatch, tmp_path) -> None:
    frame = _plain(_frame(caplog, monkeypatch, tmp_path, 120, 24))
    assert len(frame.splitlines()) <= 23
    assert all(line.count("┌") == line.count("┐") for line in frame.splitlines())
    assert sum(line.count("┌") for line in frame.splitlines()) == sum(
        line.count("└") for line in frame.splitlines())
