# Stock Radar

[![Quality](https://github.com/yankesswang/Stock-Radar/actions/workflows/quality.yml/badge.svg)](https://github.com/yankesswang/Stock-Radar/actions/workflows/quality.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Local-first equity research & portfolio workbench for scenario DCF valuation,
SEC XBRL financials, technical signal scanning, unusual options flow, earnings
intelligence, and an AI-assisted live desk.

Stock Radar combines a FastAPI analytics backend with a React operations
console. It is designed for an individual research workflow: market data stays
local, scheduled analysis runs on the same machine, and external integrations
(Google Sheets, Telegram, Claude, Obsidian) are completely optional.

> Stock Radar is a research tool, not financial advice or an order-execution
> system. Validate market data and decisions independently before trading.

## Product tour

### Signal Radar

![Signal Radar ranking public-market technical setups](docs/assets/signal-radar-ui.jpg)

Scan the tracked universe for trend changes, momentum events, overbought and
oversold conditions, volume confirmation, and valuation context. Results are
ranked by signal strength instead of presented as an unfiltered alert stream.

### Stock research workspace

![NVDA stock research workspace with technical summary](docs/assets/stock-research-ui.jpg)

Each ticker has a unified research workspace with price action, technical
ratings, volatility, support and resistance, market context, fundamentals,
valuation, filings, news, and analyst revisions.

### Scenario-based DCF

![Scenario-based DCF valuation interface](docs/assets/dcf-analysis-ui.jpg)

DCF analysis exposes pessimistic, moderate, and optimistic assumptions rather
than returning a single opaque target. The interface shows confidence, scenario
weights, implied value, current price, and the complete calculation bridge.

### Financial statements and derived fundamentals

![SEC financial statement and fundamental analysis interface](docs/assets/financial-statements-ui.jpg)

Review annual or quarterly income statements, balance sheets, cash flows, and
derived ratios from SEC filings and XBRL company facts. Period-over-period
changes remain visible beside the reported values.

### Sector relative strength

![Sector relative-strength comparison interface](docs/assets/sector-rs-ui.jpg)

Compare SPDR sectors against SPY or directly against each other. Relative
strength scores, multi-horizon returns, trend direction, and rotation curves
make leadership changes easier to identify.

### Earnings calendar

![Earnings calendar and upcoming event list](docs/assets/earnings-calendar-ui.jpg)

Track upcoming earnings across the research universe in calendar and agenda
views, then move directly into the associated ticker workspace, conclusions,
and thesis history.

<p align="center"><sub>UI screenshots use public-market data captured from a local development instance. Prices, rankings, and event dates are illustrative and time-sensitive.</sub></p>

## Highlights

- **War Room** — portfolio directives, market regime, risk flags, opportunity
  tracking, daily reports, and decision history in one operational view.
- **Live Desk (Intraday AI Agent)** — event-driven intraday monitoring with
  price/news triage, AI manager decisions, red-team counter-review, and
  post-decision scorekeeping against SPY.
- **Options Flow** — unusual options activity scanner powered by CBOE delayed
  chains, whale contract ranking, and next-day OCC open-interest confirmation
  (opened vs. closed).
- **Valuation** — PE history, analyst forecasts, scenario-based DCF, peer
  comparison, SEC XBRL financial statements, and 60+ financial metrics.
- **Technical research** — candlesticks, support/resistance, trend lines,
  relative strength, volatility, volume profile, and multi-indicator signals.
- **Contextual Stock Chat** — streaming Q&A grounded in local market, filings,
  valuation, and portfolio data across single tickers, peers, sectors, or macro.
- **Portfolio intelligence** — manual portfolios and optional Google Sheets
  synchronization with live P&L, allocation, and risk context.
- **Earnings workflow** — calendar, filings, segment data, non-GAAP metrics,
  structured notes, conclusions, and thesis tracking.
- **Automated briefings** — scheduled post-market review, opportunity scanning,
  news curation, integrity manifests, and Telegram notifications.
- **Local-first safety** — SQLite WAL storage, Alembic migrations, protected
  mutation endpoints, single-leader background jobs, and durable async jobs.

## Architecture

```mermaid
flowchart LR
    Sources["Market and filing sources"] --> Pipelines["Python ingestion and analysis"]
    Pipelines --> Data["SQLite and local snapshots"]
    Data --> API["FastAPI API"]
    API --> Web["React and Vite workspace"]
    API --> Jobs["Scheduler and notification leader"]
    Jobs --> Reports["Reports and Telegram"]
    Sheets["Google Sheets (optional)"] <--> API
    Claude["Claude API (optional)"] --> Pipelines
```

| Layer | Technology | Responsibility |
|---|---|---|
| Web | React 19, Vite, Tailwind, Recharts, Lightweight Charts | Research and operations UI |
| API | FastAPI, Pydantic, SQLAlchemy | Typed endpoints, orchestration, persistence |
| Storage | SQLite, Alembic, JSON/CSV snapshots | Local state and reproducible schema changes |
| Analysis | pandas, NumPy, yfinance, custom scrapers | Valuation, indicators, rankings, reports |
| Automation | asyncio scheduler, file-backed jobs | Daily pipelines and notifications |

## Requirements

- Python 3.10–3.13
- [uv](https://docs.astral.sh/uv/)
- Node.js 22 or later and npm
- macOS or Linux recommended for scheduled workflows

Optional integrations require their own credentials: Google Sheets, Telegram,
Anthropic, and Cloudflare Tunnel.

## Quick start

### 1. Install dependencies

```bash
git clone https://github.com/yankesswang/Stock-Radar.git
cd Stock-Radar

uv sync --dev --frozen
npm --prefix frontend ci
```

### 2. Configure the backend

```bash
cp backend/.env.example backend/.env
```

The application works without optional integrations. Configure only the
services you need:

| Variable | Purpose | Required |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy connection URL; defaults to local SQLite | No |
| `GSHEET_ID` | Read-only portfolio spreadsheet | No |
| `GSHEET_WRITEBACK_ENABLED` | Enable bidirectional Sheets synchronization | No |
| `TELEGRAM_TOKEN` / `TELEGRAM_CHAT_ID` | Notification delivery | No |
| `ANTHROPIC_API_KEY` | AI-assisted reports and analysis | No |
| `OBSIDIAN_VAULT_DIR` | Optional Obsidian folder for daily digest exports | No |
| `EARNINGS_NOTES_DIR` | Local directory for structured earnings notes | No |
| `MIMI_DOC_PATH` | Optional local strategy-note Markdown source | No |
| `ADMIN_API_TOKEN` | Protect remote or tunnelled state-changing API requests | Recommended |
| `BACKGROUND_JOBS_ENABLED` | Run scheduler and notification loops | No; defaults to `true` |

Never commit `backend/.env`, service-account JSON, database files, or access
tokens.

Portfolio, alert, and watchlist features can be initialized from the sanitized
templates in [`data/examples`](data/examples). See [`data/README.md`](data/README.md)
for the local-only file policy and copy commands.

### 3. Initialize the database

```bash
uv run alembic upgrade head
uv run python -m backend.load_data
```

`backend.load_data` imports the available local snapshots. It is safe to start
with an empty dataset and populate sources later.

### 4. Start the application

```bash
./start.sh
```

Default local addresses:

- Web: <http://localhost:4000>
- API: <http://localhost:6000>
- API documentation: <http://localhost:6000/docs>

Override host/ports with `STOCKS_BACKEND_HOST`, `STOCKS_BACKEND_PORT`, and
`STOCKS_FRONTEND_PORT` (and `VITE_BASE_PATH` if serving outside `/stocks/`).
By default, `start.sh` binds the API to `127.0.0.1` and stays local-only; pass
`./start.sh --tunnel` (or `STOCKS_ENABLE_TUNNEL=1`) to opt in to a temporary
Cloudflare quick tunnel.

To run services separately:

```bash
# API
uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 6000 --proxy-headers --reload

# Web
STOCKS_BACKEND_PORT=6000 npm --prefix frontend run dev -- --port 4000
```

## Security model

Read requests are available to the configured CORS origins. State-changing
`/api` requests follow these rules:

1. Direct loopback requests (for local scripts and schedulers) are allowed.
2. Remote requests — as well as requests arriving through a reverse proxy or
   Cloudflare tunnel (`X-Forwarded-For`, `CF-Connecting-IP`, `CF-Ray`) — are
   rejected unless `ADMIN_API_TOKEN` is configured and presented via
   `X-API-Key: <token>` or `Authorization: Bearer <token>`.
3. The web client reads the token from the browser local-storage key
   `stock-radar-admin-token`.

For remote access, configure `ADMIN_API_TOKEN`, terminate TLS at a trusted
gateway, and restrict network exposure. The development tunnel is opt-in and
not a production deployment configuration.

## Data and background jobs

Schema changes are managed exclusively through Alembic:

```bash
uv run alembic current
uv run alembic upgrade head
```

Only one API process acquires the background-job leader lock. Other workers can
serve HTTP requests without duplicating scheduled reports or notifications.

Long-running data reloads return immediately with `202 Accepted`:

```bash
curl -X POST http://localhost:6000/api/data/reload \
  -H "X-API-Key: $STOCK_RADAR_ADMIN_TOKEN"

curl http://localhost:6000/api/data/jobs/<job-id>
```

The daily and weekly reporting workflow is documented in
[`docs/FLOW.md`](docs/FLOW.md).

## Common workflows

Refresh analysis from existing source data:

```bash
uv run python main.py
```

Run scraping followed by analysis:

```bash
uv run python main.py --scrape
```

Refresh the discovery universe or live prices:

```bash
uv run python scripts/refresh_discovery_universe.py
uv run python scripts/refresh_prices.py
```

Run a post-market report manually:

```bash
uv run python scripts/war_room.py
uv run python scripts/war_room_report.py
```

Individual data-source scripts live under `src/scrapers/` and `scripts/`.
Generated data is intentionally excluded from version control unless it is a
small, curated project input.

## API overview

FastAPI publishes the complete OpenAPI contract at `/docs`. Major endpoint
groups include:

| Prefix | Purpose |
|---|---|
| `/api/stocks` | Stock profiles, charts, ratios, forecasts, DCF, options, filings |
| `/api/valuations` | Valuation list and screening data |
| `/api/signals` | Technical signal scanning and watchlists |
| `/api/portfolio` | Portfolios, holdings, deposits, and Google Sheets sync |
| `/api/war-room` | Decisions, journals, risk context, and daily operations |
| `/api/intraday` | Live Desk feed, intraday events, AI manager runs, and decisions |
| `/api/options-flow` | Unusual options activity snapshots, ticker flow, and OI confirmation |
| `/api/opportunities` | Discovery and ranked market setups |
| `/api/earnings` | Calendar and earnings workflow |
| `/api/earnings-notes` | Structured earnings notes, conclusions, and thesis tracking |
| `/api/stock-chat` | Contextual research sessions and unified Q&A log |
| `/api/data` | Dataset status, reload jobs, and job status |
| `/api/health` | Liveness check |

## Quality checks

Run the same checks used by CI:

```bash
# Backend
uv run ruff check .
uv run pytest

# Frontend
npm --prefix frontend run lint -- --quiet
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend audit --omit=dev
```

GitHub Actions runs backend and frontend checks independently on every push and
pull request.

## Repository layout

```text
stock-radar/
├── backend/
│   ├── app/
│   │   ├── main.py            # FastAPI application and lifecycle
│   │   ├── routers/           # HTTP endpoint groups
│   │   └── services/          # Persistence and integration services
│   └── load_data.py           # Snapshot-to-database import
├── frontend/
│   └── src/
│       ├── components/        # Shared research and operations UI
│       ├── lib/               # API client and browser infrastructure
│       └── pages/             # Route-level views
├── migrations/                # Alembic revisions
├── scripts/                   # Stable operational entry points and command index
├── src/                       # Core analysis and scraper package
├── tests/                     # Backend tests
├── data/
│   ├── examples/              # Sanitized local-data templates
│   └── README.md              # Data ownership and generation policy
├── docs/                      # Architecture and analysis documentation
├── CONTRIBUTING.md            # Development and review standards
├── SECURITY.md                # Security and disclosure policy
├── pyproject.toml             # Python dependencies and tool configuration
└── uv.lock                    # Reproducible Python dependency lock
```

## Documentation

- [Documentation index](docs/README.md)
- [Daily and weekly pipeline](docs/FLOW.md)
- [Technical indicator guide](docs/indicators.md)
- [Support and resistance methodology](docs/support_resistance.md)
- [DCF model notes](docs/DCF_README.md)
- [Operational script catalog](scripts/README.md)
- [Earnings pipeline](scripts/earnings/README.md)
- [Data and privacy policy](data/README.md)

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for setup, test, commit, migration, and
data-safety guidelines. Security issues should follow [`SECURITY.md`](SECURITY.md).

## License

Licensed under the [MIT License](LICENSE).
