"""Conviction owns slot routing; probes may only lease a physical 1x slot."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOG_DIR", str(ROOT / "sim" / "logs"))

from live import slot_engine as SE  # noqa: E402

E = SE.ENGINE


def _engine():
    engine = object.__new__(E.V14MultiSlotPortfolioEngine)
    engine.slots = {
        1: E.PhysicalSlot(1, 1, 5.0, 0.20, conviction="HIGH"),
        2: E.PhysicalSlot(2, 2, 4.0, 0.15, conviction="NORMAL"),
        3: E.PhysicalSlot(3, 3, 3.0, 0.10, conviction="NORMAL"),
        4: E.PhysicalSlot(4, 4, 2.0, 0.035, conviction="BALANCED"),
        5: E.PhysicalSlot(5, 5, 1.0, 0.015, conviction="RISKY"),
    }
    engine.oversold_probe_only = False
    engine.volume_probe_active = False
    engine.rsi_short_mode = "normal"
    return engine


def _select(engine, conviction: str):
    engine.conviction_for_signal = lambda *_a, **_k: conviction
    return engine.select_conviction_slot("ANY", 100.0, strict=True, relaxed=True)


def test_high_conviction_can_reach_5x_regardless_of_catalog_tier(monkeypatch) -> None:
    monkeypatch.setattr(E, "CONVICTION_ROUTING", True)
    engine = _engine()
    slot = _select(engine, "HIGH")
    assert slot is not None and slot.max_lev == 5.0


def test_normal_conviction_routes_to_4x_not_5x(monkeypatch) -> None:
    monkeypatch.setattr(E, "CONVICTION_ROUTING", True)
    engine = _engine()
    slot = _select(engine, "NORMAL")
    assert slot is not None and slot.max_lev == 4.0


def test_balanced_conviction_routes_to_2x(monkeypatch) -> None:
    monkeypatch.setattr(E, "CONVICTION_ROUTING", True)
    engine = _engine()
    slot = _select(engine, "BALANCED")
    assert slot is not None and slot.max_lev == 2.0


def test_probe_uses_only_a_physical_1x_slot(monkeypatch) -> None:
    monkeypatch.setattr(E, "CONVICTION_ROUTING", True)
    engine = _engine()
    engine.oversold_probe_only = True
    engine.rsi_short_mode = "probe_down"
    # Even a HIGH-conviction label cannot upgrade a 1x probe.
    slot = _select(engine, "HIGH")
    assert slot is not None and slot.max_lev == 1.0


def test_probe_does_not_borrow_a_4x_slot_when_1x_is_full(monkeypatch) -> None:
    monkeypatch.setattr(E, "CONVICTION_ROUTING", True)
    engine = _engine()
    engine.oversold_probe_only = True
    engine.slots[5].occupied = True
    assert _select(engine, "HIGH") is None


def test_high_falls_back_to_lower_slot_when_5x_is_full(monkeypatch) -> None:
    monkeypatch.setattr(E, "CONVICTION_ROUTING", True)
    engine = _engine()
    engine.slots[1].occupied = True
    slot = _select(engine, "HIGH")
    assert slot is not None and slot.max_lev == 4.0
