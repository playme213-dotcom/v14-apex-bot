#!/usr/bin/env python3
"""Regression tests for long/short isolation in the paper exchange."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sim"))

from simulator import ReplayClock, SimulatedExchange, load_market  # noqa: E402


def market_slice() -> tuple[SimulatedExchange, pd.DataFrame]:
    csv = ROOT / "SOL_USDT_1m_1year.csv"
    full = load_market(str(csv))
    df = full.df.iloc[:300].copy().reset_index(drop=True)
    market = load_market(str(csv))
    market.df = df
    market.ts = df["timestamp"].to_numpy(np.int64)
    market.open = df["open"].to_numpy(float)
    market.high = df["high"].to_numpy(float)
    market.low = df["low"].to_numpy(float)
    market.close = df["close"].to_numpy(float)
    market.volume = df["volume"].to_numpy(float)
    market.decision_ts = market.ts + 60
    for tf, seconds in (("1m", 60), ("5m", 300), ("15m", 900)):
        market._build_frame(tf, seconds)
    clock = ReplayClock(float(market.ts[100]))
    exch = SimulatedExchange(df, clock, fee=0.0005, market=market)
    exch.set_bar(100, phase="close")
    return exch, df


def sides(exch: SimulatedExchange) -> dict[str, float]:
    return {p["side"]: p["contracts"] for p in exch.positions}


def test_short_exit_does_not_close_long() -> None:
    exch, _ = market_slice()
    px = exch._mark_price()
    exch.open_long(3.0, px)
    exch.pending_entry_strategy = "SHORT_STRAT"
    exch._apply_fill("sell", 2.0, px, False, "market")
    assert sides(exch) == {"long": 3.0, "short": 2.0}

    exch.pending_exit_reason = "SL"
    exch._apply_fill("buy", 2.0, px, True, "SL")
    exch.pending_exit_reason = None
    assert sides(exch) == {"long": 3.0}


def test_long_exit_does_not_close_short() -> None:
    exch, _ = market_slice()
    px = exch._mark_price()
    exch.open_long(3.0, px)
    exch.pending_entry_strategy = "SHORT_STRAT"
    exch._apply_fill("sell", 2.0, px, False, "market")

    exch.close_long(3.0, px, reason="LONG_SL")
    assert sides(exch) == {"short": 2.0}


def test_close_all_closes_both_sides_independently() -> None:
    exch, _ = market_slice()
    px = exch._mark_price()
    exch.open_long(3.0, px)
    exch.pending_entry_strategy = "SHORT_STRAT"
    exch._apply_fill("sell", 2.0, px, False, "market")

    exch.close_all_positions(px, reason="SHUTDOWN")
    assert exch.positions == []
    assert exch.lots == []


def test_position_pnl_signs_follow_each_side() -> None:
    asyncio.run(_check_position_pnl_signs())


async def _check_position_pnl_signs() -> None:
    exch, _ = market_slice()
    px = exch._mark_price()
    exch.open_long(2.0, px)
    exch.pending_entry_strategy = "SHORT_STRAT"
    exch._apply_fill("sell", 3.0, px, False, "market")

    moved_up = px * 1.01
    exch.set_tick(moved_up)
    by_side = {p["side"]: p["unrealizedPnl"] for p in await exch.fetch_positions()}
    assert by_side["long"] == pytest.approx(2.0 * (moved_up - px))
    assert by_side["short"] == pytest.approx(3.0 * (px - moved_up))
    assert by_side["long"] > 0 > by_side["short"]


if __name__ == "__main__":
    test_short_exit_does_not_close_long()
    test_long_exit_does_not_close_short()
    test_close_all_closes_both_sides_independently()
    print("long/short isolation tests passed")
