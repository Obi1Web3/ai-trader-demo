"""Synthetic candle tests for market data and strategy calculations."""

import pandas as pd
import pytest

from trader.data import fetch_klines
from trader.indicators import atr, ema, rsi
from trader.strategy import Signal, generate_signal


class FakeExchange:
    """Return a small Bybit-shaped public kline response."""

    def __init__(self) -> None:
        self.params: dict[str, object] = {}

    def get_kline(self, **params: object) -> dict[str, object]:
        """Capture request values and return descending Bybit candle rows."""
        self.params = params
        return {
            "result": {
                "list": [
                    ["1700000900000", "12", "14", "11", "13", "4", "50"],
                    ["1700000000000", "10", "12", "9", "11", "3", "30"],
                ]
            }
        }


def test_fetch_klines_sorts_and_converts_bybit_rows() -> None:
    """Normalize the descending string rows returned by Bybit V5."""
    exchange = FakeExchange()

    candles = fetch_klines(exchange=exchange)

    assert candles["close"].tolist() == [11, 13]
    assert candles["timestamp"].is_monotonic_increasing
    assert str(candles["timestamp"].dtype) in {
        "datetime64[ns, UTC]",
        "datetime64[us, UTC]",
    }
    assert exchange.params["symbol"] == "BTCUSDT"
    assert exchange.params["interval"] == "15"
    assert candles["turnover"].tolist() == [30, 50]


def test_fetch_klines_falls_back_to_kraken_on_bybit_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """US IP blocks use Kraken candles with the same normalized schema."""

    class BlockedExchange:
        def get_kline(self, **params: object) -> dict[str, object]:
            raise RuntimeError("HTTP 403: your IP is from the USA")

    class FakeResponse:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {
                "error": [],
                "result": {
                    "XXBTZUSD": [
                        [1700000900, "12", "14", "11", "13", "12", "4", 3],
                        [1700000000, "10", "12", "9", "11", "10", "3", 2],
                    ],
                    "last": 1700001000,
                },
            }

    captured: dict[str, object] = {}

    def fake_get(url: str, **kwargs: object) -> FakeResponse:
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr("trader.data.requests.get", fake_get)

    candles = fetch_klines(
        symbol="BTCUSDT", interval="15", limit=2, exchange=BlockedExchange()
    )

    assert captured["url"] == "https://api.kraken.com/0/public/OHLC"
    assert captured["params"] == {"pair": "XBTUSD", "interval": 15}
    assert candles.columns.tolist() == [
        "timestamp",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "turnover",
    ]
    assert candles["close"].tolist() == [11, 13]
    assert candles["volume"].tolist() == [3, 4]
    assert candles["turnover"].tolist() == [33, 52]
    assert candles["timestamp"].is_monotonic_increasing


def test_fetch_klines_does_not_fallback_for_other_bybit_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Errors unrelated to a US IP block keep their original failure behavior."""

    class FailedExchange:
        def get_kline(self, **params: object) -> dict[str, object]:
            raise RuntimeError("HTTP 500: internal error")

    def unexpected_get(*args: object, **kwargs: object) -> None:
        pytest.fail("Kraken should not be called for a non-403 failure")

    monkeypatch.setattr("trader.data.requests.get", unexpected_get)

    with pytest.raises(RuntimeError, match="HTTP 500"):
        fetch_klines(exchange=FailedExchange())


def test_fetch_klines_rejects_invalid_limit() -> None:
    """Keep requests inside Bybit's supported candle page size."""
    with pytest.raises(ValueError, match="limit"):
        fetch_klines(limit=1001, exchange=FakeExchange())


def test_indicators_are_trailing_and_handle_flat_prices() -> None:
    """Indicator values at a candle do not change when future candles arrive."""
    close = pd.Series([10.0, 11.0, 10.0, 12.0, 11.0, 13.0])
    candles = pd.DataFrame({"high": close + 1, "low": close - 1, "close": close})
    extended_close = pd.concat([close, pd.Series([1000.0])], ignore_index=True)
    extended_candles = pd.concat(
        [candles, pd.DataFrame({"high": [1001], "low": [999], "close": [1000]})],
        ignore_index=True,
    )

    assert ema(close, 3).iloc[-1] == pytest.approx(ema(extended_close, 3).iloc[-2])
    assert rsi(close, 3).iloc[-1] == pytest.approx(rsi(extended_close, 3).iloc[-2])
    assert atr(candles, 3).iloc[-1] == pytest.approx(atr(extended_candles, 3).iloc[-2])
    assert rsi(pd.Series([5.0] * 5), 3).iloc[-1] == 50


def _long_setup() -> pd.DataFrame:
    """Make a sustained uptrend followed by an oversold bounce."""
    close = [100 + index * 10 for index in range(500)]
    last_trend_close = close[-1]
    close.extend(last_trend_close - 50 * index for index in range(1, 15))
    close.append(close[-1] + 0.2)
    return pd.DataFrame(
        {
            "close": close,
            "high": [value + 2 for value in close],
            "low": [value - 2 for value in close],
        }
    )


def test_strategy_emits_protected_long_signal() -> None:
    """A rising RSI bounce in the long EMA trend gets 1.5 ATR stop and 3 ATR target."""
    candles = _long_setup()

    signal = generate_signal(candles)

    assert isinstance(signal, Signal)
    assert signal.side == "buy"
    expected_atr = atr(candles, 14).iloc[-1]
    assert signal.stop == pytest.approx(signal.entry - 1.5 * expected_atr)
    assert signal.target == pytest.approx(signal.entry + 3 * expected_atr)


def test_strategy_returns_none_without_enough_history() -> None:
    """Do not trade until the slow trend indicator is available."""
    candles = pd.DataFrame(
        {"close": [100.0] * 30, "high": [101.0] * 30, "low": [99.0] * 30}
    )

    assert generate_signal(candles) is None


def test_short_signal_requires_explicit_enablement() -> None:
    """The mirrored RSI reversal stays disabled unless allow_short is true."""
    close = [5100 - index * 10 for index in range(500)]
    last_trend_close = close[-1]
    close.extend(last_trend_close + 50 * index for index in range(1, 15))
    close.append(close[-1] - 0.2)
    candles = pd.DataFrame(
        {
            "close": close,
            "high": [value + 2 for value in close],
            "low": [value - 2 for value in close],
        }
    )

    assert generate_signal(candles) is None
    signal = generate_signal(candles, allow_short=True)
    assert signal is not None
    assert signal.side == "sell"
    assert signal.stop > signal.entry > signal.target


def test_strategy_rejects_falling_slow_ema() -> None:
    """Do not buy an RSI bounce when the slow trend EMA is sloping downward."""
    close = [6000.0 - index * 4.0 for index in range(250)]
    close.extend(5000.0 + index * 12.0 for index in range(50))
    peak = close[-1]
    close.extend(peak - index * 50.0 for index in range(1, 6))
    close.append(close[-1] + 0.5)
    candles = pd.DataFrame(
        {
            "close": close,
            "high": [value + 2.0 for value in close],
            "low": [value - 2.0 for value in close],
        }
    )

    assert ema(pd.Series(close), 50).iloc[-1] > ema(pd.Series(close), 200).iloc[-1]
    assert ema(pd.Series(close), 200).iloc[-1] < ema(pd.Series(close), 200).iloc[-2]
    assert generate_signal(candles) is None
