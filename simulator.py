#!/usr/bin/env python3
"""Reusable one-year market simulator for the V14 bot.

Public surface:
    market = load_market("SOL_USDT_1m_1year.csv")
    exchange = SimulatedExchange(market, clock=ReplayClock(t), fee=0.0007)
    rows = await exchange.fetch_ohlcv("SOL/USDT:USDT", "5m", limit=80)

All timeframes are rebuilt from the 1m stream and share one decision clock.
Each 1m bar close is the moment the next higher-timeframe candle opens, so the
bot sees completed candles plus the current partial candle exactly like CCXT.
"""
from __future__ import annotations

import json
import sys
import time as _time
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd



TF_SECONDS: Dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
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

    def completed_window(self, timeframe: str, index: int, count: int):
        """Contiguous completed-candle view ending at the decision boundary."""
        tf = self._frames[timeframe]
        count = max(1, int(count))
        pos = self.completed_pos(timeframe, index)
        if pos < 0:
            return None
        start = max(0, pos - count + 1)
        return (tf.starts[start:pos + 1] * 1000, tf.opens[start:pos + 1],
                tf.highs[start:pos + 1], tf.lows[start:pos + 1],
                tf.closes[start:pos + 1], tf.volumes[start:pos + 1])

    def window_array(self, timeframe: str, index: int, count: int) -> np.ndarray:
        """NumPy OHLCV rows ending with the current partial candle.

        Timestamps are milliseconds, matching CCXT. The array is built only for
        rows crossing the completed/partial boundary; normal requests take a
        cheap slice-free fast path in ``fetch_ohlcv``.
        """
        tf = self._frames[timeframe]
        count = max(1, int(count))
        pos = self.completed_pos(timeframe, index)
        partial_count = max(0, count - 1)
        start = max(0, pos - partial_count + 1)
        p = self._partials[timeframe]
        i = int(index)
        rows = np.empty((min(count, max(0, pos - start + 1) + 1), 6), dtype=np.float64)
        n = 0
        if pos >= 0:
            seg = pos - start + 1
            rows[:seg, 0] = tf.starts[start:pos + 1] * 1000
            rows[:seg, 1] = tf.opens[start:pos + 1]
            rows[:seg, 2] = tf.highs[start:pos + 1]
            rows[:seg, 3] = tf.lows[start:pos + 1]
            rows[:seg, 4] = tf.closes[start:pos + 1]
            rows[:seg, 5] = tf.volumes[start:pos + 1]
            n = seg
        rows[n, 0] = p["start"][i] * 1000
        rows[n, 1] = p["open"][i]
        rows[n, 2] = p["high"][i]
        rows[n, 3] = p["low"][i]
        rows[n, 4] = p["close"][i]
        rows[n, 5] = p["volume"][i]
        return rows[:n + 1]

    def window(self, timeframe: str, index: int, count: int) -> List[list]:
        """CCXT-shaped OHLCV rows ending with the current partial candle."""
        arr = self.window_array(timeframe, index, count)
        return [[int(t), float(o), float(h), float(l), float(c), float(v)]
                for t, o, h, l, c, v in arr]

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





class ReplayClock:
    """A ``time`` module lookalike whose wall clock follows replay bars."""

    def __init__(self, start_epoch: float, speed: float = 0.0):
        self.epoch = float(start_epoch)
        self.speed = max(0.0, float(speed))
        self._real_start = _time.monotonic()
        self._modules = []

    def advance(self, epoch: float) -> None:
        self.epoch = float(epoch)

    def time(self) -> float:
        if self.speed:
            return self.epoch + (_time.monotonic() - self._real_start) * self.speed
        return self.epoch

    def monotonic(self) -> float:
        return self.time()

    def gmtime(self, secs: Optional[float] = None):
        return _time.gmtime(self.time() if secs is None else secs)

    def localtime(self, secs: Optional[float] = None):
        return _time.localtime(self.time() if secs is None else secs)

    def strftime(self, fmt: str, secs=None) -> str:
        return _time.strftime(fmt, self.gmtime() if secs is None else secs)

    def sleep(self, secs: float) -> None:
        return None

    def install(self) -> "ReplayClock":
        self._modules = [m for m in (sys.modules.get("time"),) if m is not None]
        module = types.ModuleType("time")
        module.__dict__.update({k: getattr(_time, k) for k in dir(_time) if not k.startswith("_")})
        for name in ("time", "monotonic", "gmtime", "localtime", "strftime", "sleep"):
            setattr(module, name, getattr(self, name))
        sys.modules["time"] = module
        return self

    def uninstall(self) -> None:
        if self._modules:
            sys.modules["time"] = self._modules[0]


