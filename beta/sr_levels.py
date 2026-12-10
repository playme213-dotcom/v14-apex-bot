"""Per-timeframe support/resistance map for the Governor strategies.

Each timeframe gets its own level set built only from **completed** candles of
that timeframe, so a strategy bound to 15m reads 15m swings, a 1h strategy
reads 1h swings, and so on. Nothing here looks at the forming candle.

Levels are anchored pivots (fractal highs/lows) plus the prior session high /
low, ranked by how recently they formed. The nearest level above price is the
active resistance (R1, R2, ... going up); the nearest level below price is the
active support (S1, S2, ... going down). The label a strategy sees -- R1, R2,
S1, S2 -- therefore means "the 1st/2nd level of *this* timeframe", which is
exactly the ``sr_level`` bucket the Governor learned its edges on.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

# Pivot strength: a fractal high/low must beat this many bars on each side.
PIVOT_LOOKBACK = int(__import__("os").getenv("SR_PIVOT_LOOKBACK", "3"))
# Maximum completed candles scanned per timeframe (keeps replay cheap).
SR_WINDOW = int(__import__("os").getenv("SR_WINDOW", "180"))
# Number of levels kept on each side of price.
SR_MAX_LEVELS = int(__import__("os").getenv("SR_MAX_LEVELS", "3"))
# Two swings within this fraction of price are treated as one level.
SR_MERGE_PCT = float(__import__("os").getenv("SR_MERGE_PCT", "0.0015"))
# Bollinger 20 bands double as dynamic S/R on every timeframe.
BB_PERIOD = int(__import__("os").getenv("SR_BB_PERIOD", "20"))
BB_MULT = float(__import__("os").getenv("SR_BB_MULT", "2.0"))
BB_PREFIX_R = "BBR"
BB_PREFIX_S = "BBS"



@dataclass(frozen=True)
class SRMap:
    """Resistance/support ladder for one timeframe at one decision point."""
    timeframe: str
    price: float
    resistances: Tuple[float, ...]   # ascending: R1 nearest above, then R2, R3
    supports: Tuple[float, ...]      # descending: S1 nearest below, then S2, S3
    bb_upper: Optional[float] = None
    bb_lower: Optional[float] = None

    def level(self, label: str) -> Optional[float]:
        if not label:
            return None
        side = label[0].upper()
        try:
            rank = int(label[1:])
        except (ValueError, IndexError):
            return None
        ladder = self.resistances if side == "R" else self.supports
        if 1 <= rank <= len(ladder):
            return float(ladder[rank - 1])
        return None


def _merge(levels: Sequence[float], price: float) -> List[float]:
    """Drop levels within ``SR_MERGE_PCT`` of each other, keeping the newest."""
    merged: List[float] = []
    for value in levels:
        if value <= 0:
            continue
        if any(abs(value - kept) <= SR_MERGE_PCT * price for kept in merged):
            continue
        merged.append(float(value))
    return merged


def _pivots(high: np.ndarray, low: np.ndarray, strength: int) -> Tuple[List[float], List[float]]:
    highs: List[float] = []
    lows: List[float] = []
    n = len(high)
    for i in range(strength, n - strength):
        window_h = high[i - strength:i + strength + 1]
        window_l = low[i - strength:i + strength + 1]
        if high[i] >= window_h.max() - 1e-9:
            highs.append(float(high[i]))
        if low[i] <= window_l.min() + 1e-9:
            lows.append(float(low[i]))
    return highs, lows


def build_sr_map(df_tf: pd.DataFrame, price: float,
                 timeframe: str = "") -> SRMap:
    """Build an :class:`SRMap` from one timeframe's completed candles.

    ``df_tf`` must contain ``high``/``low`` columns, newest candle last, and
    should already have the forming candle removed (callers pass ``.iloc[:-1]``
    for live frames). The most recent candles are weighted first when ranking.
    """
    if df_tf is None or len(df_tf) < 2 * PIVOT_LOOKBACK + 2 or price <= 0:
        return SRMap(timeframe, float(price or 0.0), (), ())
    done = df_tf.tail(SR_WINDOW)
    high = done["high"].to_numpy(float)
    low = done["low"].to_numpy(float)
    piv_h, piv_l = _pivots(high, low, PIVOT_LOOKBACK)
    # Prior session extremes act as structural levels too.
    piv_h.append(float(done["high"].max()))
    piv_l.append(float(done["low"].min()))
    # Bollinger 20 bands as dynamic support/resistance.
    close = done["close"].to_numpy(float)
    if len(close) >= BB_PERIOD:
        sma = pd.Series(close).rolling(BB_PERIOD).mean().to_numpy(float)
        sd = pd.Series(close).rolling(BB_PERIOD).std().to_numpy(float)
        upper = sma[-1] + BB_MULT * sd[-1]
        lower = sma[-1] - BB_MULT * sd[-1]
        if upper > price:
            piv_h.append(float(upper))
        if lower < price:
            piv_l.append(float(lower))
    # Newest swings first so de-duplication keeps the freshest level.
    piv_h.reverse()
    piv_l.reverse()
    resist = _merge([v for v in piv_h if v > price], price)
    support = _merge([v for v in piv_l if v < price], price)
    resist.sort()
    support.sort(reverse=True)
    return SRMap(timeframe, float(price),
                 tuple(resist[:SR_MAX_LEVELS]), tuple(support[:SR_MAX_LEVELS]),
                 bb_upper=float(upper) if 'upper' in locals() else None,
                 bb_lower=float(lower) if 'lower' in locals() else None)


def label_for_price(srmap: SRMap, price: float) -> str:
    """Return the nearest level label (R1/S1...) around ``price``.

    A price within ``SR_TAG_BAND_PCT`` of a level is tagged with that level;
    the band widens with rank so R2/S2 still get tagged a little farther out.
    Bollinger 20 bands are labeled BBR1/BBS1 (etc.) so the Governor learns
    them as distinct cells. An untagged price returns "" (neutral cell).
    """
    band = float(__import__("os").getenv("SR_TAG_BAND_PCT", "0.0035"))
    bb_upper = srmap.bb_upper
    bb_lower = srmap.bb_lower
    best_label, best_dist = "", band
    for prefix, ladder in (("R", srmap.resistances), ("S", srmap.supports)):
        for rank, level in enumerate(ladder, 1):
            dist = abs(price - level) / max(srmap.price, 1e-9)
            allowed = band * (1.0 + 0.5 * (rank - 1))
            if dist <= allowed and dist <= best_dist:
                if prefix == "R" and bb_upper is not None \
                        and abs(level - bb_upper) <= SR_MERGE_PCT * price:
                    best_label = f"{BB_PREFIX_R}{rank}"
                elif prefix == "S" and bb_lower is not None \
                        and abs(level - bb_lower) <= SR_MERGE_PCT * price:
                    best_label = f"{BB_PREFIX_S}{rank}"
                else:
                    best_label = f"{prefix}{rank}"
                best_dist = dist
    return best_label


def sr_context(df_by_tf: Dict[str, pd.DataFrame], price: float,
               timeframe: str) -> Dict[str, object]:
    """Convenience wrapper: map a timeframe's frame to a serialisable dict."""
    df_tf = df_by_tf.get(timeframe)
    if df_tf is None:
        return {"sr_level": "", "sr_resistances": (), "sr_supports": ()}
    srmap = build_sr_map(df_tf.iloc[:-1], price, timeframe)
    return {
        "sr_timeframe": timeframe,
        "sr_level": label_for_price(srmap, price),
        "sr_resistances": srmap.resistances,
        "sr_supports": srmap.supports,
    }
