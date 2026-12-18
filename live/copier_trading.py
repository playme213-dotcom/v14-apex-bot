"""Mirror source Gate orders to seated copiers using a margin ratio."""
from __future__ import annotations

import math
from typing import Any


class CopierTradingError(RuntimeError):
    pass


def copier_rental_is_active(row: dict, now: float) -> bool:
    """True only for approved seats with a currently paid, running rental."""
    if (not isinstance(row, dict) or row.get("status") != "approved"
            or row.get("slot") is None or row.get("new_entries_disabled")
            or row.get("rental_stopped") or row.get("rental_initial_charge_pending")
            or row.get("rental_balance_depleted") or row.get("exit_requested")):
        return False
    try:
        if (float(row.get("rental_started_at") or 0) <= 0
                or int(row.get("rental_start_minute")) < 0):
            return False
        if float(row.get("billing_next_at") or 0) <= float(now):
            return False
        expires = row.get("slot_expires_at")
        if expires is not None and float(expires) <= float(now):
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    return True


async def _fetch_open_trigger_orders(exchange: Any, market: str) -> list[dict]:
    native = getattr(exchange, "privateFuturesGetSettlePriceOrders", None)
    if native is not None:
        market_info = exchange.market(market)
        contract = str((market_info or {}).get("id") or
                       market.replace("/", "_").replace(":USDT", ""))
        rows = await native({"settle": "usdt", "contract": contract, "status": "open"})
        return list(rows or [])
    return list(await exchange.fetch_open_orders(market, params={"trigger": True}) or [])


def copier_order_size(source_amount: float, ratio: float) -> float:
    amount = float(source_amount)
    scale = float(ratio)
    if not math.isfinite(amount) or amount <= 0 or not math.isfinite(scale) or scale <= 0:
        raise CopierTradingError("source order size or copier margin ratio is invalid")
    return amount * scale


async def _require_flat_account(exchange: Any) -> None:
    """Refuse setup while any futures position or order remains open."""
    positions = await exchange.fetch_positions()
    for position in positions or []:
        raw = position.get("contracts", position.get("size", 0)) or 0
        try:
            size = abs(float(raw))
        except (TypeError, ValueError, OverflowError) as exc:
            raise CopierTradingError("copier account returned malformed positions") from exc
        if not math.isfinite(size):
            raise CopierTradingError("copier account returned malformed positions")
        if size > 1e-12:
            raise CopierTradingError("copier account has an untracked open position")
    try:
        regular = await exchange.fetch_open_orders()
        native = getattr(exchange, "privateFuturesGetSettlePriceOrders", None)
        if native is not None:
            conditional = await native({"settle": "usdt", "status": "open"})
        else:
            conditional = await exchange.fetch_open_orders(
                None, params={"trigger": True})
    except Exception as exc:
        raise CopierTradingError("could not verify copier account has no open orders") from exc
    if regular or conditional:
        raise CopierTradingError("copier account has untracked open orders")


