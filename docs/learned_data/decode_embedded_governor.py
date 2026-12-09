#!/usr/bin/env python3
"""Decode the prebuilt Governor research dataset embedded in the legacy strategy.

The legacy file stores 2,468 completed trade outcomes as a zlib-compressed,
base85-encoded JSON literal:
    EMBEDDED_PREBUILT_GOVERNOR_HISTORY_B85

Each row carries the indicator values at entry (RSI, ADX, ATR ratio, EMA slopes,
MACD/Supertrend state, candle geometry, market trend, breakout context,
volatility state) plus the realized reward in R and the S/R level.

Usage:
    python3 decode_embedded_governor.py [source.py] [out_dir]
Defaults to the v21 legacy file and this folder.
"""
import sys, os, re, json, base64, zlib
from collections import Counter, defaultdict

DEFAULT_SRC = "/home/local-ai/v21/v14 strategy/V14_P3_LOG_SHADOW_HANDOFF_FIXED.py.bak"
VAR = "EMBEDDED_PREBUILT_GOVERNOR_HISTORY_B85"


def extract_blob(path):
    text = open(path, "r", errors="ignore").read()
    m = re.search(VAR + r"\s*=\s*\(?(.*?)\n(?=[A-Z_]{3,}\s*=)", text, re.S)
    if not m:
        raise SystemExit("could not find " + VAR)
    chunks = re.findall(r"['\"]((?:[^'\"\\]|\\.)*)['\"]", m.group(1))
    return "".join(chunks)


def main(src=DEFAULT_SRC, out=os.path.dirname(os.path.abspath(__file__))):
    rows = json.loads(zlib.decompress(base64.b85decode(extract_blob(src).encode())).decode())
    os.makedirs(out, exist_ok=True)

    with open(os.path.join(out, "prebuilt_governor_samples.json"), "w") as fh:
        json.dump(rows, fh, indent=1)

    # Flat CSV for spreadsheet / quick scanning.
    cols = ["entry_ts", "exit_ts", "side", "pattern", "sr_level", "source", "reward_r",
            "adx", "atr_ratio", "rsi14", "rsi14_delta3", "rsi_regime", "rsi_momentum",
            "supertrend_direction", "macd_state", "candle_structure",
            "ema20_slope_pct", "ema50_slope_pct", "candle_body_pct",
            "upper_wick_pct", "lower_wick_pct", "recent_range_atr",
            "market_trend", "breakout_context", "volatility_state"]
    with open(os.path.join(out, "prebuilt_governor_samples.csv"), "w") as fh:
        fh.write(",".join(cols) + "\n")
        for r in rows:
            fh.write(",".join(str(r.get(c, "")) for c in cols) + "\n")

    # Per-signature stats: what win rate does each indicator context earn?
    def bucket(key):
        agg = defaultdict(lambda: {"n": 0, "wins": 0, "r_sum": 0.0})
        for r in rows:
            k = r.get(key)
            a = agg[k]
            a["n"] += 1
            rw = float(r.get("reward_r", 0.0) or 0.0)
            a["r_sum"] += rw
            if rw > 0:
                a["wins"] += 1
        return {str(k): {"n": v["n"], "wr_pct": round(100 * v["wins"] / v["n"], 1),
                         "avg_r": round(v["r_sum"] / v["n"], 3)} for k, v in agg.items()}

    stats = {
        "total": len(rows),
        "by_source": dict(Counter(r.get("source") for r in rows)),
        "by_pattern": dict(Counter(r.get("pattern") for r in rows)),
        "by_sr_level": dict(Counter(r.get("sr_level") for r in rows)),
        "by_side": {"long" if r.get("side") == 1 else "short": 0 for r in []},
        "buckets": {k: bucket(k) for k in
                    ("side", "pattern", "sr_level", "adx", "atr_ratio", "rsi_regime",
                     "rsi_momentum", "supertrend_direction", "macd_state",
                     "candle_structure", "market_trend", "breakout_context",
                     "volatility_state")},
    }
    sides = Counter("long" if r.get("side") == 1 else "short" for r in rows)
    stats["by_side"] = dict(sides)
    with open(os.path.join(out, "prebuilt_governor_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1)

    print(f"decoded {len(rows)} samples -> {out}")
    print("source:", dict(Counter(r.get('source') for r in rows)))
    for fld in ("rsi_regime", "supertrend_direction", "market_trend", "volatility_state", "breakout_context"):
        print(fld + ":", {k: (v['n'], v['wr_pct']) for k, v in stats['buckets'][fld].items()})


if __name__ == "__main__":
    main(*sys.argv[1:3])
