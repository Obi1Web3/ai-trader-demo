"""Restart-safe trading loop and command-line entry point."""

from __future__ import annotations

import argparse
import json
import signal as signal_module
import threading
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from trader.ai_filter import filter_signal
from trader.backtest import run_backtest
from trader.config import load_settings
from trader.data import fetch_klines
from trader.exchange import ExchangeClient
from trader.executor import execute_order
from trader.logger import log_decision
from trader.risk import RiskResult, assess_trade
from trader.strategy import Signal, generate_signal

DEFAULT_STATE_PATH = "data/public/state.json"
DEFAULT_STATE: dict[str, Any] = {
    "open_position": None,
    "daily_pnl": 0.0,
    "daily_date": None,
    "daily_start_equity": None,
    "equity": None,
    "last_loss_at": None,
    "last_processed_candle_time": None,
}


def load_state(path: str | Path = DEFAULT_STATE_PATH) -> dict[str, Any]:
    """Load persisted state, halting rather than trade if it is corrupted."""
    state_path = Path(path)
    if not state_path.exists():
        return DEFAULT_STATE.copy()
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("state file is unreadable; trading is halted") from error
    if not isinstance(state, dict) or not set(DEFAULT_STATE).issubset(state):
        raise RuntimeError("state file is incomplete; trading is halted")
    return _public_state(state)


def save_state(state: dict[str, Any], path: str | Path = DEFAULT_STATE_PATH) -> None:
    """Atomically persist public state without environment credentials."""
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = state_path.with_suffix(state_path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(_public_state(state), indent=2) + "\n", encoding="utf-8"
    )
    temporary_path.replace(state_path)


