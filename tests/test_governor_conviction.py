"""Governor conviction ladder: L5 stays the default ceiling; L6-L10 are an
explicit, evidence-gated opt-in that the engine only reaches when the env
raises GOVERNOR_MAX_LEVEL above 5."""
import live.governor as gov


def test_default_ceiling_is_five():
    assert gov.GOVERNOR_MAX_LEVEL == 5


def test_ladder_caps_at_default_five(monkeypatch):
    monkeypatch.setattr(gov, "GOVERNOR_MAX_LEVEL", 5)
    # A perfect cell cannot exceed the default 5x ceiling.
    assert gov.governor_leverage_for_wr(10, 90.0, 1000) == 5.0


def test_ladder_unlocks_with_raised_ceiling(monkeypatch):
    monkeypatch.setattr(gov, "GOVERNOR_MAX_LEVEL", 8)
    # 8x requires L8 evidence: >=30 trades and >=54% WR.
    assert gov.governor_leverage_for_wr(8, 55.0, 40) == 8.0
    # Below the L8 win-rate floor falls back to the best tier it does clear.
    assert gov.governor_leverage_for_wr(8, 46.0, 40) == 5.0
    # Too few samples to clear L6 cannot exceed L5.
    assert gov.governor_leverage_for_wr(8, 60.0, 5) == 5.0


def test_conviction_still_requires_full_filters(monkeypatch):
    """Above L5 leverage needs the full L5 indicator confirmation + evidence."""
    monkeypatch.setattr(gov, "GOVERNOR_MAX_LEVEL", 8)
    engine = gov.Governor()
    # Seed a strong SHORT|BREAKOUT cell: 60 trades, ~60% WR.
    key = engine.cell_key("SHORT", "5m", "BREAKOUT")
    bucket = engine.buckets.setdefault(key, gov.Bucket())
    bucket.trades = 60
    bucket.wins = 36
    bucket.reward_r = 12.0
    # Indicators missing -> filter ladder stops at L1 and leverage cannot
    # exceed 5 even though evidence qualifies for L8.
    verdict = engine.evaluate("SHORT", "5m", "BREAKOUT", max_leverage=8.0)
    assert verdict.leverage <= 5.0
