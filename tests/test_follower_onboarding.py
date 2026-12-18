import http.client
import json
import os
import ssl
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from live.follower_onboarding import (
    EnrollmentError,
    PortalError,
    build_handler,
    confirm_topup,
    create_https_server,
    enroll,
    enrollment_identity,
    fetch_futures_margin,
    issue_enrollment_link,
    issue_monitor_link,
    issue_topup_link,
    monitor_identity,
    monitor_payload,
    portal_identity,
    topup_context,
    validate_gate_credentials,
)
from live.copier_wallet import WalletError
from live.follower_vault import FollowerVault, FollowerVaultError
from live.tron_payments import PaymentVerificationError


ORIGIN = "https://copy.example.test"
RECEIVING_ADDRESS = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


def test_valid_futures_only_key_and_margin_passes():
    def fake_request(_key, _secret, path):
        if path == "/account/main_keys":
            return [{"key": "abcdefghijkl12*****", "perms": [
                {"name": "futures", "read_only": False},
            ]}]
        return {"available": "25.5"}

    assert validate_gate_credentials("abcdefghijkl123456", "fake-secret",
                                     minimum_margin=20,
                                     request=fake_request) == 25.5


@pytest.mark.parametrize("perms", [
    [{"name": "futures", "read_only": False},
     {"name": "withdrawal", "read_only": False}],
    [{"name": "futures", "read_only": False},
     {"name": "wallet", "read_only": False}],
    [{"name": "futures", "read_only": True}],
])
def test_unsafe_permissions_rejected(perms):
    def fake_request(_key, _secret, path):
        return [{"key": "abcdefghijkl12*****", "perms": perms}]

    with pytest.raises(EnrollmentError):
        validate_gate_credentials("abcdefghijkl123456", "fake-secret",
                                  request=fake_request)


def test_margin_check_fails_closed():
    def fake_request(_key, _secret, path):
        if path == "/account/main_keys":
            return [{"key": "abcdefghijkl12*****", "perms": [
                {"name": "futures", "read_only": False},
            ]}]
        return {"available": "2"}

    with pytest.raises(EnrollmentError, match="Insufficient"):
        validate_gate_credentials("abcdefghijkl123456", "fake-secret",
                                  minimum_margin=10, request=fake_request)


def test_admin_margin_query_returns_only_margin_fields():
    captured = []

    def request(key, secret, path):
        captured.append((key, secret, path))
        return {"available": "12.5", "unrealised_pnl": "-1.25",
                "order_margin": "2"}

    result = fetch_futures_margin("fake-key", "fake-secret", request=request)

    assert result == {"available": 12.5, "unrealized_pnl": -1.25,
                      "order_margin": 2.0}
    assert captured == [("fake-key", "fake-secret", "/futures/usdt/accounts")]


def test_enrollment_gates_approval_and_encrypts_after_validation(tmp_path):
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"123": {
        "status": "approved", "slot": 2, "name": "copier"}}))
    token_path = tmp_path / "tokens.json"
    link = issue_enrollment_link("123", "https://copy.example.test",
                                 token_path=token_path)
    token = link.split("#token=", 1)[1]
    assert enrollment_identity(token, token_path) == "123"

    class Vault:
        saved = None

        def put(self, uid, api_key, api_secret):
            self.saved = (uid, api_key, api_secret)

    vault = Vault()
    validator_called = []

    def validator(key, secret):
        validator_called.append((key, secret))
        return 42.0

    result = enroll("123", token, "fake-key", "fake-secret",
                    registry_path=registry, token_path=token_path,
                    vault=vault, validator=validator)
    assert result == 42.0
    assert vault.saved == ("123", "fake-key", "fake-secret")
    assert validator_called == [("fake-key", "fake-secret")]
    with pytest.raises(EnrollmentError, match="invalid or already used"):
        enroll("123", token, "fake-key", "fake-secret",
               registry_path=registry, token_path=token_path,
               vault=vault, validator=validator)


def test_approved_unseated_user_can_save_credentials_before_slot_selection(tmp_path):
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"123": {"status": "approved", "slot": None}}))
    token_path = tmp_path / "tokens.json"
    link = issue_enrollment_link("123", "https://copy.example.test", token_path=token_path)

    class Vault:
        saved = None

        def put(self, uid, key, secret):
            self.saved = (uid, key, secret)

    vault = Vault()
    result = enroll("123", link.split("#token=", 1)[1], "fake-key", "fake-secret",
                    registry_path=registry, token_path=token_path, vault=vault,
                    validator=lambda _key, _secret: 12.0)

    assert result == 12.0
    assert vault.saved == ("123", "fake-key", "fake-secret")


