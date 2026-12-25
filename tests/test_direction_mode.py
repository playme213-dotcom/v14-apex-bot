"""Direction-mode parameter: Short only / Long only / Both."""

import json
import asyncio
from types import SimpleNamespace

from live import governor
from live.slot_engine import PluginSlotEngine


def test_default_and_apply_direction_mode():
    assert governor.default_config()["direction_mode"] == "short"
    assert governor.apply_config({"direction_mode": "long"})["direction_mode"] == "long"
    assert governor.apply_config({"direction_mode": "BOTH"})["direction_mode"] == "both"
    # Invalid values fall back to the safe short-only default.
    assert governor.apply_config({"direction_mode": "nonsense"})["direction_mode"] == "short"
    assert governor.normalize_direction_mode("long only") == "long"
    assert governor.normalize_direction_mode("short only") == "short"
    assert governor.normalize_direction_mode("both sides") == "both"


def test_direction_mode_roundtrips_config_file(tmp_path):
    config_file = tmp_path / "governor_config.json"
    applied = governor.apply_config({"direction_mode": "long"})
    config_file.write_text(json.dumps(applied), encoding="utf-8")
    loaded = governor.load_config(config_file)
    assert loaded["direction_mode"] == "long"


class _Engine:
    """Minimal borrow of the real engine's direction helpers."""

    _direction_mode = PluginSlotEngine._direction_mode
    _side_allowed = PluginSlotEngine._side_allowed
    _resolve_side = PluginSlotEngine._resolve_side

    def __init__(self, mode: str) -> None:
        self._governor_config = {"direction_mode": mode}
        self._strat_entry_meta = {}


def _engine_with_mode(mode: str):
    return _Engine(mode)


def test_side_allowed_matrix():
    short = _engine_with_mode("short")
    long = _engine_with_mode("long")
    both = _engine_with_mode("both")
    # Default short-only: only shorts allowed.
    assert short._side_allowed("short") is True
    assert short._side_allowed("long") is False
    # Long-only: only longs allowed.
    assert long._side_allowed("short") is False
    assert long._side_allowed("long") is True
    # Both: either side allowed.
    assert both._side_allowed("short") is True
    assert both._side_allowed("long") is True
    # Unknown side never allowed.
    assert both._side_allowed("sideways") is False
    assert both._resolve_side("UNKNOWN", "sideways") == "sideways"
    assert both._side_allowed(both._resolve_side("UNKNOWN", "sideways")) is False


def test_phase_caps_expose_long_and_both_modes():
    class PhaseEngine:
        _direction_mode = PluginSlotEngine._direction_mode

        def __init__(self, mode: str, phase: str) -> None:
            self._governor_config = {"direction_mode": mode}
            self.phase = phase

        def _raw_phase_caps(self):
            return {"phase": self.phase, "bias": "BULLISH" if self.phase == "BULL" else "BEARISH",
                    "short_max": 0.0, "long_max": 0.0}

        def _phase_sequence(self, *args, **kwargs):
            return {"light": "RED", "entry_allowed": False, "scale_allowed": False}

        def _main_traffic_kdj(self):
            return {"continuation": False, "exhaustion": False}

        def _main_traffic_atr_spike(self):
            return False

        def directional_regime(self):
            return {"state": "long" if self.phase == "BULL" else "short"}

    bull = PhaseEngine("both", "BULL")
    caps = PluginSlotEngine.phase_caps(bull)
    assert caps["short_allowed"] is True
    assert caps["long_allowed"] is True
    assert caps["long_permission_allowed"] is True
    assert caps["long_max"] == 2.0
    assert caps["short_max"] == 0.0

    long_only_bear = PluginSlotEngine.phase_caps(PhaseEngine("long", "BEAR"))
    assert long_only_bear["permission_allowed"] is False
    assert long_only_bear["long_permission_allowed"] is False
    assert long_only_bear["long_max"] == 0.0


def test_scale_in_respects_direction_mode():
    class ScaleEngine:
        def __init__(self):
            self.slots = {1: SimpleNamespace(direction="short", max_lev=5,
                                             active_strat_key="TEST", occupied=True)}

        def phase_caps(self):
            return {"light": "GREEN", "scale_allowed": True}

        def _direction_mode(self):
            return "long"

        def _side_allowed(self, side):
            return side == "long"

    # This must return before calling the base engine's scale-in path.
    asyncio.run(PluginSlotEngine.scale_in_slot(ScaleEngine(), 1, 100.0, 100.0))


def test_engine_paths_respect_direction_mode():
    import inspect
    from live import slot_engine as se

    source = inspect.getsource(se.PluginSlotEngine._plugin_triggers)
    assert "_side_allowed(side)" in source
    source = inspect.getsource(se.PluginSlotEngine.allocate_and_enter)
    assert "_side_allowed(direction)" in source
    assert "long_permission_allowed" in source