def run_cycle(
    settings: dict[str, Any] | None = None,
    *,
    candles: pd.DataFrame | None = None,
    now: datetime | None = None,
    exchange: ExchangeClient | None = None,
    state_path: str | Path | None = None,
    decisions_path: str | Path | None = None,
    equity_path: str | Path | None = None,
) -> dict[str, Any]:
    """Process at most one new closed candle, then persist state and decision."""
    config = settings or load_settings()
    mode = str(config["mode"])
    paths = config.get("paths", {})
    state_file = Path(state_path or paths.get("state", DEFAULT_STATE_PATH))
    decision_file = decisions_path or paths.get(
        "decisions", "data/public/decisions.jsonl"
    )
    equity_file = equity_path or paths.get("equity", "data/public/equity.json")
    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        raise ValueError("now must include a timezone")

    client = exchange
    if client is None and (candles is None or mode != "paper"):
        client = ExchangeClient(mode=mode)
    market = (
        candles
        if candles is not None
        else fetch_klines(
            symbol=str(config.get("symbol", "BTCUSDT")),
            interval=str(config.get("interval", "15")),
            category=str(config.get("category", "linear")),
            exchange=client,
        )
    )
    state = load_state(state_file)
    risk_config = config.get("risk", {})
    equity = float(state.get("equity") or risk_config.get("starting_equity", 10_000.0))
    if mode in {"testnet", "live"}:
        if client is None:
            raise RuntimeError("exchange client is unavailable")
        equity = _read_account_equity(client)
        state["equity"] = equity
        _sync_exchange_position(state, client, config, equity, current_time)

    day = current_time.astimezone(UTC).date().isoformat()
    if state.get("daily_date") != day:
        state["daily_date"] = day
        state["daily_start_equity"] = equity
        state["daily_pnl"] = 0.0
    elif mode in {"testnet", "live"}:
        daily_start = float(state.get("daily_start_equity") or equity)
        state["daily_pnl"] = equity - daily_start

    interval_minutes = int(config.get("interval", 15))
    closed = _closed_candles(market, current_time, interval_minutes)
    if closed.empty:
        save_state(state, state_file)
        return {"status": "no_closed_candle"}
    candle_time = _candle_time(closed.iloc[-1]["timestamp"])
    if state.get("last_processed_candle_time") == candle_time:
        save_state(state, state_file)
        return {"status": "already_processed", "candle_time": candle_time}

    state["last_processed_candle_time"] = candle_time
    signal_value: Signal | None = None
    ai_value: dict[str, Any] | None = None
    risk_value: RiskResult | None = None
    order_value: dict[str, Any] | None = None
    pnl = 0.0

    if state.get("open_position"):
        if mode == "paper":
            pnl, position_closed = _close_paper_position(
                state["open_position"], closed.iloc[-1]
            )
            if position_closed:
                state["open_position"] = None
                equity += pnl
                state["equity"] = equity
                state["daily_pnl"] = float(state.get("daily_pnl", 0)) + pnl
                if pnl < 0:
                    state["last_loss_at"] = current_time.isoformat()
                order_value = {"status": "closed"}
            else:
                order_value = {"status": "position_open"}
        else:
            order_value = {"status": "exchange_position_open"}
    else:
        signal_value = generate_signal(
            closed,
            allow_short=bool(config.get("strategy", {}).get("allow_short", False)),
        )
        if signal_value is not None:
            ai_config = config.get("ai", {})
            if ai_config.get("enabled", True):
                ai_result = filter_signal(
                    signal_value,
                    closed,
                    base_url=str(
                        ai_config.get(
                            "base_url", "https://api.openai.com/v1/chat/completions"
                        )
                    ),
                    model=str(ai_config.get("model", "gpt-4o-mini")),
                    confidence_threshold=float(
                        ai_config.get("confidence_threshold", 0.6)
                    ),
                    timeout=float(ai_config.get("timeout_seconds", 10)),
                    include_headlines=bool(ai_config.get("include_headlines", False)),
                )
                ai_value = ai_result.verdict.model_dump()
                ai_approved = ai_result.approved
            else:
                ai_approved = True
            if ai_approved:
                qty_step, min_qty = _quantity_constraints(client, config, mode)
                risk_value = assess_trade(
                    signal_value,
                    equity=equity,
                    daily_pnl=float(state.get("daily_pnl", 0)),
                    open_positions=0,
                    qty_step=qty_step,
                    min_qty=min_qty,
                    last_loss_at=_parse_datetime(state.get("last_loss_at")),
                    risk_pct=float(risk_config.get("risk_pct", 0.005)),
                    max_daily_loss_pct=float(
                        risk_config.get("max_daily_loss_pct", 0.02)
                    ),
                    max_open_positions=1,
                    cooldown=timedelta(
                        seconds=float(risk_config.get("cooldown_seconds", 900))
                    ),
                    kill_switch=paths.get("kill_switch", "data/private/KILL"),
                )
                if risk_value.allowed:
                    execution = execute_order(
                        signal_value,
                        risk_value.quantity,
                        mode=mode,
                        category=str(config.get("category", "linear")),
                        symbol=str(config.get("symbol", "BTCUSDT")),
                        exchange=client,
                    )
                    order_value = asdict(execution)
                    if (
                        execution.status in {"filled", "partial"}
                        and execution.filled_qty > 0
                    ):
                        state["open_position"] = {
                            "side": signal_value.side,
                            "entry": execution.average_price or signal_value.entry,
                            "stop": signal_value.stop,
                            "target": signal_value.target,
                            "quantity": execution.filled_qty,
                            "opened_at": candle_time,
                            "equity_at_open": equity,
                        }
            else:
                order_value = {"status": "skipped_by_ai"}

    state["equity"] = equity
    save_state(state, state_file)
    decision = {
        "time": current_time.isoformat(),
        "candle_time": candle_time,
        "signal": asdict(signal_value) if signal_value is not None else None,
        "ai_verdict": ai_value,
        "risk_result": asdict(risk_value) if risk_value is not None else None,
        "order_result": order_value,
        "pnl": pnl,
    }
    log_decision(
        decision,
        equity=equity,
        decisions_path=decision_file,
        equity_path=equity_file,
    )
    return {"status": "processed", **decision}


def main(argv: list[str] | None = None) -> None:
    """Run backtest mode once, one scheduled cycle, or the continuous loop."""
    parser = argparse.ArgumentParser(description="Safe-by-default Bybit trading demo")
    parser.add_argument("--once", action="store_true", help="run exactly one cycle")
    args = parser.parse_args(argv)
    settings = load_settings()
    if settings["mode"] == "backtest":
        history = fetch_klines(
            symbol=str(settings.get("symbol", "BTCUSDT")),
            interval=str(settings.get("interval", "15")),
            category=str(settings.get("category", "linear")),
        )
        backtest_config = settings.get("backtest", {})
        run_backtest(
            history,
            fee_rate=float(backtest_config.get("fee_rate", 0.001)),
            slippage_rate=float(backtest_config.get("slippage_rate", 0.0005)),
            starting_equity=float(backtest_config.get("starting_equity", 10_000.0)),
            results_path=backtest_config.get("results_path", "results.json"),
        )
        return
    if args.once:
        run_cycle(settings)
        return

    stop_event = threading.Event()

    def request_stop(signum: int, frame: object) -> None:
        """Ask the continuous loop to finish its current wait and exit."""
        del signum, frame
        stop_event.set()

    signal_module.signal(signal_module.SIGINT, request_stop)
    signal_module.signal(signal_module.SIGTERM, request_stop)
    poll_seconds = float(settings.get("poll_seconds", 15))
    while not stop_event.is_set():
        try:
            run_cycle(settings)
        except Exception:
            # SDK errors can include request details, so do not print exception text.
            stop_event.wait(poll_seconds)
            continue
        stop_event.wait(poll_seconds)


