"""Tests for the user-friendly Telegram bot (live/telegram_bot.py)."""

import asyncio
from types import SimpleNamespace

from live.telegram_bot import TelegramBot


class FakeAlerter:
    """In-memory stand-in for TelegramAlerter used by bot tests."""

    def __init__(self) -> None:
        self.token = "token"
        self.chat_id = "admin"
        self.admin_chat_id = "admin"
        self.enabled = True
        self.max_copier_slots = 5
        self.sent: list[dict] = []
        self.html_sent: list[dict] = []
        self.answered: list[tuple] = []
        self.registry: dict[str, dict] = {
            "admin": {"status": "approved", "slot": 1, "name": "Admin"},
            "100": {"status": "pending", "name": "Alice"},
            "101": {"status": "approved", "slot": 2, "name": "Bob"},
            "102": {"status": "declined", "name": "Carol"},
        }
        self.names: dict[str, str] = {}

    async def send(self, text, key="general", force=False, chat_id=None,
                   buttons=None, delete_prior=False):
        self.sent.append(
            {"text": text, "key": key, "force": force, "chat_id": chat_id,
             "buttons": buttons, "delete_prior": delete_prior}
        )
        return True

    async def send_html(self, text, key="general", force=False, chat_id=None,
                        buttons=None, delete_prior=False):
        self.html_sent.append(
            {"text": text, "key": key, "force": force, "chat_id": chat_id,
             "buttons": buttons, "delete_prior": delete_prior}
        )
        return await self.send(
            text, key=key, force=force, chat_id=chat_id, buttons=buttons,
            delete_prior=delete_prior)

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

    def assign_copier_slot(self, registry, user_id, slot_no, days, bot_slot_count, now=None):
        uid = str(user_id)
        target = registry.get(uid)
        if not isinstance(target, dict):
            return "Unknown user."
        if target.get("status") != "approved":
            return "User not approved."
        if target.get("slot") is not None:
            return "Already seated."
        target["status"] = "approved"
        target["slot"] = slot_no
        target["slot_expires_at"] = (now or 0) + days * 86400
        return None

    def extend_copier_slot(self, registry, user_id, days, now=None):
        uid = str(user_id)
        target = registry.get(uid)
        if not isinstance(target, dict) or target.get("slot") is None:
            return "Not seated."
        target["slot_expires_at"] = (target.get("slot_expires_at") or 0) + days * 86400
        return None

    def unassign_copier_slot(self, registry, user_id, now=None):
        uid = str(user_id)
        target = registry.get(uid)
        if not isinstance(target, dict) or target.get("slot") is None:
            return None
        slot = target["slot"]
        target["slot"] = None
        target["slot_expires_at"] = None
        return slot


def bot_with(alerter=None):
    return TelegramBot(alerter=alerter or FakeAlerter())


def last_sent(bot):
    return bot.alerter.sent[-1]


def sent_to(bot, chat_id):
    for msg in reversed(bot.alerter.sent):
        if str(msg["chat_id"]) == str(chat_id):
            return msg
    return None


def run(coro):
    return asyncio.run(coro)


def test_client_start_shows_welcome_menu():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    run(bot.handle_start(chat_id="100", uid="100", name="Alice", first=True))
    msg = last_sent(bot)
    assert msg["chat_id"] == "100"
    assert "Welcome" in msg["text"]
    assert "Alice" in msg["text"]
    assert msg["buttons"] is not None
    assert any("My status" in b["text"] for row in msg["buttons"] for b in row)


def test_admin_start_shows_admin_panel():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    run(bot.handle_start(chat_id="admin", uid="admin", name="Admin", first=True))
    msg = sent_to(bot, "admin")
    assert "logged in as" in msg["text"]
    assert any("Pending" in b["text"] for row in msg["buttons"] for b in row)


def test_client_status_renders_seat():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    run(bot.handle_status(chat_id="101", uid="101"))
    msg = last_sent(bot)
    assert "Bob" in msg["text"]
    assert "Slot 2" in msg["text"]
    assert "APPROVED" in msg["text"]


def test_client_not_approved_cannot_rent():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    run(bot.handle_rent(chat_id="100", uid="100"))
    msg = last_sent(bot)
    assert "not approved" in msg["text"].lower()


def test_callback_menu_status():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb1",
        "data": "menu:status",
        "message": {"chat": {"id": "101"}},
        "from": {"id": "101", "first_name": "Bob"},
    }
    run(bot.handle_callback(query))
    assert bot.alerter.answered == [("cb1", "✓")]
    msg = last_sent(bot)
    assert "Slot 2" in msg["text"]