def test_unapproved_user_cannot_reach_validator_or_vault(tmp_path):
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"123": {"status": "pending", "slot": None}}))
    token_path = tmp_path / "tokens.json"
    link = issue_enrollment_link("123", "https://copy.example.test",
                                 token_path=token_path)

    class Vault:
        def put(self, *_args):
            pytest.fail("credentials must not be stored for pending users")

    def validator(*_args):
        pytest.fail("credentials must not be tested for pending users")

    with pytest.raises(EnrollmentError, match="Register with the Telegram bot"):
        enroll("123", link.split("#token=", 1)[1], "fake-key", "fake-secret",
               registry_path=registry, token_path=token_path,
               vault=Vault(), validator=validator)


def test_enrollment_fails_closed_if_registry_exceeds_copier_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_MAX_COPIER_SLOTS", "99")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({
        str(i): {"status": "approved", "slot": i} for i in range(1, 7)
    }))
    token_path = tmp_path / "tokens.json"
    link = issue_enrollment_link("1", "https://copy.example.test",
                                 token_path=token_path)

    class Vault:
        def put(self, *_args):
            pytest.fail("over-cap credentials must never be stored")

    def validator(*_args):
        pytest.fail("over-cap credentials must not be validated")

    with pytest.raises(EnrollmentError, match="capacity is exceeded"):
        enroll("1", link.split("#token=", 1)[1], "fake-key", "fake-secret",
               registry_path=registry, token_path=token_path,
               vault=Vault(), validator=validator)


def test_vault_encrypts_round_trips_and_deletes(tmp_path):
    key_path = tmp_path / "vault.key"
    key_path.write_bytes(os.urandom(32))
    data_path = tmp_path / "credentials.enc"
    vault = FollowerVault(data_path=data_path, key_path=key_path)

    vault.put("123", "fake-api-key", "fake-api-secret")

    stored = data_path.read_text()
    assert "fake-api-key" not in stored
    assert "fake-api-secret" not in stored
    assert vault.get("123") == {
        "api_key": "fake-api-key", "api_secret": "fake-api-secret"}
    assert vault.delete("123")
    assert vault.get("123") is None


def test_vault_rejects_tampered_ciphertext(tmp_path):
    key_path = tmp_path / "vault.key"
    key_path.write_bytes(os.urandom(32))
    data_path = tmp_path / "credentials.enc"
    vault = FollowerVault(data_path=data_path, key_path=key_path)
    vault.put("123", "fake-api-key", "fake-api-secret")
    payload = json.loads(data_path.read_text())
    payload["followers"]["123"]["ciphertext"] = "00" * 32
    data_path.write_text(json.dumps(payload))

    with pytest.raises(FollowerVaultError, match="authenticated"):
        vault.get("123")


def test_local_tls_termination_binds_plain_http_only_to_loopback(monkeypatch):
    monkeypatch.setenv("FOLLOWER_SETUP_ORIGIN", "https://127.0.0.1")
    monkeypatch.setenv("FOLLOWER_TLS_CERT", "/unused/behind-proxy")
    monkeypatch.setenv("FOLLOWER_TLS_KEY", "/unused/behind-proxy")
    monkeypatch.setenv("FOLLOWER_SETUP_BIND", "127.0.0.1")
    monkeypatch.setenv("FOLLOWER_SETUP_PORT", "0")
    monkeypatch.setenv("FOLLOWER_TLS_TERMINATED", "1")

    server = create_https_server()
    try:
        assert server.server_port > 0
        assert not isinstance(server.socket, ssl.SSLSocket)
    finally:
        server.server_close()


class _ApprovedVault:
    def __init__(self, present=True):
        self.present = present

    def get(self, uid):
        return {"api_key": "fake-key", "api_secret": "fake-secret"} if self.present else None


class _FakeWallet:
    def __init__(self, balance_units=2_000_000_000):
        self.balance = balance_units
        self.deposits = {}

    def balance_units(self, uid):
        return self.balance

    def credit_deposit(self, uid, txid, amount_sun, trx_usdt, block_number):
        if txid in self.deposits:
            raise WalletError("transaction hash was already credited")
        units = int(amount_sun * trx_usdt * 1000)
        self.deposits[txid] = (uid, amount_sun, trx_usdt, block_number)
        self.balance += units
        return units


def _topup_settings(tmp_path, monkeypatch, *, approved=True, credentials=True):
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"123": {
        "status": "approved" if approved else "pending",
        "slot": None,
    }}))
    token_path = tmp_path / "portal_tokens.json"
    monkeypatch.setenv("TELEGRAM_USER_REGISTRY_FILE", str(registry))
    monkeypatch.setenv("FOLLOWER_PORTAL_TOKEN_FILE", str(token_path))
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", RECEIVING_ADDRESS)
    vault = _ApprovedVault(present=credentials)
    wallet = _FakeWallet()
    link = issue_topup_link("123", ORIGIN, token_path=token_path, now=1000)
    token = link.split("#token=", 1)[1]
    return token_path, registry, vault, wallet, token, link


