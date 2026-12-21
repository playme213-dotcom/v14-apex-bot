import asyncio
import json
from urllib.parse import parse_qs

from live.telegram_alerts import TelegramAlerter


def test_telegram_disabled_without_credentials(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    alert = TelegramAlerter()
    assert not alert.enabled
    assert asyncio.run(alert.send("ignored")) is False


def test_telegram_cooldown(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "chat")
    monkeypatch.setenv("TELEGRAM_ALERT_COOLDOWN", "999")
    alert = TelegramAlerter()
    assert alert.enabled
    alert._last["safety"] = 10**12
    assert asyncio.run(alert.send("suppressed", key="safety")) is False


def test_telegram_status_users_are_limited(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "primary")
    monkeypatch.setenv("TELEGRAM_STATUS_CHAT_IDS", "primary,second,third")
    monkeypatch.setenv("TELEGRAM_MAX_USERS", "2")

    alert = TelegramAlerter()

    assert alert.max_user_slots == 2
    assert alert.status_chat_allowed("primary")
    assert alert.status_chat_allowed("second")
    assert not alert.status_chat_allowed("third")


def test_telegram_status_user_limit_has_safe_default(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "primary")
    monkeypatch.setenv("TELEGRAM_STATUS_CHAT_IDS", "primary,second,third,sixth")
    monkeypatch.delenv("TELEGRAM_MAX_USERS", raising=False)

    alert = TelegramAlerter()

    assert alert.max_user_slots == 5
    assert alert.status_chat_allowed("sixth")


def test_copier_slots_default_to_five_and_block_sixth(monkeypatch):
    monkeypatch.delenv("TELEGRAM_MAX_COPIER_SLOTS", raising=False)
    alert = TelegramAlerter()
    seated = {str(i): {"status": "approved", "slot": i} for i in range(1, 6)}

    assert alert.max_copier_slots == 5
    assert alert.assigned_copier_count(seated) == 5
    assert not alert.copier_capacity_available(seated, "sixth")
    assert alert.copier_capacity_available(seated, "1")


def test_approved_seated_copiers_are_allowed_without_allowlist(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "master")
    monkeypatch.delenv("TELEGRAM_STATUS_CHAT_IDS", raising=False)
    monkeypatch.setenv("TELEGRAM_USER_REGISTRY_FILE", str(tmp_path / "registry.json"))
    alert = TelegramAlerter()
    alert.save_user_registry({
        "123": {"status": "approved", "slot": 1},
        "456": {"status": "pending", "slot": None},
    })

    assert alert.status_chat_allowed("123")
    assert not alert.status_chat_allowed("456")


def test_auto_approved_unseated_copier_can_open_account_menu(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "master")
    monkeypatch.delenv("TELEGRAM_STATUS_CHAT_IDS", raising=False)
    monkeypatch.setenv("TELEGRAM_USER_REGISTRY_FILE", str(tmp_path / "registry.json"))
    alert = TelegramAlerter()
    alert.save_user_registry({"123": {"status": "approved", "slot": None}})

    assert alert.status_chat_allowed("123")


def test_expired_slot_is_held_when_position_state_is_unknown(tmp_path, monkeypatch):
    registry_path = tmp_path / "registry.json"
    monkeypatch.setenv("TELEGRAM_USER_REGISTRY_FILE", str(registry_path))
    alert = TelegramAlerter()
    alert.save_user_registry({
        "321": {"name": "copier", "status": "approved", "slot": 2,
                "slot_expires_at": 999.0}
    })

    expired = alert.expire_copier_slots(now=1000.0)
    row = alert.load_user_registry()["321"]

    assert len(expired) == 1
    assert expired[0]["deferred"] is True
    assert expired[0]["state_known"] is False
    assert row["status"] == "approved"
    assert row["slot"] == 2
    assert row["rental_expired_pending"] is True
    assert row["new_entries_disabled"] is True


def test_future_slot_expiry_keeps_seat_assigned(tmp_path, monkeypatch):
    registry_path = tmp_path / "registry.json"
    monkeypatch.setenv("TELEGRAM_USER_REGISTRY_FILE", str(registry_path))
    alert = TelegramAlerter()
    alert.save_user_registry({
        "321": {"status": "approved", "slot": 2, "slot_expires_at": 1001.0}
    })

    assert alert.expire_copier_slots(now=1000.0) == []
    assert alert.load_user_registry()["321"]["slot"] == 2


def test_assign_extend_and_unassign_time_limited_seat():
    alert = TelegramAlerter()
    registry = {"321": {"status": "approved", "slot": None}}

    assert alert.assign_copier_slot(registry, "321", 2, 30, 7, now=1000.0) is None
    assert registry["321"]["slot"] == 2
    assert registry["321"]["status"] == "approved"
    assert registry["321"]["slot_expires_at"] == 1000.0 + 30 * 86400

    old_expiry = registry["321"]["slot_expires_at"]
    assert alert.extend_copier_slot(registry, "321", 10, now=2000.0) is None
    assert registry["321"]["slot_expires_at"] == old_expiry + 10 * 86400

    assert isinstance(alert.unassign_copier_slot(registry, "321", now=3000.0), str)
    registry["321"]["open_trade_count"] = 0
    registry["321"]["protective_orders_active"] = False
    assert alert.unassign_copier_slot(registry, "321", now=3000.0) == 2
    assert registry["321"]["slot"] is None
    assert registry["321"]["status"] == "approved"
    assert registry["321"]["slot_expires_at"] is None


def test_assign_time_limited_seat_enforces_capacity_and_slot_exclusivity():
    alert = TelegramAlerter()
    registry = {str(i): {"status": "approved", "slot": i}
                for i in range(1, 6)}
    registry["6"] = {"status": "approved", "slot": None}

    assert alert.assign_copier_slot(registry, "6", 6, 30, 7, now=1000.0)
    assert alert.assign_copier_slot(registry, "1", 2, 30, 7, now=1000.0)
    assert alert.assign_copier_slot(registry, "6", 9, 30, 7, now=1000.0)


def test_each_copier_user_can_hold_only_one_seat():
    alert = TelegramAlerter()
    registry = {"321": {"status": "approved", "slot": 1}}

    error = alert.assign_copier_slot(registry, "321", 2, 30, 5, now=1000.0)

    assert error and "already holds seat 1" in error
    assert registry["321"]["slot"] == 1


def test_copier_capacity_frees_when_slot_is_unassigned(monkeypatch):
    alert = TelegramAlerter()
    seated = {str(i): {"status": "approved", "slot": i} for i in range(1, 6)}
    seated["5"]["slot"] = None

    assert alert.assigned_copier_count(seated) == 4
    assert alert.copier_capacity_available(seated, "sixth")


def test_copier_slot_limit_cannot_be_raised_above_five(monkeypatch):
    monkeypatch.setenv("TELEGRAM_MAX_COPIER_SLOTS", "99")
    alert = TelegramAlerter()
    assert alert.max_copier_slots == 5


def test_send_attaches_inline_buttons_under_message(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "fake-admin")
    alert = TelegramAlerter()
    captured = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ok":true,"result":{"message_id":77}}'

    def fake_urlopen(request, timeout):
        captured["fields"] = parse_qs(request.data.decode())
        return Response()

    async def direct_to_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr("live.telegram_alerts.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("live.telegram_alerts.asyncio.to_thread", direct_to_thread)
    buttons = [[{"text": "Status", "callback_data": "copier_status"}]]
    assert asyncio.run(alert.send("Welcome", buttons=buttons))
    markup = json.loads(captured["fields"]["reply_markup"][0])
    assert markup == {"inline_keyboard": buttons}


def test_send_html_uses_telegram_html_parse_mode(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "fake-admin")
    alert = TelegramAlerter()
    captured = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ok":true,"result":{"message_id":78}}'

    def fake_urlopen(request, timeout):
        captured["fields"] = parse_qs(request.data.decode())
        return Response()

    async def direct_to_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr("live.telegram_alerts.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("live.telegram_alerts.asyncio.to_thread", direct_to_thread)

    assert asyncio.run(alert.send_html("<b>Filled</b>"))
    assert captured["fields"]["parse_mode"] == ["HTML"]
    assert captured["fields"]["text"] == ["<b>Filled</b>"]


def test_application_review_keyboard_has_approve_and_decline():
    assert TelegramAlerter.application_review_buttons("12345") == [[
        {"text": "✅ Approve", "callback_data": "admin_approve:12345"},
        {"text": "❌ Decline", "callback_data": "admin_decline:12345"},
    ]]


def test_answer_callback_query_posts_query_id(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "fake-admin")
    alert = TelegramAlerter()
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ok":true}'

    def fake_urlopen(request, timeout):
        captured["fields"] = parse_qs(request.data.decode())
        return Response()

    async def direct_to_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr("live.telegram_alerts.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("live.telegram_alerts.asyncio.to_thread", direct_to_thread)
    assert asyncio.run(alert.answer_callback_query("fake-query", "Decision saved"))
    assert captured["fields"]["callback_query_id"] == ["fake-query"]
