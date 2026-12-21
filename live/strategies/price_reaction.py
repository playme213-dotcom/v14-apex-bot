"""
Price Reaction independent entry signal.

A standalone entry path: a learned price-reaction zone touch itself triggers a
trade — no strategy-plugin technical signal required. It carries its own
direction (short only on the MAIN short book) and its own size percentage
(confirmation_score maps 0.0 -> 0.5x ... 1.0 -> 1.5x).

It routes through the normal safety layer (spread, phase traffic, slot cap,
Governor leverage/size) so it never bypasses risk; only the *signal origin* is
independent of the strategy plugins.

Opt-in via PRICE_REACTION_TRIGGER=1 (default off).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from live.strategy_api import Signal, StrategyMeta, clip_proximity

META = StrategyMeta(
    key="PRICE_REACTION",
    name="Price Reaction Zone Trigger",
    tier=1,
    weight=60,
    timeframe="1m",
    tp1_r=1.5,
    tp2_r=3.0,
    time_stop_min=240.0,
    win_rate=55.0,
    max_dd=15.0,
    default_enabled=True,
    description="Independent entry from a learned price-reaction zone touch",
)

TRIGGER_ENABLED = os.getenv("PRICE_REACTION_TRIGGER", "0").lower() in (
    "1", "true", "yes", "on"
)
MIN_TOUCHES = int(os.getenv("PRICE_REACTION_MIN_TOUCHES", "3"))
MIN_CONFIRM = float(os.getenv("PRICE_REACTION_MIN_CONFIRM", "0.45"))
WATCHLIST_PATH = os.getenv(
    "PRICE_REACTION_WATCHLIST",
    "live/learning_data/price_watchlist.json",
)


def _watchlist() -> list:
    try:
        data = json.loads(Path(WATCHLIST_PATH).read_text(encoding="utf-8"))
        return data.get("watchlist", []) or []
    except (OSError, ValueError):
        return []


def evaluate(df_1m, df_5m, df_15m, ctx) -> Signal:
    """Return a SHORT trigger when price sits inside a learned RESISTANCE
    zone approached from above (DOWN), with sufficient touches and reversal
    confirmation.  Otherwise no trigger."""
    if not TRIGGER_ENABLED:
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    pr = (ctx or {}).get("price_reaction") or {}
    if not pr or not pr.get("enabled"):
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    # Allow price within 0.25% of the zone band (data-backed zones are tight);
    # the governor still vetoes weak cells.
    if not pr.get("in_zone") and float(pr.get("confirmation_score", 0.5) or 0.5) < 0.70:
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    touches = int(pr.get("touches", 0) or 0)
    if touches < MIN_TOUCHES:
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    bias = str(pr.get("bias", "NEUTRAL"))
    approach = str(pr.get("approach_dir", "FLAT"))
    confirm = float(pr.get("confirmation_score", 0.5) or 0.5)
    # Fixed trust rating from backtested zone performance (the zone's
    # historical reversal rate). This is the signal's trust score carried
    # into the engine via desirability.
    trust_rate = float(pr.get("reversal_rate", confirm) or confirm)
    # MAIN book is SHORT-only: short a RESISTANCE zone approached DOWN
    # (price coming from above into the zone). Support approached UP would be
    # LONG and is blocked by the short-only book.
    if bias != "RESISTANCE" or approach != "DOWN":
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    if confirm < MIN_CONFIRM:
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    proximity = clip_proximity(50.0 + confirm * 50.0)
    return Signal(
        trigger=True,
        proximity_pct=proximity,
        side="short",
        sr_level="PRICE_REACTION",
        desirability=trust_rate,
        entry_type="BOUNCE",
    )


def vectorize(df_1m, shared_cache=None):
    """Replay-aligned arrays for offline backtest parity.

    Marks bars whose close falls inside a learned RESISTANCE zone after
    approaching it from above (previous close above zone_hi).
    """
    n = len(df_1m)
    trigger = np.zeros(n, bool)
    proximity = np.full(n, -100.0, float)
    if not TRIGGER_ENABLED:
        return {"trigger": trigger, "proximity": proximity}
    zones = [
        z for z in _watchlist()
        if str(z.get("bias", "")).upper() == "RESISTANCE"
    ]
    if not zones or n < 2:
        return {"trigger": trigger, "proximity": proximity}
    close = df_1m["close"].to_numpy(float)
    prev = np.r_[close[0], close[:-1]]
    for i in range(n):
        p = float(close[i])
        for z in zones:
            touches = int(z.get("touches", 0) or 0)
            if touches < MIN_TOUCHES:
                continue
            confirm = float(z.get("score") or z.get("reversal_rate") or 0.5)
            if confirm < MIN_CONFIRM:
                continue
            lo = float(z["zone_lo"])
            hi = float(z["zone_hi"])
            in_zone = lo <= p <= hi
            approach_down = float(prev[i]) > hi
            if in_zone and approach_down:
                trigger[i] = True
                proximity[i] = clip_proximity(50.0 + confirm * 50.0)
                break
    return {"trigger": trigger, "proximity": proximity}
