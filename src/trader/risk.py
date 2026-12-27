"""Plain-code position sizing and trade vetoes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from trader.strategy import Signal


@dataclass(frozen=True)
class RiskResult:
    """Result of the deterministic risk gate."""

    allowed: bool
    quantity: float = 0.0
    reason: str = ""


def assess_trade(
    signal: Signal,
    *,
    equity: float,
    daily_pnl: float = 0.0,
    open_positions: int = 0,
    qty_step: float,
    min_qty: float,
    last_loss_at: datetime | None = None,
    now: datetime | None = None,
    risk_pct: float = 0.005,
    max_daily_loss_pct: float = 0.02,
    max_open_positions: int = 1,
    cooldown: timedelta = timedelta(minutes=15),
    kill_switch: str | Path = "data/private/KILL",
) -> RiskResult:
    """Veto unsafe trades and size accepted trades to a fixed equity risk.

    Quantity is rounded down to the exchange step. If that falls below the
    instrument minimum, the trade is rejected rather than rounded up and
    exceeding the risk budget.
    """
    if Path(kill_switch).exists():
        return RiskResult(False, reason="kill switch is active")
    if equity <= 0 or not 0 < risk_pct <= 1 or not 0 < max_daily_loss_pct <= 1:
        return RiskResult(False, reason="invalid equity or risk configuration")
    if max_open_positions < 1 or open_positions >= min(max_open_positions, 1):
        return RiskResult(False, reason="open position limit reached")
    if daily_pnl <= -(equity * max_daily_loss_pct):
        return RiskResult(False, reason="maximum daily loss reached")
    if last_loss_at is not None:
        current_time = now or datetime.now(UTC)
        if last_loss_at.tzinfo is None or current_time.tzinfo is None:
            return RiskResult(
                False, reason="cooldown timestamps must include a timezone"
            )
        if current_time - last_loss_at < cooldown:
            return RiskResult(False, reason="loss cooldown is active")
    if qty_step <= 0 or min_qty <= 0:
        return RiskResult(False, reason="invalid instrument quantity constraints")

    stop_distance = abs(signal.entry - signal.stop)
    if stop_distance <= 0:
        return RiskResult(False, reason="stop distance must be positive")
    if signal.side == "buy" and not signal.stop < signal.entry < signal.target:
        return RiskResult(False, reason="long signal has invalid stop or target")
    if signal.side == "sell" and not signal.target < signal.entry < signal.stop:
        return RiskResult(False, reason="short signal has invalid stop or target")

    risk_budget = Decimal(str(equity)) * Decimal(str(risk_pct))
    raw_quantity = risk_budget / Decimal(str(stop_distance))
    step = Decimal(str(qty_step))
    quantity = (raw_quantity / step).to_integral_value(rounding=ROUND_DOWN) * step
    if quantity < Decimal(str(min_qty)):
        return RiskResult(False, reason="risk-sized quantity is below minimum quantity")
    return RiskResult(True, float(quantity), "risk checks passed")
