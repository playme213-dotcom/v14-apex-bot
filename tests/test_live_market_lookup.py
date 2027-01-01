"""Focused tests for the live-market position/close lookup table."""

import asyncio
import json

from live.slot_engine import PluginSlotEngine


class FakeExchange:
    def __init__(self, history):
        self.history = history
        self.calls = 0

    async def fetch_positions_history(self, symbols, since, limit):
        self.calls += 1
        return list(self.history)


def _engine(tmp_path, history=None):
    engine = object.__new__(PluginSlotEngine)
    engine._live_market_closes = {}
    engine._live_market_positions = {}
    engine._live_market_lookup_path = tmp_path / "live_market_lookup.json"
    engine.exchange = FakeExchange(history or [])
    return engine


def _big_and_stray():
    opened = 1798814434.0
    big = {
        "side": "long", "timestamp": opened * 1000,
        "contracts": 24.0, "realizedPnl": -5.2987401,
        "info": {
            "long_price": "1007.7908333333333333", "short_price": "986.71",
            "pnl_pnl": "-5.1803349", "pnl_fee": "-0.1184052",
            "accum_size": "24", "time": 1798843377,
        },
    }
    stray = {
        "side": "long", "timestamp": 1798843379 * 1000,
        "contracts": 1.0, "realizedPnl": -0.02597565,
        "info": {
            "long_price": "988.37", "short_price": "986.76",
            "pnl_pnl": "-0.02104", "pnl_fee": "-0.0049338",
            "accum_size": "1", "time": 1798843382,
        },
    }
    return opened, [stray, big]


def test_lookup_matches_the_big_close_by_open_time(tmp_path):
    opened, history = _big_and_stray()
    engine = _engine(tmp_path, history)
    rec = asyncio.run(engine._lookup_live_market_close(
        "ZEC/USDT:USDT", "long", entry_ts=opened,
        entry_price=1007.79, size=24.0))
    assert rec is not None
    # The 24-contract position that opened at `opened` wins over the stray.
    assert abs(rec["exit_price"] - 986.71) < 1e-6
    assert abs(rec["realized_pnl"] - (-5.2987401)) < 1e-6
    assert rec["first_open_at"] == opened
    saved = json.loads(engine._live_market_lookup_path.read_text())
    assert "ZEC/USDT:USDT|long" in saved["closes"]


def test_lookup_uses_cache_without_second_exchange_call(tmp_path):
    opened, history = _big_and_stray()
    engine = _engine(tmp_path, history)
    first = asyncio.run(engine._lookup_live_market_close(
        "ZEC/USDT:USDT", "long", entry_ts=opened, entry_price=1007.79))
    calls = engine.exchange.calls
    second = asyncio.run(engine._lookup_live_market_close(
        "ZEC/USDT:USDT", "long", entry_ts=opened, entry_price=1007.79))
    assert engine.exchange.calls == calls  # cached, no re-fetch
    assert first["realized_pnl"] == second["realized_pnl"]


def test_refresh_positions_builds_market_side_table(tmp_path):
    engine = _engine(tmp_path)
    rows = [{
        "symbol": "XAG/USDT:USDT", "side": "long", "contracts": 80.0,
        "entryPrice": 42.38, "markPrice": 42.26, "unrealizedPnl": -0.013,
    }, {
        "symbol": "MSTR/USDT:USDT", "side": "short", "contracts": 37.0,
        "entryPrice": 63.45, "markPrice": 61.37, "unrealizedPnl": 0.75,
    }]
    engine._refresh_live_market_position_lookup(rows)
    assert engine._live_market_position_for(
        "XAG/USDT:USDT", "long")["contracts"] == 80.0
    mstr = engine._live_market_position_for("MSTR/USDT:USDT", "short")
    assert mstr["mark_price"] == 61.37


def test_book_sub_close_books_net_pnl_into_daily(tmp_path):
    engine = _engine(tmp_path)
    engine.daily_realized_pnl = 0.0
    engine.daily_pnl_stop_enabled = True
    recorded = {}

    engine._sub_market_governor_record = lambda slot, price: recorded.setdefault(
        "gov", price)
    engine._journal_trade = lambda **kw: recorded.setdefault("journal", kw)
    engine._daily_pnl_reset_if_new_day = lambda: None
    engine._check_daily_pnl_rest = lambda pnl, src: recorded.setdefault(
        "rest", (pnl, src))

    slot = {
        "market": "ZEC/USDT:USDT", "side": "long", "entry_price": 1007.79,
        "size": 24.0, "contract_size": 0.01, "opened_at": 1798814434.0,
        "strategy": "SUB_TRAFFIC", "paper": False,
    }
    net = engine._book_sub_market_close(
        11, slot, reason="FLATTENED", exit_price=986.71,
        gross_pnl=-5.1803349, fees=0.1184052, net_pnl=-5.2987401)
    assert abs(net - (-5.2987401)) < 1e-9
    assert abs(engine.daily_realized_pnl - (-5.2987401)) < 1e-9
    assert abs(recorded["journal"]["pnl_usd"] - (-5.2987401)) < 1e-9
    assert recorded["journal"]["exit_reason"] == "FLATTENED"
    assert recorded["rest"] == (-5.2987401, "SUB")
