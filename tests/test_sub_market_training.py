"""One-month causal paper training for SUB markets."""

import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd

import live.slot_engine as slot_engine
import live.sub_market_training as training
from live.governor import Governor


MAIN = "SOL/USDT:USDT"
SUB = "ETH/USDT:USDT"


def _frame(days=31, bars=None):
    n = int(bars if bars is not None else days * 1440)
    ts = np.arange(n, dtype=np.int64) * 60_000 + 1_700_000_000_000
    drift = np.linspace(0.0, -3.0, n)
    noise = np.sin(np.arange(n) / 17.0) * 0.25
    close = 100.0 + drift + noise
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + 0.15
    low = np.minimum(open_, close) - 0.15
    volume = 100.0 + (np.arange(n) % 20)
    return pd.DataFrame({"timestamp": ts, "open": open_, "high": high,
                         "low": low, "close": close, "volume": volume})


def _fake_cache(n, trigger_index=100):
    trig = np.zeros(n, dtype=bool)
    trig[trigger_index] = True
    st = np.full(n, -1.0)
    return {
        "triggers": {"TREND_KST": trig},
        "prox": {"TREND_KST": np.where(trig, 90.0, -100.0)},
        "sides": {"TREND_KST": np.where(trig, -1, 0).astype(np.int8)},
        "entry_types": {"TREND_KST": np.where(trig, 1, 0).astype(np.int8)},
        "tf_1h_st": st,
    }


def _cfg(**overrides):
    cfg = {
        "entry_timing": False,
        "bounce_reject": False,
        "sl_pct": 2.0,
        "tp_pct": 4.0,
        "atr_sl_mult": 1.5,
        "max_sl_pct": 6.0,
        "max_atr_pct": 5.0,
        "volatility_guard": False,
        "cooldown_sec": 0,
        "train_enabled": True,
        "train_require": True,
        "train_days": 31,
        "train_markets_per_loop": 1,
    }
    cfg.update(overrides)
    return cfg


def test_coverage_requires_a_full_month():
    month = training.training_coverage(_frame(31), 31)
    assert month["ok"] is True
    assert month["bars"] == 31 * 1440
    assert month["span_days"] >= 30.0

    short = training.training_coverage(_frame(10), 31)
    assert short["ok"] is False
    assert "need 31d" in short["reason"]


def test_simulator_enters_next_bar_and_records_short_reward():
    df = _frame(2, bars=240)
    entry = float(df["open"].iloc[51])
    df.loc[60, "close"] = entry * 0.94
    df.loc[60, "low"] = entry * 0.94
    df.loc[60, "high"] = entry * 0.96
    cache = _fake_cache(len(df), trigger_index=50)
    records = training.simulate_short_training(
        df, _cfg(), {"TREND_KST": {"timeframe": "5m"}}, cache=cache)

    assert len(records) == 1
    rec = records[0]
    assert rec["side"] == "short"
    assert rec["entry_type"] == "BOUNCE"
    assert rec["price"] == round(float(df["open"].iloc[51]), 10)
    assert rec["reward_r"] == 2.0
    assert rec["exit"] == "TP"


def test_simulator_respects_short_only_side_vector():
    df = _frame(2, bars=240)
    cache = _fake_cache(len(df), trigger_index=50)
    cache["sides"]["TREND_KST"] = np.ones(len(df), dtype=np.int8)
    records = training.simulate_short_training(
        df, _cfg(), {"TREND_KST": {"timeframe": "5m"}}, cache=cache)
    assert records == []


def test_simulator_enters_next_bar_and_records_long_reward():
    df = _frame(2, bars=240)
    entry = float(df["open"].iloc[51])
    df.loc[60, "close"] = entry * 1.06
    df.loc[60, "high"] = entry * 1.06
    df.loc[60, "low"] = entry * 0.99
    cache = _fake_cache(len(df), trigger_index=50)
    cache["sides"]["TREND_KST"] = np.where(
        cache["triggers"]["TREND_KST"], 1, 0).astype(np.int8)
    cache["tf_1h_st"] = np.full(len(df), 1.0)
    records = training.simulate_long_training(
        df, _cfg(), {"TREND_KST": {"timeframe": "5m"}}, cache=cache)

    assert len(records) == 1
    assert records[0]["side"] == "long"
    assert records[0]["reward_r"] == 2.0
    assert records[0]["exit"] == "TP"


def test_long_training_ignores_legacy_side_less_short_vectors():
    df = _frame(2, bars=240)
    cache = _fake_cache(len(df), trigger_index=50)
    cache.pop("sides")
    records = training.simulate_long_training(
        df, _cfg(), {"TREND_KST": {"timeframe": "5m"}}, cache=cache)

    assert records == []


