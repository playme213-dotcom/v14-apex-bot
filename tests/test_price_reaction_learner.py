"""Price-reaction watchlists must cover the current price range."""

from live.price_reaction_learner import (
    PriceReactionLearner,
    ReactionConfig,
    ZoneStats,
)


def _zone(center: float, reversal_rate: float) -> ZoneStats:
    touches = 20
    bounces = int(round(touches * reversal_rate))
    return ZoneStats(
        zone_lo=center - 0.05,
        zone_hi=center + 0.05,
        zone_center=center,
        touches=touches,
        bounces=bounces,
        continues=touches - bounces,
    )


def _learner() -> PriceReactionLearner:
    learner = PriceReactionLearner(
        ReactionConfig(min_touches=5, near_zones=2)
    )
    zones = {
        50.0: 0.60,
        51.0: 0.61,
        54.0: 0.62,
        100.0: 0.95,
        110.0: 0.94,
        120.0: 0.93,
    }
    learner.zones = {
        str(center): _zone(center, rate)
        for center, rate in zones.items()
    }
    return learner


def test_watchlist_keeps_top_ranked_and_adds_nearest_zones():
    learner = _learner()
    watchlist = learner.watchlist(
        top_n=3,
        current_price=50.5,
        near_n=2,
    )
    centers = {zone["zone_center"] for zone in watchlist}

    assert centers == {50.0, 51.0, 100.0, 110.0, 120.0}
    assert len(watchlist) == 5


def test_watchlist_deduplicates_zones_already_in_top_ranked():
    learner = _learner()
    watchlist = learner.watchlist(
        top_n=3,
        current_price=100.0,
        near_n=2,
    )
    centers = [zone["zone_center"] for zone in watchlist]

    assert len(centers) == len(set(centers))
    assert set(centers) == {100.0, 110.0, 120.0}
