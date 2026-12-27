"""Append redacted public decisions and equity history."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SENSITIVE_KEY_PARTS = ("api_key", "secret", "token", "authorization", "password")


def log_decision(
    decision: dict[str, Any],
    *,
    equity: float,
    decisions_path: str | Path = "data/public/decisions.jsonl",
    equity_path: str | Path = "data/public/equity.json",
) -> None:
    """Append a sanitized decision and update the public equity curve."""
    timestamp = str(decision.get("time") or _timestamp())
    safe_decision = redact_sensitive({**decision, "time": timestamp})
    decisions_file = Path(decisions_path)
    decisions_file.parent.mkdir(parents=True, exist_ok=True)
    with decisions_file.open("a", encoding="utf-8") as output:
        output.write(json.dumps(safe_decision, separators=(",", ":")) + "\n")

    equity_file = Path(equity_path)
    history: list[dict[str, object]] = []
    if equity_file.exists():
        try:
            existing = json.loads(equity_file.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("history"), list):
                history = existing["history"]
        except (OSError, json.JSONDecodeError):
            history = []
    history.append({"time": timestamp, "equity": float(equity)})
    document = {
        "updated_at": timestamp,
        "equity": float(equity),
        "history": history[-5000:],
    }
    _write_json(equity_file, document)


def redact_sensitive(value: Any) -> Any:
    """Recursively replace values under credential-like dictionary keys."""
    if isinstance(value, dict):
        return {
            key: (
                "[REDACTED]"
                if any(part in str(key).lower() for part in SENSITIVE_KEY_PARTS)
                else redact_sensitive(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, tuple):
        return [redact_sensitive(item) for item in value]
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    """Atomically replace a JSON artifact so interrupted writes do not corrupt it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _timestamp() -> str:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC).isoformat()
