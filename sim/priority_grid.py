#!/usr/bin/env python3
"""Priority ATR-adaptive infinite grid (short-biased) — fee/liquidation aware.

The operator's spec, encoded as rules:

* **Snowball, bounded**: levels are unbounded (infinite grid) but each level
  is the same FIXED notional (no martingale). Size is linear in levels placed,
  so the exposure is a snowball you can measure and cap.
* **ATR-adaptive gap per rung**: the ladder is not a fixed %. Each rung's
  spacing is ``k_atr * ATR / price`` at the time that rung is placed, and the
  rung's take-profit is its own gap (sell the bought rung ``gap`` higher; a
  short grid buys back ``gap`` lower). High vol -> wider rungs, calmer -> tighter.
* **One-sided per market**: a market holds either a SHORT or a LONG grid,
  never both.
* **75% short / 25% long priority**: the capacity budget is split 75/25; the
  side in play draws only from its bucket, so shorts have 3x the firepower.
* **Not all in**: total notional capped at ``max_notional_mult * equity``
  (times the side's budget share); margin respects ``leverage``.
* **Wide SL on the basket average entry**, CLAMPED to stay strictly inside
  the exchange liquidation distance for the leverage used:
      sl_frac <= 0.5 * (1/leverage - mmr)
  so the stop always fires before liquidation.
* **Bot picks spot + direction**: direction from EMA20/EMA50 + 24h VWAP;
  anchor at the recent swing extreme (short: recent high, long: recent low).
* Same rule per market (main and sub markets each run one instance).

Usage:
  python3 sim/priority_grid.py SOL_USDT_1m_1year.csv
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

MMR = 0.005          # maintenance margin rate (USDT perp approximation)
SHORT_BUDGET = 0.75  # short-priority share of grid capacity
LONG_BUDGET = 0.25


def load_1m(csv: str) -> pd.DataFrame:
    df = pd.read_csv(csv, usecols=["datetime", "open", "high", "low",
                                   "close", "volume"])
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
    return df


def indicators(df: pd.DataFrame) -> dict:
    c = df["close"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    v = df["volume"].to_numpy(float)
    s = pd.Series(c)
    ema20 = s.ewm(span=20, adjust=False).mean().to_numpy()
    ema50 = s.ewm(span=50, adjust=False).mean().to_numpy()
    tr = np.maximum(h - l, np.maximum(np.abs(h - np.r_[c[0], c[:-1]]),
                                      np.abs(l - np.r_[c[0], c[:-1]])))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    pv = pd.Series(c * v).rolling(1440, min_periods=60).sum()
    vv = pd.Series(v).rolling(1440, min_periods=60).sum()
    vwap = (pv / vv).ffill().to_numpy()
    return {"ema20": ema20, "ema50": ema50, "atr": atr, "vwap": vwap}


def liq_dist_frac(leverage: float, mmr: float = MMR) -> float:
    """Fractional adverse move that liquidates an isolated position.

    Initial margin = N/L, maintenance = N*mmr, so the adverse move that
    exhausts the margin is (1/L - mmr) of notional.
    """
    return max(0.0, 1.0 / leverage - mmr)


def run(csv: str, fee: float = 0.0002, gap_atr: float = 1.0,
        sl_atr: float = 10.0, leverage: float = 5.0,
        max_notional_mult: float = 2.0, start_equity: float = 10000.0,
        lookback: int = 240, warmup: int = 1500,
        cooldown_bars: int = 60, sl_safety: float = 0.5,
        max_levels: int = 0, margin_reserve_frac: float = 0.25,
        add_pause_ratio: float = 2.0) -> dict:
    """Replay the priority ATR-adaptive infinite grid over 1m bars.

    ``max_levels=0`` is truly infinite (bounded only by the side bucket + SL).
    ``margin_reserve_frac`` keeps that share of equity as free margin that a
    new basket/SL may use; ``add_pause_ratio`` pauses new rungs when the
    margin ratio (equity / locked margin) falls below that multiple of the
    maintenance requirement.
    """
    df = load_1m(csv)
    c = df["close"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    ind = indicators(df)
    ema20, ema50, atr, vwap = ind["ema20"], ind["ema50"], ind["atr"], ind["vwap"]
    n = len(c)

    liq = liq_dist_frac(leverage)
    safe_sl_frac = liq * sl_safety

    equity = start_equity
    peak = equity
    max_dd = 0.0
    fees_paid = 0.0
    cycles = stops = baskets = sl_clamped = 0
    liq_events = 0            # exchange margin liquidations (should stay 0)
    adds_paused = 0           # bars where margin told the grid to stop adding
    min_margin_ratio = 1e9
    cool_until = -1
    basket = None
    max_snowball = 0.0   # peak notional of a single basket

    def mark(b, price):
        if b["side"] == "short":
            return sum(q * (px - price) for _, px, q, _ in b["lots"])
        return sum(q * (price - px) for _, px, q, _ in b["lots"])

    def close_all(b, price, reason):
        nonlocal equity, fees_paid, stops, basket
        if b["side"] == "short":
            gross = sum(q * (px - price) for _, px, q, _ in b["lots"])
        else:
            gross = sum(q * (price - px) for _, px, q, _ in b["lots"])
        f = sum(q * price * fee for _, _, q, _ in b["lots"])
        fees_paid += f
        equity += gross - f
        if reason == "stop":
            stops += 1
        basket = None

    for i in range(warmup, n):
        if atr[i] <= 0 or vwap[i] <= 0:
            continue
        # ---------------- manage the open basket ------------------------
        if basket is not None:
            b = basket
            side = b["side"]
            # Margin maintenance: equity marked to market vs locked margin.
            # locked = notional / leverage; liquidated by the exchange when
            # equity_now <= mmr * notional (margin ratio <= mmr * leverage).
            unreal = mark(b, c[i])
            margin_locked = b["notional"] / leverage
            eq_mtm = equity + unreal
            margin_ratio = (eq_mtm / margin_locked) if margin_locked > 0 else 1e9
            min_margin_ratio = min(min_margin_ratio, margin_ratio)
            if margin_locked > 0 and eq_mtm <= MMR * b["notional"]:
                # exchange liquidation: forced close at mark, worst-case fill
                liq_events += 1
                close_all(b, c[i], "liquidation")
                cool_until = i + cooldown_bars
                peak = max(peak, eq_mtm)
                max_dd = max(max_dd, (peak - eq_mtm) / peak if peak > 0 else 0.0)
                continue
            # Margin pause: don't add rungs while the ratio is near maintenance
            can_add = margin_ratio > add_pause_ratio * (MMR * leverage)
            if not can_add:
                adds_paused += 1
            # 1) resting rung orders: fill the last rung placed, then extend
            #    the ladder outward one ATR-adaptive rung at a time while the
            #    bar keeps reaching it.
            while can_add:
                if max_levels and b["next_k"] > max_levels:
                    break
                nxt = b["next_level"]
                reached = (h[i] >= nxt) if side == "short" else (l[i] <= nxt)
                if not reached:
                    break
                gap = max(1e-6, gap_atr * atr[i] / nxt)
                # reserve free margin: never let the next rung eat the reserve
                free_margin = eq_mtm - b["notional"] / leverage
                if free_margin < equity * margin_reserve_frac:
                    break
                if b["notional"] + b["order_notional"] > b["cap_notional"] + 1e-9:
                    break   # not-all-in: bucket exhausted, stop adding rungs
                b["lots"].append((b["next_k"], nxt, b["order_notional"] / nxt, gap))
                b["notional"] += b["order_notional"]
                fees_paid += b["order_notional"] * fee
                b["next_k"] += 1
                # the next rung is one fresh ATR gap further out
                b["next_level"] = (nxt * (1 - gap) if side == "short"
                                   else nxt * (1 + gap))
            max_snowball = max(max_snowball, b["notional"])
            # 2) per-rung take-profit: each lot closes at its own gap
            for lot in list(b["lots"]):
                kk, px, q, gap = lot
                tgt = px * (1 - gap) if side == "short" else px * (1 + gap)
                hit = (l[i] <= tgt) if side == "short" else (h[i] >= tgt)
                if hit:
                    gross = q * (px - tgt) if side == "short" else q * (tgt - px)
                    f = q * tgt * fee
                    fees_paid += f
                    equity += gross - f
                    b["lots"].remove(lot)
                    b["notional"] -= q * px
                    cycles += 1
            # 3) basket stop on the average entry, liquidation-safe
            #    (sl_atr=0 disables the stop: pure grid bound only by margin)
            if b["lots"] and sl_atr > 0:
                tot_q = sum(q for _, _, q, _ in b["lots"])
                avg = sum(px * q for _, px, q, _ in b["lots"]) / tot_q
                frac = min(sl_atr * atr[i] / avg, safe_sl_frac)
                if sl_atr * atr[i] / avg > safe_sl_frac:
                    sl_clamped += 1
                sp = avg * (1 + frac) if side == "short" else avg * (1 - frac)
                hit = (h[i] >= sp) if side == "short" else (l[i] <= sp)
                if hit:
                    close_all(b, sp, "stop")
                    cool_until = i + cooldown_bars
            if basket is not None and not b["lots"] and \
                    (max_levels and b["next_k"] > max_levels):
                close_all(b, c[i], "cycled")
                cool_until = i + cooldown_bars
            eq_now = equity + (mark(basket, c[i]) if basket is not None else 0.0)
            peak = max(peak, eq_now)
            max_dd = max(max_dd, (peak - eq_now) / peak if peak > 0 else 0.0)
            continue

        # ---------------- open a new basket -----------------------------
        if i < cool_until:
            continue
        trend_down = ema20[i] < ema50[i] and c[i] < vwap[i]
        trend_up = ema20[i] > ema50[i] and c[i] > vwap[i]
        if trend_down:
            side = "short"
        elif trend_up:
            side = "long"
        else:
            continue
        lo_i = max(0, i - lookback)
        if side == "short":
            anchor = max(float(h[lo_i:i + 1].max()), c[i])
        else:
            anchor = min(float(l[lo_i:i + 1].min()), c[i])
        gap0 = max(1e-6, gap_atr * atr[i] / anchor)
        budget_frac = SHORT_BUDGET if side == "short" else LONG_BUDGET
        cap = equity * max_notional_mult * budget_frac
        # fixed per-rung notional: the side bucket split over a nominal
        # ladder depth of 10 rungs (so ~10 rungs fill before the cap binds)
        order_n = cap / 10.0
        basket = {"side": side, "lots": [], "next_k": 1,
                  "next_level": (anchor * (1 - gap0) if side == "short"
                                 else anchor * (1 + gap0)),
                  "notional": 0.0, "cap_notional": cap,
                  "order_notional": order_n, "i": i, "anchor": anchor}
        baskets += 1

    end_eq = equity + (mark(basket, c[-1]) if basket is not None else 0.0)
    return {"fee_pct": fee * 100, "gap_atr": gap_atr, "sl_atr": sl_atr,
            "leverage": leverage, "max_levels": max_levels,
            "baskets": baskets, "stops": stops, "cycles": cycles,
            "fees_paid": round(fees_paid, 2),
            "return_pct": round((end_eq / start_equity - 1) * 100, 2),
            "max_drawdown_pct": round(max_dd * 100, 2),
            "open_lots": len(basket["lots"]) if basket is not None else 0,
            "max_basket_notional": round(max_snowball, 2),
            "sl_clamped_bars": sl_clamped,
            "liq_events": liq_events,
            "adds_paused_bars": adds_paused,
            "min_margin_ratio": round(min_margin_ratio, 2)
            if min_margin_ratio < 1e8 else None,
            "liq_dist_pct": round(liq * 100, 2),
            "safe_sl_cap_pct": round(safe_sl_frac * 100, 2)}


if __name__ == "__main__":
    csv = sys.argv[1] if len(sys.argv) > 1 else "SOL_USDT_1m_1year.csv"
    print("liquidation distance by leverage / safe SL cap:")
    for lev in (2.0, 5.0, 10.0, 20.0):
        ld = liq_dist_frac(lev)
        print(f"  {lev:>4}x -> liq at -{ld*100:.2f}%, safe SL cap "
              f"-{ld*0.5*100:.2f}%")
    print()
    for fee in (0.0002, 0.0005):
        for gap_atr in (0.5, 1.0):
            for sl_atr in (10.0, 6.0):
                r = run(csv, fee=fee, gap_atr=gap_atr, sl_atr=sl_atr,
                        leverage=5.0, max_notional_mult=2.0)
                print(json.dumps(r))
