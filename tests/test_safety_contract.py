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


def test_entry_hooks_require_startup_setup_before_opening_orders():
    source = ENGINE.read_text(encoding="utf-8")
    assert "required account setup has not passed" in source
    assert "await self._prepare_active_copiers_for_signals()" in source
    assert "await prepare_copier_account(" in source


def test_shadow_test_mode_pauses_new_live_entries_and_scale_ins():
    source = ENGINE.read_text(encoding="utf-8")
    assert "Live entry paused during testnet shadow signal mode" in source
    assert "if getattr(self, \"copier_shadow_test_mode\", False):" in source
    assert "Live positions and live mode are unchanged" not in source


def test_telegram_update_offset_persists_only_handled_update(tmp_path, monkeypatch):
    import importlib

    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    engine_module = importlib.import_module("for_improvement.slot_engine")
    path = tmp_path / "telegram-offset.txt"
    monkeypatch.setenv("TELEGRAM_UPDATE_OFFSET_FILE", str(path))
    engine = object.__new__(engine_module.V14MultiSlotPortfolioEngine)
    engine.telegram_update_offset = 0

    engine._ack_telegram_update(41)

    assert engine.telegram_update_offset == 42
    assert path.read_text(encoding="ascii") == "42"
    restored = object.__new__(engine_module.V14MultiSlotPortfolioEngine)
    assert restored._load_telegram_update_offset() == 42