def test_callback_home_returns_menu():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb2",
        "data": "menu:home",
        "message": {"chat": {"id": "101"}},
        "from": {"id": "101", "first_name": "Bob"},
    }
    run(bot.handle_callback(query))
    msg = last_sent(bot)
    assert "Your account" in msg["text"] or "My status" in msg["text"]


def test_admin_approve_flow():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb3",
        "data": "admin:approve:100",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    assert alerter.registry["100"]["status"] == "approved"
    msg = sent_to(bot, "admin")
    assert "Approved" in msg["text"]


def test_admin_decline_flow():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    alerter.registry["100"] = {"status": "pending", "name": "Alice"}
    query = {
        "id": "cb4",
        "data": "admin:decline:100",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    assert alerter.registry["100"]["status"] == "declined"
    msg = sent_to(bot, "admin")
    assert "Declined" in msg["text"]


def test_non_admin_cannot_use_admin_callbacks():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb5",
        "data": "admin:pending",
        "message": {"chat": {"id": "101"}},
        "from": {"id": "101", "first_name": "Bob"},
    }
    run(bot.handle_callback(query))
    msg = last_sent(bot)
    assert "Admin-only" in msg["text"]


def test_admin_list_users():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb6",
        "data": "admin:users",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    msg = last_sent(bot)
    assert "Registered users" in msg["text"]
    assert "Admin" in msg["text"]


def test_admin_pending_shows_approve_decline_buttons():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb7",
        "data": "admin:pending",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    msg = last_sent(bot)
    assert "Pending applications" in msg["text"]
    assert any(
        "Approve" in b["text"] and "admin:approve:100" in b["callback_data"]
        for row in msg["buttons"] for b in row
    )


def test_handle_start_command_routes():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    update = {
        "update_id": 1,
        "message": {
            "text": "/start",
            "chat": {"id": "101"},
            "from": {"id": "101", "first_name": "Bob"},
        },
    }
    run(bot.handle_update(update))
    msg = last_sent(bot)
    assert "Welcome" in msg["text"]


def test_unknown_text_shows_menu():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    update = {
        "update_id": 2,
        "message": {
            "text": "random gibberish",
            "chat": {"id": "101"},
            "from": {"id": "101", "first_name": "Bob"},
        },
    }
    run(bot.handle_update(update))
    msg = last_sent(bot)
    assert "didn't understand" in msg["text"]


