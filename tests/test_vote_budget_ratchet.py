"""Vote leverage ratchet + strategy-range gate + idle reaction proximity."""

import asyncio
from types import SimpleNamespace

import pandas as pd
import pytest

import live.slot_engine as live_engine
import live.strategies.sl_cluster_opportunity as sl_cluster_mod
from live.strategies import price_reaction
from live.strategies.sl_cluster_opportunity import (
    Cluster,
    _idle_cluster_proximity,
)

main_engine = live_engine.ENGINE
PhysicalSlot = main_engine.PhysicalSlot


class _MainVoteEngine:
    """Borrow only the MAIN vote-resize methods under test."""

    _main_vote_resize_target_qty = (
        main_engine.V14MultiSlotPortfolioEngine._main_vote_resize_target_qty)
    _vote_resize_strategy_in_range = (
        main_engine.V14MultiSlotPortfolioEngine._vote_resize_strategy_in_range)
    _resize_main_ladder_for_vote = (
        main_engine.V14MultiSlotPortfolioEngine._resize_main_ladder_for_vote)
    _ladder_market_constraints = (
        main_engine.V14MultiSlotPortfolioEngine._ladder_market_constraints)
    _ladder_rung_prices = (
        main_engine.V14MultiSlotPortfolioEngine._ladder_rung_prices)
    _resize_main_slots_for_vote = (
        main_engine.V14MultiSlotPortfolioEngine._resize_main_slots_for_vote)
    vote_boosted_leverage = (
        main_engine.V14MultiSlotPortfolioEngine.vote_boosted_leverage)

    def __init__(self, vote_share: float, proximity: float) -> None:
        self.dry_run = True
        self.copier_shadow_test_mode = False
        self.daily_pnl_rest = False
        self.safety_halt = False
        self._last_vote_resize_sweep = 0.0
        self.account_equity = 1000.0
        self.free_margin = 1000.0
        self.base_leverage = 5.0
        self.max_slot_notional_pct = 0.0
        self.max_portfolio_notional_pct = 0.0
        self.ladder_rungs = {}
        self._vote_share = vote_share
        self.strategy_pool = {
            "STRAT": SimpleNamespace(proximity_pct=proximity)}
        slot = PhysicalSlot(slot_no=1, tier=1, max_lev=5.0, budget_pct=0.1)
        slot.occupied = True
        slot.active_strat_key = "STRAT"
        slot.direction = "short"
        slot.entry_price = 100.0
        slot.sl_price = 120.0
        slot.size = 1.0
        slot.entry_lev = 1.0
        slot.entry_cap = 5.0
        slot.allocated_margin = 100.0
        slot.governor_base_leverage = 1.0
        slot.vote_leverage_at_entry = 1.0
        slot.vote_leverage_peak = 1.0
        self.slots = {1: slot}
        self.saved = 0

    def is_long_slot(self, slot) -> bool:
        return False

    def directional_regime(self) -> dict:
        share = min(1.0, max(0.5, float(self._vote_share)))
        side = str(self.slots[1].direction or "short").lower()
        long_weight = share if side == "long" else 1.0 - share
        short_weight = 1.0 - long_weight
        return {
            "state": side,
            "raw_state": side,
            "long_weight": long_weight,
            "short_weight": short_weight,
        }

    def record_notional_peak(self, price: float) -> None:
        return None

    def save_statistics(self) -> None:
        self.saved += 1

    async def arm_slot_exchange_stop(self, slot) -> None:
        return None

    async def rearm_exchange_master_stop_loss(self) -> None:
        return None

    async def cancel_slot_exchange_stop(self, slot) -> None:
        return None


def test_main_vote_resize_increase_only_ratchet():
    engine = _MainVoteEngine(vote_share=1.0, proximity=80.0)

    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    slot = engine.slots[1]
    assert slot.size == pytest.approx(5.0)
    assert slot.allocated_margin == pytest.approx(100.0)
    assert slot.entry_lev == pytest.approx(5.0)
    assert slot.vote_leverage_peak == pytest.approx(5.0)

    # A weaker vote afterwards never shrinks the structural position.
    engine._last_vote_resize_sweep = 0.0
    slot.last_vote_resize_at = 0.0
    engine._vote_share = 0.55
    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    assert slot.size == pytest.approx(5.0)
    assert slot.allocated_margin == pytest.approx(100.0)
    assert slot.entry_lev == pytest.approx(5.0)
    assert slot.vote_leverage_peak == pytest.approx(5.0)


def test_main_vote_resize_blocked_when_strategy_over_range():
    engine = _MainVoteEngine(vote_share=1.0, proximity=120.0)

    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    slot = engine.slots[1]
    assert slot.size == pytest.approx(1.0)
    assert slot.vote_leverage_peak == pytest.approx(1.0)


