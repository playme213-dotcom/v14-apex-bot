"""Governor: evidence-graded conviction and sizing for the beta engine.

The Governor does not grant entry -- the phase gate still does that. It only
answers two questions for an already-granted signal:

1. **How strong is the evidence?**  Each completed trade is bucketed by
   ``(side, timeframe, entry_type)`` -- the per-timeframe entry-signal cell
   the strategy traded into (Bounce/Rejection, Breakout/Breakdown, Retest,
   Fakeout, or Liquidity Sweep). Rare cells and cells that lost are down-weighted;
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

# Tolerance (percentage points) applied to the win-rate floor so a cell that
# just misses a threshold still counts (avoids razor-edge exclusions).
GOVERNOR_TOL = float(os.getenv("GOVERNOR_TOL", "0.5"))

# Governor level == leverage. Each level carries increasing (stricter) criteria:
# a higher win-rate floor AND a lower minimum sample count. A cell earns the
# highest level whose BOTH requirements are met; that level is its leverage cap.
# Levels beyond 5 are not offered (cap at 5x).
LEVEL_REQS: Dict[int, Tuple[int, float]] = {
    1: (100, 50.0),   # 100 trades,  50%+ WR  -> 1x
    2: (50,  55.0),   #  50 trades,  55%+ WR  -> 2x
    3: (25,  60.0),   #  25 trades,  60%+ WR  -> 3x
    4: (13,  65.0),   #  13 trades,  65%+ WR  -> 4x
    5: (7,   70.0),   #   7 trades,  70%+ WR  -> 5x
}


def governor_leverage_for_wr(level: int, wr: float,
                             min_trades: int) -> float:
    """Return leverage == level for the highest level the cell qualifies for.

    A cell qualifies for level L when it has at least ``min_trades[L]`` samples
    and a win rate at or above ``wr_floor[L] - GOVERNOR_TOL``. Returns 0.0
    (do not trade) when no level is met.
    """
    wr = 0.0 if wr is None else float(wr)
    best = 0
    cap = max(1, min(5, int(level)))
    for lev in range(cap, 0, -1):
        req_trades, req_wr = LEVEL_REQS[lev]
        if min_trades >= req_trades and wr >= req_wr - GOVERNOR_TOL:
            best = lev
            break
    return float(best)


@dataclass
class Bucket:
    trades: int = 0
    wins: int = 0
    reward_r: float = 0.0
    atr_sum: float = 0.0
    rsi_sum: float = 0.0
    st_sum: float = 0.0
    vol_sum: float = 0.0

    @property
    def wr(self) -> float:
        return 100.0 * self.wins / self.trades if self.trades else 0.0

    @property
    def avg_r(self) -> float:
        return self.reward_r / self.trades if self.trades else 0.0

    @property
    def avg_atr(self) -> float:
        return self.atr_sum / self.trades if self.trades else 0.0

    @property
    def avg_rsi(self) -> float:
        return self.rsi_sum / self.trades if self.trades else 0.0

    @property
    def avg_st(self) -> float:
        return self.st_sum / self.trades if self.trades else 0.0

    @property
    def avg_vol(self) -> float:
        return self.vol_sum / self.trades if self.trades else 0.0

    def add(self, reward_r: float, atr: float = 0.0,
            rsi: float = 0.0, supertrend: float = 0.0,
            volume: float = 0.0) -> None:
        self.trades += 1
        self.reward_r += float(reward_r)
        self.atr_sum += float(atr or 0.0)
        self.rsi_sum += float(rsi or 0.0)
        self.st_sum += float(supertrend or 0.0)
        self.vol_sum += float(volume or 0.0)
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
    avg_atr: float = 0.0
    avg_rsi: float = 0.0
    avg_st: float = 0.0
    avg_vol: float = 0.0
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
    def cell_key(side: str, timeframe: str, entry_type: str) -> str:
        return f"{(side or '?').upper()}|{timeframe or '?'}|{(entry_type or '-').upper()}"

    def _bucket(self, key: str) -> Optional[Bucket]:
        return self.buckets.get(key)

    def level_for_samples(self, trades: int) -> int:
        """Sample-count level: more evidence unlocks a higher tier.

        Kept as the raw sample-count signal that feeds ``min_trades`` into the
        level == leverage table. The actual tier is chosen in ``evaluate()`` by
        matching both sample count and win rate against ``LEVEL_REQS``.
        """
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

    @staticmethod
    def indicator_level(atr: float, rsi: float, supertrend: float,
                        price: float = 0.0, volume: float = 0.0) -> int:
        """Indicator-derived tier boost (0..2) blended with sample count.

        ATR is normalised against price when available (atr_pct = atr / price);
        elevated volatility and a confirmed Supertrend trend both warrant a
        higher conviction tier, while a flat/choppy regime caps it.
        Volume confirms conviction: thick order flow at entry supports size.
        """
        level = 0
        atr_pct = (atr / price) if (atr and price and price > 0) else atr
        # High volatility environment: more room, higher conviction ceiling.
        if atr_pct >= 0.02:   # >= 2% ATR
            level += 1
        # RSI regime: trending (not overextended flat) supports a tier.
        if 30.0 <= rsi <= 70.0:
            level += 1
        # Supertrend confirmed trend (non-zero) supports direction.
        if supertrend and supertrend > 0:
            level += 1
        # Volume confirmation: meaningful flow raises conviction (cap 1 boost).
        if volume and volume > 0:
            level += 1
        return min(level, 2)

    def evaluate(self, side: str, timeframe: str, entry_type: str,
                 max_leverage: float) -> GovernorVerdict:
        key = self.cell_key(side, timeframe, entry_type)
        bucket = self._bucket(key)
        warnings = []
        n = bucket.trades if bucket else 0
        wr = bucket.wr if bucket else 0.0
        avg_r = bucket.avg_r if bucket else 0.0
        avg_atr = bucket.avg_atr if bucket else 0.0
        avg_rsi = bucket.avg_rsi if bucket else 0.0
        avg_st = bucket.avg_st if bucket else 0.0
        avg_vol = bucket.avg_vol if bucket else 0.0
        source = "LIVE" if bucket else "EMPTY"
        if not bucket and key in self.priors:
            n, wr = self.priors[key]
            avg_r = avg_atr = avg_rsi = avg_st = 0.0
            source = "PRIOR"
        sample_level = self.level_for_samples(n)
        # Indicator-derived tier boost (ATR/RSI/ST). Tier == leverage: the cell
        # earns the highest level whose BOTH minimum-trades and win-rate floor
        # are met (checked against n trades). Indicators may bump leverage up by
        # their tier boost, but only if that higher level's own requirements are
        # also satisfied -- so indicators never invent size out of thin air.
        ind_level = self.indicator_level(avg_atr, avg_rsi, avg_st, price=0.0, volume=avg_vol)
        if n <= 0:
            # No evidence at all: stay at the probe floor, never invent size.
            return GovernorVerdict(key, 0, 0.0, 0.0, 0, min(GOVERNOR_UNKNOWN_LEV,
                                                             max_leverage),
                                   1.0, 0.0, 0.0, 0.0, "EMPTY", ())
        # Base tier from LEVEL_REQS (level == leverage), checking every level
        # down from max_leverage against this cell's n trades and win rate.
        lev = governor_leverage_for_wr(max_leverage, wr, min_trades=n)
        # Indicator bump: try one level higher if strongly confirmed.
        if ind_level > 0 and lev < max_leverage:
            higher = min(int(lev) + ind_level, int(max_leverage))
            req_trades, req_wr = LEVEL_REQS[higher]
            if n >= req_trades and wr >= req_wr - GOVERNOR_TOL:
                lev = float(higher)
        level = int(lev)
        lev = min(float(lev), float(max_leverage))
        req = LEVEL_REQS.get(level, (1, 0.0))[0]
        if n < req:
            warnings.append(f"{key} n={n}<{req} min for L{level}")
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
                               avg_atr, avg_rsi, avg_st, avg_vol, source,
                               tuple(warnings))

    # ---- learning -----------------------------------------------------
    def record(self, side: str, timeframe: str, entry_type: str,
               reward_r: float, atr: float = 0.0, rsi: float = 0.0,
               supertrend: float = 0.0, volume: float = 0.0) -> GovernorVerdict:
        key = self.cell_key(side, timeframe, entry_type)
        bucket = self.buckets.setdefault(key, Bucket())
        bucket.add(reward_r, atr=atr, rsi=rsi, supertrend=supertrend, volume=volume)
        return self.evaluate(side, timeframe, entry_type, max_leverage=5.0)

    def record_warning(self, verdict: GovernorVerdict) -> None:
        for warning in verdict.warnings:
            self.warnings_seen[warning] = self.warnings_seen.get(warning, 0) + 1

    # ---- persistence --------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema": "vultr.governor.v1",
            "cells": {key: {"n": b.trades, "wins": b.wins,
                            "wr": round(b.wr, 3), "avg_r": round(b.avg_r, 4),
                            "avg_atr": round(b.avg_atr, 4),
                            "avg_rsi": round(b.avg_rsi, 4),
                            "avg_st": round(b.avg_st, 4),
                            "avg_vol": round(b.avg_vol, 4)}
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
                            reward_r=float(payload.get("avg_r", 0.0)) * n,
                            atr_sum=float(payload.get("avg_atr", 0.0)) * n,
                            rsi_sum=float(payload.get("avg_rsi", 0.0)) * n,
                            st_sum=float(payload.get("avg_st", 0.0)) * n,
                            vol_sum=float(payload.get("avg_vol", 0.0)) * n)
            self.buckets[key] = bucket
        self.warnings_seen = {str(k): int(v)
                              for k, v in (data.get("warnings") or {}).items()}
