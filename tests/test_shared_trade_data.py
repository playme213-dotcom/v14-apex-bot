"""Shared learning feed: every market writes one canonical trade_data.csv."""

from pathlib import Path

import live.slot_engine as slot_engine


class _JournalEngine:
    _root_trade_data_path = slot_engine.PluginSlotEngine._root_trade_data_path
    _journal_obj = slot_engine.PluginSlotEngine._journal_obj

    def __init__(self, market, stats_file=None):
        self.market = market
        self.stats_file = stats_file
        self._journal_mode = "paper"
        self._journal_path = None
        self._journal_mode_cached = None
        self._journal = None


def test_non_default_market_uses_canonical_trade_data(monkeypatch):
    monkeypatch.delenv("V14_TRADE_DATA_PATH", raising=False)
    expected = Path(slot_engine.PKG_DIR) / "trade_data.csv"
    for market in ("SOL/USDT:USDT", "CARTER/USDT:USDT", "ETH/USDT:USDT"):
        assert _JournalEngine(market)._root_trade_data_path() == expected


def test_trade_data_path_env_override(monkeypatch):
    monkeypatch.setenv("V14_TRADE_DATA_PATH", "/tmp/custom_feed.csv")
    assert _JournalEngine("CARTER/USDT:USDT")._root_trade_data_path() == \
        Path("/tmp/custom_feed.csv")


def test_journal_is_built_beside_stats_file():
    engine = _JournalEngine("CARTER/USDT:USDT", "/tmp/run_stats.json")
    journal = engine._journal_obj("paper")
    assert str(journal.path).endswith("trade_journal_run_stats_paper.csv")
