"""Fetch and normalize public Bybit V5 candle data."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import requests

from trader.exchange import ExchangeClient, is_bybit_us_ip_block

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
    ``volume`` and ``turnover`` columns. An exchange can be supplied for tests.
    """
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    client = exchange or ExchangeClient()
    columns = ["timestamp", "open", "high", "low", "close", "volume", "turnover"]
    try:
        response = client.get_kline(
            category=category, symbol=symbol, interval=interval, limit=limit
        )
        rows: list[Mapping[str, object]] = response["result"]["list"]
        frame = pd.DataFrame(rows, columns=columns)
    except Exception as error:
        if not isinstance(
            error, requests.exceptions.ConnectionError
        ) and not is_bybit_us_ip_block(error):
            raise
        frame = _fetch_kraken_klines(symbol, interval, limit)

    return _normalize_klines(frame, columns)


def _fetch_kraken_klines(symbol: str, interval: str, limit: int) -> pd.DataFrame:
    """Fetch public Kraken OHLC candles and map them to Bybit's row schema."""
    try:
        minutes = int(interval)
    except ValueError as error:
        raise ValueError(
            f"unsupported candle interval for Kraken: {interval}"
        ) from error
    pair = _kraken_pair(symbol)
    response = requests.get(
        "https://api.kraken.com/0/public/OHLC",
        params={"pair": pair, "interval": minutes},
        timeout=10,
    )
    response.raise_for_status()
    payload = response.json()
    errors = payload.get("error", [])
    if errors:
        raise RuntimeError(f"Kraken OHLC request failed: {errors}")
    result = payload["result"]
    result_key = next(key for key in result if key != "last")
    rows = result[result_key][-limit:]
    normalized = [
        {
            "timestamp": int(float(row[0]) * 1000),
            "open": row[1],
            "high": row[2],
            "low": row[3],
            "close": row[4],
            "volume": row[6],
            "turnover": float(row[4]) * float(row[6]),
        }
        for row in rows
    ]
    return pd.DataFrame(normalized)


def _kraken_pair(symbol: str) -> str:
    """Convert common Bybit quote symbols to Kraken public OHLC pairs."""
    value = symbol.upper()
    for quote in ("USDT", "USDC", "USD"):
        if value.endswith(quote):
            base = value[: -len(quote)]
            return f"{'XBT' if base == 'BTC' else base}USD"
    raise ValueError(f"unsupported symbol for Kraken fallback: {symbol}")


def _normalize_klines(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Normalize exchange candle rows into a stable UTC Bybit-compatible frame."""
    if frame.empty:
        return pd.DataFrame(columns=columns)
    frame = frame.reindex(columns=columns)
    frame["timestamp"] = pd.to_datetime(
        pd.to_numeric(frame["timestamp"], errors="raise"), unit="ms", utc=True
    )
    for column in ("open", "high", "low", "close", "volume", "turnover"):
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    return (
        frame.drop_duplicates(subset="timestamp")
        .sort_values("timestamp")
        .reset_index(drop=True)
    )
