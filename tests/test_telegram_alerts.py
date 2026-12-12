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
