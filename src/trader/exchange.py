"""Centralized access to the official Bybit V5 HTTP client."""

from __future__ import annotations

import os
import time
from typing import Any


class ExchangeClient:
    """Small wrapper that centralizes Bybit session construction and calls."""

    def __init__(self, mode: str | None = None) -> None:
        """Create a session, defaulting to paper and its testnet endpoint."""
        selected_mode = (mode or os.getenv("MODE", "paper")).lower()
        if selected_mode not in {"backtest", "paper", "testnet", "live"}:
            raise ValueError(f"unsupported MODE: {selected_mode}")
        if selected_mode == "live" and os.getenv("CONFIRM_LIVE") != "YES":
            raise RuntimeError("live mode requires CONFIRM_LIVE=YES")
        testnet = selected_mode == "paper"
        demo = selected_mode == "testnet"
        from pybit.unified_trading import HTTP

        self._session = HTTP(
            testnet=testnet,
            demo=demo,
            api_key=os.getenv("BYBIT_API_KEY"),
            api_secret=os.getenv("BYBIT_API_SECRET"),
        )

    def get_kline(self, **params: Any) -> dict[str, Any]:
        """Fetch public market candles through pybit's V5 endpoint."""
        return self._call(self._session.get_kline, **params)

    def place_order(self, **params: Any) -> dict[str, Any]:
        """Place a V5 order through the shared HTTP session."""
        return self._call(self._session.place_order, **params)

    def get_order(self, **params: Any) -> dict[str, Any]:
        """Query V5 order state through the shared HTTP session."""
        order_id = params.pop("order_id", None)
        return self._call(self._session.get_open_orders, orderId=order_id, **params)

    def cancel_order(self, **params: Any) -> dict[str, Any]:
        """Cancel the unfilled remainder of a V5 order."""
        order_id = params.pop("order_id", None)
        return self._call(self._session.cancel_order, orderId=order_id, **params)

    def get_positions(self, **params: Any) -> dict[str, Any]:
        """Query current V5 positions for one category and symbol."""
        return self._call(self._session.get_positions, **params)

    def get_wallet_balance(self, **params: Any) -> dict[str, Any]:
        """Query unified account equity through the shared session."""
        return self._call(self._session.get_wallet_balance, **params)

    def get_instruments_info(self, **params: Any) -> dict[str, Any]:
        """Query instrument quantity constraints through the shared session."""
        return self._call(self._session.get_instruments_info, **params)

    @staticmethod
    def _call(method: Any, **params: Any) -> dict[str, Any]:
        """Retry transient network and rate-limit errors a bounded number of times."""
        for attempt in range(3):
            try:
                return method(**params)
            except Exception as error:
                if attempt == 2 or not _is_retryable(error):
                    raise
                time.sleep(0.25 * (2**attempt))
        raise RuntimeError("exchange retry loop ended unexpectedly")


def _is_retryable(error: Exception) -> bool:
    """Recognize network failures and Bybit's explicit rate-limit response."""
    name = type(error).__name__.lower()
    if any(marker in name for marker in ("failedrequest", "connection", "timeout")):
        return True
    return (
        getattr(error, "status_code", None) == 429
        or getattr(error, "ret_code", None) == 10006
        or "10006" in str(error)
    )


def is_bybit_us_ip_block(error: Exception) -> bool:
    """Return whether Bybit rejected the request because of a US IP address."""
    status = getattr(error, "status_code", None) or getattr(error, "status", None)
    message = str(error).lower()
    return status == 403 or "403" in message or "your ip is from the usa" in message
