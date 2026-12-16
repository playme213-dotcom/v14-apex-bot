"""ClientAgent: act like a human client using the copier program via Telegram.

It drives the real ``TelegramBot.handle_update`` router with a fake alerter:
client /start, admin approval, rent/secure-setup, wallet + top-up prompt,
help, and admin broadcast. No network calls and no live wallet are touched.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any

from live.telegram_bot import TelegramBot

from .base import Agent, AgentResult

ROOT = Path(__file__).resolve().parents[1]


class FakeTG:
    """Minimal TelegramAlerter double that records every message/button."""

    def __init__(self) -> None:
        self.token = "local-test-token"
        self.chat_id = "admin"
        self.admin_chat_id = "admin"
        self.enabled = True
        self.max_copier_slots = 5
        self.sent: list[dict] = []
        self.answered: list[tuple] = []
        self.registry: dict[str, dict] = {
            "admin": {"status": "approved", "slot": 1, "name": "Admin"},
            "200": {"status": "pending", "name": "Alice"},
        }
        self.names: dict[str, str] = {}

    async def send(self, text, key="general", force=False, chat_id=None,
                   buttons=None):
        self.sent.append({"text": text, "key": key, "chat_id": chat_id,
                          "buttons": buttons})
        return True

    async def answer_callback_query(self, callback_id, text=""):
        self.answered.append((callback_id, text))
        return True

    def load_user_registry(self):
        return dict(self.registry)

    def save_user_registry(self, registry):
        self.registry = dict(registry)
        return True

    def load_user_names(self):
        return dict(self.names)

    def save_user_name(self, chat_id, name):
        self.names[str(chat_id)] = name
        return True

    def assign_copier_slot(self, registry, user_id, slot_no, days,
                            bot_slot_count, now=None):
        row = registry.get(str(user_id))
        if not isinstance(row, dict):
            return "Unknown user."
        if row.get("status") != "approved":
            return "User not approved."
        if row.get("slot") is not None:
            return "Already seated."
        row["slot"] = slot_no
        row["slot_expires_at"] = (now or 0) + days * 86400
        return None

    def extend_copier_slot(self, registry, user_id, days, now=None):
        row = registry.get(str(user_id))
        if not isinstance(row, dict) or row.get("slot") is None:
            return "Not seated."
        row["slot_expires_at"] = (row.get("slot_expires_at") or 0) + days * 86400
        return None

    def unassign_copier_slot(self, registry, user_id, now=None):
        row = registry.get(str(user_id))
        if not isinstance(row, dict) or row.get("slot") is None:
            return None
        slot = row["slot"]
        row["slot"] = None
        row["slot_expires_at"] = None
        return slot


def _msg(uid: str, text: str, name: str = "Alice") -> dict:
    return {"message": {"chat": {"id": uid}, "text": text,
                        "from": {"id": uid, "first_name": name}}}


def _cb(uid: str, data: str, name: str = "Alice") -> dict:
    return {"callback_query": {"id": f"cb-{data}", "data": data,
                               "message": {"chat": {"id": uid}},
                               "from": {"id": uid, "first_name": name}}}


class ClientAgent(Agent):
    name = "ClientAgent"

    def turn(self, context: dict[str, Any]) -> AgentResult:
        transcript: list[dict] = []
        checks: dict[str, bool] = {}
        with tempfile.TemporaryDirectory(prefix="client-agent-") as tmp:
            old_env = {k: os.environ.get(k) for k in (
                "COPIER_WALLET_DB", "TELEGRAM_ADMIN_CHAT_ID",
                "COPIER_TRON_RECEIVING_ADDRESS", "FOLLOWER_VAULT_FILE",
                "FOLLOWER_VAULT_KEY_FILE")}
            os.environ["COPIER_WALLET_DB"] = str(Path(tmp) / "wallet.sqlite3")
            os.environ["TELEGRAM_ADMIN_CHAT_ID"] = "admin"
            os.environ["COPIER_TRON_RECEIVING_ADDRESS"] = (
                "TTestNetCopierAddress0000000000000000")
            os.environ["FOLLOWER_VAULT_FILE"] = str(Path(tmp) / "vault.json")
            os.environ["FOLLOWER_VAULT_KEY_FILE"] = str(Path(tmp) / "vault.key")
            Path(os.environ["FOLLOWER_VAULT_KEY_FILE"]).write_bytes(os.urandom(32))
            alerter = FakeTG()
            bot = TelegramBot(alerter=alerter)

            def last(chat: str = "200") -> dict | None:
                for item in reversed(alerter.sent):
                    if str(item.get("chat_id")) == chat:
                        return item
                return None

            async def drive() -> None:
                await bot.handle_update(_msg("200", "/start"))
                transcript.append({"step": "client_start", "msg": last()})
                await bot.handle_update(_cb("admin", "admin:pending", "Admin"))
                await bot.handle_update(_cb("admin", "admin:approve:200", "Admin"))
                checks["admin_approved_client"] = (
                    alerter.registry["200"].get("status") == "approved")
                await bot.handle_update(_msg("200", "/menu"))
                transcript.append({"step": "client_menu", "msg": last()})
                await bot.handle_update(_cb("200", "menu:rent"))
                transcript.append({"step": "rent_without_setup", "msg": last()})
                await bot.handle_update(_cb("200", "menu:wallet"))
                transcript.append({"step": "wallet", "msg": last()})
                await bot.handle_update(_cb("200", "menu:deposit"))
                transcript.append({"step": "topup_prompt", "msg": last()})
                await bot.handle_update(_cb("200", "menu:help"))
                transcript.append({"step": "help", "msg": last()})
                await bot.handle_update(_cb("admin", "admin:broadcast", "Admin"))
                transcript.append({"step": "broadcast_prompt", "msg": last("admin")})
                await bot.handle_update(_msg("admin", "paper mode notice", "Admin"))
                transcript.append({"step": "broadcast_sent", "msg": last("admin")})

            asyncio.run(drive())
            for name, value in old_env.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        by_step = {row["step"]: row["msg"] or {} for row in transcript}

        def text_of(step: str) -> str:
            return str((by_step.get(step) or {}).get("text") or "")

        checks["client_welcome"] = "Welcome" in text_of("client_start")
        checks["client_start_buttons"] = bool(
            (by_step.get("client_start") or {}).get("buttons"))
        checks["menu_buttons"] = any(
            "My status" in b["text"]
            for row in ((by_step.get("client_menu") or {}).get("buttons") or [])
            for b in row)
        checks["rent_needs_secure_setup"] = (
            "Secure API setup" in text_of("rent_without_setup")
            or "setup" in text_of("rent_without_setup").lower())
        checks["wallet_topup_button"] = any(
            "Top up" in b["text"]
            for row in ((by_step.get("wallet") or {}).get("buttons") or [])
            for b in row)
        checks["deposit_prompt"] = "/deposit" in text_of("topup_prompt")
        checks["help_command_list"] = "/wallet" in text_of("help")
        checks["broadcast_prompt"] = "Broadcast" in text_of("broadcast_prompt")
        checks["broadcast_sent"] = "Broadcast sent to" in text_of("broadcast_sent")
        checks["callback_acknowledged"] = bool(alerter.answered)

        missing = [k for k, ok in checks.items() if not ok]
        ok = not missing
        detail = {"checks": checks, "missing": missing,
                  "transcript": [{k: v for k, v in row.items()
                                  if k != "msg"} for row in transcript],
                  "messages": len(alerter.sent)}
        msg = ("client TG copier flow green" if ok
               else f"client TG flow missing={missing}")
        self.log(context, msg)
        context["client"] = detail
        return AgentResult(self.name, ok, msg, detail=detail)