def test_training_store_roundtrip_and_restart_recovery(tmp_path):
    path = tmp_path / "training.json"
    store = training.TrainingStore(path)
    store.load()
    loop = store.next_loop()
    store.mark_training(SUB, 31, loop)
    assert store.status(SUB) == "training"

    restored = training.TrainingStore(path)
    restored.load()
    assert restored.status(SUB) == "interrupted"

    restored.mark_trained(SUB, {"days": 31, "bars": 44640, "trades": 12,
                                "wr": 58.3, "avg_r": 0.42}, loop)
    again = training.TrainingStore(path)
    again.load()
    assert again.is_trained(SUB)
    assert again.market(SUB)["trades"] == 12
    assert again.trained_sides(SUB) == ("short",)


def test_training_store_tracks_dual_side_completion(tmp_path):
    path = tmp_path / "training.json"
    store = training.TrainingStore(path)
    store.load()
    loop = store.next_loop()
    store.mark_training(SUB, 31, loop)
    store.mark_trained(SUB, {
        "days": 31, "bars": 44640, "trades": 20, "wr": 55.0,
        "avg_r": 0.3, "trained_sides": ["short", "long"],
    }, loop)

    restored = training.TrainingStore(path)
    restored.load()
    assert restored.is_trained(SUB, "short") is True
    assert restored.is_trained(SUB, "long") is True
    assert restored.is_trained_for(SUB, ("short", "long")) is True
    assert restored.is_trained_for(SUB, ("short", "long", "both")) is False


def test_training_gate_allows_trained_side_while_other_side_trains(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_TRAINING_FILE",
                        tmp_path / "training.json")
    engine = TrainingEngine()
    store = engine._sub_market_training()
    loop = store.next_loop()
    store.mark_trained(SUB, {
        "days": 31, "bars": 44640, "trades": 8, "wr": 50.0,
        "avg_r": 0.2, "trained_sides": ["short"],
    }, loop)
    cfg = _cfg(direction_mode="both")

    allowed, status = engine._sub_market_training_gate(SUB, cfg)
    assert allowed is True
    assert status == "partial:long"
    assert engine._sub_market_training_gate(SUB, cfg, side="short")[0] is True
    assert engine._sub_market_training_gate(SUB, cfg, side="long")[0] is False


class TrainingEngine(slot_engine.PluginSlotEngine):
    def __init__(self):
        self.market = MAIN
        self.exchange = SimpleNamespace()
        self.governor = Governor()
        self.governor.buckets["SHORT|BOUNCE"] = slot_engine.governor_mod.Bucket(
            trades=10, wins=7, reward_r=6.0)
        self._sub_market_governors = {}
        self._sub_training_store = None
        self._sub_training_tasks = {}
        self.strategy_pool = {
            "TREND_KST": SimpleNamespace(enabled=True, timeframe="5m")}
        self.plugin_strategies = {"TREND_KST": SimpleNamespace()}
        self.sub_market_slots = {}
        self.sub_market_roll_seq = 0

    def _enabled_plugins(self):
        for key, plugin in self.plugin_strategies.items():
            if self.strategy_pool[key].enabled:
                yield key, plugin


def test_month_training_writes_only_the_sub_market_governor(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR",
                        tmp_path / "gov")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_TRAINING_FILE",
                        tmp_path / "training.json")
    df = _frame(31)
    record = {
        "strategy": "TREND_KST", "timeframe": "5m", "entry_type": "BOUNCE",
        "side": "short", "price": 100.0, "atr_pct": 0.01, "rsi": 62.0,
        "supertrend": -1.0, "volume_ratio": 1.2, "reward_r": 2.0,
    }

    async def fake_fetch(*_args, **_kwargs):
        return df

    monkeypatch.setattr(training, "fetch_training_candles", fake_fetch)
    monkeypatch.setattr(training, "simulate_short_training",
                        lambda *_a, **_k: [record, dict(record, reward_r=-1.0)])

    engine = TrainingEngine()
    summary = asyncio.run(engine._train_sub_market_month(SUB, _cfg()))

    assert summary["trades"] == 2
    assert summary["wr"] == 50.0
    local = engine._sub_market_governors[SUB]
    assert local.buckets["SHORT|BOUNCE"].trades == 2
    assert engine.governor.buckets["SHORT|BOUNCE"].trades == 10
    assert engine._sub_market_governor_path(SUB).is_file()


