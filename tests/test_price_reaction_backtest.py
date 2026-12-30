"""Focused test for the price-reaction zone backtest export.

Verifies the backtest script produces a watchable zone list where every zone
carries center, bias, touches, reversal rate, and next-lower reach probability.
Uses a small synthetic 1m CSV so it stays fast and hermetic.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from scripts.backtest_price_reaction import run_backtest


def _write_synth_csv(tmp_path: Path, n: int = 1000, base: float = 100.0) -> Path:
    path = tmp_path / "synth_1m.csv"
    rng = np.random.default_rng(7)
    closes = base + rng.standard_normal(n).cumsum() * 0.05
    rows = []
    for i, c in enumerate(closes):
        o = c + rng.uniform(-0.02, 0.02)
        h = max(o, c) + rng.uniform(0, 0.03)
        l = min(o, c) - rng.uniform(0, 0.03)
        v = rng.uniform(100, 2000)
        rows.append({
            "timestamp": 1764028800 + i * 60,
            "datetime": f"2025-11-25T00:{i//60:02d}:{i%60:02d}+00:00",
            "open": round(o, 4),
            "high": round(h, 4),
            "low": round(l, 4),
            "close": round(c, 4),
            "volume": round(v, 4),
            "quote_volume": round(v * c, 2),
            "trades_count": int(rng.integers(1, 50)),
        })
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return path


def test_backtest_export_writes_watchable_zones(tmp_path):
    csv_path = _write_synth_csv(tmp_path, n=1000)
    notes_path = tmp_path / "notes" / "price_reaction_zones.md"

    summary = run_backtest(
        csv_path, notes_path,
        lookback_bars=120, step_bars=30, horizon_bars=60,
        min_score=0.45, min_occurrences=1,
    )

    assert notes_path.is_file(), "notes file must be written"
    text = notes_path.read_text(encoding="utf-8")
    assert "Watchable zones" in text
    assert "next_lower_reach_prob" in text

    zones = summary["zones"]
    assert zones, "should export at least one zone"
    for z in zones:
        assert z["zone_center"] is not None
        assert z["bias"] in ("SUPPORT", "RESISTANCE")
        assert isinstance(z["touches"], int) and z["touches"] >= 1
        assert 0.0 <= z["reversal_rate"] <= 1.0
        assert "next_lower_reach_probability" in z
        assert "next_lower_reach_attempts" in z
        assert "next_lower_reach_horizon_bars" in z

    assert summary["bars"] == 1000
    assert summary["lookback_bars"] == 120
    assert summary["step_bars"] == 30
    assert summary["horizon_bars"] == 60

    # Deterministic: same inputs -> same counts.
    summary2 = run_backtest(
        csv_path, tmp_path / "notes2.md",
        lookback_bars=120, step_bars=30, horizon_bars=60,
        min_score=0.45, min_occurrences=1,
    )
    assert summary2["distinct_levels"] == summary["distinct_levels"]
    assert summary2["total_zone_detections"] == summary["total_zone_detections"]
