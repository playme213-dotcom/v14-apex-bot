"""User-friendly Telegram bot with inline-button menus for clients and admin.

Layers on top of :class:`live.telegram_alerts.TelegramAlerter` without changing
its behaviour:

* **Client menu** (any approved user): view account/seat status, rent or extend
  a copier slot, view my slot, help.
* **Admin menu** (the configured admin chat): review pending applications,
  approve/decline with one button, list users, assign/unassign slots, broadcast
  a message to every registered user.
* Every interaction uses Telegram **inline keyboards** (callback_query buttons)
  so users tap options instead of typing commands.
* Nothing raises: network/parse failures are swallowed so the bot can never
  block trading.  When credentials are missing the bot is a silent no-op.

Environment
-----------
TELEGRAM_BOT_TOKEN   : bot token from @BotFather (required)
TELEGRAM_CHAT_ID     : primary/admin chat id (required, defaults to admin)
TELEGRAM_ADMIN_CHAT_ID : admin chat id (defaults to TELEGRAM_CHAT_ID)
TELEGRAM_ALERT_COOLDOWN : cooldown in seconds for outgoing alerts (default 60)

Run the long-polling loop directly::

    python3 -m live.telegram_bot   # needs TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
"""
from __future__ import annotations

import asyncio
import html
import json
import os
import time
from pathlib import Path
from typing import Any

from live.telegram_alerts import TelegramAlerter
from live.copier_wallet import CopierWallet, WalletError, fetch_trx_usdt_price
from live.tron_payments import PaymentVerificationError, verify_trx_payment


# Callback-data namespaces so the router can tell a client tap from an admin tap.
CB_MENU = "menu"
CB_ADMIN = "admin"


def _button(text: str, callback_data: str) -> dict[str, str]:
    return {"text": text, "callback_data": callback_data}


def _url_button(text: str, url: str) -> dict[str, str]:
    return {"text": text, "url": url}


def _row(*buttons: dict[str, str]) -> list[dict[str, str]]:
    return list(buttons)


def _e(value: object) -> str:
    return html.escape(str(value), quote=False)


