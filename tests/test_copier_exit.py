import asyncio

import pytest

from live.copier_exit import CopierExitError, close_tracked_copier_positions


class FakeExchange:
    def __init__(self, sizes):
        self.sizes = list(sizes)
        self.orders = []
        self.cancelled = []
        self.position_reads = 0
        self.open_orders = []

    async def fetch_positions(self, markets):
        assert markets == ["SOL/USDT:USDT"]
        index = min(self.position_reads, len(self.sizes) - 1)
        self.position_reads += 1
        return [{"symbol": markets[0], "side": side, "contracts": size}
                for side, size in self.sizes[index].items()]

    async def create_order(self, market, kind, side, amount, params):
        self.orders.append((market, kind, side, amount, params))

    async def cancel_order(self, order_id, market, params):
        self.cancelled.append((order_id, market, params))

    async def fetch_open_orders(self, market, params=None):
        return list(self.open_orders)


def test_stop_closes_tracked_position_reduce_only_then_clears_protection(monkeypatch):
    monkeypatch.setattr("live.copier_exit.asyncio.sleep", _no_sleep)
    exchange = FakeExchange([{"long": 1.5}, {}])
    result = asyncio.run(close_tracked_copier_positions(
        exchange, "SOL/USDT:USDT", [{"trade_id": "t1", "side": "long",
                                     "contracts": 1.5,
                                     "protective_orders": ["sl-1", "tp-1"]}],
        verify_delay=0))

    assert result["closed"]
    assert exchange.orders == [(
        "SOL/USDT:USDT", "market", "sell", 1.5,
        {"reduceOnly": True, "text": "t-copier-stop"})]
    assert {row[0] for row in exchange.cancelled} == {"sl-1", "tp-1"}


def test_stop_refuses_untracked_positions_without_sending_orders():
    exchange = FakeExchange([{"short": 2.0}])
    with pytest.raises(CopierExitError, match="untracked short exposure"):
        asyncio.run(close_tracked_copier_positions(
            exchange, "SOL/USDT:USDT", [{"trade_id": "t1", "side": "short",
                                         "contracts": 1.0}], verify_delay=0))
    assert not exchange.orders


def test_stop_refuses_untracked_manual_position_when_trade_ledger_empty():
    exchange = FakeExchange([{"long": 0.2}])
    with pytest.raises(CopierExitError, match="untracked long exposure"):
        asyncio.run(close_tracked_copier_positions(
            exchange, "SOL/USDT:USDT", [], verify_delay=0))
    assert not exchange.orders


def test_stop_keeps_seat_safe_when_market_close_does_not_verify_flat():
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("live.copier_exit.asyncio.sleep", _no_sleep)
    exchange = FakeExchange([{"long": 1.0}])
    with pytest.raises(CopierExitError, match="did not verify flat"):
        asyncio.run(close_tracked_copier_positions(
            exchange, "SOL/USDT:USDT", [{"trade_id": "t1", "side": "long",
                                         "contracts": 1.0}],
            verify_attempts=2, verify_delay=0))
    assert not exchange.cancelled
    monkeypatch.undo()


def test_stop_refuses_to_release_when_untracked_open_order_remains():
    exchange = FakeExchange([{}, {}])
    exchange.open_orders = [{"id": "manual-order"}]
    with pytest.raises(CopierExitError, match="open orders remain"):
        asyncio.run(close_tracked_copier_positions(
            exchange, "SOL/USDT:USDT", [], verify_delay=0))


async def _no_sleep(_seconds):
    return None
