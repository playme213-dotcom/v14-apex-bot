"""The Textual board must mount at small terminal sizes and render all data."""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))
textual = pytest.importorskip("textual")

from live.tui.app import (Board, ClearStatsScreen, ModeScreen,
                          STRATEGY_COLUMNS, _chart_markup, _chart_plot,
                          _markup)  # noqa: E402


SAMPLE = {
    "status": "ok", "timestamp": 1700000000, "engine_version": "v14.9.16",
    "market": "SOL/USDT:USDT", "dry_run": False, "build_date": "2026-12-04",
    "price": 123.0, "equity": 10123.4, "start_equity": 10000.0,
    "start_equity_set": True, "start_margin": 4000.0,
    "start_margin_set": True, "rpnl": 123.4, "rpnl_pct": 3.085,
    "free_margin": 5000.0, "vwap": 120.0,
    "atr_1h": 2.1, "adx_1h": 31.0, "atr_ratio": 1.2, "rsi_1h": 25.0,
    "rsi_mode": "probe_up", "rsi_reason": "rising into 20-30, full reason",
    "rsi_extreme_seen": True, "market_state": 2, "macro_pass": False,
    "macro_reasons": ["1H Close > EMA20"], "safeguard_reasons": [],
    "invalidation_reasons": [], "entry_gate_ok": False,
    "entry_gate_reason": "1H ADX 12 < 20",
    "funnel": {"candle": True, "sweep": False, "volume": True,
               "m15": False, "strict": False, "relaxed": False},
    "slots": [{
        "slot_no": i, "tier": 1, "max_lev": 5.0, "budget_pct": 0.2,
        "conviction": "HIGH", "long": i == 8, "occupied": i == 1,
        "strategy": "CVD_ACCEL_SNIPER" if i == 1 else "", "entry": 123.0,
        "sl": 130.0, "sl_dist": 7.0, "tp1": 110.0, "tp2": 100.0, "size": 2.0,
        "entry_time": 1699999000, "tp1_hit": False, "be_active": False,
        "stage": 2, "pnl_pct": 0.37, "pnl_usd": 1.2, "r_mult": 0.1,
        "age_min": 16.0,
    } for i in range(1, 9)],
    "occupied_count": 1, "waiting": [{"strat": "TAKER_DELTA_BURST"}],
    "long_active": False, "long": {"entry": 0, "sl": 0, "tp1": 0, "tp": 0,
                                   "size": 0, "upnl": 0},
    "totals": {"realized": 123.4, "daily": -10.0, "upnl": 1.2,
               "closed_trades": 4, "win_trades": 3, "notional": 1000.0,
               "max_notional": 50000.0, "margin": 200.0,
               "notional_util_pct": 2.0},
    "strategies": [{
        "key": "CVD_ACCEL_SNIPER", "name": "CVD Acceleration Sniper",
        "enabled": True, "in_position": False, "paused": False, "tier": 1,
        "timeframe": "15m", "tp1_r": 1.5, "tp2_r": 2.8, "win_rate": 69.9,
        "max_dd": 8.7, "annual_trades": 566, "proximity_pct": 55.0,
        "triggered_at": 1700000000,
        "conviction": "NORMAL", "reduced": False, "weight": 95,
        "live_closed_trades": 2, "live_win_trades": 1, "live_realized_pnl": 10.0,
        "time_stop_min": 360.0, "margin_reject": "",
    }],
    "events": ["entry event"], "ticker": {"kind": "short_ready", "color": "#5aa9ff", "text": "SHORT READY - price below VWAP + short liquidity, x1.13 (3 slots free)"}, "chart": [[100, 102, 99, 101], [101, 103, 100, 100]],
}


async def _mounted(size: tuple[int, int]):
    app = Board(sock_path="/tmp/v14-board-does-not-exist", interval=60)
    app.refresh_snapshot = lambda: None
    context = app.run_test(size=size)
    pilot = await context.__aenter__()
    await pilot.pause()
    app._render(SAMPLE)
    await pilot.pause()
    return app, pilot, context


