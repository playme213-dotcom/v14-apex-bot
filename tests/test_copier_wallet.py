import json

import pytest

from live.copier_wallet import (CopierWallet, WalletError,
                                credit_amount_units,
                                fetch_trx_prices, fetch_trx_usdt_price,
                                rental_minute_cost)


def test_deposit_values_trx_in_usdt_and_rejects_replay(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    credited = wallet.credit_deposit("u1", "a" * 64, 5_000_000, 0.272, 123)
    assert credited == 1_360_000_000
    assert wallet.balance_units("u1") == 1_360_000_000
    with pytest.raises(WalletError, match="already credited"):
        wallet.credit_deposit("u2", "a" * 64, 5_000_000, 0.272, 123)
    assert wallet.balance_units("u2") == 0


def test_minute_charge_is_idempotent_and_balance_checked(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    wallet.credit_deposit("u1", "b" * 64, 20_000_000, 1.0, 123)
    assert wallet.charge_minute("u1", 100, 136_666)
    assert wallet.charge_minute("u1", 100, 136_666)
    assert wallet.balance_units("u1") == 19_999_863_334
    assert not wallet.charge_minute("poor", 100, 136_666)


def test_sixty_minute_charges_equal_hourly_rate():
    assert sum(rental_minute_cost(n) for n in range(120, 180)) == 8_200_000


def test_database_file_permissions_are_private(tmp_path):
    path = tmp_path / "wallet.db"
    CopierWallet(path)
    assert path.stat().st_mode & 0o777 == 0o600


def test_copier_position_ledger_updates_open_trade_and_protection_ids(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    wallet.record_copier_position("u1", "trade-1", "SOL/USDT:USDT",
                                  "long", 1.5, ["sl-1", {"id": "tp-1"}])
    assert wallet.open_copier_positions("u1") == [{
        "trade_id": "trade-1", "market": "SOL/USDT:USDT", "side": "long",
        "contracts": 1.5, "protective_orders": ["sl-1", "tp-1"],
    }]

    wallet.record_copier_position("u1", "trade-1", "SOL/USDT:USDT",
                                  "short", 0.75, ["sl-2"])
    assert wallet.open_copier_positions("u1")[0]["side"] == "short"
    assert wallet.open_copier_positions("u1")[0]["contracts"] == 0.75
    assert wallet.open_copier_positions("u1")[0]["protective_orders"] == ["sl-2"]

    wallet.mark_copier_positions_closed("u1", ["trade-1"])
    assert wallet.open_copier_positions("u1") == []


@pytest.mark.parametrize("contracts", [0, -1, float("nan"), "bad"])
def test_copier_position_ledger_rejects_invalid_contract_amount(tmp_path, contracts):
    wallet = CopierWallet(tmp_path / "wallet.db")
    with pytest.raises(WalletError, match="invalid tracked copier position"):
        wallet.record_copier_position("u1", "trade-1", "SOL/USDT:USDT",
                                      "long", contracts)


def test_copier_position_ledger_rejects_unknown_protection_id(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    with pytest.raises(WalletError, match="invalid tracked protective order"):
        wallet.record_copier_position("u1", "trade-1", "SOL/USDT:USDT",
                                      "long", 1.0, [{"other": "value"}])


def test_admin_credit_is_atomic_and_audited(tmp_path):
    wallet = CopierWallet(tmp_path / "wallet.db")
    amount = credit_amount_units("12.345678901")

    assert amount == 12_345_678_901
    assert wallet.admin_credit("admin-1", "user-1", amount) == amount
    assert wallet.admin_credit("admin-1", "user-1", 1_000_000_000) == 13_345_678_901

    with wallet._connect() as db:
        rows = db.execute("SELECT admin_id,user_id,amount_units FROM admin_credits "
                          "ORDER BY adjustment_id").fetchall()
    assert [tuple(row) for row in rows] == [
        ("admin-1", "user-1", amount),
        ("admin-1", "user-1", 1_000_000_000),
    ]


@pytest.mark.parametrize("amount", ["0", "-1", "NaN", "Infinity", "0.0000000001"])
def test_credit_amount_parser_rejects_invalid_precision_or_value(amount):
    with pytest.raises(WalletError):
        credit_amount_units(amount)


class Response:
    def __init__(self, data):
        self.data = json.dumps(data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _limit=-1):
        return self.data


def test_price_feed_requires_fresh_quote():
    def opener(_req, timeout):
        assert timeout == 8
        return Response({"tron": {"usd": 0.25, "php": 14.0,
                                   "last_updated_at": 1000}})

    assert fetch_trx_prices(opener=opener, now=1100) == (0.25, 14.0)
    assert fetch_trx_usdt_price(opener=opener, now=1100) == 0.25
    with pytest.raises(WalletError, match="stale"):
        fetch_trx_usdt_price(opener=opener, now=1400)
