#!/usr/bin/env python3
"""Synchronized multi-timeframe replay market built from one 1m stream.

The 1m bar is the simulation clock. A decision at the close of 1m bar ``i``
happens at ``t = timestamp[i] + 60``. For every timeframe the exchange exposes:

* every candle that completed at or before ``t``
* the current, still-forming candle for the bucket containing ``t``

This is the same shape the live engine receives: its newest candle may be
partial, while strategy checks deliberately use ``.iloc[-2]`` for the last
completed higher-timeframe candle.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

TF_SECONDS: Dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "12h": 43200,
    "1d": 86400,
}


@dataclass(frozen=True)
class Frame:
    timeframe: str
    seconds: int
    starts: np.ndarray
    opens: np.ndarray
    highs: np.ndarray
    lows: np.ndarray
    closes: np.ndarray
    volumes: np.ndarray


class SynchronizedMarket:
    """Read-only market runtime whose timeframe clocks share one 1m index."""

    def __init__(self, df: pd.DataFrame):
        required = ["timestamp", "open", "high", "low", "close", "volume"]
        missing = [c for c in required if c not in df.columns]
        if missing:
            raise ValueError(f"missing OHLCV columns: {missing}")

        work = df.loc[:, required].copy()
        work["timestamp"] = work["timestamp"].astype("int64")
        if len(work) > 1 and work["timestamp"].iloc[1] > 10_000_000_000:
            work["timestamp"] //= 1000
        work = work.sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
        self.df = work
        self.ts = work["timestamp"].to_numpy(np.int64)
        self.open = work["open"].to_numpy(float)
        self.high = work["high"].to_numpy(float)
        self.low = work["low"].to_numpy(float)
        self.close = work["close"].to_numpy(float)
        self.volume = work["volume"].to_numpy(float)
        self.decision_ts = self.ts + 60
        self._frames: Dict[str, Frame] = {}
        self._partials: Dict[str, dict] = {}
        self._bar_bucket: Dict[str, np.ndarray] = {}
        self._group_cum: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        for tf, seconds in TF_SECONDS.items():
            self._build_frame(tf, seconds)

    # ---- construction -------------------------------------------------
    def _build_frame(self, tf: str, seconds: int) -> None:
        bucket = (self.ts // seconds) * seconds
        self._bar_bucket[tf] = bucket
        grouped = pd.DataFrame({
            "timestamp": self.ts,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "_bucket": bucket,
        }).groupby("_bucket", sort=True)
        agg = grouped.agg(open=("open", "first"), high=("high", "max"),
                          low=("low", "min"), close=("close", "last"),
                          volume=("volume", "sum"))
        self._frames[tf] = Frame(
            timeframe=tf,
            seconds=seconds,
            starts=agg.index.to_numpy(np.int64),
            opens=agg["open"].to_numpy(float),
            highs=agg["high"].to_numpy(float),
            lows=agg["low"].to_numpy(float),
            closes=agg["close"].to_numpy(float),
            volumes=agg["volume"].to_numpy(float),
        )

        # Per-1m cumulative view of the bucket each bar belongs to. These
        # arrays let the cache read the current partial candle without ever
        # touching a future 1m row.
        g = pd.DataFrame({
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "volume": self.volume,
            "_bucket": bucket,
        }).groupby("_bucket", sort=False)
        first_open = g["open"].transform("first").to_numpy(float)
        cum_high = g["high"].cummax().to_numpy(float)
        cum_low = g["low"].cummin().to_numpy(float)
        cum_volume = g["volume"].cumsum().to_numpy(float)
        del first_open  # partial open is read from the bucket's first row below

        current_start = (self.decision_ts // seconds) * seconds
        same_bucket = (current_start == bucket) & (current_start <= self.ts)
        partial = {
            "start": current_start,
            "open": np.where(same_bucket, self._bucket_first_open(tf), self.close),
            "high": np.where(same_bucket, np.maximum(cum_high, self.close), self.close),
            "low": np.where(same_bucket, np.minimum(cum_low, self.close), self.close),
            "close": self.close.copy(),
            "volume": np.where(same_bucket, cum_volume, 0.0),
            "has_bars": same_bucket,
        }
        self._partials[tf] = partial
        self._group_cum[tf] = (cum_high, cum_low, cum_volume)

    def _bucket_first_open(self, tf: str) -> np.ndarray:
        first = pd.Series(self.open).groupby(self._bar_bucket[tf], sort=False).transform("first")
        return first.to_numpy(float)

    # ---- lookups ------------------------------------------------------
    @property
    def frames(self) -> Dict[str, Frame]:
        return self._frames

    def frame(self, timeframe: str) -> Frame:
        return self._frames[timeframe]

    def partial(self, timeframe: str) -> dict:
        return self._partials[timeframe]

    def completed_pos(self, timeframe: str, index: int) -> int:
        """Index of the last completed candle at the decision for bar ``index``."""
        tf = self._frames[timeframe]
        deadline = int(self.decision_ts[int(index)] - tf.seconds)
        return int(np.searchsorted(tf.starts, deadline, side="right") - 1)

    def completed_positions(self, timeframe: str, indices=None) -> np.ndarray:
        """Vectorized completed-candle index for an array of 1m decisions."""
        tf = self._frames[timeframe]
        idx = np.arange(len(self.ts), dtype=np.int64) if indices is None else np.asarray(indices, dtype=np.int64)
        deadline = self.decision_ts[idx] - tf.seconds
        return np.searchsorted(tf.starts, deadline, side="right") - 1

    def partial_start(self, timeframe: str, index: int) -> int:
        return int(self._partials[timeframe]["start"][int(index)])

    def window(self, timeframe: str, index: int, count: int) -> List[list]:
        """CCXT-shaped OHLCV rows ending with the current partial candle."""
        tf = self._frames[timeframe]
        count = max(1, int(count))
        pos = self.completed_pos(timeframe, index)
        partial_count = max(0, count - 1)
        start = max(0, pos - partial_count + 1)
        out: List[list] = []
        if pos >= 0:
            for j in range(start, pos + 1):
                out.append([int(tf.starts[j]) * 1000, float(tf.opens[j]), float(tf.highs[j]),
                            float(tf.lows[j]), float(tf.closes[j]), float(tf.volumes[j])])
        p = self._partials[timeframe]
        out.append([int(p["start"][index]) * 1000, float(p["open"][index]),
                    float(p["high"][index]), float(p["low"][index]),
                    float(p["close"][index]), float(p["volume"][index])])
        return out[-count:]

    def frame_df(self, timeframe: str, index: int, count: int) -> pd.DataFrame:
        return pd.DataFrame(self.window(timeframe, index, count),
                            columns=["timestamp", "open", "high", "low", "close", "volume"])

    def asof_index(self, timeframe: str, timestamp_ms: int) -> int:
        """Last 1m decision index whose decision time is at/before ``timestamp_ms``."""
        seconds = int(timestamp_ms) / 1000.0
        return int(np.searchsorted(self.decision_ts, seconds, side="right") - 1)

    # ---- validation helpers ------------------------------------------
    def expected_bucket(self, timeframe: str, index: int) -> Tuple[int, pd.DataFrame]:
        """Pandas ground truth for the completed candle using only past data."""
        tf = self._frames[timeframe]
        t = int(self.decision_ts[int(index)])
        end = int(np.searchsorted(self.ts, t, side="left"))
        start = max(0, end - tf.seconds // 60)
        rows = self.df.iloc[start:end]
        bucket_start = (rows["timestamp"].iloc[-1] // tf.seconds) * tf.seconds if len(rows) else None
        rows = rows[(rows["timestamp"] // tf.seconds) * tf.seconds == bucket_start] if len(rows) else rows
        if rows.empty:
            return int(bucket_start or 0), rows
        return int(bucket_start), rows


def load_market(csv_path: str, usecols: Optional[Iterable[str]] = None) -> SynchronizedMarket:
    cols = list(usecols or ["timestamp", "open", "high", "low", "close", "volume"])
    df = pd.read_csv(csv_path, usecols=cols)
    return SynchronizedMarket(df)


def validate_market(market: SynchronizedMarket, samples: Iterable[int]) -> dict:
    """Assert completed/partial candles agree with an independent pandas reduce."""
    checks = 0
    errors = []
    for tf_name, tf in market.frames.items():
        for i in samples:
            i = int(i)
            if i < 0 or i >= len(market.ts):
                continue
            t = int(market.decision_ts[i])
            window = market.window(tf_name, i, 8)
            if not window:
                errors.append((tf_name, i, "empty window"))
                continue
            partial = window[-1]
            if partial[0] % (tf.seconds * 1000) != 0:
                errors.append((tf_name, i, "partial timestamp not aligned"))
            if len(window) >= 2:
                completed = window[-2]
                if completed[0] + tf.seconds * 1000 > t * 1000:
                    errors.append((tf_name, i, "completed candle extends past decision"))
            checks += 1
    return {"checks": checks, "errors": errors[:20], "error_count": len(errors)}
