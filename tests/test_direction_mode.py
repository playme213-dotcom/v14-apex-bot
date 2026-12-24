"""Direction-mode parameter: Short only / Long only / Both."""

import json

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

    def __init__(self, mode: str) -> None:
        self._governor_config = {"direction_mode": mode}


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


def test_engine_paths_respect_direction_mode():
    import inspect
    from live import slot_engine as se

    source = inspect.getsource(se.PluginSlotEngine._plugin_triggers)
    assert "_side_allowed(side)" in source
    source = inspect.getsource(se.PluginSlotEngine.allocate_and_enter)
    assert "_side_allowed(direction)" in source
    assert "long_permission_allowed" in source