def test_portal_tokens_are_scoped_and_expire(tmp_path):
    token_path = tmp_path / "tokens.json"
    topup = issue_topup_link("123", ORIGIN, token_path=token_path, now=1000)
    monitor = issue_monitor_link("123", ORIGIN, token_path=token_path, now=1000)
    topup_token = topup.split("#token=", 1)[1]
    monitor_token = monitor.split("#token=", 1)[1]

    assert topup.startswith(ORIGIN + "/topup#token=")
    assert monitor.startswith(ORIGIN + "/monitor#token=")
    assert portal_identity(topup_token, "topup", token_path=token_path, now=1001) == "123"
    assert portal_identity(monitor_token, "monitor", token_path=token_path, now=1001) == "123"
    with pytest.raises(PortalError, match="invalid or expired"):
        portal_identity(topup_token, "monitor", token_path=token_path, now=1001)
    with pytest.raises(PortalError, match="invalid or expired"):
        portal_identity(topup_token, "topup", token_path=token_path, now=10_000)


def test_topup_context_requires_approval_credentials_and_valid_address(tmp_path, monkeypatch):
    token_path, registry, vault, wallet, token, _link = _topup_settings(tmp_path, monkeypatch)
    context = topup_context(token, token_path=token_path, registry_path=registry,
                            vault=vault, wallet=wallet, now=1001)
    assert context["telegram_id"] == "123"
    assert context["address"] == RECEIVING_ADDRESS
    assert context["qr_svg"].startswith("<svg ")
    assert context["balance"] == 2.0

    unapproved = tmp_path / "unapproved.json"
    unapproved.write_text(json.dumps({"123": {"status": "pending"}}))
    with pytest.raises(PortalError, match="approval"):
        topup_context(token, token_path=token_path, registry_path=unapproved,
                      vault=vault, wallet=wallet, now=1001)

    with pytest.raises(PortalError, match="secure API setup"):
        topup_context(token, token_path=token_path, registry_path=registry,
                      vault=_ApprovedVault(present=False), wallet=wallet, now=1001)

    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "T" + "A" * 33)
    with pytest.raises(PortalError, match="not configured correctly"):
        topup_context(token, token_path=token_path, registry_path=registry,
                      vault=vault, wallet=wallet, now=1001)


def test_confirm_topup_credits_once_and_notifies(tmp_path, monkeypatch):
    token_path, registry, vault, wallet, token, _link = _topup_settings(tmp_path, monkeypatch)
    notifications = []
    payment = SimpleNamespace(
        txid="a" * 64, amount_trx=4.0, amount_sun=4_000_000, block_number=42)

    result = confirm_topup(
        token, "A" * 64, token_path=token_path, registry_path=registry,
        vault=vault, wallet=wallet, now=1001,
        verify_payment=lambda txid, address: payment,
        fetch_price=lambda: 0.25,
        notifier=lambda uid, text: notifications.append((uid, text)),
    )

    assert result["credited"] == pytest.approx(1.0)
    assert result["balance"] == pytest.approx(3.0)
    assert result["txid"] == "a" * 64
    assert notifications and notifications[0][0] == "123"
    assert "Deposit confirmed" in notifications[0][1]

    with pytest.raises(WalletError, match="already credited"):
        confirm_topup(
            token, "a" * 64, token_path=token_path, registry_path=registry,
            vault=vault, wallet=wallet, now=1001,
            verify_payment=lambda txid, address: payment,
            fetch_price=lambda: 0.25,
            notifier=lambda uid, text: notifications.append((uid, text)),
        )
    assert len(notifications) == 1


def test_confirm_topup_rejects_invalid_payment_without_credit(tmp_path, monkeypatch):
    token_path, registry, vault, wallet, token, _link = _topup_settings(tmp_path, monkeypatch)

    def invalid_payment(_txid, _address):
        raise PaymentVerificationError("transaction is not solidified")

    with pytest.raises(PaymentVerificationError, match="not solidified"):
        confirm_topup(
            token, "b" * 64, token_path=token_path, registry_path=registry,
            vault=vault, wallet=wallet, now=1001,
            verify_payment=invalid_payment, fetch_price=lambda: 0.25,
            notifier=lambda *_args: pytest.fail("failed credit must not notify"),
        )
    assert wallet.deposits == {}


