"""Risk gate and order executor tests with isolated mocked exchange calls."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from trader.exchange import ExchangeClient
from trader.executor import ExecutionResult, execute_order
from trader.risk import RiskResult, assess_trade
from trader.strategy import Signal

BUY = Signal("buy", 100.0, 90.0, 120.0)


class FakeExchange:
    """Record order requests and return a configurable fill response."""

    def __init__(self, status: str = "Filled") -> None:
        self.status = status
        self.order_params: dict[str, Any] = {}
        self.order_queries: list[dict[str, Any]] = []
        self.cancelled_order_ids: list[str] = []

    def place_order(self, **params: Any) -> dict[str, Any]:
        """Return a synthetic accepted order id."""
        self.order_params = params
        return {"result": {"orderId": "order-123"}}

    def get_order(self, **params: Any) -> dict[str, Any]:
        """Return an exchange-style order state."""
        self.order_queries.append(params)
        filled_qty = "0.4" if self.status == "PartiallyFilled" else "1"
        return {
            "result": {
                "list": [
                    {
                        "orderStatus": self.status,
                        "cumExecQty": filled_qty,
                        "avgPrice": "100.25",
                    }
                ]
            }
        }

    def cancel_order(self, **params: Any) -> dict[str, Any]:
        """Record cancellation of any remaining order quantity."""
        self.cancelled_order_ids.append(str(params["order_id"]))
        return {"retCode": 0}


def test_risk_sizes_down_to_qty_step() -> None:
    """Size by the fixed risk budget and floor to the instrument step."""
    result = assess_trade(
        BUY,
        equity=10_000,
        qty_step=0.3,
        min_qty=0.3,
        kill_switch="missing-kill-file",
    )

    assert result == RiskResult(True, 4.8, "risk checks passed")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"daily_pnl": -200}, "maximum daily loss"),
        ({"open_positions": 1}, "position limit"),
    ],
)
def test_risk_vetoes_daily_loss_and_open_position(
    overrides: dict[str, object], reason: str
) -> None:
    """Hard risk limits cannot be overridden by a signal."""
    arguments: dict[str, object] = {
        "equity": 10_000,
        "qty_step": 0.1,
        "min_qty": 0.1,
        "kill_switch": "missing-kill-file",
    }
    arguments.update(overrides)

    result = assess_trade(BUY, **arguments)  # type: ignore[arg-type]

    assert not result.allowed
    assert reason in result.reason


def test_risk_vetoes_kill_switch_and_cooldown(tmp_path: Path) -> None:
    """The kill file and a recent loss each block new orders."""
    kill_file = tmp_path / "KILL"
    kill_file.touch()
    killed = assess_trade(
        BUY,
        equity=1000,
        qty_step=0.1,
        min_qty=0.1,
        kill_switch=kill_file,
    )
    cooling_down = assess_trade(
        BUY,
        equity=1000,
        qty_step=0.1,
        min_qty=0.1,
        kill_switch=tmp_path / "absent",
        last_loss_at=datetime.now(UTC),
        now=datetime.now(UTC) + timedelta(seconds=1),
    )

    assert not killed.allowed and "kill switch" in killed.reason
    assert not cooling_down.allowed and "cooldown" in cooling_down.reason


def test_risk_vetoes_minimum_qty_if_rounding_would_exceed_risk() -> None:
    """Never round a below-minimum quantity up past the risk budget."""
    result = assess_trade(
        BUY,
        equity=100,
        qty_step=0.1,
        min_qty=0.1,
        kill_switch="missing-kill-file",
    )

    assert not result.allowed
    assert "below minimum" in result.reason


def test_paper_order_simulates_fill_without_exchange_calls() -> None:
    """Paper orders simulate fills locally and preserve protection prices."""
    result = execute_order(BUY, 0.5)

    assert result.status == "filled"
    assert result.paper
    assert result.filled_qty == 0.5
    assert result.average_price == BUY.entry


def test_testnet_order_has_unique_id_and_attached_protection() -> None:
    """Private order submission passes SL and TP and confirms the fill."""
    exchange = FakeExchange()

    result = execute_order(BUY, 1.0, mode="testnet", exchange=exchange, poll_interval=0)

    assert result.status == "filled"
    assert result.filled_qty == 1
    assert exchange.order_params["stopLoss"] == "90"
    assert exchange.order_params["takeProfit"] == "120"
    assert exchange.order_params["orderLinkId"] == result.order_link_id
    assert len(result.order_link_id) == 32


def test_executor_reports_partial_fill() -> None:
    """Partial execution quantity is surfaced instead of being treated as full."""
    exchange = FakeExchange(status="PartiallyFilled")

    result: ExecutionResult = execute_order(
        BUY, 1.0, mode="testnet", exchange=exchange, poll_interval=0
    )

    assert result.status == "partial"
    assert result.filled_qty == 0.4
    assert exchange.cancelled_order_ids == ["order-123"]
    assert "cancellation requested" in result.message


def test_executor_rejects_order_without_valid_stop_and_target() -> None:
    """Every submitted order must have protective prices on valid sides."""
    unprotected = Signal("buy", 100.0, 101.0, 120.0)

    with pytest.raises(ValueError, match="stop < entry < target"):
        execute_order(unprotected, 1.0)


def test_live_execution_requires_explicit_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A supplied client cannot bypass the live mode confirmation gate."""
    monkeypatch.setenv("MODE", "live")
    monkeypatch.delenv("CONFIRM_LIVE", raising=False)

    with pytest.raises(RuntimeError, match="CONFIRM_LIVE=YES"):
        execute_order(BUY, 1.0, mode="live", exchange=FakeExchange())


def test_exchange_wrapper_retries_transient_network_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry a transient network error, with bounded delays and attempts."""
    attempts = 0
    delays: list[float] = []

    def flaky_call(**params: object) -> dict[str, object]:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("temporary network failure")
        return {"ok": True}

    monkeypatch.setattr("trader.exchange.time.sleep", delays.append)

    result = ExchangeClient._call(flaky_call)

    assert result == {"ok": True}
    assert attempts == 3
    assert delays == [0.25, 0.5]
