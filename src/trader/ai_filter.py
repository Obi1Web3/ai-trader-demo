"""Fail-closed, advisory OpenAI-compatible LLM trade filter."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import pandas as pd
import requests
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from trader.strategy import Signal


class AIResponse(BaseModel):
    """Validated decision schema returned by the advisory model."""

    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["buy", "sell", "skip"]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(max_length=200)


@dataclass(frozen=True)
class FilterResult:
    """Model verdict and whether it agrees strongly enough to pass the filter."""

    verdict: AIResponse
    approved: bool


RequestFunction = Callable[..., requests.Response]


def filter_signal(
    signal: Signal,
    candles: pd.DataFrame,
    *,
    base_url: str = "https://api.openai.com/v1/chat/completions",
    model: str = "gpt-4o-mini",
    confidence_threshold: float = 0.6,
    timeout: float = 10.0,
    include_headlines: bool = False,
    headlines: list[str] | None = None,
    request_fn: RequestFunction | None = None,
) -> FilterResult:
    """Ask an LLM for a JSON verdict and approve only a matching confident action.

    Missing credentials, network errors, non-JSON responses, and schema errors
    all return a skip decision. Only the advisory response is sent: it cannot
    alter signal price levels or position size.
    """
    if not 0.0 <= confidence_threshold <= 1.0 or timeout <= 0:
        return _skip("AI filter configuration is invalid")
    if not base_url or not model:
        return _skip("AI provider URL or model is not configured")

    load_dotenv(override=False)
    api_key = os.getenv("LLM_API_KEY")
    if not api_key:
        return _skip("LLM_API_KEY is not configured")

    messages = _build_messages(
        signal,
        candles,
        include_headlines=include_headlines,
        headlines=headlines,
    )
    send_request = request_fn or requests.post
    try:
        response = send_request(
            base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": messages,
                "response_format": {"type": "json_object"},
            },
            timeout=timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            return _skip("AI response content is not JSON text")
        verdict = AIResponse.model_validate_json(content)
    except requests.RequestException:
        return _skip("AI request failed")
    except (KeyError, IndexError, TypeError, ValueError, ValidationError):
        return _skip("AI response was invalid")

    approved = (
        verdict.action == signal.side
        and verdict.action != "skip"
        and verdict.confidence >= confidence_threshold
    )
    return FilterResult(verdict=verdict, approved=approved)


def _build_messages(
    signal: Signal,
    candles: pd.DataFrame,
    *,
    include_headlines: bool,
    headlines: list[str] | None,
) -> list[dict[str, str]]:
    """Build concise model context from the signal and latest 50 candles."""
    system_prompt = (
        "You are an advisory-only trading filter. You must not set or change "
        "position size, entry, stop loss, or take profit. Prefer action skip "
        "when unsure. Return only a JSON object with exactly these fields: "
        'action ("buy", "sell", or "skip"), confidence (0 to 1), and reason '
        "(at most 200 characters)."
    )
    columns = [
        name
        for name in ("timestamp", "open", "high", "low", "close", "volume")
        if name in candles.columns
    ]
    candle_summary = json.loads(
        candles.tail(50)[columns].to_json(orient="records", date_format="iso")
    )
    context: dict[str, object] = {
        "signal": {
            "side": signal.side,
            "entry": signal.entry,
            "stop": signal.stop,
            "target": signal.target,
        },
        "last_50_candles": candle_summary,
    }
    if include_headlines:
        context["recent_headlines"] = headlines or []
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(context, separators=(",", ":"))},
    ]


def _skip(reason: str) -> FilterResult:
    """Create the safe default decision when a verdict cannot be trusted."""
    return FilterResult(
        verdict=AIResponse(action="skip", confidence=0.0, reason=reason),
        approved=False,
    )

