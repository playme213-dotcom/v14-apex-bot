"""Liquidation history loader for offline replay testing.

The live guard consumes rolling 24h long/short totals. XOOMAR provides hourly
per-symbol totals back to July 2026, so the offline tester can rebuild the same
rolling totals causally for each 1m bar.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

_LIQ_CACHE: Optional[Dict[int, Tuple[float, float]]] = None


def fetch_xoomar_history(symbol: str = "SOLUSDT",
                         start: str = "2026-07-03",
                         end: str = "2026-11-25",
                         limit: int = 5000) -> Dict[int, Tuple[float, float]]:
    """Fetch hourly long/short liquidation totals, keyed by UTC hour start."""
    url = (f"https://xoomar.com/api/markets/liquidations/history"
           f"?symbol={symbol}&from={start}&to={end}&limit={limit}")
    req = urllib.request.Request(url, headers={"User-Agent": "v14-liq-tester"})
    with urllib.request.urlopen(req, timeout=60) as response:
        payload = json.loads(response.read().decode("utf-8"))
    rows = payload.get("data") or []
    out: Dict[int, Tuple[float, float]] = {}
    for row in rows:
        stamp = str(row.get("hour", ""))
        if not stamp:
            continue
        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        key = int(dt.timestamp())
        out[key] = (float(row.get("longUsd", 0.0) or 0.0),
                    float(row.get("shortUsd", 0.0) or 0.0))
    return out


def load_liquidation_map(csv_path: str = "sim/liquidation_history.csv"
                         ) -> Dict[int, Tuple[float, float]]:
    """Load a local hourly liquidation CSV (hour,long_usd,short_usd)."""
    global _LIQ_CACHE
    if _LIQ_CACHE is not None:
        return _LIQ_CACHE
    path = Path(csv_path)
    if not path.is_file():
        print(f"[LIQ] CSV not found at {path}; liquidation guard disabled")
        _LIQ_CACHE = {}
        return _LIQ_CACHE
    out: Dict[int, Tuple[float, float]] = {}
    with open(path, newline="") as handle:
        import csv
        reader = csv.DictReader(handle)
        for row in reader:
            stamp = row.get("hour", "")
            if not stamp:
                continue
            dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            out[int(dt.timestamp())] = (float(row.get("long_usd", 0.0) or 0.0),
                                        float(row.get("short_usd", 0.0) or 0.0))
    _LIQ_CACHE = out
    print(f"[LIQ] Loaded {len(out)} hourly rows")
    return out


def rolling_liquidation_totals(ts_seconds: float,
                               history: Dict[int, Tuple[float, float]],
                               window_hours: int = 6,
                               require_full: bool = True
                               ) -> Optional[Tuple[float, float]]:
    """Return the rolling long/short totals ending at ``ts_seconds``.

    The default window is 6h: the live guard compares the current 6h impulse
    against its trailing baseline, which reacts within a session instead of
    smoothing a liquidation cascade into a 24h average.
    """
    if not history:
        return None
    end = int(ts_seconds // 3600 * 3600)
    long_usd = 0.0
    short_usd = 0.0
    found = 0
    for hour in range(end - (window_hours - 1) * 3600, end + 1, 3600):
        value = history.get(hour)
        if value is not None:
            long_usd += value[0]
            short_usd += value[1]
            found += 1
    if require_full and found < window_hours:
        return None
    if found == 0:
        return None
    return long_usd, short_usd
