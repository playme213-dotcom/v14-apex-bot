"""SR strategies are short/bear priority: long setups are skipped by default."""
import live.slot_engine as slot_engine


def test_sr_long_blocked_by_default(monkeypatch):
    monkeypatch.setattr(slot_engine, "SR_LONG_SIDE_ENABLED", False)
    assert slot_engine.sr_long_side_blocked("SR_SWING_4H", "long")
    assert slot_engine.sr_long_side_blocked("SR_BOLL_1H", "LONG")
    assert not slot_engine.sr_long_side_blocked("SR_SWING_4H", "short")


def test_sr_long_can_be_enabled(monkeypatch):
    monkeypatch.setattr(slot_engine, "SR_LONG_SIDE_ENABLED", True)
    assert not slot_engine.sr_long_side_blocked("SR_SWING_4H", "long")


def test_non_sr_long_is_untouched(monkeypatch):
    monkeypatch.setattr(slot_engine, "SR_LONG_SIDE_ENABLED", False)
    assert not slot_engine.sr_long_side_blocked("ALT_REJECT_SHORT", "long")
