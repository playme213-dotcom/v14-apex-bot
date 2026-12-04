"""The dashboard micro-chart is display-only and renders documented glyphs."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))

from for_improvement.slot_engine import V14MultiSlotPortfolioEngine  # noqa: E402


def test_micro_chart_uses_colored_candle_emoji() -> None:
    candles = [
        (100.0, 103.0, 98.0, 102.0),   # green candle
        (102.0, 104.0, 99.0, 100.0),   # red candle
        (100.0, 101.0, 99.0, 100.0),   # flat/green candle
    ]
    chart = V14MultiSlotPortfolioEngine.render_micro_chart(candles, width=3)
    assert "1H 3x" in chart
    assert "H$104.00" in chart
    assert "L$98.00" in chart
    assert "@$100.00" in chart
    assert chart.count("🟩") == 2
    assert chart.count("🟥") == 1
    assert "■" not in chart
    assert "\033[32m🟩" in chart
    assert "\033[31m🟥" in chart


def test_micro_chart_is_bounded_to_requested_width() -> None:
    from wcwidth import wcswidth
    candles = [(100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i) for i in range(30)]
    chart = V14MultiSlotPortfolioEngine.render_micro_chart(candles, width=5)
    assert "1H 5x" in chart
    assert wcswidth(chart) <= 48


def test_micro_chart_cell_budget_accounts_for_two_cell_emoji() -> None:
    from wcwidth import wcswidth
    candles = [(100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i) for i in range(12)]
    chart = V14MultiSlotPortfolioEngine.render_micro_chart(
        candles, width=12, max_chars=40)
    assert wcswidth(chart) <= 40
    assert "1H " in chart


def test_micro_chart_handles_missing_candles() -> None:
    assert "waiting" in V14MultiSlotPortfolioEngine.render_micro_chart([])


def test_micro_chart_inside_dashboard_does_not_change_slot_output(
        caplog, monkeypatch, tmp_path) -> None:
    import logging
    import pandas as pd
    from test_strategy_plugins import _live_engine

    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.cached_df_1h = pd.DataFrame({
        "open": [100.0, 102.0], "high": [103.0, 104.0],
        "low": [98.0, 99.0], "close": [102.0, 100.0],
    })
    caplog.set_level(logging.INFO, logger="v14_dashboard")
    engine.render_terminal_dashboard()
    messages = "\n".join(r.getMessage() for r in caplog.records)
    assert "1H 2x" in messages
    assert "STANDBY LIQUID" in messages
