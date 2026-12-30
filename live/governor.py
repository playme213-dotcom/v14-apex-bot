"""Governor: evidence-graded conviction and sizing for the beta engine.

The Governor does not grant entry -- the phase gate still does that. It only
answers two questions for an already-granted signal:

1. **How strong is the evidence?**  Each completed trade is bucketed by
   ``(side, timeframe, entry_type)`` -- the per-timeframe entry-signal cell
   the strategy traded into (Bounce/Rejection, Breakout/Breakdown, Retest,
   Fakeout, or Liquidity Sweep). Rare cells and cells that lost are down-weighted;
   repeatable winning cells are up-weighted.
2. **How much leverage may this cell use?**  Levels L1-L5 are fed by the
   cell's sample count and win rate, then gated by cumulative confirmation
   filters: L1 is evidence-only, L2 adds normalized ATR room, L3 adds RSI,
   L4 adds Supertrend direction, and L5 adds relative volume. The final level
   is the lower of the evidence level and the filter level.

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
# just misses a threshold still counts (avoids razor-edge exclusions). A wider
# tolerance admits near-miss 48-50% cells that still have positive expectancy.
GOVERNOR_TOL = float(os.getenv("GOVERNOR_TOL", "1.5"))

# Governor level == leverage. L1-L5 keep the original 5-sample floors so the
# default (5x) book is byte-for-byte unchanged. L6-L10 are the *conviction*
# extension: they demand strictly more samples AND a higher win rate, so only a
# sustained winning cell can earn above 5x. They are inert unless the engine
# raises its ceiling via ``GOVERNOR_MAX_LEVEL`` (default 5).
LEVEL_REQS: Dict[int, Tuple[int, float]] = {
    1: (5, 25.0),   # 5 trades, 25%+ WR -> 1x (optimized: profitability > WR)
    2: (5, 30.0),   # 5 trades, 30%+ WR -> 2x
    3: (5, 35.0),   # 5 trades, 35%+ WR -> 3x
    4: (5, 40.0),   # 5 trades, 40%+ WR -> 4x
    5: (5, 45.0),   # 5 trades, 45%+ WR -> 5x
    6: (12, 50.0),  # 12 trades, 50%+ WR -> 6x
    7: (20, 52.0),  # 20 trades, 52%+ WR -> 7x
    8: (30, 54.0),  # 30 trades, 54%+ WR -> 8x
    9: (40, 56.0),  # 40 trades, 56%+ WR -> 9x
    10: (50, 58.0), # 50 trades, 58%+ WR -> 10x
}

# Highest leverage the Governor may award. The engine also caps via its phase
# limits and per-slot ceiling; this only controls the Governor's own ladder.
GOVERNOR_MAX_LEVEL = max(5, min(10, int(os.getenv("GOVERNOR_MAX_LEVEL", "5") or 5)))

# Operator-selectable MAIN trade direction. ``short`` preserves the historical
# short-only book; ``long`` blocks shorts; ``both`` lets the regime decide.
DIRECTION_MODES = ("short", "long", "both")


def normalize_direction_mode(value: object, default: str = "short") -> str:
    """Coerce a direction-mode setting to ``short``/``long``/``both``."""
    raw = str(value if value is not None else "").strip().lower()
    if raw in DIRECTION_MODES:
        return raw
    if raw in ("long only", "long_only", "longs", "long-only"):
        return "long"
    if raw in ("short only", "short_only", "shorts", "short-only"):
        return "short"
    if raw in ("mixed", "both sides", "all", "both-sides"):
        return "both"
    return default


def default_config() -> dict:
    """Serializable defaults for the Textual parameters screen."""
    try:
        min_sl_pct = max(0.1, min(25.0,
            float(os.getenv("ENTRY_MIN_SL_PCT", "0.05")) * 100.0))
    except (TypeError, ValueError):
        min_sl_pct = 5.0
    try:
        spacing_atr = max(0.0, min(20.0,
            float(os.getenv("ENTRY_MIN_SPACING_ATR", "2.0"))))
    except (TypeError, ValueError):
        spacing_atr = 2.0
    try:
        same_gap_pct = max(0.0, min(50.0, float(
            os.getenv("ENTRY_SAME_DIRECTION_GAP_PCT", "1.5"))))
    except (TypeError, ValueError):
        same_gap_pct = 1.5
    try:
        opposite_gap_pct = max(0.0, min(50.0, float(
            os.getenv("ENTRY_OPPOSITE_DIRECTION_GAP_PCT", "1.5"))))
    except (TypeError, ValueError):
        opposite_gap_pct = 1.5
    try:
        ladder_count = max(1, min(100, int(float(
            os.getenv("LADDER_ENTRY_COUNT", "30")))))
    except (TypeError, ValueError):
        ladder_count = 30
    try:
        ladder_below = max(0.0, min(50.0, float(
            os.getenv("LADDER_ENTRY_LOWER_BAND_PCT", "1.0"))))
    except (TypeError, ValueError):
        ladder_below = 1.0
    try:
        ladder_above = max(0.0, min(50.0, float(
            os.getenv("LADDER_ENTRY_UPPER_BAND_PCT", "4.0"))))
    except (TypeError, ValueError):
        ladder_above = 4.0
    return {
        "schema": "vultr.governor.config.v1",
        "tolerance": float(GOVERNOR_TOL),
        "direction_mode": normalize_direction_mode(
            os.getenv("DIRECTION_MODE", "short")),
        "entry_min_sl_pct": round(min_sl_pct, 2),
        "entry_spacing_atr": round(spacing_atr, 2),
        "entry_same_direction_gap_pct": round(same_gap_pct, 2),
        "entry_opposite_direction_gap_pct": round(opposite_gap_pct, 2),
        "ladder_entry_count": ladder_count,
        "ladder_lower_band_pct": round(ladder_below, 2),
        "ladder_upper_band_pct": round(ladder_above, 2),
        "levels": {
            str(level): {"min_trades": int(req[0]), "min_wr": float(req[1])}
            for level, req in sorted(LEVEL_REQS.items())
        },
    }


def apply_config(payload: Optional[Mapping[str, object]]) -> dict:
    """Apply a validated level/WR configuration to the running module.

    Invalid values are ignored per-field so a partially edited JSON file can
    never disable the Governor or make every trade pass.
    """
    global GOVERNOR_TOL
    if not isinstance(payload, Mapping):
        return default_config()
    result = default_config()
    try:
        tolerance = float(payload.get("tolerance", GOVERNOR_TOL))
        GOVERNOR_TOL = max(0.0, min(10.0, tolerance))
    except (TypeError, ValueError):
        pass
    result["tolerance"] = float(GOVERNOR_TOL)
    result["direction_mode"] = normalize_direction_mode(
        payload.get("direction_mode", result.get("direction_mode", "short")))
    levels = payload.get("levels")
    if isinstance(levels, Mapping):
        for level in range(1, GOVERNOR_MAX_LEVEL + 1):
            if level not in LEVEL_REQS:
                continue
            raw = levels.get(str(level), levels.get(level))
            if not isinstance(raw, Mapping):
                continue
            min_trades, min_wr = LEVEL_REQS[level]
            try:
                min_trades = max(1, min(100000, int(raw.get("min_trades", min_trades))))
            except (TypeError, ValueError):
                pass
            try:
                min_wr = max(0.0, min(100.0, float(raw.get("min_wr", min_wr))))
            except (TypeError, ValueError):
                pass
            LEVEL_REQS[level] = (min_trades, min_wr)
    result["levels"] = {
        str(level): {"min_trades": int(req[0]), "min_wr": float(req[1])}
        for level, req in sorted(LEVEL_REQS.items())
    }
    try:
        result["entry_min_sl_pct"] = round(max(0.1, min(25.0,
            float(payload.get("entry_min_sl_pct", result["entry_min_sl_pct"])))), 2)
    except (TypeError, ValueError):
        pass
    try:
        result["entry_spacing_atr"] = round(max(0.0, min(20.0,
            float(payload.get("entry_spacing_atr", result["entry_spacing_atr"])))), 2)
    except (TypeError, ValueError):
        pass
    try:
        result["entry_same_direction_gap_pct"] = round(max(0.0, min(50.0,
            float(payload.get(
                "entry_same_direction_gap_pct",
                result["entry_same_direction_gap_pct"])))), 2)
    except (TypeError, ValueError):
        pass
    try:
        result["entry_opposite_direction_gap_pct"] = round(max(0.0, min(50.0,
            float(payload.get(
                "entry_opposite_direction_gap_pct",
                result["entry_opposite_direction_gap_pct"])))), 2)
    except (TypeError, ValueError):
        pass
    try:
        result["ladder_entry_count"] = max(1, min(100, int(float(
            payload.get("ladder_entry_count",
                        result["ladder_entry_count"])))))
    except (TypeError, ValueError):
        pass
    try:
        result["ladder_lower_band_pct"] = round(max(0.0, min(50.0,
            float(payload.get("ladder_lower_band_pct",
                              result["ladder_lower_band_pct"])))), 2)
    except (TypeError, ValueError):
        pass
    try:
        result["ladder_upper_band_pct"] = round(max(0.0, min(50.0,
            float(payload.get("ladder_upper_band_pct",
                              result["ladder_upper_band_pct"])))), 2)
    except (TypeError, ValueError):
        pass
    return result


def load_config(path: Optional[str | Path]) -> dict:
    """Load ``governor_config.json``; missing/corrupt files keep defaults."""
    if not path:
        return default_config()
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_config()
    return apply_config(payload)


def wr_floor_for_level(level: int) -> float:
    """Configured WR floor for a tier, already reduced by the tolerance."""
    req = LEVEL_REQS.get(max(1, min(GOVERNOR_MAX_LEVEL, int(level))),
                         LEVEL_REQS[1])
    return max(0.0, float(req[1]) - float(GOVERNOR_TOL))

# Cumulative filters. L1 is the simple evidence filter; every higher level adds
# one more confirmation until L5 requires the full set. A cell earns the
# highest level whose evidence AND all filters up to that level pass.
LEVEL_FILTERS: Dict[int, Tuple[str, ...]] = {
    1: ("evidence",),
    2: ("evidence", "atr"),
    3: ("evidence", "atr", "rsi"),
    4: ("evidence", "atr", "rsi", "supertrend"),
    5: ("evidence", "atr", "rsi", "supertrend", "volume"),
}

# ATR is measured as a fraction of entry price, so the floor scales with the
# strategy timeframe: a 5m bar does not need the same range as a 4h bar.
ATR_MIN_BY_TF: Dict[str, float] = {
    # Calibrated to the observed SOL ATR distribution: roughly the 30th-40th
    # percentile of each timeframe, so a normal active bar clears the floor
    # while genuinely dead ranges still stop at L1.
    "5m": 0.0022, "15m": 0.0040, "1h": 0.0085, "4h": 0.018, "1d": 0.030,
}
ATR_MIN_DEFAULT = 0.005
# A single override (fraction of price) disables the per-timeframe table.
GOVERNOR_ATR_MIN_PCT = float(os.getenv("GOVERNOR_ATR_MIN_PCT", "0") or 0.0)
RSI_MIN = float(os.getenv("GOVERNOR_RSI_MIN", "30"))
RSI_MAX = float(os.getenv("GOVERNOR_RSI_MAX", "70"))
# Reversal entries (bounce/fakeout/sweep) are confirmed by exhaustion, not by
# trend agreement. Breakout/retest entries are confirmed by momentum alignment.
RSI_REVERSAL_LONG_MAX = float(os.getenv("GOVERNOR_RSI_REVERSAL_LONG_MAX", "40"))
RSI_REVERSAL_SHORT_MIN = float(os.getenv("GOVERNOR_RSI_REVERSAL_SHORT_MIN", "60"))
# Supertrend is stored as a normalized direction (-1 bearish / +1 bullish), so
# this floor rejects near-flat readings without depending on price scale.
GOVERNOR_ST_MIN = float(os.getenv("GOVERNOR_ST_MIN", "0.0"))

# Volume is relative, not absolute: L5 asks for at least this fraction of the
# cell's typical volume (1.0 = current volume >= historical average).
GOVERNOR_VOLUME_MIN_RATIO = float(os.getenv("GOVERNOR_VOLUME_MIN_RATIO", "1.0"))


def governor_leverage_for_wr(level: int, wr: float,
                             min_trades: int) -> float:
    """Return leverage == level for the highest level the cell qualifies for.

    A cell qualifies for level L when it has at least ``min_trades[L]`` samples
    and a win rate at or above ``wr_floor[L] - GOVERNOR_TOL``. Returns at least 1.0 (1x);
     the minimum leverage is 1x so a qualifying cell never trades below 1x.
    """
    wr = 0.0 if wr is None else float(wr)
    best = 1  # minimum leverage is 1x; a cell always trades at >= 1x
    cap = max(1, min(GOVERNOR_MAX_LEVEL, int(level)))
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
    indicator_score: int = 0
    indicator_level: int = 0
    indicator_filters: Tuple[str, ...] = ()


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
        """Pool learning by signal type, not by strategy or timeframe.

        All strategies that fire the same side and entry type share one cell,
        so evidence from one strategy teaches every other strategy using that
        setup. ``timeframe`` is accepted for call compatibility but is not part
        of the key; it is still used separately for the ATR floor.
        """
        return f"{(side or '?').upper()}|{(entry_type or '-').upper()}"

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
    def atr_floor(timeframe: str) -> float:
        """ATR floor (fraction of price) for a strategy timeframe."""
        if GOVERNOR_ATR_MIN_PCT > 0:
            return GOVERNOR_ATR_MIN_PCT
        return ATR_MIN_BY_TF.get(str(timeframe or "").lower(), ATR_MIN_DEFAULT)

    @staticmethod
    def filter_level(atr_pct: float, rsi: float, supertrend: float,
                     volume: float, side: str, timeframe: str = "",
                     volume_baseline: float = 0.0,
                     entry_type: str = "") -> Tuple[int, Tuple[str, ...]]:
        """Return the highest cumulative filter level the indicators pass.

        ``LEVEL_FILTERS`` is cumulative: L1 is evidence-only, L2 adds ATR room,
        L3 adds the RSI regime, L4 adds Supertrend agreement, and L5 adds
        relative volume. ``volume`` is already a normalized ratio (current
        volume / recent average), so L5 compares it directly with
        ``GOVERNOR_VOLUME_MIN_RATIO`` instead of a raw base-asset number.

        Unknown indicators stop at L1 so a cell without evidence cannot claim
        full-filter leverage.
        """
        values = (atr_pct, rsi, supertrend, volume)
        if not any(float(v or 0.0) != 0.0 for v in values):
            return 1, ("evidence",)
        passed = ["evidence"]
        if float(atr_pct or 0.0) < Governor.atr_floor(timeframe):
            return 1, tuple(passed)
        passed.append("atr")
        side = (side or "").upper()
        kind = (entry_type or "").upper()
        cur_rsi = float(rsi or 0.0)
        # 0 is the missing-indicator sentinel. It must not masquerade as an
        # extreme oversold reading and unlock the RSI filter by accident.
        if cur_rsi <= 0.0 or cur_rsi > 100.0:
            return 2, tuple(passed)
        if kind in ("BOUNCE", "FAKEOUT", "SWEEP"):
            # Reversal setups fire from oversold/overbought extremes; requiring
            # a neutral RSI here would reject the very signals the strategy
            # exists to catch.
            rsi_ok = (cur_rsi <= RSI_REVERSAL_LONG_MAX if side == "LONG"
                      else cur_rsi >= RSI_REVERSAL_SHORT_MIN)
        elif kind == "BREAKOUT":
            rsi_ok = cur_rsi >= 50.0 if side == "LONG" else cur_rsi <= 50.0
        elif kind == "RETEST":
            rsi_ok = cur_rsi >= 45.0 if side == "LONG" else cur_rsi <= 55.0
        else:
            rsi_ok = RSI_MIN <= cur_rsi <= RSI_MAX
        if not rsi_ok:
            return 2, tuple(passed)
        passed.append("rsi")
        st = float(supertrend or 0.0)
        agrees = (abs(st) >= GOVERNOR_ST_MIN and
                  ((side == "LONG" and st > 0) or
                   (side == "SHORT" and st < 0)))
        # Reversal entries deliberately fade the prevailing trend, so trend
        # agreement is only required for breakout/retest setups.
        if kind in ("BOUNCE", "FAKEOUT", "SWEEP"):
            st_ok = True
        else:
            st_ok = agrees
        if not st_ok:
            return 3, tuple(passed)
        passed.append("supertrend")
        if float(volume or 0.0) < GOVERNOR_VOLUME_MIN_RATIO:
            return 4, tuple(passed)
        passed.append("volume")
        return 5, tuple(passed)

    @staticmethod
    def indicator_level(atr_pct: float, rsi: float, supertrend: float,
                        volume: float = 0.0, side: str = "",
                        entry_type: str = "") -> int:
        """Backward-compatible display level from :meth:`filter_level`."""
        return Governor.filter_level(atr_pct, rsi, supertrend, volume, side,
                                     entry_type=entry_type)[0]

    def evaluate(self, side: str, timeframe: str, entry_type: str,
                 max_leverage: float,
                 atr_pct: Optional[float] = None,
                 rsi: Optional[float] = None,
                 supertrend: Optional[float] = None,
                 volume: Optional[float] = None) -> GovernorVerdict:
        """Grade a cell and return its leverage/size verdict.

        Two independent ladders must both pass:

        * evidence -- sample count + win rate (:data:`LEVEL_REQS`);
        * filters -- cumulative confirmation (:data:`LEVEL_FILTERS`), where
          L1 is evidence-only and L5 requires ATR + RSI + Supertrend + relative
          volume.

        Final leverage is the lower of the two levels, capped by the phase cap.
        When the caller supplies the current signal's indicators they are used;
        otherwise the cell's historical averages are the fallback.
        """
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
        # Prefer the live signal's indicators; fall back to the cell history.
        cur_atr = avg_atr if atr_pct is None else float(atr_pct or 0.0)
        cur_rsi = avg_rsi if rsi is None else float(rsi or 0.0)
        cur_st = avg_st if supertrend is None else float(supertrend or 0.0)
        cur_vol = avg_vol if volume is None else float(volume or 0.0)
        known = any(float(v or 0.0) != 0.0
                    for v in (cur_atr, cur_rsi, cur_st, cur_vol))
        filter_lev, passed = self.filter_level(
            cur_atr, cur_rsi, cur_st, cur_vol, side, timeframe,
            entry_type=entry_type)
        ind_score = max(0, len(passed) - 1)
        if n <= 0:
            # No evidence at all: stay at the probe floor, never invent size.
            return GovernorVerdict(cell=key, trades=0, wr=0.0, avg_r=0.0,
                                   level=0,
                                   leverage=min(GOVERNOR_UNKNOWN_LEV,
                                                max_leverage),
                                   size_mult=1.0, avg_atr=0.0, avg_rsi=0.0,
                                   avg_st=0.0, avg_vol=0.0, source="EMPTY",
                                   warnings=(), indicator_score=ind_score,
                                   indicator_level=filter_lev,
                                   indicator_filters=passed)
        # Evidence level from sample count + win rate.
        base_lev = int(governor_leverage_for_wr(max_leverage, wr, min_trades=n))
        # L1-L5 keep the original "lower of evidence and filters" rule. Above
        # 5x (the conviction extension) the indicator ladder has no extra
        # rungs, so a cell must clear the FULL L5 filter set and then rely on
        # sustained evidence alone. This means extra leverage is earned only by
        # a cell that is both fully confirmed *and* a repeatable winner.
        if base_lev > 5 and filter_lev >= 5:
            level = max(1, min(int(max_leverage), base_lev))
        else:
            level = max(1, min(int(max_leverage), base_lev, filter_lev))
        lev = float(level)
        if base_lev and filter_lev < base_lev:
            warnings.append(
                f"{key} filters cap L{base_lev}->L{filter_lev} "
                f"({'/'.join(passed)})")
        req = LEVEL_REQS.get(level, (1, 0.0))[0]
        if n < req:
            warnings.append(f"{key} n={n}<{req} min for L{level}")
        if wr < 50.0:
            warnings.append(f"{key} WR {wr:.1f}%<50%")
        # Size multiplier: reward the winning cell, shrink the losing one.
        size_mult = 1.0
        if GOVERNOR_BOOST_ENABLED:
            if avg_r >= 0:
                size_mult = 1.0 + min(GOVERNOR_SIZE_MAX - 1.0, avg_r * 0.25)
            else:
                size_mult = max(GOVERNOR_SIZE_MIN, 1.0 + avg_r * 0.25)
            # Indicator confirmation nudges size within the same clamp; unknown
            # indicators stay neutral instead of shrinking the position.
            if known:
                size_mult *= max(0.80, min(1.20, 1.0 + 0.05 * ind_score))
        size_mult = max(GOVERNOR_SIZE_MIN, min(GOVERNOR_SIZE_MAX, size_mult))
        return GovernorVerdict(key, n, wr, avg_r, level, lev, size_mult,
                               avg_atr, avg_rsi, avg_st, avg_vol, source,
                               tuple(warnings), ind_score, filter_lev, passed)

    # ---- learning -----------------------------------------------------
    def record(self, side: str, timeframe: str, entry_type: str,
               reward_r: float, atr: float = 0.0, rsi: float = 0.0,
               supertrend: float = 0.0, volume: float = 0.0,
               price: float = 0.0) -> GovernorVerdict:
        key = self.cell_key(side, timeframe, entry_type)
        bucket = self.buckets.setdefault(key, Bucket())
        atr_pct = (float(atr) / float(price)) if (atr and price and price > 0) else 0.0
        bucket.add(reward_r, atr=atr_pct, rsi=rsi, supertrend=supertrend,
                   volume=volume)
        return self.evaluate(side, timeframe, entry_type,
                             max_leverage=float(GOVERNOR_MAX_LEVEL),
                             atr_pct=atr_pct, rsi=rsi,
                             supertrend=supertrend, volume=volume)

    def record_warning(self, verdict: GovernorVerdict) -> None:
        for warning in verdict.warnings:
            self.warnings_seen[warning] = self.warnings_seen.get(warning, 0) + 1

    # ---- persistence --------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema": "vultr.governor.v2",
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