class TelegramBot:
    """Inline-keyboard Telegram bot for copier rental (client) and admin control."""

    def __init__(self, alerter: TelegramAlerter | None = None,
                 https_available=None) -> None:
        self.alerter = alerter or TelegramAlerter()
        self.admin_chat_id = os.getenv(
            "TELEGRAM_ADMIN_CHAT_ID", self.alerter.chat_id
        ).strip()
        self._https_available = https_available
        self._running = False
        self._last_update_id = 0
        self._awaiting_broadcast: set[str] = set()
        # Tracks the live menu message id per chat so menus edit in place
        # instead of piling up residue in the chat.
        self._menu_msg_id: dict[str, int] = {}

    # ------------------------------------------------------------------ send

    async def send_text(
        self,
        text: str,
        chat_id: object | None = None,
        buttons: list[list[dict[str, str]]] | None = None,
        key: str = "bot",
        force: bool = False,
        delete_prior: bool = False,
    ) -> bool:
        options = {
            "key": key,
            "force": force,
            "chat_id": chat_id,
            "buttons": buttons,
        }
        if delete_prior:
            options["delete_prior"] = True
        html_sender = getattr(self.alerter, "send_html", None)
        if callable(html_sender):
            return await html_sender(text, **options)
        return await self.alerter.send(text, **options)

    async def answer_callback(self, callback_id: object, text: str = "") -> bool:
        return await self.alerter.answer_callback_query(callback_id, text)

    # ------------------------------------------------------------- menu send (residue-free)

    async def send_menu(self, chat_id: object, text: str,
                        buttons: list[list[dict[str, str]]],
                        key: str = "menu", force: bool = True) -> bool | int:
        """Render a menu, editing the previous menu message in place when
        possible so the chat never accumulates residue.

        Falls back to deleting the old message and sending a new one when the
        existing message can no longer be edited.
        """
        target = str(chat_id)
        prior_id = self._menu_msg_id.get(target)
        if prior_id:
            ok = await self.alerter.edit_message(target, prior_id, text, buttons)
            if ok:
                return prior_id
            try:
                await self.alerter.delete_message(target, prior_id)
            except Exception:
                pass
        result = await self.send_text(
            text, chat_id=chat_id, buttons=buttons, key=key, force=force,
            delete_prior=True)
        if isinstance(result, int):
            self._menu_msg_id[target] = result
        return result

    # ------------------------------------------------------------- formatting

    @staticmethod
    def _fmt_row(row: dict[str, Any], uid: str) -> str:
        status = str(row.get("status", "unknown")).upper()
        slot = row.get("slot")
        slot_str = f"Slot {slot}" if slot is not None else "unassigned"
        expiry = row.get("slot_expires_at")
        if expiry is not None:
            try:
                remaining = float(expiry) - time.time()
                days = max(0, int(remaining // 86400))
                expiry_str = f"{days} day(s) left" if days else "expiring soon"
            except (TypeError, ValueError):
                expiry_str = "unknown expiry"
        else:
            expiry_str = "no term"
        name = str(row.get("name", uid))
        trades = row.get("open_trade_count", 0)
        protection = row.get("protective_orders_active")
        prot_str = (
            "active SL/TP"
            if protection is True
            else "no SL/TP"
            if protection is False
            else "state unknown"
        )
        return (
            f"• <b>{_e(name)}</b> (<code>{_e(uid)}</code>)\n"
            f"  status: <b>{_e(status)}</b> | {_e(slot_str)} | {_e(expiry_str)}\n"
            f"  open trades: {trades} | {prot_str}"
        )

    def _pending_count(self, registry: dict[str, dict]) -> int:
        return sum(
            1
            for row in registry.values()
            if isinstance(row, dict) and row.get("status") == "pending"
        )

    def _is_admin(self, chat_id: object) -> bool:
        return str(chat_id) == str(self.admin_chat_id) and bool(self.admin_chat_id)

    def _credentials_saved(self, uid: str) -> bool:
        """Match the engine's rental rule: encrypted API setup must exist."""
        try:
            from live.follower_vault import FollowerVault
            return FollowerVault().get(str(uid)) is not None
        except Exception:
            return False

    def _https_ready(self) -> bool:
        origin = os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/")
        if not origin.startswith("https://"):
            return False
        if self._https_available is None:
            return True
        try:
            return bool(self._https_available())
        except Exception:
            return False

    def _topup_https_link(self, uid: str) -> str | None:
        if not self._https_ready():
            return None
        try:
            from live.follower_onboarding import issue_topup_link
            return issue_topup_link(
                str(uid), os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/"))
        except Exception:
            return None

    def _monitor_https_link(self, uid: str) -> str | None:
        if not self._https_ready():
            return None
        try:
            from live.follower_onboarding import issue_monitor_link
            return issue_monitor_link(
                str(uid), os.getenv("FOLLOWER_SETUP_ORIGIN", "").rstrip("/"))
        except Exception:
            return None

    # ------------------------------------------------------------- menus

    def client_menu_buttons(self) -> list[list[dict[str, str]]]:
        return [
            _row(_button("📊 My status", f"{CB_MENU}:status")),
            _row(_button("💳 Wallet", f"{CB_MENU}:wallet")),
            _row(_button("🏢 Rent / extend slot", f"{CB_MENU}:rent")),
            _row(_button("❓ Help", f"{CB_MENU}:help")),
        ]

    def admin_menu_buttons(self) -> list[list[dict[str, str]]]:
        return [
            _row(
                _button("📋 Pending", f"{CB_ADMIN}:pending"),
                _button("👥 Users", f"{CB_ADMIN}:users"),
            ),
            _row(
                _button("🎫 Slots", f"{CB_ADMIN}:slots"),
                _button("📣 Broadcast", f"{CB_ADMIN}:broadcast"),
            ),
            _row(
                _button("🌐 HTTPS monitor", f"{CB_ADMIN}:monitor"),
                _button("🏠 Home", f"{CB_ADMIN}:home"),
            ),
        ]

    def admin_home_buttons(self) -> list[list[dict[str, str]]]:
        return [
            _row(_button("📋 Pending applications", f"{CB_ADMIN}:pending")),
            _row(_button("👥 List users", f"{CB_ADMIN}:users")),
            _row(_button("🎫 Manage slots", f"{CB_ADMIN}:slots")),
            _row(_button("📣 Broadcast", f"{CB_ADMIN}:broadcast")),
            _row(_button("🌐 HTTPS monitor", f"{CB_ADMIN}:monitor")),
        ]

    def rent_buttons(self) -> list[list[dict[str, str]]]:
        return [
            _row(_button("7 days", f"{CB_MENU}:rent:7"), _button("30 days", f"{CB_MENU}:rent:30")),
            _row(_button("90 days", f"{CB_MENU}:rent:90"), _button("365 days", f"{CB_MENU}:rent:365")),
            _row(_button("◀ Back", f"{CB_MENU}:home")),
        ]

    # ------------------------------------------------------------- rendering

    def render_welcome(self, uid: str, name: str, is_admin: bool) -> tuple[str, list[list[dict[str, str]]]]:
        text = (
            f"👋 Welcome, <b>{_e(name)}</b> (<code>{_e(uid)}</code>).\n\n"
            "I manage your copier rental and seat assignments for the trading bot.\n\n"
        )
        if is_admin:
            text += (
                "You are logged in as <b>admin</b>. Use the buttons below to review "
                "applications and manage copier seats.\n"
            )
            return text, self.admin_menu_buttons()
        text += (
            "Use the buttons below to check your status, rent or extend a copier "
            "slot, or get help.\n"
        )
        return text, self.client_menu_buttons()

    def render_client_status(self, registry: dict[str, dict], uid: str, name: str) -> tuple[str, list[list[dict[str, str]]]]:
        row = registry.get(uid, {})
        if not isinstance(row, dict):
            row = {}
        if not name or str(name) == str(uid):
            name = str(row.get("name") or uid)
        status = str(row.get("status", "not registered")).upper()
        lines = [
            f"📊 <b>Your account</b> — {_e(name)} (<code>{_e(uid)}</code>)",
            f"Status: <b>{_e(status)}</b>",
        ]
        if row.get("slot") is not None:
            try:
                remaining = float(row.get("slot_expires_at") or 0) - time.time()
                days = max(0, int(remaining // 86400))
            except (TypeError, ValueError):
                days = 0
            lines.append(f"Seat: Slot {row['slot']} ({days} day(s) left)")
            lines.append(f"Open trades: {row.get('open_trade_count', 0)}")
            prot = row.get("protective_orders_active")
            lines.append(
                "SL/TP: active"
                if prot is True
                else "SL/TP: none" if prot is False
                else "SL/TP: state unknown"
            )
        else:
            lines.append("Seat: not assigned — rent a slot to start copying.")
        lines.append("")
        lines.append("Tap Rent / extend slot to get a seat.")
        return "\n".join(lines), self.client_menu_buttons()

    def render_admin_panel(self) -> tuple[str, list[list[dict[str, str]]]]:
        text = (
            "🛠 <b>Admin panel</b>\n\n"
            "Review applications, manage copier seats, or broadcast to all users."
        )
        return text, self.admin_menu_buttons()

    def render_pending(self, registry: dict[str, dict]) -> tuple[str, list[list[dict[str, str]]]]:
        pending = [
            (uid, row)
            for uid, row in registry.items()
            if isinstance(row, dict) and row.get("status") == "pending"
        ]
        if not pending:
            text = "📋 <b>Pending applications</b>\n\nNo pending applications."
            return text, self.admin_home_buttons()
        lines = ["📋 <b>Pending applications</b>\n"]
        buttons: list[list[dict[str, str]]] = []
        for uid, row in pending:
            name = str(row.get("name", uid))
            lines.append(f"• {_e(name)} (<code>{_e(uid)}</code>)")
            buttons.append(
                _row(
                    _button("✅ Approve", f"{CB_ADMIN}:approve:{uid}"),
                    _button("❌ Decline", f"{CB_ADMIN}:decline:{uid}"),
                )
            )
        buttons.append(_row(_button("◀ Back", f"{CB_ADMIN}:home")))
        return "\n".join(lines), buttons

    def render_users(self, registry: dict[str, dict]) -> tuple[str, list[list[dict[str, str]]]]:
        lines = ["👥 <b>Registered users</b>\n"]
        buttons: list[list[dict[str, str]]] = []
        count = 0
        for uid, row in registry.items():
            if not isinstance(row, dict):
                continue
            count += 1
            lines.append(self._fmt_row(row, uid))
            buttons.append(
                _row(
                    _button(f"Manage {uid[-6:]}", f"{CB_ADMIN}:manage:{uid}"),
                )
            )
        if count == 0:
            lines.append("No registered users.")
        buttons.append(_row(_button("◀ Back", f"{CB_ADMIN}:home")))
        return "\n".join(lines), buttons

    def render_slot_manage(self, registry: dict[str, dict], uid: str) -> tuple[str, list[list[dict[str, str]]]]:
        row = registry.get(uid, {})
        if not isinstance(row, dict):
            row = {}
        name = str(row.get("name", uid))
        status = str(row.get("status", "unknown")).upper()
        slot = row.get("slot")
        seat_text = f"Slot {slot}" if slot is not None else "unassigned"
        text = (
            f"🎫 <b>Manage {_e(name)}</b> (<code>{_e(uid)}</code>)\n"
            f"Status: <b>{_e(status)}</b>\n"
            f"Seat: {_e(seat_text)}"
        )
        buttons: list[list[dict[str, str]]] = []
        if status == "APPROVED" and slot is not None:
            buttons.append(
                _row(_button("➕ Extend 30 days", f"{CB_ADMIN}:extend:{uid}:30"))
            )
            buttons.append(
                _row(_button("⏹ Unassign slot", f"{CB_ADMIN}:unassign:{uid}"))
            )
        elif status == "APPROVED" and slot is None:
            buttons.append(
                _row(_button("➕ Assign slot", f"{CB_ADMIN}:assign:{uid}"))
            )
        buttons.append(_row(_button("◀ Back to users", f"{CB_ADMIN}:users")))
        return text, buttons

    # ------------------------------------------------------------- handlers

    def admin_slot_picker(self, registry: dict[str, dict], target_uid: str) -> tuple[str, list[list[dict[str, str]]]]:
        """Show available slot numbers for the admin to assign to a user."""
        row = registry.get(target_uid, {})
        if not isinstance(row, dict):
            row = {}
        name = str(row.get("name", target_uid))
        max_slots = int(getattr(self.alerter, "max_copier_slots", 5) or 5)
        seated = {
            int(item["slot"])
            for item in registry.values()
            if isinstance(item, dict)
            and item.get("status") == "approved"
            and item.get("slot") is not None
        }
        available = [n for n in range(1, max_slots + 1) if n not in seated]
        text = (
            f"🎫 <b>Assign slot to {_e(name)}</b> (<code>{_e(target_uid)}</code>)\n"
            f"Pick a seat number. Available: {', '.join(map(str, available)) or 'none'}"
        )
        buttons: list[list[dict[str, str]]] = []
        for n in available:
            buttons.append([_button(f"Slot {n}", f"{CB_ADMIN}:pickslot:{target_uid}:{n}")])
        buttons.append([_button("◀ Back", f"{CB_ADMIN}:manage:{target_uid}")])
        return text, buttons

    async def handle_start(self, chat_id: object, uid: str, name: str, first: bool) -> None:
        self.alerter.save_user_name(chat_id, name)
        is_admin = self._is_admin(chat_id)
        text, buttons = self.render_welcome(uid, name, is_admin)
        await self.send_menu(chat_id, text, buttons, key=f"start:{uid}", force=True)

    async def handle_help(self, chat_id: object) -> None:
        text = (
            "❓ <b>Help</b>\n\n"
            "• <b>My status</b> — view your copier seat and rental.\n"
            "• <b>Rent / extend slot</b> — get or renew a copier seat (admin approves).\n"
            "• <b>Top up</b> — open HTTPS QR top-up, or use /deposit TRANSACTION_HASH as backup.\n"
            "• Admin can approve applications, assign slots, and broadcast.\n\n"
            "Commands: /start  /menu  /status  /wallet  /deposit  /help\n"
            "Admin: /admin  /monitor\n"
        )
        await self.send_menu(chat_id, text, self.client_menu_buttons(), key="help", force=True)

    async def handle_monitor(self, chat_id: object) -> None:
        if not self._is_admin(chat_id):
            await self.send_text(
                "🚫 Admin-only command.", chat_id=chat_id,
                key=f"monitor:deny:{chat_id}", force=True)
            return
        link = self._monitor_https_link(str(chat_id))
        if not link:
            await self.send_text(
                "🌐 The HTTPS remote monitor is not configured or its service is offline. "
                "Use /status in Telegram and ask the administrator to check the HTTPS service.",
                chat_id=chat_id, key=f"monitor:offline:{chat_id}", force=True)
            return
        await self.send_text(
            "🌐 <b>V14 Remote Monitor</b>\n\n"
            "Open this short-lived HTTPS link from any browser. It is read-only: "
            "no trade, market, configuration, or API credential controls.\n"
            "Never forward the link.\n\n" + _e(link),
            chat_id=chat_id,
            buttons=[[_url_button("🌐 Open remote monitor", link)]],
            key=f"monitor:link:{chat_id}", force=True)

    async def handle_status(self, chat_id: object, uid: str) -> None:
        registry = self.alerter.load_user_registry()
        names = self.alerter.load_user_names()
        row = registry.get(uid, {})
        name = str(names.get(uid) or (row or {}).get("name") or uid)
        text, buttons = self.render_client_status(registry, uid, name)
        await self.send_menu(chat_id, text, buttons, key=f"status:{uid}", force=True)

    # ------------------------------------------------------------- wallet / topup

    def render_wallet_menu(self, uid: str) -> tuple[str, list[list[dict[str, str]]]]:
        registry = self.alerter.load_user_registry()
        row = registry.get(uid, {})
        if not isinstance(row, dict):
            row = {}
        wallet = CopierWallet()
        balance = wallet.balance_units(uid) / 1_000_000_000
        slot = row.get("slot")
        seat_text = f"Slot {slot}" if slot is not None else "not assigned"
        status = str(row.get("status", "not registered")).upper()
        address = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
        topup_link = self._topup_https_link(uid) if address else None
        lines = [
            f"💳 Copier rental wallet — {_e(uid)}",
            f"Balance: {balance:.6f} credits (1 credit = 1 USDT)",
            f"Status: {_e(status)} | Seat: {_e(seat_text)}",
        ]
        if address:
            lines.append("")
            lines.append("Deposit native TRX on the TRON network to this address:\n" + _e(address))
            if topup_link:
                lines.append(
                    "\nTap HTTPS top-up for a QR code and on-site confirmation. "
                    "If HTTPS is unavailable, send /deposit TRANSACTION_HASH here in Telegram."
                )
            else:
                lines.append(
                    "\nAfter the transfer confirms, submit /deposit TRANSACTION_HASH. "
                    "HTTPS top-up is currently unavailable, so Telegram confirmation remains the backup."
                )
        else:
            lines.append("")
            lines.append("TRX deposits are not configured yet. Contact the admin.")
        buttons = []
        if topup_link:
            buttons.append([_url_button("🌐 HTTPS top-up + QR", topup_link)])
            buttons.append([_button("📋 Telegram hash fallback", f"{CB_MENU}:deposit")])
        else:
            buttons.append([_button("➕ Top up (TRX)", f"{CB_MENU}:deposit")])
        buttons.extend([
            [_button("📊 My status", f"{CB_MENU}:status")],
            [_button("◀ Back", f"{CB_MENU}:home")],
        ])
        return "\n".join(lines), buttons

    async def handle_wallet(self, chat_id: object, uid: str) -> None:
        text, buttons = self.render_wallet_menu(uid)
        await self.send_menu(
            chat_id, text, buttons, key=f"wallet:{uid}", force=True
        )

    async def _send_deposit_prompt(self, chat_id: object, uid: str) -> None:
        address = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
        if not address:
            await self.send_text(
                "TRX deposits are not configured yet. Contact the admin.",
                chat_id=chat_id,
                buttons=[[_button("◀ Back", f"{CB_MENU}:wallet")]],
                key=f"deposit:prompt:{uid}",
                force=True,
            )
            return
        topup_link = self._topup_https_link(uid)
        if topup_link:
            text = (
                "➕ <b>Top up with TRX</b>\n\n"
                "1. Tap <b>Open HTTPS top-up</b> for the QR code, address, and on-site confirmation.\n"
                "2. Send native TRX on the TRON network only.\n"
                "3. Paste the transaction hash on the HTTPS page.\n\n"
                "<b>Telegram backup:</b> if HTTPS is unavailable, send\n"
                "<code>/deposit YOUR_TRANSACTION_HASH</code>\n\n"
                f"TRON address:\n<code>{_e(address)}</code>\n\n"
                "Credits appear only after the transfer is confirmed."
            )
            buttons = [
                [_url_button("🌐 Open HTTPS top-up", topup_link)],
                [_button("◀ Back", f"{CB_MENU}:wallet")],
            ]
        else:
            text = (
                "➕ <b>Top up with TRX</b>\n\n"
                "1. Send native TRX on the TRON network to this address:\n"
                f"<code>{_e(address)}</code>\n\n"
                "2. Submit the transaction hash exactly like this:\n"
                "<code>/deposit YOUR_TRANSACTION_HASH</code>\n\n"
                "HTTPS top-up is unavailable right now; Telegram hash confirmation is the backup via "
                "<code>/deposit TRANSACTION_HASH</code>. "
                "Credits appear after the transfer is confirmed."
            )
            buttons = [[_button("◀ Back", f"{CB_MENU}:wallet")]]
        await self.send_menu(
            chat_id, text, buttons, key=f"deposit:prompt:{uid}", force=True)

    async def handle_deposit(
        self, chat_id: object, uid: str, txid: str | None
    ) -> None:
        if not txid:
            await self._send_deposit_prompt(chat_id, uid)
            return
        registry = self.alerter.load_user_registry()
        row = registry.get(uid, {})
        if not isinstance(row, dict) or row.get("status") != "approved":
            await self.send_menu(
                chat_id,
                "Register with /start and wait for admin approval before topping up.",
                [[_button("◀ Back", f"{CB_MENU}:wallet")]],
                key=f"deposit:not_approved:{uid}",
                force=True,
            )
            return
        if not self._credentials_saved(uid):
            await self.send_text(
                "🔐 Complete secure API setup before topping up. Ask the admin for "
                "the one-time HTTPS setup link; never send credentials in Telegram.",
                chat_id=chat_id,
                key=f"deposit:setup:{uid}",
                force=True,
            )
            return
        receiver = os.getenv("COPIER_TRON_RECEIVING_ADDRESS", "").strip()
        if not receiver:
            await self.send_text(
                "TRX deposits are not configured yet. Contact the administrator.",
                chat_id=chat_id,
                key=f"deposit:not_configured:{uid}",
                force=True,
            )
            return
        try:
            payment = await asyncio.to_thread(
                verify_trx_payment, txid, receiver
            )
            trx_usdt = await asyncio.to_thread(fetch_trx_usdt_price)
            wallet = CopierWallet()
            credited_units = wallet.credit_deposit(
                uid, payment.txid, payment.amount_sun, trx_usdt, payment.block_number
            )
            credited = credited_units / 1_000_000_000
            balance = wallet.balance_units(uid) / 1_000_000_000
            await self.send_text(
                f"✅ Deposit confirmed: {payment.amount_trx:.6f} TRX x ${trx_usdt:.6f} = "
                f"{credited:.6f} credits\nNew balance: {balance:.6f} credits",
                chat_id=chat_id,
                key=f"deposit:ok:{uid}",
                force=True,
            )
        except PaymentVerificationError as exc:
            await self.send_text(
                f"❌ {_e(exc)}", chat_id=chat_id, key=f"deposit:err:{uid}", force=True
            )
        except WalletError as exc:
            await self.send_text(
                f"❌ Deposit not credited: {_e(exc)}",
                chat_id=chat_id,
                key=f"deposit:err:{uid}",
                force=True,
            )
        except Exception:
            await self.send_text(
                "Could not verify and credit that transaction. Check the hash and retry.",
                chat_id=chat_id,
                key=f"deposit:err:{uid}",
                force=True,
            )

    async def handle_broadcast(self, chat_id: object, message: str) -> None:
        if not message:
            await self.send_text(
                "Usage: /broadcast your message here",
                chat_id=chat_id,
                key=f"broadcast:usage:{chat_id}",
                force=True,
            )
            return
        registry = self.alerter.load_user_registry()
        targets = [uid for uid, row in registry.items() if isinstance(row, dict)]
        sent = 0
        for target_uid in targets:
            try:
                delivered = await self.send_text(
                    f"📣 Broadcast from admin\n\n{_e(message)}",
                    chat_id=target_uid,
                    key=f"broadcast:{target_uid}",
                    force=True,
                )
                if delivered:
                    sent += 1
            except Exception:
                pass
        await self.send_text(
            f"✅ Broadcast sent to {sent} of {len(targets)} registered user(s).",
            chat_id=chat_id,
            key=f"broadcast:done:{chat_id}",
            force=True,
        )

    async def handle_menu(self, chat_id: object, uid: str, name: str, is_admin: bool) -> None:
        self.alerter.save_user_name(chat_id, name)
        if is_admin:
            text, buttons = self.render_admin_panel()
        else:
            registry = self.alerter.load_user_registry()
            text, buttons = self.render_client_status(registry, uid, name)
        await self.send_text(text, chat_id=chat_id, buttons=buttons, key=f"menu:{uid}", force=True)

    async def handle_rent(self, chat_id: object, uid: str) -> None:
        registry = self.alerter.load_user_registry()
        row = registry.get(uid, {})
        if not isinstance(row, dict) or row.get("status") != "approved":
            text = (
                "🏢 <b>Rent a slot</b>\n\n"
                "Your account is not approved yet. Ask the admin to approve your "
                "application, then you can rent a copier seat."
            )
            await self.send_text(text, chat_id=chat_id, buttons=self.client_menu_buttons(), key=f"rent:{uid}", force=True)
            return
        if not self._credentials_saved(uid):
            text = (
                "🔐 <b>Secure API setup required</b>\n\n"
                "Complete the secure Gate API setup before renting a copier slot. "
                "Never send API keys or secrets in Telegram — ask the admin for the "
                "one-time HTTPS setup link."
            )
            await self.send_text(
                text, chat_id=chat_id,
                buttons=[[_button("◀ Back", f"{CB_MENU}:home")]],
                key=f"rent:setup:{uid}", force=True)
            return
        if row.get("slot") is not None:
            text = (
                f"🏢 <b>Rent / extend slot</b>\n\n"
                f"You already hold Slot {row['slot']}. Use Extend to add more days."
            )
            await self.send_text(text, chat_id=chat_id, buttons=self.rent_buttons(), key=f"rent:{uid}", force=True)
            return
        text = (
            "🏢 <b>Rent a copier slot</b>\n\n"
            "Choose a rental term. The admin must approve the assignment before the "
            "seat becomes active."
        )
        await self.send_text(text, chat_id=chat_id, buttons=self.rent_buttons(), key=f"rent:{uid}", force=True)

    async def handle_callback(self, query: dict[str, Any]) -> None:
        """Route a callback_query (inline-button tap) to the right handler."""
        callback_id = query.get("id")
        data = str(query.get("data", ""))
        message = query.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        from_user = query.get("from") or {}
        uid = str(from_user.get("id", ""))
        name = str(from_user.get("first_name") or from_user.get("username") or uid)

        # Always acknowledge the tap so the button stops spinning.
        await self.answer_callback(callback_id, "✓")

        if chat_id is None:
            return

        # Save the user's name whenever we see them.
        if uid and name and name != uid:
            self.alerter.save_user_name(chat_id, name)

        is_admin = self._is_admin(chat_id)

        # -------- client callbacks --------
        if data == f"{CB_MENU}:home":
            registry = self.alerter.load_user_registry()
            text, buttons = self.render_client_status(registry, uid, name)
            await self.send_menu(chat_id, text, buttons, key=f"menu:{uid}", force=True)
            return
        if data == f"{CB_MENU}:status":
            await self.handle_status(chat_id, uid)
            return
        if data == f"{CB_MENU}:wallet":
            await self.handle_wallet(chat_id, uid)
            return
        if data == f"{CB_MENU}:deposit":
            await self._send_deposit_prompt(chat_id, uid)
            return
        if data == f"{CB_MENU}:rent":
            await self.handle_rent(chat_id, uid)
            return
        if data.startswith(f"{CB_MENU}:rent:"):
            days = int(data.split(":")[2])
            await self._do_rent(chat_id, uid, days)
            return
        if data == f"{CB_MENU}:help":
            await self.handle_help(chat_id)
            return

        # -------- admin callbacks --------
        if not is_admin:
            await self.send_text(
                "🚫 Admin-only area.", chat_id=chat_id, key=f"admin_deny:{uid}", force=True
            )
            return

        if data == f"{CB_ADMIN}:home" or data == f"{CB_ADMIN}:panel":
            text, buttons = self.render_admin_panel()
            await self.send_text(text, chat_id=chat_id, buttons=buttons, key="admin:home", force=True)
            return
        if data == f"{CB_ADMIN}:monitor":
            await self.handle_monitor(chat_id)
            return
        if data == f"{CB_ADMIN}:pending":
            registry = self.alerter.load_user_registry()
            text, buttons = self.render_pending(registry)
            await self.send_text(text, chat_id=chat_id, buttons=buttons, key="admin:pending", force=True)
            return
        if data == f"{CB_ADMIN}:users":
            registry = self.alerter.load_user_registry()
            text, buttons = self.render_users(registry)
            await self.send_text(text, chat_id=chat_id, buttons=buttons, key="admin:users", force=True)
            return
        if data == f"{CB_ADMIN}:slots":
            registry = self.alerter.load_user_registry()
            text, buttons = self.render_users(registry)
            await self.send_text(text, chat_id=chat_id, buttons=buttons, key="admin:slots", force=True)
            return
        if data.startswith(f"{CB_ADMIN}:approve:"):
            target_uid = data.split(":", 2)[2]
            await self._admin_approve(chat_id, target_uid)
            return
        if data.startswith(f"{CB_ADMIN}:decline:"):
            target_uid = data.split(":", 2)[2]
            await self._admin_decline(chat_id, target_uid)
            return
        if data.startswith(f"{CB_ADMIN}:manage:"):
            target_uid = data.split(":", 2)[2]
            registry = self.alerter.load_user_registry()
            text, buttons = self.render_slot_manage(registry, target_uid)
            await self.send_text(text, chat_id=chat_id, buttons=buttons, key=f"admin:manage:{target_uid}", force=True)
            return
        if data.startswith(f"{CB_ADMIN}:assign:"):
            target_uid = data.split(":", 2)[2]
            registry = self.alerter.load_user_registry()
            text, buttons = self.admin_slot_picker(registry, target_uid)
            await self.send_text(text, chat_id=chat_id, buttons=buttons, key=f"admin:assign:{target_uid}", force=True)
            return
        if data.startswith(f"{CB_ADMIN}:pickslot:"):
            _, _, target_uid, slot_no = data.split(":", 3)
            registry = self.alerter.load_user_registry()
            err = self.alerter.assign_copier_slot(
                registry, target_uid, slot_no=int(slot_no), days=30, bot_slot_count=self.alerter.max_copier_slots, now=time.time()
            )
            self.alerter.save_user_registry(registry)
            if err:
                await self.send_text(
                    f"❌ {_e(err)}", chat_id=chat_id, key=f"admin:pickslot:{target_uid}", force=True
                )
            else:
                await self.send_text(
                    f"✅ Assigned Slot {slot_no} (30 days) to {target_uid}.",
                    chat_id=chat_id,
                    key=f"admin:pickslot:{target_uid}",
                    force=True,
                )
            return
        if data.startswith(f"{CB_ADMIN}:unassign:"):
            target_uid = data.split(":", 2)[2]
            registry = self.alerter.load_user_registry()
            result = self.alerter.unassign_copier_slot(registry, target_uid, now=time.time())
            self.alerter.save_user_registry(registry)
            if isinstance(result, str):
                await self.send_text(f"⚠ {_e(result)}", chat_id=chat_id, key=f"admin:unassign:{target_uid}", force=True)
            else:
                await self.send_text(
                    f"✅ Released Slot {result} for {target_uid}.",
                    chat_id=chat_id,
                    key=f"admin:unassign:{target_uid}",
                    force=True,
                )
            return
        if data.startswith(f"{CB_ADMIN}:extend:"):
            _, _, target_uid, days = data.split(":", 3)
            registry = self.alerter.load_user_registry()
            err = self.alerter.extend_copier_slot(registry, target_uid, int(days), now=time.time())
            self.alerter.save_user_registry(registry)
            if err:
                await self.send_text(
                    f"❌ {_e(err)}", chat_id=chat_id, key=f"admin:extend:{target_uid}", force=True
                )
            else:
                await self.send_text(
                    f"✅ Extended {target_uid} by {days} days.",
                    chat_id=chat_id,
                    key=f"admin:extend:{target_uid}",
                    force=True,
                )
            return
        if data == f"{CB_ADMIN}:broadcast":
            self._awaiting_broadcast.add(str(chat_id))
            text = (
                "📣 <b>Broadcast</b>\n\n"
                "Type the message you want every registered user to receive."
            )
            await self.send_text(
                text, chat_id=chat_id, buttons=self.admin_home_buttons(),
                key="admin:broadcast", force=True)
            return

        # Unknown callback: ignore silently.

    def _first_free_slot(self, registry: dict[str, dict]) -> int | None:
        max_slots = int(getattr(self.alerter, "max_copier_slots", 5) or 5)
        seated = {
            int(item["slot"])
            for item in registry.values()
            if isinstance(item, dict)
            and item.get("status") == "approved"
            and item.get("slot") is not None
        }
        for n in range(1, max_slots + 1):
            if n not in seated:
                return n
        return None

    async def _do_rent(self, chat_id: object, uid: str, days: int) -> None:
        registry = self.alerter.load_user_registry()
        row = registry.get(uid, {})
        if not isinstance(row, dict) or row.get("status") != "approved":
            await self.send_text(
                "🚫 Your account is not approved. Ask the admin first.",
                chat_id=chat_id,
                key=f"rent:deny:{uid}",
                force=True,
            )
            return
        if not self._credentials_saved(uid):
            await self.send_text(
                "🔐 Complete secure API setup before renting or extending a seat. "
                "Ask the admin for the one-time HTTPS setup link.",
                chat_id=chat_id,
                key=f"rent:setup:{uid}",
                force=True,
            )
            return
        if row.get("slot") is not None:
            err = self.alerter.extend_copier_slot(registry, uid, days, now=time.time())
            self.alerter.save_user_registry(registry)
            if err:
                await self.send_text(
                    f"❌ {_e(err)}", chat_id=chat_id, key=f"rent:err:{uid}", force=True
                )
                return
            await self.send_text(
                f"✅ Slot {row['slot']} extended by {days} day(s).",
                chat_id=chat_id,
                key=f"rent:ok:{uid}",
                force=True,
            )
            return
        slot_no = self._first_free_slot(registry)
        if slot_no is None:
            await self.send_text(
                "🚫 No copier seats are available right now. Ask the admin to add more.",
                chat_id=chat_id,
                key=f"rent:full:{uid}",
                force=True,
            )
            return
        err = self.alerter.assign_copier_slot(
            registry, uid, slot_no=slot_no, days=days, bot_slot_count=self.alerter.max_copier_slots, now=time.time()
        )
        self.alerter.save_user_registry(registry)
        if err:
            await self.send_text(
                f"❌ {_e(err)}", chat_id=chat_id, key=f"rent:err:{uid}", force=True
            )
            return
        await self.send_text(
            f"✅ Slot {slot_no} activated for {days} day(s). Billing starts when "
            f"your copier is active.",
            chat_id=chat_id,
            key=f"rent:ok:{uid}",
            force=True,
        )

    async def _admin_approve(self, chat_id: object, target_uid: str) -> None:
        registry = self.alerter.load_user_registry()
        row = registry.get(target_uid)
        if not isinstance(row, dict) or row.get("status") != "pending":
            await self.send_text(
                "⚠ No pending application for that user.",
                chat_id=chat_id,
                key=f"admin:approve:noop:{target_uid}",
                force=True,
            )
            return
        row["status"] = "approved"
        row["api_validated"] = False
        self.alerter.save_user_registry(registry)
        name = str(row.get("name", target_uid))
        await self.send_text(
            f"✅ Approved {_e(name)} (<code>{_e(target_uid)}</code>).",
            chat_id=chat_id,
            key=f"admin:approve:{target_uid}",
            force=True,
        )
        # Notify the new user.
        try:
            await self.send_text(
                "✅ Your application was <b>approved</b>.\n"
                "Use /menu to view your status and rent a copier slot.",
                chat_id=target_uid,
                key=f"notify:approved:{target_uid}",
                force=True,
            )
        except Exception:
            pass

    async def _admin_decline(self, chat_id: object, target_uid: str) -> None:
        registry = self.alerter.load_user_registry()
        row = registry.get(target_uid)
        if not isinstance(row, dict) or row.get("status") != "pending":
            await self.send_text(
                "⚠ No pending application for that user.",
                chat_id=chat_id,
                key=f"admin:decline:noop:{target_uid}",
                force=True,
            )
            return
        row["status"] = "declined"
        self.alerter.save_user_registry(registry)
        name = str(row.get("name", target_uid))
        await self.send_text(
            f"❌ Declined {_e(name)} (<code>{_e(target_uid)}</code>).",
            chat_id=chat_id,
            key=f"admin:decline:{target_uid}",
            force=True,
        )
        try:
            await self.send_text(
                "❌ Your application was <b>declined</b>. Contact the admin for details.",
                chat_id=target_uid,
                key=f"notify:declined:{target_uid}",
                force=True,
            )
        except Exception:
            pass

    # ------------------------------------------------------------- polling

    def owns_update(self, update: dict[str, Any]) -> bool:
        """Return True when the friendly menu should handle this update.

        The engine runs a single Telegram long-poll loop for its copier/admin
        commands and billing maintenance. Router callers use this predicate to
        hand over only the inline-menu namespaces, /menu, /admin, /broadcast,
        /deposit, and the admin's pending broadcast text. Everything else
        keeps flowing through the engine's existing handlers.
        """
        if "callback_query" in update:
            data = str((update.get("callback_query") or {}).get("data", ""))
            return data.startswith((f"{CB_MENU}:", f"{CB_ADMIN}:"))
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        if not text:
            return False
        command = text.split()[0].lower()
        if command in ("/menu", "/admin", "/monitor", "/broadcast", "/deposit"):
            return True
        chat_id = (message.get("chat") or {}).get("id")
        return (str(chat_id) in self._awaiting_broadcast
                and self._is_admin(chat_id)
                and not command.startswith("/"))

    async def handle_update(self, update: dict[str, Any]) -> None:
        """Dispatch one Telegram update (message or callback_query)."""
        try:
            if "callback_query" in update:
                await self.handle_callback(update["callback_query"])
                return
            message = update.get("message") or {}
            text = (message.get("text") or "").strip()
            chat = message.get("chat") or {}
            chat_id = chat.get("id")
            from_user = message.get("from") or {}
            uid = str(from_user.get("id", ""))
            name = str(from_user.get("first_name") or from_user.get("username") or uid)
            if not chat_id or not text:
                return
            command = text.split()[0].lower()
            if (str(chat_id) in self._awaiting_broadcast
                    and self._is_admin(chat_id) and not command.startswith("/")):
                self._awaiting_broadcast.discard(str(chat_id))
                await self.handle_broadcast(chat_id, text)
                return
            if command == "/start":
                await self.handle_start(chat_id, uid, name, first=True)
            elif command == "/help":
                await self.handle_help(chat_id)
            elif command == "/status":
                await self.handle_status(chat_id, uid)
            elif command == "/menu":
                await self.handle_menu(chat_id, uid, name, self._is_admin(chat_id))
            elif command == "/wallet":
                await self.handle_wallet(chat_id, uid)
            elif command == "/deposit":
                parts = text.split()
                await self.handle_deposit(chat_id, uid, parts[1] if len(parts) > 1 else None)
            elif command == "/broadcast":
                if not self._is_admin(chat_id):
                    await self.send_text(
                        "🚫 Admin-only command.", chat_id=chat_id, key="admin:deny", force=True
                    )
                else:
                    message = " ".join(text.split()[1:])
                    await self.handle_broadcast(chat_id, message)
            elif command == "/monitor":
                await self.handle_monitor(chat_id)
            elif command == "/admin":
                if not self._is_admin(chat_id):
                    await self.send_text(
                        "🚫 Admin-only command.", chat_id=chat_id, key="admin:deny", force=True
                    )
                else:
                    await self.handle_menu(chat_id, uid, name, is_admin=True)
            else:
                # Unknown text: show the main menu instead of a cryptic error.
                is_admin = self._is_admin(chat_id)
                if is_admin:
                    text, buttons = self.render_admin_panel()
                else:
                    registry = self.alerter.load_user_registry()
                    text, buttons = self.render_client_status(registry, uid, name)
                await self.send_text(
                    "I didn't understand that. Here is your menu:",
                    chat_id=chat_id,
                    buttons=buttons,
                    key="fallback:menu",
                    force=True,
                )
        except Exception:
            # Never let a bad update crash the polling loop.
            pass

    async def set_menu_commands(self) -> None:
        """Register the slash-command list shown in Telegram's input field."""
        commands = [
            {"command": "start", "description": "Welcome / main menu"},
            {"command": "menu", "description": "Open your main menu"},
            {"command": "status", "description": "View your copier status"},
            {"command": "wallet", "description": "Balance and TRX deposit address"},
            {"command": "deposit", "description": "Credit a TRX top-up by transaction hash"},
            {"command": "help", "description": "Show help"},
            {"command": "admin", "description": "Admin panel (admin only)"},
            {"command": "monitor", "description": "Open HTTPS read-only monitor (admin only)"},
        ]
        await self.alerter.set_commands(commands)

    async def run_polling(self, poll_interval: float = 2.0) -> None:
        """Long-poll Telegram for updates and dispatch them.

        Runs until cancelled. Safe to start as an asyncio task alongside the
        trading engine; it never raises.
        """
        if not self.alerter.enabled:
            return
        self._running = True
        try:
            await self.set_menu_commands()
        except Exception:
            pass
        while self._running:
            try:
                updates = await self.alerter.updates(offset=self._last_update_id + 1)
                for update in updates:
                    update_id = int(update.get("update_id", 0))
                    if update_id > self._last_update_id:
                        self._last_update_id = update_id
                    await self.handle_update(update)
            except Exception:
                pass
            await asyncio.sleep(poll_interval)

    def stop(self) -> None:
        self._running = False


def main() -> None:
    """Entry point for `python3 -m live.telegram_bot`."""
    import logging

    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    bot = TelegramBot()
    if not bot.alerter.enabled:
        print("Telegram bot is disabled: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
        return
    try:
        asyncio.run(bot.run_polling())
    except KeyboardInterrupt:
        bot.stop()
        print("Telegram bot stopped.")


if __name__ == "__main__":
    main()
