"""Governor: evidence-graded conviction and sizing for the beta engine.

The Governor does not grant entry -- the phase gate still does that. It only
answers two questions for an already-granted signal:

1. **How strong is the evidence?**  Each completed trade is bucketed by
   ``(side, timeframe, sr_level)`` -- the per-timeframe support/resistance cell
   the strategy traded into. Rare cells and cells that lost are down-weighted;
   repeatable winning cells are up-weighted.
2. **How much leverage may this cell use?**  Levels L1-L7 follow the legacy
   ladder, but the ladder is now fed by the cell's win rate instead of
   hard-coded tiers. L6/L7 can only *raise* the ceiling, never lower it.

An auditor runs alongside and logs low-sample warnings. Per the v12 research
branch, the auditor never blocks (``AUDITOR_BLOCKING`` is fixed ``NO``).

Caps are injected by the engine so the Governor can never exceed the phase
limits: shorts 1x..5x, longs 1x..2x, probes 1x.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, Mapping, Optional, Tuple

GOVERNOR_ENABLED = os.getenv("GOVERNOR_ENABLED", "true").lower() in (
    "1", "true", "yes", "on")
GOVERNOR_UNKNOWN_LEV = float(os.getenv("GOVERNOR_UNKNOWN_LEV", "1.0"))
GOVERNOR_BOOST_ENABLED = os.getenv("GOVERNOR_BOOST_ENABLED", "true").lower() in (
    "1", "true", "yes", "on")
GOVERNOR_SIZE_MIN = float(os.getenv("GOVERNOR_SIZE_MIN", "0.55"))
GOVERNOR_SIZE_MAX = float(os.getenv("GOVERNOR_SIZE_MAX", "1.25"))
AUDITOR_BLOCKING = "NO"  # informational only, matching the v12 branch

# Recommended minimum samples per level. Below this the auditor warns; it never
# blocks and never zeroes a size.
AUDITOR_RECOMMENDED_MIN_SAMPLES = {1: 100, 2: 50, 3: 20, 4: 5, 5: 4, 6: 2, 7: 2}

# Win-rate thresholds that map a bucket to 1x..5x. L1-L3 use a target win rate
# (2x sits half-way between 50% and the target); L4-L7 use evenly spaced bands.
_L1_3_TARGET = {1: 95.0, 2: 90.0, 3: 85.0}
_L4_5_BANDS = (66.7, 83.3)
_L6_BANDS = (62.5, 75.0, 87.5)
_L7_BANDS = (60.0, 70.0, 80.0, 90.0)


def _banded(wr: float, bands: Iterable[float]) -> float:
    """Return 1 + number of bands the win rate clears (0 below 50 is caller's job)."""
    return 1.0 + sum(1 for b in bands if wr >= b)


def governor_leverage_for_wr(level: int, wr: float) -> float:
    """Map a level's win rate to a leverage ceiling (0 means do not trade)."""
    if wr is None or wr < 50.0:
        return 0.0
    level = max(1, min(7, int(level)))
    if level <= 3:
        target = _L1_3_TARGET[level]
        if wr >= target:
            return 3.0
        if wr >= 50.0 + (target - 50.0) / 2.0:
            return 2.0
        return 1.0
    if level <= 5:
        return _banded(wr, _L4_5_BANDS)
    if level == 6:
        return _banded(wr, _L6_BANDS)
    return _banded(wr, _L7_BANDS)


@dataclass
class Bucket:
    trades: int = 0
    wins: int = 0
    reward_r: float = 0.0

    @property
    def wr(self) -> float:
        return 100.0 * self.wins / self.trades if self.trades else 0.0

    @property
    def avg_r(self) -> float:
        return self.reward_r / self.trades if self.trades else 0.0

    def add(self, reward_r: float) -> None:
        self.trades += 1
        self.reward_r += float(reward_r)
        if reward_r > 0:
            self.wins += 1


@dataclass
class GovernorVerdict:
    cell: str
    trades: int
    wr: float
    avg_r: float
    level: int
    leverage: float
    size_mult: float
    source: str = "EMPTY"
    warnings: Tuple[str, ...] = ()


@dataclass
class Governor:
    """Per-cell evidence ledger and leverage/size modulator."""

    buckets: Dict[str, Bucket] = field(default_factory=dict)
    # Soft priors derived from the embedded legacy dataset. They seed cells the
    # live book has not traded yet, so a fresh deployment is not blind.
    priors: Dict[str, Tuple[int, float]] = field(default_factory=dict)
    warnings_seen: Dict[str, int] = field(default_factory=dict)

    # ---- construction -------------------------------------------------
    @classmethod
    def from_priors(cls, path: Optional[str | Path]) -> "Governor":
        gov = cls()
        if not path:
            return gov
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return gov
        for cell, payload in (data.get("cells") or {}).items():
            try:
                n = int(payload.get("n", 0))
                wr = float(payload.get("wr", 0.0))
            except (TypeError, ValueError):
                continue
            if n > 0:
                gov.priors[str(cell)] = (n, wr)
        return gov

    # ---- lookup -------------------------------------------------------
    @staticmethod
    def cell_key(side: str, timeframe: str, sr_level: str) -> str:
        return f"{(side or '?').upper()}|{timeframe or '?'}|{sr_level or '-'}"

    def _bucket(self, key: str) -> Optional[Bucket]:
        return self.buckets.get(key)

    def level_for_samples(self, trades: int) -> int:
        """Sample-count level: more evidence unlocks a higher tier."""
        if trades <= 0:
            return 0
        if trades < 4:
            return 1
        if trades < 20:
            return 2
        if trades < 50:
            return 3
        if trades < 100:
            return 4
        if trades < 250:
            return 5
        if trades < 500:
            return 6
        return 7

    def evaluate(self, side: str, timeframe: str, sr_level: str,
                 max_leverage: float) -> GovernorVerdict:
        key = self.cell_key(side, timeframe, sr_level)
        bucket = self._bucket(key)
        warnings = []
        n = bucket.trades if bucket else 0
        wr = bucket.wr if bucket else 0.0
        avg_r = bucket.avg_r if bucket else 0.0
        source = "LIVE" if bucket else "EMPTY"
        if not bucket and key in self.priors:
            n, wr = self.priors[key]
            avg_r = 0.0
            source = "PRIOR"
        level = self.level_for_samples(n)
        if n <= 0:
            # No evidence at all: stay at the probe floor, never invent size.
            return GovernorVerdict(key, 0, 0.0, 0.0, 0, min(GOVERNOR_UNKNOWN_LEV,
                                                             max_leverage),
                                   1.0, "EMPTY", ())
        lev = governor_leverage_for_wr(level, wr)
        # L6/L7 are conviction bonuses: they can raise the ceiling, never cut
        # it below what L1-L5 already earned.
        if level >= 6:
            bonus = governor_leverage_for_wr(level, wr)
            lev = max(lev, bonus)
        lev = min(float(lev), float(max_leverage))
        rec = AUDITOR_RECOMMENDED_MIN_SAMPLES.get(level, 1)
        if n < rec:
            warnings.append(f"{key} n={n}<{rec} (L{level})")
        if wr < 50.0:
            warnings.append(f"{key} WR {wr:.1f}%<50%")
        # Size multiplier: reward the winning cell, shrink the losing one.
        size_mult = 1.0
        if GOVERNOR_BOOST_ENABLED:
            if avg_r >= 0:
                size_mult = 1.0 + min(GOVERNOR_SIZE_MAX - 1.0, avg_r * 0.5)
            else:
                size_mult = max(GOVERNOR_SIZE_MIN, 1.0 + avg_r * 0.25)
        size_mult = max(GOVERNOR_SIZE_MIN, min(GOVERNOR_SIZE_MAX, size_mult))
        return GovernorVerdict(key, n, wr, avg_r, level, lev, size_mult,
                               source, tuple(warnings))

    # ---- learning -----------------------------------------------------
    def record(self, side: str, timeframe: str, sr_level: str,
               reward_r: float) -> GovernorVerdict:
        key = self.cell_key(side, timeframe, sr_level)
        bucket = self.buckets.setdefault(key, Bucket())
        bucket.add(reward_r)
        return self.evaluate(side, timeframe, sr_level, max_leverage=5.0)

    def record_warning(self, verdict: GovernorVerdict) -> None:
        for warning in verdict.warnings:
            self.warnings_seen[warning] = self.warnings_seen.get(warning, 0) + 1

    # ---- persistence --------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema": "vultr.governor.v1",
            "cells": {key: {"n": b.trades, "wins": b.wins,
                            "wr": round(b.wr, 3), "avg_r": round(b.avg_r, 4)}
                      for key, b in sorted(self.buckets.items())},
            "warnings": dict(sorted(self.warnings_seen.items())),
        }

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    def load(self, path: str | Path) -> None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for key, payload in (data.get("cells") or {}).items():
            try:
                n = int(payload.get("n", 0))
                wins = int(payload.get("wins", 0))
            except (TypeError, ValueError):
                continue
            if n <= 0:
                continue
            bucket = Bucket(trades=n, wins=wins,
                            reward_r=float(payload.get("avg_r", 0.0)) * n)
            self.buckets[key] = bucket
        self.warnings_seen = {str(k): int(v)
                              for k, v in (data.get("warnings") or {}).items()}
