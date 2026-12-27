"""Protected order execution with isolated paper fills."""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from trader.exchange import ExchangeClient
from trader.strategy import Signal

OrderType = Literal["Market", "Limit"]


@dataclass(frozen=True)
class ExecutionResult:
    """Order submission and observed fill details."""

    status: str
    order_id: str | None
    order_link_id: str
    filled_qty: float
    average_price: float | None
    paper: bool
    message: str = ""


def execute_order(
    signal: Signal,
    quantity: float,
    *,
    mode: str = "paper",
    order_type: OrderType = "Market",
    limit_price: float | None = None,
    current_price: float | None = None,
    category: str = "linear",
    symbol: str = "BTCUSDT",
    exchange: ExchangeClient | None = None,
    fill_checks: int = 3,
    poll_interval: float = 0.25,
) -> ExecutionResult:
    """Place an order with attached SL/TP and report full or partial fill.

    Paper mode computes a simulated fill and never creates or calls an exchange
    client. Live and testnet orders are routed through :class:`ExchangeClient`.
    """
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    _validate_protection(signal)
    if order_type == "Limit" and (limit_price is None or limit_price <= 0):
        raise ValueError("a positive limit_price is required for limit orders")
    if fill_checks < 1 or poll_interval < 0:
        raise ValueError("fill_checks must be positive and poll_interval nonnegative")

    order_link_id = uuid.uuid4().hex
    if mode == "paper":
        fill_price = signal.entry if order_type == "Market" else current_price
        if order_type == "Limit":
            if fill_price is None:
                return ExecutionResult(
                    "unfilled",
                    None,
                    order_link_id,
                    0.0,
                    None,
                    True,
                    "no paper market price supplied",
                )
            crossed = (
                fill_price <= limit_price
                if signal.side == "buy"
                else fill_price >= limit_price
            )
            if not crossed:
                return ExecutionResult(
                    "unfilled",
                    None,
                    order_link_id,
                    0.0,
                    None,
                    True,
                    "paper limit price not reached",
                )
            fill_price = limit_price
        return ExecutionResult(
            "filled", None, order_link_id, quantity, fill_price, True
        )

    if mode not in {"testnet", "live"}:
        raise ValueError("order execution mode must be paper, testnet, or live")
    if mode == "live" and os.getenv("CONFIRM_LIVE") != "YES":
        raise RuntimeError("live mode requires CONFIRM_LIVE=YES")
    client = exchange or ExchangeClient(mode=mode)
    params: dict[str, Any] = {
        "category": category,
        "symbol": symbol,
        "side": "Buy" if signal.side == "buy" else "Sell",
        "orderType": order_type,
        "qty": _format_number(quantity),
        "orderLinkId": order_link_id,
        "tpslMode": "Full",
        "stopLoss": _format_number(signal.stop),
        "takeProfit": _format_number(signal.target),
    }
    if order_type == "Limit":
        params["price"] = _format_number(limit_price or 0.0)
        params["timeInForce"] = "GTC"
    response = client.place_order(**params)
    order_id = str(response["result"]["orderId"])

    observed: dict[str, Any] = {}
    for check in range(fill_checks):
        if check and poll_interval:
            time.sleep(poll_interval)
        observed_response = client.get_order(
            category=category, symbol=symbol, order_id=order_id
        )
        orders = observed_response.get("result", {}).get("list", [])
        if orders:
            observed = orders[0]
        status = observed.get("orderStatus")
        if status in {"Filled", "PartiallyFilled", "Cancelled", "Rejected"}:
            break

    status_value = str(observed.get("orderStatus", "Unknown")).lower()
    if status_value == "filled":
        result_status = "filled"
    elif status_value == "partiallyfilled":
        result_status = "partial"
    elif status_value == "cancelled":
        result_status = "cancelled"
    elif status_value == "rejected":
        result_status = "rejected"
    else:
        result_status = "pending"
    message = str(observed.get("rejectReason", ""))
    if result_status in {"partial", "pending"}:
        try:
            client.cancel_order(category=category, symbol=symbol, order_id=order_id)
            message = "remaining order quantity cancellation requested"
        except Exception:
            message = "remaining order quantity cancellation failed; inspect exchange"
    return ExecutionResult(
        status=result_status,
        order_id=order_id,
        order_link_id=order_link_id,
        filled_qty=float(observed.get("cumExecQty", 0) or 0),
        average_price=_optional_float(observed.get("avgPrice")),
        paper=False,
        message=message,
    )


def _validate_protection(signal: Signal) -> None:
    """Require a stop and target on the safe side of the proposed entry."""
    if signal.entry <= 0 or signal.stop <= 0 or signal.target <= 0:
        raise ValueError("entry, stop, and target must be positive")
    if signal.side == "buy" and not signal.stop < signal.entry < signal.target:
        raise ValueError("buy orders require stop < entry < target")
    if signal.side == "sell" and not signal.target < signal.entry < signal.stop:
        raise ValueError("sell orders require target < entry < stop")


def _format_number(value: float) -> str:
    """Format exchange numeric fields without unnecessary trailing zeroes."""
    return format(value, ".12g")


def _optional_float(value: object) -> float | None:
    """Convert exchange numeric values while preserving missing values."""
    return float(value) if value not in (None, "") else None
