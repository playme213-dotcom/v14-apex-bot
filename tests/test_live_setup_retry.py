"""Regression tests for recovering from a latched live setup failure."""

import asyncio
import os
import tempfile
from types import SimpleNamespace

os.environ.setdefault("LOG_DIR", tempfile.mkdtemp(prefix="v14-setup-retry-"))

import for_improvement.slot_engine as engine_module
import live.copier_trading as copier_trading


SETUP_REASON = (
    "Required Gate futures setup failed; live entries blocked: ExchangeError")


def _make_engine():
    engine = object.__new__(engine_module.V14MultiSlotPortfolioEngine)
    engine.market = "SOL/USDT:USDT"
    engine.exchange = object()
    engine.dry_run = False
    engine.copy_paper_signals = False
    engine.trade_setup_ready = False
    engine.safety_halt = True
    engine.safety_halt_reason = SETUP_REASON
    engine._last_setup_retry_at = 0.0
    engine.strategy_pool = {
        "setup": SimpleNamespace(
            last_margin_reject_msg="Trading blocked: required account setup has not passed",
            last_margin_reject_time=123.0),
        "margin": SimpleNamespace(
            last_margin_reject_msg="Trading blocked: insufficient margin",
            last_margin_reject_time=456.0),
    }
    return engine


def test_setup_retry_reenables_entries_and_clears_stale_rows(monkeypatch):
    calls = []

    async def fake_prepare(exchange, market, leverage, **kwargs):
        calls.append((exchange, market, leverage))

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = _make_engine()

    asyncio.run(engine._retry_live_setup())

    assert calls == [(engine.exchange, "SOL/USDT:USDT", 5)]
    assert engine.trade_setup_ready is True
    assert engine.safety_halt is False
    assert engine.safety_halt_reason == ""
    assert engine.strategy_pool["setup"].last_margin_reject_msg == ""
    assert engine.strategy_pool["setup"].last_margin_reject_time == 0.0
    # Unrelated rejection text must survive so operators still see it.
    assert engine.strategy_pool["margin"].last_margin_reject_msg == (
        "Trading blocked: insufficient margin")


def test_failed_setup_retry_keeps_halt_and_rate_limits_retries(monkeypatch):
    calls = []

    async def failing_prepare(exchange, market, leverage, **kwargs):
        calls.append(market)
        raise RuntimeError("still not ready")

    monkeypatch.setattr(copier_trading, "prepare_copier_account", failing_prepare)
    engine = _make_engine()

    asyncio.run(engine._retry_live_setup())
    asyncio.run(engine._retry_live_setup())

    assert calls == ["SOL/USDT:USDT"]
    assert engine.trade_setup_ready is False
    assert engine.safety_halt is True
    assert engine.safety_halt_reason == SETUP_REASON
    assert engine.strategy_pool["setup"].last_margin_reject_msg.startswith(
        "Trading blocked: required account setup")


def test_paper_copier_retry_prepares_copiers_not_the_gate_account():
    engine = _make_engine()
    engine.dry_run = True
    engine.copy_paper_signals = True
    prepared = []

    async def fake_prepare_copiers():
        prepared.append(True)

    engine._prepare_active_copiers_for_signals = fake_prepare_copiers

    asyncio.run(engine._retry_live_setup())

    assert prepared == [True]
    assert engine.trade_setup_ready is True
    assert engine.safety_halt is False


def test_plain_paper_run_does_not_attempt_live_setup(monkeypatch):
    calls = []

    async def fake_prepare(exchange, market, leverage, **kwargs):
        calls.append(market)

    monkeypatch.setattr(copier_trading, "prepare_copier_account", fake_prepare)
    engine = _make_engine()
    engine.dry_run = True
    engine.copy_paper_signals = False

    asyncio.run(engine._retry_live_setup())

    assert calls == []
    assert engine.trade_setup_ready is False
