#!/usr/bin/env python3
"""Fee-aware study of grid trading on SOL/USDT perpetuals (1m bars, 1 year).

The question: does an "infinite" (unbounded-level) grid on futures make money?
The answer depends on fees and on inventory risk, so this harness models both.

Grid mechanics (long grid): place buy limits every ``step`` below an anchor.
Each filled buy is paired with a sell limit ``step`` above its entry. When the
sell fills the cycle earns ``step - 2*fee`` (taker) or ``step - 2*fee`` (maker
both sides). A *short* grid is the mirror: sell limits above the anchor, buy
limits to close below — profitable when the market trends down.

"Infinite" means no cap on level count: price can fall through unlimited
levels and the book keeps buying (long) or selling (short) — inventory and
losses are unbounded. ``max_levels`` bounds it; ``stop`` adds a hard equity
stop. Every row reports fee rate, fills and turnover so the fee drag is
explicit (a grid is a fee machine: every cycle pays twice).

Usage:
  python3 sim/grid_study.py SOL_USDT_1m_1year.csv
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field

import numpy as np
import pandas as pd


def load_1m(csv: str) -> pd.DataFrame:
    df = pd.read_csv(csv,
                     usecols=["datetime", "open", "high", "low", "close",
                              "volume"])
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    return df


@dataclass
class Grid:
    """A price-anchored grid with explicit inventory accounting."""
    side: str            # "long" (buy the dip) or "short" (sell the rally)
    anchor: float
    step_pct: float
    order_notional: float
    max_levels: int      # 0 = infinite (unbounded inventory)
    fee: float           # per side
    lots: list = field(default_factory=list)   # open lots: dict(level, entry)
    closed: list = field(default_factory=list)  # realized cycle pnl net of fees
    fees_paid: float = 0.0
    fills: int = 0
    worst_excursion: float = 0.0  # most negative mark-to-market (dollars)


def grid_level(side: str, anchor: float, k: int, step_pct: float) -> float:
    """k-th grid level price (k >= 1). long: below anchor, short: above."""
    sign = -1.0 if side == "long" else 1.0
    return anchor * (1.0 + sign * k * step_pct)


def run_grid(df: pd.DataFrame, side: str = "long", step_pct: float = 0.01,
             order_notional: float = 500.0, max_levels: int = 0,
             fee: float = 0.0005, stop_dd_pct: float = 0.0,
             start_equity: float = 10000.0, anchor: float | None = None,
             take_profit_bank: bool = False) -> dict:
    """Replay a grid over 1m bars. Returns a fee-honest summary."""
    if anchor is None:
        anchor = float(df["close"].iloc[0])
    g = Grid(side=side, anchor=anchor, step_pct=step_pct,
             order_notional=order_notional, max_levels=max_levels, fee=fee)
    highs = df["high"].to_numpy(float)
    lows = df["low"].to_numpy(float)
    closes = df["close"].to_numpy(float)

    # Fixed grid: every level k has one buy order that re-arms after its lot
    # closes. A level is "armed" unless a lot is open on it.
    open_long: dict[int, float] = {}    # level k -> entry price (long grid)
    open_short: dict[int, float] = {}   # level k -> entry price (short grid)
    max_k = 0                            # deepest level ever reached (cap)
    realized = 0.0
    peak_equity = start_equity
    max_dd = 0.0
    n_levels_finite = max_levels if max_levels else None

    def mark(price: float) -> float:
        """Unrealized pnl of everything open at ``price``."""
        u = 0.0
        for k, entry in open_long.items():
            qty = order_notional / entry
            u += qty * (price - entry)
        for k, entry in open_short.items():
            qty = order_notional / entry
            u += qty * (entry - price)
        return u

    for i in range(len(closes)):
        hi = highs[i]
        lo = lows[i]
        if side == "long":
            # 1) fills on the way down: walk the grid from the level just
            #    above price upward to the deepest level this bar reached.
            #    A level re-arms once its lot has closed; a level with an
            #    open lot does not double-fill.
            if lo < anchor:
                deepest_k = int((anchor - lo) / (anchor * step_pct))
                if max_levels:
                    deepest_k = min(deepest_k, max_levels)
                # every armed level priced >= lo could have filled this bar
                for k in range(1, deepest_k + 1):
                    if k in open_long:
                        continue
                    lvl = grid_level("long", anchor, k, step_pct)
                    if lvl >= lo:
                        open_long[k] = lvl
                        g.fills += 1
                        g.fees_paid += order_notional * fee
                        max_k = max(max_k, k)
            # 2) exits: a lot closes when price >= entry*(1+step); the
            #    paired exit level is one step above its fill level.
            for k in list(open_long.keys()):
                exit_px = open_long[k] * (1.0 + step_pct)
                if hi >= exit_px:
                    qty = order_notional / open_long[k]
                    gross = qty * (exit_px - open_long[k])
                    fee_exit = qty * exit_px * fee
                    realized += gross - fee_exit
                    g.fees_paid += fee_exit
                    del open_long[k]
                    g.closed.append(gross - fee_exit)
        else:  # short grid: sell levels above anchor, buy to close below
            if hi > anchor:
                highest_k = int((hi - anchor) / (anchor * step_pct))
                if max_levels:
                    highest_k = min(highest_k, max_levels)
                for k in range(1, highest_k + 1):
                    if k in open_short:
                        continue
                    lvl = grid_level("short", anchor, k, step_pct)
                    if lvl <= hi:
                        open_short[k] = lvl
                        g.fills += 1
                        g.fees_paid += order_notional * fee
                        max_k = max(max_k, k)
            for k in list(open_short.keys()):
                exit_px = open_short[k] * (1.0 - step_pct)
                if lo <= exit_px:
                    qty = order_notional / open_short[k]
                    gross = qty * (open_short[k] - exit_px)
                    fee_exit = qty * exit_px * fee
                    realized += gross - fee_exit
                    g.fees_paid += fee_exit
                    del open_short[k]
                    g.closed.append(gross - fee_exit)

        equity = start_equity + realized + mark(closes[i])
        g.worst_excursion = min(g.worst_excursion, equity - start_equity)
        peak_equity = max(peak_equity, equity)
        dd = (peak_equity - equity) / peak_equity if peak_equity > 0 else 0.0
        max_dd = max(max_dd, dd)
        if stop_dd_pct and dd >= stop_dd_pct:
            return _summary(g, realized, mark(closes[i]), start_equity, max_dd,
                            "STOPPED", i + 1)

    end_equity = start_equity + realized + mark(closes[-1])
    g.lots = list(open_long.keys()) or list(open_short.keys())
    return _summary(g, realized, mark(closes[-1]), start_equity, max_dd,
                    "END", len(closes))


def _summary(g: Grid, realized: float, unreal: float, start: float,
             max_dd: float, status: str, bars: int) -> dict:
    end = start + realized + unreal
    cycles = len(g.closed)
    wins = sum(1 for c in g.closed if c > 0)
    return {
        "side": g.side, "step_pct": g.step_pct * 100, "fee_pct": g.fee * 100,
        "order_notional": g.order_notional,
        "max_levels": g.max_levels, "status": status, "bars": bars,
        "cycles": cycles, "wins": wins,
        "open_levels": len(g.lots) if g.lots else 0,
        "fills": g.fills,
        "realized": round(realized, 2),
        "unrealized": round(unreal, 2),
        "fees_paid": round(g.fees_paid, 2),
        "return_pct": round((end / start - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "worst_excursion": round(g.worst_excursion, 2),
        "win_rate_pct": round(wins / cycles * 100, 1) if cycles else 0.0,
    }


# ---------------------------------------------------------------------------
# "Smart" grid: the bot picks direction + anchor, the grid is fixed-size,
# leveraged, has a wide basket stop-loss, and is bounded so it is never
# "all in".
# ---------------------------------------------------------------------------

def _indicators(df: pd.DataFrame) -> dict:
    """Compute the small set of regime/spot indicators the anchor logic uses."""
    c = df["close"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    s = pd.Series(c)
    ema20 = s.ewm(span=20, adjust=False).mean().to_numpy()
    ema50 = s.ewm(span=50, adjust=False).mean().to_numpy()
    tr = np.maximum(h - l, np.maximum(np.abs(h - np.r_[c[0], c[:-1]]),
                                      np.abs(l - np.r_[c[0], c[:-1]])))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    # 1h rolling VWAP (24h window) on 1m bars
    pv = (c * df["volume"].to_numpy(float)) if "volume" in df else c
    vwap = pd.Series(pv).rolling(1440, min_periods=60).sum() / (
        pd.Series(df["volume"].to_numpy(float) if "volume" in df
                  else np.ones(len(c))).rolling(1440, min_periods=60).sum())
    vwap = vwap.ffill().to_numpy()
    return {"ema20": ema20, "ema50": ema50, "atr": atr, "vwap": vwap}


def run_smart_grid(df: pd.DataFrame, fee: float = 0.0002,
                   step_atr: float = 1.0, grid_levels: int = 12,
                   order_notional: float = 400.0,
                   sl_atr: float = 10.0, max_leverage: float = 5.0,
                   max_notional_mult: float = 2.0,
                   start_equity: float = 10000.0,
                   warmup: int = 1500,
                   regime_decay: float = 0.0) -> dict:
    """Bot-chosen direction/anchor grid with a wide basket stop and a
    not-all-in cap.

    Direction: bearish when EMA20(1m-scale) < EMA50 and price below VWAP ->
    SHORT grid (sell rallies); bullish -> LONG grid. The anchor is the
    bot-chosen "best spot": for a short grid, the recent swing high inside a
    lookback; for a long grid, the recent swing low. Only one basket is open
    at a time; when the basket closes (SL or all lots cycled) a new basket
    may open on the next qualifying bar.

    Wide SL: the basket stops out if the *average* basket entry moves
    ``sl_atr`` ATRs against it (the same 10x ATR width the live book uses).
    Not-all-in: total grid notional is capped at ``max_notional_mult`` x
    equity and margin at ``max_leverage``.
    """
    c = df["close"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    ind = _indicators(df)
    ema20, ema50, atr, vwap = ind["ema20"], ind["ema50"], ind["atr"], ind["vwap"]
    n = len(c)
    equity = start_equity
    peak = equity
    max_dd = 0.0
    fees_paid = 0.0
    cycles = 0
    basket_pnl = []
    baskets = 0
    stops = 0

    basket = None  # dict(side, anchor, step, lots{level:price}, qty_tot, cost_tot)

    def basket_mark(b, price):
        if b["side"] == "short":
            return sum(q * (px - price) for _, px, q in b["lots"])
        return sum(q * (price - px) for _, px, q in b["lots"])

    def basket_stop_price(b):
        # average entry of the lots, 10 ATR against the side
        if not b["lots"]:
            return None
        tot_q = sum(q for _, _, q in b["lots"])
        avg = sum(px * q for _, px, q in b["lots"]) / tot_q
        return avg + sl_atr * atr[b["i"]] if b["side"] == "short" else avg - sl_atr * atr[b["i"]]

    for i in range(warmup, n):
        if atr[i] <= 0 or vwap[i] <= 0:
            continue
        # ---- manage an open basket -------------------------------------
        if basket is not None:
            b = basket
            b["i"] = i
            side = b["side"]
            step = b["step"]
            # fills
            if side == "short":
                # sells above the anchor; deepest level touched this bar
                while (b["next_k"] <= grid_levels
                       and grid_level("short", b["anchor"], b["next_k"], step) <= h[i]):
                    lvl = grid_level("short", b["anchor"], b["next_k"], step)
                    qty = min(b["order_notional"] / lvl, b["max_qty_left"] / lvl)
                    if qty > 0:
                        b["lots"].append((b["next_k"], lvl, qty))
                        b["max_qty_left"] -= qty
                        b["notional"] += qty * lvl
                        fees_paid += qty * lvl * fee
                    b["next_k"] += 1
            else:
                while (b["next_k"] <= grid_levels
                       and grid_level("long", b["anchor"], b["next_k"], step) >= l[i]):
                    lvl = grid_level("long", b["anchor"], b["next_k"], step)
                    qty = min(b["order_notional"] / lvl, b["max_qty_left"] / lvl)
                    if qty > 0:
                        b["lots"].append((b["next_k"], lvl, qty))
                        b["max_qty_left"] -= qty
                        b["notional"] += qty * lvl
                        fees_paid += qty * lvl * fee
                    b["next_k"] += 1
            # exits: a lot closes when price returns `step` in our favor
            for lot in list(b["lots"]):
                k, px, q = lot
                target = px * (1 - step) if side == "short" else px * (1 + step)
                hit = (l[i] <= target) if side == "short" else (h[i] >= target)
                if hit:
                    gross = q * (px - target) if side == "short" else q * (target - px)
                    fees_paid += q * target * fee
                    equity += gross - q * target * fee
                    b["lots"].remove(lot)
                    b["max_qty_left"] += q
                    cycles += 1
            # wide basket stop on the average entry
            if b["lots"]:
                sp = basket_stop_price(b)
                if (side == "short" and h[i] >= sp) or (side == "long" and l[i] <= sp):
                    loss = sum((q * (px - sp)) if side == "short" else (q * (sp - px))
                               for _, px, q in b["lots"])
                    fees_paid += sum(q * sp * fee for _, _, q in b["lots"])
                    equity += loss - sum(q * sp * fee for _, _, q in b["lots"])
                    basket_pnl.append(loss)
                    stops += 1
                    basket = None
            # basket fully cycled (no lots, all levels used) -> reopen
            if basket is not None and not b["lots"] and b["next_k"] > grid_levels:
                basket_pnl.append(b.get("realized", 0.0))
                basket = None
            # equity mark-to-market for DD
            eq_now = equity + (basket_mark(basket, c[i]) if basket is not None else 0.0)
            peak = max(peak, eq_now)
            max_dd = max(max_dd, (peak - eq_now) / peak if peak > 0 else 0.0)
            continue

        # ---- try to open a new basket on a qualifying bar ----------------
        trend_down = ema20[i] < ema50[i] and c[i] < vwap[i]
        trend_up = ema20[i] > ema50[i] and c[i] > vwap[i]
        side = "short" if trend_down else ("long" if trend_up else None)
        if side is None:
            peak = max(peak, equity)
            continue
        # "best spot": recent swing extreme as the anchor
        lb = c[max(0, i - 240):i + 1]
        hb = h[max(0, i - 240):i + 1]
        lb_low = l[max(0, i - 240):i + 1]
        if side == "short":
            anchor = float(hb.max())
            # only enter if price is not already far above the anchor
            if c[i] > anchor * 1.002:
                anchor = c[i]
        else:
            anchor = float(lb_low.min())
            if c[i] < anchor * 0.998:
                anchor = c[i]
        step = max(0.002, step_atr * atr[i] / anchor)
        # not all in: cap total notional at max_notional_mult x equity and
        # margin at max_leverage (margin = notional / max_leverage)
        cap_notional = min(equity * max_notional_mult, equity * max_leverage)
        max_total_qty = cap_notional / c[i]
        basket = {"side": side, "anchor": anchor, "step": step,
                  "lots": [], "next_k": 1, "order_notional": order_notional,
                  "max_qty_left": max_total_qty, "notional": 0.0, "i": i}
        baskets += 1

    end_equity = equity + (basket_mark(basket, c[-1]) if basket is not None else 0.0)
    return {
        "baskets": baskets, "stops": stops, "cycles": cycles,
        "fees_paid": round(fees_paid, 2),
        "return_pct": round((end_equity / start_equity - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "open_now": (len(basket["lots"]) if basket is not None else 0),
    }


if __name__ == "__main__":
    csv = sys.argv[1] if len(sys.argv) > 1 else "SOL_USDT_1m_1year.csv"
    df = load_1m(csv)
    print(f"bars={len(df)} anchor={df['close'].iloc[0]:.2f} "
          f"end={df['close'].iloc[-1]:.2f}")
    scenarios = [
        # name, kwargs
        ("long_infinite_1pct", dict(side="long", step_pct=0.01,
                                    max_levels=0)),
        ("long_bounded20_1pct", dict(side="long", step_pct=0.01,
                                     max_levels=20)),
        ("short_infinite_1pct", dict(side="short", step_pct=0.01,
                                     max_levels=0)),
        ("short_bounded20_1pct", dict(side="short", step_pct=0.01,
                                      max_levels=20)),
    ]
    for fee in (0.0002, 0.0005):
        print(f"\n=== fee {fee*100:.2f}% per side ===")
        for name, kw in scenarios:
            r = run_grid(df, fee=fee, **kw)
            print(f"{name:24} {json.dumps(r)}")

    print("\n=== smart grid (bot direction + anchor, wide SL, not-all-in) ===")
    for fee in (0.0002, 0.0005):
        for step_atr in (0.5, 1.0, 1.5):
            for sl_atr in (10.0, 6.0):
                r = run_smart_grid(df, fee=fee, step_atr=step_atr,
                                   sl_atr=sl_atr)
                print(f"fee={fee*100:.2f}% step={step_atr} atr sl={sl_atr} atr "
                      f"-> {json.dumps(r)}")
