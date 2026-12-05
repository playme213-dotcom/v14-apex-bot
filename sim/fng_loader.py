"""Fear & Greed loader for offline replay testing.

Loads daily FNG values from a local CSV and forward-fills them to each 1m bar.
Real FNG is daily only; there is no free intraday feed.
"""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

_FNG_CACHE: Optional[Dict[str, Tuple[int, str]]] = None


def load_fear_greed_map(csv_path: str = "sim/fear_greed_history.csv") -> Dict[str, Tuple[int, str]]:
    """Return dict: 'YYYY-MM-DD' -> (value, classification)."""
    global _FNG_CACHE
    if _FNG_CACHE is not None:
        return _FNG_CACHE

    p = Path(csv_path)
    if not p.is_file():
        print(f"[FNG] CSV not found at {p}; using neutral default 50")
        _FNG_CACHE = {}
        return _FNG_CACHE

    m: Dict[str, Tuple[int, str]] = {}
    with open(p, newline="") as f:
        import csv as _csv
        reader = _csv.DictReader(f)
        for row in reader:
            m[row["date"]] = (int(row["value"]), row["classification"])

    _FNG_CACHE = m
    print(f"[FNG] Loaded {len(m)} daily values ({min(m.keys())} to {max(m.keys())})")
    return m


def fng_for_ts(ts_ms: float, fng_map: Dict[str, Tuple[int, str]]) -> Tuple[int, str]:
    """Get FNG value for a 1m bar timestamp. Forward-fill the daily value."""
    if not fng_map:
        return 50, "neutral"
    try:
        ts_s = ts_ms / 1000.0 if ts_ms > 1e12 else ts_ms
        date = datetime.fromtimestamp(ts_s, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return 50, "neutral"
    return fng_map.get(date, (50, "neutral"))


def fng_multiplier(value: int, direction: str,
                   max_mult: float = 1.25, min_mult: float = 0.75,
                   greed_threshold: int = 70, fear_threshold: int = 30) -> float:
    """Compute a conviction/size multiplier from F&G.

    Short-biased book: greed amplifies shorts/throttles longs; fear does the reverse.
    Neutral zone (fear_threshold < value < greed_threshold) returns 1.0.
    """
    if value >= greed_threshold:
        # Extreme greed: amplify shorts, throttle longs
        strength = (value - greed_threshold) / (100 - greed_threshold)  # 0..1
        mult = 1.0 + strength * (max_mult - 1.0)
        return mult if direction == "short" else min_mult + (1.0 - min_mult) * (1.0 - strength)
    elif value <= fear_threshold:
        # Extreme fear: amplify longs, throttle shorts
        strength = (fear_threshold - value) / fear_threshold  # 0..1
        mult = 1.0 + strength * (max_mult - 1.0)
        return mult if direction == "long" else min_mult + (1.0 - min_mult) * (1.0 - strength)
    else:
        return 1.0