def test_bot_disabled_when_no_credentials(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    bot = TelegramBot()
    assert not bot.alerter.enabled


def test_admin_assign_slot_from_manage_opens_picker():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    alerter.registry["200"] = {"status": "approved", "slot": None, "name": "Dan"}
    query = {
        "id": "cb8",
        "data": "admin:assign:200",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    # assign now opens a slot picker instead of assigning directly
    msg = last_sent(bot)
    assert "Assign slot to Dan" in msg["text"]
    assert any("Slot 3" in b["text"] for row in msg["buttons"] for b in row)
    # then pick a slot
    pick = {
        "id": "cb9",
        "data": "admin:pickslot:200:1",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(pick))
    assert alerter.registry["200"]["slot"] == 1
    msg = last_sent(bot)
    assert "Assigned Slot 1" in msg["text"]




class FakeWallet:
    """In-memory stand-in for CopierWallet used by deposit tests."""

    def __init__(self, balance_units: int = 0) -> None:
        self.balance = balance_units
        self.credited = None

    def balance_units(self, uid: object) -> int:
        return self.balance

    def credit_deposit(self, uid: object, txid: str, amount_sun: int,
                       trx_usdt: float, block_number: int) -> int:
        self.credited = (str(uid), txid, amount_sun, trx_usdt, block_number)
        self.balance += int(amount_sun * trx_usdt * 1000)
        return self.balance


def test_client_wallet_renders(monkeypatch):
    alerter = FakeAlerter()
    alerter.registry["101"] = {"status": "approved", "slot": 2, "name": "Bob"}
    bot = bot_with(alerter)
    run(bot.handle_wallet(chat_id="101", uid="101"))
    msg = last_sent(bot)
    assert "Copier rental wallet" in msg["text"]
    assert "101" in msg["text"]
    assert msg["buttons"] is not None


def test_deposit_no_txid_shows_telegram_backup_prompt(monkeypatch):
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    monkeypatch.delenv("FOLLOWER_SETUP_ORIGIN", raising=False)
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
    run(bot.handle_deposit(chat_id="101", uid="101", txid=None))
    msg = last_sent(bot)
    assert "Telegram hash confirmation is the backup" in msg["text"]
    assert "/deposit TRANSACTION_HASH" in msg["text"]
    assert "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t" in msg["text"]


def test_deposit_rejects_unapproved_user():
    alerter = FakeAlerter()
    alerter.registry["101"] = {"status": "pending", "name": "Bob"}
    bot = bot_with(alerter)
    run(bot.handle_deposit(chat_id="101", uid="101", txid="a" * 64))
    msg = last_sent(bot)
    assert "approval" in msg["text"]


def test_deposit_credits_and_reports(monkeypatch):
    alerter = FakeAlerter()
    alerter.registry["101"] = {"status": "approved", "slot": None, "name": "Bob"}
    bot = bot_with(alerter)
    monkeypatch.setattr(bot, "_credentials_saved", lambda uid: True)
    fake_wallet = FakeWallet(balance_units=5_000_000_000)
    monkeypatch.setattr("live.telegram_bot.CopierWallet", lambda: fake_wallet)
    monkeypatch.setattr(
        "live.telegram_bot.verify_trx_payment",
        lambda txid, receiver: SimpleNamespace(
            txid=txid.lower(),
            amount_trx=2.5,
            amount_sun=2_500_000,
            block_number=123,
        ),
    )
    monkeypatch.setattr("live.telegram_bot.fetch_trx_usdt_price", lambda: 1.0)
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "T" + "A" * 33)
    run(bot.handle_deposit(chat_id="101", uid="101", txid="a" * 64))
    assert fake_wallet.credited is not None
    assert fake_wallet.credited[0] == "101"
    msg = last_sent(bot)
    assert "Deposit confirmed" in msg["text"]
    assert "2.5" in msg["text"]


def test_broadcast_sends_to_all_registered(monkeypatch):
    alerter = FakeAlerter()
    alerter.registry = {
        "admin": {"status": "approved", "name": "Admin"},
        "100": {"status": "pending", "name": "Alice"},
        "101": {"status": "approved", "name": "Bob"},
    }
    bot = bot_with(alerter)
    run(bot.handle_broadcast(chat_id="admin", message="hello everyone"))
    targets = [m["chat_id"] for m in alerter.sent]
    assert targets.count("100") == 1
    assert targets.count("101") == 1
    assert targets.count("admin") == 2  # broadcast to self + confirmation
    confirm = [m for m in alerter.sent if m["chat_id"] == "admin"][-1]
    assert "Broadcast sent" in confirm["text"]


def test_broadcast_usage_when_empty():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    run(bot.handle_broadcast(chat_id="admin", message=""))
    msg = last_sent(bot)
    assert "Usage:" in msg["text"]


def test_admin_unassign_slot():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    alerter.registry["101"] = {
        "status": "approved", "slot": 2, "name": "Bob",
        "open_trade_count": 0, "protective_orders_active": False,
    }
    query = {
        "id": "cb9",
        "data": "admin:unassign:101",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    assert alerter.registry["101"]["slot"] is None
    msg = last_sent(bot)
    assert "Released" in msg["text"]


def test_admin_slots_button_lists_users():
    alerter = FakeAlerter()
    bot = bot_with(alerter)
    query = {
        "id": "cb10",
        "data": "admin:slots",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    msg = last_sent(bot)
    assert "Registered users" in msg["text"]


def test_admin_broadcast_button_prompts_then_sends_text():
    alerter = FakeAlerter()
    alerter.registry = {
        "admin": {"status": "approved", "name": "Admin"},
        "101": {"status": "approved", "slot": 1, "name": "Bob"},
    }
    bot = bot_with(alerter)
    query = {
        "id": "cb11",
        "data": "admin:broadcast",
        "message": {"chat": {"id": "admin"}},
        "from": {"id": "admin", "first_name": "Admin"},
    }
    run(bot.handle_callback(query))
    assert "Type the message" in last_sent(bot)["text"]
    update = {
        "message": {
            "text": "maintenance at 10pm",
            "chat": {"id": "admin"},
            "from": {"id": "admin", "first_name": "Admin"},
        }
    }
    run(bot.handle_update(update))
    delivered = [m for m in alerter.sent if str(m["chat_id"]) == "101"]
    assert delivered and "maintenance at 10pm" in delivered[-1]["text"]
    assert "Broadcast sent" in last_sent(bot)["text"]


def test_deposit_reports_duplicate_hash(monkeypatch):
    from live.copier_wallet import WalletError

    alerter = FakeAlerter()
    alerter.registry["101"] = {"status": "approved", "slot": None, "name": "Bob"}
    bot = bot_with(alerter)
    monkeypatch.setattr(bot, "_credentials_saved", lambda uid: True)

    class DuplicateWallet(FakeWallet):
        def credit_deposit(self, uid, txid, amount_sun, trx_usdt, block_number):
            raise WalletError("transaction hash was already credited")

    monkeypatch.setattr("live.telegram_bot.CopierWallet", lambda: DuplicateWallet())
    monkeypatch.setattr(
        "live.telegram_bot.verify_trx_payment",
        lambda txid, receiver: SimpleNamespace(
            txid=txid.lower(), amount_trx=1.0, amount_sun=1_000_000,
            block_number=5,
        ),
    )
    monkeypatch.setattr("live.telegram_bot.fetch_trx_usdt_price", lambda: 1.0)
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "T" + "A" * 33)
    run(bot.handle_deposit(chat_id="101", uid="101", txid="b" * 64))
    assert "already credited" in last_sent(bot)["text"]


def test_menu_commands_include_wallet_and_deposit():
    sent = []

    class CommandAlerter(FakeAlerter):
        async def set_commands(self, commands):
            sent.extend(commands)
            return True

    bot = bot_with(CommandAlerter())
    run(bot.set_menu_commands())
    names = {row["command"] for row in sent}
    assert {"wallet", "deposit"}.issubset(names)
    assert not {"market", "trade", "snipe"} & names


def test_client_extend_button_extends_existing_seat(monkeypatch):
    alerter = FakeAlerter()
    alerter.registry["101"] = {
        "status": "approved", "slot": 2, "name": "Bob",
        "slot_expires_at": 1_000_000.0,
    }
    bot = bot_with(alerter)
    monkeypatch.setattr(bot, "_credentials_saved", lambda uid: True)
    query = {
        "id": "cb12",
        "data": "menu:rent:30",
        "message": {"chat": {"id": "101"}},
        "from": {"id": "101", "first_name": "Bob"},
    }
    run(bot.handle_callback(query))
    assert alerter.registry["101"]["slot_expires_at"] > 1_000_000.0
    assert "extended by 30 day" in last_sent(bot)["text"]


def test_rent_requires_saved_api_credentials(monkeypatch):
    alerter = FakeAlerter()
    alerter.registry["101"] = {"status": "approved", "slot": None, "name": "Bob"}
    bot = bot_with(alerter)
    monkeypatch.setattr(bot, "_credentials_saved", lambda uid: False)
    query = {
        "id": "cb13",
        "data": "menu:rent:30",
        "message": {"chat": {"id": "101"}},
        "from": {"id": "101", "first_name": "Bob"},
    }
    run(bot.handle_callback(query))
    assert alerter.registry["101"]["slot"] is None
    assert "secure api setup" in last_sent(bot)["text"].lower()


def test_deposit_requires_saved_api_credentials(monkeypatch):
    alerter = FakeAlerter()
    alerter.registry["101"] = {"status": "approved", "slot": None, "name": "Bob"}
    bot = bot_with(alerter)
    monkeypatch.setattr(bot, "_credentials_saved", lambda uid: False)
    called = []
    monkeypatch.setattr(
        "live.telegram_bot.verify_trx_payment",
        lambda txid, receiver: called.append(txid),
    )
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "T" + "A" * 33)
    run(bot.handle_deposit(chat_id="101", uid="101", txid="a" * 64))
    assert called == []
    assert "secure api setup" in last_sent(bot)["text"].lower()


def test_owns_only_friendly_menu_namespaces():
    bot = bot_with()
    assert bot.owns_update({"callback_query": {"data": "menu:status"}})
    assert bot.owns_update({"callback_query": {"data": "admin:broadcast"}})
    # Legacy engine callbacks and admin application buttons stay with the engine.
    assert not bot.owns_update({"callback_query": {"data": "copier_status"}})
    assert not bot.owns_update({"callback_query": {"data": "admin_approve:100"}})
    assert bot.owns_update({"message": {"chat": {"id": 1}, "text": "/menu"}})
    assert bot.owns_update({"message": {"chat": {"id": 1}, "text": "/admin"}})
    assert bot.owns_update({"message": {"chat": {"id": 1}, "text": "/monitor"}})
    assert bot.owns_update({"message": {"chat": {"id": 1}, "text": "/broadcast hello"}})
    assert bot.owns_update({"message": {"chat": {"id": 1}, "text": "/deposit abc"}})
    # Regular engine commands keep flowing through the legacy handler.
    assert not bot.owns_update({"message": {"chat": {"id": 1}, "text": "/status"}})


def test_owns_pending_broadcast_text_only_for_admin():
    bot = bot_with()
    bot._awaiting_broadcast.add("admin")
    assert bot.owns_update({"message": {"chat": {"id": "admin"}, "text": "hello everyone"}})
    assert not bot.owns_update({"message": {"chat": {"id": "100"}, "text": "hello"}})
    # Slash commands are never swallowed as broadcast text.
    assert not bot.owns_update({"message": {"chat": {"id": "admin"}, "text": "/status"}})


def test_https_topup_button_keeps_telegram_hash_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLLOWER_SETUP_ORIGIN", "https://copy.example.test")
    monkeypatch.setenv("FOLLOWER_PORTAL_TOKEN_FILE", str(tmp_path / "portal_tokens.json"))
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
    bot = TelegramBot(FakeAlerter(), https_available=lambda: True)

    run(bot.handle_deposit(chat_id="101", uid="101", txid=None))
    message = last_sent(bot)
    assert "on-site confirmation" in message["text"]
    assert "/deposit YOUR_TRANSACTION_HASH" in message["text"]
    url_buttons = [button for row in message["buttons"] for button in row if button.get("url")]
    assert len(url_buttons) == 1
    assert url_buttons[0]["url"].startswith("https://copy.example.test/topup#token=")
    token = url_buttons[0]["url"].split("#token=", 1)[1]
    assert (tmp_path / "portal_tokens.json").exists()
    assert token not in message["text"]


def test_https_topup_button_absent_when_service_is_down(monkeypatch):
    monkeypatch.setenv("FOLLOWER_SETUP_ORIGIN", "https://copy.example.test")
    monkeypatch.setenv("COPIER_TRON_RECEIVING_ADDRESS", "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
    bot = TelegramBot(FakeAlerter(), https_available=lambda: False)

    run(bot.handle_deposit(chat_id="101", uid="101", txid=None))
    message = last_sent(bot)
    assert "HTTPS top-up is unavailable right now" in message["text"]
    assert "/deposit YOUR_TRANSACTION_HASH" in message["text"]
    assert not any(button.get("url") for row in message["buttons"] for button in row)


def test_monitor_command_is_admin_only_and_issues_https_link(tmp_path, monkeypatch):
    monkeypatch.setenv("FOLLOWER_SETUP_ORIGIN", "https://copy.example.test")
    monkeypatch.setenv("FOLLOWER_PORTAL_TOKEN_FILE", str(tmp_path / "portal_tokens.json"))
    monkeypatch.setenv("TELEGRAM_ADMIN_CHAT_ID", "900")
    bot = TelegramBot(FakeAlerter(), https_available=lambda: True)

    run(bot.handle_update({
        "message": {
            "chat": {"id": "900"},
            "from": {"id": "900", "first_name": "Admin"},
            "text": "/monitor",
        }
    }))
    admin_message = last_sent(bot)
    assert "read-only" in admin_message["text"].lower()
    url_buttons = [button for row in admin_message["buttons"] for button in row if button.get("url")]
    assert url_buttons[0]["url"].startswith("https://copy.example.test/monitor#token=")

    run(bot.handle_update({
        "message": {
            "chat": {"id": "101"},
            "from": {"id": "101", "first_name": "Bob"},
            "text": "/monitor",
        }
    }))
    assert "admin-only" in last_sent(bot)["text"].lower()


def test_friendly_replies_use_html_mode_and_escape_user_values():
    alerter = FakeAlerter()
    bot = bot_with(alerter)

    text, _buttons = bot.render_welcome("100", "<Alice & Co>", False)
    run(bot.handle_start(chat_id="100", uid="100", name="<Alice & Co>", first=True))

    assert "&lt;Alice &amp; Co&gt;" in text
    assert "<code>100</code>" in text
    assert "`" not in text
    assert alerter.html_sent
    assert "<b>&lt;Alice &amp; Co&gt;</b>" in alerter.html_sent[-1]["text"]
