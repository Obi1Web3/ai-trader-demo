# ai-trader-demo

A Python 3.11+ educational crypto trading bot for Bybit V5, built around the
official `pybit` SDK. This repository is being developed in phases. The current
scaffold is not a finished trading system and must not be used to place trades.

## Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```

Put credentials only in your local `.env` file. Never commit that file or share
its contents. `.env.example` lists variable names only. Configuration lives in
`config/settings.yaml`.

## Modes

The default mode is `paper`. Supported modes are `backtest`, `paper`, `testnet`,
and `live`. Live operation must require both `MODE=live` and
`CONFIRM_LIVE=YES`; do not enable it until all safety controls are implemented
and reviewed. Paper mode is intended to simulate orders.

## Safety

Use least-privilege Bybit testnet API keys: enable trading access only, disable
withdrawals, and keep the secret in an environment variable. Start in paper
mode, test on testnet, set position and loss limits, and verify stop loss and
take profit behavior before considering any live use. Never put API keys in
source code, logs, screenshots, or the public dashboard.

When implemented, the plain-code risk gate will retain veto power over the AI;
the AI is advisory and cannot increase position size or remove protective
orders. Review strategy and prompt changes before running them. Backtest
results are not predictive. This project is for education and demonstration,
not financial advice. Cryptocurrency trading can result in substantial loss.

## Development

```powershell
ruff check .
pytest
```

Strategy and AI prompt extension guidance will be added with their respective
implementation phases.
