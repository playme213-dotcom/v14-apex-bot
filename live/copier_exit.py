"""Fail-closed close-out for explicitly tracked copier positions."""
from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from typing import Any


class CopierExitError(RuntimeError):
    """Close-out could not be completed and verified safely."""


async def _position_sizes(exchange: Any, market: str) -> dict[str, float]:
    positions = await exchange.fetch_positions([market])
    totals = {"long": 0.0, "short": 0.0}
    for row in positions:
        if row.get("symbol") != market:
            continue
        side = str(row.get("side") or "").lower()
        if side not in totals:
            raise CopierExitError("Gate returned an unrecognized position side")
        raw = row.get("contracts", row.get("size", 0)) or 0
        size = abs(float(raw))
        if not math.isfinite(size):
            raise CopierExitError("Gate returned an invalid position size")
        totals[side] += size
    return totals


async def _open_trigger_orders(exchange: Any, market: str) -> list[dict]:
    native = getattr(exchange, "privateFuturesGetSettlePriceOrders", None)
    if native is not None:
        market_info = exchange.market(market)
        contract = str((market_info or {}).get("id") or
                       market.replace("/", "_").replace(":USDT", ""))
        rows = await native({"settle": "usdt", "contract": contract, "status": "open"})
        return list(rows or [])
    return list(await exchange.fetch_open_orders(market, params={"trigger": True}) or [])


async def close_tracked_copier_positions(
    exchange: Any,
    market: str,
    trades: list[dict],
    *,
    protective_orders: list[str] | None = None,
    verify_attempts: int = 6,
    verify_delay: float = 1.0,
) -> dict:
    """Close only tracked amounts, refuse untracked exposure, verify flat, then cancel owned protection.

    Each trade row must contain ``trade_id``, ``side``, ``contracts`` and a
    ``protective_orders`` list of IDs known to belong to that copier trade.
    Account positions larger than tracked exposure are treated as manual or
    otherwise unowned and block close-out to avoid flattening unrelated trades.
    """
    expected = defaultdict(float)
    protections: list[str] = []
    for order in protective_orders or []:
        order_id = str(order or "").strip()
        if not order_id:
            raise CopierExitError("tracked protective order ID is malformed")
        protections.append(order_id)
    for row in trades:
        side = str(row.get("side") or "").lower()
        try:
            amount = float(row.get("contracts"))
        except (TypeError, ValueError) as exc:
            raise CopierExitError("tracked copier position is malformed") from exc
        if side not in ("long", "short") or not math.isfinite(amount) or amount <= 0:
            raise CopierExitError("tracked copier position is malformed")
        expected[side] += amount
        order_rows = row.get("protective_orders", [])
        if not isinstance(order_rows, list):
            raise CopierExitError("tracked protective order list is malformed")
        for order in order_rows:
            order_id = (str(order.get("id") or "").strip()
                        if isinstance(order, dict) else str(order or "").strip())
            if not order_id:
                raise CopierExitError("tracked protective order ID is malformed")
            protections.append(order_id)

    actual = await _position_sizes(exchange, market)
    tolerance = 1e-8
    for side in ("long", "short"):
        if actual[side] > expected[side] + tolerance:
            raise CopierExitError(
                f"untracked {side} exposure exists; seat remains locked")
        if expected[side] > tolerance and actual[side] <= tolerance:
            continue  # stop/TP may have filled before this reconciliation

    for side in ("long", "short"):
        remaining = actual[side]
        if remaining <= tolerance:
            continue
        close_side = "sell" if side == "long" else "buy"
        # Reduce-only makes a retry safe if a prior request timed out after fill.
        await exchange.create_order(market, "market", close_side, remaining,
                                    params={"reduceOnly": True,
                                            "text": "t-copier-stop"})

    for attempt in range(max(1, int(verify_attempts))):
        actual = await _position_sizes(exchange, market)
        if actual["long"] <= tolerance and actual["short"] <= tolerance:
            break
        if attempt + 1 < verify_attempts:
            await asyncio.sleep(max(0.0, verify_delay))
    else:
        raise CopierExitError("Gate positions did not verify flat; seat remains locked")

    for order_id in dict.fromkeys(protections):
        try:
            await exchange.cancel_order(order_id, market, params={"trigger": True})
        except Exception:
            # An already-filled/removed order may report an error. Confirm its
            # absence from both regular and conditional open orders below.
            pass
    try:
        regular = await exchange.fetch_open_orders(market)
        conditional = await _open_trigger_orders(exchange, market)
        open_ids = {str(o.get("id")) for o in (regular or []) + (conditional or [])}
    except Exception as exc:
        raise CopierExitError("could not verify protective order cleanup") from exc
    # A dedicated copier account should have no outstanding orders when its
    # seat is released. This also catches protection orders missing from
    # the local ledger and stale orders whose IDs were never recorded.
    if open_ids:
        raise CopierExitError(
            "open orders remain after copier exit; seat stays locked")
    return {"closed": True, "long": 0.0, "short": 0.0,
            "protective_orders_cancelled": len(set(protections))}
