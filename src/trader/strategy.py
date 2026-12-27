"""EMA trend and RSI reversal strategy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import pandas as pd

from trader.indicators import atr, ema, rsi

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
    """Return a signal when trend and RSI reversal conditions align.

    Longs require EMA(fast) above EMA(slow), with RSI below 40 on the prior
    candle and rising on the latest candle. Optional shorts mirror this using
    RSI above 60 and a falling latest RSI. Only historical/current rows are
    accessed, so no future candle values enter the signal.
    """
    required = {"high", "low", "close"}
    missing = required.difference(candles.columns)
    if missing:
        raise ValueError(f"candles missing required columns: {', '.join(sorted(missing))}")
    if len(candles) < max(slow_period, rsi_period + 2, atr_period):
        return None

    close = candles["close"].astype(float)
    fast = ema(close, fast_period).iloc[-1]
    slow = ema(close, slow_period).iloc[-1]
    rsi_values = rsi(close, rsi_period)
    previous_rsi, latest_rsi = rsi_values.iloc[-2:]
    latest_atr = atr(candles, atr_period).iloc[-1]
    entry = float(close.iloc[-1])
    if pd.isna(fast) or pd.isna(slow) or pd.isna(previous_rsi) or pd.isna(latest_atr):
        return None

    distance = 1.5 * float(latest_atr)
    if fast > slow and previous_rsi < 40 and latest_rsi > previous_rsi:
        return Signal("buy", entry, entry - distance, entry + 2 * distance)
    if (
        allow_short
        and fast < slow
        and previous_rsi > 60
        and latest_rsi < previous_rsi
    ):
        return Signal("sell", entry, entry + distance, entry - 2 * distance)
    return None
