"""Offline paper training for dedicated SUB markets.

A SUB market must learn from at least one month of its own 1m candles before
the sniper is allowed to open a live short sleeve on it.  Training is causal:
a setup armed on bar ``i`` is filled at the open of ``i + 1`` and exited with
the same fixed SL/TP geometry the live SUB sleeves use.  The resulting reward
multiples are written to that market's local Governor only -- MAIN and copier
learning are never touched.

The module is deliberately exchange-agnostic.  The engine supplies an
``ccxt``-compatible client and a ``plugins`` mapping of strategy metadata.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np
import pandas as pd

TRAIN_SCHEMA = "vultr.sub-market-training.v1"
MINUTE_MS = 60_000
DAY_MINUTES = 1_440

ENTRY_NAMES = {0: "", 1: "BOUNCE", 2: "BREAKOUT", 3: "RETEST",
               4: "FAKEOUT", 5: "SWEEP"}


def normalize_days(value: Any, default: int = 31) -> int:
    try:
        days = int(float(value))
    except (TypeError, ValueError):
        days = int(default)
    return max(20, min(120, days))


def _timestamp_ms(series: pd.Series) -> pd.Series:
    """Normalize seconds or milliseconds to epoch milliseconds."""
    ts = pd.to_numeric(series, errors="coerce")
    if ts.dropna().empty:
        return ts
    scale = 1000.0 if float(ts.max()) < 10_000_000_000 else 1.0
    return ts * scale


def training_coverage(df: pd.DataFrame | None, days: int) -> dict:
    """Return whether ``df`` spans at least one training month.

    Gaps are tolerated, but the window must cover the requested wall-clock
    span and provide at least 80% of the expected 1m bars.  A short fetch can
    therefore never be promoted to ``TRAINED``.
    """
    days = normalize_days(days)
    expected_bars = days * DAY_MINUTES
    if not isinstance(df, pd.DataFrame) or df.empty:
        return {"ok": False, "reason": "no candles", "days": days,
                "bars": 0, "expected_bars": expected_bars,
                "span_days": 0.0, "coverage_pct": 0.0,
                "start_ts": 0, "end_ts": 0}
    timestamps = _timestamp_ms(df.get("timestamp")).dropna()
    if timestamps.empty:
        return {"ok": False, "reason": "missing timestamps", "days": days,
                "bars": int(len(df)), "expected_bars": expected_bars,
                "span_days": 0.0, "coverage_pct": 0.0,
                "start_ts": 0, "end_ts": 0}
    start = int(timestamps.min())
    end = int(timestamps.max())
    span_ms = max(0, end - start) + MINUTE_MS
    span_days = span_ms / (DAY_MINUTES * MINUTE_MS)
    bars = int(len(df))
    coverage_pct = min(100.0, bars / max(expected_bars, 1) * 100.0)
    ok = (span_days >= days * 0.90
          and bars >= int(expected_bars * 0.80)
          and bars >= 500)
    reason = "" if ok else (
        f"need {days}d / {expected_bars} bars, got "
        f"{span_days:.1f}d / {bars} bars")
    return {"ok": bool(ok), "reason": reason, "days": days, "bars": bars,
            "expected_bars": expected_bars, "span_days": round(span_days, 3),
            "coverage_pct": round(coverage_pct, 2),
            "start_ts": start, "end_ts": end}


async def _fetch_timeframe_candles(exchange: Any, market: str,
                                  timeframe: str, minutes: int,
                                  *, limit: int = 1000,
                                  pause: float = 0.12,
                                  now_ms: int | None = None) -> pd.DataFrame:
    """Page through one timeframe, tolerating vendor per-request caps."""
    tf_minutes = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}.get(timeframe, 1)
    step_ms = tf_minutes * MINUTE_MS
    now_ms = int(now_ms or time.time() * 1000)
    since = now_ms - (minutes * MINUTE_MS)
    rows: list[list[float]] = []
    max_requests = max(6, int(minutes / tf_minutes / 800) + 8)
    for _ in range(max_requests):
        try:
            batch = await exchange.fetch_ohlcv(
                market, timeframe=timeframe, since=since, limit=limit)
        except Exception:
            break
        if not batch:
            break
        rows.extend(batch)
        last_ts = int(batch[-1][0])
        if last_ts <= since:
            break
        since = last_ts + step_ms
        if since >= now_ms - step_ms:
            break
        if pause > 0:
            await asyncio.sleep(pause)
    if not rows:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low",
                                     "close", "volume"])
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low",
                                     "close", "volume"])
    df = df.drop_duplicates(subset="timestamp").sort_values("timestamp")
    return df.reset_index(drop=True)


def _upsample_to_1m(df: pd.DataFrame, source_minutes: int) -> pd.DataFrame:
    """Expand 5m/15m/1h candles into a continuous 1m clock.

    Each source candle becomes ``source_minutes`` 1m rows. Open/close walk
    linearly from the source open to its close while high/low/volume are
    distributed across the bucket, so the aggregate resamples back to the
    original OHLCV.  This is used only when the vendor refuses older 1m data;
    the most recent days still use real 1m candles.
    """
    source_minutes = max(1, int(source_minutes))
    if df.empty:
        return df.reset_index(drop=True)
    ts = pd.to_numeric(df["timestamp"], errors="coerce").to_numpy(np.int64)
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    v = df["volume"].to_numpy(float)
    out_ts: list[int] = []
    out_o: list[float] = []
    out_h: list[float] = []
    out_l: list[float] = []
    out_c: list[float] = []
    out_v: list[float] = []
    for idx in range(len(df)):
        base = int(ts[idx])
        start = float(o[idx])
        end = float(c[idx])
        hi = float(h[idx])
        lo = float(l[idx])
        vol = float(v[idx]) / source_minutes
        for k in range(source_minutes):
            frac = (k + 1) / source_minutes
            close_k = start + (end - start) * frac
            open_k = start
            out_ts.append(base + k * MINUTE_MS)
            out_o.append(open_k)
            out_h.append(max(hi, open_k, close_k))
            out_l.append(min(lo, open_k, close_k))
            out_c.append(close_k)
            out_v.append(vol)
    frame = pd.DataFrame({"timestamp": out_ts, "open": out_o, "high": out_h,
                          "low": out_l, "close": out_c, "volume": out_v})
    return frame.drop_duplicates(subset="timestamp").sort_values(
        "timestamp").reset_index(drop=True)


async def fetch_training_candles(exchange: Any, market: str, days: int,
                                 *, limit: int = 1000,
                                 pause: float | None = None) -> pd.DataFrame:
    """Load at least one month of candles, falling back when 1m history is capped.

    Most exchanges return real 1m data.  Gate, however, rejects 1m requests
    older than 10,000 points, so a 31-day window is reconstructed from 5m (or
    15m/1h for longer windows) and the most recent real 1m tail is spliced on
    top.  Training remains causal either way.
    """
    days = normalize_days(days)
    want = days * DAY_MINUTES
    pause = float(os.getenv("SUB_TRAIN_FETCH_PAUSE", "0.12")
                  if pause is None else pause)
    now_ms = int(time.time() * 1000)

    direct = await _fetch_timeframe_candles(
        exchange, market, "1m", days * DAY_MINUTES, limit=limit,
        pause=pause, now_ms=now_ms)
    direct_cov = training_coverage(direct, days)
    if direct_cov.get("ok"):
        return direct.tail(want).reset_index(drop=True)

    # Pick the finest base timeframe whose vendor window can cover the month.
    if days <= 34:
        base_tf, base_minutes = "5m", 5
    elif days <= 100:
        base_tf, base_minutes = "15m", 15
    else:
        base_tf, base_minutes = "1h", 60
    base = await _fetch_timeframe_candles(
        exchange, market, base_tf, days * DAY_MINUTES, limit=limit,
        pause=pause, now_ms=now_ms)
    if base.empty:
        return direct
    frame = _upsample_to_1m(base, base_minutes)

    # Splice the newest real 1m candles over the reconstructed tail.  Gate
    # allows roughly the last 10,000 1m points, so stay under six days.
    recent_days = min(days, 6)
    recent = await _fetch_timeframe_candles(
        exchange, market, "1m", recent_days * DAY_MINUTES, limit=limit,
        pause=pause, now_ms=now_ms)
    if not recent.empty:
        frame = pd.concat([frame, recent], ignore_index=True)
        frame = frame.drop_duplicates(subset="timestamp", keep="last")
        frame = frame.sort_values("timestamp").reset_index(drop=True)
    cutoff = now_ms - MINUTE_MS
    frame = frame[frame["timestamp"] <= cutoff]
    return frame.tail(want).reset_index(drop=True)


def _indicator_vectors(df: pd.DataFrame) -> dict:
    """1m ATR/RSI/volume-ratio vectors aligned with every decision bar."""
    o = df["open"].astype(float)
    h = df["high"].astype(float)
    l = df["low"].astype(float)
    c = df["close"].astype(float)
    v = df["volume"].astype(float)
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()],
                   axis=1).max(axis=1)
    atr = tr.rolling(14, min_periods=14).mean()
    delta = c.diff()
    gain = delta.clip(lower=0.0).rolling(14, min_periods=14).mean()
    loss = (-delta).clip(lower=0.0).rolling(14, min_periods=14).mean()
    rsi = 100.0 - 100.0 / (1.0 + gain / loss.replace(0.0, np.nan))
    vol_base = v.rolling(20, min_periods=5).mean().shift(1)
    vol_ratio = (v / vol_base.replace(0.0, np.nan)).clip(upper=5.0)
    return {
        "open": o.to_numpy(float), "high": h.to_numpy(float),
        "low": l.to_numpy(float), "close": c.to_numpy(float),
        "volume": v.to_numpy(float),
        "atr_pct": (atr / c.replace(0.0, np.nan)).to_numpy(float),
        "rsi": rsi.to_numpy(float),
        "volume_ratio": vol_ratio.to_numpy(float),
    }


def _entry_timing_mask(ind: dict, cfg: Mapping[str, Any],
                       entry_types: np.ndarray | None,
                       side: str = "short") -> np.ndarray:
    """Vectorised approximation of ``_sub_market_entry_timing``.

    The live gate wants a confirmed roll back down: bearish 1m close below
    EMA9, a lower high/low or prior-low break, and price not already extended
    more than ``max_chase_atr`` below its recent high.
    """
    n = len(ind["close"])
    if n == 0:
        return np.zeros(0, dtype=bool)
    enabled = str(cfg.get("entry_timing", True)).strip().lower() not in (
        "0", "false", "no", "off", "")
    if not enabled:
        return np.ones(n, dtype=bool)
    o, h, l, c = (ind["open"], ind["high"], ind["low"], ind["close"])
    ema9 = pd.Series(c).ewm(span=9, adjust=False).mean().to_numpy(float)
    prev_h = np.r_[np.nan, h[:-1]]
    prev_l = np.r_[np.nan, l[:-1]]
    prev_c = np.r_[np.nan, c[:-1]]
    atr = ind["atr_pct"] * c
    valid_atr = np.isfinite(atr) & (atr > 0)
    safe_atr = np.where(valid_atr, atr, 1.0)
    max_chase = max(0.5, float(cfg.get("max_chase_atr", 1.8) or 1.8))
    is_long = str(side or "short").strip().lower() == "long"
    if is_long:
        direction = c > o
        side_of_ema = c > ema9
        rolled = ((h >= prev_h) & (c > prev_c)) | (c > prev_h)
        recent_extreme = pd.Series(l).rolling(
            20, min_periods=5).min().to_numpy(float)
        chase_atr = np.where(
            valid_atr,
            np.maximum(0.0, c - recent_extreme) / safe_atr, 0.0)
        broke_level = c > prev_h
    else:
        direction = c < o
        side_of_ema = c < ema9
        rolled = ((h <= prev_h) & (c < prev_c)) | (c < prev_l)
        recent_extreme = pd.Series(h).rolling(
            20, min_periods=5).max().to_numpy(float)
        chase_atr = np.where(
            valid_atr,
            np.maximum(0.0, recent_extreme - c) / safe_atr, 0.0)
        broke_level = c < prev_l
    not_chasing = (~valid_atr) | (chase_atr <= max_chase)
    mask = direction & side_of_ema & rolled & not_chasing
    if (str(cfg.get("bounce_reject", True)).strip().lower()
            not in ("0", "false", "no", "off", "") and entry_types is not None):
        bar_range = np.maximum(h - l, 1e-12)
        if is_long:
            lower = np.minimum(o, c) - l
            rejection = lower >= bar_range * 0.25
            closing_half = c >= l + bar_range * 0.40
        else:
            upper = h - np.maximum(o, c)
            rejection = upper >= bar_range * 0.25
            closing_half = c <= l + bar_range * 0.60
        bounce_ok = (rejection | broke_level) & closing_half
        mask = np.where(entry_types == 1, mask & bounce_ok, mask)
    return mask


def simulate_training(df: pd.DataFrame, cfg: Mapping[str, Any],
                      plugins: Mapping[str, Mapping[str, Any]],
                      cache: Mapping[str, Any] | None = None,
                      max_hold_min: int = 1440,
                      side: str = "short") -> list[dict]:
    """Walk one month of candles and return closed paper trades for ``side``.

    Only one sleeve may be open per market, matching the live SUB book.  The
    next setup is ignored until the prior trade exits plus the configured
    cooldown, so training does not invent overlapping exposure.
    """
    if not isinstance(df, pd.DataFrame) or len(df) < 60 or not plugins:
        return []
    side = str(side or "short").strip().lower()
    if side not in ("long", "short"):
        side = "short"
    is_long = side == "long"
    wanted_side_code = 1 if is_long else -1
    work = df.reset_index(drop=True)
    if cache is None:
        from sim.feature_cache import build_feature_cache
        cache = build_feature_cache(work)
    n = int(len(work))
    ind = _indicator_vectors(work)
    close = ind["close"]
    open_ = ind["open"]
    high = ind["high"]
    low = ind["low"]
    atr_pct = ind["atr_pct"]
    rsi = ind["rsi"]
    vol_ratio = ind["volume_ratio"]
    ts = _timestamp_ms(work.get("timestamp")).to_numpy(np.int64)
    if ts.size != n or not np.isfinite(ts).all():
        ts = np.arange(n, dtype=np.int64) * MINUTE_MS
    supertrend = np.asarray(cache.get("tf_1h_st", np.zeros(n)), dtype=float)
    if supertrend.size != n:
        supertrend = np.zeros(n, dtype=float)
    sides_map = cache.get("sides") or {}
    etypes_map = cache.get("entry_types") or {}
    prox_map = cache.get("prox") or {}

    candidates: list[tuple[int, int, float, str, str, str]] = []
    for key, meta in plugins.items():
        raw = (cache.get("triggers") or {}).get(key)
        if raw is None:
            continue
        trig = np.asarray(raw, dtype=bool)
        if trig.size != n:
            continue
        raw_sides = sides_map.get(key) if isinstance(sides_map, Mapping) else None
        sides = np.asarray(raw_sides) if raw_sides is not None else None
        if sides is not None and sides.size != n:
            sides = None
        # Legacy vector caches without explicit side vectors contain SHORT
        # setups only. Never relabel those triggers as LONG evidence.
        if sides is None and is_long:
            continue
        raw_types = etypes_map.get(key) if isinstance(etypes_map, Mapping) else None
        codes = np.asarray(raw_types) if raw_types is not None else None
        if codes is not None and codes.size != n:
            codes = None
        raw_prox = prox_map.get(key)
        prox = np.asarray(raw_prox, dtype=float) if raw_prox is not None else None
        if prox is not None and prox.size != n:
            prox = None
        timing = _entry_timing_mask(ind, cfg, codes, side=side)
        timeframe = str(meta.get("timeframe", "1h") or "1h")
        for idx in np.flatnonzero(trig[:-1]):
            i = int(idx)
            if sides is not None and int(sides[i]) != wanted_side_code:
                continue
            if not bool(timing[i]):
                continue
            pct = float(prox[i]) if prox is not None else 0.0
            code = int(codes[i]) if codes is not None else 0
            entry_type = ENTRY_NAMES.get(code, "") if code else ""
            candidates.append((i, -pct, float(i), str(key), entry_type,
                               timeframe))
    if not candidates:
        return []
    candidates.sort(key=lambda row: (row[0], row[1]))

    base_sl = max(0.25, float(cfg.get("sl_pct", 2.0) or 2.0))
    base_tp = max(0.5, float(cfg.get("tp_pct", 4.0) or 4.0))
    rr = base_tp / max(base_sl, 1e-9)
    atr_mult = max(0.5, float(cfg.get("atr_sl_mult", 1.5) or 1.5))
    max_sl = max(0.5, float(cfg.get("max_sl_pct", 6.0) or 6.0))
    vol_guard = str(cfg.get("volatility_guard", True)).strip().lower() not in (
        "0", "false", "no", "off", "")
    max_atr = max(0.1, float(cfg.get("max_atr_pct", 2.5) or 2.5))
    cooldown_bars = max(0, int(float(cfg.get("cooldown_sec", 300) or 300) / 60.0))
    hold_bars = max(30, int(max_hold_min))
    records: list[dict] = []
    busy_until = 0
    for row in candidates:
        i = row[0]
        if i < busy_until or i + 1 >= n:
            continue
        atr = float(atr_pct[i]) if math.isfinite(atr_pct[i]) else 0.0
        if vol_guard and atr * 100.0 > max_atr:
            continue
        entry = float(open_[i + 1])
        if not math.isfinite(entry) or entry <= 0:
            continue
        sl_pct = base_sl
        if vol_guard and atr > 0:
            sl_pct = max(sl_pct, atr * atr_mult * 100.0)
        sl_pct = min(max_sl, sl_pct)
        tp_pct = sl_pct * rr
        if is_long:
            sl_price = entry * (1.0 - sl_pct / 100.0)
            tp_price = entry * (1.0 + tp_pct / 100.0)
            risk = entry - sl_price
        else:
            sl_price = entry * (1.0 + sl_pct / 100.0)
            tp_price = entry * (1.0 - tp_pct / 100.0)
            risk = sl_price - entry
        if risk <= 0:
            continue
        exit_idx = None
        reward_r = -1.0
        exit_kind = "SL"
        for j in range(i + 1, min(n, i + 1 + hold_bars)):
            if (float(low[j]) <= sl_price if is_long
                    else float(high[j]) >= sl_price):
                exit_idx, reward_r, exit_kind = j, -1.0, "SL"
                break
            if (float(high[j]) >= tp_price if is_long
                    else float(low[j]) <= tp_price):
                exit_idx = j
                reward_r = tp_pct / max(sl_pct, 1e-9)
                exit_kind = "TP"
                break
        if exit_idx is None:
            exit_idx = min(n - 1, i + hold_bars)
            px = float(close[exit_idx])
            reward_r = ((px - entry) if is_long else (entry - px)) / risk
            exit_kind = "TIME"
        if not math.isfinite(reward_r):
            continue
        rsi_val = float(rsi[i]) if math.isfinite(rsi[i]) else 0.0
        st_val = float(supertrend[i]) if math.isfinite(supertrend[i]) else 0.0
        vol_val = float(vol_ratio[i]) if math.isfinite(vol_ratio[i]) else 0.0
        records.append({
            "strategy": row[3],
            "timeframe": row[5],
            "entry_type": row[4],
            "side": side,
            "entry_ts": int(ts[i + 1]),
            "exit_ts": int(ts[exit_idx]),
            "price": round(entry, 10),
            "atr_pct": round(atr, 8),
            "rsi": round(rsi_val, 4),
            "supertrend": round(st_val, 4),
            "volume_ratio": round(vol_val, 4),
            "reward_r": round(float(reward_r), 6),
            "exit": exit_kind,
            "bars_held": int(exit_idx - (i + 1) + 1),
        })
        busy_until = exit_idx + 1 + cooldown_bars
    return records


def simulate_short_training(df: pd.DataFrame, cfg: Mapping[str, Any],
                            plugins: Mapping[str, Mapping[str, Any]],
                            cache: Mapping[str, Any] | None = None,
                            max_hold_min: int = 1440) -> list[dict]:
    """Compatibility wrapper for SHORT-only SUB paper training."""
    return simulate_training(
        df, cfg, plugins, cache=cache, max_hold_min=max_hold_min,
        side="short")


def simulate_long_training(df: pd.DataFrame, cfg: Mapping[str, Any],
                           plugins: Mapping[str, Mapping[str, Any]],
                           cache: Mapping[str, Any] | None = None,
                           max_hold_min: int = 1440) -> list[dict]:
    """Run the mirrored LONG paper trainer for SUB markets."""
    return simulate_training(
        df, cfg, plugins, cache=cache, max_hold_min=max_hold_min,
        side="long")


def build_prior_cells(records: Iterable[Mapping[str, Any]],
                      cap_n: int = 120) -> dict:
    """Aggregate paper trades into universal SIDE|ENTRY_TYPE priors.

    These priors transfer only the *behavior* of an entry type, never price
    levels.  A new market still trains on its own month; SOL evidence is the
    starting belief until local samples replace it.
    """
    cells: dict[str, dict] = {}
    for rec in records or ():
        if not isinstance(rec, Mapping):
            continue
        side = str(rec.get("side", "short") or "short").upper()
        entry_type = str(rec.get("entry_type", "") or "").upper() or "-"
        key = f"{side}|{entry_type}"
        row = cells.setdefault(key, {"n": 0, "wins": 0, "reward_r": 0.0})
        row["n"] += 1
        reward = float(rec.get("reward_r", 0.0) or 0.0)
        row["reward_r"] += reward
        if reward > 0:
            row["wins"] += 1
    out: dict[str, dict] = {}
    for key, row in sorted(cells.items()):
        n = int(row["n"])
        if n <= 0:
            continue
        out[key] = {
            "n": min(int(cap_n), n),
            "raw_n": n,
            "wr": round(100.0 * row["wins"] / n, 3),
            "avg_r": round(row["reward_r"] / n, 4),
        }
    return out


class TrainingStore:
    """Restart-safe per-market training ledger."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.payload = {"schema": TRAIN_SCHEMA, "loops": 0, "markets": {}}

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                markets = data.get("markets")
                self.payload = {
                    "schema": TRAIN_SCHEMA,
                    "loops": int(data.get("loops", 0) or 0),
                    "markets": dict(markets) if isinstance(markets, dict) else {},
                }
                changed = False
                for row in self.payload["markets"].values():
                    if isinstance(row, dict) and row.get("status") == "training":
                        row["status"] = "interrupted"
                        row["reason"] = "engine restarted during training"
                        changed = True
                if changed:
                    self.save()
        except (OSError, ValueError, TypeError):
            pass
        return self.payload

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.payload, indent=2) + "\n",
                           encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def next_loop(self) -> int:
        self.payload["loops"] = int(self.payload.get("loops", 0) or 0) + 1
        return self.payload["loops"]

    def market(self, market: str) -> dict:
        row = (self.payload.get("markets") or {}).get(str(market).upper())
        return dict(row) if isinstance(row, dict) else {}

    def status(self, market: str) -> str:
        return str(self.market(market).get("status") or "untrained")

    def trained_sides(self, market: str) -> tuple[str, ...]:
        row = self.market(market)
        raw = row.get("trained_sides")
        if isinstance(raw, (list, tuple)):
            sides = tuple(str(side).strip().lower() for side in raw
                          if str(side).strip().lower() in ("long", "short"))
            if sides:
                return tuple(dict.fromkeys(sides))
        # Training rows created before dual-side support were SHORT-only.
        if self.status(market) == "trained":
            return ("short",)
        return tuple()

    def is_trained(self, market: str, side: str | None = None) -> bool:
        if side is None:
            return self.status(market) == "trained"
        wanted = str(side or "").strip().lower()
        return wanted in self.trained_sides(market)

    def is_trained_for(self, market: str, sides: Iterable[str]) -> bool:
        wanted = {str(side).strip().lower() for side in sides}
        if not wanted:
            return True
        return wanted.issubset(set(self.trained_sides(market)))

    def mark_training(self, market: str, days: int, loop: int) -> None:
        markets = self.payload.setdefault("markets", {})
        row = markets.setdefault(str(market).upper(), {})
        row.update({"status": "training", "days": normalize_days(days),
                    "loop": int(loop), "started_at": time.time(),
                    "reason": ""})
        self.save()

    def mark_trained(self, market: str, summary: Mapping[str, Any],
                     loop: int) -> None:
        markets = self.payload.setdefault("markets", {})
        row = markets.setdefault(str(market).upper(), {})
        row.update(dict(summary))
        raw_sides = summary.get("trained_sides")
        if isinstance(raw_sides, (list, tuple)):
            sides = [str(side).strip().lower() for side in raw_sides
                     if str(side).strip().lower() in ("long", "short")]
        else:
            sides = ["short"]
        row["trained_sides"] = list(dict.fromkeys(sides))
        row.update({"status": "trained", "loop": int(loop),
                    "trained_at": time.time(), "reason": ""})
        self.save()

    def mark_failed(self, market: str, reason: str, loop: int) -> None:
        markets = self.payload.setdefault("markets", {})
        row = markets.setdefault(str(market).upper(), {})
        row.update({"status": "failed", "loop": int(loop),
                    "failed_at": time.time(), "reason": str(reason)[:240]})
        self.save()
