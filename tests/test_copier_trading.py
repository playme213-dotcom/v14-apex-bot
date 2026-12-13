import asyncio

from live.copier_trading import (CopierTradingError, copier_rental_is_active,
                                 mirror_source_cancel, mirror_source_order,
                                 prepare_copier_account)
from live.copier_wallet import CopierWallet


class FakeFollower:
    def __init__(self):
        self.orders = []
        self.cancelled = []
        self.positions = []
        self.open_orders = []
        self.mode = None
        self.leverage = None
        self.margin_mode = None
        self.leverage_result = None

    def amount_to_precision(self, market, amount):
        return f"{amount:.3f}"

    async def create_order(self, market, kind, side, amount, price, params):
        order_id = f"follower-{len(self.orders) + 1}"
        self.orders.append((market, kind, side, amount, price, params, order_id))
        if params.get("stopLossPrice") or params.get("triggerPrice"):
            self.open_orders.append({"id": order_id})
        return {"id": order_id}

    async def cancel_order(self, order_id, market, params):
        self.cancelled.append((order_id, market, params))
        self.open_orders = [order for order in self.open_orders
                            if order.get("id") != order_id]

    async def fetch_positions(self, markets=None):
        return self.positions

    async def fetch_open_orders(self, market=None, params=None):
        return self.open_orders

    async def set_position_mode(self, hedged, market):
        self.mode = (hedged, market)

    async def set_leverage(self, leverage, market, params=None):
        self.leverage = (leverage, market)
        self.margin_mode = (params or {}).get("marginMode")
        return self.leverage_result or {
            "leverage": str(leverage), "pos_margin_mode": "isolated",
            "cross_leverage_limit": "0"}


def test_rental_is_active_only_with_paid_current_billing_state():
    row = {"status": "approved", "slot": 2, "billing_next_at": 1010}
    assert not copier_rental_is_active(row, 1000)  # no paid rental start recorded

    row.update({"new_entries_disabled": False, "rental_stopped": False,
                "rental_initial_charge_pending": False,
                "rental_balance_depleted": False, "exit_requested": False,
                "rental_started_at": 900, "rental_start_minute": 15})
    assert copier_rental_is_active(row, 1000)
    assert not copier_rental_is_active(row, 1010)

    row["billing_next_at"] = 1100
    row["new_entries_disabled"] = True
    assert not copier_rental_is_active(row, 1000)


def test_prepare_copier_account_requires_flat_position_and_order_books():
    follower = FakeFollower()
    asyncio.run(prepare_copier_account(follower, "SOL/USDT:USDT", 5))
    assert follower.mode == (True, "SOL/USDT:USDT")
    assert follower.leverage == (5, "SOL/USDT:USDT")
    assert follower.margin_mode == "isolated"

    follower.positions = [{"symbol": "SOL/USDT:USDT", "contracts": 0.1}]
    try:
        asyncio.run(prepare_copier_account(follower, "SOL/USDT:USDT", 5))
    except CopierTradingError as exc:
        assert "untracked open position" in str(exc)
    else:
        raise AssertionError("copier setup accepted untracked position")


def test_source_setup_skips_flat_check_when_sleeves_are_open():
    follower = FakeFollower()
    follower.positions = [{"symbol": "ACCELINK/USDT:USDT", "contracts": 73.0}]
    follower.open_orders = [{"id": "stop-1", "symbol": "ACCELINK/USDT:USDT"}]

    asyncio.run(prepare_copier_account(
        follower, "SOL/USDT:USDT", 5, require_flat=False))

    assert follower.mode == (True, "SOL/USDT:USDT")
    assert follower.leverage == (5, "SOL/USDT:USDT")
    assert follower.margin_mode == "isolated"


def test_prepare_copier_account_fails_closed_when_gate_reports_cross_margin():
    follower = FakeFollower()
    follower.leverage_result = {"leverage": "0", "cross_leverage_limit": "5"}
    try:
        asyncio.run(prepare_copier_account(follower, "SOL/USDT:USDT", 5))
    except CopierTradingError as exc:
        assert "requested copier leverage" in str(exc) or "cross margin" in str(exc)
    else:
        raise AssertionError("copier setup accepted a cross-margin Gate response")