def test_legacy_main_slot_can_ratchet_up():
    engine = _MainVoteEngine(vote_share=0.5, proximity=80.0)
    slot = engine.slots[1]
    slot.size = 2.0
    slot.budget_pct = 0.2
    slot.allocated_margin = 0.0
    slot.entry_lev = 0.0
    slot.governor_base_leverage = 0.0
    slot.vote_leverage_at_entry = 0.0
    slot.vote_leverage_peak = 0.0
    slot.entry_cap = 0.0
    slot.max_lev = 5.0

    # First sweep derives the structural margin and 1x baseline.
    asyncio.run(engine._resize_main_slots_for_vote(100.0))
    assert slot.size == pytest.approx(2.0)
    assert slot.allocated_margin == pytest.approx(200.0)
    assert slot.governor_base_leverage == pytest.approx(1.0)
    assert slot.vote_leverage_peak == pytest.approx(1.0)

    # A later full vote raises leverage while keeping the same margin.
    engine._last_vote_resize_sweep = 0.0
    slot.last_vote_resize_at = 0.0
    engine._vote_share = 1.0
    asyncio.run(engine._resize_main_slots_for_vote(100.0))
    assert slot.size == pytest.approx(10.0)
    assert slot.allocated_margin == pytest.approx(200.0)
    assert slot.entry_lev == pytest.approx(5.0)
    assert slot.vote_leverage_peak == pytest.approx(5.0)


def _prepare_ladder_slot(engine, *, filled=True):
    slot = engine.slots[1]
    slot.size = 1.0 if filled else 0.0
    slot.entry_price = 100.0 if filled else 0.0
    slot.entry_lev = 1.0 if filled else 0.0
    slot.entry_cap = 5.0
    slot.allocated_margin = 100.0
    slot.governor_base_leverage = 1.0
    slot.vote_leverage_at_entry = 1.0 if filled else 0.0
    slot.vote_leverage_peak = 1.0 if filled else 0.0
    slot.ladder_total_chunks = 1
    slot.ladder_chunk_index = 1
    slot.ladder_lower_band = 95.0
    slot.ladder_upper_band = 104.0
    slot.ladder_anchor_price = 100.0
    return slot


def test_vote_growth_adds_pending_chunks_to_filled_ladder():
    engine = _MainVoteEngine(vote_share=1.0, proximity=80.0)
    slot = _prepare_ladder_slot(engine, filled=True)

    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    rungs = engine.ladder_rungs[1]
    pending = [rung for rung in rungs if not rung["filled"]]
    assert slot.size == pytest.approx(1.0)
    assert slot.ladder_total_chunks == len(rungs) > 1
    assert len(pending) == len(rungs) - 1
    assert sum(rung["size"] for rung in rungs) == pytest.approx(5.0)
    assert sum(rung["size"] for rung in pending) == pytest.approx(4.0)
    assert len({rung["price"] for rung in rungs}) == len(rungs)
    assert all(rung["price"] > 100.0 for rung in pending)
    assert slot.allocated_margin == pytest.approx(100.0)
    assert slot.vote_leverage_peak == pytest.approx(5.0)


def test_vote_growth_expands_unfilled_ladder_chunks():
    engine = _MainVoteEngine(vote_share=1.0, proximity=80.0)
    slot = _prepare_ladder_slot(engine, filled=False)
    engine.ladder_rungs[1] = [{
        "idx": 0,
        "price": 101.0,
        "size": 1.0,
        "filled": False,
        "filled_size": 0.0,
        "filled_price": 0.0,
        "order_id": None,
    }]

    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    rungs = engine.ladder_rungs[1]
    assert slot.size == 0.0
    assert slot.ladder_total_chunks == len(rungs) > 1
    assert all(not rung["filled"] for rung in rungs)
    assert sum(rung["size"] for rung in rungs) == pytest.approx(5.0)
    assert len({rung["price"] for rung in rungs}) == len(rungs)
    assert slot.vote_leverage_peak == pytest.approx(5.0)


def test_vote_growth_adds_long_chunks_below_price():
    engine = _MainVoteEngine(vote_share=1.0, proximity=80.0)
    slot = _prepare_ladder_slot(engine, filled=True)
    slot.direction = "long"
    slot.sl_price = 80.0
    slot.ladder_lower_band = 96.0
    slot.ladder_upper_band = 105.0

    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    rungs = engine.ladder_rungs[1]
    pending = [rung for rung in rungs if not rung["filled"]]
    assert slot.ladder_total_chunks == len(rungs) > 1
    assert len(pending) == len(rungs) - 1
    assert len({rung["price"] for rung in rungs}) == len(rungs)
    assert all(rung["price"] < 100.0 for rung in pending)
    assert sum(rung["size"] for rung in rungs) == pytest.approx(5.0)


