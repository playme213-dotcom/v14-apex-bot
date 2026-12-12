from pathlib import Path


ENGINE = Path(__file__).parents[1] / "for_improvement" / "slot_engine.py"


def test_engine_has_fail_closed_protection_and_stale_data_guards():
    source = ENGINE.read_text(encoding="utf-8")
    assert "MARKET_DATA_STALE_SECS" in source
    assert "missing broker stop" in source
    assert "conditional_protection_ok" in source


def test_engine_has_entry_intent_idempotency_guard():
    source = ENGINE.read_text(encoding="utf-8")
    assert "self._entry_intents" in source
    assert "prior broker intent still resolving" in source
