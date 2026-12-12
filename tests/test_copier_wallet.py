import json

import pytest

from live.copier_wallet import (CopierWallet, WalletError,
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