def _closed_candles(
    candles: pd.DataFrame, current_time: datetime, interval_minutes: int
) -> pd.DataFrame:
    """Filter out the still-forming latest Bybit candle."""
    if "timestamp" not in candles.columns:
        raise ValueError("candle data must contain timestamps")
    times = pd.to_datetime(candles["timestamp"], utc=True)
    closes_at = times + pd.to_timedelta(interval_minutes, unit="min")
    return candles.loc[closes_at <= pd.Timestamp(current_time)].copy()


def _candle_time(value: object) -> str:
    """Normalize candle time to ISO format in UTC."""
    return pd.Timestamp(value).tz_convert("UTC").isoformat()


def _parse_datetime(value: object) -> datetime | None:
    """Parse a persisted ISO timestamp for the risk cooldown check."""
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _close_paper_position(
    position: dict[str, Any], candle: pd.Series
) -> tuple[float, bool]:
    """Close a paper position on stop or target, conservatively choosing stop."""
    side = position["side"]
    stop = float(position["stop"])
    target = float(position["target"])
    low = float(candle["low"])
    high = float(candle["high"])
    if side == "buy":
        exit_price = stop if low <= stop else target if high >= target else None
        multiplier = 1
    else:
        exit_price = stop if high >= stop else target if low <= target else None
        multiplier = -1
    if exit_price is None:
        return 0.0, False
    pnl = (float(exit_price) - float(position["entry"])) * multiplier
    return pnl * float(position["quantity"]), True


def _read_account_equity(exchange: ExchangeClient) -> float:
    """Read unified wallet equity without exposing response details."""
    response = exchange.get_wallet_balance(accountType="UNIFIED", coin="USDT")
    accounts = response.get("result", {}).get("list", [])
    if not accounts:
        raise RuntimeError("unified wallet equity is unavailable")
    return float(accounts[0]["totalEquity"])


def _sync_exchange_position(
    state: dict[str, Any],
    exchange: ExchangeClient,
    settings: dict[str, Any],
    equity: float,
    current_time: datetime,
) -> None:
    """Reconcile persisted state with the actual exchange position."""
    response = exchange.get_positions(
        category=str(settings.get("category", "linear")),
        symbol=str(settings.get("symbol", "BTCUSDT")),
    )
    rows = response.get("result", {}).get("list", [])
    active = next((row for row in rows if float(row.get("size", 0) or 0) > 0), None)
    previous = state.get("open_position")
    if active is not None:
        state["open_position"] = {
            "side": "buy" if active.get("side") == "Buy" else "sell",
            "entry": float(active.get("avgPrice", 0) or 0),
            "stop": float(active.get("stopLoss", 0) or 0),
            "target": float(active.get("takeProfit", 0) or 0),
            "quantity": float(active.get("size", 0) or 0),
            "opened_at": (
                previous.get("opened_at") if previous else current_time.isoformat()
            ),
            "equity_at_open": (
                previous.get("equity_at_open", equity) if previous else equity
            ),
        }
    elif previous:
        if equity < float(previous.get("equity_at_open", equity)):
            state["last_loss_at"] = current_time.isoformat()
        state["open_position"] = None


def _quantity_constraints(
    exchange: ExchangeClient | None, settings: dict[str, Any], mode: str
) -> tuple[float, float]:
    """Return live instrument filters or paper config defaults."""
    risk_config = settings.get("risk", {})
    default_step = float(risk_config.get("qty_step", 0.001))
    default_min = float(risk_config.get("min_qty", default_step))
    if mode == "paper":
        return default_step, default_min
    if exchange is None:
        raise RuntimeError("exchange client is unavailable")
    response = exchange.get_instruments_info(
        category=str(settings.get("category", "linear")),
        symbol=str(settings.get("symbol", "BTCUSDT")),
    )
    instruments = response.get("result", {}).get("list", [])
    if not instruments:
        raise RuntimeError("instrument quantity rules are unavailable")
    lot_filter = instruments[0]["lotSizeFilter"]
    return float(lot_filter["qtyStep"]), float(lot_filter["minOrderQty"])


def _public_state(state: dict[str, Any]) -> dict[str, Any]:
    """Keep only the documented state fields and position values."""
    public = {key: state.get(key) for key in DEFAULT_STATE}
    position = public.get("open_position")
    if isinstance(position, dict):
        position_keys = {
            "side",
            "entry",
            "stop",
            "target",
            "quantity",
            "opened_at",
            "equity_at_open",
        }
        public["open_position"] = {
            key: value for key, value in position.items() if key in position_keys
        }
    return public


if __name__ == "__main__":
    main()
