"""Focused tests for Phase 1 daily profit guard (DAILY_PNL_STOP_PCT)."""

from live.slot_engine import ENGINE, PluginSlotEngine


def _make_engine():
    engine = object.__new__(PluginSlotEngine)
    engine.account_equity = 1000.0
    engine.free_margin = 0.0
    engine.daily_pnl_stop_pct = 1.0
    engine.daily_pnl_rest = False
    engine.daily_pnl_rest_date = ""
    return engine


def test_small_win_triggers_daily_pnl_rest():
    """A win <= DAILY_PNL_STOP_PCT of equity flags daily_rest."""
    engine = _make_engine()
    engine._check_daily_pnl_rest(5.0, "MAIN")  # 0.5% of 1000 <= 1.0
    assert engine.daily_pnl_rest is True


def test_exactly_one_percent_triggers_rest():
    """A win exactly at the threshold triggers rest (<= is inclusive)."""
    engine = _make_engine()
    engine._check_daily_pnl_rest(10.0, "MAIN")  # exactly 1.0%
    assert engine.daily_pnl_rest is True


def test_larger_win_does_not_trigger_rest():
    """A win above the threshold leaves rest unset."""
    engine = _make_engine()
    engine._check_daily_pnl_rest(15.0, "MAIN")  # 1.5% > 1.0
    assert engine.daily_pnl_rest is False


def test_loss_does_not_trigger_rest():
    """Losses never trigger daily rest."""
    engine = _make_engine()
    engine._check_daily_pnl_rest(-5.0, "MAIN")
    assert engine.daily_pnl_rest is False


def test_zero_equity_does_not_trigger_rest():
    engine = _make_engine()
    engine.account_equity = 0.0
    engine.free_margin = 0.0
    engine._check_daily_pnl_rest(5.0, "MAIN")
    assert engine.daily_pnl_rest is False


def test_daily_pnl_rest_resets_at_utc_day_change(monkeypatch):
    """Rest clears at UTC day change so trading resumes next day."""
    engine = _make_engine()
    engine.daily_pnl_rest = True
    engine.daily_pnl_rest_date = "2026-01-01"

    class FakeTime:
        @staticmethod
        def strftime(fmt, t):
            return "2026-01-02"

        @staticmethod
        def gmtime():
            return None

    monkeypatch.setattr(ENGINE, "time", FakeTime)
    engine._daily_pnl_rest_reset_if_new_day()
    assert engine.daily_pnl_rest is False
    assert engine.daily_pnl_rest_date == "2026-01-02"


def test_param_default_is_one_percent():
    engine = _make_engine()
    assert engine.daily_pnl_stop_pct == 1.0
