"""SL Cluster Opportunity — liquidity / stop-cluster reaction zones.

Traders cluster stop-losses at recent swing extremes:
  * below swing lows  -> longs' stops
  * above swing highs -> shorts' stops

When price sweeps one of those extremes (taking out the stops) and then
reverses, the level becomes a reaction zone with a fresh cluster of orders.
On return to the zone, anticipate reaction in the reversal direction:

  * swept resistance (shorts stopped out above, rejected down)  -> SHORT
  * swept support   (longs stopped out below, bounced up)        -> LONG

The strategy is self-contained (OHLCV only): it scans for swing highs/lows,
confirms each as a stop-cluster via a later pierce-and-reject or repeated
touch, merges nearby levels into zones, and fires when price approaches a
zone from the correct side. Independent of the Governor; carries its own
direction and a trust rating (desirability) scaled by cluster density.

Routes through the normal safety layer (governor veto, size, leverage,
phase traffic) — only the signal origin is independent.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np
import pandas as pd

from live.strategy_api import (
    Signal,
    StrategyMeta,
    clip_proximity,
    completed,
    require_columns,
)


META = StrategyMeta(
    key="SL_CLUSTER_OPPORTUNITY",
    name="SL Cluster Opportunity",
    tier=2,
    weight=70,
    timeframe="15m",
    confirm_timeframes=("1h",),
    tp1_r=1.6,
    tp2_r=3.2,
    time_stop_min=240.0,
    win_rate=55.0,
    max_dd=15.0,
    default_enabled=True,
    description="Cluster of recent stop-loss extremes as liquidity reaction zones",
)

# ---- knobs (env-overridable) ----
LOOKBACK_BARS = int(os.getenv("SL_CLUSTER_LOOKBACK_BARS", "200"))
SWING_BARS = int(os.getenv("SL_CLUSTER_SWING_BARS", "10"))
PIERCE_PCT = float(os.getenv("SL_CLUSTER_PIERCE_PCT", "0.002"))   # 0.2% wick pierce
ZONE_PCT = float(os.getenv("SL_CLUSTER_ZONE_PCT", "0.005"))       # 0.5% zone width
MIN_TOUCHES = int(os.getenv("SL_CLUSTER_MIN_TOUCHES", "2"))
NEAR_PCT = float(os.getenv("SL_CLUSTER_NEAR_PCT", "0.003"))       # 0.3% near zone
MAX_CLUSTERS = int(os.getenv("SL_CLUSTER_MAX_CLUSTERS", "8"))
CLUSTER_TTL_BARS = int(os.getenv("SL_CLUSTER_TTL_BARS", "120"))


@dataclass
class Cluster:
    """A merged stop-cluster reaction zone."""

    center: float
    lo: float
    hi: float
    direction: str            # "short" (resistance) / "long" (support)
    touches: int
    pierces: int
    strength: float           # 0..1 density / conviction score
    last_bar: int             # index of most recent touch


def _swing_extremes(high: np.ndarray, low: np.ndarray, window: int):
    """Boolean masks: True at bars that are the window's extreme high/low."""
    n = len(high)
    high_swing = np.zeros(n, dtype=bool)
    low_swing = np.zeros(n, dtype=bool)
    if n < 2 * window + 1:
        return high_swing, low_swing
    for i in range(window, n - window):
        if high[i] == high[i - window : i + window + 1].max():
            high_swing[i] = True
        if low[i] == low[i - window : i + window + 1].min():
            low_swing[i] = True
    return high_swing, low_swing


def _build_clusters(df: pd.DataFrame) -> list[Cluster]:
    """Scan completed candles for stop-cluster reaction zones."""
    require_columns(df, ["open", "high", "low", "close", "volume"])
    done = completed(df)
    if len(done) < SWING_BARS * 2 + 10:
        return []
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    close = done["close"].to_numpy(float)
    n = len(done)

    price = float(close[-1])
    zone_width = max(price * ZONE_PCT, 1e-9)

    high_swing, low_swing = _swing_extremes(high, low, SWING_BARS)

    candidates: list[Cluster] = []

    # Resistance clusters (swing highs): shorts' stops above, rejection -> SHORT
    for i in range(n):
        if not high_swing[i]:
            continue
        center = float(high[i])
        pierces = 0
        touches = 0
        last_touch = i
        for j in range(i + 1, n):
            if high[j] > center * (1.0 + PIERCE_PCT):
                pierces += 1
            lo_j = float(low[j])
            hi_j = float(high[j])
            c_j = float(close[j])
            if abs(c_j - center) <= zone_width or lo_j <= center <= hi_j:
                touches += 1
                last_touch = j
        if touches < MIN_TOUCHES and pierces == 0:
            continue
        strength = min(1.0, (touches + pierces * 2) / 6.0)
        candidates.append(
            Cluster(
                center=center,
                lo=center - zone_width,
                hi=center + zone_width,
                direction="short",
                touches=touches,
                pierces=pierces,
                strength=strength,
                last_bar=last_touch,
            )
        )

    # Support clusters (swing lows): longs' stops below, bounce -> LONG
    for i in range(n):
        if not low_swing[i]:
            continue
        center = float(low[i])
        pierces = 0
        touches = 0
        last_touch = i
        for j in range(i + 1, n):
            if low[j] < center * (1.0 - PIERCE_PCT):
                pierces += 1
            lo_j = float(low[j])
            hi_j = float(high[j])
            c_j = float(close[j])
            if abs(c_j - center) <= zone_width or lo_j <= center <= hi_j:
                touches += 1
                last_touch = j
        if touches < MIN_TOUCHES and pierces == 0:
            continue
        strength = min(1.0, (touches + pierces * 2) / 6.0)
        candidates.append(
            Cluster(
                center=center,
                lo=center - zone_width,
                hi=center + zone_width,
                direction="long",
                touches=touches,
                pierces=pierces,
                strength=strength,
                last_bar=last_touch,
            )
        )

    # Merge nearby clusters of the same direction.
    candidates.sort(key=lambda c: -c.strength)
    merged: list[Cluster] = []
    for c in candidates:
        placed = False
        for m in merged:
            if m.direction == c.direction and abs(m.center - c.center) <= zone_width:
                m.touches += c.touches
                m.pierces += c.pierces
                m.strength = min(1.0, m.strength + c.strength * 0.5)
                m.last_bar = max(m.last_bar, c.last_bar)
                m.lo = min(m.lo, c.lo)
                m.hi = max(m.hi, c.hi)
                m.center = (m.lo + m.hi) / 2.0
                placed = True
                break
        if not placed:
            merged.append(c)

    latest = n - 1
    active = [
        c
        for c in merged
        if (latest - c.last_bar) <= CLUSTER_TTL_BARS
    ]
    active.sort(key=lambda c: -c.strength)
    return active[:MAX_CLUSTERS]


