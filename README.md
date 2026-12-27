# ai-trader-demo

A Python 3.11+ educational crypto trading bot for Bybit V5, built around the
official `pybit` SDK. The bot uses closed candles, a deterministic risk gate,
attached stop loss and take profit, and an optional advisory LLM filter.

## Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```

Put credentials only in your local `.env` file. Add values locally for
`BYBIT_API_KEY`, `BYBIT_API_SECRET`, and `LLM_API_KEY`; never commit `.env` or
share its contents. `.env.example` lists variable names only. Configuration
lives in `config/settings.yaml`.

## Modes

The default mode is `paper`.

| Mode | Behavior |
| --- | --- |
| `backtest` | Replays downloaded candles with configured fees and slippage, then writes `results.json`. |
| `paper` | Simulates fills locally. Public market data uses Bybit testnet; no private order endpoint is called. |
| `testnet` | Sends orders to Bybit testnet using testnet API credentials. |
| `live` | Sends orders to mainnet and requires both `MODE=live` and `CONFIRM_LIVE=YES`. Keep this disabled for routine demos. |

Run one cycle with `python -m trader.main --once`. Without `--once`, the bot
continues polling and handles Ctrl+C or a termination signal. A cycle acts only
on a newly closed candle. State is stored in `data/public/state.json` so a
scheduled run can resume its position, daily PnL, and last processed candle.

Backtest reports include win rate, profit factor, return, and maximum drawdown.
Backtest results are not predictive and do not represent expected live results.

## Dashboard

The static dashboard reads only `data/public/equity.json` and
`data/public/decisions.jsonl`. It has no backend calls and needs no API key.
GitHub Pages publishes the `docs/` files together with those public data files.
In repository settings, choose **Pages → Build and deployment → GitHub Actions**.
For a local preview, run `python -m http.server 8000` from the repository root
and open `http://localhost:8000/docs/`.

## Create Bybit testnet credentials safely

1. Sign in to the separate [Bybit Testnet](https://testnet.bybit.com/) account.
   Testnet is separate from mainnet and from Bybit Demo Trading.
2. On the Bybit website, open the official
   [Testnet API Management page](https://testnet.bybit.com/app/user/api-management)
   and create a new key. Bybit says key creation is done on its website, and
   new accounts may have a 48-hour API-key restriction.
3. Grant only the read and trading permissions needed for orders, positions,
   and account equity. Leave withdrawal and transfer permissions disabled.
   Complete Bybit’s verification and copy the secret when it is shown.
4. For local runs, put the key and secret in your ignored `.env` file. For the
   scheduled GitHub job, add repository or environment Actions secrets named
   `BYBIT_TESTNET_API_KEY`, `BYBIT_TESTNET_API_SECRET`, and `LLM_API_KEY` under
   **Settings → Secrets and variables → Actions**. Never put values in YAML,
   commits, issues, or screenshots.
5. The scheduled job sets `MODE=testnet`, runs once, and commits only public
   state and decision files. Review the `testnet` environment settings and
   restrict who can change its secrets before enabling the workflow.

## Safety checklist

- Begin in `paper`; test strategy changes against synthetic tests and history.
- Use a dedicated testnet key with trading access only and withdrawals off.
- Keep `risk_pct` small, the daily loss cap enabled, and the kill switch file
  `data/private/KILL` available for an immediate local halt.
- Confirm every order has an attached stop loss and take profit. The risk gate
  is plain code, limits the bot to one position, and can veto the AI.
- The LLM is advisory. It cannot change quantity or protective prices. Missing,
  timed-out, or invalid AI responses skip the trade.
- Never enable live mode for a demo run. Live requires both `MODE=live` and
  `CONFIRM_LIVE=YES`; use a separate key with no withdrawal permission if you
  independently choose to test mainnet.
- Treat `data/public/` and the dashboard as public. Do not place credentials or
  private account details there.

## Extend the strategy and AI prompt

Edit `src/trader/strategy.py` to change entry rules. Keep signal direction,
entry, stop, and target internally consistent, and add synthetic candle tests
in `tests/`. Indicator helpers are in `src/trader/indicators.py` and use only
current and previous candle values.

The advisory system prompt and candle summary are built in
`src/trader/ai_filter.py`. Keep the required JSON schema and fail-closed skip
behavior. The prompt must not control size or remove stops. Update the mocked
AI filter tests when changing prompt fields or response rules.

This project is for education and demonstration, not financial advice.
Cryptocurrency trading can result in substantial loss. Backtest results are
not predictive.

## Development

```powershell
ruff check .
pytest
```