async def prepare_copier_account(exchange: Any, market: str,
                                leverage: int, *,
                                require_flat: bool = True) -> None:
    """Configure hedge/isolated/fixed leverage on a futures account.

    Gate position mode is settlement-wide, so normal setup is refused while any
    futures position or order remains open on the account. The source engine
    passes ``require_flat=False`` on restart because its sub-market sleeves may
    legitimately hold positions and protective orders across a restart, and for
    an explicit operator-approved LIVE override where existing exposure remains
    unmanaged.
    """
    if require_flat:
        await _require_flat_account(exchange)
    if not hasattr(exchange, "set_position_mode") or not hasattr(exchange, "set_leverage"):
        raise CopierTradingError("Gate client cannot configure copier Futures mode")
    try:
        await exchange.set_position_mode(True, market)
    except Exception as exc:
        # Gate reports NO_CHANGE when the account is already in the requested
        # mode. This is an idempotent success; all other failures stay closed.
        detail = str(exc).lower()
        if "no_change" not in detail and "no change" not in detail:
            raise CopierTradingError("Gate could not enable Hedge Mode") from exc
    result = await exchange.set_leverage(
        int(leverage), market, {"marginMode": "isolated"})
    if isinstance(result, dict):
        margin_mode = str(result.get("pos_margin_mode") or "").lower()
        reported_leverage = result.get("leverage", result.get("lever"))
        cross_limit = result.get("cross_leverage_limit")
        if margin_mode and margin_mode != "isolated":
            raise CopierTradingError("Gate did not configure isolated copier margin")
        if reported_leverage is not None:
            try:
                if float(reported_leverage) != float(leverage):
                    raise CopierTradingError("Gate did not configure the requested copier leverage")
            except (TypeError, ValueError, OverflowError) as exc:
                raise CopierTradingError("Gate returned invalid copier leverage") from exc
        if cross_limit is not None:
            try:
                if float(cross_limit) > 0:
                    raise CopierTradingError("Gate left cross margin enabled for the copier")
            except (TypeError, ValueError, OverflowError) as exc:
                raise CopierTradingError("Gate returned invalid copier margin mode") from exc


