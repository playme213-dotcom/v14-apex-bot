#!/usr/bin/env python3
"""Live Gate.io order-book probe for the V14 depth guard.

Samples the whole-number futures book and evaluates the exact production
depth logic (entry guard, TP room, vacuum/bias/BTC sizing scales) without
starting the trading engine.  Output is paper-only evidence: it never places
orders or writes the Governor.

Usage:
    python3 scripts/book_depth_probe.py --contract SOL_USDT --samples 12
    python3 scripts/book_depth_probe.py --contract SOL_USDT --tp-pct 1.5 \
        --vacuum-min-size 1000 --json-out sim/results/book_depth_SOL.json
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from typing import Dict, Iterable, Tuple

DEFAULTS = {
    "band_pct": 0.20,
    "thin_ratio": 0.35,
    "wall_ratio": 2.50,
    "min_levels": 5,
    "tp_room_enabled": True,
    "tp_min_clear_pct": 0.35,
    "tp_full_clear_pct": 0.70,
    "tp_min_scale": 0.25,
    "tp_wall_min_usd": 2000000.0,
    "vacuum_enabled": True,
    "vacuum_min_size": 10000.0,
    "vacuum_scale_levels": 2,
    "vacuum_block_levels": 3,
    "vacuum_scale": 0.50,
    "btc_enabled": True,
    "btc_imbalance_threshold": 0.20,
    "btc_impact_max": 0.30,
    "bias_threshold": 0.20,
}


def fetch_book(contract: str, limit: int = 100, interval: int = 1) -> dict:
    url = (f"https://api.gateio.ws/api/v4/futures/usdt/order_book"
           f"?contract={contract}&limit={limit}&interval={interval}")
    req = urllib.request.Request(url, headers={"User-Agent": "v14-depth-probe"})
    with urllib.request.urlopen(req, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_ticker(contract: str) -> Dict[str, float]:
    """True touch: last, highest_bid, lowest_ask from the REST ticker."""
    url = (f"https://api.gateio.ws/api/v4/futures/usdt/tickers"
           f"?contract={contract}")
    req = urllib.request.Request(url, headers={"User-Agent": "v14-depth-probe"})
    with urllib.request.urlopen(req, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    row = payload[0] if isinstance(payload, list) and payload else payload or {}
    return {
        "last": float(row.get("last") or 0.0),
        "bid": float(row.get("highest_bid") or 0.0),
        "ask": float(row.get("lowest_ask") or 0.0),
    }


def fetch_1h_candles(contract: str) -> list:
    url = (f"https://api.gateio.ws/api/v4/futures/usdt/candlesticks"
           f"?contract={contract}&interval=1h&limit=40")
    req = urllib.request.Request(url, headers={"User-Agent": "v14-depth-probe"})
    with urllib.request.urlopen(req, timeout=8) as response:
        return json.loads(response.read().decode("utf-8"))


def atr_1h(rows: list, period: int = 14) -> float:
    """Simple mean of the last ``period`` true ranges (engine convention)."""
    trs = []
    prev_close = None
    for row in rows:
        high = float(row.get("h") or 0.0)
        low = float(row.get("l") or 0.0)
        close = float(row.get("c") or 0.0)
        if prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
        prev_close = close
    tail = trs[-period:] if len(trs) >= period else trs
    return sum(tail) / len(tail) if tail else 0.0


def change_pct(rows: list, bars: int) -> float:
    if len(rows) <= bars:
        return 0.0
    last = float(rows[-1].get("c") or 0.0)
    prior = float(rows[-1 - bars].get("c") or 0.0)
    return (last / prior - 1.0) * 100.0 if prior > 0 else 0.0


def rsi(rows: list, period: int = 14) -> float:
    closes = [float(row.get("c") or 0.0) for row in rows]
    if len(closes) <= period:
        return 50.0
    gains = losses = 0.0
    for prior, current in zip(closes[-period - 1:-1], closes[-period:]):
        delta = current - prior
        gains += max(delta, 0.0)
        losses += max(-delta, 0.0)
    if gains + losses <= 0:
        return 50.0
    avg_gain = gains / period
    avg_loss = losses / period
    if avg_loss <= 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def grouped(rows: Iterable) -> Dict[int, float]:
    out: Dict[int, float] = {}
    for row in rows or []:
        try:
            price = float(row["p"])
            size = float(row["s"])
        except (KeyError, TypeError, ValueError):
            continue
        if price <= 0 or size <= 0:
            continue
        level = int(round(price))
        out[level] = out.get(level, 0.0) + size
    return out


def walk_book(levels: Dict[int, float], side: str, usd: float) -> dict:
    """Fill ``usd`` against grouped levels and return the average price."""
    if usd <= 0 or not levels:
        return {"filled_usd": 0.0, "vwap": 0.0, "slippage_bps": 0.0}
    prices = sorted(levels, reverse=(side == "short"))
    remaining = usd
    qty = 0.0
    cost = 0.0
    for price in prices:
        available = price * levels[price]
        take = min(remaining, available)
        qty += take / price
        cost += take
        remaining -= take
        if remaining <= 1e-9:
            break
    vwap = cost / qty if qty > 0 else 0.0
    touch = prices[0]
    slippage_bps = ((touch - vwap) / touch * 1e4) if side == "short" else (
        (vwap - touch) / touch * 1e4)
    return {"filled_usd": round(cost, 2), "vwap": round(vwap, 4),
            "slippage_bps": round(slippage_bps, 3),
            "levels_consumed": len(prices[:max(1, int(qty > 0))])}


def analyze(payload: dict, cfg: dict) -> dict:
    bids = grouped(payload.get("bids") or [])
    asks = grouped(payload.get("asks") or [])
    if not bids or not asks:
        raise ValueError("empty book")
    best_bid, best_ask = max(bids), min(asks)
    mid = (best_bid + best_ask) / 2.0
    spread_pct = (best_ask - best_bid) / mid * 100.0 if mid > 0 else 0.0
    low = mid * (1.0 - cfg["band_pct"])
    high = mid * (1.0 + cfg["band_pct"])
    bid_rows = {p: s for p, s in bids.items() if low <= p <= mid}
    ask_rows = {p: s for p, s in asks.items() if mid <= p <= high}
    bid_usd = sum(p * s for p, s in bid_rows.items())
    ask_usd = sum(p * s for p, s in ask_rows.items())
    bid_wall = max((p * s for p, s in bid_rows.items()), default=0.0)
    ask_wall = max((p * s for p, s in ask_rows.items()), default=0.0)
    total = bid_usd + ask_usd
    imbalance = (bid_usd - ask_usd) / total if total > 0 else 0.0

    def vacuum(rows: Dict[int, float], step: int) -> int:
        count = 0
        level = int(round(mid)) + step
        for _ in range(cfg["vacuum_block_levels"]):
            band = max(0.02, (cfg["vacuum_block_levels"] + 1) / max(mid, 1e-9))
            if abs(level - mid) / mid > band:
                break
            if rows.get(level, 0.0) < cfg["vacuum_min_size"]:
                count += 1
                level += step
            else:
                break
        return count

    bid_vac = vacuum(bid_rows, -1)
    ask_vac = vacuum(ask_rows, 1)
    thin = set()
    if len(bid_rows) < cfg["min_levels"]:
        thin.add("bids")
    if len(ask_rows) < cfg["min_levels"]:
        thin.add("asks")
    if bid_usd > 0 and ask_usd > 0:
        ratio = bid_usd / ask_usd
        if ratio <= cfg["thin_ratio"]:
            thin.add("bids")
        elif ratio >= 1.0 / cfg["thin_ratio"]:
            thin.add("asks")
    thin_side = ",".join(sorted(thin))

    def guard(direction: str) -> dict:
        if bid_usd <= 0 or ask_usd <= 0:
            return {"ok": True, "reason": "incomplete book"}
        if direction == "long":
            if cfg["vacuum_enabled"] and bid_vac >= cfg["vacuum_block_levels"]:
                return {"ok": False, "reason": f"bid liquidity vacuum ({bid_vac})"}
            if "bids" in thin:
                return {"ok": False, "reason": "thin bid depth (buyers absent)"}
            if bid_wall > 0 and ask_wall > 0 and ask_wall / bid_wall >= cfg["wall_ratio"]:
                return {"ok": False, "reason": "ask wall overhead"}
            return {"ok": True, "reason": "bid depth supports long"}
        if cfg["vacuum_enabled"] and ask_vac >= cfg["vacuum_block_levels"]:
            return {"ok": False, "reason": f"ask liquidity vacuum ({ask_vac})"}
        if "asks" in thin:
            return {"ok": False, "reason": "thin ask depth (sellers absent)"}
        if bid_wall > 0 and ask_wall > 0 and bid_wall / ask_wall >= cfg["wall_ratio"]:
            return {"ok": False, "reason": "bid wall below"}
        return {"ok": True, "reason": "ask depth supports short"}

    def tp_room(direction: str, entry: float, tp_price: float) -> dict:
        if not cfg["tp_room_enabled"]:
            return {"ok": True, "reason": "disabled", "clear_pct": 1.0, "scale": 1.0}
        tp_distance = abs(tp_price - entry)
        if tp_distance <= 0:
            return {"ok": True, "reason": "no tp distance", "clear_pct": 1.0, "scale": 1.0}
        levels = bid_rows if direction == "short" else ask_rows
        if direction == "short":
            candidates = [(p, s * p) for p, s in levels.items() if 0 < p < entry and p >= tp_price]
        else:
            candidates = [(p, s * p) for p, s in levels.items() if p > entry and p <= tp_price]
        wall_price = wall_usd = 0.0
        for price, usd in sorted(candidates, key=lambda item: abs(item[0] - entry)):
            if usd >= cfg["tp_wall_min_usd"]:
                wall_price, wall_usd = price, usd
                break
        clear_distance = abs(wall_price - entry) if wall_price > 0 else tp_distance
        clear_pct = min(1.0, clear_distance / tp_distance)
        if clear_pct < cfg["tp_min_clear_pct"]:
            return {"ok": False, "clear_pct": clear_pct, "scale": 0.0,
                    "reason": (f"TP room {clear_pct*100:.0f}% < "
                               f"{cfg['tp_min_clear_pct']*100:.0f}% "
                               f"(wall ${wall_usd/1e6:.1f}M at ${wall_price:.2f})")}
        if clear_pct >= cfg["tp_full_clear_pct"]:
            scale = 1.0
        else:
            span = max(cfg["tp_full_clear_pct"] - cfg["tp_min_clear_pct"], 1e-9)
            fraction = (clear_pct - cfg["tp_min_clear_pct"]) / span
            scale = cfg["tp_min_scale"] + fraction * (1.0 - cfg["tp_min_scale"])
        scale = max(cfg["tp_min_scale"], min(1.0, scale))
        return {"ok": True, "clear_pct": clear_pct, "scale": scale,
                "reason": (f"TP room {clear_pct*100:.0f}%"
                           + (f" (wall ${wall_usd/1e6:.1f}M at ${wall_price:.2f})"
                              if wall_price > 0 else " (clear)"))}

    def vacuum_scale(direction: str) -> float:
        if not cfg["vacuum_enabled"]:
            return 1.0
        levels = bid_vac if direction == "long" else ask_vac
        if levels >= cfg["vacuum_block_levels"]:
            return 0.0
        if levels >= cfg["vacuum_scale_levels"]:
            return cfg["vacuum_scale"]
        return 1.0

    bias_side = ""
    bias_strength = 0.0
    if imbalance >= cfg["bias_threshold"]:
        bias_side, bias_strength = "long", min(1.0, imbalance)
    elif imbalance <= -cfg["bias_threshold"]:
        bias_side, bias_strength = "short", min(1.0, abs(imbalance))

    def bias_scale(direction: str) -> float:
        if bias_strength <= cfg["bias_threshold"]:
            return 1.0
        if direction == "long" and bias_side == "short":
            return max(cfg["tp_min_scale"], 1.0 - bias_strength)
        if direction == "short" and bias_side == "long":
            return max(cfg["tp_min_scale"], 1.0 - bias_strength)
        return 1.0

    executions = {}
    for usd in (1000.0, 5000.0, 10000.0, 50000.0):
        executions[str(int(usd))] = walk_book(bids, "short", usd)

    return {
        "ts": time.time(),
        "mid": mid,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread_pct": spread_pct,
        "bid_levels": len(bid_rows),
        "ask_levels": len(ask_rows),
        "bid_usd": bid_usd,
        "ask_usd": ask_usd,
        "bid_wall_usd": bid_wall,
        "ask_wall_usd": ask_wall,
        "imbalance": imbalance,
        "thin_side": thin_side,
        "bid_vacuum": bid_vac,
        "ask_vacuum": ask_vac,
        "bias_side": bias_side,
        "bias_strength": bias_strength,
        "short_guard": guard("short"),
        "long_guard": guard("long"),
        "short_vacuum_scale": vacuum_scale("short"),
        "long_vacuum_scale": vacuum_scale("long"),
        "short_bias_scale": bias_scale("short"),
        "long_bias_scale": bias_scale("long"),
        "short_execution_usd": executions,
    }


def btc_bias(cfg: dict) -> dict:
    if not cfg["btc_enabled"]:
        return {"ok": False, "reason": "disabled"}
    try:
        payload = fetch_book("BTC_USDT")
        metrics = analyze(payload, cfg)
        return {"ok": True, "imbalance": metrics["imbalance"],
                "bias_side": metrics["bias_side"],
                "bias_strength": metrics["bias_strength"]}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", default="SOL_USDT")
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--tp-pct", type=float, default=0.0,
                        help="explicit short TP distance (percent); 0 uses ATR")
    parser.add_argument("--sl-atr-mult", type=float, default=1.35,
                        help="ATR multiple for the stop distance")
    parser.add_argument("--tp-r", type=float, default=1.8,
                        help="TP1 reward multiple of the stop distance")
    parser.add_argument("--band-pct", type=float, default=DEFAULTS["band_pct"])
    parser.add_argument("--vacuum-min-size", type=float,
                        default=DEFAULTS["vacuum_min_size"],
                        help="contracts per level treated as hollow")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()
    cfg = dict(DEFAULTS)
    cfg["band_pct"] = args.band_pct
    cfg["vacuum_min_size"] = args.vacuum_min_size

    records = []
    for index in range(max(1, args.samples)):
        payload = fetch_book(args.contract)
        metrics = analyze(payload, cfg)
        candles = fetch_1h_candles(args.contract)
        price = float(candles[-1].get("c") or 0.0) if candles else 0.0
        change_1h = change_pct(candles, 1)
        change_4h = change_pct(candles, 4)
        change_24h = change_pct(candles, 24)
        rsi_1h = rsi(candles)
        atr = atr_1h(candles)
        ticker = fetch_ticker(args.contract)
        true_mid = (ticker["bid"] + ticker["ask"]) / 2.0
        if true_mid > 0:
            metrics["mid"] = true_mid
            metrics["spread_pct"] = ((ticker["ask"] - ticker["bid"])
                                     / true_mid * 100.0)
            metrics["best_bid"] = ticker["bid"]
            metrics["best_ask"] = ticker["ask"]
        entry = float(metrics["mid"])
        if args.tp_pct > 0:
            sl_dist = entry * args.tp_pct / 100.0 / max(args.tp_r, 1e-9)
            tp_distance = entry - entry * (1.0 - args.tp_pct / 100.0)
        else:
            sl_dist = max(0.6, args.sl_atr_mult * atr)
            tp_distance = args.tp_r * sl_dist
        tp_price = entry - tp_distance
        room = analyze(payload, cfg)
        # depth_tp_room is order-side dependent; evaluate it inline from the
        # same book so the probe mirrors allocate_and_enter exactly.
        short_guard = room["short_guard"]
        tp_room = {"ok": True, "clear_pct": 1.0, "scale": 1.0, "reason": "n/a"}
        levels = {p: s for p, s in grouped(payload.get("bids") or []).items()
                  if 0 < p < entry and p >= tp_price}
        wall_price = wall_usd = 0.0
        tp_distance = max(tp_distance, entry - tp_price)
        for price_level, size in sorted(levels.items(),
                                        key=lambda item: abs(item[0] - entry)):
            usd = price_level * size
            if usd >= cfg["tp_wall_min_usd"]:
                wall_price, wall_usd = price_level, usd
                break
        clear_distance = abs(wall_price - entry) if wall_price > 0 else tp_distance
        clear_pct = min(1.0, clear_distance / tp_distance) if tp_distance > 0 else 1.0
        if clear_pct < cfg["tp_min_clear_pct"]:
            tp_room = {"ok": False, "clear_pct": clear_pct, "scale": 0.0,
                       "reason": (f"TP room {clear_pct*100:.0f}% "
                                  f"(wall ${wall_usd/1e6:.1f}M at ${wall_price:.2f})")}
        elif clear_pct >= cfg["tp_full_clear_pct"]:
            tp_room = {"ok": True, "clear_pct": clear_pct, "scale": 1.0,
                       "reason": "TP room clear"}
        else:
            span = max(cfg["tp_full_clear_pct"] - cfg["tp_min_clear_pct"], 1e-9)
            fraction = (clear_pct - cfg["tp_min_clear_pct"]) / span
            scale = cfg["tp_min_scale"] + fraction * (1.0 - cfg["tp_min_scale"])
            tp_room = {"ok": True, "clear_pct": clear_pct,
                       "scale": max(cfg["tp_min_scale"], min(1.0, scale)),
                       "reason": f"TP room {clear_pct*100:.0f}%"}
        combined = (float(tp_room["scale"])
                    * room["short_vacuum_scale"]
                    * room["short_bias_scale"])
        record = {
            **metrics,
            "price": price,
            "change_1h_pct": change_1h,
            "change_4h_pct": change_4h,
            "change_24h_pct": change_24h,
            "rsi_1h": rsi_1h,
            "tp_price": tp_price,
            "atr_1h": atr,
            "sl_dist": sl_dist,
            "tp_distance": tp_distance,
            "tp_room": tp_room,
            "short_combined_scale": combined,
            "short_verdict": ("SUPPORTS SHORT" if short_guard["ok"] and tp_room["ok"]
                              and combined > 0 else "CAUTION"),
        }
        records.append(record)
        print(
            f"[{index+1}/{args.samples}] {args.contract} mid ${record['mid']:.2f} "
            f"spread {record['spread_pct']:.3f}% "
            f"1h {record['change_1h_pct']:+.2f}% "
            f"4h {record['change_4h_pct']:+.2f}% "
            f"24h {record['change_24h_pct']:+.2f}% RSI {record['rsi_1h']:.1f} | "
            f"bids ${record['bid_usd']/1e6:.2f}M asks ${record['ask_usd']/1e6:.2f}M "
            f"imb {record['imbalance']:+.2f} thin={record['thin_side'] or '-'} "
            f"vac bid/ask {record['bid_vacuum']}/{record['ask_vacuum']} | "
            f"ATR {record['atr_1h']:.3f} SL ${record['sl_dist']:.2f} "
            f"TP ${record['tp_distance']:.2f} | "
            f"guard={'OK' if short_guard['ok'] else 'BLOCK'} "
            f"({short_guard['reason']}) tp={tp_room['reason']} "
            f"scale x{combined:.2f} -> {record['short_verdict']} | "
            f"$1k slip {record['short_execution_usd']['1000']['slippage_bps']:.2f}bps "
            f"$10k slip {record['short_execution_usd']['10000']['slippage_bps']:.2f}bps"
        )
        if index + 1 < args.samples:
            time.sleep(max(0.0, args.interval))

    if args.json_out:
        with open(args.json_out, "w") as handle:
            json.dump(records, handle, indent=2)
        print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