@contextmanager
def _serving(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _post_json(port, path, payload, *, origin=ORIGIN):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        headers = {"Content-Type": "application/json"}
        if origin is not None:
            headers["Origin"] = origin
        connection.request("POST", path, json.dumps(payload), headers)
        response = connection.getresponse()
        body = response.read().decode()
        return response.status, dict(response.getheaders()), json.loads(body)
    finally:
        connection.close()


def _get(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode()
    finally:
        connection.close()


def test_https_topup_routes_render_qr_confirm_and_reject_bad_origin(tmp_path, monkeypatch):
    token_path, registry, vault, wallet, token, _link = _topup_settings(tmp_path, monkeypatch)
    payment = SimpleNamespace(txid="c" * 64, amount_trx=2.0,
                              amount_sun=2_000_000, block_number=7)

    def context_fn(value):
        return topup_context(value, token_path=token_path, registry_path=registry,
                             vault=vault, wallet=wallet, now=1001)

    def confirm_fn(value, txid):
        return confirm_topup(
            value, txid, token_path=token_path, registry_path=registry,
            vault=vault, wallet=wallet, now=1001,
            verify_payment=lambda _txid, _address: payment,
            fetch_price=lambda: 0.5, notifier=None)

    handler = build_handler(ORIGIN, topup_context_fn=context_fn,
                            topup_confirm_fn=confirm_fn)
    with _serving(handler) as port:
        status, headers, page = _get(port, "/topup")
        assert status == 200
        assert "V14 TRX top-up" in page
        assert headers["Referrer-Policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]

        status, _headers, identity = _post_json(port, "/topup/identity", {"token": token})
        assert status == 200
        assert identity["address"] == RECEIVING_ADDRESS
        assert identity["qr_svg"].startswith("<svg ")

        status, _headers, confirmed = _post_json(
            port, "/topup/confirm", {"token": token, "txid": "c" * 64})
        assert status == 200
        assert confirmed["credited"] == pytest.approx(1.0)
        assert confirmed["balance"] == pytest.approx(3.0)

        status, _headers, rejected = _post_json(
            port, "/topup/identity", {"token": token}, origin="https://evil.example")
        assert status == 403
        assert rejected["message"] == "Request rejected."

        status, _headers, invalid = _post_json(
            port, "/topup/identity", {"token": "invalid"})
        assert status == 400
        assert "invalid or expired" in invalid["message"]


def test_https_monitor_is_token_gated_and_read_only(monkeypatch):
    monkeypatch.setenv("MONITOR_ACCESS_TOKEN", "static-monitor-secret")

    def payload_fn():
        return {"engine_version": "v14.test", "market": "SOL/USDT:USDT",
                "dry_run": True, "slots": [], "sub_market": {"phase_views": []}}

    def auth_fn(token):
        return monitor_identity(token)

    with pytest.raises(PortalError, match="invalid or expired"):
        monitor_identity("bad-token")

    handler = build_handler(
        ORIGIN,
        monitor_payload_fn=payload_fn,
        monitor_auth_fn=auth_fn,
    )
    with _serving(handler) as port:
        status, headers, page = _get(port, "/monitor")
        assert status == 200
        assert "V14 Remote Monitor" in page
        assert "Read-only HTTPS dashboard" in page
        assert headers["Cache-Control"] == "no-store"

        status, _headers, denied = _post_json(
            port, "/monitor/status", {"token": "bad-token"})
        assert status == 401
        assert "invalid or expired" in denied["message"]

        status, _headers, monitor = _post_json(
            port, "/monitor/status", {"token": "static-monitor-secret"})
        assert status == 200
        assert monitor["ok"] is True
        assert monitor["market"] == "SOL/USDT:USDT"
        assert monitor["dry_run"] is True

        status, _headers, missing = _post_json(port, "/trade", {"action": "close_all"})
        assert status == 404
        assert missing["message"] == "Not found."


def test_monitor_payload_sanitizes_large_and_private_streams():
    snapshot = {
        "status": "ok",
        "engine_version": "v14.test",
        "market": "SOL/USDT:USDT",
        "slots": [],
        "chart": [[1, 2, 3, 4, 5]] * 60,
        "sub_market": {"phase_views": [{"market": "XAU/USDT:USDT"}],
                       "scan": {"XAU/USDT:USDT": {"secret": "drop"}},
                       "sol_priors": {"cells": {}}},
        "depth": {"bid_ladder": [[1, 2]], "ask_ladder": [[3, 4]],
                  "imbalance": 0.25},
    }
    payload = monitor_payload(lambda: snapshot)
    assert "chart" not in payload
    assert "scan" not in payload["sub_market"]
    assert "sol_priors" not in payload["sub_market"]
    assert payload["sub_market"]["phase_views"][0]["market"] == "XAU/USDT:USDT"
    assert "bid_ladder" not in payload["depth"]
    assert payload["depth"]["imbalance"] == 0.25
