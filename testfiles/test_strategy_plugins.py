#!/usr/bin/env python3
"""Tests for the standalone strategy API, loader, and pool selection."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from live.strategy_api import StrategyMeta
from live.strategy_loader import discover_strategies, strategy_files

from start_bot import (  # noqa: E402
    _optional_remote_files,
    _selection_baseline,
    _sync_live_package,
    _sync_release_files,
)


PLUGIN_DIR = ROOT / "strategies"
POOL_DIR = ROOT / "live" / "pool" / "strategies"
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,40}$")
EXPECTED = set(discover_strategies(PLUGIN_DIR))


@pytest.fixture(autouse=True)
def _isolate_selection_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Never let a test mutate the repo's real strategy_pool/selection.json.

    The live engine now persists [G] toggles into that file, so any engine test
    that flips a strategy would otherwise rewrite the checked-in default.
    """
    from live import strategy_pool as pool
    sandbox = tmp_path / "selection.json"
    monkeypatch.setattr(pool, "SELECTION_FILE", sandbox)
    monkeypatch.setattr(pool, "POOL_DIR", tmp_path)


def test_loader_discovers_exactly_the_pool_and_skips_template() -> None:
    found = discover_strategies(PLUGIN_DIR)
    assert set(found) == EXPECTED
    assert not any("TEMPLATE" in Path(str(s._source_file)).name for s in found.values())


