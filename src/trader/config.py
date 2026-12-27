"""Load settings and environment configuration without exposing credentials."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

SUPPORTED_MODES = {"backtest", "paper", "testnet", "live"}


def load_settings(path: str | Path = "config/settings.yaml") -> dict[str, Any]:
    """Load YAML settings, apply MODE from the environment, and check safety."""
    load_dotenv(override=False)
    settings_path = Path(path)
    with settings_path.open(encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file) or {}
    if not isinstance(settings, dict):
        raise ValueError("settings file must contain a YAML mapping")

    mode = os.getenv("MODE", str(settings.get("mode", "paper"))).lower()
    if mode not in SUPPORTED_MODES:
        raise ValueError(f"unsupported MODE: {mode}")
    if mode == "live" and os.getenv("CONFIRM_LIVE") != "YES":
        raise RuntimeError("live mode requires MODE=live and CONFIRM_LIVE=YES")
    settings["mode"] = mode
    return settings