def test_ladder_max_chunks_tracks_fractional_vote_leverage():
    engine = _MainVoteEngine(vote_share=0.53, proximity=80.0)
    slot = _prepare_ladder_slot(engine, filled=False)
    engine.ladder_rungs[1] = []

    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    rungs = engine.ladder_rungs[1]
    assert slot.ladder_max_chunks == 12
    assert slot.ladder_total_chunks == 12
    assert len(rungs) == 12
    assert sum(rung["size"] for rung in rungs) == pytest.approx(1.2)

    engine._last_vote_resize_sweep = 0.0
    slot.last_vote_resize_at = 0.0
    engine._vote_share = 0.545
    asyncio.run(engine._resize_main_slots_for_vote(100.0))

    rungs = engine.ladder_rungs[1]
    assert slot.vote_leverage_peak == pytest.approx(1.36)
    assert slot.ladder_max_chunks == 13
    assert slot.ladder_total_chunks == 13
    assert len(rungs) == 13
    assert sum(rung["size"] for rung in rungs) == pytest.approx(1.3)


def test_vote_resize_strategy_range_threshold():
    engine = _MainVoteEngine(vote_share=0.5, proximity=100.0)
    assert engine._vote_resize_strategy_in_range("STRAT") is True
    engine.strategy_pool["STRAT"].proximity_pct = 100.1
    assert engine._vote_resize_strategy_in_range("STRAT") is False
    engine.strategy_pool["STRAT"].proximity_pct = -100.0
    assert engine._vote_resize_strategy_in_range("STRAT") is True


def test_price_reaction_reports_idle_proximity():
    ctx = {
        "price": 100.0,
        "price_reaction": {
            "enabled": True,
            "zone_center": 101.0,
            "zone_lo": 100.5,
            "zone_hi": 101.5,
            "in_zone": False,
            "confirmation_score": 0.4,
            "touches": 1,
            "bias": "RESISTANCE",
            "approach_dir": "FLAT",
            "reversal_rate": 0.6,
            "avg_volume_ratio": 1.0,
        },
    }

    signal = price_reaction.evaluate(None, None, None, ctx)

    assert signal.trigger is False
    assert 0.0 < signal.proximity_pct <= 99.0


def test_price_reaction_idle_proximity_decays_with_distance():
    pr = {
        "enabled": True,
        "zone_center": 100.0,
        "zone_lo": 99.5,
        "zone_hi": 100.5,
    }

    at_zone = price_reaction.idle_proximity(pr, 100.0)
    near = price_reaction.idle_proximity(pr, 101.0)
    far = price_reaction.idle_proximity(pr, 110.0)

    assert at_zone == pytest.approx(99.0)
    assert far < near < at_zone
    assert far == pytest.approx(0.0)


def test_price_reaction_no_zone_reports_no_proximity():
    pr = {
        "enabled": True,
        "source": "NONE",
        "zone_center": 100.0,
        "zone_lo": 100.0,
        "zone_hi": 100.0,
    }
    assert price_reaction.idle_proximity(pr, 100.0) == -100.0


def test_price_reaction_vectorize_trigger_uses_trigger_proximity(monkeypatch):
    zone = {
        "bias": "RESISTANCE", "touches": 10, "score": 0.5,
        "zone_lo": 99.0, "zone_hi": 101.0, "reversal_rate": 0.5,
    }
    monkeypatch.setattr(price_reaction, "_summary_zones", lambda: [zone])
    frame = pd.DataFrame({"close": [102.0, 100.0, 100.0, 102.0]})

    out = price_reaction.vectorize(frame)

    assert bool(out["trigger"][1]) is True
    assert out["proximity"][1] == pytest.approx(75.0)


def test_sl_cluster_reports_idle_proximity():
    cluster = Cluster(
        center=100.0, lo=99.5, hi=100.5, direction="short",
        touches=3, pierces=1, strength=0.7, last_bar=0)

    near, chosen = _idle_cluster_proximity([cluster], 100.0)
    far, _ = _idle_cluster_proximity([cluster], 110.0)
    missing, none_chosen = _idle_cluster_proximity([], 100.0)

    assert chosen is cluster
    assert near > 80.0
    assert 0.0 <= far < near
    assert missing == -100.0
    assert none_chosen is None


def test_sl_cluster_respects_requested_side(monkeypatch):
    long_cluster = Cluster(
        center=100.0, lo=99.5, hi=100.5, direction="long",
        touches=3, pierces=1, strength=0.9, last_bar=0)
    short_cluster = Cluster(
        center=100.0, lo=99.5, hi=100.5, direction="short",
        touches=3, pierces=1, strength=0.6, last_bar=0)
    monkeypatch.setattr(
        sl_cluster_mod, "_build_clusters",
        lambda _frame: [long_cluster, short_cluster])
    frame = pd.DataFrame({"close": [100.0] * 40})
    strategy = sl_cluster_mod.SLClusterOpportunity()

    short_sig = strategy.evaluate(
        None, None, frame, {"price": 100.0, "side": "short"})
    long_sig = strategy.evaluate(
        None, None, frame, {"price": 100.0, "side": "long"})

    assert short_sig.trigger is True
    assert short_sig.side == "short"
    assert long_sig.trigger is True
    assert long_sig.side == "long"
