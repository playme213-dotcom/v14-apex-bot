from live import strategy_pool


def test_sanitize_selection_drops_unavailable_and_reserves_price_reaction(monkeypatch):
    installed = ["BB_UPPER_REJECT", "PRICE_REACTION", "PROP_VWAS"]
    monkeypatch.setattr(strategy_pool, "installed_keys", lambda: installed)
    monkeypatch.setattr(strategy_pool, "load_selection", lambda: [
        "BB_UPPER_REJECT", "MISSING_OLD", "PROP_VWAS",
    ])
    saved = {}
    monkeypatch.setattr(
        strategy_pool, "save_selection",
        lambda keys: saved.setdefault("keys", sorted(keys)))

    keys, dropped = strategy_pool.sanitize_selection()

    assert keys == ["BB_UPPER_REJECT", "PRICE_REACTION", "PROP_VWAS"]
    assert dropped == ["MISSING_OLD"]
    assert saved["keys"] == keys


def test_sanitize_selection_caps_legacy_oversized_pool(monkeypatch):
    installed = [f"TEST_{index:02d}" for index in range(15)]
    installed.append("PRICE_REACTION")
    monkeypatch.setattr(strategy_pool, "installed_keys", lambda: installed)
    monkeypatch.setattr(
        strategy_pool, "load_catalog",
        lambda *_args: {"_by_key": {key: {} for key in installed}})
    monkeypatch.setattr(
        strategy_pool, "top_strategy_keys",
        lambda _limit, _catalog=None: [f"TEST_{index:02d}" for index in range(15)])
    monkeypatch.setattr(strategy_pool, "save_selection", lambda _keys: None)

    keys, dropped = strategy_pool.sanitize_selection(installed)

    assert len(keys) == strategy_pool.MAX_ENABLED_STRATEGIES
    assert "PRICE_REACTION" in keys
    assert len(dropped) == len(installed) - strategy_pool.MAX_ENABLED_STRATEGIES


def test_sanitize_selection_drops_shadow_only_live_picks(monkeypatch):
    installed = ["LIVE_A", "PRICE_REACTION", "SHADOW_ONLY"]
    monkeypatch.setattr(strategy_pool, "installed_keys", lambda: installed)
    monkeypatch.setattr(
        strategy_pool, "load_shadow_only", lambda: ["SHADOW_ONLY"])
    monkeypatch.setattr(
        strategy_pool, "load_selection",
        lambda: ["LIVE_A", "PRICE_REACTION", "SHADOW_ONLY"])
    saved = {}
    monkeypatch.setattr(
        strategy_pool, "save_selection",
        lambda keys: saved.setdefault("keys", keys))

    keys, dropped = strategy_pool.sanitize_selection()

    assert keys == ["LIVE_A", "PRICE_REACTION"]
    assert dropped == ["SHADOW_ONLY"]
    assert saved["keys"] == keys


def test_sanitize_selection_all_stale_uses_ranked_live_fallback(monkeypatch):
    installed = ["LIVE_A", "LIVE_B", "PRICE_REACTION"]
    monkeypatch.setattr(strategy_pool, "installed_keys", lambda: installed)
    monkeypatch.setattr(strategy_pool, "load_shadow_only", lambda: [])
    monkeypatch.setattr(
        strategy_pool, "load_selection", lambda: ["OLD_A", "OLD_B"])
    monkeypatch.setattr(
        strategy_pool, "load_catalog",
        lambda *_args: {"_by_key": {key: {} for key in installed}})
    monkeypatch.setattr(
        strategy_pool, "top_strategy_keys",
        lambda _limit, _catalog=None: ["LIVE_B", "LIVE_A"])
    saved = {}
    monkeypatch.setattr(
        strategy_pool, "save_selection",
        lambda keys: saved.setdefault("keys", keys))

    keys, dropped = strategy_pool.sanitize_selection()

    assert keys == ["LIVE_A", "LIVE_B", "PRICE_REACTION"]
    assert dropped == ["OLD_A", "OLD_B"]
    assert saved["keys"] == keys
