"""EMA trend and RSI reversal strategy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from trader.indicators import atr, ema, require_candle_columns, rsi

Side = Literal["buy", "sell"]


@dataclass(frozen=True)
class Signal:
    """A trade proposal with protective stop and profit target prices."""

    side: Side
    entry: float
    stop: float
    target: float


def generate_signal(
    candles: pd.DataFrame,
    *,
    allow_short: bool = False,
    fast_period: int = 50,
    slow_period: int = 200,
    rsi_period: int = 14,
    atr_period: int = 14,
) -> Signal | None:
    """Return a signal when trend, slope, and RSI reversal conditions align.

    Longs require EMA(fast) above EMA(slow), price above EMA(slow), a rising
    EMA(slow), and RSI below 40 on the prior candle rising on the latest candle.
    Optional shorts mirror this using EMA(fast) below EMA(slow), price below
    EMA(slow), a falling EMA(slow), and RSI above 60 falling on the latest
    candle. Only historical/current rows are accessed, so no future candle
    values enter the signal.
    """
    require_candle_columns(candles, {"high", "low", "close"})
    if len(candles) < max(slow_period + 1, rsi_period + 2, atr_period):
        return None

    close = candles["close"].astype(float)
    fast = ema(close, fast_period).iloc[-1]
    slow_series = ema(close, slow_period)
    previous_slow, slow = slow_series.iloc[-2:]
    rsi_values = rsi(close, rsi_period)
    previous_rsi, latest_rsi = rsi_values.iloc[-2:]
    latest_atr = atr(candles, atr_period).iloc[-1]
    entry = float(close.iloc[-1])
    if (
        pd.isna(fast)
        or pd.isna(previous_slow)
        or pd.isna(slow)
        or pd.isna(previous_rsi)
        or pd.isna(latest_atr)
    ):
        return None

    distance = 1.5 * float(latest_atr)
    long_trend = fast > slow and entry > slow and slow > previous_slow
    short_trend = fast < slow and entry < slow and slow < previous_slow
    if long_trend and previous_rsi < 40 and latest_rsi > previous_rsi:
        return Signal("buy", entry, entry - distance, entry + 2 * distance)
    if allow_short and short_trend and previous_rsi > 60 and latest_rsi < previous_rsi:
        return Signal("sell", entry, entry + distance, entry - 2 * distance)
    return None
