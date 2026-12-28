"""Exchange session configuration tests."""

import sys
from types import ModuleType
from typing import Any

import pytest

from trader.exchange import ExchangeClient


@pytest.mark.parametrize(
    ("mode", "expected_testnet", "expected_demo"),
    [("paper", True, False), ("testnet", False, True), ("live", False, False)],
)
def test_session_mode_flags(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    expected_testnet: bool,
    expected_demo: bool,
) -> None:
    """Use Bybit demo for testnet mode and keep other endpoints distinct."""
    captured: dict[str, Any] = {}

    class FakeHTTP:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    pybit_module = ModuleType("pybit")
    unified_trading_module = ModuleType("pybit.unified_trading")
    unified_trading_module.HTTP = FakeHTTP  # type: ignore[attr-defined]
    pybit_module.unified_trading = unified_trading_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pybit", pybit_module)
    monkeypatch.setitem(sys.modules, "pybit.unified_trading", unified_trading_module)
    monkeypatch.setenv("CONFIRM_LIVE", "YES")

    ExchangeClient(mode=mode)

    assert captured["testnet"] is expected_testnet
    assert captured["demo"] is expected_demo