def test_board_renders_all_rows_on_short_terminal() -> None:
    async def run():
        app, pilot, context = await _mounted((120, 24))
        try:
            assert app._resolved_layout() == "compact"
            assert app.query_one("#slot-table-compact").row_count == 8
            assert app.query_one("#strategy-table-compact").row_count == 1
            assert app.query_one("#compact-view").size.height > 0
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_board_keeps_full_gate_text() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            text = str(app.query_one("#gates-text", textual.widgets.Static).content)
            assert "1H Close > EMA20" in text
            assert "1H ADX 12 < 20" in text
            assert "FUNNEL" in text and "1/4" in text or "C✓ S· V✓ 15m·" in text
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_desk_is_always_visible_and_uses_aligned_columns() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            desk = app.query_one("#strategies-compact")
            assert desk.size.height > 4
            assert desk.border_title == "◉ STRATEGY DESK"
            table = app.query_one("#strategy-table-compact", textual.widgets.DataTable)
            assert table.get_column_index("KEY") < table.get_column_index("WR")
            assert table.get_column_index("WR") < table.get_column_index("PROX")
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_desk_caps_at_fifteen_rows_and_keeps_menu_reachable() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        rows = [dict(SAMPLE["strategies"][0], key=f"STRAT_{idx:02d}",
                     name=f"Strategy {idx}", annual_trades=idx + 1)
                for idx in range(30)]
        try:
            app._render_strategies(dict(SAMPLE, strategies=rows))
            await pilot.pause()
            table = app.query_one("#strategy-table-compact",
                                  textual.widgets.DataTable)
            assert table.row_count == 30  # all remain scrollable
            assert table.size.height == 16  # column labels + 15 strategies
            visible_rows = table.size.height - 1  # DataTable header
            assert visible_rows == 15
            assert table.row_count - visible_rows == table.max_scroll_y
            assert table.max_scroll_y > 0
            details = app.query_one("#details")
            assert details.size.height > 0
            assert details.region.y + details.size.height <= app.size.height - 1
            slots = app.query_one("#slot-table-compact", textual.widgets.DataTable)
            assert slots.row_count == 8
            assert slots.size.height == 9  # header + every slot, including LONG
            assert slots.max_scroll_y == 0
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_board_shows_link_lost_without_engine() -> None:
    async def run():
        app = Board(sock_path="/tmp/v14-board-does-not-exist", interval=60)
        app.refresh_snapshot = lambda: None
        async with app.run_test(size=(80, 20)) as pilot:
            app.last_error = "engine socket not found"
            app._render_offline()
            await pilot.pause()
            text = str(app.query_one("#market-text", textual.widgets.Static).content)
            assert "ENGINE LINK LOST" in text
    asyncio.run(run())


def test_dynamic_text_is_escaped_before_rich_markup() -> None:
    assert _markup("reason [red]") == "reason \\[red]"


def test_compact_board_fits_80x24_and_keeps_columns_aligned() -> None:
    async def run():
        app, pilot, context = await _mounted((80, 24))
        try:
            assert app.compact
            assert app.query_one("#overview").size.height <= 8
            assert app.query_one("#strategies-compact").size.height >= 4
            slot_table = app.query_one("#slot-table-compact")
            assert slot_table.row_count == 8
            assert slot_table.virtual_size.width <= 74
            assert slot_table.size.height == 9  # header + eight slots
            assert slot_table.cell_padding == 0
            assert not app.query_one("Header").display
            assert app._resolved_layout() == "compact"
            table = app.query_one("#strategy-table-compact", textual.widgets.DataTable)
            row = table.get_row_at(0)
            assert len(row[0]) == 4
            assert len(row[1]) == 20
            assert row[0] == " ON "
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_shortcuts_switch_between_cell_and_consolidated_views() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            assert app._resolved_layout() == "compact"
            assert app.query_one("#compact-view").display
            assert not app.query_one("#grid-view").display
            await pilot.press("g")
            await pilot.pause()
            assert app._resolved_layout() == "grid"
            assert app.query_one("#grid-view").display
            assert not app.query_one("#compact-view").display
            await pilot.press("c")
            await pilot.pause()
            assert app._resolved_layout() == "compact"
            assert app.query_one("#compact-view").display
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_view_controls_switch_layout_and_show_active_view() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            bar = app.query_one("#view-toggle")
            assert "CELL" in str(bar.render()) and "DRY" in str(bar.render())
            await pilot.click("#view-toggle", offset=(12, 0))
            await pilot.pause()
            assert app._resolved_layout() == "grid"
            assert "CONSOLIDATED" in str(bar.render())
            await pilot.click("#view-toggle", offset=(2, 0))
            await pilot.pause()
            assert app._resolved_layout() == "compact"
            assert "CELL" in str(bar.render())
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_desk_marks_a_fresh_trigger() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            app.last_snapshot = SAMPLE
            table = app.query_one("#strategy-table", textual.widgets.DataTable)
            row = table.get_row_at(0)
            # The sample trigger timestamp is historical, so it must not leave
            # the desk stuck on TRIGGERED.
            assert row[table.get_column_index("STATE")].strip() == "ARMED"
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_state_distinguishes_triggers_from_mere_proximity() -> None:
    from live.tui.app import _strategy_state

    now = time.time()
    base = {"enabled": True, "in_position": False, "paused": False,
            "proximity_pct": 10.0, "triggered_at": 0.0}
    assert _strategy_state(base) == "NEAR"
    assert _strategy_state({**base, "proximity_pct": 55.0}) == "ARMED"
    assert _strategy_state({**base, "proximity_pct": -5.0}) == "IDLE"
    assert _strategy_state({**base, "triggered_at": now - 5}) == "TRIGGERED"
    assert _strategy_state({**base, "triggered_at": now - 3600}) == "NEAR"


