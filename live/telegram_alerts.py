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


class TelegramAlerter:
    def __init__(self) -> None:
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.cooldown = max(0.0, float(os.getenv("TELEGRAM_ALERT_COOLDOWN", "60")))
        self._last: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    async def send(self, message: str, key: str = "general", force: bool = False) -> bool:
        if not self.enabled:
            return False
        now = time.time()
        if not force and now - self._last.get(key, 0.0) < self.cooldown:
            return False
        self._last[key] = now
        payload = urllib.parse.urlencode({"chat_id": self.chat_id, "text": message}).encode()
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"

        def _post() -> bool:
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=5) as response:
                    return 200 <= int(response.status) < 300
            except Exception:
                return False

        return await asyncio.to_thread(_post)
