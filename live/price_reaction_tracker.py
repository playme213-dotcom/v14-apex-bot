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
        self._by_center: Dict[float, dict] = {}
        self.enabled = os.getenv("PRICE_REACTION_ENABLED", "1").lower() in (
            "1", "true", "yes", "on"
        )
        self.min_reversal_for_confirm = float(
            os.getenv("PRICE_REACTION_MIN_REVERSAL", "0.50")
        )
        self._load_watchlist()
        self._reaction_log = Path(self.reaction_log_path)
        self._reaction_log.parent.mkdir(parents=True, exist_ok=True)
        self._watchlist_mtime: float = 0.0
        self._reload_watchlist_if_stale()

    # ------------------------------------------------------------------ load
    def _load_watchlist(self) -> None:
        """Load zones from the summary file for fast reading, falling back
        to the full watchlist if the summary is missing."""
        loaded = False
        for path in (self.summary_path, self.watchlist_path):
            p = Path(path)
            if not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                zones = data.get("zones") or data.get("watchlist", [])
                self.zones = zones
                for z in self.zones:
                    self._by_center[float(z["zone_center"])] = z
                loaded = True
                break
            except (OSError, ValueError, KeyError):
                continue
        if not loaded:
            self.zones = []

    def reload(self) -> None:
        """Reload watchlist from disk (call periodically to pick up new scans)."""
        self._load_watchlist()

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
            p = Path(self.watchlist_path)
            if p.is_file():
                m = p.stat().st_mtime
                if m != self._watchlist_mtime:
                    self._watchlist_mtime = m
                    self._load_watchlist()
        except OSError:
            pass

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

        # Find the zone containing current price
        best: Optional[dict] = None
        for z in self.zones:
            if z["zone_lo"] <= price <= z["zone_hi"]:
                best = z
                break
        if best is None:
            # Nearest zone
            nearest = min(
                self.zones,
                key=lambda z: min(
                    abs(price - z["zone_lo"]),
                    abs(price - z["zone_hi"]),
                    abs(price - z["zone_center"]),
                ),
                default=None,
            )
            best = nearest

        if best is None:
            return ZoneContext(
                zone_center=price, zone_lo=price, zone_hi=price,
                touches=0, reversal_rate=0.0, bounce_rate=0.0,
                reject_rate=0.0, continue_rate=0.0, chop_rate=0.0,
                approach_up=0, approach_down=0, sweeps=0,
                bias="NEUTRAL", in_zone=False,
                approach_dir=approach_dir, confirmation_score=0.5,
            )

        in_zone = best["zone_lo"] <= price <= best["zone_hi"]
        rev = float(best.get("reversal_rate", 0.0) or 0.0)
        cont = float(best.get("continue_rate", 0.0) or 0.0)
        bias = str(best.get("bias", "NEUTRAL") or "NEUTRAL")
        touches = int(best.get("touches", 0) or 0)

        # Confirmation logic:
        # - Reversal zone + correct approach direction = strong confirm
        # - Continuation zone = weak entry
        # - Wrong approach direction (e.g. resistance approached from below)
        #   = the zone hasn't been tested from this side yet, neutral
        confirms = 0.5  # neutral baseline
        if touches >= 5:
            if bias == "SUPPORT" and approach_dir == "UP":
                # Coming up into support = good long setup / bad short
                confirms = rev if side == "long" else (1.0 - rev)
            elif bias == "RESISTANCE" and approach_dir == "DOWN":
                # Coming down into resistance = good short setup / bad long
                confirms = rev if side == "short" else (1.0 - rev)
            else:
                # Approaching from the "wrong" side; zone untested from here
                confirms = 0.5

        # Clamp and weight by confidence (touches)
        conf = min(1.0, touches / 20.0)
        confirms = 0.5 + (confirms - 0.5) * conf
        confirms = max(0.0, min(1.0, confirms))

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
            bias=bias,
            in_zone=in_zone,
            approach_dir=approach_dir,
            confirmation_score=round(confirms, 4),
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
        """Return a size multiplier (0.5 .. 1.5) based on zone context."""
        ctx = self.get_context(price, side)
        # confirmation_score 0.0 -> 0.5x, 0.5 -> 1.0x, 1.0 -> 1.5x
        return round(0.5 + ctx.confirmation_score, 3)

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
        return True, f"price reaction: {ctx.bias} zone {ctx.zone_center:.2f} "
        f"confirmation {ctx.confirmation_score:.2f}"
