import json
import os
import ssl

import pytest

from live.follower_onboarding import (
    EnrollmentError,
    create_https_server,
    enroll,
    enrollment_identity,
    fetch_futures_margin,
    issue_enrollment_link,
    validate_gate_credentials,
)
from live.follower_vault import FollowerVault, FollowerVaultError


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
