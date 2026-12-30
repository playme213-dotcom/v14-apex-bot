"""Live execution uses a fixed 5% SL and does not cut trades on time."""

import asyncio
import os
import tempfile
from types import SimpleNamespace

os.environ.setdefault("LOG_DIR", tempfile.mkdtemp(prefix="v14-fixed-sl-test-"))
os.environ.setdefault("V14_TRACE", "0")

from for_improvement import slot_engine as base_engine
from live import slot_engine as live_engine


def test_time_stop_due_honours_disable_switch(monkeypatch):
    monkeypatch.setattr(base_engine, "TIME_STOPS_ENABLED", False)
    assert base_engine.time_stop_due(10000.0, 60.0, -5.0) is False
    monkeypatch.setattr(base_engine, "TIME_STOPS_ENABLED", True)
    monkeypatch.setattr(base_engine, "TIME_STOP_MIN_PROGRESS_R", -1.0)
    assert base_engine.time_stop_due(61.0, 60.0, -5.0) is True


def test_fixed_entry_stop_distance_is_exact_percentage():
    assert base_engine.fixed_entry_sl_distance(59.4, 5.0) == 2.97
    assert base_engine.fixed_entry_sl_distance(0.0, 5.0) == 0.0
    assert base_engine.fixed_entry_sl_distance(100.0, 0.0) == 0.0


def test_live_init_sets_five_percent_sl_and_disables_time_exits(monkeypatch):
    monkeypatch.delenv("TIME_STOPS_ENABLED", raising=False)
    monkeypatch.delenv("ENTRY_FIXED_SL_PCT", raising=False)
    old_flag = live_engine.ENGINE.TIME_STOPS_ENABLED
    try:
        engine = SimpleNamespace()
        live_engine.PluginSlotEngine._init_beta_exits(engine)
        assert engine.entry_fixed_sl_pct == 5.0
        assert engine.time_stops_enabled is False
        assert engine.sl_atr_exact is False
        assert live_engine.ENGINE.TIME_STOPS_ENABLED is False
    finally:
        live_engine.ENGINE.TIME_STOPS_ENABLED = old_flag


def test_live_init_uses_master_params_sl_when_env_unset(monkeypatch):
    monkeypatch.delenv("ENTRY_FIXED_SL_PCT", raising=False)
    engine = SimpleNamespace(_governor_config={"entry_min_sl_pct": 2.0})
    live_engine.PluginSlotEngine._init_beta_exits(engine)
    assert engine.entry_fixed_sl_pct == 2.0


def test_fixed_stop_target_is_side_aware():
    target = live_engine.PluginSlotEngine._fixed_stop_target
    assert target(59.4, "short", 5.0) == 62.37
    assert target(59.4, "long", 5.0) == 56.43


def test_open_wide_stop_is_tightened_to_five_percent():
    class StopFixEngine:
        _fixed_stop_target = staticmethod(
            live_engine.PluginSlotEngine._fixed_stop_target)

        def __init__(self):
            self.entry_fixed_sl_pct = 5.0
            self.sub_market_slots = {}
            self.armed = []
            self.saved = 0
            self.slots = {
                1: SimpleNamespace(
                    slot_no=1, occupied=True, be_active=False, tp1_hit=False,
                    entry_price=59.4, sl_price=64.2, sl_dist=6.1,
                    direction="short", tp1_r=0.8, tp2_r=1.2),
            }

        async def arm_slot_exchange_stop(self, slot):
            self.armed.append(slot.slot_no)
            slot.stop_order_id = "test-stop"

        def save_statistics(self):
            self.saved += 1

    engine = StopFixEngine()
    asyncio.run(
        live_engine.PluginSlotEngine._enforce_fixed_stops(engine))
    slot = engine.slots[1]
    assert slot.sl_price == 62.37
    assert slot.sl_dist == 2.97
    assert slot.tp1_price == 57.02
    assert slot.tp2_price == 55.84
    assert engine.armed == [1]
    assert engine.saved == 1


def test_sub_short_wide_stop_is_tightened_even_with_stale_be_flag():
    class SubStopEngine:
        _fixed_stop_target = staticmethod(
            live_engine.PluginSlotEngine._fixed_stop_target)

        def __init__(self):
            self.entry_fixed_sl_pct = 5.0
            self.slots = {}
            self.saved = 0
            self.armed = []
            self.sub_market_slots = {
                13: {
                    "status": "open", "paper": False, "entry_price": 100.0,
                    "sl_price": 106.0, "side": "short", "sl_pct": 6.0,
                    "risk_per_unit": 6.0, "be_active": True,
                }
            }

        async def _arm_sub_market_stop(self, slot_no):
            self.armed.append(slot_no)
            return True

        def _save_sub_market_slots(self):
            self.saved += 1

        def _sub_slot_name(self, slot_no):
            return f"SUB-{slot_no}"

    engine = SubStopEngine()
    asyncio.run(
        live_engine.PluginSlotEngine._enforce_fixed_stops(engine))
    slot = engine.sub_market_slots[13]
    assert slot["sl_price"] == 105.0
    assert slot["be_active"] is False
    assert engine.armed == [13]


def test_sub_rearm_failure_rolls_back_stop_for_retry():
    class FailingSubStopEngine:
        _fixed_stop_target = staticmethod(
            live_engine.PluginSlotEngine._fixed_stop_target)

        def __init__(self):
            self.entry_fixed_sl_pct = 5.0
            self.slots = {}
            self.saved = 0
            self.sub_market_slots = {
                13: {
                    "status": "open", "paper": False, "entry_price": 100.0,
                    "sl_price": 106.0, "side": "short", "sl_pct": 6.0,
                    "risk_per_unit": 6.0, "be_active": False,
                }
            }

        async def _arm_sub_market_stop(self, slot_no):
            return False

        def _save_sub_market_slots(self):
            self.saved += 1

        def _sub_slot_name(self, slot_no):
            return f"SUB-{slot_no}"

    engine = FailingSubStopEngine()
    asyncio.run(
        live_engine.PluginSlotEngine._enforce_fixed_stops(engine))
    slot = engine.sub_market_slots[13]
    assert slot["sl_price"] == 106.0
    assert slot["sl_pct"] == 6.0
    assert engine.saved == 1