def test_live_and_dry_shortcuts_open_guarded_mode_flow() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        screens: list[ModeScreen] = []
        try:
            def capture(screen, callback=None):
                screens.append(screen)

            app.push_screen = capture
            app.last_snapshot = {**SAMPLE, "dry_run": True}
            app.action_set_live()
            assert screens[-1].target == "live"
            screens.clear()
            app.action_set_dry()
            assert not screens
            app.last_snapshot = {**SAMPLE, "dry_run": False}
            app.action_set_dry()
            assert screens[-1].target == "dry"
            assert app.last_snapshot["dry_run"] is False
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_live_and_dry_controls_open_guarded_mode_flow() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        screens: list[ModeScreen] = []
        try:
            def capture(screen, callback=None):
                screens.append(screen)

            app.push_screen = capture
            app.last_snapshot = {**SAMPLE, "dry_run": True}
            bar = app.query_one("#view-toggle")
            assert "LIVE" in str(bar.render()) and "DRY" in str(bar.render())
            await pilot.click("#view-toggle", offset=(24, 0))
            await pilot.pause()
            assert screens[-1].target == "live"
            screens.clear()
            app.last_snapshot = {**SAMPLE, "dry_run": False}
            app._apply_control_state(app.last_snapshot)
            assert "LIVE" in str(bar.render())
            await pilot.click("#view-toggle", offset=(31, 0))
            await pilot.pause()
            assert screens[-1].target == "dry"
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_board_reopens_credentials_when_engine_needs_them(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        screens: list[ModeScreen] = []
        try:
            def fake_mode_request(*args, **kwargs):
                return {"status": "needs_credentials",
                        "message": "LIVE requires a Gate API key and secret"}

            import live.tui.app as app_module
            monkeypatch.setattr(app_module, "mode_request", fake_mode_request)
            app.push_screen = lambda screen, callback=None: screens.append(screen)
            app.last_snapshot = {**SAMPLE, "dry_run": True}
            await app._apply_mode({"mode": "live"})
            assert screens and screens[-1].target == "live"
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_board_forwards_dry_to_live_without_a_local_exposure_block(
        monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        calls = []
        notes = []
        try:
            def fake_mode_request(mode, sock_path=None, key="", secret=""):
                calls.append((mode, key, secret))
                return {"status": "ok", "message": "LIVE mode enabled"}

            import live.tui.app as app_module
            monkeypatch.setattr(app_module, "mode_request", fake_mode_request)
            app.refresh_snapshot = lambda: None
            app.notify = lambda message, **kwargs: notes.append(message)
            app.last_snapshot = {**SAMPLE, "dry_run": True}
            await app._apply_mode({"mode": "live", "api_key": "k",
                                   "api_secret": "s"})
            assert calls == [("live", "k", "s")]
            assert notes[-1] == "LIVE mode enabled"
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_board_surfaces_live_to_dry_exposure_block(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        notes = []
        try:
            def fake_mode_request(mode, sock_path=None, key="", secret=""):
                return {"status": "error",
                        "message": "Close every slot and the long position "
                                   "before switching mode"}

            import live.tui.app as app_module
            monkeypatch.setattr(app_module, "mode_request", fake_mode_request)
            app.refresh_snapshot = lambda: None
            app.notify = lambda message, **kwargs: notes.append(message)
            app.last_snapshot = {**SAMPLE, "dry_run": False}
            await app._apply_mode({"mode": "dry"})
            assert "close every slot" in notes[-1].lower()
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_ansi_switch_only_closes_board_when_parent_engine_requested_it() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            exits = []
            app.exit = lambda **kwargs: exits.append(kwargs)
            app.ansi_switch_enabled = False
            app.action_switch_ansi()
            assert exits == []
            app.ansi_switch_enabled = True
            app.action_switch_ansi()
            assert exits and exits[-1]["return_code"] == 42
            assert exits[-1]["result"] == "ansi"
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_toggle_key_uses_selected_row(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((80, 24))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "ok"}

        import live.tui.app as app_module
        monkeypatch.setattr(app_module, "request", fake_request)
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render(SAMPLE)
            app.last_snapshot = SAMPLE
            table = app.query_one("#strategy-table", textual.widgets.DataTable)
            table.focus()
            table.cursor_coordinate = (0, 0)
            app.action_toggle_strategy()
            await pilot.pause(0.3)
            assert calls == [("strategy_disable",
                              {"strategy": "CVD_ACCEL_SNIPER"})]
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_header_click_toggles_sort_direction_every_time() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            await pilot.pause(0.2)
            # "ON" is a text column: first click ascending, second descending.
            await pilot.click("#strategy-table", offset=(2, 0))
            await pilot.pause()
            assert app.strategy_sort == "ON"
            assert app.strategy_sort_reverse is False
            await pilot.click("#strategy-table", offset=(2, 0))
            await pilot.pause()
            assert app.strategy_sort == "ON"
            assert app.strategy_sort_reverse is True
            # A different header resets direction instead of inheriting it.
            await pilot.click("#strategy-table", offset=(20, 0))
            await pilot.pause()
            assert app.strategy_sort == "KEY"
            assert app.strategy_sort_reverse is False
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_numeric_sort_uses_actual_values_and_both_directions() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        rows = [
            dict(SAMPLE["strategies"][0], key=f"STRAT_{idx}", annual_trades=freq,
                 max_dd=dd, live_closed_trades=live,
                 live_realized_pnl=pnl, enabled=bool(enabled))
            for idx, (freq, dd, live, pnl, enabled) in enumerate((
                (40, 22.0, 1, -5.0, False),
                (300, 4.0, 9, 75.0, True),
                (120, 11.0, 4, 20.0, True),
            ))
        ]
        try:
            app.strategy_sort = "FREQ"
            app.strategy_sort_reverse = True
            app._render_strategies(dict(SAMPLE, strategies=rows))
            table = app.query_one("#strategy-table", textual.widgets.DataTable)
            assert [table.get_row_at(i)[1].strip() for i in range(3)] == [
                "STRAT_1", "STRAT_2", "STRAT_0"]
            app.strategy_sort_reverse = False
            app._render_strategies(dict(SAMPLE, strategies=rows))
            assert [table.get_row_at(i)[1].strip() for i in range(3)] == [
                "STRAT_0", "STRAT_2", "STRAT_1"]
            for column, expected_desc in (("DD", "STRAT_0"), ("LIVE", "STRAT_1"),
                                          ("LIVE PNL", "STRAT_1")):
                app.strategy_sort = column
                app.strategy_sort_reverse = True
                app._render_strategies(dict(SAMPLE, strategies=rows))
                assert table.get_row_at(0)[1].strip() == expected_desc
            app.strategy_sort = "ON"
            app.strategy_sort_reverse = False
            app._render_strategies(dict(SAMPLE, strategies=rows))
            ordered = [str(table._row_locations.get_key(i).value)
                       for i in range(3)]
            # Ascending ON sort puts enabled strategies (ON=0) first.
            assert ordered == ["STRAT_1", "STRAT_2", "STRAT_0"]
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_every_strategy_header_sorts_both_directions() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        rows = [
            dict(SAMPLE["strategies"][0], key="ALPHA", name="Alpha Strategy",
                 enabled=True, in_position=False, paused=False, tier=2,
                 timeframe="5m", win_rate=61.0, max_dd=12.0,
                 annual_trades=40, tp1_r=1.5, tp2_r=3.0,
                 proximity_pct=-20.0, triggered_at=0.0, weight=70,
                 live_closed_trades=2, live_realized_pnl=-4.0,
                 margin_reject="", reduced=False),
            dict(SAMPLE["strategies"][0], key="BRAVO", name="Bravo Strategy",
                 enabled=False, in_position=False, paused=False, tier=1,
                 timeframe="1h", win_rate=75.0, max_dd=4.0,
                 annual_trades=None, tp1_r=1.8, tp2_r=2.8,
                 proximity_pct=-100.0, triggered_at=0.0, weight=95,
                 live_closed_trades=9, live_realized_pnl=75.0,
                 margin_reject="", reduced=False),
            dict(SAMPLE["strategies"][0], key="CHARLIE", name="Charlie Strategy",
                 enabled=True, in_position=False, paused=False, tier=3,
                 timeframe="15m", win_rate=55.0, max_dd=20.0,
                 annual_trades=300, tp1_r=2.0, tp2_r=4.0,
                 proximity_pct=30.0, triggered_at=time.time() - 5.0, weight=80,
                 live_closed_trades=4, live_realized_pnl=20.0,
                 margin_reject="", reduced=False),
            dict(SAMPLE["strategies"][0], key="DELTA", name="Delta Strategy",
                 enabled=False, in_position=False, paused=True, tier=1,
                 timeframe="1d", win_rate=50.0, max_dd=8.0,
                 annual_trades=120, tp1_r=1.2, tp2_r=2.2,
                 proximity_pct=10.0, triggered_at=0.0, weight=60,
                 live_closed_trades=1, live_realized_pnl=5.0,
                 margin_reject="reduced", reduced=True),
        ]
        expected = {
            "ON": ["ALPHA", "CHARLIE", "BRAVO", "DELTA"],
            "KEY": ["ALPHA", "BRAVO", "CHARLIE", "DELTA"],
            "TIER": ["BRAVO", "DELTA", "ALPHA", "CHARLIE"],
            "TF": ["ALPHA", "CHARLIE", "BRAVO", "DELTA"],
            "NAME": ["ALPHA", "BRAVO", "CHARLIE", "DELTA"],
            "WR": ["DELTA", "CHARLIE", "ALPHA", "BRAVO"],
            "DD": ["BRAVO", "DELTA", "ALPHA", "CHARLIE"],
            "FREQ": ["ALPHA", "DELTA", "CHARLIE", "BRAVO"],
            "R": ["DELTA", "ALPHA", "BRAVO", "CHARLIE"],
            "PROX": ["ALPHA", "DELTA", "CHARLIE", "BRAVO"],
            "STATE": ["DELTA", "CHARLIE", "ALPHA", "BRAVO"],
            "WEIGHT": ["DELTA", "ALPHA", "CHARLIE", "BRAVO"],
            "LIVE": ["DELTA", "ALPHA", "CHARLIE", "BRAVO"],
            "LIVE PNL": ["ALPHA", "DELTA", "CHARLIE", "BRAVO"],
            "STATUS": ["ALPHA", "BRAVO", "CHARLIE", "DELTA"],
        }
        try:
            table = app.query_one("#strategy-table", textual.widgets.DataTable)
            for column, _width, _align in STRATEGY_COLUMNS:
                app.strategy_sort = column
                app.strategy_sort_reverse = False
                app._render_strategies(dict(SAMPLE, strategies=rows))
                ordered = [table._row_locations.get_key(i).value
                           for i in range(len(rows))]
                assert ordered == expected[column], (column, "asc", ordered)

                app.strategy_sort_reverse = True
                app._render_strategies(dict(SAMPLE, strategies=rows))
                ordered = [table._row_locations.get_key(i).value
                           for i in range(len(rows))]
                if column == "FREQ":
                    # Unknown frequency stays last in both directions.
                    assert ordered == ["CHARLIE", "DELTA", "ALPHA", "BRAVO"]
                elif column == "PROX":
                    # The engine's -100 sentinel means "no reading" and stays
                    # last in both directions instead of sorting as a value.
                    assert ordered == ["CHARLIE", "DELTA", "ALPHA", "BRAVO"]
                else:
                    assert ordered == list(reversed(expected[column])), (
                        column, "desc", ordered)
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_strategy_sort_keeps_scroll_position_across_refresh() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        rows = [dict(SAMPLE["strategies"][0], key=f"STRAT_{idx:02d}",
                     name=f"Strategy {idx}", annual_trades=idx + 1)
                for idx in range(40)]
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render_strategies(dict(SAMPLE, strategies=rows))
            await pilot.pause()
            table = app.query_one("#strategy-table", textual.widgets.DataTable)
            table.scroll_to(y=12, animate=False)
            await pilot.pause()
            assert table.scroll_y > 0
            before = table.scroll_y
            app._render_strategies(dict(SAMPLE, strategies=rows))
            await pilot.pause(0.2)
            assert table.scroll_y == before
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_cell_strategy_desk_is_read_only(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "ok"}

        import live.tui.app as app_module
        monkeypatch.setattr(app_module, "request", fake_request)
        try:
            app.refresh_snapshot = lambda: None
            app.last_snapshot = SAMPLE
            # Cell is a read-only summary. Trading stays in Consolidated.
            await pilot.click("#strategy-table-compact", offset=(1, 1))
            await pilot.pause(0.3)
            assert calls == []
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_chart_intensity_scales_with_1h_bar_range() -> None:
    rows = [[100, 101, 99.5, 100.5], [101, 110, 90, 95], [105, 106, 104.9, 105.5]]
    markup = _chart_markup(rows)
    assert "[#3ddc97]" in markup and "[#ff6b6b]" in markup
    assert "▁" in markup and "█" in markup


def test_chart_plot_renders_wide_multirow_candles() -> None:
    rows = [[100, 101, 99.5, 100.5, 1000], [101, 110, 90, 105, 5000], [105, 106, 104.9, 105.5, 2000]]
    lines = _chart_plot(rows, height=6)
    assert len(lines) == 6
    assert "██" in "".join(lines)
    assert len(lines[0]) >= 5  # candle bars use two columns each


def test_consolidated_view_renders_the_1h_chart_panel() -> None:
    async def run():
        app, pilot, context = await _mounted((120, 30))
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render(SAMPLE)
            await pilot.pause()
            text = str(app.query_one("#chart-text", textual.widgets.Static).content)
            assert "CHART" in text and "2 × 1H" in text
            assert "H $103.00" in text and "L $99.00" in text
            chart_panel = app.query_one("#chart")
            assert chart_panel.size.height >= 6
            assert "███" in text
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_rpnl_uses_first_account_read_as_the_baseline() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render(SAMPLE)
            await pilot.pause()
            text = str(app.query_one("#capital-text", textual.widgets.Static).content)
            assert "RPNL" in text
            assert "(+3.08%)" in text
            assert "1.23%" not in text
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_clear_control_sends_expected_action(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "stats cleared"}

        try:
            import live.tui.app as app_module
            monkeypatch.setattr(app_module, "request", fake_request)
            app.layout_mode = "grid"
            app._sync_layout()
            await pilot.pause()
            await pilot.click("#clear-toggle", offset=(2, 0))
            await pilot.pause()
            assert isinstance(app.screen, ClearStatsScreen)
            assert calls == []
            await pilot.click("#cancel-clear")
            await pilot.pause(0.3)
            assert calls == []
            assert not app.query("#quit-toggle")
            assert not app.query("Footer")
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())

def test_cell_slot_double_click_is_read_only(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "closed"}

        import live.tui.app as app_module
        monkeypatch.setattr(app_module, "request", fake_request)
        try:
            app.refresh_snapshot = lambda: None
            app.last_snapshot = SAMPLE
            table = app.query_one("#slot-table-compact", textual.widgets.DataTable)
            app.layout_mode = "compact"
            app._sync_layout()
            await pilot.pause()
            # Cell is display-only; the consolidated ledger owns slot closing.
            await pilot.click("#slot-table-compact", offset=(2, 1), times=2)
            await pilot.pause(0.3)
            assert calls == []
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_cell_view_is_a_read_only_summary(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "ok"}

        import live.tui.app as app_module
        monkeypatch.setattr(app_module, "request", fake_request)
        try:
            app.layout_mode = "compact"
            app._sync_layout()
            app._render(SAMPLE)
            await pilot.pause()
            assert app.query_one("#chart-compact")
            assert app.query_one("#detail-tabs")
            app.action_close_slot(1)
            app.action_toggle_strategy()
            app.action_clear_stats()
            await pilot.pause(0.2)
            assert calls == []
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_consolidated_slot_rows_double_click_closes_each_slot(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "closed"}

        import live.tui.app as app_module
        monkeypatch.setattr(app_module, "request", fake_request)
        try:
            app.refresh_snapshot = lambda: None
            slots = [
                dict(SAMPLE["slots"][0], slot_no=slot_no, long=slot_no == 8,
                     occupied=True, strategy=f"STRAT_{slot_no:02d}")
                for slot_no in range(1, 9)
            ]
            app.last_snapshot = dict(SAMPLE, slots=slots, long_active=True)
            app.layout_mode = "grid"
            app._sync_layout()
            app._render_slots(app.last_snapshot)
            await pilot.pause()
            table = app.query_one("#slot-table", textual.widgets.DataTable)
            for slot_no in range(1, 9):
                row = table.get_row_index(str(slot_no))
                # The table is 9 rows tall (header + 8 slots), so the last
                # slot sits on the bottom border. The widget's own click
                # handler resolves that border to the final row; exercise the
                # same handler without relying on pixel offsets that move
                # when the book-depth panel changes the ledger width.
                table.cursor_coordinate = textual.coordinate.Coordinate(row, 0)
                table.app._close_slot_row(str(slot_no))
                await pilot.pause(0.05)
                assert calls[-1] == ("close_slot", {"slot": slot_no})
            assert calls == [("close_slot", {"slot": slot_no})
                             for slot_no in range(1, 9)]
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_execution_panel_double_click_flattens_broker(monkeypatch) -> None:
    async def run():
        app, pilot, context = await _mounted((190, 55))
        calls = []

        def fake_request(action, sock_path=None, **payload):
            calls.append((action, payload))
            return {"status": "ok", "message": "flattened"}

        import live.tui.app as app_module
        monkeypatch.setattr(app_module, "request", fake_request)
        try:
            app.refresh_snapshot = lambda: None
            app.layout_mode = "grid"
            app._sync_layout()
            await pilot.pause()
            await pilot.click("#status", offset=(2, 2), times=2)
            await pilot.pause(0.3)
            assert calls == [("close_broker", {"force": True})]
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_bottom_controls_are_one_contiguous_line() -> None:
    async def run():
        app, pilot, context = await _mounted((80, 24))
        try:
            view = app.query_one("#view-toggle")
            clear = app.query_one("#clear-toggle")
            header = app.query_one("Header")
            assert view.region.y == clear.region.y
            assert clear.region.x == view.region.x + view.region.width
            assert view.region.y == 0
            assert header.region.y <= 1
            assert header.display is False
            assert not app.query("#control-spacer")
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_cell_view_has_a_broker_tab_and_balanced_mid_panels() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            assert app.query_one("#tab-broker")
            assert app.query_one("#status-compact")
            app.layout_mode = "grid"
            app._sync_layout()
            await pilot.pause()
            status = app.query_one("#status")
            chart = app.query_one("#chart")
            assert chart.size.width >= status.size.width
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_broker_summary_is_visible_in_both_views() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            app._render(SAMPLE)
            await pilot.pause()
            compact = str(app.query_one(
                "#broker-compact-text", textual.widgets.Static).content)
            assert ("DRY" in compact or "LIVE" in compact)
            assert "NOTIONAL" in compact
            await pilot.press("g")
            await pilot.pause(0.2)
            broker = str(app.query_one(
                "#broker-text", textual.widgets.Static).content)
            assert ("DRY" in broker or "LIVE" in broker)
            assert "MARGIN" in broker
            assert app.query_one("#broker").size.height > 3
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_short_terminal_keeps_nine_and_sixteen_line_tables() -> None:
    async def run():
        app, pilot, context = await _mounted((120, 30))
        rows = [dict(SAMPLE["strategies"][0], key=f"STRAT_{idx:02d}",
                     name=f"Strategy {idx}", annual_trades=idx + 1)
                for idx in range(30)]
        try:
            app._render_strategies(dict(SAMPLE, strategies=rows))
            await pilot.pause()
            assert app.query_one("#slot-table-compact").size.height == 9
            assert app.query_one("#strategy-table-compact").size.height == 16
            app.layout_mode = "grid"
            app._sync_layout()
            await pilot.pause()
            assert app.query_one("#slot-table").size.height == 9
            assert app.query_one("#strategy-table").size.height == 16
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_consolidated_ledger_and_desk_have_exact_table_heights() -> None:
    async def run():
        app, pilot, context = await _mounted((190, 55))
        rows = [dict(SAMPLE["strategies"][0], key=f"STRAT_{idx:02d}",
                     name=f"Strategy {idx}", annual_trades=idx + 1)
                for idx in range(30)]
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render_strategies(dict(SAMPLE, strategies=rows))
            await pilot.pause()
            slot_table = app.query_one("#slot-table",
                                       textual.widgets.DataTable)
            strategy_table = app.query_one("#strategy-table",
                                           textual.widgets.DataTable)
            assert slot_table.size.height == 9  # header + eight slots
            assert slot_table.row_count == 8
            assert slot_table.max_scroll_y == 0
            assert strategy_table.size.height == 16  # header + 15 strategies
            assert strategy_table.row_count == 30
            assert strategy_table.max_scroll_y > 0
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_proximity_sentinel_is_displayed_as_missing_and_sorts_last() -> None:
    from live.tui.app import _proximity_value

    assert _proximity_value({"proximity_pct": -100.0}) is None
    assert _proximity_value({"proximity_pct": None}) is None
    assert _proximity_value({"proximity_pct": -99.9}) == -99.9


def test_strategy_unchanged_refresh_updates_cells_in_place() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render_strategies(SAMPLE)
            await pilot.pause()
            table = app.query_one("#strategy-table",
                                  textual.widgets.DataTable)
            row_key = next(iter(table.rows))
            before = id(table._data[row_key])
            updates_before = table._update_count
            app._render_strategies(SAMPLE)
            await pilot.pause(0.1)
            assert table._update_count == updates_before
            assert id(table._data[row_key]) == before
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_tables_expose_visible_scrollbars() -> None:
    async def run():
        app, pilot, context = await _mounted((160, 45))
        try:
            for selector in ("#slot-table", "#slot-table-compact",
                             "#strategy-table", "#strategy-table-compact"):
                table = app.query_one(selector, textual.widgets.DataTable)
                styles = table.styles
                assert int(styles.scrollbar_size_vertical) >= 1
                assert int(styles.scrollbar_size_horizontal) >= 1
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_execution_panel_has_status_emoji_and_capital_math_is_consistent() -> None:
    async def run():
        app, pilot, context = await _mounted((190, 55))
        try:
            app.layout_mode = "grid"
            app._sync_layout()
            app._render(SAMPLE)
            await pilot.pause()
            text = str(app.query_one("#status-text", textual.widgets.Static).content)
            for icon in ("🟡 FILT", "🔴 BLOCK", "🧭", "⚪ STANDBY", "📌", "⏳", "💰"):
                assert icon in text
            capital = str(app.query_one("#capital-text", textual.widgets.Static).content)
            # RPNL 123.4 / start margin 4000 = 3.085% -> +3.08% at display precision
            assert "(+3.08%)" in capital
            # win rate 3/4 = 75.0%
            assert "75.0% (3/4)" in capital
        finally:
            await context.__aexit__(None, None, None)
    asyncio.run(run())


def test_newer_release_reexecs_textual_board_with_its_view(monkeypatch) -> None:
    app = Board(sock_path="/tmp/custom-engine.sock", interval=2.5)
    app._running_version = "v14.9.46"
    app.layout_mode = "grid"
    calls = []

    def fake_execv(executable, argv):
        calls.append((executable, argv))
        raise SystemExit(0)

    monkeypatch.setattr("live.tui.app.os.execv", fake_execv)
    monkeypatch.setattr(app, "_installed_version", lambda: "v14.9.47")
    try:
        app._restart_after_update()
    except SystemExit:
        pass
    assert len(calls) == 1
    executable, argv = calls[0]
    assert executable == sys.executable
    assert argv[0] == sys.executable
    assert argv[1].endswith("v14_board.py")
    assert argv[argv.index("--socket") + 1] == "/tmp/custom-engine.sock"
    assert argv[argv.index("--interval") + 1] == "2.5"
    assert argv[argv.index("--layout") + 1] == "grid"


@pytest.mark.parametrize("installed", ["v14.9.46", "v14.9.45", "", "invalid"])
def test_same_or_older_release_does_not_restart_board(monkeypatch,
                                                      installed) -> None:
    app = Board(sock_path="/tmp/custom-engine.sock", interval=2.5)
    app._running_version = "v14.9.46"
    calls = []
    monkeypatch.setattr("live.tui.app.os.execv",
                        lambda *args: calls.append(args))
    monkeypatch.setattr(app, "_installed_version", lambda: installed)
    app._restart_after_update()
    assert calls == []