def test_month_training_both_mode_writes_both_governor_sides(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR",
                        tmp_path / "gov")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_TRAINING_FILE",
                        tmp_path / "training.json")
    df = _frame(31)
    short_record = {
        "strategy": "TREND_KST", "timeframe": "5m", "entry_type": "BOUNCE",
        "side": "short", "price": 100.0, "atr_pct": 0.01, "rsi": 38.0,
        "supertrend": -1.0, "volume_ratio": 1.2, "reward_r": 2.0,
    }
    long_record = dict(
        short_record, side="long", rsi=62.0, supertrend=1.0, reward_r=-1.0)

    async def fake_fetch(*_args, **_kwargs):
        return df

    monkeypatch.setattr(training, "fetch_training_candles", fake_fetch)
    monkeypatch.setattr(training, "simulate_short_training",
                        lambda *_a, **_k: [short_record])
    monkeypatch.setattr(training, "simulate_long_training",
                        lambda *_a, **_k: [long_record])

    engine = TrainingEngine()
    summary = asyncio.run(engine._train_sub_market_month(
        SUB, _cfg(direction_mode="both")))

    assert summary["trades"] == 2
    assert summary["trained_sides"] == ["short", "long"]
    assert summary["side_summaries"]["short"]["trades"] == 1
    assert summary["side_summaries"]["long"]["trades"] == 1
    local = engine._sub_market_governors[SUB]
    assert local.buckets["SHORT|BOUNCE"].trades == 1
    assert local.buckets["LONG|BOUNCE"].trades == 1


def test_month_training_keeps_zero_trade_side_untrained(
        tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR",
                        tmp_path / "gov")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_TRAINING_FILE",
                        tmp_path / "training.json")
    df = _frame(31)
    short_record = {
        "strategy": "TREND_KST", "timeframe": "5m", "entry_type": "BOUNCE",
        "side": "short", "price": 100.0, "atr_pct": 0.01, "rsi": 38.0,
        "supertrend": -1.0, "volume_ratio": 1.2, "reward_r": 2.0,
    }

    async def fake_fetch(*_args, **_kwargs):
        return df

    monkeypatch.setattr(training, "fetch_training_candles", fake_fetch)
    monkeypatch.setattr(training, "simulate_short_training",
                        lambda *_a, **_k: [short_record])
    monkeypatch.setattr(training, "simulate_long_training",
                        lambda *_a, **_k: [])

    engine = TrainingEngine()
    summary = asyncio.run(engine._train_sub_market_month(
        SUB, _cfg(direction_mode="both")))

    assert summary["trades"] == 1
    assert summary["trained_sides"] == ["short"]
    assert summary["side_summaries"]["long"]["trades"] == 0

    try:
        asyncio.run(engine._train_sub_market_month(
            SUB, _cfg(direction_mode="long")))
    except RuntimeError as exc:
        assert "no paper trades" in str(exc)
    else:
        raise AssertionError("zero-trade LONG training should fail")


def test_gate_blocks_until_month_training_completes(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR",
                        tmp_path / "gov")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_TRAINING_FILE",
                        tmp_path / "training.json")
    engine = TrainingEngine()
    cfg = _cfg()
    allowed, status = engine._sub_market_training_gate(SUB, cfg)
    assert allowed is False
    assert status == "untrained"

    summary = {"days": 31, "bars": 44640, "span_days": 31.0,
               "coverage_pct": 100.0, "trades": 12, "wins": 7,
               "wr": 58.3, "avg_r": 0.42, "strategies": {"TREND_KST": 12}}
    store = engine._sub_market_training()
    loop = store.next_loop()
    store.mark_training(SUB, 31, loop)
    store.mark_trained(SUB, summary, loop)

    allowed, status = engine._sub_market_training_gate(SUB, cfg)
    assert allowed is True
    assert status == "trained"
    snap = engine._sub_market_training_snapshot(cfg, SUB)
    assert snap["trained_count"] == 1
    assert snap["markets"][SUB]["status"] == "trained"

    # MAIN can never be trained as a SUB market.
    try:
        asyncio.run(engine._train_sub_market_month(MAIN, cfg))
    except RuntimeError as exc:
        assert "MAIN" in str(exc)
    else:
        raise AssertionError("MAIN training should be rejected")


def test_background_training_marks_market_trained(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_GOVERNOR_DIR",
                        tmp_path / "gov")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_TRAINING_FILE",
                        tmp_path / "training.json")
    engine = TrainingEngine()
    cfg = _cfg()
    summary = {"days": 31, "bars": 44640, "span_days": 31.0,
               "coverage_pct": 100.0, "trades": 12, "wins": 7,
               "wr": 58.3, "avg_r": 0.42, "strategies": {"TREND_KST": 12}}

    async def fake_month(_market, _cfg):
        return dict(summary)

    engine._train_sub_market_month = fake_month

    async def scenario():
        assert engine._schedule_sub_market_training(SUB, cfg) is True
        tasks = list(engine._sub_training_tasks.values())
        assert tasks
        await asyncio.gather(*tasks)

    asyncio.run(scenario())
    assert engine._sub_market_training().is_trained(SUB)
    assert engine._sub_market_training().market(SUB)["trades"] == 12


