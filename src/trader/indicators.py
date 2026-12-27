"""Technical indicators calculated using current and past candle values only."""

from __future__ import annotations

import pandas as pd


def ema(values: pd.Series, period: int) -> pd.Series:
    """Calculate an exponential moving average without future data."""
    _validate_period(period)
    return values.astype(float).ewm(span=period, adjust=False, min_periods=period).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Calculate Wilder's RSI using an exponentially smoothed gain/loss."""
    _validate_period(period)
    delta = close.astype(float).diff()
    gains = delta.clip(lower=0)
    losses = -delta.clip(upper=0)
    average_gain = gains.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    average_loss = losses.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    relative_strength = average_gain.div(average_loss.where(average_loss != 0))
    result = 100 - (100 / (1 + relative_strength))
    result = result.mask((average_loss == 0) & (average_gain > 0), 100.0)
    return result.mask((average_loss == 0) & (average_gain == 0), 50.0)


def atr(candles: pd.DataFrame, period: int = 14) -> pd.Series:
    """Calculate Wilder's ATR from high, low, and previous close columns."""
    _validate_period(period)
    required = {"high", "low", "close"}
    missing = required.difference(candles.columns)
    if missing:
        raise ValueError(f"candles missing required columns: {', '.join(sorted(missing))}")
    high = candles["high"].astype(float)
    low = candles["low"].astype(float)
    previous_close = candles["close"].astype(float).shift(1)
    true_range = pd.concat(
        [(high - low), (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def _validate_period(period: int) -> None:
    """Reject periods that cannot produce a meaningful indicator."""
    if period < 1:
        raise ValueError("period must be at least 1")
