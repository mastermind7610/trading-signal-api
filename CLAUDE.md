# Project context

TRADING_SIMMS is a Python/FastAPI research and paper-trading simulator. It
does not connect to a broker or place live orders. `main.py` declares API
version 1.3.0; verify current code rather than assuming older README examples
or historical research descriptions still match production behavior.

## Layout

- `main.py`: app setup, routers, error handlers, health endpoint and API version.
- `routes/`: thin HTTP endpoints and API-key authentication; `schemas/`:
  Pydantic request/response contracts.
- `services/`: Yahoo Finance data, indicators, signal and explanations,
  position decisions, backtesting, probability research primitives and logging.
- `pipeline/`: daily paper-ledger CLI, accounting and repository interfaces,
  including MongoDB storage.
- `research/`: frozen research data, manifest, studies, scripts and results;
  `tests/`: offline unit and integration tests; `scripts/`: supporting tools.
- `README.md`: usage and operational details; `METRICS.md`: recorded research
  findings; `.github/workflows/deploy.yml` and `Dockerfile`: CI/deployment.

## Data flow and behavior

`POST /signal` fetches adjusted daily Yahoo Finance bars, builds features,
generates a 20/50 moving-average BUY/SELL/HOLD signal, sizes a long-only
position and explains the decision. The falling-trend BUY veto remains; the
overbought-RSI and bearish-MACD BUY vetoes and four SELL overrides were
removed. SELL and HOLD both target cash. The crossover confidence is a
heuristic strength score, not a calibrated probability.

`POST /backtest` replays signals from each close with next-open fills, a
configurable flat cost on position changes, and a buy-and-hold comparison.
The daily pipeline uses completed bars and the prior close's signal to
update each symbol's paper ledger idempotently; `GET /ledger/{symbol}` reads
the ledger. `services/probability.py` and `research/` contain the separate
five-day directional-probability experiment; it is not wired into the API
signal or decision sizing. Preserve recorded research artifacts and holdout
boundaries; do not rerun or overwrite holdout results casually.

## Conventions

- Keep routes thin; put calculations and business rules in services or the
  pipeline, and maintain the Pydantic schemas alongside API changes.
- Handle missing, incomplete, NaN and non-finite feature inputs deliberately;
  preserve existing fallback behavior and avoid look-ahead in backtests.
- Keep tests offline using fixtures, mocks and in-memory repositories instead
  of live Yahoo Finance, MongoDB, Azure or GitHub calls.
- Keep existing accounting, API contracts, explanations and tests consistent
  when changing signal behavior. Do not treat heuristic confidence as a
  directional probability or a research result as a proven edge.

## Testing

Before every commit, run `python -m ruff check .` as well as pytest, because CI lints before it tests.

Use the project virtual environment, for example `.venv\Scripts\python.exe -m
ruff check .` and `.venv\Scripts\python.exe -m pytest -q` on Windows. CI
uses Python 3.13 and installs `requirements-dev.txt`; lint configuration is
in `pyproject.toml`.

## Deployment

GitHub Actions runs Ruff then pytest for pushes and pull requests to `main`.
The deployment job runs after tests for non-PR events, builds and pushes a
commit-tagged image to Azure Container Registry, logs in to Azure, updates
the Container App, and updates the scheduled daily-run job if it exists.
The Docker image runs the API by default; `paper-ledger` runs the pipeline.
Protected API routes require `API_KEY` via `X-API-Key`; the MongoDB-backed
ledger uses `MONGODB_URI`. Never commit credentials or assume a deploy has
succeeded without checking its run. See the workflow and README for details.
