"""Independent live support/resistance detection for price reaction.

The historical watchlist is useful context, but it cannot describe a newly
forming level.  This detector builds zones only from recent completed candles
and scores each candidate with four independent pieces of evidence:

  1. Signed delta proxy (volume-weighted candle body direction)
  2. Volume concentration relative to the prior 20-bar baseline
  3. TPO time acceptance (distinct time buckets spent at the level)
  4. Candle reaction/rejection (wick and body response in the approach direction)

Price bins are volatility-scaled, weak/single-touch bins are discarded, and the
last (forming) candle is ignored to reduce live noise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class LiveSRConfig:
    lookback_bars: int = 240
    min_bars: int = 50
    zone_pct: float = 0.0025
    approach_bars: int = 8
    tpo_bucket_secs: int = 3600
    min_touches: int = 4
    min_tpo_buckets: int = 2
    min_touch_gap_bars: int = 5
    min_score: float = 0.45


class LiveSRDetector:
    """Build current reaction zones from the latest completed OHLCV candles."""

    def __init__(self, config: Optional[LiveSRConfig] = None):
        self.config = config or LiveSRConfig()

    @staticmethod
    def _clip(value: float, low: float = 0.0, high: float = 1.0) -> float:
        try:
            value = float(value)
        except (TypeError, ValueError):
            return low
        if not math.isfinite(value):
            return low
        return max(low, min(high, value))

    def detect(self, df: pd.DataFrame, current_price: float = 0.0) -> List[dict]:
        if df is None or len(df) < self.config.min_bars + 1:
            return []
        required = {"open", "high", "low", "close", "volume"}
        if not required.issubset(set(df.columns)):
            return []

        # Engine frames include the forming candle last; never let partial-candle
        # wicks or volume create a live level.
        done = df.tail(self.config.lookback_bars + 1).iloc[:-1].reset_index(drop=True)
        if len(done) < self.config.min_bars:
            return []

        numeric = done[["open", "high", "low", "close", "volume"]].apply(
            pd.to_numeric, errors="coerce").to_numpy(dtype=float)
        valid = np.isfinite(numeric).all(axis=1)
        valid &= (numeric[:, :4] > 0).all(axis=1)
        valid &= numeric[:, 1] >= numeric[:, 2]
        valid &= numeric[:, 4] >= 0
        done = done.iloc[np.flatnonzero(valid)].reset_index(drop=True)
        if len(done) < self.config.min_bars:
            return []

        open_ = done["open"].to_numpy(dtype=float)
        high = done["high"].to_numpy(dtype=float)
        low = done["low"].to_numpy(dtype=float)
        close = done["close"].to_numpy(dtype=float)
        volume = done["volume"].to_numpy(dtype=float)
        if not np.isfinite(close).all() or (close <= 0).any():
            return []

        n = len(done)
        price = float(current_price or close[-1])
        if price <= 0:
            price = float(close[-1])
        rng = np.maximum(high - low, np.maximum(price, 1e-9) * 1e-8)
        body = np.clip((close - open_) / rng, -1.0, 1.0)
        upper_wick = np.clip((high - np.maximum(open_, close)) / rng, 0.0, 1.0)
        lower_wick = np.clip((np.minimum(open_, close) - low) / rng, 0.0, 1.0)
        delta = volume * body

        prev_close = np.r_[close[0], close[:-1]]
        tr = np.maximum(high - low, np.maximum(
            np.abs(high - prev_close), np.abs(low - prev_close)))
        atr = pd.Series(tr).rolling(14, min_periods=5).median().to_numpy(float)
        atr = np.where(np.isfinite(atr) & (atr > 0), atr, price * 0.005)

        avg_volume = (
            pd.Series(volume).rolling(20, min_periods=5).mean().shift(1)
            .to_numpy(float)
        )
        volume_ratio = volume / np.maximum(avg_volume, 1e-9)
        volume_ratio = np.where(np.isfinite(volume_ratio), volume_ratio, 1.0)

        zone_width = max(price * self.config.zone_pct, float(np.median(atr[-14:])) * 0.6)
        zone_width = float(np.clip(zone_width, price * 0.002, price * 0.010))
        centers = np.round(close / zone_width) * zone_width

        if "timestamp" in done.columns:
            ts = done["timestamp"].to_numpy(dtype=np.int64)
            if len(ts) and np.max(ts) > 100_000_000_000:
                ts = ts // 1000
        else:
            ts = np.arange(n, dtype=np.int64) * 60

        buckets: Dict[float, dict] = {}
        approach_bars = max(2, int(self.config.approach_bars))
        sweep_threshold = price * 0.0015
        last_center: Optional[float] = None
        last_touch_idx: Dict[float, int] = {}
        for i in range(approach_bars, n):
            center = round(float(centers[i]), 6)
            change = float(close[i] - close[i - approach_bars])
            if change > price * 0.0003:
                approach = "UP"
            elif change < -price * 0.0003:
                approach = "DOWN"
            else:
                last_center = center
                continue

            # A touch is a revisit after leaving the bin, not every consecutive
            # candle that happens to close near the same level. The gap guard
            # also prevents a brief 2-bar flicker from becoming a second touch.
            if center == last_center:
                continue
            previous_touch = last_touch_idx.get(center)
            if (previous_touch is not None
                    and i - previous_touch < max(1, self.config.min_touch_gap_bars)):
                last_center = center
                continue

            lo = center - zone_width / 2.0
            hi = center + zone_width / 2.0
            reaction = (max(float(upper_wick[i]), max(float(-body[i]), 0.0))
                        if approach == "DOWN"
                        else max(float(lower_wick[i]), max(float(body[i]), 0.0)))
            if approach == "DOWN":
                is_sweep = bool(low[i] < lo - sweep_threshold)
            else:
                is_sweep = bool(high[i] > hi + sweep_threshold)

            item = buckets.get(center)
            if item is None:
                item = {
                    "zone_center": center,
                    "zone_lo": lo,
                    "zone_hi": hi,
                    "touches": 0,
                    "approach_up": 0,
                    "approach_down": 0,
                    "reaction_sum": 0.0,
                    "volume_sum": 0.0,
                    "delta_sum": 0.0,
                    "volume_ratio_sum": 0.0,
                    "approach_speed_sum": 0.0,
                    "sweeps": 0,
                    "tpo_buckets": set(),
                }
                buckets[center] = item
            item["touches"] += 1
            item["approach_up" if approach == "UP" else "approach_down"] += 1
            item["reaction_sum"] += reaction
            item["volume_sum"] += float(max(volume[i], 0.0))
            item["delta_sum"] += float(delta[i])
            item["volume_ratio_sum"] += float(np.clip(volume_ratio[i], 0.0, 4.0))
            item["approach_speed_sum"] += float(min(
                abs(change) / max(float(atr[i]), 1e-9), 10.0))
            item["sweeps"] += int(is_sweep)
            item["tpo_buckets"].add(int(ts[i] // self.config.tpo_bucket_secs))
            last_center = center
            last_touch_idx[center] = i

        zones: List[dict] = []
        for item in buckets.values():
            touches = int(item["touches"])
            if touches < self.config.min_touches:
                continue
            tpo_count = len(item["tpo_buckets"])
            if tpo_count < self.config.min_tpo_buckets:
                continue

            bias = ("SUPPORT" if item["approach_up"] >= item["approach_down"]
                    else "RESISTANCE")
            avg_reaction = item["reaction_sum"] / touches
            reaction_score = self._clip(avg_reaction / 0.65)
            volume_sum = max(item["volume_sum"], 1e-9)
            delta_balance = self._clip(item["delta_sum"] / volume_sum, -1.0, 1.0)
            aligned_delta = delta_balance if bias == "SUPPORT" else -delta_balance
            delta_score = self._clip(0.5 + 0.5 * aligned_delta)
            avg_volume_ratio = item["volume_ratio_sum"] / touches
            volume_score = self._clip(avg_volume_ratio / 1.5)
            tpo_score = self._clip(tpo_count / 6.0)
            score = (
                0.34 * reaction_score
                + 0.24 * tpo_score
                + 0.20 * volume_score
                + 0.22 * delta_score
            )
            if score < self.config.min_score:
                continue

            sweep_rate = item["sweeps"] / touches
            breakout_risk = bool(
                (sweep_rate >= 0.30 and avg_volume_ratio >= 1.5
                 and reaction_score < 0.55)
                or (aligned_delta < -0.25 and avg_volume_ratio >= 1.3)
            )
            reversal_confidence = score * (0.5 if breakout_risk else 1.0)
            residual = self._clip(1.0 - reaction_score)
            continuation_share = (0.75 if breakout_risk
                                  else 0.25 * sweep_rate)
            continue_rate = self._clip(residual * continuation_share)
            chop_rate = self._clip(residual - continue_rate)
            zones.append({
                "source": "LIVE",
                "zone_center": round(float(item["zone_center"]), 6),
                "zone_lo": round(float(item["zone_lo"]), 6),
                "zone_hi": round(float(item["zone_hi"]), 6),
                "bias": bias,
                "touches": touches,
                "reversal_rate": round(score, 4),
                "bounce_rate": round(reaction_score, 4),
                "reject_rate": round(min(reaction_score, sweep_rate), 4),
                "continue_rate": round(continue_rate, 4),
                "chop_rate": round(chop_rate, 4),
                "approach_up": int(item["approach_up"]),
                "approach_down": int(item["approach_down"]),
                "sweeps": int(item["sweeps"]),
                "avg_volume_ratio": round(avg_volume_ratio, 4),
                "avg_approach_speed": round(item["approach_speed_sum"] / touches, 4),
                "sweep_rate": round(sweep_rate, 4),
                "breakout_risk": breakout_risk,
                "reversal_confidence": round(reversal_confidence, 4),
                "tpo_count": tpo_count,
                "tpo_density": round(touches / max(tpo_count, 1), 2),
                "tpo_accepted": bool(tpo_count >= 3),
                "delta_balance": round(delta_balance, 4),
                "live_score": round(score, 4),
            })

        zones.sort(key=lambda zone: float(zone["zone_center"]))
        return zones
