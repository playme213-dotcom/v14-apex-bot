"""Verified governor fill alerts must not fire for rejected candidates."""

import asyncio
from types import SimpleNamespace

import live.slot_engine as live_engine

BASE = live_engine.ENGINE


class FakeTelegram:
    enabled = True

    def __init__(self):
        self.sent = []

    async def send(self, message, key="general", force=False, **kwargs):
        self.sent.append({"message": message, "key": key, "force": force})
        return 1


def _dispatch_engine():
    engine = object.__new__(BASE.V14MultiSlotPortfolioEngine)
    slot = BASE.PhysicalSlot(
        slot_no=1, tier=1, max_lev=5.0, budget_pct=1.0 / 3.0,
        tp1_r=1.5, tp2_r=3.0, sl_dist=0.05)
    strategy = SimpleNamespace(
        enabled=True, in_position=False, last_conviction="HIGH",
        last_conviction_score=83.0)
    engine.slots = {1: slot}
    engine.strategy_pool = {"SR_PIVOT_1H": strategy}
    engine.telegram = FakeTelegram()
    engine.dry_run = True
    engine.market = "SOL/USDT:USDT"
    return engine, slot, strategy


def _run_dispatch(engine):
    return asyncio.run(engine._dispatch_and_notify(
        [(1, "SR_PIVOT_1H")], 100.0, 105.0, True, True, False))


def test_rejected_candidate_does_not_post_a_governor_alert():
    engine, slot, _strategy = _dispatch_engine()

    async def reject(*_args, **_kwargs):
        return None

    engine.allocate_and_enter = reject

    fill = _run_dispatch(engine)

    assert fill is None
    assert not slot.occupied
    assert engine.telegram.sent == []


def test_verified_fill_posts_exactly_one_execution_alert():
    engine, slot, _strategy = _dispatch_engine()
    entry_time = 1_700_000_000.0

    async def fill(*_args, **_kwargs):
        slot.occupied = True
        slot.active_strat_key = "SR_PIVOT_1H"
        slot.direction = "short"
        slot.entry_price = 100.0
        slot.size = 10.0
        slot.entry_lev = 2.5
        slot.entry_cap = 5.0
        slot.conviction_score = 83.0
        slot.entry_time = entry_time
        return None

    engine.allocate_and_enter = fill

    result = _run_dispatch(engine)

    assert result["slot_no"] == 1
    assert result["strat_key"] == "SR_PIVOT_1H"
    assert len(engine.telegram.sent) == 1
    alert = engine.telegram.sent[0]
    assert alert["key"] == f"governor_fill:1:SR_PIVOT_1H:{int(entry_time * 1000)}"
    assert alert["force"] is False
    assert "V14 PAPER FILL" in alert["message"]
    assert "SLOT-01 | SR_PIVOT_1H" in alert["message"]
    assert "Notional: $1,000.00" in alert["message"]
    assert "Effective leverage: 2.50x | Ceiling: 5.0x" in alert["message"]
