import asyncio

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