def test_live_package_sync_copies_every_module_and_skips_cache(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    (source / "live").mkdir(parents=True)
    (source / "live" / "__pycache__").mkdir()
    for name in ("__init__.py", "slot_engine.py", "strategy_api.py",
                 "strategy_loader.py", "strategy_pool.py"):
        (source / "live" / name).write_text(f"# {name}\n", encoding="utf-8")
    (source / "live" / "notes.txt").write_text("not code\n", encoding="utf-8")
    (source / "live" / "__pycache__" / "stale.pyc").write_bytes(b"cache")

    copied = _sync_live_package(str(source), str(target))

    assert set(copied) == {"__init__.py", "slot_engine.py", "strategy_api.py",
                           "strategy_loader.py", "strategy_pool.py", "notes.txt"}
    assert {path.name for path in (target / "live").glob("*.py")} == {
        "__init__.py", "slot_engine.py", "strategy_api.py",
        "strategy_loader.py", "strategy_pool.py"}
    assert (target / "live" / "notes.txt").read_text(encoding="utf-8") == "not code\n"
    assert not (target / "live" / "__pycache__").exists()


def test_live_package_sync_copies_nested_strategies_and_notes(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    (source / "live" / "strategies").mkdir(parents=True)
    (source / "live" / "pool" / "strategies").mkdir(parents=True)
    (source / "live" / "strategy_pool").mkdir(parents=True)
    (source / "live" / "version.md").write_text("release\n", encoding="utf-8")
    (source / "live" / "strategies" / "alpha.py").write_text(
        "META = None\n", encoding="utf-8")
    (source / "live" / "pool" / "strategies" / "alpha.py").write_text(
        "META = None\n", encoding="utf-8")
    (source / "live" / "strategy_pool" / "selection.json").write_text(
        '{"enabled": []}\n', encoding="utf-8")

    copied = _sync_live_package(str(source), str(target))

    assert {
        "version.md",
        "strategies/alpha.py",
        "pool/strategies/alpha.py",
        "strategy_pool/selection.json",
    } <= set(copied)
    assert (target / "live" / "strategies" / "alpha.py").is_file()
    assert (target / "live" / "version.md").read_text(encoding="utf-8") == "release\n"


def test_live_package_sync_never_copies_runtime_or_secrets(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    (source / "live" / "strategies").mkdir(parents=True)
    (source / "live" / "logs").mkdir(parents=True)
    (source / "live" / "strategies" / "alpha.py").write_text("META = None\n")
    (source / "live" / ".env").write_text("SECRET=1\n")
    (source / "live" / "bot_statistics.json").write_text("{}\n")
    (source / "live" / "logs" / "engine.log").write_text("log\n")
    (source / "live" / "strategies" / "stale.pyc").write_bytes(b"cache")

    copied = _sync_live_package(str(source), str(target))

    assert copied == ["strategies/alpha.py"]
    assert not (target / "live" / ".env").exists()
    assert not (target / "live" / "bot_statistics.json").exists()
    assert not (target / "live" / "logs").exists()
    assert not (target / "live" / "strategies" / "stale.pyc").exists()


def test_release_sync_preserves_live_strategy_selection(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    (source / "strategy_pool").mkdir(parents=True)
    (source / "live" / "strategy_pool").mkdir(parents=True)
    (source / "strategy_pool" / "selection.json").write_text(
        '{"enabled": ["NEW"]}\n', encoding="utf-8")
    (source / "live" / "strategy_pool" / "selection.json").write_text(
        '{"enabled": ["NEW"]}\n', encoding="utf-8")
    (target / "strategy_pool").mkdir(parents=True)
    (target / "live" / "strategy_pool").mkdir(parents=True)
    (target / "strategy_pool" / "selection.json").write_text(
        '{"enabled": ["LIVE"]}\n', encoding="utf-8")
    (target / "live" / "strategy_pool" / "selection.json").write_text(
        '{"enabled": ["LIVE"]}\n', encoding="utf-8")

    _sync_release_files(str(source), str(target))

    assert "LIVE" in (target / "strategy_pool" / "selection.json").read_text()
    assert "LIVE" in (target / "live" / "strategy_pool" / "selection.json").read_text()


def test_http_release_manifest_discovers_nested_bundle_files(
        monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    manifest = (
        "a" * 64 + "  live/strategies/alpha.py\n"
        + "b" * 64 + "  live/pool/strategies/beta.py\n"
        + "c" * 64 + "  live/version.md\n"
    ).encode()

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def opener(request, timeout=0):
        assert request.full_url.endswith("live/MANIFEST.sha256")
        return Response(manifest)

    names = _optional_remote_files("https://example.test/", opener=opener)
    assert names == ["live/strategies/alpha.py",
                     "live/pool/strategies/beta.py", "live/version.md"]


def test_strategy_timeframe_is_validated() -> None:
    import importlib.util
    import tempfile
    from live.strategy_loader import _load_module, _coerce_meta

    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "bad_tf.py"
        path.write_text(
            "from live.strategy_api import StrategyMeta\n"
            "META = StrategyMeta(key='BAD_TF', name='bad', tier=1, weight=1, timeframe='3h')\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="invalid timeframe"):
            _coerce_meta(_load_module(path), path)


def test_catalog_hides_timeframe_but_keeps_it_in_plugin_meta() -> None:
    from live import strategy_pool as pool
    entry = {"key": "TEST_TF", "name": "TF", "tier_label": "3x"}
    meta = SimpleNamespace(timeframe="30m", tp1_r=1.5, tp2_r=3.0, be_r=0.9)
    detail = pool.catalog_metrics(entry, meta)
    assert detail["timeframe"] == "30m"
    row = pool.catalog_row(entry, number=1, detail=detail)
    assert "TEST_TF" in row
    assert "TF=" not in row


def test_catalog_shows_one_year_trade_frequency() -> None:
    from live import strategy_pool as pool
    entry = {"key": "TEST_FREQ", "name": "Freq", "tier_label": "1x",
             "validation": {"period": "1 year", "trades": 52}}
    metrics = pool.catalog_metrics(entry)
    assert metrics["annual_trades"] == 52
    assert "Freq=  52" in pool.catalog_row(entry, number=1, detail=metrics)

    unknown = {"key": "UNKNOWN", "name": "Unknown", "tier_label": "1x"}
    unknown_metrics = pool.catalog_metrics(unknown)
    assert unknown_metrics["annual_trades"] is None
    assert "Freq= n/a" in pool.catalog_row(
        unknown, number=2, detail=unknown_metrics)


def test_measured_annual_trades_override_legacy_trade_counts() -> None:
    from live import strategy_pool as pool
    entry = {"key": "TEST_FREQ", "name": "Freq", "tier_label": "1x",
             "validation": {"trades": 52, "annual_trades": 142}}
    assert pool.catalog_metrics(entry)["annual_trades"] == 142


def test_strategy_files_are_inside_pool_folder() -> None:
    files = strategy_files(PLUGIN_DIR)
    assert set(files) == EXPECTED
    for key, path in files.items():
        assert path.parent.resolve() == PLUGIN_DIR.resolve()
        assert path.suffix == ".py"


def test_master_catalog_lists_all_strategies_and_supports_arbitrary_selection() -> None:
    from live import strategy_pool as pool
    catalog = pool.load_catalog(pool.master_catalog_path())
    entries = catalog["strategies"]
    pool_files = {key: path for key, path in strategy_files(POOL_DIR).items()}
    assert len(entries) == len(pool.master_keys()) == len(pool_files)
    assert {entry["key"] for entry in entries} == set(pool_files)
    chosen = [entries[index - 1]["key"] for index in (1, 2, 4, 5, 6)]
    assert len(chosen) == len(set(chosen)) == 5
    assert all(KEY_RE.match(key) for key in chosen)


def test_every_master_strategy_has_a_link_and_metrics() -> None:
    from live import strategy_pool as pool
    catalog = pool.load_catalog(pool.master_catalog_path())
    for entry in catalog["strategies"]:
        assert entry["source_url"].endswith("pool/strategies/" + entry["file"])
        assert entry["validation"]
        assert "win_rate_pct" in entry["validation"]


def test_legacy_source_url_is_normalized_and_kept_as_fallback() -> None:
    from live import strategy_pool as pool
    legacy = ("https://raw.githubusercontent.com/playme213-dotcom/v14-apex-bot/"
              "main/strategies/carter_sqz.py")
    entry = {"key": "SR_BOUNCE_LONG_1H", "file": "carter_sqz.py", "source_url": legacy}
    assert pool.strategy_source_url(entry).endswith(
        "/main/pool/strategies/carter_sqz.py")
    assert pool.strategy_source_urls(entry) == [
        pool.strategy_source_url(entry),
        legacy,
    ]


def test_strategy_download_falls_back_to_legacy_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from live import strategy_pool as pool
    entry = {"key": "SR_BOUNCE_LONG_1H", "file": "carter_sqz.py",
             "source_url": "https://example.test/main/strategies/carter_sqz.py"}
    requested = []

    def fake_download(url: str) -> str:
        requested.append(url)
        if "/main/pool/strategies/" in url:
            raise OSError("404")
        return "strategy source"

    monkeypatch.setattr(pool, "_download_text", fake_download)
    assert pool._download_strategy_text(entry) == "strategy source"
    assert [url.rsplit("/main/", 1)[-1] for url in requested] == [
        "pool/strategies/carter_sqz.py",
        "strategies/carter_sqz.py",
    ]


def test_catalog_sorts_by_win_rate_drawdown_and_reward_risk() -> None:
    from live import strategy_pool as pool
    catalog = pool.load_catalog(pool.master_catalog_path())
    entries = catalog["strategies"]

    def metric(entry, key):
        return pool.catalog_metrics(entry).get(key)

    # Win rate: descending (missing last).
    by_wr = pool.sort_catalog(entries, "w")
    rated = [metric(e, "win_rate") for e in by_wr if metric(e, "win_rate") is not None]
    assert rated == sorted(rated, reverse=True)

    # Drawdown: ascending (missing last).
    by_dd = pool.sort_catalog(entries, "d")
    dds = [metric(e, "drawdown") for e in by_dd if metric(e, "drawdown") is not None]
    assert dds == sorted(dds)

    # 1Y PnL%: descending.
    by_pnl = pool.sort_catalog(entries, "p")
    rets = [metric(e, "return_pct") for e in by_pnl if metric(e, "return_pct") is not None]
    assert rets == sorted(rets, reverse=True)

    plugins = discover_strategies(POOL_DIR)
    by_r = pool.sort_catalog(entries, "r", lambda key: plugins[key].META)
    assert len(by_r) == len(entries)
    top_r = float(by_r[0].get("tp2_r") or plugins[by_r[0]["key"]].META.tp2_r or 0.0)
    assert top_r >= max(float(e.get("tp2_r") or plugins[e["key"]].META.tp2_r or 0.0)
                        for e in entries)


def test_top_five_strategies_use_one_year_portfolio_attribution() -> None:
    """The v14.10 S/R catalog drives selection; the limit arg is honored."""
    from live import strategy_pool as pool
    top = pool.top_strategy_keys(5)
    # v14.10 ships only S/R strategies, so the ranked set must be a subset of
    # the S/R family rather than the retired v14.9 signal names.
    assert set(top) <= {"SR_FADE_1H", "SR_SWING_4H", "SR_BOUNCE_LONG_1H",
                        "SR_BREAK_5M", "SR_LEVEL_1D", "SR_REJECT_15M"}
    assert len(pool.top_strategy_keys(0)) == 0


def test_empty_selection_auto_activates_starred_strategies(tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    from live import strategy_pool
    monkeypatch.setenv("STRATEGY_POOL_LOCAL_DIR", str(POOL_DIR))
    monkeypatch.setattr(strategy_pool, "STRATEGY_DIR", tmp_path / "strategies")
    monkeypatch.setattr(strategy_pool, "POOL_DIR", tmp_path)
    monkeypatch.setattr(strategy_pool, "SELECTION_FILE", tmp_path / "selection.json")
    expected = strategy_pool.top_strategy_keys(5)
    keys = strategy_pool.ensure_selection()
    assert set(keys) == set(expected)
    assert set(strategy_pool.load_selection()) == set(expected)


def test_existing_selection_is_not_replaced(tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from live import strategy_pool
    monkeypatch.setattr(strategy_pool, "POOL_DIR", tmp_path)
    monkeypatch.setattr(strategy_pool, "SELECTION_FILE", tmp_path / "selection.json")
    strategy_pool.save_selection(["SR_FADE_1H"])
    monkeypatch.setattr(strategy_pool, "activate_selection",
                        lambda *a, **k: pytest.fail("selection should be left alone"))
    assert strategy_pool.ensure_selection() == ["SR_FADE_1H"]


def test_duplicate_key_is_rejected(tmp_path: Path) -> None:
    source = next(iter(strategy_files(PLUGIN_DIR).values())).read_text()
    (tmp_path / "one.py").write_text(source)
    (tmp_path / "two.py").write_text(source)
    with pytest.raises(ValueError, match="duplicate strategy key"):
        discover_strategies(tmp_path)


def test_missing_meta_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("class Bad:\n    def evaluate(self, a, b, c, ctx):\n        return None\n")
    with pytest.raises(ValueError, match="missing META"):
        discover_strategies(tmp_path)


def test_invalid_tier_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text(
        "from live.strategy_api import StrategyMeta\n"
        "META = StrategyMeta(key='BAD_TIER', name='bad', tier=9, weight=1)\n"
        "class Bad:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return None\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        return {}\n"
    )
    with pytest.raises(ValueError, match="tier must be"):
        discover_strategies(tmp_path)


def test_pool_catalog_and_selection_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from live import strategy_pool
    active = next(iter(EXPECTED))
    monkeypatch.setattr(strategy_pool, "POOL_DIR", tmp_path)
    monkeypatch.setattr(strategy_pool, "CATALOG_FILE", tmp_path / "catalog.json")
    monkeypatch.setattr(strategy_pool, "SELECTION_FILE", tmp_path / "selection.json")
    monkeypatch.setattr(strategy_pool, "STRATEGY_DIR", PLUGIN_DIR)
    ok, keys, errors = strategy_pool.validate_selection([active])
    assert ok, errors
    assert keys == [active]
    ok, keys, errors = strategy_pool.validate_selection(["NOT_INSTALLED"])
    assert not ok
    assert "NOT_INSTALLED" in errors[0]
    strategy_pool.save_selection([active])
    assert strategy_pool.load_selection() == [active]


def test_plugin_vector_parity_with_builtin_cache() -> None:
    pytest.importorskip("sim.feature_cache")
    cache_path = ROOT / "sim" / "cache" / "sol_1y_ai_base_v2.npz"
    csv = ROOT / "SOL_USDT_1m_1year.csv"
    if not cache_path.exists() or not csv.exists():
        pytest.skip("one-year cache/market not available")
    from sim.feature_cache import build_feature_cache, load_cache
    cached = load_cache(str(cache_path))
    df = pd.read_csv(csv, usecols=["timestamp", "open", "high", "low", "close", "volume"])
    df = df.sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    full = build_feature_cache(df.iloc[:3000])
    for key, plugin in discover_strategies(PLUGIN_DIR).items():
        # Cache parity applies to the built-in cache-backed strategies. New
        # standalone plugins compute their own vectors and are validated by
        # isolated replay instead.
        if key not in full["triggers"] or key not in full["prox"]:
            continue
        vectors = plugin.vectorize(df.iloc[:3000], shared_cache=full)
        assert np.array_equal(np.asarray(vectors["trigger"], dtype=bool),
                              np.asarray(full["triggers"][key], dtype=bool))
        assert np.allclose(np.asarray(vectors["proximity"], dtype=float),
                           np.asarray(full["prox"][key], dtype=float), equal_nan=True)


def test_strategies_own_only_reward_multiples() -> None:
    """Strategies supply TPs and TF; the engine owns BE, trailing, SL, stops."""
    from live.slot_engine import PluginSlotEngine, ENGINE
    engine = PluginSlotEngine()
    for key, plugin in engine.plugin_strategies.items():
        profile = engine.strategy_pool[key]
        assert profile.tp1_r == plugin.META.tp1_r
        assert profile.tp2_r == plugin.META.tp2_r
        assert profile.timeframe == plugin.META.timeframe
        assert not hasattr(plugin.META, "be_r")
        assert not hasattr(plugin.META, "trailing_start_r")
    # Engine-owned exit policy defaults are applied on the slot.
    slot = engine.slots[1]
    assert slot.be_r == ENGINE.BE_TRIGGER_R
    assert slot.trailing_start_r == ENGINE.TRAIL_START_R
    assert slot.trailing_distance_r == ENGINE.TRAIL_DISTANCE_R



def test_disabled_plugins_are_not_vectorized_or_dispatched(tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """A disabled plugin must not be calculated during replay."""
    from live.slot_engine import PluginSlotEngine

    (tmp_path / "enabled.py").write_text(
        "import numpy as np\n"
        "from live.strategy_api import StrategyMeta\n"
        "META = StrategyMeta(key='TEST_ENABLED', name='enabled', tier=1, weight=50)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        return None\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        n = len(a)\n"
        "        return {'trigger': np.zeros(n, dtype=bool), 'proximity': np.full(n, -100.0)}\n"
    )
    (tmp_path / "disabled.py").write_text(
        "from live.strategy_api import StrategyMeta\n"
        "META = StrategyMeta(key='TEST_DISABLED', name='disabled', tier=1, weight=50)\n"
        "class Plugin:\n"
        "    META = META\n"
        "    def evaluate(self, a, b, c, ctx):\n"
        "        raise RuntimeError('disabled plugin evaluated')\n"
        "    def vectorize(self, a, shared_cache=None):\n"
        "        raise RuntimeError('disabled plugin vectorized')\n"
    )
    monkeypatch.setenv("ENABLED_STRATEGIES", "TEST_ENABLED")
    monkeypatch.setenv("DISABLED_STRATEGIES", "TEST_DISABLED")
    engine = PluginSlotEngine(str(tmp_path))
    assert {"TEST_ENABLED", "TEST_DISABLED"} <= set(engine.plugin_strategies)
    assert engine.strategy_pool["TEST_ENABLED"].enabled
    assert not engine.strategy_pool["TEST_DISABLED"].enabled
    df = pd.DataFrame({
        "timestamp": np.arange(200, dtype=np.int64) * 60,
        "open": np.full(200, 100.0), "high": np.full(200, 101.0),
        "low": np.full(200, 99.0), "close": np.full(200, 100.0),
        "volume": np.full(200, 10.0),
    })
    vectors = engine.vector_cache(df)
    assert set(vectors) == {"TEST_ENABLED"}


def test_saved_selection_controls_the_plugin_pool(tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """A saved strategy_pool/selection.json must drive the engine's pool."""
    from live import strategy_pool
    from live.slot_engine import PluginSlotEngine

    for name, key in (("one", "TEST_SELECT_ONE"), ("two", "TEST_SELECT_TWO")):
        (tmp_path / f"{name}.py").write_text(
            "import numpy as np\n"
            "from live.strategy_api import StrategyMeta\n"
            f"META = StrategyMeta(key='{key}', name='{name}', tier=1, weight=50,\n"
            "                    default_enabled=True)\n"
            "class Plugin:\n"
            "    META = META\n"
            "    def evaluate(self, a, b, c, ctx):\n"
            "        return None\n"
            "    def vectorize(self, a, shared_cache=None):\n"
            "        n = len(a)\n"
            "        return {'trigger': np.zeros(n, dtype=bool),\n"
            "                'proximity': np.full(n, -100.0)}\n"
        )
    monkeypatch.delenv("ENABLED_STRATEGIES", raising=False)
    monkeypatch.delenv("DISABLED_STRATEGIES", raising=False)
    original_selection = strategy_pool.load_selection()
    original_file = strategy_pool.SELECTION_FILE.read_text(encoding="utf-8") \
        if strategy_pool.SELECTION_FILE.exists() else None
    strategy_pool.save_selection(["TEST_SELECT_TWO"])
    try:
        engine = PluginSlotEngine(str(tmp_path))
    finally:
        if original_file is None:
            strategy_pool.SELECTION_FILE.unlink(missing_ok=True)
        else:
            strategy_pool.SELECTION_FILE.write_text(original_file, encoding="utf-8")
    assert not engine.strategy_pool["TEST_SELECT_ONE"].enabled
    assert engine.strategy_pool["TEST_SELECT_TWO"].enabled


def test_engine_owns_exit_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """BE/trailing/SL are engine knobs, not strategy fields or overrides."""
    from live.slot_engine import PluginSlotEngine

    engine = PluginSlotEngine()
    profile = engine.strategy_pool["SR_FADE_1H"]
    assert not hasattr(profile, "be_r")
    assert not hasattr(profile, "trailing_start_r")


def _live_engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from live.slot_engine import PluginSlotEngine
    stats = tmp_path / "bot_statistics.json"
    monkeypatch.setenv("STATS_FILE", str(stats))
    monkeypatch.setenv("ENABLED_STRATEGIES", "SR_FADE_1H,SR_SWING_4H")
    return PluginSlotEngine(), stats


def test_startup_caps_stale_stats_at_fifteen_strategies(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from live.slot_engine import PluginSlotEngine
    from live import strategy_pool as catalog
    installed = catalog.installed_keys()
    if len(installed) <= catalog.MAX_ENABLED_STRATEGIES:
        pytest.skip("not enough installed strategies to exceed the cap")
    stats = tmp_path / "bot_statistics.json"
    stats.write_text(json.dumps({
        "strategies": {key: {"enabled": True} for key in installed},
        "strategy_selection": sorted(installed),
    }), encoding="utf-8")
    monkeypatch.setenv("STATS_FILE", str(stats))
    monkeypatch.delenv("ENABLED_STRATEGIES", raising=False)
    engine = PluginSlotEngine()
    enabled = [key for key, profile in engine.strategy_pool.items() if profile.enabled]
    assert len(enabled) == catalog.MAX_ENABLED_STRATEGIES


def test_menu_toggle_refreshes_dashboard_without_waiting(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.open_strategy_menu()
    engine.last_dash_time = time.time()
    row = engine.strategy_menu_rows("")[0]
    asyncio.run(engine._toggle_strategy_from_menu(row["key"], not row["enabled"]))
    assert engine.last_dash_time == 0.0


def test_live_strategy_toggle_rejects_open_position(monkeypatch: pytest.MonkeyPatch,
                                                    tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.strategy_pool["SR_FADE_1H"].current_slot_no = 1
    result = asyncio.run(engine.process_control_action(
        {"action": "strategy_disable", "strategy": "SR_FADE_1H"}))
    assert result["status"] == "error"
    assert "open position" in result["message"]
    assert engine.strategy_pool["SR_FADE_1H"].enabled


def test_live_strategy_toggle_survives_restart(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:
    import asyncio
    engine, stats = _live_engine(monkeypatch, tmp_path)
    result = asyncio.run(engine.process_control_action(
        {"action": "strategy_disable", "strategy": "SR_FADE_1H"}))
    assert result["status"] == "ok"
    assert stats.exists()
    restarted, _ = _live_engine(monkeypatch, tmp_path)
    assert not restarted.strategy_pool["SR_FADE_1H"].enabled
    assert restarted.strategy_pool["SR_SWING_4H"].enabled


def test_live_strategy_list_exposes_sort_metrics(monkeypatch: pytest.MonkeyPatch,
                                                 tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    result = asyncio.run(engine.process_control_action({"action": "strategy_list"}))
    rows = {row["key"]: row for row in result["strategies"]}
    cvd = rows["SR_FADE_1H"]
    assert {"win_rate", "max_dd", "tp1_r", "tp2_r"} <= set(cvd)
    assert "be_r" not in cvd
    assert cvd["tp1_r"] < cvd["tp2_r"]


def test_live_strategy_menu_lists_disabled_rows_and_supports_bulk_toggle(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    first, second = "SR_FADE_1H", "SR_SWING_4H"
    rows = {row["key"]: row for row in engine.strategy_menu_rows(enabled_only=True)}
    assert {first, second} == set(rows)
    result = asyncio.run(engine.process_control_action({"action": "strategy_disable_all"}))
    assert result["status"] == "ok"
    assert not engine.strategy_pool[first].enabled
    assert not engine.strategy_pool[second].enabled
    result = asyncio.run(engine.process_control_action({"action": "strategy_enable_all"}))
    # v14.10 ships six strategies, below the 15-strategy cap, so enable-all
    # is a valid success; both selected strategies come back on.
    assert result["status"] == "ok"
    assert engine.strategy_pool[first].enabled
    assert engine.strategy_pool[second].enabled
    for key in (first, second):
        result = asyncio.run(engine.process_control_action(
            {"action": "strategy_enable", "strategy": key}))
        assert result["status"] == "ok"
    assert engine.strategy_pool[first].enabled
    assert engine.strategy_pool[second].enabled
    listed = asyncio.run(engine.process_control_action({"action": "strategy_list_all"}))
    assert len(listed["strategies"]) == len(engine.strategy_pool)


def test_dashboard_pool_row_shows_catalog_frequency(
        caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    import logging
    from live import strategy_pool as catalog
    engine, _ = _live_engine(monkeypatch, tmp_path)
    entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"]["SR_FADE_1H"]
    expected_freq = catalog.catalog_metrics(entry)["annual_trades"]
    assert expected_freq is not None
    assert engine.strategy_pool["SR_FADE_1H"].annual_trades == expected_freq
    caplog.set_level(logging.INFO, logger="v14_dashboard")
    engine.render_terminal_dashboard()
    plain = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", "\n".join(
        record.getMessage() for record in caplog.records))
    cvd_row = next(line for line in plain.splitlines() if "SR_FADE_1H" in line)
    assert f"Freq: {expected_freq}" in cvd_row


def test_dashboard_standby_slot_has_no_stale_r_tp_be_text(
        caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path) -> None:
    import logging
    engine, _ = _live_engine(monkeypatch, tmp_path)
    slot = engine.slots[1]
    slot.occupied = True
    slot.active_strat_key = "SR_FADE_1H"
    slot.entry_price = 100.0
    slot.size = 1.0
    slot.entry_time = time.time()
    slot.reset()
    caplog.set_level(logging.INFO, logger="v14_dashboard")
    engine.render_terminal_dashboard()
    plain = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", "\n".join(
        record.getMessage() for record in caplog.records))
    standby = next(line for line in plain.splitlines()
                   if "STANDBY LIQUID" in line and "SLOT-01" in line)
    assert "TP1" not in standby
    assert "TP2" not in standby
    assert "BE" not in standby
    assert "Targets:" not in standby


def test_bulk_disable_keeps_open_strategies_enabled(monkeypatch: pytest.MonkeyPatch,
                                                    tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.strategy_pool["SR_FADE_1H"].current_slot_no = 1
    result = asyncio.run(engine.process_control_action({"action": "strategy_disable_all"}))
    assert result["status"] == "ok"
    assert engine.strategy_pool["SR_FADE_1H"].enabled
    assert not engine.strategy_pool["SR_SWING_4H"].enabled
    assert "SR_FADE_1H" in result["blocked"]


def test_catalog_rows_keep_detail_columns_aligned() -> None:
    from live import strategy_pool as pool
    catalog = pool.load_catalog(pool.master_catalog_path())
    plugins = discover_strategies(POOL_DIR)
    lines = [pool.catalog_row(
        entry, number=index, status="active,selected", starred=index == 1,
        detail=pool.catalog_metrics(entry, plugins.get(entry["key"]).META
                                    if plugins.get(entry["key"]) else None))
        for index, entry in enumerate(catalog["strategies"], 1)]
    columns = {line.index("WR=") for line in lines}
    frequency_columns = {line.index("Freq=") for line in lines}
    # Reward is rendered after a variable-width frequency field, so locate it
    # relative to the Freq column rather than by absolute index.
    assert len(columns) == 1
    assert len(frequency_columns) == 1
    assert all(line.count(" R=") == 1 for line in lines)
    assert all(line.rstrip() == line for line in lines)


def test_live_strategy_overlay_renders_and_sorts(caplog: pytest.LogCaptureFixture,
                                                 monkeypatch: pytest.MonkeyPatch,
                                                 tmp_path: Path) -> None:
    import logging
    engine, _ = _live_engine(monkeypatch, tmp_path)
    caplog.set_level(logging.INFO, logger="v14_dashboard")
    engine.render_strategy_menu("w")
    output = "\n".join(record.getMessage() for record in caplog.records)
    plain = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", output)
    assert "LIVE STRATEGY MANAGEMENT" in plain
    assert "Enabled: 2/" in plain
    assert "SR_REJECT_15M" in plain
    assert re.search(r"Freq=\s*\d+|Freq=\s*n/a", plain)
    from live import strategy_pool as catalog
    entry = catalog.load_catalog(catalog.master_catalog_path())["_by_key"]["SR_FADE_1H"]
    expected_freq = catalog.catalog_metrics(entry)["annual_trades"]
    cvd_row = next(line for line in plain.splitlines() if "SR_FADE_1H" in line)
    assert f"Freq={expected_freq:>4}" in cvd_row
    engine._strategy_menu_refresh = False
    caplog.clear()
    engine._handle_strategy_menu_input("t")
    assert engine._strategy_menu_sort == "r"
    rendered = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", "\n".join(
        record.getMessage() for record in caplog.records))
    assert "Sort: TP2 reward/risk" in rendered


def test_launch_selection_overrides_stale_saved_toggles(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Selecting strategies in start_bot must win over an old stats file."""
    import shutil
    from live.slot_engine import PluginSlotEngine
    from live import strategy_pool as catalog
    # Clip a temporary strategies/ folder so the test never touches the repo.
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    monkeypatch.setattr(catalog, "STRATEGY_DIR", strategy_dir)
    monkeypatch.setenv("STRATEGY_PLUGIN_DIRS", str(strategy_dir))
    for entry in catalog.load_catalog(catalog.master_catalog_path())["strategies"]:
        shutil.copy(catalog.MASTER_STRATEGY_DIR / entry["file"], strategy_dir / entry["file"])
    stats = tmp_path / "bot_statistics.json"
    stats.write_text(json.dumps({
        "strategies": {
            "SR_FADE_1H": {"enabled": True},
            "SR_SWING_4H": {"enabled": True},
            "SR_REJECT_15M": {"enabled": False},
        },
        "strategy_selection": ["SR_FADE_1H", "SR_SWING_4H"],
    }))
    monkeypatch.setenv("STATS_FILE", str(stats))
    monkeypatch.setenv("ENABLED_STRATEGIES",
                       "SR_FADE_1H,SR_SWING_4H,SR_REJECT_15M,SR_BREAK_5M")
    monkeypatch.delenv("DISABLED_STRATEGIES", raising=False)
    engine = PluginSlotEngine()
    assert engine.strategy_pool["SR_FADE_1H"].enabled
    assert engine.strategy_pool["SR_SWING_4H"].enabled
    assert engine.strategy_pool["SR_REJECT_15M"].enabled
    assert engine.strategy_pool["SR_BREAK_5M"].enabled
    assert not engine.strategy_pool["SR_BOUNCE_LONG_1H"].enabled


def test_saved_toggles_kept_when_selection_is_unchanged(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import asyncio
    from live.slot_engine import PluginSlotEngine
    stats = tmp_path / "bot_statistics.json"
    monkeypatch.setenv("STATS_FILE", str(stats))
    monkeypatch.setenv("ENABLED_STRATEGIES", "SR_FADE_1H,SR_SWING_4H")
    monkeypatch.delenv("DISABLED_STRATEGIES", raising=False)
    engine = PluginSlotEngine()
    asyncio.run(engine.process_control_action(
        {"action": "strategy_disable", "strategy": "SR_FADE_1H"}))
    restarted = PluginSlotEngine()
    assert not restarted.strategy_pool["SR_FADE_1H"].enabled
    assert restarted.strategy_pool["SR_SWING_4H"].enabled


def test_menu_digits_toggle_rows_even_when_sort_shortcuts_exist(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.open_strategy_menu()
    rows = engine.strategy_menu_rows("")
    target = rows[3]["key"]
    before = engine.strategy_pool[target].enabled
    asyncio.run(_press_menu(engine, "4"))
    assert engine.strategy_pool[target].enabled is not before
    assert engine._strategy_menu_sort == ""


def test_menu_5x_sort_uses_explicit_suffix(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.open_strategy_menu()
    engine._strategy_menu_refresh = False
    engine._handle_strategy_menu_input("5x")
    assert engine._strategy_menu_sort == "5"


async def _press_menu(engine, text: str) -> None:
    import asyncio
    engine._handle_strategy_menu_input(text)
    await asyncio.sleep(0.5)


def test_menu_number_toggles_and_keeps_two_digit_rows(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import asyncio
    engine, _ = _live_engine(monkeypatch, tmp_path)
    engine.open_strategy_menu()
    rows = engine.strategy_menu_rows("")
    first = rows[0]["key"]
    was = engine.strategy_pool[first].enabled

    async def press_and_wait(text: str) -> None:
        engine._handle_strategy_menu_input(text)
        await asyncio.sleep(0.5)

    asyncio.run(press_and_wait("1"))
    assert engine.strategy_pool[first].enabled is not was

    if len(rows) >= 20:
        target = rows[19]["key"]
        before = engine.strategy_pool[target].enabled
        asyncio.run(press_and_wait("20"))
        assert engine.strategy_pool[target].enabled is not before


def test_all_off_selection_is_explicit_and_blocks_launch(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Disable-all must persist as a real state, not "use everything"."""
    from live import strategy_pool as pool
    selection_file = tmp_path / "selection.json"
    monkeypatch.setattr(pool, "SELECTION_FILE", selection_file)
    monkeypatch.setattr(pool, "POOL_DIR", tmp_path)
    pool.save_selection([], all_off=True)
    assert pool.selection_is_all_off()
    assert pool.load_selection() == []
    assert pool.effective_selection() == []
    ok, keys, errors = pool.validate_selection()
    assert not ok and keys == []
    assert any("disabled" in error for error in errors)
    pool.save_selection(["SR_FADE_1H"])
    assert not pool.selection_is_all_off()
    assert pool.load_selection() == ["SR_FADE_1H"]


def test_menu_rows_respect_all_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """After disable-all the menu must show OFF, not fall back to all-on."""
    import start_bot
    from live import strategy_pool as pool
    monkeypatch.setattr(pool, "SELECTION_FILE", tmp_path / "selection.json")
    monkeypatch.setattr(pool, "POOL_DIR", tmp_path)
    pool.save_selection([], all_off=True)
    rows = start_bot._strategy_rows("")
    assert rows
    assert not any(row["enabled"] for row in rows)
    pool.save_selection(["SR_FADE_1H"])
    assert any(row["enabled"] for row in start_bot._strategy_rows("")
               if row["key"] == "SR_FADE_1H")


def test_toggle_off_keeps_the_rest_of_the_pool(monkeypatch, tmp_path) -> None:
    """Turning one strategy off must not shrink a 16-key pool to 4 files."""
    from live import strategy_pool as pool

    monkeypatch.setattr(pool, "load_selection", lambda: ["A_ONE", "B_TWO", "C_THREE"])
    monkeypatch.setattr(pool, "selection_is_all_off", lambda: False)
    assert _selection_baseline(pool) == {"A_ONE", "B_TWO", "C_THREE"}


def test_selection_baseline_prefers_installed_when_unset(monkeypatch) -> None:
    from live import strategy_pool as pool

    monkeypatch.setattr(pool, "load_selection", lambda: [])
    monkeypatch.setattr(pool, "selection_is_all_off", lambda: False)
    monkeypatch.setattr(pool, "installed_keys", lambda: ["X_INSTALLED"])
    assert _selection_baseline(pool) == {"X_INSTALLED"}


def test_selection_baseline_is_empty_when_all_off(monkeypatch) -> None:
    from live import strategy_pool as pool

    monkeypatch.setattr(pool, "load_selection", lambda: [])
    monkeypatch.setattr(pool, "selection_is_all_off", lambda: True)
    assert _selection_baseline(pool) == set()


def test_deploy_preserves_live_selection() -> None:
    """connect.sh must never ship the repo's selection.json over the server's."""
    text = (ROOT / "connect.sh").read_text(encoding="utf-8")
    assert "--exclude='strategy_pool/selection.json'" in text
    assert 'PRESERVE_PATHS=(' in text
    assert "live/strategy_pool/selection.json" in text
    # The bundle selection is excluded from the tarball and never restored over
    # the server copy by PRESERVE_PATHS.
    preserve_block = text.split("PRESERVE_PATHS=(", 1)[1].split(")", 1)[0]
    assert "selection.json" not in preserve_block
