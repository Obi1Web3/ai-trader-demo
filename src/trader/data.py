"""Fetch and normalize public Bybit V5 candle data."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd

from trader.exchange import ExchangeClient

if TYPE_CHECKING:
    from collections.abc import Mapping


def fetch_klines(
    symbol: str = "BTCUSDT",
    interval: str = "15",
    *,
    category: str = "linear",
    limit: int = 500,
    exchange: ExchangeClient | None = None,
) -> pd.DataFrame:
    """Return OHLCV candles in ascending timestamp order.

    The DataFrame has UTC ``timestamp``, ``open``, ``high``, ``low``, ``close``
    and ``volume`` columns. An exchange can be supplied for tests.
    """
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    client = exchange or ExchangeClient()
    response = client.get_kline(
        category=category, symbol=symbol, interval=interval, limit=limit
    )
    rows: list[Mapping[str, object]] = response["result"]["list"]
    columns = ["timestamp", "open", "high", "low", "close", "volume", "turnover"]
    frame = pd.DataFrame(rows, columns=columns)
    if frame.empty:
        return pd.DataFrame(
            columns=["timestamp", "open", "high", "low", "close", "volume"]
        )
    frame["timestamp"] = pd.to_datetime(
        pd.to_numeric(frame["timestamp"], errors="raise"), unit="ms", utc=True
    )
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    return (
        frame.drop(columns="turnover")
        .drop_duplicates(subset="timestamp")
        .sort_values("timestamp")
        .reset_index(drop=True)
    )
