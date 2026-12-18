"""Paper/dry-run trades must train as paper evidence, never as live."""

from pathlib import Path

from live.learning import journal_path_for
from live.slot_engine import PluginSlotEngine


def test_learning_mode_labels_dry_run_as_paper():
    assert PluginSlotEngine._learning_mode(True) == "paper"
    assert PluginSlotEngine._learning_mode(False) == "live"
    assert PluginSlotEngine._learning_mode(True, shadow=True) == "shadow"
    assert PluginSlotEngine._learning_mode(False, shadow=True) == "shadow"


def test_paper_and_live_journals_do_not_collide(tmp_path):
    stats = tmp_path / "stats.json"
    live = journal_path_for(stats, "live")
    paper = journal_path_for(stats, "paper")
    shadow = journal_path_for(stats, "shadow")
    assert live.name == "trade_journal_stats.csv"
    assert paper.name == "trade_journal_stats_paper.csv"
    assert shadow.name == "trade_journal_stats_shadow.csv"
    assert len({live, paper, shadow}) == 3

    assert journal_path_for(None, "paper").name == "trade_journal_paper.csv"
    assert journal_path_for(None, "live").name == "trade_journal.csv"


def test_shadow_book_default_cap_is_500(monkeypatch):
    monkeypatch.delenv("SHADOW_MAX_POSITIONS", raising=False)
    engine = object.__new__(PluginSlotEngine)
    engine._init_shadow_book()
    assert engine._shadow_max == 500
