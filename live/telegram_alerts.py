"""Small, dependency-free Telegram alert client for safety events.

Alerts are disabled unless both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are
set. Network failures are swallowed so Telegram can never block trading.
The read-only status command channel accepts at most TELEGRAM_MAX_USERS
(default: 5) entries from TELEGRAM_STATUS_CHAT_IDS.
"""
from __future__ import annotations

import asyncio
import os
import time
import urllib.parse
import urllib.request
import json
from pathlib import Path


class TelegramAlerter:
    def __init__(self) -> None:
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.cooldown = max(0.0, float(os.getenv("TELEGRAM_ALERT_COOLDOWN", "60")))
        self._last: dict[str, float] = {}
        allowed = os.getenv("TELEGRAM_STATUS_CHAT_IDS", self.chat_id)
        configured_chats = [x.strip() for x in allowed.split(",") if x.strip()]
        # Keep the read-only command channel bounded.  A Telegram bot can be
        # added to many chats, and each chat can generate status work; a hard
        # user ceiling prevents an accidental fan-out from slowing the engine.
        try:
            max_users = int(os.getenv("TELEGRAM_MAX_USERS", "5"))
        except (TypeError, ValueError):
            max_users = 5
        self.max_user_slots = max(1, max_users)
        self.allowed_status_chats = set(configured_chats[:self.max_user_slots])
        try:
            self.max_copier_slots = int(os.getenv("TELEGRAM_MAX_COPIER_SLOTS", "5"))
        except (TypeError, ValueError):
            self.max_copier_slots = 5
        # This rollout is intentionally capped at five even if an environment
        # value is accidentally set higher; lowering the value remains useful.
        self.max_copier_slots = min(5, max(1, self.max_copier_slots))
        self.admin_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.user_names_path = Path(os.getenv(
            "TELEGRAM_USER_NAMES_FILE", "telegram_user_names.json"))
        self.user_registry_path = Path(os.getenv(
            "TELEGRAM_USER_REGISTRY_FILE", "telegram_user_registry.json"))
        self.enrollment_path = Path(os.getenv(
            "FOLLOWER_ENROLLMENT_FILE", "follower_enrollment.json"))

    def load_enrollment(self) -> dict[str, dict]:
        try:
            data = json.loads(self.enrollment_path.read_text(encoding="utf-8"))
            return {str(key): value for key, value in data.items()
                    if isinstance(value, dict)} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_enrollment(self, data: dict[str, dict]) -> bool:
        try:
            self.enrollment_path.parent.mkdir(parents=True, exist_ok=True)
            self.enrollment_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            os.chmod(self.enrollment_path, 0o600)
            return True
        except OSError:
            return False

    def load_user_registry(self) -> dict[str, dict]:
        try:
            data = json.loads(self.user_registry_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {}
            return {str(key): value for key, value in data.items()
                    if isinstance(value, dict)}
        except (OSError, ValueError):
            return {}

    def save_user_registry(self, registry: dict[str, dict]) -> bool:
        try:
            self.user_registry_path.parent.mkdir(parents=True, exist_ok=True)
            self.user_registry_path.write_text(
                json.dumps(registry, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            return True
        except OSError:
            return False

    def assigned_copier_count(self, registry: dict[str, dict] | None = None) -> int:
        registry = registry if registry is not None else self.load_user_registry()
        return sum(1 for row in registry.values()
                   if isinstance(row, dict) and row.get("status") == "approved"
                   and row.get("slot") is not None)

    def copier_capacity_available(self, registry: dict[str, dict],
                                  user_id: object) -> bool:
        row = registry.get(str(user_id), {})
        already_seated = (isinstance(row, dict)
                          and row.get("status") == "approved"
                          and row.get("slot") is not None)
        return already_seated or self.assigned_copier_count(registry) < self.max_copier_slots

    @staticmethod
    def application_review_buttons(user_id: object) -> list[list[dict[str, str]]]:
        uid = str(user_id)
        return [[
            {"text": "✅ Approve", "callback_data": f"admin_approve:{uid}"},
            {"text": "❌ Decline", "callback_data": f"admin_decline:{uid}"},
        ]]

    def load_user_names(self) -> dict[str, str]:
        try:
            data = json.loads(self.user_names_path.read_text(encoding="utf-8"))
            return {str(key): str(value) for key, value in data.items()
                    if str(value).strip()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_user_name(self, chat_id: object, name: str) -> bool:
        names = self.load_user_names()
        names[str(chat_id)] = name.strip()[:40]
        try:
            self.user_names_path.parent.mkdir(parents=True, exist_ok=True)
            self.user_names_path.write_text(
                json.dumps(names, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")
            return True
        except OSError:
            return False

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

    async def set_commands(self, commands: list[dict], chat_id: object | None = None) -> bool:
        """Register Telegram slash-command suggestions, optionally for one chat."""
        if not self.enabled:
            return False
        fields: dict[str, str] = {"commands": json.dumps(commands)}
        if chat_id is not None:
            fields["scope"] = json.dumps({"type": "chat", "chat_id": chat_id})
        payload = urllib.parse.urlencode(fields).encode()
        url = f"https://api.telegram.org/bot{self.token}/setMyCommands"

        def _set() -> bool:
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=8) as response:
                    result = json.loads(response.read().decode())
                return bool(result.get("ok"))
            except Exception:
                return False

        return await asyncio.to_thread(_set)

    async def answer_callback_query(self, callback_id: object,
                                    text: str = "") -> bool:
        if not self.enabled or not callback_id:
            return False
        payload = urllib.parse.urlencode({
            "callback_query_id": str(callback_id), "text": str(text)[:180],
        }).encode()
        url = f"https://api.telegram.org/bot{self.token}/answerCallbackQuery"

        def _answer() -> bool:
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=5) as response:
                    result = json.loads(response.read().decode())
                return bool(result.get("ok"))
            except Exception:
                return False

        return await asyncio.to_thread(_answer)

    def status_chat_allowed(self, chat_id: object) -> bool:
        user_id = str(chat_id)
        if user_id in self.allowed_status_chats:
            return True
        registry = self.load_user_registry()
        row = registry.get(user_id, {})
        return (isinstance(row, dict) and row.get("status") == "approved"
                and row.get("slot") is not None
                and self.assigned_copier_count(registry) <= self.max_copier_slots)
