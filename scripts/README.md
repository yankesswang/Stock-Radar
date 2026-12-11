# Operational scripts

The `scripts/` directory contains executable workflows that sit above the
reusable packages in `src/` and `backend/`. Run commands from the repository
root so imports and data paths resolve consistently.

## Daily operations

| Command | Purpose |
|---|---|
| `uv run python scripts/daily_analysis.py` | Run the legacy daily analysis entry point. |
| `uv run python scripts/war_room.py` | Build the portfolio decision briefing. |
| `uv run python scripts/war_room_report.py` | Render the structured War Room response. |
| `uv run python scripts/market_scan.py` | Rank discovery-universe opportunities. |
| `uv run python scripts/market_news.py` | Build the market and holdings news digest. |
| `uv run python scripts/daily_manifest.py` | Verify expected daily pipeline outputs. |

Supporting modules such as `decision_ledger.py`, `exec_state.py`,
`pipeline_state.py`, `portfolio_risk.py`, `report_guard.py`, `report_meta.py`,
and `zh_terms.py` enforce continuity, safety, freshness, and report contracts.

## Data refresh and ingestion

| Command | Purpose |
|---|---|
| `uv run python scripts/refresh_prices.py` | Refresh cached market prices. |
| `uv run python scripts/refresh_discovery_universe.py` | Rebuild the discovery universe cache. |
| `uv run python scripts/regenerate_forecast.py` | Regenerate analyst forecast snapshots. |
| `uv run python scripts/rebuild_ai_overview.py` | Refresh stored AI overview cards. |
| `uv run python scripts/backfill_stockanalysis.py` | Backfill StockAnalysis datasets. |
| `uv run python scripts/scrape_forecast.py` | Fetch forecast data. |
| `uv run python scripts/scrape_income.py` | Fetch income statements. |
| `uv run python scripts/scrape_cashflow.py` | Fetch cash-flow statements. |
| `uv run python scripts/scrape_metrics.py` | Fetch company metrics. |
| `uv run python scripts/scrape_ratios.py` | Fetch financial ratios. |
| `uv run python scripts/scrape_statistics.py` | Fetch company statistics. |
| `uv run python scripts/scrape_fullratio_pe.py` | Refresh historical valuation ratios. |

Scraped outputs are local runtime data and are intentionally excluded from Git.

## Research utilities

| Command | Purpose |
|---|---|
| `uv run python scripts/compute_dcf.py` | Calculate DCF valuation scenarios. |
| `uv run python scripts/backtest_dcf.py` | Backtest DCF assumptions and outputs. |
| `uv run python scripts/cagr_calculator.py` | Calculate historical growth rates. |
| `uv run python scripts/export_mimi_json.py` | Export the local Mimi strategy source. |
| `uv run python scripts/sync_vault_notes.py` | Synchronize local research notes. |

## Offline Qlib pilot

For the complete matrix across the tracked equity universe, see
[`docs/QUANT_RESEARCH.md`](../docs/QUANT_RESEARCH.md). The small pilot below is
preserved as the original baseline.

Run from the repository root (isolated PEP 723 environment; application dependencies
and scheduled scanning are unchanged):

```bash
uv run --script experiments/qlib_pilot/pilot.py
uv run --no-project --python 3.12 --with pyqlib==0.9.7 --with pytest==9.0.2 python -m pytest experiments/qlib_pilot/test_pilot.py
```

The pilot freezes 50 handpicked surviving US stocks and compares top-10 63-day
momentum, official Qlib Alpha158 expressions excluding VWAP (157 features) with
LightGBM, an equal-weight eligible universe, a SPY five-day rolling sleeve and
a SPY buy-and-hold reference. Data begins in 2015;
annual expanding-window tests begin in 2022, with six preceding months for early
stopping. Labels cross segment boundaries only when the outcome is known before
the next segment; training and validation tails are purged. Predictions use
information through signal-day close, enter next open, and hold five sessions.
Rebalances do not overlap. Every sleeve pays 10 bps each side per rebalance,
assuming full liquidation and re-entry even for retained names; SPY buy-and-hold
pays only its initial entry and final exit. Model settings
are fixed; test years are not used for tuning. Drawdown is measured only at
rebalance boundaries. This is not a reconstruction of the full live scanner:
historical valuation, forecasts and Mimi inputs are unavailable.

Outputs under ignored `data/research/` include configuration, installed package
versions, input CSV hashes, Qlib provider files, annual models, out-of-sample
predictions, selections, returns, and `results.json`. Raw downloads are cached
by requested date range. Today's fixed universe and retrospectively adjusted
Yahoo data carry selection/survivorship and data-vintage biases; this pilot
cannot establish production alpha. Re-runs are separate timestamped artifacts.

## Diagnostics

`check_earnings_page.py`, `check_quarterly.py`, and
`test_forecast_fallback.py` are manual diagnostic commands. Automated tests
belong in `tests/` and run with `uv run pytest`.

## Earnings workflow

The multi-stage earnings pipeline lives in `scripts/earnings/`. Its inputs,
commands, validation rules, and synchronization flow are documented in
[`scripts/earnings/README.md`](earnings/README.md).

## Adding a script

Prefer extending an existing workflow or reusable service first. If a new
entry point is necessary, give it a narrow responsibility, add a module
docstring, expose a `main()` function, return a non-zero exit code on failure,
and document its command in this file.
