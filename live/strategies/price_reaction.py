"""
Price Reaction independent entry signal.

A standalone entry path: a current reaction zone touched by live price itself
triggers a trade — no strategy-plugin technical signal required. The tracker
derives current zones from delta, volume, TPO and candle reaction; the learned
historical map supplies fallback levels and confirmation support. It carries
its own direction (short only on the MAIN short book) and its own size
percentage (confirmation_score maps 0.0 -> 0.5x ... 1.0 -> 1.5x).

This signal is ALWAYS active (not disableable). Risk gates (governor veto,
size, leverage, spread, phase traffic) still gate execution.

Routes through the normal safety layer so it never bypasses risk; only the
signal origin is independent of the strategy plugins.

Trust rating is FIXED per zone = the zone's historical backtested reversal
rate, carried into the engine as `desirability`.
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
    weight=100,
    timeframe="1m",
    tp1_r=1.5,
    tp2_r=3.0,
    time_stop_min=240.0,
    win_rate=55.0,
    max_dd=15.0,
    default_enabled=True,
    description="Independent entry from a learned price-reaction zone touch",
)

MIN_TOUCHES = int(os.getenv("PRICE_REACTION_MIN_TOUCHES", "3"))
MIN_CONFIRM = float(os.getenv("PRICE_REACTION_MIN_CONFIRM", "0.45"))
NEAR_ZONE_PCT = float(os.getenv("PRICE_REACTION_NEAR_ZONE_PCT", "0.0025"))
# Distance at which the idle proximity reading decays to 0% (2.5% from band).
PROXIMITY_SPAN_PCT = float(os.getenv("PRICE_REACTION_PROXIMITY_SPAN_PCT", "2.5"))
WATCHLIST_PATH = os.getenv(
    "PRICE_REACTION_WATCHLIST",
    "live/learning_data/price_watchlist.json",
)
SUMMARY_PATH = os.getenv(
    "PRICE_REACTION_SUMMARY",
    "live/learning_data/price_reaction_summary.json",
)


def _load_json(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _watchlist() -> list:
    data = _load_json(WATCHLIST_PATH)
    return data.get("watchlist", []) or []


def _summary_zones() -> list:
    """Fast-reading summary zones for the replay/vectorize path."""
    data = _load_json(SUMMARY_PATH)
    return data.get("zones", []) or []


def _zone_confirm(z: dict) -> float:
    return float(z.get("score") or z.get("reversal_rate") or 0.5)


def idle_proximity(pr: dict, price: float) -> float:
    """Distance-to-zone readiness (0-99) even when the trigger is not armed.

    Current data is the source of truth: proximity is measured against the
    live/learned zone band. Returns -100.0 when no zone band is available.
    """
    if not pr or not pr.get("enabled") or price <= 0:
        return -100.0
    if str(pr.get("source", "") or "").upper() == "NONE":
        return -100.0
    lo = float(pr.get("zone_lo") or 0.0)
    hi = float(pr.get("zone_hi") or 0.0)
    if lo <= 0 or hi <= 0 or lo > hi:
        center = float(pr.get("zone_center") or 0.0)
        if center <= 0:
            return -100.0
        lo = hi = center
    if lo <= price <= hi:
        dist_pct = 0.0
    else:
        edge = lo if price < lo else hi
        dist_pct = abs(price - edge) / max(price, 1e-9) * 100.0
    closeness = max(0.0, 1.0 - dist_pct / max(PROXIMITY_SPAN_PCT, 1e-6))
    return float(np.clip(closeness * 99.0, 0.0, 99.0))


def evaluate(df_1m, df_5m, df_15m, ctx) -> Signal:
    """Return a SHORT trigger when price sits inside a learned RESISTANCE
    zone approached from above (DOWN), with sufficient touches and reversal
    confirmation.  Otherwise no trigger.

    The signal is always evaluated; the Governor still vetoes/scales execution.
    """
    pr = (ctx or {}).get("price_reaction") or {}
    if not pr or not pr.get("enabled"):
        return Signal(False, -100.0, "short", "", 0.0, entry_type="")
    price = float((ctx or {}).get("price") or 0.0)
    idle = idle_proximity(pr, price)
    # Allow price within 0.25% of the zone band. A strong but distant learned
    # level must never trigger merely because its historical confidence is high.
    if not pr.get("in_zone"):
        zone_lo = float(pr.get("zone_lo") or 0.0)
        zone_hi = float(pr.get("zone_hi") or 0.0)
        near_zone = True
        if price > 0 and zone_lo > 0 and zone_hi > 0:
            distance = min(abs(price - zone_lo), abs(price - zone_hi)) / price
            near_zone = distance <= NEAR_ZONE_PCT
        confirm = float(pr.get("confirmation_score", 0.5) or 0.5)
        if not near_zone or confirm < 0.70:
            return Signal(False, idle, "short", "", 0.0, entry_type="")
    touches = int(pr.get("touches", 0) or 0)
    if touches < MIN_TOUCHES:
        return Signal(False, idle, "short", "", 0.0, entry_type="")
    bias = str(pr.get("bias", "NEUTRAL"))
    approach = str(pr.get("approach_dir", "FLAT"))
    confirm = float(pr.get("confirmation_score", 0.5) or 0.5)
    avg_volume_ratio = float(pr.get("avg_volume_ratio", 0.0) or 0.0)
    if bool(pr.get("breakout_risk")) and avg_volume_ratio >= 1.5:
        return Signal(False, idle, "short", "", 0.0, entry_type="")
    # Fixed trust rating from backtested zone performance (reversal rate).
    trust_rate = float(pr.get("reversal_rate", confirm) or confirm)
    # MAIN book is SHORT-only: short a RESISTANCE zone approached DOWN.
    if bias != "RESISTANCE" or approach != "DOWN":
        return Signal(False, idle, "short", "", 0.0, entry_type="")
    if confirm < MIN_CONFIRM:
        return Signal(False, idle, "short", "", 0.0, entry_type="")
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
    approaching it from above (previous close above zone_hi). Reads the
    compact summary file for fast loading.
    """
    n = len(df_1m)
    trigger = np.zeros(n, bool)
    proximity = np.full(n, -100.0, float)
    zones = [
        z for z in _summary_zones()
        if str(z.get("bias", "")).upper() == "RESISTANCE"
    ]
    if not zones or n < 2:
        return {"trigger": trigger, "proximity": proximity}
    close = df_1m["close"].to_numpy(float)
    prev = np.r_[close[0], close[:-1]]
    # Idle proximity: distance from the nearest learned zone band.
    for z in zones:
        lo = float(z.get("zone_lo") or 0.0)
        hi = float(z.get("zone_hi") or 0.0)
        if lo <= 0 or hi <= 0 or lo > hi:
            continue
        edge = np.where(close < lo, lo, np.where(close > hi, hi, close))
        dist_pct = np.abs(close - edge) / np.maximum(close, 1e-9) * 100.0
        prox = np.clip(
            np.maximum(0.0, 1.0 - dist_pct / max(PROXIMITY_SPAN_PCT, 1e-6))
            * 99.0, 0.0, 99.0)
        proximity = np.where(proximity < 0, prox, np.maximum(proximity, prox))

    # Vectorized: build a boolean mask per qualifying zone, OR them together.
    any_trigger = np.zeros(n, bool)
    for z in zones:
        touches = int(z.get("touches", 0) or 0)
        if touches < MIN_TOUCHES:
            continue
        confirm = _zone_confirm(z)
        if confirm < MIN_CONFIRM:
            continue
        lo = float(z["zone_lo"])
        hi = float(z["zone_hi"])
        in_zone = (close >= lo) & (close <= hi)
        approach_down = prev > hi
        trig = in_zone & approach_down
        if not trig.any():
            continue
        pval = clip_proximity(50.0 + confirm * 50.0)
        # First matching zone wins (zones sorted by score desc), and the
        # trigger reading replaces the idle reading on triggered bars.
        new_trig = trig & (~any_trigger)
        proximity = np.where(new_trig, pval, proximity)
        any_trigger = any_trigger | trig
    trigger = any_trigger
    return {"trigger": trigger, "proximity": proximity}
