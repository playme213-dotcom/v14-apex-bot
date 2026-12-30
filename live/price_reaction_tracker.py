"""
Realtime Price Reaction Tracker — loads the historical price reaction watchlist
and provides live zone context as an entry filter / confirmation.

Tracks recent price in memory to determine approach direction (UP/DOWN) and
matches the current price against learned zones. Returns a confirmation score
(0.0–1.0) that scales entry size: strong reversal zones boost size, strong
continuation zones shrink it, unknown zones are neutral.

Also records live reactions as price moves through zones for online learning
(append-only JSONL beside the watchlist).
"""
from __future__ import annotations

import json
import math
import os
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Deque, Dict, List, Optional

import numpy as np

from live.live_sr_detector import LiveSRConfig, LiveSRDetector


@dataclass
class ZoneContext:
    zone_center: float
    zone_lo: float
    zone_hi: float
    touches: int
    reversal_rate: float
    bounce_rate: float
    reject_rate: float
    continue_rate: float
    chop_rate: float
    approach_up: int
    approach_down: int
    sweeps: int
    bias: str              # "SUPPORT" / "RESISTANCE" / "NEUTRAL"
    in_zone: bool          # current price inside this zone
    approach_dir: str      # "UP" / "DOWN" / "FLAT"
    confirmation_score: float   # 0.0 (continue) .. 1.0 (strong reversal)
    # delta / volume / TPO aggregates (price reaction relation)
    avg_volume_ratio: float = 0.0
    avg_approach_speed: float = 0.0
    sweep_rate: float = 0.0
    breakout_risk: bool = False          # zone behaves like breakout/continuation
    reversal_confidence: float = 0.5     # reversal rate discounted for breakout risk
    tpo_count: int = 0                   # distinct hour buckets spent at zone
    tpo_density: float = 0.0             # touches per hour bucket
    tpo_accepted: bool = False           # price lingered across multiple hours
    next_lower_center: Optional[float] = None
    next_lower_lo: Optional[float] = None
    next_lower_hi: Optional[float] = None
    next_lower_touches: int = 0
    next_lower_reversal_rate: Optional[float] = None
    next_lower_reach_attempts: int = 0
    next_lower_reached: int = 0
    next_lower_reach_probability: Optional[float] = None
    next_lower_reach_horizon_bars: int = 0
    next_lower_distance_pct: Optional[float] = None
    bottom_candidate: bool = False
    bottom_confidence: Optional[float] = None
    source: str = "LEARNED"       # LIVE / LIVE+LEARNED / LEARNED / NONE
    live_score: float = 0.0
    delta_balance: float = 0.0
    live_zone_count: int = 0
    # Learned vs current-data comparison: current data is the source of truth.
    # current_confirms_learned is True only when a live/current zone exists at
    # or near the price AND it agrees with the learned zone on bias/direction,
    # so the operator can see whether today's price action supports the level.
    current_confirms_learned: bool = False
    live_zone_bias: str = "NEUTRAL"
    live_zone_center: Optional[float] = None
    learned_zone_bias: str = "NEUTRAL"
    learned_zone_center: Optional[float] = None


