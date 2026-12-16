"""Shared S/R entry-type detectors.

Given a price, a list of support levels and a list of resistance levels plus
the latest candle, classify the setup into one of five entry types:

  BOUNCE   reversal wick/engulfing at a level, price did not break through
  BREAKOUT decisive close beyond resistance (long) / support (short)
  RETEST   broken level re-tested and holds (polarity flip)
  FAKEOUT  brief pierce of a level then snap back inside range
  SWEEP    swing extreme pierced to collect stops, then reversal

Returns the best (side, entry_type, strength) candidate or None.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from live.strategy_api import clip_proximity


def _wk(d):
    o, h, l, c = (d[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    body = np.abs(c - o)
    rng = h - l + 1e-9
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    return o, h, l, c, body, rng, upper, lower


def _near(price, levels, atr_val, tol=0.8):
    if not levels or atr_val <= 0:
        return 99.0
    return min(abs(float(price) - float(lv)) / atr_val for lv in levels)


def proximity_pct(price, levels, atr_val: float) -> float:
    """Distance-to-nearest-level as a 0-100 readiness score.

    Returns a real reading even when no entry triggers, so the board can show
    how close price is to the strategy's support/resistance instead of the
    legacy ``-100`` (no reading) sentinel. 0 ATR away = 99, 3+ ATR away = 0.
    """
    near = _near(price, levels, atr_val)
    if near >= 99.0:
        return 0.0
    return float(np.clip(100.0 * (1.0 - near / 3.0), 0.0, 99.0))


def classify(df: pd.DataFrame, supports, resistances, atr_val: float,
             swing_lookback: int = 12):
    """Return (side, entry_type, strength) or None."""
    o, h, l, c, body, rng, upper, lower = _wk(df)
    price = float(c[-1])
    prev_c = float(c[-2]) if len(c) > 1 else c[-1]
    supports = [float(x) for x in (supports or []) if x]
    resistances = [float(x) for x in (resistances or []) if x]
    all_levels = supports + resistances
    near = _near(price, all_levels, atr_val, 0.8)
    if near > 1.2:
        return None
    # Nearest level on each side of price. RETEST/FAKEOUT must react to the
    # level price is actually testing, not the farthest rung of the ladder.
    nearest_sup = (max([s for s in supports if s <= price])
                   if any(s <= price for s in supports) else
                   (min(supports) if supports else None))
    nearest_res = (min([r for r in resistances if r >= price])
                   if any(r >= price for r in resistances) else
                   (max(resistances) if resistances else None))

    candidates = []

    # ---------- BOUNCE ----------
    if (lower[-1] >= body[-1] * 1.05) and (c[-1] >= o[-1]) and (near <= 0.9):
        candidates.append(("long", "BOUNCE", 55.0 + float(lower[-1] / rng[-1]) * 30.0))
    if (upper[-1] >= body[-1] * 1.05) and (c[-1] <= o[-1]) and (near <= 0.9):
        candidates.append(("short", "BOUNCE", 55.0 + float(upper[-1] / rng[-1]) * 30.0))

    # ---------- BREAKOUT ----------
    if (c[-1] > prev_c) and (body[-1] / rng[-1] > 0.5) and (near <= 0.8):
        candidates.append(("long", "BREAKOUT", 70.0 + float(body[-1] / rng[-1]) * 30.0))
    if (c[-1] < prev_c) and (body[-1] / rng[-1] > 0.5) and (near <= 0.8):
        candidates.append(("short", "BREAKOUT", 70.0 + float(body[-1] / rng[-1]) * 30.0))

    # ---------- RETEST ----------
    if nearest_sup is not None and (l[-1] <= nearest_sup * 1.002) and (c[-1] > o[-1]) and (near <= 1.0):
        candidates.append(("long", "RETEST", 65.0))
    if nearest_res is not None and (h[-1] >= nearest_res * 0.998) and (c[-1] < o[-1]) and (near <= 1.0):
        candidates.append(("short", "RETEST", 65.0))

    # ---------- FAKEOUT ----------
    if nearest_sup is not None and (l[-1] < nearest_sup * 0.999) and (c[-1] > o[-1]) and (near <= 1.0):
        candidates.append(("long", "FAKEOUT", 68.0))
    if nearest_res is not None and (h[-1] > nearest_res * 1.001) and (c[-1] < o[-1]) and (near <= 1.0):
        candidates.append(("short", "FAKEOUT", 68.0))

    # ---------- SWEEP ----------
    if len(l) > swing_lookback:
        # Exclude the current candle: a sweep means price pierced a *prior*
        # swing extreme, not the low/high being formed right now.
        swing_lo = float(l[-swing_lookback - 1:-1].min())
        swing_hi = float(h[-swing_lookback - 1:-1].max())
        if (l[-1] < swing_lo * 0.999) and (c[-1] > o[-1]) and (near <= 1.05):
            candidates.append(("long", "SWEEP", 75.0))
        if (h[-1] > swing_hi * 1.001) and (c[-1] < o[-1]) and (near <= 1.05):
            candidates.append(("short", "SWEEP", 75.0))

    if not candidates:
        return None
    side, entry_type, strength = max(candidates, key=lambda x: x[2])
    return side, entry_type, float(np.clip(strength, 0.0, 120.0))

