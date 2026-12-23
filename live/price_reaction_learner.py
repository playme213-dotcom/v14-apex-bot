"""
Price Reaction Learner — learns how price actually reacts at specific zones,
based on *how it got there* (approach direction, sweep vs test, velocity),
not just the level itself.

Scans historical OHLCV data, classifies every touch of a price zone into:
  BOUNCE  - price touched zone then reversed strongly
  REJECT  - price pierced zone slightly then reversed
  CONTINUE- price broke through zone and kept going
  CHOP    - price oscillated around zone, no clear direction

Outputs a watchlist of price zones with per-reaction probabilities so the
operator knows which levels to watch and what to expect when price reaches them.

Vectorized for speed on large 1m datasets.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass
class ReactionConfig:
    zone_pct: float = 0.005          # zone width as fraction of price (0.5%)
    min_touches: int = 5             # min touches before zone is "learned"
    near_zones: int = 15             # extra zones selected nearest current price
    reaction_lookback: int = 20      # bars to classify reaction after a touch
    min_reaction_pct: float = 0.003  # min move (fraction of price) for real reaction
    sweep_pct: float = 0.002         # wick must pierce this beyond zone to count as sweep
    approach_bars: int = 10          # bars to look back for approach speed
    fast_approach_atr_mult: float = 1.5
    output_file: str = "live/learning_data/price_reaction_map.json"
    watchlist_file: str = "live/learning_data/price_watchlist.json"
    reach_horizon_bars: int = 240   # forward 1m bars for next-lower reach stats
    reach_prior: float = 0.5        # Bayesian prior for reach-rate shrinkage


# ---------------------------------------------------------------------------
# Reaction types
# ---------------------------------------------------------------------------
class ReactionType:
    BOUNCE = "BOUNCE"
    REJECT = "REJECT"
    CONTINUE = "CONTINUE"
    CHOP = "CHOP"


@dataclass
class ZoneStats:
    zone_lo: float
    zone_hi: float
    zone_center: float
    touches: int = 0
    bounces: int = 0
    rejects: int = 0
    continues: int = 0
    chops: int = 0
    approach_up: int = 0
    approach_down: int = 0
    sweeps: int = 0
    avg_reaction_move_pct: float = 0.0
    last_ts: int = 0
    # delta / volume aggregates for breakout-vs-reversal filtering
    volume_ratio_sum: float = 0.0
    approach_speed_sum: float = 0.0
    avg_volume_ratio: float = 0.0
    avg_approach_speed: float = 0.0
    sweep_rate: float = 0.0
    # TPO (Time Price Opportunity): distinct hour buckets price spent at this
    # zone. More time at a level = more accepted = stronger reaction zone.
    tpo_hour_buckets: set = field(default_factory=set)
    tpo_count: int = 0
    next_lower_center: Optional[float] = None
    next_lower_lo: Optional[float] = None
    next_lower_hi: Optional[float] = None
    next_lower_touches: int = 0
    next_lower_reversal_rate: Optional[float] = None
    next_lower_reach_attempts: int = 0
    next_lower_reached: int = 0
    next_lower_reach_rate: Optional[float] = None
    next_lower_reach_horizon_bars: int = 0

    @property
    def bounce_rate(self) -> float:
        return self.bounces / max(self.touches, 1)

    @property
    def reject_rate(self) -> float:
        return self.rejects / max(self.touches, 1)

    @property
    def continue_rate(self) -> float:
        return self.continues / max(self.touches, 1)

    @property
    def chop_rate(self) -> float:
        return self.chops / max(self.touches, 1)

    @property
    def reversal_rate(self) -> float:
        return (self.bounces + self.rejects) / max(self.touches, 1)

    @property
    def total_reaction_rate(self) -> float:
        return (self.bounces + self.rejects + self.continues) / max(self.touches, 1)

    @property
    def breakout_risk(self) -> bool:
        """True if this zone behaves like a breakout/continuation level rather
        than a clean reversal zone.

        Evidence from the full-year scan:
          - Sweeps through the zone + elevated average volume -> price tends to
            keep going (reversal drops to ~50%, continue rises).
          - Very slow approach (below 0.5 ATR-normalized speed) -> weak
            rejection, price chops or continues through.
        """
        if self.touches < 5:
            return False
        if self.sweep_rate >= 0.25 and self.avg_volume_ratio >= 1.5:
            return True
        if self.avg_approach_speed < 0.5:
            return True
        return False

    @property
    def reversal_confidence(self) -> float:
        """Reversal rate discounted when the zone shows breakout/continuation
        characteristics. Clean reversal zones keep their empirical rate."""
        if self.breakout_risk:
            return self.reversal_rate * 0.5
        return self.reversal_rate

    @property
    def tpo_density(self) -> float:
        """Touches per distinct hour spent at the zone. Higher = price lingered
        more (accepted level); lower = price just passing through."""
        return self.touches / max(self.tpo_count, 1)

    @property
    def tpo_accepted(self) -> bool:
        """True if price spent meaningful time at this zone across multiple
        hour buckets (an accepted level worth respecting)."""
        return self.tpo_count >= 4

    def to_dict(self) -> dict:
        return {
            "zone_lo": round(self.zone_lo, 4),
            "zone_hi": round(self.zone_hi, 4),
            "zone_center": round(self.zone_center, 4),
            "touches": self.touches,
            "bounces": self.bounces,
            "rejects": self.rejects,
            "continues": self.continues,
            "chops": self.chops,
            "approach_up": self.approach_up,
            "approach_down": self.approach_down,
            "sweeps": self.sweeps,
            "avg_volume_ratio": round(self.avg_volume_ratio, 4),
            "avg_approach_speed": round(self.avg_approach_speed, 4),
            "sweep_rate": round(self.sweep_rate, 4),
            "breakout_risk": bool(self.breakout_risk),
            "reversal_confidence": round(self.reversal_confidence, 4),
            "tpo_count": self.tpo_count,
            "tpo_density": round(self.tpo_density, 2),
            "tpo_accepted": bool(self.tpo_accepted),
            "bounce_rate": round(self.bounce_rate, 4),
            "reject_rate": round(self.reject_rate, 4),
            "continue_rate": round(self.continue_rate, 4),
            "chop_rate": round(self.chop_rate, 4),
            "reversal_rate": round(self.reversal_rate, 4),
            "total_reaction_rate": round(self.total_reaction_rate, 4),
            "avg_reaction_move_pct": round(self.avg_reaction_move_pct, 4),
            "last_ts": self.last_ts,
            "next_lower_center": (round(self.next_lower_center, 4)
                                  if self.next_lower_center is not None else None),
            "next_lower_lo": (round(self.next_lower_lo, 4)
                              if self.next_lower_lo is not None else None),
            "next_lower_hi": (round(self.next_lower_hi, 4)
                              if self.next_lower_hi is not None else None),
            "next_lower_touches": self.next_lower_touches,
            "next_lower_reversal_rate": (
                round(self.next_lower_reversal_rate, 4)
                if self.next_lower_reversal_rate is not None else None),
            "next_lower_reach_attempts": self.next_lower_reach_attempts,
            "next_lower_reached": self.next_lower_reached,
            "next_lower_reach_rate": (
                round(self.next_lower_reach_rate, 4)
                if self.next_lower_reach_rate is not None else None),
            "next_lower_reach_horizon_bars": self.next_lower_reach_horizon_bars,
        }


# ---------------------------------------------------------------------------
# Core learner (vectorized)
# ---------------------------------------------------------------------------
class PriceReactionLearner:
    def __init__(self, config: Optional[ReactionConfig] = None):
        self.cfg = config or ReactionConfig()
        self.zones: Dict[str, ZoneStats] = {}
        self.events: List[dict] = []
        self.last_price: Optional[float] = None

    def _price_to_zone(self, price: float) -> Tuple[float, float, float]:
        width = price * self.cfg.zone_pct
        center = round(price / width) * width
        lo = center - width / 2
        hi = center + width / 2
        return lo, hi, center

    def _atr(self, df: pd.DataFrame, period: int = 14) -> pd.Series:
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        close = df["close"].astype(float)
        prev_close = close.shift(1)
        tr = np.maximum(high - low,
                        np.maximum(np.abs(high - prev_close),
                                   np.abs(low - prev_close)))
        return tr.rolling(period).mean()

    def _annotate_next_lower_zones(
        self,
        zone_map: Dict[str, ZoneStats],
        low: np.ndarray,
        zone_bar_indices: Dict[str, List[int]],
        n: int,
    ) -> None:
        """Attach the nearest distinct lower learned reaction to each zone.

        A zone only qualifies when its upper edge is below the current zone's
        lower edge. That excludes the overlapping duplicate bands produced by
        price-proportional zone widths. Reach probability is empirical: among
        past touches with a complete forward window, how often did the low
        reach the target zone's upper edge?
        """
        horizon = max(1, int(self.cfg.reach_horizon_bars))
        learned = sorted(
            (zs for zs in zone_map.values()
             if zs.touches >= self.cfg.min_touches),
            key=lambda zs: zs.zone_center,
        )
        by_key = {f"{zs.zone_center:.4f}": key for key, zs in zone_map.items()}
        for pos, current in enumerate(learned):
            target: Optional[ZoneStats] = None
            for candidate in reversed(learned[:pos]):
                if (candidate.zone_center < current.zone_center
                        and candidate.zone_hi < current.zone_lo):
                    target = candidate
                    break
            if target is None:
                continue

            current.next_lower_center = target.zone_center
            current.next_lower_lo = target.zone_lo
            current.next_lower_hi = target.zone_hi
            current.next_lower_touches = target.touches
            current.next_lower_reversal_rate = target.reversal_rate
            current.next_lower_reach_horizon_bars = horizon

            key = by_key.get(f"{current.zone_center:.4f}", "")
            indices = [i for i in zone_bar_indices.get(key, [])
                       if i + horizon < n]
            current.next_lower_reach_attempts = len(indices)
            if not indices:
                current.next_lower_reach_rate = None
                continue
            reached = sum(
                1 for i in indices
                if float(low[i + 1:i + horizon + 1].min()) <= target.zone_hi
            )
            current.next_lower_reached = reached
            prior = max(0.0, float(self.cfg.reach_prior))
            current.next_lower_reach_rate = (
                (reached + prior) / (len(indices) + 2.0 * prior)
            )

    def _cluster_zones(
        self,
        zone_map: Dict[str, ZoneStats],
        zone_bar_indices: Dict[str, List[int]],
    ) -> Tuple[Dict[str, ZoneStats], Dict[str, List[int]]]:
        """Merge overlapping / near-duplicate zones into one representative level.

        The 0.5% price-proportional width produces many adjacent duplicate
        bands around a single price (e.g. $58.93, $58.94, $58.95 ...). Zones
        whose price ranges overlap the representative level directly are the
        same local level, so each cluster is represented by its strongest zone
        (most touches, then highest reversal rate) while aggregating
        touch/reaction counts across the whole cluster to preserve evidence.
        Chaining is bounded to the representative zone's range so a cluster
        cannot swallow unrelated levels across the price range.
        Returns the clustered map keyed by the representative center plus a
        bar-index lookup keyed by the same representative keys.
        """
        items = sorted(
            ((f"{zs.zone_center:.4f}", zs) for zs in zone_map.values()),
            key=lambda kv: kv[1].zone_center,
        )
        if not items:
            return {}, {}
        clusters: List[List[Tuple[str, ZoneStats]]] = []
        current: List[Tuple[str, ZoneStats]] = [items[0]]
        # Representative = strongest zone in the cluster; overlap is checked
        # against it directly (not a running max) to bound chaining.
        rep: Tuple[str, ZoneStats] = items[0]
        for key, zs in items[1:]:
            if zs.zone_lo <= rep[1].zone_hi:
                current.append((key, zs))
                if (zs.touches, zs.reversal_rate) > (
                        rep[1].touches, rep[1].reversal_rate):
                    rep = (key, zs)
            else:
                clusters.append(current)
                current = [(key, zs)]
                rep = (key, zs)
        clusters.append(current)

        clustered: Dict[str, ZoneStats] = {}
        clustered_indices: Dict[str, List[int]] = {}
        for group in clusters:
            rep_key, rep_zs = max(
                group, key=lambda kv: (kv[1].touches, kv[1].reversal_rate))
            merged = ZoneStats(
                zone_lo=rep_zs.zone_lo,
                zone_hi=rep_zs.zone_hi,
                zone_center=rep_zs.zone_center,
                touches=sum(z.touches for _, z in group),
                bounces=sum(z.bounces for _, z in group),
                rejects=sum(z.rejects for _, z in group),
                continues=sum(z.continues for _, z in group),
                chops=sum(z.chops for _, z in group),
                approach_up=sum(z.approach_up for _, z in group),
                approach_down=sum(z.approach_down for _, z in group),
                sweeps=sum(z.sweeps for _, z in group),
                last_ts=max(z.last_ts for _, z in group),
            )
            total = max(merged.touches, 1)
            merged.avg_reaction_move_pct = (
                sum(z.avg_reaction_move_pct * z.touches for _, z in group)
                / total)
            merged.avg_volume_ratio = (
                sum(z.avg_volume_ratio * z.touches for _, z in group)
                / total)
            merged.avg_approach_speed = (
                sum(z.avg_approach_speed * z.touches for _, z in group)
                / total)
            merged.sweep_rate = merged.sweeps / max(merged.touches, 1)
            merged.tpo_hour_buckets = set().union(
                *(z.tpo_hour_buckets for _, z in group))
            merged.tpo_count = len(merged.tpo_hour_buckets)
            clustered[rep_key] = merged
            clustered_indices[rep_key] = zone_bar_indices.get(rep_key, [])
        return clustered, clustered_indices

    def scan(self, df: pd.DataFrame, market: str = "SOL/USDT") -> dict:
        """Vectorized scan of OHLCV data building the reaction map."""
        df = df.copy().reset_index(drop=True)
        n = len(df)
        if n < self.cfg.reaction_lookback + self.cfg.approach_bars + 5:
            return {"error": "insufficient data", "rows": n}

        close = df["close"].astype(float).to_numpy()
        self.last_price = float(close[-1])
        high = df["high"].astype(float).to_numpy()
        low = df["low"].astype(float).to_numpy()
        volume = df["volume"].astype(float)
        ts = df["timestamp"].to_numpy() if "timestamp" in df.columns else np.arange(n)

        atr = self._atr(df).to_numpy()
        avg_vol = volume.rolling(20, min_periods=1).mean().to_numpy()
        volume = volume.to_numpy()

        # Zone assignment for every bar
        widths = close * self.cfg.zone_pct
        centers = np.round(close / widths) * widths
        z_lo = centers - widths / 2
        z_hi = centers + widths / 2

        # Approach direction: compare current close to close N bars ago
        approach_start = np.roll(close, self.cfg.approach_bars)
        approach_start[:self.cfg.approach_bars] = close[:self.cfg.approach_bars]
        price_change = close - approach_start
        approach_dir = np.where(price_change > 0, "UP",
                                np.where(price_change < 0, "DOWN", "FLAT"))

        # Approach speed (ATR-normalized)
        atr_safe = np.where(atr > 0, atr, close * 0.01)
        approach_speed = np.abs(price_change) / atr_safe

        # Sweep detection
        sweep_thr = close * self.cfg.sweep_pct
        is_sweep = np.zeros(n, dtype=bool)
        up_mask = approach_dir == "UP"
        down_mask = approach_dir == "DOWN"
        is_sweep[up_mask] = high[up_mask] > z_hi[up_mask] + sweep_thr[up_mask]
        is_sweep[down_mask] = low[down_mask] < z_lo[down_mask] - sweep_thr[down_mask]

        vol_ratio = volume / np.maximum(avg_vol, 1e-9)

        # Forward reaction classification (vectorized)
        # Pre-compute rolling max/min over forward lookback window
        reactions = np.full(n, ReactionType.CHOP, dtype=object)
        move_pcts = np.zeros(n)
        bars_to_rxn = np.zeros(n, dtype=int)

        min_move = close * self.cfg.min_reaction_pct

        for i in range(self.cfg.approach_bars, n - self.cfg.reaction_lookback):
            ep = close[i]
            ad = approach_dir[i]
            look_end = min(i + self.cfg.reaction_lookback, n)

            if ad == "UP":
                future_close = close[i + 1:look_end]
                up_move = (future_close - ep) / ep
                down_move = (ep - future_close) / ep
                best_up_idx = int(np.argmax(up_move)) if len(up_move) else -1
                best_down_idx = int(np.argmax(down_move)) if len(down_move) else -1
                best_up = float(up_move[best_up_idx]) if best_up_idx >= 0 else 0.0
                best_down = float(down_move[best_down_idx]) if best_down_idx >= 0 else 0.0
                if best_up >= self.cfg.min_reaction_pct and best_up > best_down:
                    reactions[i] = ReactionType.BOUNCE
                    move_pcts[i] = best_up
                    bars_to_rxn[i] = best_up_idx + 1
                elif best_down >= self.cfg.min_reaction_pct:
                    reactions[i] = ReactionType.CONTINUE
                    move_pcts[i] = -best_down
                    bars_to_rxn[i] = best_down_idx + 1
                else:
                    # Check reject: slight pierce below then up
                    future_low = low[i + 1:look_end]
                    min_low = float(future_low.min()) if len(future_low) else ep
                    if (ep - min_low) / ep <= self.cfg.sweep_pct * 2 and best_up > 0:
                        reactions[i] = ReactionType.REJECT
                        move_pcts[i] = best_up
                        bars_to_rxn[i] = best_up_idx + 1 if best_up_idx >= 0 else 0
                    else:
                        reactions[i] = ReactionType.CHOP
            elif ad == "DOWN":
                future_close = close[i + 1:look_end]
                down_move = (ep - future_close) / ep
                up_move = (future_close - ep) / ep
                best_down_idx = int(np.argmax(down_move)) if len(down_move) else -1
                best_up_idx = int(np.argmax(up_move)) if len(up_move) else -1
                best_down = float(down_move[best_down_idx]) if best_down_idx >= 0 else 0.0
                best_up = float(up_move[best_up_idx]) if best_up_idx >= 0 else 0.0
                if best_down >= self.cfg.min_reaction_pct and best_down > best_up:
                    reactions[i] = ReactionType.BOUNCE
                    move_pcts[i] = best_down
                    bars_to_rxn[i] = best_down_idx + 1
                elif best_up >= self.cfg.min_reaction_pct:
                    reactions[i] = ReactionType.CONTINUE
                    move_pcts[i] = best_up
                    bars_to_rxn[i] = best_up_idx + 1
                else:
                    future_high = high[i + 1:look_end]
                    max_high = float(future_high.max()) if len(future_high) else ep
                    if (max_high - ep) / ep <= self.cfg.sweep_pct * 2 and best_down > 0:
                        reactions[i] = ReactionType.REJECT
                        move_pcts[i] = best_down
                        bars_to_rxn[i] = best_down_idx + 1 if best_down_idx >= 0 else 0
                    else:
                        reactions[i] = ReactionType.CHOP
            else:
                future_close = close[i + 1:look_end]
                best_move = float(np.max(np.abs(future_close - ep) / ep)) if len(future_close) else 0.0
                if best_move >= self.cfg.min_reaction_pct:
                    reactions[i] = ReactionType.CONTINUE
                    move_pcts[i] = best_move
                else:
                    reactions[i] = ReactionType.CHOP

        # Build zone stats from all events
        zone_map: Dict[str, ZoneStats] = {}
        zone_bar_indices: Dict[str, List[int]] = {}
        zone_tpo_buckets: Dict[str, set] = {}
        events: List[dict] = []
        touches = 0

        for i in range(self.cfg.approach_bars, n - self.cfg.reaction_lookback):
            center = float(centers[i])
            key = f"{center:.4f}"
            zs = zone_map.get(key)
            if zs is None:
                zs = ZoneStats(
                    zone_lo=float(z_lo[i]),
                    zone_hi=float(z_hi[i]),
                    zone_center=center,
                )
                zone_map[key] = zs
            zone_bar_indices.setdefault(key, []).append(i)
            zone_tpo_buckets.setdefault(key, set()).add(int(ts[i]) // 3600)

            rxn = reactions[i]
            zs.touches += 1
            zs.last_ts = int(ts[i])
            if approach_dir[i] == "UP":
                zs.approach_up += 1
            elif approach_dir[i] == "DOWN":
                zs.approach_down += 1
            if is_sweep[i]:
                zs.sweeps += 1
            zs.volume_ratio_sum += float(vol_ratio[i])
            zs.approach_speed_sum += float(approach_speed[i])
            if rxn == ReactionType.BOUNCE:
                zs.bounces += 1
            elif rxn == ReactionType.REJECT:
                zs.rejects += 1
            elif rxn == ReactionType.CONTINUE:
                zs.continues += 1
            else:
                zs.chops += 1
            zs.avg_reaction_move_pct = (
                (zs.avg_reaction_move_pct * (zs.touches - 1) + float(move_pcts[i]))
                / zs.touches)

            events.append({
                "zone_center": center,
                "zone_lo": float(z_lo[i]),
                "zone_hi": float(z_hi[i]),
                "touch_price": float(close[i]),
                "touch_ts": int(ts[i]),
                "approach_dir": approach_dir[i],
                "approach_speed": round(float(approach_speed[i]), 3),
                "is_sweep": bool(is_sweep[i]),
                "volume_ratio": round(float(vol_ratio[i]), 2),
                "reaction": rxn,
                "reaction_move_pct": round(float(move_pcts[i]), 4),
                "bars_to_reaction": int(bars_to_rxn[i]),
            })
            touches += 1

        # Finalize per-zone delta/volume/TPO aggregates on the unclustered
        # map BEFORE clustering, so the cluster merge can aggregate from
        # finalized member values.
        for key, zs in zone_map.items():
            t = max(zs.touches, 1)
            zs.avg_volume_ratio = zs.volume_ratio_sum / t
            zs.avg_approach_speed = zs.approach_speed_sum / t
            zs.sweep_rate = zs.sweeps / t
            zs.tpo_hour_buckets = zone_tpo_buckets.get(key, set())
            zs.tpo_count = len(zs.tpo_hour_buckets)

        # Cluster overlapping / near-duplicate bands into distinct levels so
        # the next-lower target is a real level, not the adjacent duplicate.
        clustered, cluster_indices = self._cluster_zones(
            zone_map, zone_bar_indices)
        self._annotate_next_lower_zones(
            clustered, low, cluster_indices, n)
        self.zones = clustered
        self.events = events

        learned = {k: zs.to_dict() for k, zs in clustered.items()
                   if zs.touches >= self.cfg.min_touches}

        return {
            "market": market,
            "config": asdict(self.cfg),
            "total_touches": touches,
            "zones_scanned": len(zone_map),
            "zones_learned": len(learned),
            "zones": learned,
        }

    def watchlist(self, min_reversal: float = 0.55,
                  min_touches: Optional[int] = None,
                  top_n: int = 30,
                  current_price: Optional[float] = None,
                  near_n: Optional[int] = None) -> List[dict]:
        """Return top-scoring zones plus zones nearest the current price.

        A global top-N list can contain only old high-price zones after price
        moves into a new range. The nearest-zone selection keeps the live
        watchlist useful at the current market price without dropping the
        strongest historical zones.
        """
        mt = min_touches or self.cfg.min_touches
        if near_n is None:
            near_n = self.cfg.near_zones
        if current_price is None:
            current_price = self.last_price
        cands = []
        for zs in self.zones.values():
            if zs.touches < mt:
                continue
            conf = min(1.0, zs.touches / 20.0)
            score = zs.reversal_rate * conf
            cands.append({
                "zone_lo": zs.zone_lo,
                "zone_hi": zs.zone_hi,
                "zone_center": zs.zone_center,
                "touches": zs.touches,
                "reversal_rate": zs.reversal_rate,
                "bounce_rate": zs.bounce_rate,
                "reject_rate": zs.reject_rate,
                "continue_rate": zs.continue_rate,
                "chop_rate": zs.chop_rate,
                "approach_up": zs.approach_up,
                "approach_down": zs.approach_down,
                "sweeps": zs.sweeps,
                "avg_volume_ratio": zs.avg_volume_ratio,
                "avg_approach_speed": zs.avg_approach_speed,
                "sweep_rate": zs.sweep_rate,
                "breakout_risk": bool(zs.breakout_risk),
                "reversal_confidence": round(zs.reversal_confidence, 4),
                "tpo_count": zs.tpo_count,
                "tpo_density": round(zs.tpo_density, 2),
                "tpo_accepted": bool(zs.tpo_accepted),
                "avg_reaction_move_pct": zs.avg_reaction_move_pct,
                "next_lower_center": zs.next_lower_center,
                "next_lower_lo": zs.next_lower_lo,
                "next_lower_hi": zs.next_lower_hi,
                "next_lower_touches": zs.next_lower_touches,
                "next_lower_reversal_rate": zs.next_lower_reversal_rate,
                "next_lower_reach_attempts": zs.next_lower_reach_attempts,
                "next_lower_reached": zs.next_lower_reached,
                "next_lower_reach_rate": zs.next_lower_reach_rate,
                "next_lower_reach_horizon_bars": zs.next_lower_reach_horizon_bars,
                "score": round(score, 4),
                "bias": "SUPPORT" if zs.approach_up >= zs.approach_down else "RESISTANCE",
            })
        cands.sort(key=lambda x: -x["score"])
        ranked = cands[:max(0, top_n)]
        if not current_price or current_price <= 0 or near_n <= 0:
            return ranked

        nearest = sorted(
            cands,
            key=lambda x: (abs(x["zone_center"] - current_price),
                           x["zone_center"]),
        )[:max(0, near_n)]
        selected = []
        seen = set()
        for zone in ranked + nearest:
            key = round(float(zone["zone_center"]), 6)
            if key in seen:
                continue
            seen.add(key)
            selected.append(zone)
        return selected

    def save(self, path: Optional[str] = None) -> str:
        path = path or self.cfg.output_file
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "config": asdict(self.cfg),
            "zones": {k: zs.to_dict() for k, zs in self.zones.items()},
            "events": self.events,
        }
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return str(p)

    def save_watchlist(self, path: Optional[str] = None,
                       min_reversal: float = 0.55,
                       top_n: int = 30,
                       current_price: Optional[float] = None,
                       near_n: Optional[int] = None) -> str:
        path = path or self.cfg.watchlist_file
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if near_n is None:
            near_n = self.cfg.near_zones
        if current_price is None:
            current_price = self.last_price
        wl = self.watchlist(
            min_reversal=min_reversal,
            top_n=top_n,
            current_price=current_price,
            near_n=near_n,
        )
        p.write_text(json.dumps({
            "market": "SOL/USDT",
            "min_reversal": min_reversal,
            "top_n": top_n,
            "current_price": current_price,
            "near_n": near_n,
            "watchlist": wl,
        }, indent=2), encoding="utf-8")
        return str(p)



    def save_summary(self, path: Optional[str] = None,
                     min_reversal: float = 0.55,
                     top_n: int = 30,
                     current_price: Optional[float] = None,
                     near_n: Optional[int] = None) -> str:
        """Write a compact summary file for fast reading by the live bot.

        Runtime fields include the fixed zone trust rating plus the nearest
        distinct lower reaction and its empirical forward reach rate. Small and
        stable so the tracker and strategy load it quickly each scan cycle
        instead of parsing the full map.
        """
        path = path or str(Path(self.cfg.watchlist_file).with_name(
            "price_reaction_summary.json"))
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if near_n is None:
            near_n = self.cfg.near_zones
        if current_price is None:
            current_price = self.last_price
        wl = self.watchlist(
            min_reversal=min_reversal,
            top_n=top_n,
            current_price=current_price,
            near_n=near_n,
        )
        summary = {
            "market": "SOL/USDT",
            "min_reversal": min_reversal,
            "top_n": top_n,
            "current_price": current_price,
            "near_n": near_n,
            "generated_at": __import__("time").time(),
            "zones": [
                {
                    "zone_center": z["zone_center"],
                    "zone_lo": z["zone_lo"],
                    "zone_hi": z["zone_hi"],
                    "bias": z["bias"],
                    "reversal_rate": z["reversal_rate"],
                    "bounce_rate": z["bounce_rate"],
                    "reject_rate": z["reject_rate"],
                    "continue_rate": z["continue_rate"],
                    "chop_rate": z["chop_rate"],
                    "approach_up": z["approach_up"],
                    "approach_down": z["approach_down"],
                    "sweeps": z["sweeps"],
                    "touches": z["touches"],
                    "avg_volume_ratio": z.get("avg_volume_ratio", 0.0),
                    "avg_approach_speed": z.get("avg_approach_speed", 0.0),
                    "sweep_rate": z.get("sweep_rate", 0.0),
                    "breakout_risk": bool(z.get("breakout_risk", False)),
                    "reversal_confidence": z.get("reversal_confidence", 0.0),
                    "tpo_count": z.get("tpo_count", 0),
                    "tpo_density": z.get("tpo_density", 0.0),
                    "tpo_accepted": bool(z.get("tpo_accepted", False)),
                    "next_lower_center": z.get("next_lower_center"),
                    "next_lower_lo": z.get("next_lower_lo"),
                    "next_lower_hi": z.get("next_lower_hi"),
                    "next_lower_touches": z.get("next_lower_touches", 0),
                    "next_lower_reversal_rate": z.get("next_lower_reversal_rate"),
                    "next_lower_reach_attempts": z.get("next_lower_reach_attempts", 0),
                    "next_lower_reached": z.get("next_lower_reached", 0),
                    "next_lower_reach_rate": z.get("next_lower_reach_rate"),
                    "next_lower_reach_horizon_bars": z.get(
                        "next_lower_reach_horizon_bars", 0),
                    "score": z["score"],
                }
                for z in wl
            ],
        }
        p.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return str(p)


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    col_map = {}
    for c in df.columns:
        lc = c.lower().strip()
        if lc in ("time", "date"):
            col_map[c] = "datetime"
        elif lc in ("open",):
            col_map[c] = "open"
        elif lc in ("high",):
            col_map[c] = "high"
        elif lc in ("low",):
            col_map[c] = "low"
        elif lc in ("close",):
            col_map[c] = "close"
        elif lc in ("volume",):
            col_map[c] = "volume"
    df = df.rename(columns=col_map)
    if "timestamp" in df.columns:
        df["timestamp"] = df["timestamp"].astype(np.int64)
    if "datetime" in df.columns:
        df["datetime"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
    elif "timestamp" in df.columns:
        df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = df[c].astype(float)
    df = df.sort_values("timestamp" if "timestamp" in df.columns else "datetime").reset_index(drop=True)
    return df


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Price Reaction Learner")
    ap.add_argument("--csv", default="SOL_USDT_1m_1year.csv",
                    help="OHLCV CSV file to scan")
    ap.add_argument("--market", default="SOL/USDT:USDT")
    ap.add_argument("--zone-pct", type=float, default=0.005,
                    help="Zone width as fraction of price (default 0.005 = 0.5%)")
    ap.add_argument("--min-touches", type=int, default=5,
                    help="Minimum touches for a zone to be learned")
    ap.add_argument("--output", default="live/learning_data/price_reaction_map.json")
    ap.add_argument("--watchlist", default="live/learning_data/price_watchlist.json")
    ap.add_argument("--summary", default="live/learning_data/price_reaction_summary.json")
    ap.add_argument("--top-n", type=int, default=30)
    ap.add_argument("--near-n", type=int, default=15,
                    help="Extra zones selected nearest the latest price")
    ap.add_argument("--reach-horizon-bars", type=int, default=240,
                    help="Forward bars used to estimate next-lower reach chance")
    args = ap.parse_args()

    print(f"[PriceReaction] Loading {args.csv} ...")
    df = load_csv(args.csv)
    print(f"[PriceReaction] Loaded {len(df)} rows from {df['datetime'].iloc[0]} to {df['datetime'].iloc[-1]}")

    cfg = ReactionConfig(
        zone_pct=args.zone_pct,
        min_touches=args.min_touches,
        near_zones=max(0, args.near_n),
        reach_horizon_bars=max(1, args.reach_horizon_bars),
        output_file=args.output,
        watchlist_file=args.watchlist,
    )
    learner = PriceReactionLearner(cfg)
    summary = learner.scan(df, market=args.market)
    print(f"[PriceReaction] Scanned: {summary['total_touches']} touches, "
          f"{summary['zones_scanned']} zones, {summary['zones_learned']} learned")

    learner.save(args.output)
    learner.save_watchlist(args.watchlist, top_n=args.top_n,
                           near_n=args.near_n)
    learner.save_summary(args.summary, top_n=args.top_n,
                         near_n=args.near_n)
    print(f"[PriceReaction] Saved map -> {args.output}")
    print(f"[PriceReaction] Saved watchlist -> {args.watchlist}")
    print(f"[PriceReaction] Saved summary -> {args.summary}")

    wl = learner.watchlist(top_n=args.top_n, near_n=args.near_n)
    print(f"\n[PriceReaction] {len(wl)} zones to watch "
          f"(latest price ${learner.last_price:.2f}, nearest {args.near_n} included):")
    print(f"{'Center':>10} {'Lo':>10} {'Hi':>10} {'Tch':>4} {'Rev%':>6} {'Bnc%':>6} {'Rej%':>6} {'Con%':>6} {'Bias':>10}")
    for z in wl:
        print(f"{z['zone_center']:>10.2f} {z['zone_lo']:>10.2f} {z['zone_hi']:>10.2f} "
              f"{z['touches']:>4} {z['reversal_rate']*100:>5.1f}% "
              f"{z['bounce_rate']*100:>5.1f}% {z['reject_rate']*100:>5.1f}% "
              f"{z['continue_rate']*100:>5.1f}% {z['bias']:>10}")


if __name__ == "__main__":
    main()