def test_new_trade_scales_by_margin_and_reuses_ratio_for_stop_and_exit(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    follower = FakeFollower()
    entry = asyncio.run(mirror_source_order(
        follower, wallet, "u1", "SOL/USDT:USDT", "market", "sell", 10,
        None, {"reduceOnly": False}, source_order_id="source-entry",
        source_trade_id="slot:1",
        master_available=1000, follower_available=500))

    assert entry["ratio"] == 0.5
    assert entry["amount"] == 5
    assert wallet.open_copier_positions("u1")[0]["contracts"] == 5

    asyncio.run(mirror_source_order(
        follower, wallet, "u1", "SOL/USDT:USDT", "market", "buy", 10,
        None, {"reduceOnly": True, "stopLossPrice": 150},
        source_trade_id="slot:1", source_order_id="source-stop", master_available=1,
        follower_available=1))
    assert follower.orders[-1][3] == 5
    assert wallet.copier_order_id("u1", "source-stop") == "follower-2"
    assert wallet.open_copier_positions("u1")[0]["protective_orders"] == ["follower-2"]
    assert asyncio.run(mirror_source_cancel(
        follower, wallet, "u1", "source-stop", "SOL/USDT:USDT", {"trigger": True}))
    assert follower.cancelled == [("follower-2", "SOL/USDT:USDT", {"trigger": True})]

    asyncio.run(mirror_source_order(
        follower, wallet, "u1", "SOL/USDT:USDT", "market", "buy", 4,
        None, {"reduceOnly": True}, source_order_id="source-partial-exit",
        source_trade_id="slot:1",
        master_available=1, follower_available=1))
    assert follower.orders[-1][3] == 2
    assert wallet.open_copier_positions("u1")[0]["contracts"] == 3

    asyncio.run(mirror_source_order(
        follower, wallet, "u1", "SOL/USDT:USDT", "market", "buy", 6,
        None, {"reduceOnly": True}, source_order_id="source-final-exit",
        source_trade_id="slot:1",
        master_available=1, follower_available=1))
    assert wallet.open_copier_positions("u1") == []
    assert wallet.copier_ratio("u1", "SOL/USDT:USDT", "short", "slot:1") is None


def test_aggregate_exit_closes_only_the_copied_side(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    follower = FakeFollower()
    for slot, amount in (("slot:1", 2), ("slot:2", 3)):
        asyncio.run(mirror_source_order(
            follower, wallet, "u1", "SOL/USDT:USDT", "market", "sell", amount,
            None, {"reduceOnly": False}, source_trade_id=slot,
            source_order_id=f"entry-{slot}", master_available=1000,
            follower_available=500))

    asyncio.run(mirror_source_order(
        follower, wallet, "u1", "SOL/USDT:USDT", "market", "buy", 5,
        None, {"reduceOnly": True}, source_trade_id="__aggregate_flatten__",
        source_order_id="aggregate-exit", master_available=1,
        follower_available=1))
    assert wallet.open_copier_positions("u1") == []


def test_slot_exit_does_not_reduce_another_copied_trade(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    follower = FakeFollower()
    for slot in ("slot:1", "slot:2"):
        asyncio.run(mirror_source_order(
            follower, wallet, "u1", "SOL/USDT:USDT", "market", "sell", 2,
            None, {"reduceOnly": False}, source_trade_id=slot,
            source_order_id=f"entry-{slot}", master_available=1000,
            follower_available=500))

    asyncio.run(mirror_source_order(
        follower, wallet, "u1", "SOL/USDT:USDT", "market", "buy", 2,
        None, {"reduceOnly": True}, source_trade_id="slot:1",
        source_order_id="exit-slot-1", master_available=1,
        follower_available=1))
    open_positions = wallet.open_copier_positions("u1")
    assert len(open_positions) == 1
    assert open_positions[0]["trade_id"] == "slot:2"
    assert open_positions[0]["contracts"] == 1


def test_duplicate_source_order_is_idempotent(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    follower = FakeFollower()
    arguments = dict(
        follower=follower, wallet=wallet, user_id="u1", market="SOL/USDT:USDT",
        order_type="market", side="sell", amount=2, price=None,
        params={"reduceOnly": False}, source_trade_id="slot:1",
        source_order_id="source-1", master_available=1000, follower_available=500)
    first = asyncio.run(mirror_source_order(**arguments))
    duplicate = asyncio.run(mirror_source_order(**arguments))
    assert first["order_id"] == duplicate["order_id"]
    assert duplicate["duplicate"] is True
    assert len(follower.orders) == 1
    assert wallet.open_copier_positions("u1")[0]["contracts"] == 1