def test_upsample_to_1m_preserves_source_ohlcv():
    source = pd.DataFrame({
        "timestamp": [0, 300_000],
        "open": [100.0, 102.0], "high": [103.0, 104.0],
        "low": [99.0, 101.0], "close": [102.0, 103.0],
        "volume": [50.0, 75.0],
    })
    frame = training._upsample_to_1m(source, 5)
    assert len(frame) == 10
    first = frame.iloc[:5]
    assert first["timestamp"].iloc[0] == 0
    assert first["open"].iloc[0] == 100.0
    assert first["close"].iloc[-1] == 102.0
    assert first["high"].max() == 103.0
    assert first["low"].min() == 99.0
    assert abs(first["volume"].sum() - 50.0) < 1e-9


def test_fetch_falls_back_when_1m_history_is_capped(monkeypatch):
    five = _frame(31, bars=31 * 288)
    five["timestamp"] = (np.arange(len(five)) * 300_000
                         + 1_700_000_000_000)
    recent = _frame(6, bars=6 * 1440)
    recent["timestamp"] = (np.arange(len(recent)) * 60_000
                           + 1_700_000_000_000 + (31 - 6) * 86400_000)

    async def fake_fetch(_exchange, _market, timeframe, *_a, **_k):
        if timeframe == "1m":
            return recent.copy()
        if timeframe in ("5m", "15m"):
            return five.copy()
        return pd.DataFrame()

    monkeypatch.setattr(training, "_fetch_timeframe_candles", fake_fetch)
    df = asyncio.run(training.fetch_training_candles(None, SUB, 31))
    cov = training.training_coverage(df, 31)
    assert cov["ok"] is True
    assert cov["bars"] >= 31 * 1440 * 0.8
    assert df["timestamp"].is_monotonic_increasing


def test_build_prior_cells_aggregates_and_caps_samples():
    records = [
        {"side": "short", "entry_type": "RETEST", "reward_r": 1.0},
        {"side": "short", "entry_type": "RETEST", "reward_r": -1.0},
        {"side": "short", "entry_type": "BOUNCE", "reward_r": 2.0},
        {"side": "long", "entry_type": "RETEST", "reward_r": 1.0},
    ]
    cells = training.build_prior_cells(records, cap_n=10)
    assert cells["SHORT|RETEST"]["raw_n"] == 2
    assert cells["SHORT|RETEST"]["n"] == 2
    assert cells["SHORT|RETEST"]["wr"] == 50.0
    assert cells["SHORT|RETEST"]["avg_r"] == 0.0
    assert cells["SHORT|BOUNCE"]["wr"] == 100.0
    assert cells["LONG|RETEST"]["n"] == 1


def test_sub_governor_priors_layer_sol_universal_over_legacy(
        tmp_path, monkeypatch):
    path = tmp_path / "sub_market_priors.json"
    path.write_text(json.dumps({
        "source": "SOL/USDT:USDT", "trades": 385, "window": {"days": 120},
        "cells": {
            "SHORT|SWEEP": {"n": 13, "wr": 30.77, "avg_r": -0.16},
            "SHORT|RETEST": {"n": 120, "wr": 44.0, "avg_r": 0.05},
        },
    }), encoding="utf-8")
    monkeypatch.setattr(slot_engine, "SUB_MARKET_PRIORS_FILE", path)
    engine = TrainingEngine()
    engine.governor.priors = {"SHORT|BOUNCE": (120, 50.8),
                             "SHORT|LEGACY": (5, 60.0)}
    engine.governor.buckets["SHORT|RETEST"] = slot_engine.governor_mod.Bucket(
        trades=7, wins=4, reward_r=2.0)
    engine._sub_universal_priors = None

    priors = engine._main_governor_priors()
    assert priors["SHORT|SWEEP"] == (13, 30.77)
    assert priors["SHORT|BOUNCE"] == (10, 70.0)
    assert priors["SHORT|LEGACY"] == (5, 60.0)
    assert priors["SHORT|RETEST"][0] == 7
    snap = engine._sub_market_sol_priors_snapshot()
    assert snap["loaded"] is True
    assert snap["trades"] == 385
    assert len(snap["cells"]) == 2
