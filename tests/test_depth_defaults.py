"""The live book-depth defaults must stay calibrated to SOL's real ladder.

Gate's interval=1 ladder groups thousands of orders per integer level. A
threshold that treats those levels as empty silently pins every entry to the
minimum order size, so pin the defaults in the source contract.
"""

from pathlib import Path

ENGINE = Path(__file__).parents[1] / "for_improvement" / "slot_engine.py"


def test_vacuum_threshold_is_not_a_million_contracts():
    source = ENGINE.read_text(encoding="utf-8")
    assert ('DEPTH_VACUUM_MIN_SIZE = float(os.getenv('
            '"DEPTH_VACUUM_MIN_SIZE", "10000"))') in source


def test_tp_room_wall_floor_is_material():
    source = ENGINE.read_text(encoding="utf-8")
    assert ('DEPTH_TP_WALL_MIN_USD = float(os.getenv('
            '"DEPTH_TP_WALL_MIN_USD", "2000000"))') in source
