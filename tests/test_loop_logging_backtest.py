"""Restart-safe loop, public logging, and backtest tests."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from trader.ai_filter import AIResponse, FilterResult
from trader.backtest import run_backtest
from trader.logger import log_decision
from trader.main import load_state, main, run_cycle, save_state
from trader.strategy import Signal

SIGNAL = Signal("buy", 100.0, 90.0, 120.0)


def test_cycle_saves_state_and_skips_a_duplicate_closed_candle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One closed candle is processed once and the open paper position resumes."""
    monkeypatch.setattr("trader.main.generate_signal", lambda *args, **kwargs: SIGNAL)
    monkeypatch.setattr(
        "trader.main.filter_signal",
        lambda *args, **kwargs: FilterResult(
            AIResponse(action="buy", confidence=0.9, reason="aligned"), True
        ),
    )
    now = datetime(2026, 12, 27, 14, 0, tzinfo=UTC)
    candles = pd.DataFrame(
        {
            "timestamp": [pd.Timestamp("2026-12-27T13:30:00Z")],
            "open": [100.0],
            "high": [102.0],
            "low": [98.0],
            "close": [100.0],
            "volume": [1.0],
        }
    )
    state_path = tmp_path / "state.json"
    decisions_path = tmp_path / "decisions.jsonl"
    equity_path = tmp_path / "equity.json"
    settings = {
        "mode": "paper",
        "symbol": "BTCUSDT",
        "interval": 15,
        "risk": {
            "starting_equity": 10_000,
            "risk_pct": 0.005,
            "max_daily_loss_pct": 0.02,
            "qty_step": 0.001,
            "min_qty": 0.001,
        },
        "ai": {"enabled": True, "confidence_threshold": 0.6},
        "paths": {"kill_switch": str(tmp_path / "absent")},
    }

    first = run_cycle(
        settings,
        candles=candles,
        now=now,
        state_path=state_path,
        decisions_path=decisions_path,
        equity_path=equity_path,
    )
    state = load_state(state_path)
    second = run_cycle(
        settings,
        candles=candles,
        now=now,
        state_path=state_path,
        decisions_path=decisions_path,
        equity_path=equity_path,
    )

    assert first["status"] == "processed"
    assert state["open_position"]["side"] == "buy"
    assert state["last_processed_candle_time"] == first["candle_time"]
    assert second["status"] == "already_processed"
    assert len(decisions_path.read_text(encoding="utf-8").splitlines()) == 1
    assert json.loads(equity_path.read_text(encoding="utf-8"))["equity"] == 10_000

    next_candles = pd.concat(
        [
            candles,
            pd.DataFrame(
                {
                    "timestamp": [pd.Timestamp("2026-12-27T14:00:00Z")],
                    "open": [100.0],
                    "high": [102.0],
                    "low": [85.0],
                    "close": [90.0],
                    "volume": [1.0],
                }
            ),
        ],
        ignore_index=True,
    )
    closed = run_cycle(
        settings,
        candles=next_candles,
        now=datetime(2026, 12, 27, 14, 30, tzinfo=UTC),
        state_path=state_path,
        decisions_path=decisions_path,
        equity_path=equity_path,
    )
    closed_state = load_state(state_path)

    assert closed["order_result"] == {"status": "closed"}
    assert closed_state["open_position"] is None
    assert closed_state["daily_pnl"] == -50
    assert closed_state["last_loss_at"] is not None


def test_cycle_ignores_still_forming_candle(tmp_path: Path) -> None:
    """An unclosed candle is not processed or logged."""
    candles = pd.DataFrame(
        {
            "timestamp": [pd.Timestamp("2026-12-27T13:50:00Z")],
            "open": [100.0],
            "high": [101.0],
            "low": [99.0],
            "close": [100.0],
        }
    )
    settings = {"mode": "paper", "interval": 15, "risk": {}}

    result = run_cycle(
        settings,
        candles=candles,
        now=datetime(2026, 12, 27, 14, 0, tzinfo=UTC),
        state_path=tmp_path / "state.json",
        decisions_path=tmp_path / "decisions.jsonl",
        equity_path=tmp_path / "equity.json",
    )

    assert result == {"status": "no_closed_candle"}
    assert not (tmp_path / "decisions.jsonl").exists()


def test_logger_redacts_sensitive_fields_and_updates_equity(tmp_path: Path) -> None:
    """Public decision logs redact secret-like keys recursively."""
    decisions_path = tmp_path / "public" / "decisions.jsonl"
    equity_path = tmp_path / "public" / "equity.json"
    log_decision(
        {
            "signal": None,
            "api_key": "private-value",
            "metadata": {"authorization": "Bearer private-value"},
            "pnl": 0,
        },
        equity=1234.5,
        decisions_path=decisions_path,
        equity_path=equity_path,
    )

    decision = json.loads(decisions_path.read_text(encoding="utf-8"))
    equity = json.loads(equity_path.read_text(encoding="utf-8"))
    assert decision["api_key"] == "[REDACTED]"
    assert decision["metadata"]["authorization"] == "[REDACTED]"
    assert equity["equity"] == 1234.5


def test_backtest_applies_stop_first_fees_and_slippage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When stop and target overlap in one candle, the conservative stop wins."""
    monkeypatch.setattr(
        "trader.backtest.generate_signal", lambda *args, **kwargs: SIGNAL
    )
    candles = pd.DataFrame(
        {
            "open": [100.0, 100.0, 100.0],
            "high": [101.0, 101.0, 121.0],
            "low": [99.0, 99.0, 89.0],
            "close": [100.0, 100.0, 100.0],
        }
    )
    output = tmp_path / "results.json"

    result = run_backtest(
        candles,
        fee_rate=0.001,
        slippage_rate=0.001,
        results_path=output,
    )

    assert result["trade_count"] == 1
    assert result["trades"][0]["pnl"] < 0
    assert result["win_rate_pct"] == 0
    assert result["max_drawdown_pct"] > 0
    assert json.loads(output.read_text(encoding="utf-8"))["trade_count"] == 1


def test_once_cli_runs_one_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduler flag makes exactly one call to run_cycle."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr("trader.main.load_settings", lambda: {"mode": "paper"})
    monkeypatch.setattr(
        "trader.main.run_cycle", lambda settings: calls.append(settings)
    )

    main(["--once"])

    assert calls == [{"mode": "paper"}]


def test_state_file_corruption_halts_trading(tmp_path: Path) -> None:
    """A malformed persisted state is not silently replaced with empty state."""
    state_path = tmp_path / "state.json"
    state_path.write_text("not-json", encoding="utf-8")

    with pytest.raises(RuntimeError, match="trading is halted"):
        load_state(state_path)


def test_state_persistence_drops_unknown_secret_fields(tmp_path: Path) -> None:
    """Credentials and undocumented fields never enter the public state file."""
    state_path = tmp_path / "state.json"
    state = {
        "open_position": {
            "side": "buy",
            "entry": 100,
            "api_key": "do-not-store",
        },
        "daily_pnl": 0,
        "daily_date": None,
        "daily_start_equity": 1000,
        "equity": 1000,
        "last_loss_at": None,
        "last_processed_candle_time": None,
        "api_secret": "do-not-store",
    }

    save_state(state, state_path)
    saved_text = state_path.read_text(encoding="utf-8")
    loaded = load_state(state_path)

    assert "do-not-store" not in saved_text
    assert "api_secret" not in loaded
    assert "api_key" not in loaded["open_position"]
