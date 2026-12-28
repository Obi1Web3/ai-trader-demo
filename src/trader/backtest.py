"""Historical strategy replay with conservative fills and performance metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from trader.strategy import Signal, generate_signal


def run_backtest(
    candles: pd.DataFrame,
    *,
    fee_rate: float = 0.001,
    slippage_rate: float = 0.0005,
    starting_equity: float = 10_000.0,
    allow_short: bool = False,
    results_path: str | Path = "results.json",
) -> dict[str, Any]:
    """Replay signals at the following candle open and write summary metrics.

    The simulator uses one unit per position. When stop and target are both
    touched in one candle, it assumes the stop filled first. Any final open
    position is marked out at the last close with exit slippage and fees.
    """
    if fee_rate < 0 or slippage_rate < 0 or starting_equity <= 0:
        raise ValueError(
            "fees and slippage must be nonnegative; equity must be positive"
        )
    required = {"open", "high", "low", "close"}
    missing = required.difference(candles.columns)
    if missing:
        raise ValueError(f"backtest candles missing: {', '.join(sorted(missing))}")

    equity = float(starting_equity)
    equity_curve = [equity]
    trades: list[dict[str, float | str]] = []
    position: dict[str, float | str] | None = None

    for index in range(1, len(candles)):
        candle = candles.iloc[index]
        if position is None:
            signal = generate_signal(candles.iloc[:index], allow_short=allow_short)
            if signal is not None:
                position = _open_position(signal, float(candle["open"]), slippage_rate)

        if position is not None:
            exit_info = _check_exit(position, candle, slippage_rate)
            if exit_info is not None:
                pnl = _close_pnl(position, exit_info[0], fee_rate)
                equity += pnl
                trades.append(
                    {
                        "side": str(position["side"]),
                        "entry": float(position["entry"]),
                        "exit": exit_info[0],
                        "pnl": pnl,
                    }
                )
                position = None
        marked_equity = equity
        if position is not None:
            marked_equity += _unrealized_pnl(position, float(candle["close"]), fee_rate)
        equity_curve.append(marked_equity)

    if position is not None and len(candles):
        last_close = float(candles.iloc[-1]["close"])
        exit_price = _apply_slippage(
            last_close, is_buy=position["side"] == "sell", rate=slippage_rate
        )
        pnl = _close_pnl(position, exit_price, fee_rate)
        equity += pnl
        trades.append(
            {
                "side": str(position["side"]),
                "entry": float(position["entry"]),
                "exit": exit_price,
                "pnl": pnl,
            }
        )
        equity_curve[-1] = equity

    profits = [float(trade["pnl"]) for trade in trades if float(trade["pnl"]) > 0]
    losses = [float(trade["pnl"]) for trade in trades if float(trade["pnl"]) < 0]
    gross_profit = sum(profits)
    gross_loss = abs(sum(losses))
    peaks = pd.Series(equity_curve, dtype=float).cummax()
    drawdowns = (peaks - pd.Series(equity_curve, dtype=float)) / peaks
    result: dict[str, Any] = {
        "starting_equity": float(starting_equity),
        "final_equity": equity,
        "net_pnl": equity - starting_equity,
        "return_pct": (equity / starting_equity - 1) * 100,
        "trade_count": len(trades),
        "win_rate_pct": len(profits) / len(trades) * 100 if trades else 0.0,
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "max_drawdown_pct": float(drawdowns.max() * 100) if len(drawdowns) else 0.0,
        "fee_rate": fee_rate,
        "slippage_rate": slippage_rate,
        "trades": trades,
        "equity_curve": equity_curve,
    }
    _write_results(Path(results_path), result)
    return result


def _open_position(
    signal: Signal, open_price: float, slippage: float
) -> dict[str, float | str]:
    """Apply entry slippage and preserve the signal's stop and target distances."""
    is_buy = signal.side == "buy"
    entry = _apply_slippage(open_price, is_buy=is_buy, rate=slippage)
    stop_distance = abs(signal.entry - signal.stop)
    target_distance = abs(signal.target - signal.entry)
    if is_buy:
        stop, target = entry - stop_distance, entry + target_distance
    else:
        stop, target = entry + stop_distance, entry - target_distance
    return {"side": signal.side, "entry": entry, "stop": stop, "target": target}


def _check_exit(
    position: dict[str, float | str], candle: pd.Series, slippage: float
) -> tuple[float, str] | None:
    """Apply stop-first candle handling and adverse exit slippage."""
    side = position["side"]
    stop = float(position["stop"])
    target = float(position["target"])
    if side == "buy":
        raw_exit = (
            stop
            if float(candle["low"]) <= stop
            else (target if float(candle["high"]) >= target else None)
        )
        is_buy_exit = False
    else:
        raw_exit = (
            stop
            if float(candle["high"]) >= stop
            else (target if float(candle["low"]) <= target else None)
        )
        is_buy_exit = True
    if raw_exit is None:
        return None
    return (
        _apply_slippage(raw_exit, is_buy=is_buy_exit, rate=slippage),
        "stop_or_target",
    )


def _close_pnl(
    position: dict[str, float | str], exit_price: float, fee_rate: float
) -> float:
    """Calculate one-unit realized PnL after both-side trading fees."""
    entry = float(position["entry"])
    sign = 1 if position["side"] == "buy" else -1
    return sign * (exit_price - entry) - fee_rate * (entry + exit_price)


def _unrealized_pnl(
    position: dict[str, float | str], mark_price: float, fee_rate: float
) -> float:
    """Mark an open position to market, including estimated round-trip fees."""
    entry = float(position["entry"])
    sign = 1 if position["side"] == "buy" else -1
    return sign * (mark_price - entry) - fee_rate * (entry + mark_price)


def _apply_slippage(price: float, *, is_buy: bool, rate: float) -> float:
    """Move a fill against the simulated trader by the configured rate."""
    return price * (1 + rate if is_buy else 1 - rate)


def _write_results(path: Path, result: dict[str, Any]) -> None:
    """Write backtest metrics to the requested JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
