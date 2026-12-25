from types import SimpleNamespace

import pytest

from live.slot_engine import ENGINE, PluginSlotEngine


def test_fee_adjusted_pnl_deducts_maker_and_taker_fees():
    engine = object.__new__(PluginSlotEngine)

    parts = engine._fee_adjusted_pnl_components(
        entry=100.0, price=110.0, size=2.0, side="long")

    assert parts["gross"] == pytest.approx(20.0)
    assert parts["entry_fee"] == pytest.approx(
        100.0 * 2.0 * ENGINE.MAKER_FEE_PCT)
    assert parts["exit_fee"] == pytest.approx(
        110.0 * 2.0 * ENGINE.TAKER_FEE_PCT)
    assert parts["fees"] == pytest.approx(
        parts["entry_fee"] + parts["exit_fee"])
    assert parts["net"] == pytest.approx(parts["gross"] - parts["fees"])


def test_daily_pnl_return_pct_uses_current_equity():
    engine = object.__new__(PluginSlotEngine)
    engine.account_equity = 1000.0
    engine.free_margin = 0.0
    engine.daily_realized_pnl = 25.0

    assert engine._daily_pnl_return_pct() == pytest.approx(2.5)


def test_dashboard_snapshot_exposes_daily_and_net_upnl_percentages(monkeypatch):
    monkeypatch.setattr(
        ENGINE.V14MultiSlotPortfolioEngine,
        "dashboard_snapshot",
        lambda self: {
            "price": 110.0,
            "slots": [{
                "slot_no": 1,
                "occupied": True,
                "entry": 100.0,
                "size": 1.0,
                "sl_dist": 5.0,
                "entry_time": 0.0,
            }],
            "broker": {},
            "totals": {},
        },
    )
    engine = object.__new__(PluginSlotEngine)
    engine.market = "SOL/USDT:USDT"
    engine.dry_run = False
    engine.current_price = 110.0
    engine.slots = {1: SimpleNamespace(
        occupied=True, direction="short", contract_size=1.0)}
    engine.sub_market_slots = {11: {
        "status": "open",
        "side": "long",
        "entry_price": 100.0,
        "mark_price": 110.0,
        "size": 1.0,
        "contract_size": 1.0,
        "notional": 100.0,
        "unrealized_pnl": 0.0,
    }}
    engine.account_equity = 1000.0
    engine.free_margin = 500.0
    engine.daily_realized_pnl = 25.0

    snapshot = engine.dashboard_snapshot()
    broker = snapshot["broker"]

    expected_fees = (
        100.0 * ENGINE.MAKER_FEE_PCT + 110.0 * ENGINE.TAKER_FEE_PCT
        + 100.0 * ENGINE.MAKER_FEE_PCT + 110.0 * ENGINE.TAKER_FEE_PCT)
    assert broker["gross_upnl"] == pytest.approx(0.0)
    assert broker["fees"] == pytest.approx(expected_fees)
    assert broker["upnl"] == pytest.approx(-expected_fees)
    assert broker["upnl_pct"] == pytest.approx(
        -expected_fees / 1000.0 * 100.0)
    assert snapshot["totals"]["daily_pct"] == pytest.approx(2.5)
    assert snapshot["totals"]["net_upnl_pct"] == pytest.approx(
        -expected_fees / 1000.0 * 100.0)


def test_textual_capital_panel_shows_both_percentages():
    pytest.importorskip("textual")
    from live.tui.app import Board

    board = object.__new__(Board)
    board.compact = False
    captured = {}
    board._query_text = lambda name, value: captured.setdefault(name, value)

    Board._render_capital(board, {
        "equity": 1000.0,
        "free_margin": 500.0,
        "totals": {
            "realized": 0.0,
            "daily": 25.0,
            "daily_pct": 2.5,
            "upnl": -5.0,
            "closed_trades": 2,
            "win_trades": 1,
            "notional": 200.0,
            "max_notional": 1000.0,
            "notional_util_pct": 20.0,
            "margin": 100.0,
        },
        "broker": {
            "upnl": -6.5,
            "upnl_pct": -3.25,
            "sub_upnl": 0.0,
            "sub_notional": 0.0,
            "sub_margin": 0.0,
            "sub_short_open": 0,
            "sub_long_open": 0,
        },
    })

    rendered = captured["capital"].plain
    assert "TODAY" in rendered and "+2.50%" in rendered
    assert "NET UPNL" in rendered and "-0.65%" in rendered


def test_remote_monitor_upnl_pct_uses_equity_fallback():
    from live.follower_onboarding import MONITOR_HTML

    assert "num(netUpnl)/num(d.equity)*100" in MONITOR_HTML
    assert "num(netUpnl)/netEntry*100" not in MONITOR_HTML