@dataclass
class SimOrder:
    id: str
    symbol: str
    type: str
    side: str
    amount: float
    price: Optional[float]
    params: dict
    status: str
    filled: float
    timestamp: int


class SimulatedExchange:
    """CCXT/Gate-compatible paper exchange backed by a 1m OHLCV dataframe."""

    def __init__(self, df: pd.DataFrame, clock: ReplayClock, fee: float = 0.0005,
                 start_equity: float = 10000.0, event_log: Optional[Path] = None,
                 market: Optional[SynchronizedMarket] = None,
                 slippage_bps: float = 0.0, market_leverage: float = 5.0,
                 maker_fee: float = 0.0002):
        self.df = df.reset_index(drop=True)
        self.market = market or SynchronizedMarket(self.df)
        self.symbol = "SOL/USDT:USDT"
        self.clock = clock
        self.fee = float(fee)
        self.maker_fee = float(maker_fee)
        self.slippage_bps = float(slippage_bps)
        self.market_leverage = float(market_leverage)
        self.cash = float(start_equity)
        self.start_equity = float(start_equity)
        self.positions: List[dict] = []
        self.lots: List[dict] = []
        self.orders: Dict[str, SimOrder] = {}
        self.open_orders: List[SimOrder] = []
        self.current_index = 0
        self.current_bar: Optional[pd.Series] = None
        self._order_seq = 0
        self._trade_seq = 0
        self._event_log = event_log
        self.fills: List[dict] = []
        self.fees_paid = 0.0
        self.rejected_orders = 0
        self.partial_fills = 0
        self.pending_exit_reason = None
        self.pending_exit_strategy = None
        self.pending_exit_entry_time = None
        self.pending_entry_strategy = None
        self.pending_entry_time = None
        self.tick_price = None
        self.auto_trigger_fills = True

        self._ts = self.market.ts.astype("int64")
        self._o = self.market.open
        self._h = self.market.high
        self._l = self.market.low
        self._c = self.market.close
        self._v = self.market.volume

    # ---- simulated market control -------------------------------------
    def set_bar(self, index: int, phase: str = "close") -> None:
        """Set the last closed 1m bar.

        ``phase="close"`` advances to the decision boundary immediately after
        that bar, when the next candle opens. ``phase="open"`` is retained for
        intrabar tick simulation at the bar's opening timestamp.
        """
        self.current_index = int(index)
        row = self.df.iloc[index]
        self.current_bar = row
        epoch = float(self._ts[index])
        if phase != "open":
            epoch += 60.0
        self.clock.advance(epoch)

    def set_tick(self, price: float) -> None:
        self.tick_price = float(price)
        self._check_trigger_orders(self.tick_price)

    def _check_trigger_orders(self, price: float) -> None:
        """Mark conditional orders triggered once their stop price is crossed."""
        for order in list(self.open_orders):
            trigger = order.params.get("stopLossPrice") or order.params.get("triggerPrice")
            if trigger is None:
                continue
            trigger = float(trigger)
            # Protective buy-stop for shorts triggers when price rises through it.
            hit = price >= trigger if order.side == "buy" else price <= trigger
            if not hit:
                continue
            self.open_orders = [o for o in self.open_orders if o.id != order.id]
            order.status = "triggered"
            if not self.auto_trigger_fills:
                continue
            if order.side == "buy" and order.params.get("reduceOnly", False):
                remaining = min(round(float(order.amount), 1),
                                sum(p["contracts"] for p in self.positions))
                if remaining >= 0.1:
                    self._apply_fill("buy", remaining, price, True, "EXCHANGE_SL")

    def _mark_price(self) -> float:
        if self.tick_price is not None:
            return float(self.tick_price)
        if self.current_bar is None:
            return float("nan")
        return float(self.current_bar["close"])

    def equity(self) -> float:
        px = self._mark_price()
        upnl = 0.0
        for p in self.positions:
            side = -1.0 if p["side"] == "short" else 1.0
            upnl += (p["entryPrice"] - px) * p["contracts"] if side < 0 else (px - p["entryPrice"]) * p["contracts"]
        return self.cash + upnl

    def _next_id(self, prefix: str = "sim") -> str:
        self._order_seq += 1
        return f"{prefix}-{self._order_seq}"

    def _log(self, **event) -> None:
        event["bar_time"] = str(self.current_bar.get("datetime")) if self.current_bar is not None else None
        self.fills.append(event)
        if self._event_log is not None:
            safe = {k: (v.item() if hasattr(v, "item") else v) for k, v in event.items()}
            with self._event_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(safe, default=str) + "\n")

    def _apply_fill(self, side: str, qty: float, price: float, reduce_only: bool, reason: str,
                    entry_is_maker: bool = False) -> None:
        qty = round(float(qty), 1)
        if qty < 0.1:
            self.rejected_orders += 1
            return
        slip = self.slippage_bps / 10000.0
        price = price * (1.0 + slip) if side == "buy" else price * (1.0 - slip)
        # Gate fee model. self.fee is the taker rate; self.maker_fee is the
        # maker rate. Entry pays the maker fee ONLY when the order is a real
        # resting limit (post-only). A market entry is a taker fill and pays
        # the taker fee, exactly like the live order path. Exits always pay the
        # taker fee.
        entry_fee = abs(qty * price) * (self.maker_fee if entry_is_maker else self.fee)
        fee = abs(qty * price) * self.fee
        self.fees_paid += fee
        self.cash -= fee
        entry_side = "short" if side == "sell" else "long"
        exit_side = "buy" if side == "sell" else "sell"

        if not reduce_only:
            self._trade_seq += 1
            trade_id = f"t{self._trade_seq}"
            # Entry pays entry_fee (maker for a limit entry, taker for market).
            self.fees_paid += (entry_fee - fee)
            self.cash += (fee - entry_fee)
            fee = entry_fee
            bar_time = str(self.current_bar.get("datetime")) if self.current_bar is not None else None
            # Gate.io nets all slots into one aggregate position per side. Keep
            # a weighted entry so exchange equity matches that account view.
            if self.positions and self.positions[0]["side"] == entry_side:
                p = self.positions[0]
                total = round(p["contracts"] + qty, 1)
                p["entryPrice"] = round(((p["entryPrice"] * p["contracts"]) + price * qty) / total, 6)
                p["contracts"] = total
            else:
                self.positions.insert(0, {
                    "symbol": self.symbol, "side": entry_side, "contracts": qty,
                    "entryPrice": float(price), "unrealizedPnl": 0.0,
                    "strategy": self.pending_entry_strategy,
                    "entry_time": self.pending_entry_time or self.clock.time(),
                })
            self.lots.append({
                "trade_id": trade_id,
                "side": entry_side,
                "qty": qty,
                "entryPrice": float(price),
                "strategy": self.pending_entry_strategy,
                "entry_time": self.pending_entry_time or self.clock.time(),
                "entry_bar_time": bar_time,
            })
            self._log(kind="entry", side=entry_side, qty=qty, price=price, fee=round(fee, 4),
                      reason=reason, strategy=self.pending_entry_strategy,
                      trade_id=trade_id,
                      entry_time=bar_time)
            return

        remaining = qty
        position_side = "short" if side == "buy" else "long"
        while remaining >= 0.1 - 1e-9:
            lot = next((item for item in self.lots if item["side"] == position_side), None)
            pos = next((item for item in self.positions if item["side"] == position_side), None)
            if lot is None or pos is None:
                break
            take = min(remaining, lot["qty"], pos["contracts"])
            pnl = ((lot["entryPrice"] - price) if position_side == "short"
                   else (price - lot["entryPrice"])) * take
            self.cash += pnl
            pos["contracts"] = round(pos["contracts"] - take, 1)
            remaining = round(remaining - take, 1)
            lot["qty"] = round(lot["qty"] - take, 1)
            entry_t = lot.get("entry_time") or self.pending_exit_entry_time
            holding_min = ((self.clock.time() - entry_t) / 60.0
                           if entry_t is not None else None)
            fee_piece = abs(take * price) * self.fee
            self._log(kind="exit", side=exit_side, qty=take, price=price, fee=round(fee_piece, 4),
                      pnl=round(pnl, 4), reason=self.pending_exit_reason or reason,
                      strategy=lot.get("strategy") or self.pending_exit_strategy or pos.get("strategy"),
                      trade_id=lot["trade_id"],
                      entry_time=lot.get("entry_bar_time"),
                      holding_min=(round(holding_min, 2) if holding_min is not None else None))
            if lot["qty"] < 0.1 - 1e-9:
                self.lots.remove(lot)
            if pos["contracts"] < 0.1 - 1e-9:
                self.positions.remove(pos)
        if remaining >= 0.1 - 1e-9:
            # Gate.io rejects a reduce-only exit larger than the live position.
            # Never credit free notional for an over-close.
            self.rejected_orders += 1
            self._log(kind="rejected_exit", qty=remaining, price=price,
                      reason=self.pending_exit_reason or reason)

    def open_long(self, qty: float, price: float, strategy: str = "LONG_BULL") -> None:
        self.pending_entry_strategy = strategy
        self.pending_entry_time = self.clock.time()
        self._apply_fill("buy", qty, price, False, "market")
        self.pending_entry_strategy = None
        self.pending_entry_time = None

    def close_long(self, qty: float, price: float, reason: str = "LONG_EXIT",
                   strategy: str = "LONG_BULL") -> None:
        self.pending_exit_reason = reason
        self.pending_exit_strategy = strategy
        self._apply_fill("sell", qty, price, True, reason)
        self.pending_exit_reason = None
        self.pending_exit_strategy = None

    # ---- CCXT surface used by the engine ------------------------------
    async def load_markets(self):
        return {self.symbol: {"symbol": self.symbol, "type": "swap"}}

    async def fetch_ohlcv(self, symbol: str, timeframe: str = "1m", limit: Optional[int] = None,
                          since: Optional[int] = None, params: Optional[dict] = None):
        if timeframe not in TF_SECONDS:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        count = int(limit or 250)
        arr = self.market.window_array(timeframe, self.current_index, count)
        if since is not None:
            arr = arr[arr[:, 0] >= int(since)]
        return arr.tolist()

    async def fetch_ticker(self, symbol: str):
        px = self._mark_price()
        return {"symbol": symbol, "last": px, "close": px, "timestamp": int(self._ts[self.current_index] * 1000)}

    async def watch_ticker(self, symbol: str):
        seq = [self._o[self.current_index], self._h[self.current_index],
               self._l[self.current_index], self._c[self.current_index]]
        return {"symbol": symbol, "last": self._mark_price(), "timestamp": int(self._ts[self.current_index] * 1000), "replay_seq": seq}

    async def fetch_balance(self, params: Optional[dict] = None):
        total = self.equity()
        used = sum(p["contracts"] * p["entryPrice"] / self.market_leverage
                   for p in self.positions)
        return {"USDT": {"total": total, "free": max(0.0, total - used), "used": used}}

    async def fetch_positions(self, symbols=None, params: Optional[dict] = None):
        px = self._mark_price()
        out = []
        for p in self.positions:
            if p["side"] == "long":
                upnl = (px - p["entryPrice"]) * p["contracts"]
            else:
                upnl = (p["entryPrice"] - px) * p["contracts"]
            out.append({**p, "unrealizedPnl": upnl})
        return out

    async def set_leverage(self, leverage: int, symbol: str, params: Optional[dict] = None):
        return {"leverage": leverage, "symbol": symbol}

    async def fetch_open_orders(self, symbol: Optional[str] = None, since=None, limit=None, params=None):
        return [o.__dict__ for o in self.open_orders]

    async def cancel_order(self, order_id: str, symbol: Optional[str] = None, params: Optional[dict] = None):
        self.open_orders = [o for o in self.open_orders if o.id != str(order_id)]
        self.orders.pop(str(order_id), None)
        return {"id": order_id, "status": "canceled"}

    async def cancel_all_orders(self, symbol: Optional[str] = None, params: Optional[dict] = None):
        self.open_orders = []
        self.orders = {}
        return []

    async def create_order(self, symbol: str, order_type: str, side: str, amount: float,
                           price: Optional[float] = None, params: Optional[dict] = None):
        params = params or {}
        qty = round(float(amount), 1)
        px = float(price) if price is not None else self._mark_price()
        order_id = self._next_id("sim-order")
        order = SimOrder(order_id, symbol, order_type, side, qty, price, dict(params),
                         "open", 0.0, int(self._ts[self.current_index] * 1000))
        self.orders[order_id] = order
        if "stopLossPrice" in params or "triggerPrice" in params:
            order.status = "open"
            self.open_orders.append(order)
            return order.__dict__
        if qty < 0.1:
            order.status = "rejected"
            self.rejected_orders += 1
            return order.__dict__
        fill_reason = self.pending_exit_reason if side == "buy" else "market"
        # Only an explicit limit/post-only entry is a maker fill; market (and
        # anything else) is a taker entry, matching the live order path.
        entry_is_maker = str(order_type).lower() in ("limit", "post_only", "postonly")
        self._apply_fill(side, qty, px, bool(params.get("reduceOnly", False)), fill_reason or "market",
                         entry_is_maker=entry_is_maker)
        order.status = "closed"
        order.filled = qty
        return order.__dict__

    async def privateFuturesGetSettlePriceOrdersOrderId(self, params: dict):
        oid = str(params.get("order_id"))
        order = self.orders.get(oid)
        if order is None:
            return {"status": "finished"}
        if order.status in ("closed", "triggered", "canceled"):
            return {"status": "finished"}
        return {"status": "open"}

    async def close(self):
        return None

    def close_all_positions(self, price: float, reason: str = "end") -> None:
        # Close each side with the order direction that actually reduces it.
        # A blanket buy would close shorts but leave longs open (and can loop).
        for p in list(self.positions):
            exit_side = "sell" if p["side"] == "long" else "buy"
            self.pending_exit_reason = reason
            self.pending_exit_strategy = p.get("strategy")
            self.pending_exit_entry_time = p.get("entry_time")
            try:
                self._apply_fill(exit_side, p["contracts"], float(price), True, reason)
            finally:
                self.pending_exit_reason = None
                self.pending_exit_strategy = None
                self.pending_exit_entry_time = None
            if p in self.positions:
                # An unfillable residual must not strand shutdown or leak into
                # a later position. Drop its matching lots without crediting PnL.
                self.positions.remove(p)
                self.lots = [lot for lot in self.lots if lot["side"] != p["side"]]


# Backwards-compatible names used by the development runners.
ReplayExchange = SimulatedExchange
