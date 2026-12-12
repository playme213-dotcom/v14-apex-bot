"""Small, dependency-free Telegram alert client for safety events.

Alerts are disabled unless both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are
set. Network failures are swallowed so Telegram can never block trading.
"""
from __future__ import annotations

import asyncio
import os
import time
import urllib.parse
import urllib.request
import json


class TelegramAlerter:
    def __init__(self) -> None:
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.cooldown = max(0.0, float(os.getenv("TELEGRAM_ALERT_COOLDOWN", "60")))
        self._last: dict[str, float] = {}
        allowed = os.getenv("TELEGRAM_STATUS_CHAT_IDS", self.chat_id)
        self.allowed_status_chats = {x.strip() for x in allowed.split(",") if x.strip()}

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    async def send(self, message: str, key: str = "general", force: bool = False,
                   chat_id: object | None = None, buttons: list[list[dict]] | None = None) -> bool:
        if not self.enabled:
            return False
        now = time.time()
        if not force and now - self._last.get(key, 0.0) < self.cooldown:
            return False
        self._last[key] = now
        fields: dict[str, str] = {
            "chat_id": str(chat_id if chat_id is not None else self.chat_id),
            "text": message,
        }
        if buttons:
            fields["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        payload = urllib.parse.urlencode(fields).encode()
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"

        def _post() -> bool:
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=5) as response:
                    return 200 <= int(response.status) < 300
            except Exception:
                return False

        return await asyncio.to_thread(_post)

    async def updates(self, offset: int = 0) -> list[dict]:
        """Read bot updates for read-only status commands."""
        if not self.enabled:
            return []
        query = urllib.parse.urlencode({"offset": offset, "timeout": 1})
        url = f"https://api.telegram.org/bot{self.token}/getUpdates?{query}"

        def _get() -> list[dict]:
            try:
                with urllib.request.urlopen(url, timeout=8) as response:
                    payload = json.loads(response.read().decode())
                return list(payload.get("result") or []) if payload.get("ok") else []
            except Exception:
                return []

        return await asyncio.to_thread(_get)

    def status_chat_allowed(self, chat_id: object) -> bool:
        return str(chat_id) in self.allowed_status_chats