async def mirror_source_order(
    follower: Any,
    wallet: Any,
    user_id: str,
    market: str,
    order_type: str,
    side: str,
    amount: float,
    price: float | None,
    params: dict,
    *,
    source_trade_id: str,
    source_order_id: str,
    master_available: float,
    follower_available: float,
) -> dict:
    """Mirror one successful source order and persist its copier-side state.

    Margin ratio is captured when a side is first opened and reused for scale
    ins, protective orders, partial exits, and final exits. That avoids the
    available-margin feedback loop after copied positions consume collateral.
    """
    if side not in ("buy", "sell"):
        raise CopierTradingError("source order side is invalid")
    if not source_order_id:
        raise CopierTradingError("source order has no exchange ID")
    source_trade_id = str(source_trade_id or "").strip()
    if not source_trade_id:
        raise CopierTradingError("source order has no trade identity")
    existing_order = wallet.copier_order_id(user_id, source_order_id)
    if existing_order:
        return {"order_id": existing_order, "duplicate": True}
    reduce_only = bool((params or {}).get("reduceOnly"))
    is_protection = bool((params or {}).get("stopLossPrice")
                         or (params or {}).get("triggerPrice"))
    if is_protection and not source_order_id:
        raise CopierTradingError("source protective order has no exchange ID")
    position_side = (("short" if side == "buy" else "long") if reduce_only
                     else ("long" if side == "buy" else "short"))
    all_tracked = [row for row in wallet.open_copier_positions(user_id)
                   if row.get("market") == market and row.get("side") == position_side]
    aggregate = source_trade_id.startswith("__aggregate")
    tracked = {row["trade_id"]: row for row in all_tracked}
    trade_id = source_trade_id
    current = tracked.get(trade_id)

    ratio = wallet.copier_ratio(user_id, market, position_side, trade_id)
    if aggregate:
        if not all_tracked:
            raise CopierTradingError("copier has no tracked position for aggregate order")
        copied_amount = sum(float(row["contracts"]) for row in all_tracked)
    else:
        copied_amount = 0.0
    if ratio is None:
        if aggregate:
            ratio = 1.0
        elif reduce_only or is_protection:
            raise CopierTradingError("copier has no tracked source position to reduce or protect")
        else:
            try:
                master_margin = float(master_available)
                follower_margin = float(follower_available)
            except (TypeError, ValueError, OverflowError) as exc:
                raise CopierTradingError("available Futures margin is invalid") from exc
            if (not math.isfinite(master_margin) or not math.isfinite(follower_margin)
                    or master_margin <= 0 or follower_margin <= 0):
                raise CopierTradingError("available Futures margin must be positive")
            ratio = follower_margin / master_margin
            wallet.set_copier_ratio(user_id, market, position_side, trade_id, ratio)

    if not aggregate:
        copied_amount = copier_order_size(amount, ratio)
        if reduce_only:
            if current is None:
                raise CopierTradingError("copier has no tracked position to reduce")
            copied_amount = min(copied_amount, float(current["contracts"]))
    if hasattr(follower, "amount_to_precision"):
        copied_amount = float(follower.amount_to_precision(market, copied_amount))
    if not math.isfinite(copied_amount) or copied_amount <= 0:
        raise CopierTradingError("copier order is below Gate contract precision")
    market_info = follower.market(market) if hasattr(follower, "market") else {}
    minimum = float((market_info.get("limits", {}).get("amount") or {}).get("min") or 0)
    if copied_amount < minimum:
        raise CopierTradingError(
            f"margin-scaled copier order {copied_amount:g} is below Gate minimum {minimum:g}")

    copied = await follower.create_order(market, order_type, side, copied_amount,
                                         price, dict(params or {}))
    follower_order_id = str((copied or {}).get("id") or "")
    if not follower_order_id:
        raise CopierTradingError("Gate did not return a copier order ID")
    if source_order_id:
        wallet.map_copier_order(
            user_id, source_order_id, follower_order_id, market,
            needs_cancel=(is_protection or str(order_type).lower() != "market"))
    if aggregate:
        if is_protection:
            for row in all_tracked:
                protections = list(row.get("protective_orders") or [])
                protections.append(follower_order_id)
                wallet.record_copier_position(
                    user_id, row["trade_id"], market, position_side,
                    float(row["contracts"]), protections)
        elif reduce_only:
            ids = [row["trade_id"] for row in all_tracked]
            wallet.mark_copier_positions_closed(user_id, ids)
            for tracked_id in ids:
                wallet.clear_copier_ratio(user_id, market, position_side, tracked_id)
    elif is_protection:
        if current is None:
            # A protective order without its position ledger cannot be safely
            # represented. Its caller must put this copier into exit recovery.
            raise CopierTradingError("protective order has no tracked copier position")
        protections = list(current.get("protective_orders") or [])
        protections.append(follower_order_id)
        wallet.record_copier_position(
            user_id, trade_id, market, position_side, float(current["contracts"]),
            protections)
    elif reduce_only:
        remaining = max(0.0, float(current["contracts"]) - copied_amount)
        if remaining <= 1e-12:
            wallet.mark_copier_positions_closed(user_id, [trade_id])
            wallet.clear_copier_ratio(user_id, market, position_side, trade_id)
        else:
            wallet.record_copier_position(
                user_id, trade_id, market, position_side, remaining,
                list(current.get("protective_orders") or []))
    else:
        total = copied_amount + (float(current["contracts"]) if current else 0.0)
        wallet.record_copier_position(
            user_id, trade_id, market, position_side, total,
            list(current.get("protective_orders") or []) if current else [])
    if is_protection:
        try:
            open_triggers = await _fetch_open_trigger_orders(follower, market)
            open_ids = {str(row.get("id") or row.get("id_string") or "")
                        for row in open_triggers}
        except Exception as exc:
            raise CopierTradingError("could not verify copier protective order") from exc
        if follower_order_id not in open_ids:
            raise CopierTradingError("copier protective order was not verified on Gate")
    return {"order_id": follower_order_id, "amount": copied_amount,
            "ratio": ratio, "position_side": position_side}


async def mirror_source_cancel(follower: Any, wallet: Any, user_id: str,
                               source_order_id: str, market: str,
                               params: dict | None = None) -> bool:
    follower_order_id = wallet.copier_order_id(user_id, source_order_id)
    if not follower_order_id:
        return False
    await follower.cancel_order(follower_order_id, market, params=dict(params or {}))
    wallet.unmap_copier_order(user_id, source_order_id)
    return True
