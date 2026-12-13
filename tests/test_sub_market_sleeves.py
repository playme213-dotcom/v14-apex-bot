"""Tests for dedicated short-only sub-market sleeves."""

import asyncio

import live.slot_engine as slot_engine


MAIN = "SOL/USDT:USDT"


class FakeSleeveEngine(slot_engine.PluginSlotEngine):
    def __init__(self, ranked, cfg):
        self.market = MAIN
        self.sub_market_main_market = MAIN
        self.sub_market_last_exit = {}
        self.sub_market_scan = {}
        self.sub_market_scan_ts = 0.0
        self._ranked = ranked
        self._cfg = cfg
        self.opened = []
        self.closed = []
        self.sub_market_slots = {}
        self._init_sub_market_slots()

    def _sub_market_config(self):
        return dict(self._cfg)

    async def _scan_all_markets(self, **kwargs):
        return dict(self._ranked)

    async def _open_sub_market_slot(self, market, info, cfg):
        self.opened.append(market)
        return {"status": "ok", "slot": 11}

    async def _close_sub_market_slot(self, slot_no, reason, exit_price=None,
                                     **kwargs):
        self.closed.append((slot_no, reason))
        return True


def _cfg(**overrides):
    cfg = {
        "enabled": True,
        "main_market": MAIN,
        "min_score": 45.0,
        "exit_score": 25.0,
        "sl_pct": 2.0,
        "tp_pct": 4.0,
        "risk_pct": 1.0,
        "leverage": 3,
        "scan_interval_sec": 60,
        "cooldown_sec": 300,
        "max_markets": 60,
        "sub_markets_mode": "auto",
        "sub_markets": [],
        "exit_probe": False,
    }
    cfg.update(overrides)
    return cfg


def test_sub_market_pnl_uses_contract_size(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = FakeSleeveEngine({}, _cfg())
    assert engine.sub_market_open_slot(
        11, "BTC/USDT:USDT", 100.0, 2.0, 98.0, contract_size=0.5)
    assert engine.sub_market_slots[11]["notional"] == 100.0
    closed = engine.sub_market_close_slot(11, 90.0)
    assert closed["unrealized_pnl"] == 10.0


def test_autopilot_opens_sub_market_only_when_main_is_not_bearish(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 30.0, "price": 100.0},
        "ETH/USDT:USDT": {"score": 70.0, "price": 50.0},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == ["ETH/USDT:USDT"]
    assert engine.market == MAIN


def test_autopilot_closes_sleeves_when_main_turns_bearish(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 80.0, "price": 100.0, "supertrend": -1,
               "ema_bearish": True, "rsi": 35.0, "drop_pct": 3.0},
        "ETH/USDT:USDT": {"score": 70.0, "price": 50.0},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    engine.sub_market_open_slot(11, "ETH/USDT:USDT", 50.0, 1.0, 49.0)
    engine.sub_market_slots[11]["status"] = "open"
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.closed == [(11, "MAIN_BEARISH_PRIORITY")]
    assert engine.opened == []
    assert engine.market == MAIN


def test_weak_bearish_main_does_not_block_sniping(tmp_path, monkeypatch):
    """A stale Supertrend/ADX score must not count as strong main priority."""
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    ranked = {
        MAIN: {"score": 55.0, "price": 100.0, "supertrend": -1,
               "ema_bearish": False, "rsi": 58.0, "drop_pct": -1.1},
        "ETH/USDT:USDT": {"score": 75.0, "price": 50.0, "supertrend": -1,
                          "ema_bearish": True, "rsi": 30.0, "drop_pct": 2.0},
    }
    engine = FakeSleeveEngine(ranked, _cfg())
    asyncio.run(engine._sub_market_autopilot_tick())
    assert engine.opened == ["ETH/USDT:USDT"]
    assert engine.closed == []


def test_scan_phase_classifies_weak_and_strong_bearish():
    weak = {"score": 55.0, "supertrend": -1, "ema_bearish": False,
            "rsi": 58.0, "drop_pct": -1.1}
    strong = {"score": 80.0, "supertrend": -1, "ema_bearish": True,
              "rsi": 35.0, "drop_pct": 3.0}
    assert slot_engine.PluginSlotEngine._scan_phase(weak, 45.0)[0] == "WEAK BEAR"
    assert slot_engine.PluginSlotEngine._scan_phase(strong, 45.0)[0] == "BEAR"


def test_auto_main_market_follows_engine_market(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_CONFIG_FILE", tmp_path / "cfg.json")
    monkeypatch.setenv("SUB_MARKET_MAIN", "auto")
    engine = FakeSleeveEngine({}, _cfg(main_market="auto"))
    engine.market = "AVAX/USDT:USDT"
    cfg = slot_engine.PluginSlotEngine._sub_market_config(engine)
    assert cfg["main_market"] == "AVAX/USDT:USDT"


class SleeveOpenEngine(slot_engine.PluginSlotEngine):
    def __init__(self):
        self.sub_market_slots = {}
        self._init_sub_market_slots()
        self.dry_run = True
        self.account_equity = 1000.0
        self.free_margin = 1000.0
        self.settle = "USDT"


def test_sub_market_short_stop_is_above_entry_and_target_below(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    engine = SleeveOpenEngine()

    result = asyncio.run(engine._open_sub_market_slot(
        "BTC/USDT:USDT", {"price": 100.0, "score": 80.0}, _cfg()))

    assert result["status"] == "ok"
    slot = engine.sub_market_slots[11]
    assert slot["sl_price"] == 102.0
    assert slot["tp_price"] == 96.0


def test_manage_repairs_long_style_levels_and_closes_short_on_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(slot_engine, "SUB_MARKET_STATE_FILE", tmp_path / "slots.json")
    cfg = _cfg()
    engine = FakeSleeveEngine({}, cfg)
    slot = engine.sub_market_slots[11]
    slot.update({
        "status": "open", "market": "BTC/USDT:USDT", "entry_price": 100.0,
        "size": 1.0, "contract_size": 1.0, "paper": True,
        "sl_price": 98.0, "tp_price": 104.0, "sl_pct": 0.0,
    })

    asyncio.run(engine._manage_sub_market_slots(
        {"BTC/USDT:USDT": {"price": 103.0, "score": 80.0}}, cfg))

    assert engine.closed == [(11, "SL")]
    assert slot["sl_price"] == 102.0
    assert slot["tp_price"] == 96.0