class PriceReactionTracker:
    def __init__(
        self,
        watchlist_path: Optional[str] = None,
        reaction_log_path: Optional[str] = None,
        price_history_len: int = 60,
        zone_pct: float = 0.005,
    ):
        self.watchlist_path = watchlist_path or os.getenv(
            "PRICE_REACTION_WATCHLIST",
            "live/learning_data/price_watchlist.json",
        )
        self.summary_path = os.getenv(
            "PRICE_REACTION_SUMMARY",
            "live/learning_data/price_reaction_summary.json",
        )
        self.reaction_log_path = reaction_log_path or os.getenv(
            "PRICE_REACTION_LOG",
            "live/learning_data/live_reactions.jsonl",
        )
        self.zone_pct = zone_pct
        self.price_history: Deque[tuple[float, float]] = deque(
            maxlen=price_history_len
        )
        self.zones: List[dict] = []
        self.live_zones: List[dict] = []
        self._by_center: Dict[float, dict] = {}
        self._live_signature: Optional[tuple] = None
        self._live_sr_enabled = os.getenv(
            "PRICE_REACTION_LIVE_SR", "1").lower() in (
                "1", "true", "yes", "on")
        try:
            live_min_score = float(os.getenv(
                "PRICE_REACTION_LIVE_MIN_SCORE", "0.45"))
        except ValueError:
            live_min_score = 0.45
        self.min_live_zone_score = max(0.0, min(1.0, live_min_score))
        self._live_detector = LiveSRDetector(LiveSRConfig(
            min_score=self.min_live_zone_score))
        # Fixed-trust, always-active independent signal. It cannot be turned
        # off by the strategy menu or a stale environment toggle.
        self.enabled = True
        self.min_reversal_for_confirm = float(
            os.getenv("PRICE_REACTION_MIN_REVERSAL", "0.50")
        )
        self._load_watchlist()
        self._reaction_log = Path(self.reaction_log_path)
        self._reaction_log.parent.mkdir(parents=True, exist_ok=True)
        self._watchlist_mtimes: Dict[str, tuple[int, int]] = {}
        self._reload_watchlist_if_stale()

    # ------------------------------------------------------------------ load
    def _load_watchlist(self) -> None:
        """Merge the fast summary and full watchlist into one zone set.

        The summary is capped for quick reads and may not cover a newly reached
        lower price range.  Loading it alone made the live signal blind even
        though the watchlist already held a nearby learned reaction zone.
        """
        merged: Dict[float, dict] = {}
        for path in self._learning_paths():
            p = Path(path)
            if not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                zones = data.get("zones") or data.get("watchlist", [])
            except (OSError, ValueError, AttributeError):
                continue
            for zone in zones:
                if not isinstance(zone, dict) or "zone_center" not in zone:
                    continue
                try:
                    center = round(float(zone["zone_center"]), 6)
                except (TypeError, ValueError):
                    continue
                # Load the compact summary first, then full watchlist sources.
                # A duplicate level is merged so fresh watchlist values win
                # while fields omitted by the watchlist keep summary context.
                if center in merged:
                    merged[center].update(zone)
                else:
                    merged[center] = dict(zone)
        self.zones = sorted(
            merged.values(), key=lambda z: float(z.get("zone_center", 0.0)))
        self._by_center = {
            float(z["zone_center"]): z for z in self.zones
            if "zone_center" in z
        }

    def reload(self) -> None:
        """Reload watchlist from disk (call periodically to pick up new scans)."""
        self._load_watchlist()
        self._watchlist_mtimes = self._current_learning_mtimes()

    def update_market(self, df, current_price: float = 0.0) -> int:
        """Recalculate live S/R zones from the latest completed candles.

        Cached by candle and price values so repeated calls while one candle is
        forming do not rebuild the detector for every strategy/context read.
        """
        if not self._live_sr_enabled or df is None or len(df) == 0:
            self.live_zones = []
            return 0
        try:
            tail = df.iloc[-1]
            signature = (
                len(df),
                int(tail.get("timestamp", 0) or 0),
                round(float(tail.get("close", 0.0) or 0.0), 8),
                round(float(tail.get("volume", 0.0) or 0.0), 8),
                round(float(current_price or 0.0), 8),
            )
        except Exception:
            signature = None
        if signature is not None and signature == self._live_signature:
            return len(self.live_zones)
        self.live_zones = self._live_detector.detect(
            df, float(current_price or 0.0))
        self._live_signature = signature
        return len(self.live_zones)

    def _learning_paths(self) -> tuple[str, ...]:
        """Return learned sources, loading full watchlist data after summary."""
        watchlist = Path(self.watchlist_path)
        paths = [self.summary_path]
        if watchlist.name == "price_watchlist.json":
            paths.append(str(watchlist.with_name(
                "price_reaction_watchlist.json")))
        paths.append(self.watchlist_path)
        return tuple(dict.fromkeys(paths))

    def _current_learning_mtimes(self) -> Dict[str, tuple[int, int]]:
        signature: Dict[str, tuple[int, int]] = {}
        for path in self._learning_paths():
            try:
                stat = Path(path).stat()
            except OSError:
                continue
            signature[str(path)] = (int(stat.st_mtime_ns), int(stat.st_size))
        return signature

    # ----------------------------------------------------------------- price
    def update_price(self, price: float, ts: Optional[float] = None) -> None:
        """Record a new price tick for approach-direction detection."""
        if price <= 0:
            return
        self.price_history.append((float(ts or time.time()), float(price)))

    def _approach_dir(self, price: float) -> str:
        """UP = came from below (testing support), DOWN = came from above."""
        if len(self.price_history) < 3:
            return "FLAT"
        # Use price N bars ago vs current for direction
        n = min(10, len(self.price_history) - 1)
        old = self.price_history[-n - 1][1]
        change = price - old
        if change > price * 0.0005:
            return "UP"
        if change < -price * 0.0005:
            return "DOWN"
        return "FLAT"

    # ----------------------------------------------------------------- context
    def _reload_watchlist_if_stale(self) -> None:
        try:
            current = self._current_learning_mtimes()
            if current != self._watchlist_mtimes:
                self._load_watchlist()
                self._watchlist_mtimes = current
        except OSError:
            pass

    @staticmethod
    def _optional_float(value: object) -> Optional[float]:
        if value is None or value == "":
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _next_lower_context(self, best: dict, price: float) -> dict:
        """Resolve the stored nearest lower reaction, with a live fallback.

        New summaries persist the learner's full-history next-lower target and
        empirical reach rate. Older summaries can still use the nearby loaded
        zones, but deliberately leave reach probability unknown rather than
        inventing one.
        """
        next_center = self._optional_float(best.get("next_lower_center"))
        next_lo = self._optional_float(best.get("next_lower_lo"))
        next_hi = self._optional_float(best.get("next_lower_hi"))
        next_touches = int(best.get("next_lower_touches", 0) or 0)
        next_rev = self._optional_float(best.get("next_lower_reversal_rate"))
        attempts = int(best.get("next_lower_reach_attempts", 0) or 0)
        reached = int(best.get("next_lower_reached", 0) or 0)
        reach_prob = self._optional_float(best.get("next_lower_reach_rate"))
        horizon = int(best.get("next_lower_reach_horizon_bars", 0) or 0)

        # A next-lower reaction must actually be below the live price. A stored
        # target above current price can happen when current price has fallen
        # below an older price-range map; in that case search for a true lower.
        if next_center is not None and price > 0 and next_center >= price:
            next_center = None
            next_lo = next_hi = None
            next_touches = attempts = reached = horizon = 0
            next_rev = reach_prob = None

        if next_center is None:
            best_center = float(best.get("zone_center", 0.0) or 0.0)
            best_lo = float(best.get("zone_lo", best_center) or best_center)
            lower = [
                z for z in self.zones
                if (float(z.get("zone_center", 0.0) or 0.0) < best_center
                    and float(z.get("zone_hi", 0.0) or 0.0) < best_lo
                    and (price <= 0
                         or float(z.get("zone_center", 0.0) or 0.0) < price))
            ]
            target = max(
                lower,
                key=lambda z: float(z.get("zone_center", 0.0) or 0.0),
                default=None,
            )
            if target is not None:
                next_center = float(target.get("zone_center"))
                next_lo = self._optional_float(target.get("zone_lo"))
                next_hi = self._optional_float(target.get("zone_hi"))
                next_touches = int(target.get("touches", 0) or 0)
                next_rev = self._optional_float(
                    target.get("reversal_rate"))
                attempts = reached = 0
                reach_prob = None
                horizon = 0

        if next_center is None:
            return {}
        distance = (((next_center - price) / price * 100.0)
                    if price > 0 else None)
        return {
            "next_lower_center": next_center,
            "next_lower_lo": next_lo,
            "next_lower_hi": next_hi,
            "next_lower_touches": next_touches,
            "next_lower_reversal_rate": next_rev,
            "next_lower_reach_attempts": attempts,
            "next_lower_reached": reached,
            "next_lower_reach_probability": reach_prob,
            "next_lower_reach_horizon_bars": horizon,
            "next_lower_distance_pct": (
                round(distance, 4) if distance is not None else None),
        }

    def get_context(self, price: float, side: str = "short") -> ZoneContext:
        """Return zone context for the current price.

        confirmation_score:
          - Near 1.0 = price at a strong reversal zone approached from the
            correct direction (good entry confirmation)
          - Near 0.0 = price at a strong continuation zone (bad entry)
          - ~0.5 = unknown / chop zone (neutral)
        """
        self._reload_watchlist_if_stale()
        if not self.enabled:
            return ZoneContext(
                zone_center=price, zone_lo=price, zone_hi=price,
                touches=0, reversal_rate=0.0, bounce_rate=0.0,
                reject_rate=0.0, continue_rate=0.0, chop_rate=0.0,
                approach_up=0, approach_down=0, sweeps=0,
                bias="NEUTRAL", in_zone=False,
                approach_dir="FLAT", confirmation_score=0.5,
            )

        approach_dir = self._approach_dir(price)

        # Price-proportional bands overlap, so first-match ordering can let a
        # wrong-side band mask the aligned entry. Rank candidates by alignment,
        # confidence, and touch count before selecting one.
        def _reaction_rank(zone: dict) -> tuple[float, float, int, float]:
            zone_bias = str(zone.get("bias", "NEUTRAL") or "NEUTRAL")
            aligned = ((side == "short" and zone_bias == "RESISTANCE"
                        and approach_dir == "DOWN")
                       or (side == "long" and zone_bias == "SUPPORT"
                           and approach_dir == "UP"))
            confidence = zone.get("reversal_confidence")
            if confidence is None:
                confidence = zone.get("reversal_rate", 0.0)
            try:
                confidence = float(confidence or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            touches = int(zone.get("touches", 0) or 0)
            center = float(zone.get("zone_center", 0.0) or 0.0)
            return (1.0 if aligned else 0.0, confidence, touches, -center)

        # Primary source: independently calculated latest-data zones (delta +
        # volume + TPO + candle reaction). The learned map is fallback/support.
        live_containing = [
            z for z in self.live_zones
            if z["zone_lo"] <= price <= z["zone_hi"]
            and float(z.get("live_score", 0.0) or 0.0)
            >= self.min_live_zone_score
        ]
        containing = [
            z for z in self.zones if z["zone_lo"] <= price <= z["zone_hi"]
        ]
        live_best = max(live_containing, key=_reaction_rank) if live_containing else None
        learned_best = max(containing, key=_reaction_rank) if containing else None
        best: Optional[dict] = None
        source = "LEARNED"
        learned_support: Optional[dict] = None
        if live_best is not None:
            # Latest-data detection owns the decision. The learned map may
            # support an aligned live level, but it must never replace the
            # current market reading with a stale historical side.
            best = live_best
            source = "LIVE"
            if (best is live_best and learned_best is not None
                    and str(learned_best.get("bias", "NEUTRAL"))
                    == str(best.get("bias", "NEUTRAL"))):
                learned_support = learned_best
                source = "LIVE+LEARNED"
        elif learned_best is not None:
            best = learned_best
        if best is None:
            # If no live band contains price, prefer the nearest live level
            # over the learned map so the board always reflects current data.
            nearest_pool = self.live_zones or self.zones
            nearest = min(
                nearest_pool,
                key=lambda z: min(
                    abs(price - z["zone_lo"]),
                    abs(price - z["zone_hi"]),
                    abs(price - z["zone_center"]),
                ),
                default=None,
            )
            best = nearest
            if best is not None:
                source = "LIVE" if self.live_zones else "LEARNED"

        if best is None:
            return ZoneContext(
                zone_center=price, zone_lo=price, zone_hi=price,
                touches=0, reversal_rate=0.0, bounce_rate=0.0,
                reject_rate=0.0, continue_rate=0.0, chop_rate=0.0,
                approach_up=0, approach_down=0, sweeps=0,
                bias="NEUTRAL", in_zone=False,
                approach_dir=approach_dir, confirmation_score=0.5,
                source="NONE", live_zone_count=len(self.live_zones),
            )

        in_zone = best["zone_lo"] <= price <= best["zone_hi"]
        rev = float(best.get("reversal_rate", 0.0) or 0.0)
        cont = float(best.get("continue_rate", 0.0) or 0.0)
        bias = str(best.get("bias", "NEUTRAL") or "NEUTRAL")
        touches = int(best.get("touches", 0) or 0)
        # Price-reaction relation: discount breakout/continuation zones, reward
        # accepted TPO levels. reversal_confidence already reflects breakout risk.
        rev_conf = float(best.get("reversal_confidence", rev) or rev)
        if learned_support is not None:
            support_conf = learned_support.get("reversal_confidence")
            if support_conf is None:
                support_conf = learned_support.get("reversal_rate", 0.0)
            support_conf = float(support_conf or 0.0)
            support_weight = min(1.0, int(
                learned_support.get("touches", 0) or 0) / 20.0)
            rev_conf = min(1.0, rev_conf + 0.08 * support_conf * support_weight)
        sweep_rate = float(best.get("sweep_rate", 0.0) or 0.0)
        tpo_accepted = bool(best.get("tpo_accepted", False))
        breakout_risk = bool(best.get("breakout_risk", False))
        avg_volume_ratio = float(best.get("avg_volume_ratio", 0.0) or 0.0)
        avg_approach_speed = float(best.get("avg_approach_speed", 0.0) or 0.0)
        tpo_density = float(best.get("tpo_density", 0.0) or 0.0)
        delta_balance = float(best.get("delta_balance", 0.0) or 0.0)
        live_score = float(best.get("live_score", 0.0) or 0.0)
        # Accepted TPO level: price spent real time here, trust the zone more.
        if touches >= 5 and tpo_accepted and rev_conf >= 0.6:
            rev_conf = min(1.0, rev_conf * 1.1)

        # Confirmation logic:
        # - Reversal zone + correct approach direction = strong confirm
        # - Continuation zone = weak entry
        # - Wrong approach direction (e.g. resistance approached from below)
        #   = the zone hasn't been tested from this side yet, neutral
        confirms = 0.5  # neutral baseline
        min_context_touches = 4 if source.startswith("LIVE") else 5
        if touches >= min_context_touches:
            if bias == "SUPPORT" and approach_dir == "UP":
                # Coming up into support = good long setup / bad short
                confirms = rev_conf if side == "long" else (1.0 - rev_conf)
            elif bias == "RESISTANCE" and approach_dir == "DOWN":
                # Coming down into resistance = good short setup / bad long
                confirms = rev_conf if side == "short" else (1.0 - rev_conf)
            else:
                # Approaching from the "wrong" side; zone untested from here
                confirms = 0.5

        # Clamp and weight by confidence (touches)
        conf = min(1.0, touches / (12.0 if source.startswith("LIVE") else 20.0))
        confirms = 0.5 + (confirms - 0.5) * conf
        # A breakout-risk zone approached with elevated volume/delta is likely
        # a continuation, so pull confirmation all the way back to neutral.
        if breakout_risk and avg_volume_ratio >= 1.5:
            confirms = 0.5
        confirms = max(0.0, min(1.0, confirms))

        next_lower = self._next_lower_context(best, price)
        bottom_candidate = bool(
            in_zone
            and bias == "SUPPORT"
            and touches >= min_context_touches
            and rev_conf >= self.min_reversal_for_confirm
            and not breakout_risk
        )
        bottom_candidate = bool(
            in_zone
            and bias == "SUPPORT"
            and touches >= min_context_touches
            and rev_conf >= self.min_reversal_for_confirm
            and not breakout_risk
        )
        bottom_confidence = (
            round(rev_conf * min(
                1.0, touches / (12.0 if source.startswith("LIVE") else 20.0)), 4)
            if bottom_candidate else None
        )

        # Learned vs current-data comparison: current data is the source of
        # truth. current_confirms_learned is True only when a live/current zone
        # exists at or near the price AND agrees with the learned zone on bias,
        # so the operator can see whether today's price action supports the level.
        live_zone_bias = "NEUTRAL"
        live_zone_center = None
        learned_zone_bias = "NEUTRAL"
        learned_zone_center = None
        current_confirms_learned = False
        if live_best is not None:
            live_zone_bias = str(live_best.get("bias", "NEUTRAL") or "NEUTRAL")
            try:
                live_zone_center = round(
                    float(live_best.get("zone_center", 0.0) or 0.0), 6)
            except (TypeError, ValueError):
                live_zone_center = None
        if learned_best is not None:
            learned_zone_bias = str(
                learned_best.get("bias", "NEUTRAL") or "NEUTRAL")
            try:
                learned_zone_center = round(
                    float(learned_best.get("zone_center", 0.0) or 0.0), 6)
            except (TypeError, ValueError):
                learned_zone_center = None
        if (live_zone_center is not None and learned_zone_center is not None
                and price > 0
                and str(live_zone_bias) == str(learned_zone_bias)
                and abs(live_zone_center - learned_zone_center) <= price * 0.01):
            current_confirms_learned = True

        return ZoneContext(
            zone_center=float(best["zone_center"]),
            zone_lo=float(best["zone_lo"]),
            zone_hi=float(best["zone_hi"]),
            touches=touches,
            reversal_rate=rev,
            bounce_rate=float(best.get("bounce_rate", 0.0) or 0.0),
            reject_rate=float(best.get("reject_rate", 0.0) or 0.0),
            continue_rate=cont,
            chop_rate=float(best.get("chop_rate", 0.0) or 0.0),
            approach_up=int(best.get("approach_up", 0) or 0),
            approach_down=int(best.get("approach_down", 0) or 0),
            sweeps=int(best.get("sweeps", 0) or 0),
            avg_volume_ratio=avg_volume_ratio,
            avg_approach_speed=avg_approach_speed,
            sweep_rate=sweep_rate,
            breakout_risk=breakout_risk,
            reversal_confidence=rev_conf,
            tpo_count=int(best.get("tpo_count", 0) or 0),
            tpo_density=tpo_density,
            tpo_accepted=tpo_accepted,
            bias=bias,
            in_zone=in_zone,
            approach_dir=approach_dir,
            confirmation_score=round(confirms, 4),
            bottom_candidate=bottom_candidate,
            bottom_confidence=bottom_confidence,
            source=source,
            live_score=round(live_score, 4),
            delta_balance=round(delta_balance, 4),
            live_zone_count=len(self.live_zones),
            current_confirms_learned=current_confirms_learned,
            live_zone_bias=live_zone_bias,
            live_zone_center=live_zone_center,
            learned_zone_bias=learned_zone_bias,
            learned_zone_center=learned_zone_center,
            **next_lower,
        )

    # ----------------------------------------------------------------- learn
    def record_reaction(
        self,
        zone_center: float,
        side: str,
        reaction: str,
        move_pct: float,
        price: float,
    ) -> None:
        """Append a live reaction observation for online learning."""
        entry = {
            "ts": time.time(),
            "zone_center": round(float(zone_center), 4),
            "side": side,
            "reaction": reaction,
            "move_pct": round(float(move_pct), 4),
            "price": round(float(price), 4),
        }
        try:
            with open(self._reaction_log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    # ----------------------------------------------------------------- size mult
    def size_multiplier(self, price: float, side: str) -> float:
        """Return a size multiplier (0.5 .. 1.5) based on zone context.

        confirmation_score 0.0 -> 0.5x, 0.5 -> 1.0x, 1.0 -> 1.5x.
        Breakout-risk zones are pulled toward neutral (1.0x) since they tend to
        continue rather than reverse; accepted TPO levels keep their full score.
        """  # noqa: E501
        ctx = self.get_context(price, side)
        base = 0.5 + ctx.confirmation_score
        if ctx.breakout_risk and ctx.avg_volume_ratio >= 1.5:
            base = 0.5 + (base - 0.5) * 0.5  # pull toward 1.0x neutral
        if ctx.tpo_accepted and ctx.confirmation_score >= 0.75:
            base = min(1.5, base + 0.1)      # small boost for accepted levels
        return round(max(0.5, min(1.5, base)), 3)

    def filter_reason(self, price: float, side: str) -> tuple[bool, str]:
        """Return (allowed, reason) for use as an entry filter.

        Blocks entries into strong continuation zones (confirmation < 0.25).
        """
        if not self.enabled:
            return True, ""
        ctx = self.get_context(price, side)
        if ctx.touches < 5:
            return True, ""
        if ctx.confirmation_score < 0.25:
            return (
                False,
                f"price reaction: {ctx.bias} zone at {ctx.zone_center:.2f} "
                f"shows {ctx.continue_rate*100:.0f}% continue "
                f"(confirmation {ctx.confirmation_score:.2f})",
            )
        # Breakout-risk zone approached on elevated volume/delta: likely a
        # continuation/breakout, not a reversal. Block entries betting on a
        # clean reversal here.
        if ctx.breakout_risk and ctx.avg_volume_ratio >= 1.5:
            return (
                False,
                f"price reaction: {ctx.bias} zone at {ctx.zone_center:.2f} "
                f"breakout-risk (sweep {ctx.sweep_rate*100:.0f}%, vol "
                f"{ctx.avg_volume_ratio:.1f}x, speed {ctx.avg_approach_speed:.1f}x "
                f"ATR) — likely continuation",
            )
        return True, f"price reaction: {ctx.bias} zone {ctx.zone_center:.2f} "
        f"confirmation {ctx.confirmation_score:.2f}"
