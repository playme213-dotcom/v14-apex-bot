from pathlib import Path

import pytest

ENGINE = Path(__file__).parents[1] / "for_improvement" / "slot_engine.py"
LIVE_ENGINE = Path(__file__).parents[1] / "live" / "slot_engine.py"


def test_engine_has_fail_closed_protection_and_stale_data_guards():
    source = ENGINE.read_text(encoding="utf-8")
    assert "MARKET_DATA_STALE_SECS" in source
    assert "missing broker stop" in source
    assert "conditional_protection_ok" in source


def test_engine_has_entry_intent_idempotency_guard():
    source = ENGINE.read_text(encoding="utf-8")
    assert "self._entry_intents" in source
    assert "prior broker intent still resolving" in source


def test_default_entry_spacing_is_two_atr():
    source = ENGINE.read_text(encoding="utf-8")
    assert 'ENTRY_MIN_SPACING_ATR = float(os.getenv("ENTRY_MIN_SPACING_ATR", "2.0"))' in source
    assert 'trace("entry_spacing_reject"' in source


def test_smart_grid_entry_spacing_is_directional(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("V14_TRACE", "0")
    from for_improvement import slot_engine as engine

    assert engine.ENTRY_SPACING_MODE == "trend"
    assert engine.entry_spacing_check(99.0, [100.0], 2.0, "short")[0]
    assert not engine.entry_spacing_check(98.0, [100.0], 2.0, "short")[0]
    assert engine.entry_spacing_check(98.0, [100.0, 96.0], 2.0, "short")[0]
    assert not engine.entry_spacing_check(94.0, [100.0, 96.0], 2.0, "short")[0]
    assert engine.entry_spacing_check(101.0, [100.0], 2.0, "long")[0]
    assert not engine.entry_spacing_check(102.0, [100.0], 2.0, "long")[0]
    assert engine.entry_spacing_check(99.0, [100.0], 2.0, "short", "both")[0]
    assert engine.entry_spacing_check(101.0, [100.0], 2.0, "short", "both")[0]


def test_minimum_entry_sl_is_five_percent_on_all_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("V14_TRACE", "0")
    from for_improvement import slot_engine as engine

    assert engine.ENTRY_MIN_SL_PCT == 0.05
    assert engine.enforce_entry_min_sl(1.0, 100.0) == 5.0
    assert engine.enforce_entry_min_sl(10.0, 100.0) == 10.0
    assert "safe_sl_dist = enforce_entry_min_sl(" in ENGINE.read_text(encoding="utf-8")
    assert "same 5% minimum stop" in LIVE_ENGINE.read_text(encoding="utf-8")


def test_minimum_tp1_distance_stays_one_r_under_five_percent_floor(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("V14_TRACE", "0")
    from for_improvement import slot_engine as engine

    assert engine.effective_tp1_r(0.5, stage_num=1) >= 1.0
    assert engine.effective_tp1_r(0.8, stage_num=2) >= 1.0
    assert engine.effective_tp1_r(2.0, stage_num=1) == 1.0
    assert engine.effective_tp1_r(3.0, stage_num=1) == 1.5


def test_smart_grid_spacing_uses_completed_4h_atr_in_live_replay():
    engine_source = ENGINE.read_text(encoding="utf-8")
    replay_source = (Path(__file__).parents[1] / "slot_engine_offline_testing.py").read_text(
        encoding="utf-8")
    assert 'spacing_atr_ref = float(getattr(self, "macro_atr_4h", 0.0) or 0.0)' in engine_source
    assert 'spacing_atr_label = "4h"' in engine_source
    assert 'cache_atr_4h = cache.get("h4_atr")' in replay_source
    assert "engine.macro_atr_4h = float(cache_atr_4h[i])" in replay_source


def _plugin_engine(tmp_path, monkeypatch, layout: str = "governor3"):
    monkeypatch.setenv("SLOT_LAYOUT", layout)
    monkeypatch.setenv("CONVICTION_ROUTING", "true")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("STATS_FILE", str(tmp_path / "stats.json"))
    monkeypatch.setenv("V14_TRADE_DATA_PATH", str(tmp_path / "trade_data.csv"))
    monkeypatch.setenv("V14_GOVERNOR_STATE_PATH", str(tmp_path / "governor.json"))
    monkeypatch.setenv("V14_TRACE", "0")
    from live.slot_engine import PluginSlotEngine

    return PluginSlotEngine(str(Path(__file__).parents[1] / "testing_strategies"))


def test_compact_three_slot_book_uses_equal_one_third_budgets(tmp_path, monkeypatch):
    engine = _plugin_engine(tmp_path, monkeypatch, "governor3")
    assert sorted(engine.slots) == [1, 2, 3]
    assert engine._per_slot_budget is True
    assert [slot.max_lev for slot in engine.slots.values()] == [5.0, 5.0, 5.0]
    assert [slot.budget_pct for slot in engine.slots.values()] == pytest.approx(
        [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0])
    assert sum(slot.budget_pct for slot in engine.slots.values()) == pytest.approx(1.0)


def test_compact_book_keeps_distinct_priority_tiers_for_preemption(tmp_path, monkeypatch):
    engine = _plugin_engine(tmp_path, monkeypatch, "governor3")
    ranks = [engine.tier_rank(engine.slots[n]) for n in sorted(engine.slots)]
    # HIGH=1, NORMAL=2, RISKY=5 even though all three share a 5x ceiling.
    assert ranks == [1, 2, 5]
    # A tier-2 strategy can displace NORMAL/RISKY, never the HIGH slot.
    assert engine.tier_rank(engine.slots[2]) >= 2
    assert engine.tier_rank(engine.slots[3]) >= 2
    assert engine.tier_rank(engine.slots[1]) < 2


def test_compact_book_routes_conviction_without_leasing_higher_slot(
        tmp_path, monkeypatch):
    engine = _plugin_engine(tmp_path, monkeypatch, "governor3")
    engine.oversold_probe_only = False
    engine.volume_probe_active = False
    engine.rsi_short_mode = "normal"

    engine.conviction_for_signal = lambda *_a, **_k: "RISKY"
    assert engine.select_conviction_slot("ANY", 100.0, strict=True, relaxed=True).slot_no == 3
    engine.slots[3].occupied = True
    assert engine.select_conviction_slot("ANY", 100.0, strict=True, relaxed=True) is None

    # NORMAL may use NORMAL/RISKY; with both full it must not borrow HIGH.
    engine.slots[3].occupied = False
    engine.slots[2].occupied = True
    engine.slots[3].occupied = True
    engine.conviction_for_signal = lambda *_a, **_k: "NORMAL"
    assert engine.select_conviction_slot("ANY", 100.0, strict=True, relaxed=True) is None

    # HIGH prefers its own slot, and may spill into NORMAL when it is full.
    engine.slots[2].occupied = False
    engine.slots[3].occupied = False
    engine.conviction_for_signal = lambda *_a, **_k: "HIGH"
    assert engine.select_conviction_slot("ANY", 100.0, strict=True, relaxed=True).slot_no == 1
    engine.slots[1].occupied = True
    assert engine.select_conviction_slot("ANY", 100.0, strict=True, relaxed=True).slot_no == 2


def test_governor_five_slot_book_uses_equal_fifth_budgets(tmp_path, monkeypatch):
    engine = _plugin_engine(tmp_path, monkeypatch, "governor5")
    assert sorted(engine.slots) == [1, 2, 3, 4, 5]
    assert engine._per_slot_budget is True
    assert [slot.budget_pct for slot in engine.slots.values()] == pytest.approx(
        [0.20, 0.20, 0.20, 0.20, 0.20])
    assert [engine.tier_rank(slot) for slot in engine.slots.values()] == [1, 2, 3, 4, 5]


def test_live_replay_counts_only_the_strategy_that_actually_filled():
    replay_source = (Path(__file__).parents[1] / "slot_engine_offline_testing.py").read_text(
        encoding="utf-8")
    assert "fills_before = len(exchange.fills)" in replay_source
    assert "if len(exchange.fills) > fills_before:" in replay_source
    assert "if len(exchange.fills) > start_fills:" not in replay_source


def test_governor_config_roundtrips_execution_parameters(tmp_path):
    import json
    from live import governor

    config_file = tmp_path / "governor_config.json"
    applied = governor.apply_config({
        "entry_min_sl_pct": 7.5,
        "entry_spacing_atr": 3.25,
        "entry_same_direction_gap_pct": 1.75,
        "entry_opposite_direction_gap_pct": 2.25,
        "ladder_entry_count": 24,
        "ladder_lower_band_pct": 1.25,
        "ladder_upper_band_pct": 3.75,
        "tolerance": 1.5,
    })
    config_file.write_text(json.dumps(applied), encoding="utf-8")
    loaded = governor.load_config(config_file)
    assert loaded["entry_min_sl_pct"] == 7.5
    assert loaded["entry_spacing_atr"] == 3.25
    assert loaded["entry_same_direction_gap_pct"] == 1.75
    assert loaded["entry_opposite_direction_gap_pct"] == 2.25
    assert loaded["ladder_entry_count"] == 24
    assert loaded["ladder_lower_band_pct"] == 1.25
    assert loaded["ladder_upper_band_pct"] == 3.75


def test_engine_reload_applies_ladder_parameters(tmp_path, monkeypatch):
    import json
    from live import governor
    from live import slot_engine as plugin_engine

    tracked = (
        "ENTRY_MIN_SL_PCT", "ENTRY_MIN_SPACING_ATR",
        "ENTRY_SAME_DIRECTION_GAP_PCT",
        "ENTRY_OPPOSITE_DIRECTION_GAP_PCT",
        "LADDER_ENTRY_COUNT", "LADDER_ENTRY_LOWER_BAND_PCT",
        "LADDER_ENTRY_UPPER_BAND_PCT",
    )
    for name in tracked:
        monkeypatch.setattr(
            plugin_engine.ENGINE, name, getattr(plugin_engine.ENGINE, name))

    config_file = tmp_path / "governor_config.json"
    applied = governor.apply_config({
        "entry_min_sl_pct": 5.0,
        "entry_spacing_atr": 2.0,
        "entry_same_direction_gap_pct": 1.25,
        "entry_opposite_direction_gap_pct": 2.5,
        "ladder_entry_count": 18,
        "ladder_lower_band_pct": 1.5,
        "ladder_upper_band_pct": 4.5,
    })
    config_file.write_text(json.dumps(applied), encoding="utf-8")
    engine = object.__new__(plugin_engine.PluginSlotEngine)
    engine.governor_config_file = str(config_file)

    engine._reload_governor_config(force=True)

    assert plugin_engine.ENGINE.LADDER_ENTRY_COUNT == 18
    assert plugin_engine.ENGINE.ENTRY_SAME_DIRECTION_GAP_PCT == 1.25
    assert plugin_engine.ENGINE.ENTRY_OPPOSITE_DIRECTION_GAP_PCT == 2.5
    assert plugin_engine.ENGINE.LADDER_ENTRY_LOWER_BAND_PCT == 1.5
    assert plugin_engine.ENGINE.LADDER_ENTRY_UPPER_BAND_PCT == 4.5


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


def test_progress_aware_time_stop_holds_only_winners(monkeypatch):
    from for_improvement import slot_engine as base

    monkeypatch.setattr(base, "TIME_STOP_MIN_PROGRESS_R", -1.0)
    assert base.time_stop_due(360.0, 360.0, 5.0)
    assert not base.time_stop_due(359.0, 360.0, 5.0)

    monkeypatch.setattr(base, "TIME_STOP_MIN_PROGRESS_R", 0.25)
    monkeypatch.setattr(base, "TIME_STOP_HARD_MULT", 2.0)
    assert base.time_stop_due(360.0, 360.0, -0.10)
    assert base.time_stop_due(360.0, 360.0, 0.10)
    assert not base.time_stop_due(360.0, 360.0, 0.30)
    assert not base.time_stop_due(719.0, 360.0, 0.80)
    assert base.time_stop_due(720.0, 360.0, 0.80)


def test_consensus_time_stop_honours_multiplier(monkeypatch):
    from for_improvement import slot_engine as base

    monkeypatch.setattr(base, "TIME_STOP_MULT", 3.0)
    monkeypatch.setattr(base, "BROKER_CONSENSUS_TIME_STOP_MIN", 360.0)
    engine = object.__new__(base.V14MultiSlotPortfolioEngine)
    slot = base.PhysicalSlot(slot_no=9, tier=4, max_lev=1.0, budget_pct=0.1)
    engine._configure_consensus_slot(slot)
    assert slot.time_stop_min == pytest.approx(1080.0)


def test_trend_time_stop_extends_only_trending_regime(monkeypatch):
    from for_improvement import slot_engine as base

    monkeypatch.setattr(base, "TREND_TIME_STOP_MULT", 2.0)
    assert base.effective_time_stop_min(360.0, 1) == pytest.approx(720.0)
    assert base.effective_time_stop_min(360.0, 2) == pytest.approx(360.0)
    assert base.effective_time_stop_min(360.0, 0) == pytest.approx(360.0)
