import asyncio
import os
import tempfile
from types import SimpleNamespace

import pytest

os.environ.setdefault("LOG_DIR", tempfile.mkdtemp(prefix="v14-mode-switch-"))

from for_improvement.slot_engine import V14MultiSlotPortfolioEngine
from live import copier_trading


def _dry_engine():
    engine = object.__new__(V14MultiSlotPortfolioEngine)
    engine.dry_run = True
    engine.slots = {}
    engine.long_bull_active = False
    engine.trade_setup_ready = False
    engine.market = "SOL/USDT:USDT"
    engine.exchange = SimpleNamespace(apiKey="", secret="")

    async def validate(_key, _secret):
        return True, "credentials verified"

    async def update_balance():
        engine.balance_updated = True

    engine._validate_live_credentials = validate
    engine.update_account_balance = update_balance
    engine._persist_run_mode = lambda *_args, **_kwargs: None
    return engine


@pytest.mark.parametrize("allow_existing, expected_flat", [
    (False, True),
    (True, False),
])
def test_live_switch_can_explicitly_allow_existing_gate_exposure(
        monkeypatch, allow_existing, expected_flat):
    calls = []

    async def fake_prepare(_exchange, _market, _leverage, *,
                           require_flat=True):
        calls.append(require_flat)

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("GATE_API_KEY", "old-key")
    monkeypatch.setenv("GATE_API_SECRET", "old-secret")
    engine = _dry_engine()

    result = asyncio.run(engine.set_run_mode(
        "live", "key", "secret",
        allow_existing_exposure=allow_existing))

    assert result["status"] == "ok"
    assert calls == [expected_flat]
    assert engine.dry_run is False
    assert engine.trade_setup_ready is True
    if allow_existing:
        assert "not managed by the bot" in result["message"]


def test_set_mode_control_passes_the_explicit_override():
    engine = object.__new__(V14MultiSlotPortfolioEngine)
    captured = []

    async def fake_set_mode(mode, key, secret, *, allow_existing_exposure=False):
        captured.append((mode, key, secret, allow_existing_exposure))
        return {"status": "ok", "message": "switched"}

    engine.set_run_mode = fake_set_mode
    result = asyncio.run(engine.process_control_action({
        "action": "set_mode",
        "mode": "live",
        "api_key": "key",
        "api_secret": "secret",
        "allow_existing_exposure": True,
    }))

    assert result["status"] == "ok"
    assert captured == [("live", "key", "secret", True)]
