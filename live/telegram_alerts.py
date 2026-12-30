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
import tempfile
from pathlib import Path


class TelegramAlerter:
    def __init__(self) -> None:
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self.cooldown = max(0.0, float(os.getenv("TELEGRAM_ALERT_COOLDOWN", "60")))
        # Anti-DDoS: per-chat token bucket so one chat cannot flood the bot.
        self._chat_rate: dict[str, list[float]] = {}
        # Tracks the most recent menu/message id per chat so residue can be cleared.
        self._prior_message: dict[str, int] = {}
        try:
            self._rate_limit = max(1, int(os.getenv("TELEGRAM_RATE_LIMIT", "20")))
        except (TypeError, ValueError):
            self._rate_limit = 20
        try:
            self._rate_window = max(1.0, float(os.getenv("TELEGRAM_RATE_WINDOW", "60.0")))
        except (TypeError, ValueError):
            self._rate_window = 60.0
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
        temporary = None
        try:
            self.user_registry_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".telegram-registry-",
                                             dir=str(self.user_registry_path.parent))
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(registry, ensure_ascii=False, indent=2) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.user_registry_path)
            temporary = None
            os.chmod(self.user_registry_path, 0o600)
            return True
        except OSError:
            return False
        finally:
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def expire_copier_slots(self, now: float | None = None) -> list[dict]:
        """Release expired seats only after trades and exchange protection are clear."""
        current = time.time() if now is None else float(now)
        registry = self.load_user_registry()
        expired = []
        for user_id, row in registry.items():
            if row.get("status") != "approved" or row.get("slot") is None:
                continue
            try:
                deadline = float(row.get("slot_expires_at"))
            except (TypeError, ValueError):
                continue
            if deadline > current:
                continue
            state_known = "open_trade_count" in row and "protective_orders_active" in row
            try:
                open_trades = max(0, int(row.get("open_trade_count", 0) or 0))
            except (TypeError, ValueError):
                open_trades = 1  # malformed position state fails closed
            protection_active = bool(row.get("protective_orders_active"))
            if open_trades or protection_active or not state_known:
                if row.get("rental_expired_pending"):
                    continue
                row["rental_expired_pending"] = True
                row["new_entries_disabled"] = True
                expired.append({"user_id": str(user_id), "name": str(row.get("name", "Copier")),
                                "slot": row.get("slot"), "expired_at": current,
                                "deferred": True, "open_trades": open_trades,
                                "protection_active": protection_active,
                                "state_known": state_known})
                continue
            expired.append({"user_id": str(user_id), "name": str(row.get("name", "Copier")),
                            "slot": row.get("slot"), "expired_at": current,
                            "deferred": False})
            row["last_expired_slot"] = row.get("slot")
            row["slot"] = None
            row["slot_expires_at"] = None
            row["slot_expired_at"] = current
            row["rental_expired_pending"] = False
            row["new_entries_disabled"] = True
        if expired and not self.save_user_registry(registry):
            return []
        return expired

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

    def assign_copier_slot(self, registry: dict[str, dict], user_id: object,
                           slot_no: int, days: int, bot_slot_count: int,
                           now: float | None = None) -> str | None:
        """Assign an approved user's time-limited seat; return an error string on refusal."""
        uid = str(user_id)
        target = registry.get(uid)
        if not isinstance(target, dict):
            return "Unknown user."
        if target.get("slot") is not None:
            return (f"User already holds seat {target.get('slot')}. Release that seat safely "
                    "before assigning another one.")
        if not 1 <= int(days) <= 365:
            return "Rental term must be between 1 and 365 days."
        if self.assigned_copier_count(registry) >= self.max_copier_slots:
            count = self.assigned_copier_count(registry)
            return (f"Copier capacity is full ({count}/{self.max_copier_slots}). "
                    "Remove a copier slot before assigning another user.")
        if not 1 <= int(slot_no) <= int(bot_slot_count):
            return f"Slot must be between 1 and {int(bot_slot_count)}."
        if any(str(other_id) != uid and isinstance(row, dict)
               and row.get("status") == "approved" and row.get("slot") == int(slot_no)
               for other_id, row in registry.items()):
            return f"Slot {int(slot_no)} is already assigned."
        assigned_at = time.time() if now is None else float(now)
        target["status"] = "approved"
        target["slot"] = int(slot_no)
        target["slot_assigned_at"] = assigned_at
        target["slot_expires_at"] = assigned_at + int(days) * 86400
        target["rental_expired_pending"] = False
        target["new_entries_disabled"] = False
        # These must be populated by a real per-copier exchange reconciler.
        # An assignment cannot prove a copier is flat or has no SL/TP orders.
        target.pop("open_trade_count", None)
        target.pop("protective_orders_active", None)
        return None

    def extend_copier_slot(self, registry: dict[str, dict], user_id: object,
                           days: int, now: float | None = None) -> str | None:
        target = registry.get(str(user_id))
        if (not isinstance(target, dict) or target.get("status") != "approved"
                or target.get("slot") is None):
            return "User must be approved and currently seated."
        if not 1 <= int(days) <= 365:
            return "Extension must be between 1 and 365 days."
        current = time.time() if now is None else float(now)
        try:
            expiry = float(target.get("slot_expires_at") or current)
        except (TypeError, ValueError):
            expiry = current
        target["slot_expires_at"] = max(current, expiry) + int(days) * 86400
        target["rental_expired_pending"] = False
        target["new_entries_disabled"] = False
        return None

    @staticmethod
    def unassign_copier_slot(registry: dict[str, dict], user_id: object,
                             now: float | None = None) -> int | str | None:
        """Refuse to release a seat until position/protection state is reconciled."""
        target = registry.get(str(user_id))
        if not isinstance(target, dict) or target.get("slot") is None:
            return None
        if ("open_trade_count" not in target or "protective_orders_active" not in target):
            return "Cannot release this seat until open-trade and SL/TP state are reconciled."
        try:
            open_trades = int(target.get("open_trade_count", 0) or 0)
        except (TypeError, ValueError):
            open_trades = 1
        if open_trades > 0 or bool(target.get("protective_orders_active")):
            return "Seat held: close the open position and confirm SL/TP orders are reconciled before unassigning."
        slot = int(target["slot"])
        target["slot"] = None
        target["slot_expires_at"] = None
        target["slot_unassigned_at"] = time.time() if now is None else float(now)
        return slot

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

    def _rate_ok(self, chat_id: object | None) -> bool:
        """Anti-DDoS: allow at most _rate_limit messages per chat per _rate_window."""
        if chat_id is None:
            return True
        now = time.time()
        window_start = now - self._rate_window
        stamps = [t for t in self._chat_rate.get(str(chat_id), []) if t > window_start]
        if len(stamps) >= self._rate_limit:
            return False
        stamps.append(now)
        self._chat_rate[str(chat_id)] = stamps
        return True

    async def send(self, message: str, key: str = "general", force: bool = False,
                   chat_id: object | None = None, buttons: list[list[dict]] | None = None,
                   delete_prior: bool = False,
                   parse_mode: str | None = None) -> bool | int:
        """Send a Telegram message with inline buttons.

        Returns the sent ``message_id`` (int) on success so callers can edit or
        delete it later, or False when disabled/rate-limited/failed.

        ``delete_prior`` removes the chat's previously tracked menu message
        first, which keeps the chat free of menu residue.
        """
        if not self.enabled:
            return False
        target = str(chat_id if chat_id is not None else self.chat_id)
        # Anti-DDoS: reject messages from a flooding chat (unless forced).
        if not force and not self._rate_ok(chat_id):
            return False
        now = time.time()
        if not force and now - self._last.get(key, 0.0) < self.cooldown:
            return False
        self._last[key] = now

        if delete_prior:
            prior = self._prior_message.pop(target, None)
            if prior:
                await self.delete_message(target, prior)

        fields: dict[str, str] = {
            "chat_id": target,
            "text": message,
        }
        if parse_mode:
            fields["parse_mode"] = parse_mode
        if buttons:
            fields["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        payload = urllib.parse.urlencode(fields).encode()
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"

        def _post():
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=5) as response:
                    body = json.loads(response.read().decode("utf-8"))
                    if 200 <= int(response.status) < 300 and body.get("ok"):
                        return int(((body.get("result") or {}).get("message_id")) or 0)
            except Exception:
                pass
            return 0

        msg_id = await asyncio.to_thread(_post)
        if msg_id:
            self._prior_message[target] = msg_id
        return msg_id or False

    async def send_html(self, message: str, key: str = "general",
                        force: bool = False,
                        chat_id: object | None = None,
                        buttons: list[list[dict]] | None = None,
                        delete_prior: bool = False) -> bool | int:
        """Send an HTML-formatted message using Telegram's HTML parser."""
        return await self.send(
            message, key=key, force=force, chat_id=chat_id,
            buttons=buttons, delete_prior=delete_prior, parse_mode="HTML")

    async def delete_message(self, chat_id: object, message_id: int) -> bool:
        """Delete a message from a chat (used to clear menu residue)."""
        if not self.enabled or not message_id:
            return False
        fields = {"chat_id": str(chat_id), "message_id": str(int(message_id))}
        payload = urllib.parse.urlencode(fields).encode()
        url = f"https://api.telegram.org/bot{self.token}/deleteMessage"

        def _delete():
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=5) as response:
                    body = json.loads(response.read().decode("utf-8"))
                    return 200 <= int(response.status) < 300 and body.get("ok")
            except Exception:
                return False

        return await asyncio.to_thread(_delete)

    async def edit_message(self, chat_id: object, message_id: int, text: str,
                           buttons: list[list[dict]] | None = None) -> bool:
        """Edit an existing message in place (keeps the chat tidy)."""
        if not self.enabled or not message_id:
            return False
        fields: dict[str, str] = {
            "chat_id": str(chat_id),
            "message_id": str(int(message_id)),
            "text": text,
            "parse_mode": "HTML",
        }
        if buttons:
            fields["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        payload = urllib.parse.urlencode(fields).encode()
        url = f"https://api.telegram.org/bot{self.token}/editMessageText"

        def _edit():
            try:
                req = urllib.request.Request(url, data=payload, method="POST")
                with urllib.request.urlopen(req, timeout=5) as response:
                    body = json.loads(response.read().decode("utf-8"))
                    return 200 <= int(response.status) < 300 and body.get("ok")
            except Exception:
                return False

        return await asyncio.to_thread(_edit)

    async def updates(self, offset: int = 0) -> list[dict]:
        """Read bot updates for read-only status commands."""
        if not self.enabled:
            return []
        query = urllib.parse.urlencode({
            "offset": offset, "timeout": 1,
            "allowed_updates": json.dumps(["message", "callback_query"]),
        })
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
                and self.assigned_copier_count(registry) <= self.max_copier_slots)
