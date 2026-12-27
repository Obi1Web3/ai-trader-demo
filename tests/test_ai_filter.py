"""OpenAI-compatible AI filter tests with mocked HTTP responses."""

from typing import Any

import pandas as pd
import requests

from trader.ai_filter import AIResponse, filter_signal
from trader.strategy import Signal

BUY = Signal("buy", 100.0, 90.0, 120.0)


class FakeResponse:
    """Provide the response methods used by requests.Response."""

    def __init__(self, content: str) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        """Model a successful HTTP response."""

    def json(self) -> dict[str, Any]:
        """Return OpenAI-compatible chat completion JSON."""
        return {"choices": [{"message": {"content": self.content}}]}


def _candles(count: int = 60) -> pd.DataFrame:
    """Create a compact deterministic candle frame for prompt checks."""
    return pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-01-01", periods=count, freq="15min", tz="UTC"
            ),
            "open": range(count),
            "high": range(1, count + 1),
            "low": range(count),
            "close": range(1, count + 1),
            "volume": [2] * count,
        }
    )


def test_filter_approves_matching_valid_json_and_sends_last_50_candles(
    monkeypatch: Any,
) -> None:
    """Matching confident advice is approved with bounded market context."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    captured: dict[str, Any] = {}

    def post(url: str, **kwargs: Any) -> FakeResponse:
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse(
            '{"action":"buy","confidence":0.82,"reason":"Trend agrees"}'
        )

    result = filter_signal(BUY, _candles(), request_fn=post)

    assert result.approved
    assert result.verdict == AIResponse(
        action="buy", confidence=0.82, reason="Trend agrees"
    )
    assert captured["timeout"] == 10.0
    request = captured["json"]
    prompt = request["messages"][0]["content"]
    context = request["messages"][1]["content"]
    assert "advisory-only" in prompt
    assert "Prefer action skip" in prompt
    assert len(__import__("json").loads(context)["last_50_candles"]) == 50
    assert "recent_headlines" not in context


def test_filter_skips_invalid_json(monkeypatch: Any) -> None:
    """Malformed or schema-invalid model output cannot approve a trade."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    result = filter_signal(
        BUY,
        _candles(),
        request_fn=lambda *args, **kwargs: FakeResponse("not json"),
    )

    assert not result.approved
    assert result.verdict.action == "skip"
    assert result.verdict.reason == "AI response was invalid"


def test_filter_skips_when_http_call_times_out(monkeypatch: Any) -> None:
    """A timeout fails closed instead of using the original signal."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")

    def timeout(*args: Any, **kwargs: Any) -> FakeResponse:
        raise requests.Timeout("request timed out")

    result = filter_signal(BUY, _candles(), request_fn=timeout)

    assert not result.approved
    assert result.verdict.action == "skip"
    assert result.verdict.reason == "AI request failed"


def test_filter_rejects_mismatched_action(monkeypatch: Any) -> None:
    """A valid but opposing model action cannot pass the filter."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    result = filter_signal(
        BUY,
        _candles(),
        request_fn=lambda *args, **kwargs: FakeResponse(
            '{"action":"sell","confidence":0.99,"reason":"Opposing view"}'
        ),
    )

    assert not result.approved
    assert result.verdict.action == "sell"


def test_filter_rejects_matching_action_below_confidence_threshold(
    monkeypatch: Any,
) -> None:
    """A matching action still needs the configured confidence floor."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    result = filter_signal(
        BUY,
        _candles(),
        confidence_threshold=0.75,
        request_fn=lambda *args, **kwargs: FakeResponse(
            '{"action":"buy","confidence":0.7,"reason":"Weak agreement"}'
        ),
    )

    assert not result.approved
    assert result.verdict.action == "buy"


def test_headlines_are_included_only_when_enabled(monkeypatch: Any) -> None:
    """Optional headline context is opt-in."""
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    requests_sent: list[dict[str, Any]] = []

    def post(url: str, **kwargs: Any) -> FakeResponse:
        requests_sent.append(kwargs)
        return FakeResponse('{"action":"skip","confidence":0.1,"reason":"Unclear"}')

    filter_signal(
        BUY,
        _candles(),
        include_headlines=True,
        headlines=["Example headline"],
        request_fn=post,
    )

    context = requests_sent[0]["json"]["messages"][1]["content"]
    assert '"recent_headlines":["Example headline"]' in context