def _select_cluster(clusters: list[Cluster], price: float, side: str):
    """Best cluster price is approaching from the correct side."""
    best = None
    best_score = -1.0
    for c in clusters:
        if c.direction != side:
            continue
        dist = min(
            abs(price - c.lo),
            abs(price - c.hi),
            abs(price - c.center),
        )
        if dist > price * NEAR_PCT:
            continue
        score = c.strength * (1.0 - min(dist / (price * NEAR_PCT), 1.0))
        if score > best_score:
            best_score = score
            best = c
    return best


def _cluster_distance(cluster: Cluster, price: float) -> float:
    return min(
        abs(price - cluster.lo),
        abs(price - cluster.hi),
        abs(price - cluster.center),
    )


def _idle_cluster_proximity(clusters: list[Cluster],
                            price: float) -> tuple[float, Cluster | None]:
    """Nearest stop-cluster distance as a 0-99 readiness score.

    Returned even when no entry trigger is armed so the board's PROX column
    shows how close price is to the nearest stop cluster. Returns -100.0 when
    no cluster exists (engine "no reading" sentinel).
    """
    if not clusters or price <= 0:
        return -100.0, None
    best = min(clusters, key=lambda c: _cluster_distance(c, price))
    dist_pct = _cluster_distance(best, price) / max(price, 1e-9) * 100.0
    span_pct = max(NEAR_PCT * 100.0 * 4.0, 1e-6)
    closeness = max(0.0, 1.0 - dist_pct / span_pct)
    score = closeness * (70.0 + best.strength * 29.0)
    return clip_proximity(score), best


class SLClusterOpportunity:
    META = META

    def _frame(self, df_1m, df_5m, df_15m):
        tf = META.timeframe
        if tf == "1m" and df_1m is not None:
            return df_1m
        if tf == "5m" and df_5m is not None:
            return df_5m
        if tf == "15m" and df_15m is not None:
            return df_15m
        return df_15m if df_15m is not None else df_1m

    def evaluate(self, df_1m, df_5m, df_15m, ctx) -> Signal:
        frame = self._frame(df_1m, df_5m, df_15m)
        if frame is None or len(frame) < SWING_BARS * 2 + 10:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        price = float((ctx or {}).get("price") or 0.0) or float(
            frame["close"].iloc[-1]
        )
        clusters = _build_clusters(frame)
        if not clusters:
            return Signal(False, -100.0, "short", "", 0.0, entry_type="")
        idle_prox, _nearest = _idle_cluster_proximity(clusters, price)
        requested_side = str((ctx or {}).get("side", "") or "").strip().lower()
        sides = ([requested_side] if requested_side in ("long", "short")
                 else ["short", "long"])
        cluster = None
        for candidate_side in sides:
            picked = _select_cluster(clusters, price, candidate_side)
            if picked is not None and (
                    cluster is None or picked.strength > cluster.strength):
                cluster = picked
        if cluster is None:
            side = (requested_side if requested_side in ("long", "short")
                    else "short")
            return Signal(False, idle_prox, side, "", 0.0, entry_type="")
        dist = _cluster_distance(cluster, price)
        proximity = clip_proximity(
            50.0 + cluster.strength * 40.0
            - (dist / max(price, 1e-9)) * 1000.0
        )
        return Signal(
            trigger=True,
            proximity_pct=proximity,
            side=cluster.direction,
            sr_level=f"SL_CLUSTER {cluster.center:.4f}",
            desirability=round(cluster.strength, 4),
            entry_type="SWEEP" if cluster.pierces > 0 else "RETEST",
        )

    def vectorize(self, df_1m, shared_cache=None):
        """Replay-aligned trigger/proximity arrays over df_1m."""
        n = len(df_1m)
        trigger = np.zeros(n, dtype=bool)
        proximity = np.full(n, -100.0, dtype=float)
        if n < SWING_BARS * 2 + 10:
            return {"trigger": trigger, "proximity": proximity}
        clusters = _build_clusters(df_1m)
        if not clusters:
            return {"trigger": trigger, "proximity": proximity}
        close = df_1m["close"].to_numpy(float)
        for i in range(n):
            price = float(close[i])
            idle_prox, _nearest = _idle_cluster_proximity(clusters, price)
            proximity[i] = idle_prox
            cluster = _select_cluster(clusters, price, "short")
            if cluster is None:
                continue
            dist = _cluster_distance(cluster, price)
            if dist > price * NEAR_PCT:
                continue
            trigger[i] = True
            proximity[i] = clip_proximity(
                50.0 + cluster.strength * 40.0
                - (dist / max(price, 1e-9)) * 1000.0
            )
        return {"trigger": trigger, "proximity": proximity}
